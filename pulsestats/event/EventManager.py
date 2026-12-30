"""
event/EventManager.py

One EventManager per SERVER: the registry of that
server's event types + THE place where an incoming event turns into stat changes (process_event).
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from collections.abc import Callable, Iterator, Mapping
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import SERVER_ENTITY_TYPE, ValueType
from pulsestats.core.Batch import EVENT_LAG, RANKING_PAUSED, STAT_CHANGE_REASON, BufferedEvent
from pulsestats.event.Event import Event, StatChange, unpack_event_data
from pulsestats.event.builtin import BUILTIN_EVENT_NAMES, BUILTIN_EVENTS, COUNTED_WHILE_PAUSED, PERIOD_EVENT_NAMES
from pulsestats.event.listeners import evaluate as evaluate_listener_value, parse_listeners
from pulsestats.player.PlayerManager import PlayerManager, is_bot_id, normalize_unique_id
from pulsestats.resolvers.ContextResolver import ContextResolver, LazyView, load_online_players
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator
from pulsestats.resolvers.ValueResolver import (
    TEMPLATE_TOKEN, TRUSTED_PREFIXES, is_color_token, operand_loops, resolve_message,
)
from pulsestats.server.Connection import RateLimiter
from pulsestats.utils.common import check_patch_keys, from_unix, merge_patch, now_ts, validate_data

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.Entity import Entity
    from pulsestats.event.Event import EventRole
    from pulsestats.server.Server import Server


def _format_float(value: float) -> str:
    """At most two decimals, no trailing zeros, never an exponent: 1234567.5 must not read "1.23457e+06"."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


# ----------------------------------------------------------------------------------
# player_manager.send_notification (#214): a chat message a rule sends itself
# ----------------------------------------------------------------------------------
# The same 1024 characters a notification template is cut at (render_notifications), which is also the message
# buffer of the game plugins (PulseStats_ShowConfiguredEvent).
MAX_RULE_NOTIFICATION_LENGTH = 1024
# How many a server may send in one second, whatever sends them. One per player slot is what a round_end loop
# over `server.online_players` needs; a rule on player_hurt that broadcasts on every hit is what this stops.
MAX_RULE_NOTIFICATIONS_PER_SECOND = 64
# The messages of one event go out in ONE notify frame. The core plugin drops the connection on a frame over 1 MB
# (PS_RECEIVE_BUFFER, 256 KiB before), and every game plugin gets the whole frame copied onto its own heap: 64
# messages of 1024 characters, three bytes each in UTF-8, would be 192 KiB, so 128 KiB is the most one event may use.
MAX_RULE_NOTIFICATION_BYTES = 128 * 1024


@dataclass
class _RuleNotifications:
    """What the rules of ONE event asked to send, sent when its rules are done (EventManager.process_event)."""
    event_name: str
    items: list[dict[str, str]] = field(default_factory=list)
    seen: set[tuple[str, str]] = field(default_factory=set)
    size: int = 0
    # every stat the event moved, in order: its own changes and the ones made with entity_manager.set_entity_stat
    moved: list[StatChange] = field(default_factory=list)


class EventChanges(list):
    """
    What one event changed: a list of StatChange, as it always was, and for an event that names an unvalidated
    client counted around (#737, UnvalidatedPlayers 2) the stand-ins of those roles and what the rules moved on
    them. Those moves are stored nowhere, reported to nobody and in no period: they are only what the messages
    read (`variables.attacker_skill_delta` in the victim's line), so render_notifications gets them with the list.
    """

    def __init__(self, changes: list[StatChange], standins: Mapping[str, Entity], standin_changes: list[StatChange]):
        super().__init__(changes)
        self.standins: dict[str, Entity] = dict(standins)
        self.standin_changes: list[StatChange] = list(standin_changes)


def _standin_contexts(standins: Mapping[str, Entity] | None) -> dict[str, dict[str, Any]]:
    return {key: PlayerManager.standin_context(standin) for key, standin in (standins or {}).items()}


# The queue of the event whose rules are running. A ContextVar rather than an attribute because events of the same
# server can be processed concurrently - a push, a schedule, a period timer are separate tasks, and each task has
# its own value here - and a built-in event fired from inside another one sets and restores its own.
_RULE_NOTIFICATIONS: ContextVar[_RuleNotifications | None] = ContextVar("rule_notifications", default=None)


class StatsView(Mapping[str, Any]):
    """An entity's stats as a template reads them: the stored ones, and a derived one worked out when it is read."""

    def __init__(self, stored: dict[str, Any], derived: list[str], compute: Callable[[str], Any]):
        self._values = stored
        self._derived = derived
        self._compute = compute

    def __getitem__(self, key: str) -> Any:
        if key not in self._values and key in self._derived:
            self._values[key] = self._compute(key)
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter({**self._values, **dict.fromkeys(self._derived)})

    def __len__(self) -> int:
        return sum(1 for _ in self)


class ChangeVariables(Mapping[str, Any]):
    """
    The change variables of a notification template, `variables.<role>_<stat>_change` / `_delta` / `_old` /
    `_new`, worked out when a template reads one.

    They used to be built up front: four keys for every stat of every role of the event, and a read of the current
    value of each stat that did not change - a derived one is its formula. A death has five roles and a player
    fifty stats, and its messages read two or three of those keys, so it was most of what rendering a kill's
    messages cost (the GunGame report, 28/11). Each one is computed once and kept; iterating still gives them all.

    A role is matched longest name first, so `attacker_team_x` is the `x` of a role `attacker_team` when the event
    has one. `with_role("this", entity)` is the same variables plus the `this_*` of one changed entity.
    """

    SUFFIXES = ("_change", "_delta", "_old", "_new")

    def __init__(self, stat_manager: Any, roles: Mapping[str, Entity], changes: list[StatChange],
                 config_context: Mapping[str, Any], parent: ChangeVariables | None = None):
        self._stat_manager = stat_manager
        self._roles = dict(roles)
        self._by_length = sorted(self._roles.items(), key=lambda item: -len(item[0]))
        self._changes = changes
        self._config = config_context
        self._parent = parent
        # (entity id, stat key) -> (first old, last new), shared with the parent; and the keys worked out here
        self._moved: dict[tuple[int, str], tuple[Any, Any]] | None = parent._moved if parent is not None else None
        self._cache: dict[str, Any] = {}

    def with_role(self, prefix: str, entity: Entity) -> ChangeVariables:
        """The ones of `entity` under `prefix`, before these variables (which it falls back to)."""
        self._ensure_moved()
        return ChangeVariables(self._stat_manager, {prefix: entity}, self._changes, self._config, parent=self)

    def _ensure_moved(self) -> None:
        if self._moved is None:
            moved: dict[tuple[int, str], tuple[Any, Any]] = {}
            for change in self._changes:
                key = (id(change.entity), change.stat_key)
                old_value = moved[key][0] if key in moved else change.old_value
                moved[key] = (old_value, change.new_value)
            self._moved = moved

    def _compute(self, prefix: str, entity: Entity, stat_key: str) -> dict[str, Any]:
        self._ensure_moved()
        values = self._moved.get((id(entity), stat_key))
        if values is not None:
            initial = entity.type.stats[stat_key].initial_value
            old_value = initial if values[0] is None else values[0]
            new_value = initial if values[1] is None else values[1]
        else:
            old_value = new_value = self._stat_manager.read_value(entity, stat_key, self._config)
        numeric = (isinstance(old_value, (int, float)) and isinstance(new_value, (int, float))
                   and not isinstance(old_value, bool) and not isinstance(new_value, bool))
        change = new_value - old_value if numeric else 0
        key = f"{prefix}_{stat_key}"
        found = {f"{key}_change": change, f"{key}_delta": abs(change), f"{key}_old": old_value,
                 f"{key}_new": new_value}
        self._cache.update(found)
        return found

    def __getitem__(self, key: str) -> Any:
        if key in self._cache:
            return self._cache[key]
        if isinstance(key, str):
            for prefix, entity in self._by_length:
                if not key.startswith(prefix) or key[len(prefix):len(prefix) + 1] != "_":
                    continue
                rest = key[len(prefix) + 1:]
                for suffix in self.SUFFIXES:
                    if rest.endswith(suffix) and rest[:-len(suffix)] in entity.type.stats:
                        return self._compute(prefix, entity, rest[:-len(suffix)])[key]
        if self._parent is not None:
            return self._parent[key]
        raise KeyError(key)

    def _own_keys(self) -> Iterator[str]:
        for prefix, entity in self._roles.items():
            for stat_key in entity.type.stats:
                for suffix in self.SUFFIXES:
                    yield f"{prefix}_{stat_key}{suffix}"

    def __iter__(self) -> Iterator[str]:
        own = list(self._own_keys())
        yield from own
        if self._parent is not None:
            seen = set(own)
            yield from (key for key in self._parent if key not in seen)

    def __len__(self) -> int:
        return sum(1 for _ in self)


def _info_context(definition: Any, value: Any) -> Any:
    """
    One value of an info as a template reads it (#779): an info that names another entity is what
    `this.infos.<info>` is (Entity.to_context) - its `target_name` and `type`, and its own infos and stats when the
    daemon holds it - so the badge a player just earned reads `.infos.name`; any other value is itself.
    """
    if definition.value_type is not ValueType.ENTITY:
        return value
    context = {"target_name": value, "type": definition.value_entity_type_code}
    entity_type = definition.value_entity_type
    referenced = (entity_type.get_entity_by_targetname(value)
                  if entity_type is not None and isinstance(value, str) and value else None)
    if referenced is not None:
        context.update(referenced._base_context())
    return context


class EventManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        self.events: dict[int, Event] = {}
        self._events_by_name: dict[str, Event] = {}

        self._warned: set[tuple] = set()
        self._notification_limiter = RateLimiter(MAX_RULE_NOTIFICATIONS_PER_SECOND)   # send_notification (#214)

    # ----------------------------------------------------------------------------------
    # Loading (startup, synchronous)
    # ----------------------------------------------------------------------------------
    def fetch_event_types(self) -> None:
        entity_manager = self.server.entity_manager
        roles_by_event: dict[int, dict[str, Any]] = {}
        for row in self.repository.load_event_roles(self.server.id):
            entity_type = entity_manager.get_entity_type(code=row["role_entity_type_code"])
            if entity_type is not None:
                roles_by_event.setdefault(row["event_type_id"], {})[row["role_key"]] = entity_type

        for row in self.repository.load_event_types(self.server.id):
            try:
                event = Event(
                    id=row["id"], event_name=row["event_name"], event_displayname=row["event_displayname"],
                    event_entity_type=entity_manager.get_entity_type(code=row["event_entity_type_code"])
                    if row["event_entity_type_code"] else None,
                    event_data=unpack_event_data(row["event_data"]), event_override_name=row["event_override_name"],
                    description=row["description"], dont_save=row["dont_save"],
                    ignore_min_players=row["ignore_min_players"], is_active=row["is_active"],
                )
            except ValueError as e:
                self.logger.error("Skipping invalid event '%s': %s", row["event_name"], e)
                continue
            try:
                event.set_listeners(row.get("listeners") or [])
            except ValueError as e:
                # the event still counts: only what it does on its own is left out until somebody fixes it
                self.logger.error("[%s] the listeners of '%s' are ignored: %s", self.server.short_name,
                                  event.event_name, e)
            event.set_roles(roles_by_event.get(event.id, {}))
            self._add_event(event)

        self._ensure_builtin_events()
        self._resolve_overrides()
        self.logger.info("[%s] %d event types loaded", self.server.short_name, len(self.events))

    def _ensure_builtin_events(self) -> None:
        """
        Every server has daemon-owned player events, created (and persisted) when missing. On every start the
        fields the daemon owns (display name, payload fields, description, roles) follow the code; `is_active` and
        `event_override_name` stay as an admin set them in the database.
        """
        for definition in BUILTIN_EVENTS:
            existing = self._events_by_name.get(definition["event_name"])
            prepared = self._prepare(definition, allow_builtin=True)
            name, fields, roles = prepared["name"], dict(prepared["fields"]), prepared["roles"]
            event_entity_type = prepared["event_entity_type"]
            if existing is not None:
                fields["is_active"], fields["event_override_name"] = existing.is_active, existing.event_override_name
                fields["dont_save"] = existing.dont_save
                fields["ignore_min_players"] = existing.ignore_min_players
                fields["listeners"] = existing.listeners
                wanted = {**prepared["candidate"].persisted_fields(), "is_active": existing.is_active,
                          "event_override_name": existing.event_override_name, "dont_save": existing.dont_save,
                          "ignore_min_players": existing.ignore_min_players, "listeners": existing.listeners}
                if existing.persisted_fields() == wanted:
                    continue

            event_id = self.repository.upsert_event_type(
                self.server.id, name, fields["event_displayname"], event_entity_type.id if event_entity_type else None,
                fields["event_data"],
                fields["event_override_name"], fields["description"], fields["is_active"], fields["dont_save"],
                fields["ignore_min_players"], fields["listeners"],
            )
            self.repository.replace_event_roles(event_id, [(k, t.id) for k, t in roles.items()])
            if existing is None:
                event = Event(event_id, name, event_entity_type=event_entity_type, **fields)
                self._add_event(event)
            else:
                event = existing
                event.event_displayname, event.event_data = fields["event_displayname"], fields["event_data"]
                event.description, event.event_entity_type = fields["description"], event_entity_type
                event.dont_save, event.ignore_min_players = fields["dont_save"], fields["ignore_min_players"]
            event.set_roles(roles)

        for name in BUILTIN_EVENT_NAMES:
            self._events_by_name[name].builtin = True

    def _add_event(self, event: Event) -> None:
        self.events[event.id] = event
        self._events_by_name[event.event_name] = event

    def remove_event(self, event: Event) -> None:
        """
        Forget an event type the panel deleted (its row and its roles are already gone). The overrides are
        resolved again: an event that only existed to replace this one has nothing to replace any more.
        """
        self.events.pop(event.id, None)
        if self._events_by_name.get(event.event_name) is event:
            del self._events_by_name[event.event_name]
        self._resolve_overrides()

    def get_event_by_name(self, event_name: str) -> Event | None:
        return self._events_by_name.get(event_name)

    def get_event_by_id(self, event_id: int) -> Event | None:
        return self.events.get(event_id)

    def player_targets(self, event: Event) -> list[Entity] | None:
        """Targets of a `"role": "this"` rule: every connected player. None if the event already has a player role."""
        if any(role.entity_type.is_player for role in event.roles.values()):
            return None
        # session.player is None for a bot while IncludeBotsPlayers is off, so bots follow that setting by themselves
        return [s.player for s in list(self.server.player_manager.sessions.values()) if s.player is not None]

    def resolve_rule_targets(
        self, event: Event, rule: Any, entity_type: Any, participants: Mapping[str, Entity]
    ) -> list[Entity]:
        """
        The entities a stat/info rule applies to. [] = nothing to do (silent).
        Raises ValueError for a config mistake; the caller logs it once.
        """
        if rule.role == "this":
            if not entity_type.is_player:
                raise ValueError("role 'this' only works for player stats and infos")
            targets = self.player_targets(event)
            if targets is None:
                raise ValueError(f"role 'this' cannot be used on event '{event.event_name}' (it has a player role)")
            return targets
        role_key = rule.role or event.infer_role(entity_type)    # may raise ValueError
        if role_key is None:
            return []   # the event has no participant of this type
        role = event.roles.get(role_key)
        if role is None or role.entity_type is not entity_type:
            raise ValueError(f"invalid role '{role_key}' on event '{event.event_name}' for type '{entity_type.code}'")
        entity = participants.get(role_key)
        return [entity] if entity is not None else []

    def _change_variables(
        self, prefix: str, entity: Entity, changes: list[StatChange], config_context: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Every change variable of one entity at once (see ChangeVariables, which renders read lazily)."""
        return dict(ChangeVariables(self.server.entity_manager.stat_manager, {prefix: entity}, changes,
                                    config_context))

    def _template_context(
        self, event: Event, payload: Mapping[str, Any], participants: Mapping[str, Entity], changes: list[StatChange],
        standins: Mapping[str, Entity] | None = None, standin_changes: list[StatChange] | None = None,
    ) -> tuple[dict[str, Any], Callable[[Entity], tuple[LazyView, ChangeVariables]]]:
        """
        What a notification template and its `enabled` read after an event: the event, its roles (null when one
        did not resolve), the config, the server and the change variables, and `this_data(entity)` for the `this`
        of one changed entity. Shared by the rules' notifications (render_notifications) and the stats' own
        (_queue_stat_notifications), so the two read the same names.
        """
        event_name = event.event_name
        config_context = self.server.config.to_context()
        # worked out when a template reads one, not every stat of every role up front (the GunGame report, 28/11)
        # an unvalidated client counted around (#737) has its change variables too: what its rules moved on its stand-in
        variables = ChangeVariables(self.server.entity_manager.stat_manager, {**(standins or {}), **participants},
                                    [*changes, *(standin_changes or [])], config_context)

        context: dict[str, Any] = {
            "event": {"name": event_name, **payload},
            "variables": variables,
            "config": config_context,
            "now": now_ts(),
            "server": LazyView(self.server.to_context),
            # every role the event declares, so a template can ASK whether one is there: a role that did not
            # resolve is null, not absent. A bot with IncludeBotsInvoled on and IncludeBotsPlayers off has no
            # entity, and `{victim.current_name}` then failed with "Undefined variable key: victim" and printed
            # itself into the chat line. `{victim.current_name if victim else 'a human'}` is the answer to that,
            # and it only works if the name exists to be tested (the ternary evaluates one branch).
            **{role_key: None for role_key in event.roles},
        }

        def build(entity: Entity) -> dict[str, Any]:
            entity_context = entity.to_context()
            entity_context["stats"] = StatsView(
                entity_context["stats"], [key for key, definition in entity.type.stats.items() if definition.is_derived],
                lambda key: self.server.entity_manager.stat_manager.read_value(entity, key, config_context))
            return entity_context

        # built when an expression reads one: the `enabled` of a milestone reads the config and the change variables, and
        # is false on nearly every kill and hit. The roles and `this` share one view per entity.
        views: dict[int, LazyView] = {}

        def view(entity: Entity) -> LazyView:
            if id(entity) not in views:
                views[id(entity)] = LazyView(lambda: build(entity))
            return views[id(entity)]

        context.update({role_key: view(entity) for role_key, entity in participants.items()})
        # #737: an unvalidated client the event names for the others' sake reads as its stand-in (the role is null
        # without UnvalidatedPlayers 2); no `this` and no message is ever about it, since it is no participant
        for role_key, standin in (standins or {}).items():
            if role_key not in participants:
                context[role_key] = LazyView(lambda standin=standin: {**build(standin), "anonymous": True, "is_online": True})

        this_cache: dict[int, tuple[LazyView, ChangeVariables]] = {}

        def this_data(entity: Entity) -> tuple[LazyView, ChangeVariables]:
            cached = this_cache.get(id(entity))
            if cached is None:
                cached = this_cache[id(entity)] = (view(entity), variables.with_role("this", entity))
            return cached

        return context, this_data

    def _queue_stat_notifications(self, event: Event, payload: Mapping[str, Any], participants: Mapping[str, Entity],
                                  changes: list[StatChange], standins: Mapping[str, Entity] | None = None,
                                  standin_changes: list[StatChange] | None = None) -> None:
        """
        The notifications of the stats themselves (`value_config.notification`), for every stat this event changed.

        A rule's `notification` belongs to one rule of one event; this one belongs to the stat, and is sent whatever
        event moved it. It is what a milestone needs: "Alice just reached 1,000 kills" is about the value,
        not about the kill, and a stat like `skill` is changed by a dozen rules - a kill, a team kill, a bomb, a
        round - that the packs built on css_default / source_default each redefine. Written on every one of those
        rules, the announcement would have to be copied into every pack and every rule and kept in step; written on
        the stat, a pack that extends another keeps it (the objects of a stat merge, its rule lists are replaced).

        Each stat is announced once per entity and event, from its first old value to its last new one (the change
        variables already read it that way), so two rules moving it in one event do not send two messages.
        `changes` is everything the event moved, the stats a rule of another entity gave with set_entity_stat too: a
        round win is a rule of the team that adds to each player's skill.
        The messages join the event's notify frame through send_notification, the way a rule's own
        player_manager.send_notification does: the same limits, the same "not to a player who is not here",
        and nothing for a game plugin to learn - a push reply's reports (notify_events) do not change.
        """
        notifying = []
        done: set[tuple[int, str]] = set()
        for change in changes:
            definition = change.entity.type.stats.get(change.stat_key)
            if definition is None or not definition.value_resolver.notification:
                continue
            key = (id(change.entity), change.stat_key)
            if key not in done:
                done.add(key)
                notifying.append((change, definition.value_resolver))
        if not notifying:
            return
        context, this_data = self._template_context(event, payload, participants, changes, standins, standin_changes)
        for change, resolver in notifying:
            this_context, this_variables = this_data(change.entity)
            change_context = {**context, "this": this_context, "variables": this_variables}
            for recipient, template in resolver.notification.items():
                if recipient == "this":
                    if not change.entity.type.is_player:
                        continue
                    target: Any = change.entity.target_name
                else:
                    target = "broadcast"
                try:
                    if not Evaluator.evaluate_condition(resolver.notification_enabled, change_context):
                        continue
                    if not Evaluator.evaluate_condition(resolver.recipient_enabled.get(recipient, 1), change_context):
                        continue
                except EvaluationError as e:
                    self._warn_once(
                        ("stat-notification-enabled", change.stat_key, recipient, str(e)),
                        "Notification of stat '%s' (%s) could not evaluate enabled: %s", change.stat_key, recipient, e,
                    )
                    continue
                template = self._message_template(template, change_context, event.event_name)
                if template is None:
                    continue                    # a named message this server has no text for (or no case of applies)
                message = TEMPLATE_TOKEN.sub(
                    lambda match, token_context=change_context: self._format_template_token(
                        match.group(1), token_context, event.event_name),
                    template,
                )
                self.send_notification(target, message)

    def _queue_info_notifications(self, event: Event, payload: Mapping[str, Any], participants: Mapping[str, Entity],
                                  info_changes: list[tuple[Entity, Any, Any, Any]],
                                  standins: Mapping[str, Entity] | None = None,
                                  standin_changes: list[StatChange] | None = None) -> None:
        """
        The notifications of the infos themselves (`value_config.notification`, #779), for every info an event's
        changes worked out again (`from_stats`): a player's badge, announced when they earn one.

        The same object a stat's own notification is - `this` and `broadcast`, an `enabled` - read with the same
        context, and `variables.this_<info>_old` / `variables.this_<info>_new` for the value before and after. An
        info that names another entity (the badge) reads as `this.infos.<info>` does: an object with its
        `target_name` and, when the daemon holds it, its `infos` and `stats` - so `{variables.this_badge_new.infos.name}`
        is the badge's name and `.infos.order` its place on the ladder.
        """
        notifying = [change for change in info_changes if change[1].value_resolver.notification]
        if not notifying:
            return
        context, this_data = self._template_context(event, payload, participants, [], standins, standin_changes)
        for entity, definition, old, new in notifying:
            resolver = definition.value_resolver
            this_context, _variables = this_data(entity)
            key = definition.info_key
            variables = {f"this_{key}_old": _info_context(definition, old), f"this_{key}_new": _info_context(definition, new)}
            change_context = {**context, "this": this_context, "variables": variables}
            for recipient, template in resolver.notification.items():
                if recipient == "this":
                    if not entity.type.is_player:
                        continue
                    target: Any = entity.target_name
                else:
                    target = "broadcast"
                try:
                    if not Evaluator.evaluate_condition(resolver.notification_enabled, change_context):
                        continue
                    if not Evaluator.evaluate_condition(resolver.recipient_enabled.get(recipient, 1), change_context):
                        continue
                except EvaluationError as e:
                    self._warn_once(
                        ("info-notification-enabled", key, recipient, str(e)),
                        "Notification of info '%s' (%s) could not evaluate enabled: %s", key, recipient, e,
                    )
                    continue
                template = self._message_template(template, change_context, event.event_name)
                if template is None:
                    continue                    # a named message this server has no text for (or no case of applies)
                message = TEMPLATE_TOKEN.sub(
                    lambda match, token_context=change_context: self._format_template_token(
                        match.group(1), token_context, event.event_name),
                    template,
                )
                self.send_notification(target, message)

    async def render_notifications(
        self, event_name: str, data: Mapping[str, Any], changes: list[StatChange]
    ) -> list[dict[str, str]]:
        """Render notifications attached to the stat rules that changed during this event."""
        event = self._events_by_name.get(event_name)
        if (
            event is None
            or not event.is_active
            or self.is_overridden(event)
            or self.server.disabled
            or self.server.config.get("Disable", False)
        ):
            return []

        payload = event.validate_payload(data)
        participants: dict[str, Entity] = {}
        # #737: the stand-ins the rules ran on, with what they moved on them (EventChanges), or new ones
        processed: Mapping[str, Entity] = getattr(changes, "standins", {})
        standins: dict[str, Entity] = {}
        involves_bot = False
        for key, role in event.roles.items():
            if role.entity_type.code == SERVER_ENTITY_TYPE:
                if self.server.entity is not None:
                    participants[key] = self.server.entity
                continue
            raw = payload.get(key)
            if raw is not None:
                standin = (processed.get(key) or self.server.player_manager.anonymous_standin(raw)
                           if role.entity_type.is_player else None)
                if standin is not None:
                    standins[key] = standin
                    continue
                entity, is_bot = await self._resolve_role(role, raw)
                involves_bot = involves_bot or is_bot
                if entity is not None:
                    participants[key] = entity
        if involves_bot and not self.server.config.get("IncludeBotsInvoled", False):
            return []

        context, this_data = self._template_context(event, payload, participants, changes, standins,
                                                    getattr(changes, "standin_changes", None))

        rendered: list[dict[str, str]] = []
        seen: set[tuple[int, str, str, str]] = set()
        for change in changes:
            if not change.notification:
                continue    # `this` costs a read of every stat of the entity: only for the changes that notify
            this_context, this_variables = this_data(change.entity)
            change_context = {**context, "this": this_context, "variables": this_variables}
            for recipient, template in change.notification.items():
                if recipient == "this":
                    if not change.entity.type.is_player:
                        continue
                    target = change.entity
                elif recipient == "broadcast":
                    target = None
                elif recipient in participants:
                    target = participants[recipient]
                else:
                    continue
                try:
                    if not Evaluator.evaluate_condition(change.notification_enabled, change_context):
                        continue
                    if not Evaluator.evaluate_condition(change.recipient_enabled.get(recipient, 1), change_context):
                        continue
                except EvaluationError as e:
                    self._warn_once(
                        ("notification-enabled", event_name, recipient, str(e)),
                        "Notification for event '%s' (%s) could not evaluate enabled: %s",
                        event_name, recipient, e,
                    )
                    continue
                template = self._message_template(template, change_context, event_name)
                if template is None:
                    continue                    # a named message this server has no text for (or no case of applies)
                message = TEMPLATE_TOKEN.sub(
                    lambda match, token_context=change_context: self._format_template_token(
                        match.group(1), token_context, event_name),
                    template,
                )
                if len(message) > 1024:
                    self.logger.warning("Notification for event '%s' exceeded 1024 characters; truncating", event_name)
                    message = message[:1024]
                target_name = target.target_name if target is not None else ""
                key = (id(change.notification), recipient, target_name, message)
                if key in seen:
                    continue    # the same rule changed the stat more than once: send the message once
                seen.add(key)
                rendered.append({"recipient": recipient, "target_name": target_name, "message": message})
        return rendered

    def _message_template(self, template: str, context: Mapping[str, Any], event_name: str) -> str | None:
        """
        The template of one notification: the rule's own text, or the text its config key holds now (a message of
        the Notifications page, resolve_message). None sends nothing; a condition of its branches that fails is
        logged once, like a failing `enabled`.
        """
        try:
            return resolve_message(template, context)
        except EvaluationError as e:
            self._warn_once(("notification-message", event_name, str(template), str(e)),
                            "Notification '%s' of event '%s' could not pick its message: %s", template, event_name, e)
            return None

    def _format_template_token(self, token: str, context: Mapping[str, Any], event_name: str) -> str:
        if is_color_token(token):
            return "{" + token.lower() + "}"
        try:
            value = Evaluator.evaluate(token, context)
        except EvaluationError as e:
            self._warn_once(
                ("notification", event_name, token),
                "Notification for event '%s' could not evaluate '{%s}': %s",
                event_name, token, e,
            )
            return "{" + token + "}"
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return _format_float(value)
        if isinstance(value, str):
            if token.startswith(TRUSTED_PREFIXES):
                return value
            # a player's name is not a template: MultiColors would read "{red}" in it as a color tag
            return value.replace("{", "(").replace("}", ")")
        return str(value)

    # ----------------------------------------------------------------------------------
    # event_override_name
    # ----------------------------------------------------------------------------------
    def _resolve_overrides(self) -> None:
        """
        Link overriding and overridden events. Runs after every registration, so it does not matter whether
        the mod registers its event before or after the game's event exists.
        """
        for event in self.events.values():
            event.event_override = None
            event.overridden_by = None
        for event in self.events.values():
            target = self._events_by_name.get(event.event_override_name) if event.event_override_name else None
            if target is not None and target is not event:
                event.event_override = target
                target.overridden_by = event

    def is_overridden(self, event: Event) -> bool:
        """
        True when another ACTIVE event declares `event_override_name == event.event_name`.
        Example: a zombie-escape mod registers `ze_player_death` with event_override_name "player_death".
        From then on a pushed `player_death` does not fire on this server (no rules, no log); only
        `ze_player_death` does. Set the mod's event inactive (or remove it) and player_death fires again.
        """
        overrider = event.overridden_by
        return overrider is not None and overrider.is_active

    # ----------------------------------------------------------------------------------
    # Registry
    # ----------------------------------------------------------------------------------
    @staticmethod
    def normalize(data: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(data)
        if "event_entity_type" not in data and "event_entity_type_code" in data:
            data["event_entity_type"] = data.pop("event_entity_type_code")
        return data

    def _prepare(self, data: Mapping[str, Any], allow_builtin: bool = False) -> dict[str, Any]:
        """Validate a registration and build a throw-away Event from it (nothing is stored yet)."""
        data = self.normalize(data)
        validate_data(Event.FIELDS, data)
        name = data["event_name"]

        if name in BUILTIN_EVENT_NAMES and not allow_builtin:
            raise ValueError(f"'{name}' is a built-in event and cannot be registered or changed")

        entity_manager = self.server.entity_manager
        roles: dict[str, Any] = {}
        for role_key, type_code in (data.get("roles") or {}).items():
            entity_type = entity_manager.get_entity_type(code=type_code)
            if entity_type is None:
                raise ValueError(f"Role '{role_key}' uses unknown entity type '{type_code}'")
            roles[role_key] = entity_type

        for definition, rule in [*entity_manager.stat_manager.rules_for_event(name),
                                 *entity_manager.info_manager.rules_for_event(name)]:
            for loop_variable in rule.loop_variables():
                if loop_variable in roles:
                    key = getattr(definition, "stat_key", None) or getattr(definition, "info_key", "?")
                    raise ValueError(f"Role '{loop_variable}' would hide the loop variable of '{key}' on this event")

        for stat_def, rule in entity_manager.stat_manager.rules_for_event(name):
            stat_entity_type = stat_def.entity_type
            for recipient in rule.notification:
                if recipient == "broadcast":
                    continue
                if recipient == "this":
                    if not stat_entity_type.is_player:
                        raise ValueError(
                            f"Notification recipient 'this' can only be used for player stats, not '{stat_entity_type.code}'"
                        )
                    continue
                role = roles.get(recipient)
                if role is None or not role.is_player:
                    raise ValueError(
                        f"Notification recipient '{recipient}' must be a player role of event '{name}' or 'broadcast'"
                    )

        type_code = data.get("event_entity_type")
        event_entity_type = entity_manager.get_entity_type(code=type_code) if type_code else None
        if type_code and event_entity_type is None:
            raise ValueError(f"Unknown event_entity_type '{type_code}'")

        listeners = data.get("listeners") or []
        self._check_listeners(name, listeners, roles)

        override_name = data.get("event_override_name")
        if override_name:
            if override_name == name:
                raise ValueError("An event cannot override itself")
            target = self._events_by_name.get(override_name)
            if target is not None and target.event_override_name == name:
                raise ValueError(f"'{override_name}' already overrides '{name}' (circular override)")

        fields = {
            "event_displayname": data["event_displayname"],
            "event_data": data.get("event_data") or {},
            "event_override_name": override_name,
            "description": data.get("description"),
            "dont_save": data.get("dont_save", False),
            "ignore_min_players": data.get("ignore_min_players", False),
            "is_active": data.get("is_active", True),
            "listeners": listeners,
        }
        candidate = Event(0, name, event_entity_type=event_entity_type, **fields)
        candidate.set_roles(roles)
        return {"name": name, "fields": fields, "roles": roles, "event_entity_type": event_entity_type, "candidate": candidate}

    @staticmethod
    def _check_listeners(name: str, listeners: Any, roles: Mapping[str, Any]) -> None:
        """The listeners of an event, against its roles ({key: EntityType}). Raises ValueError."""
        for index, listener in enumerate(parse_listeners(listeners, name)):
            for recipient in listener.notification:
                role = roles.get(recipient)
                if recipient != "broadcast" and (role is None or not role.is_player):
                    raise ValueError(f"listeners[{index}] of '{name}': notification recipient '{recipient}' must be "
                                     f"a player role of the event or 'broadcast'")
            for operand in [*listener.variables.values(), *listener.run]:
                for loop in operand_loops(operand):
                    if loop.variable in roles:
                        raise ValueError(f"listeners[{index}] of '{name}': the loop variable '{loop.variable}' "
                                         f"would hide the role of the same name")

    async def set_builtin_listeners(self, event_name: str, data: Mapping[str, Any]) -> int:
        """
        The listeners of a built-in event, the one thing about it a pack or an admin may set.

        The daemon owns everything else of `player_connect`, `player_state`, `player_alive`... (their payload is
        what PlayerManager sends), but what an event DOES is the pack's business, and the session events are the
        ones a pack most wants to react to: a message when somebody goes AFK, a greeting with their rank. So a
        pack's `events` may hold `{"event_name": "player_state", "listeners": [...]}` and nothing else (keys
        starting with "_" are comments). It replaces the listeners; the rest of the event is untouched.
        """
        event = self._events_by_name[event_name]
        extra = sorted(key for key in data if key not in ("event_name", "listeners") and not str(key).startswith("_"))
        if extra:
            raise ValueError(f"'{event_name}' is a built-in event: only its 'listeners' can be set "
                             f"(not {', '.join(extra)})")
        listeners = data.get("listeners") or []
        self._check_listeners(event_name, listeners,
                              {key: role.entity_type for key, role in event.roles.items()})
        if list(listeners) == event.listeners:
            return event.id
        await asyncio.to_thread(
            self.repository.upsert_event_type, self.server.id, event_name, event.event_displayname,
            event.event_entity_type.id if event.event_entity_type else None, event.event_data,
            event.event_override_name, event.description, event.is_active, event.dont_save,
            event.ignore_min_players, list(listeners),
        )
        event.set_listeners(listeners)
        return event.id

    async def manage_event_registry(self, data: Mapping[str, Any]) -> int:
        name = data.get("event_name") if isinstance(data, Mapping) else None
        if isinstance(name, str) and name in BUILTIN_EVENT_NAMES and name in self._events_by_name:
            return await self.set_builtin_listeners(name, data)
        # an event an admin turned off (the chat log) stays off when a pack or plugin registers it again without
        # naming is_active: the pack's own default would otherwise switch it back on. A pack that names it still wins.
        known = self._events_by_name.get(name) if isinstance(name, str) else None
        if known is not None and isinstance(data, Mapping) and "is_active" not in data:
            data = {**data, "is_active": known.is_active}
        prepared = self._prepare(data)
        name, fields, roles = prepared["name"], prepared["fields"], prepared["roles"]
        event_entity_type = prepared["event_entity_type"]

        existing = self._events_by_name.get(name)
        if existing is not None and existing.persisted_fields() == prepared["candidate"].persisted_fields():
            return existing.id   # same plugin reconnecting: nothing to do

        event_id = await asyncio.to_thread(
            self.repository.upsert_event_type, self.server.id, name, fields["event_displayname"],
            event_entity_type.id if event_entity_type else None,
            fields["event_data"],
            fields["event_override_name"], fields["description"], fields["is_active"], fields["dont_save"],
            fields["ignore_min_players"], fields["listeners"],
        )
        await asyncio.to_thread(
            self.repository.replace_event_roles, event_id, [(key, t.id) for key, t in roles.items()]
        )

        if existing is not None:
            event = existing
            event.event_displayname, event.event_data = fields["event_displayname"], fields["event_data"]
            event.event_override_name, event.description = fields["event_override_name"], fields["description"]
            event.is_active, event.event_entity_type = fields["is_active"], event_entity_type
            event.dont_save, event.ignore_min_players = fields["dont_save"], fields["ignore_min_players"]
            event.set_listeners(fields["listeners"])
        else:
            event = Event(event_id, name, event_entity_type=event_entity_type, **fields)
            self._add_event(event)
        event.set_roles(roles)
        self._resolve_overrides()
        return event_id

    # everything `register` accepts for an event, except its name
    EDITABLE = (
        "event_displayname", "event_entity_type", "event_data",
        "event_override_name", "description", "dont_save", "ignore_min_players", "is_active", "roles", "listeners",
    )

    async def edit_event(self, event_name: Any, patch: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """
        Change part of an existing event type (`edit` request), e.g. add one payload field or one role. `patch` is a
        JSON Merge Patch over the stored fields; the result is validated and saved like a `register`.
        """
        existing = self._events_by_name.get(event_name) if isinstance(event_name, str) else None
        if existing is None:
            raise ValueError(f"Unknown event '{event_name}' (use register to create it)")
        check_patch_keys(patch, self.EDITABLE, "event")
        if existing.builtin:
            if set(patch) - {"listeners"}:
                raise ValueError(f"'{event_name}' is a built-in event: only its 'listeners' can be changed")
            event_id = await self.set_builtin_listeners(existing.event_name, {"listeners": patch.get("listeners")})
            return event_id, existing.persisted_fields()
        merged = merge_patch(existing.persisted_fields(), patch)
        event_id = await self.manage_event_registry({"event_name": existing.event_name, **merged})
        return event_id, self._events_by_name[existing.event_name].persisted_fields()

    # ----------------------------------------------------------------------------------
    # Processing
    # ----------------------------------------------------------------------------------
    def _warn_once(self, key: tuple, message: str, *args: Any) -> None:
        if key in self._warned:
            return
        if len(self._warned) > 5000:
            self._warned.clear()
        self._warned.add(key)
        self.logger.warning(message, *args)

    async def _resolve_role(self, role: EventRole, raw: Any) -> tuple[Entity | None, bool]:
        """Find the entity a role value points to. Returns (entity or None, involves_a_bot)."""
        server = self.server
        entity_manager = server.entity_manager
        include_bot_players = bool(server.config.get("IncludeBotsPlayers", False))

        if role.entity_type.is_player:
            session = server.player_manager.find(raw)
            if session is not None:
                if session.is_bot and not include_bot_players:
                    return None, True
                return session.player, session.is_bot
            if isinstance(raw, str):
                unique_id = normalize_unique_id(raw)
                if unique_id is None:
                    return None, False          # STEAM_ID_PENDING / STEAM_ID_LAN / "0": would become one shared fake player
                is_bot = is_bot_id(unique_id)
                if is_bot and not include_bot_players:
                    return None, True
                # #737: a guess here ended because that player connected validated elsewhere - not them
                if server.player_manager.is_released(unique_id):
                    return None, False
                # player not connected through this server right now (late event): resolve by SteamID anyway
                return await entity_manager.get_or_create_entity(role.entity_type, unique_id), is_bot
            return None, False  # an unknown userid cannot be resolved

        return await entity_manager.get_or_create_entity(role.entity_type, raw), False

    async def fire_builtin(self, event_name: str, data: Mapping[str, Any], occurred_at: datetime | None = None) -> list[StatChange]:
        """
        Fire one of the daemon's own events (player_connect, period_end, award_given...). Never raises:
        a failing stat rule must not make a player's join or a period's close fail.

        No plugin push is waiting for a reply, so the notifications of its stat rules are sent to the game server on
        their own: {"method": "notify", "success": true, "notify": {"event": name, "notifications": [...]}}.

        While the ranking is paused (#753) it is processed as paused - a join, a rename, a spawn count nothing -
        except the events COUNTED_WHILE_PAUSED says carry what was earned before the pause.
        """
        paused = self.server.pause_in_effect() and event_name not in COUNTED_WHILE_PAUSED
        try:
            changes = await self.process_event(event_name, data, occurred_at=occurred_at, internal=True,
                                               paused=paused)
        except Exception:
            self.logger.exception("[%s] built-in event '%s' failed", self.server.short_name, event_name)
            return []
        await self._send_notifications(event_name, data, changes)
        return changes

    async def count_late(self, event_name: str, data: Mapping[str, Any]) -> None:
        """
        Count the stats of an event that MinPlayers held when it was processed, now that the minimum is reached
        (PeriodManager.count_waiting: the event that opened the map being played). Only its stats: its infos, its
        listeners, its row in the log and its periods were done then. Never raises, like fire_builtin.
        """
        try:
            changes = await self.process_event(event_name, data, internal=True, late=True)
        except Exception:
            self.logger.exception("[%s] could not count '%s' once MinPlayers was reached", self.server.short_name,
                                  event_name)
            return
        await self._send_notifications(event_name, data, changes)

    async def _send_notifications(self, event_name: str, data: Mapping[str, Any], changes: list[StatChange]) -> None:
        server = self.server
        if (not changes or not server.is_online or server.connection is None or not server.connection.handshake_sent
                or not server.entity_manager.stat_manager.has_notifications_for_event(event_name)):
            return
        try:
            notifications = await self.render_notifications(event_name, data, changes)
            if notifications and server.connection is not None:
                await server.connection.send({"method": "notify", "success": True,
                                              "notify": {"event": event_name, "notifications": notifications}})
        except Exception:
            self.logger.exception("[%s] could not send the notifications of '%s'", server.short_name, event_name)

    # ----------------------------------------------------------------------------------
    # player_manager.send_notification (#214)
    # ----------------------------------------------------------------------------------
    def send_notification(self, recipient: Any, message: Any) -> bool:
        """
        A chat message a rule sends itself: `player_manager.send_notification(player, '{green}You won the round')`.

        A rule's `notification` is sent when the rule changes its stat, to the roles of the event. This is for
        what that cannot say: a message to a player the event does not name (the item of a loop over
        `server.online_players`), or one that does not depend on a stat moving.

        `recipient` is `'broadcast'` (everybody), or a player: their SteamID, their userid, or a player as a rule
        reads one (a role, a loop item). `message` is sent as the expression wrote it, color tags included.

        It is SYNCHRONOUS, like every namespace function, and sends nothing itself: the message joins the
        event's queue and the queue goes to the game server in one notify frame once every rule of the event has
        run (process_event). So a rule never waits on the network, and a rule that fails after the call has
        still queued it, as a `set_entity_stat` it made has still happened.

        True when the message is on its way. False, rather than an error, for a player who is not on the server
        (a bot included: the plugin shows nothing to one), a null role, an empty message, and a message over
        the limits (MAX_RULE_NOTIFICATIONS_PER_SECOND, MAX_RULE_NOTIFICATION_BYTES) - a player who left
        mid-round must not fail the rule for everybody else. A recipient or a message of the wrong kind is a
        mistake in the pack and raises, which the rule engine logs once against the stat.
        """
        queue = _RULE_NOTIFICATIONS.get()
        if queue is None:
            raise ValueError("send_notification can only be called by a rule of an event")
        if not isinstance(message, str):
            raise ValueError(f"send_notification: the message must be a string, not {type(message).__name__} "
                             f"(str() makes one)")

        if isinstance(recipient, str) and recipient == "broadcast":
            kind, target_name = "broadcast", ""
        else:
            if recipient is None:
                return False                      # a role that did not resolve: nobody to send it to
            if isinstance(recipient, Mapping):
                # a role or the item of a loop over server.online_players, passed as it is
                player_type = self.server.entity_manager.player_entity_type
                player_code = player_type.code if player_type is not None else None
                if recipient.get("type") not in (None, player_code):
                    raise ValueError(f"send_notification: a '{recipient.get('type')}' was given where a player "
                                     f"or 'broadcast' is expected")
                recipient = recipient.get("target_name")
            if isinstance(recipient, bool) or not isinstance(recipient, (str, int)):
                raise ValueError("send_notification: the recipient is 'broadcast' or a player "
                                 "(a SteamID, a userid, a role)")
            session = self.server.player_manager.find(recipient)
            if session is None or session.is_bot:
                return False
            kind, target_name = "player", session.unique_id

        if not message.strip():
            return False
        if len(message) > MAX_RULE_NOTIFICATION_LENGTH:
            self._warn_once(("send_notification-length", queue.event_name),
                            "A rule of '%s' sent a notification over %d characters; truncating",
                            queue.event_name, MAX_RULE_NOTIFICATION_LENGTH)
            message = message[:MAX_RULE_NOTIFICATION_LENGTH]

        key = (target_name, message)
        if key in queue.seen:
            return True     # a "role": "this" rule broadcasting once per player: everybody reads it once
        item = {"recipient": kind, "target_name": target_name, "message": message}
        size = len(json.dumps(item, separators=(",", ":")))
        if queue.size + size > MAX_RULE_NOTIFICATION_BYTES or not self._notification_limiter.allow():
            self._warn_once(("send_notification-limit", queue.event_name),
                            "Rules of '%s' sent more notifications than a server may (%d a second, %d KiB an "
                            "event); the others are dropped", queue.event_name, MAX_RULE_NOTIFICATIONS_PER_SECOND,
                            MAX_RULE_NOTIFICATION_BYTES // 1024)
            return False
        queue.seen.add(key)
        queue.size += size
        queue.items.append(item)
        return True

    @staticmethod
    def note_stat_change(entity: Entity, stat_key: str, old: Any, new: Any) -> None:
        """A rule changed a stat that is not its own (EntityManager.set_entity_stat): its milestones count too."""
        queue = _RULE_NOTIFICATIONS.get()
        if queue is not None:
            queue.moved.append(StatChange(entity, stat_key, old, new))

    async def _send_rule_notifications(self, queue: _RuleNotifications) -> None:
        """
        The messages the rules of one event sent, in one frame: the same {"method": "notify"} the daemon's own
        events use, so a game plugin shows them with the PulseStats_OnNotify it already has.
        """
        server = self.server
        if not queue.items or not server.is_online or server.connection is None or not server.connection.handshake_sent:
            return
        try:
            await server.connection.send({"method": "notify", "success": True,
                                          "notify": {"event": queue.event_name, "notifications": queue.items}})
        except Exception:
            # a game server that stopped reading must not fail the event: its stats have already changed
            self.logger.exception("[%s] could not send the notifications the rules of '%s' sent",
                                  server.short_name, queue.event_name)

    async def process_event(
        self,
        event_name: str,
        data: Mapping[str, Any],
        seq: int | None = None,
        occurred_at: datetime | None = None,
        internal: bool = False,
        paused: bool = False,
        lag: float = 0.0,
        late: bool = False,
    ) -> list[StatChange]:
        # every stat its rules change was changed BY this event, which is what the main stat's log says (#363);
        # a period_end it fires on the way sets its own name and puts this one back
        token = STAT_CHANGE_REASON.set(event_name)
        paused_token = RANKING_PAUSED.set(paused)
        # `lag`: how long before its push the game server played it (EVENT_LAG). Not for the daemon's own events,
        # which happen now, even the ones a queued event fires on its way
        lag_token = EVENT_LAG.set(0.0 if internal else max(0.0, lag))
        try:
            return await self._process_event(event_name, data, seq, occurred_at, internal, paused, late)
        finally:
            EVENT_LAG.reset(lag_token)
            RANKING_PAUSED.reset(paused_token)
            STAT_CHANGE_REASON.reset(token)

    async def _process_event(
        self,
        event_name: str,
        data: Mapping[str, Any],
        seq: int | None,
        occurred_at: datetime | None,
        internal: bool,
        paused: bool = False,
        late: bool = False,
    ) -> list[StatChange]:
        """
        The whole pipeline of one event:
            validate -> resolve roles to entities -> buffer the raw event -> evaluate the stat rules
            (against a snapshot) -> apply the changes.
        Returns the stat changes (empty when nothing applied). Raises ValueError for an unknown event
        or an invalid payload; the caller reports that to the plugin.

        `paused`: the event was played while the ranking was paused (#753, sm_pulsestats_paused). It is state
        and nothing else: its info rules run (the map, the teams, who is the mother zombie) and so do its
        listeners (a chat line), but no stat rule, no badge, no stat a listener sets, no period opened or closed
        by it, and no row in the event log - which the website reads back to rebuild head-to-head numbers.

        `late`: only the stats of an event processed before, that MinPlayers held then (count_late).
        """
        server = self.server
        event = self._events_by_name.get(event_name)
        if event is None:
            raise ValueError(f"Unknown event '{event_name}'")
        if event.builtin and not internal:
            raise ValueError(f"'{event_name}' is fired automatically by `push player`, do not push it")
        if not event.is_active:
            return []
        if self.is_overridden(event):
            return []   # a mod's event replaces this one on this server

        config = server.config
        if server.disabled or config.get("Disable", False):
            return []

        payload = event.validate_payload(data)

        # IncludeBotsPlayers can be turned on while the server is running, and the bots already on it were
        # given no player entity when they connected. This is where that is noticed: a bot of a running map
        # becomes countable from the next event on, instead of needing a daemon restart (issue #95). The flag
        # is checked here rather than inside adopt_bots (#264): with nothing to adopt, which is every event on a
        # server without bots, the event pays for one set's truthiness and not for a coroutine.
        if server.player_manager.has_bots_to_adopt:
            await server.player_manager.adopt_bots()

        # ---- roles -> entities --------------------------------------------------------------
        participants: dict[str, Entity] = {}
        # #737, UnvalidatedPlayers 2: a role naming a client Steam has not validated (`ANON_<userid>`). The event
        # counts for everybody else it names; the rules read a stand-in in that role (the player type's initial
        # values) and what they move on it is thrown away with it. Not a participant: no stat, no info, no
        # event-log participant row, no period.
        standins: dict[str, Entity] = {}
        standin_changes: list[StatChange] = []
        involves_bot = False
        for key, role in event.roles.items():
            if role.entity_type.code == SERVER_ENTITY_TYPE:
                # a role of type 'server' is always THIS server (the server is an entity too)
                if server.entity is not None:
                    participants[key] = server.entity
                continue
            raw = payload.get(key)
            if raw is None:
                continue
            if role.entity_type.is_player:
                standin = server.player_manager.anonymous_standin(raw)
                if standin is not None:
                    standins[key] = standin
                    continue
            entity, is_bot = await self._resolve_role(role, raw)
            involves_bot = involves_bot or is_bot
            if entity is not None:
                participants[key] = entity

        if involves_bot and not config.get("IncludeBotsInvoled", False):
            return []

        occurred = occurred_at or from_unix(None)
        # ---- a stat pause of the panel (PeriodManager.holds_event): processed as paused, the periods still follow it
        held = not paused and self._held_by_stat_pause(event, payload, participants, occurred, standins)
        if held:
            RANKING_PAUSED.set(True)        # a listener's set_entity_stat counts nothing either (process_event resets it)
        stats_off = paused or held

        # ---- raw event log --------------------------------------------------------------------
        # `dont_save` (#253): the event is processed exactly as any other, its row is simply never written. The
        # events that fill `pulsestats_events` are the ones nobody reads back one by one (a chat line, a hit, a
        # shot), and what is built FROM them - the chat entity, the damage counters - is kept by the stats and
        # the periods. The seq is still accepted and flushed (`Server.last_seq`), so a reconnection does not
        # resend it and a later saved event keeps its place in the sequence.
        if not event.dont_save and not stats_off and not late:
            server.buffer_event(
                BufferedEvent(
                    server_id=server.id, event_type_id=event.id, seq=seq, data=payload, occurred_at=occurred,
                    # a server-typed role is always THIS server, which the event row's server_id already says:
                    # writing it again was one participant row per event, ~16% of them (#265). The event log
                    # puts it back when it is read (routes/events.py: with_server_roles).
                    participants={key: entity.id for key, entity in participants.items()
                                  if event.roles[key].entity_type.code != SERVER_ENTITY_TYPE},
                )
            )

        # ---- the rules: what they send with player_manager.send_notification waits until they are all done --
        notifications = _RuleNotifications(event.event_name)
        token = _RULE_NOTIFICATIONS.set(notifications)
        try:
            # ---- infos are state, not stats: they follow the game even below MinPlayers ------------------
            # (the players reconnect after a map change: map_start must still set server.infos.current_map)
            if not late:
                await server.entity_manager.info_manager.apply_event_rules(event, payload, participants)

            # ---- MinPlayers: still logged, but no stats while the server is (nearly) empty ----------------
            # (not for the period events: a weekly award given at midnight on an empty server still counts, and
            # not for an event whose type says `ignore_min_players` - a boss fight is a fight, #254)
            period_event = event.builtin and event.event_name in PERIOD_EVENT_NAMES
            # ...nor for a visit that ends: its seconds were played before, and whoever left last, on a server that
            # had just dropped below the minimum, lost the play time of their whole visit (and the badge it earns)
            exempt = (late or period_event or event.ignore_min_players
                      or (event.builtin and event.event_name == "player_disconnect"))
            # who counts is MinPlayersActive and MinPlayersBot: the players who are playing, and no bots by default
            below_minimum = not exempt and not server.min_players_state()[0]
            changes = [] if below_minimum or stats_off else self._apply_rules(event, payload, participants, standins,
                                                                           standin_changes)
            notifications.moved.extend(changes)     # after what the rules gave others, before what the listeners will
            # the infos worked out from stats (value_config.from_stats: a player's badge), for everybody the event
            # involved or moved whose values changed since theirs were last worked out (a rule's set_entity_stat
            # included) - and every time a player connects, so they get theirs even before they score, and a
            # setting or a badge's threshold changed since their last visit counts
            # what they changed, for the infos' own notifications (#779: a badge earned). Not at a connection: what
            # is worked out again then (a threshold edited since their last visit) was not earned now
            info_changes: list[tuple[Entity, Any, Any, Any]] = []
            if not stats_off:
                recheck = "player_connect" in (event.event_name, event.event_override_name)
                await server.entity_manager.info_manager.apply_from_stats(
                    [*participants.values(), *(change.entity for change in notifications.moved)], event.event_name,
                    recheck=recheck, changes=None if recheck else info_changes)
            # what the event does on its own (#497): after the stats, so a listener reads what the event left
            if event.parsed_listeners and not late:
                self._run_listeners(event, payload, participants, standins)
            # the stats' own notifications (milestones): after the listeners, so a milestone reads what they left too
            if notifications.moved:
                try:
                    self._queue_stat_notifications(event, payload, participants, notifications.moved, standins,
                                                   standin_changes)
                except Exception:
                    # a message must never cost the event: its stats have changed and are kept
                    self.logger.exception("[%s] could not render the stat notifications of '%s'",
                                          server.short_name, event.event_name)
            # ...then the infos' own (#779): "Alice just earned the Veteran badge"
            if info_changes:
                try:
                    self._queue_info_notifications(event, payload, participants, info_changes, standins,
                                                   standin_changes)
                except Exception:
                    self.logger.exception("[%s] could not render the info notifications of '%s'",
                                          server.short_name, event.event_name)
        finally:
            _RULE_NOTIFICATIONS.reset(token)
        # before the periods: a period_end this event closes sends its own messages, and they read after these
        await self._send_rule_notifications(notifications)

        # ---- periods: count the stat changes, then open/close the periods bound to this event ------------------
        for change in changes:
            server.count_stat_change(change.entity, change.stat_key, change.old_value, change.new_value)
        # ...and what they did against each entity of the event that keeps a breakdown by event (a boss, #776): every
        # change it made, the ones a rule gave with set_entity_stat (a boss kill's points, given by the humans team's
        # loop) and its listeners' too
        server.count_event_breakdowns(event.event_name, participants, notifications.moved, occurred)
        # not for an event of the pause either: a map or a round played during it is no period of the ranking
        if not period_event and not late:       # a period event: fired by the period manager itself, it could loop
            if paused:
                server.period_manager.note_paused_event(event.event_name, participants)
            else:
                await server.period_manager.handle_event(event.event_name, participants, occurred,
                                                         payload if below_minimum and not stats_off else None)
        return EventChanges(changes, standins, standin_changes) if standins else changes

    def _held_by_stat_pause(self, event: Event, payload: Mapping[str, Any], participants: dict[str, Entity],
                            occurred: datetime, standins: Mapping[str, Entity] | None = None) -> bool:
        """
        Whether a stat pause of the panel holds this event (PeriodManager.holds_event). A period event is held when
        the period it is about is a paused one (the close of the paused map gives nothing, the close of the week
        it is played in gives its awards), and the built-ins that carry seconds earned before (a disconnect) are
        not held: the seconds of the pause are already left out of them (Server.sync_stats_hold).

        A pause with a condition holds the events its condition is true for: it reads what a stat rule reads
        (event.*, the roles, server.*, config.*, now), built once for the event. One that fails to evaluate
        holds nothing, so a typo never stops the stats.
        """
        manager = self.server.period_manager
        context: dict[str, Any] | None = None

        def check(rule: Any) -> bool:
            nonlocal context
            if context is None:
                context = self._pause_context(event, payload, participants, standins)
            try:
                return Evaluator.evaluate_condition(rule.condition, context)
            except Exception as e:  # noqa: BLE001 - a broken condition holds nothing, and the stats go on
                self.logger.warning("[%s] the condition of stat pause '%s' could not be evaluated on '%s': %s",
                                    self.server.short_name, rule.name, event.event_name, e)
                return False

        if event.builtin and event.event_name in PERIOD_EVENT_NAMES:
            kind, started = payload.get("period_kind"), payload.get("period_started_at")
            if not isinstance(kind, str) or not isinstance(started, (int, float)):
                return False
            target = payload.get("period_scope") or None
            scope_type = self.server.entity_manager.get_entity_type(code=payload.get("period_scope_type") or "")
            scope = scope_type.get_entity_by_targetname(target) if scope_type is not None and target else None
            return (manager.pause_rule_for(kind, target, from_unix(started), check)
                    or manager.scope_pause(kind, scope)) is not None
        if event.builtin and event.event_name in COUNTED_WHILE_PAUSED:
            return False
        return manager.holds_event(event.event_name, participants, occurred, check) is not None

    def _pause_context(self, event: Event, payload: Mapping[str, Any], participants: dict[str, Entity],
                       standins: Mapping[str, Entity] | None) -> dict[str, Any]:
        """What a stat pause's condition reads: the context of a stat rule, without the callable namespaces."""
        server = self.server
        resolver = ContextResolver({"now": now_ts()})
        resolver.add_object("event", {"name": event.event_name, **payload})
        standin_contexts = _standin_contexts(standins)
        for key in event.roles:
            resolver.add_object(key, participants[key] if key in participants else standin_contexts.get(key))
        resolver.add_object("server", server)
        resolver.add_object("config", server.config.to_context())
        return {**resolver.build(), "variables": {}}

    def _run_listeners(self, event: Event, payload: dict[str, Any], participants: dict[str, Entity],
                       standins: Mapping[str, Entity] | None = None) -> None:
        """
        The event's own listeners (#497, event/listeners.py), in order. Each one has its own `variables`; a
        listener that fails is logged once and the next one still runs, the way one stat's rule failing does not
        stop the others. What they send joins the event's notify frame (send_notification).
        """
        server = self.server
        resolver = ContextResolver({"now": now_ts()})
        resolver.add_object("event", {"name": event.event_name, **payload})
        standin_contexts = _standin_contexts(standins)
        for key in event.roles:
            resolver.add_object(key, participants[key] if key in participants else standin_contexts.get(key))
        resolver.add_object("server", server)
        resolver.add_object("config", server.config.to_context())
        for namespace, functions in server.namespaces.items():
            resolver.add_object(namespace, functions)
        base = resolver.build()
        if any(listener.reads_online_players for listener in event.parsed_listeners):
            load_online_players(base)

        for index, listener in enumerate(event.parsed_listeners):
            context = {**base, "variables": {}}
            try:
                if not Evaluator.evaluate_condition(listener.enabled, context):
                    continue
                for name, value in listener.variables.items():
                    matched, result = evaluate_listener_value(value, context)
                    if matched:
                        context["variables"][name] = result
                for value in listener.run:
                    evaluate_listener_value(value, context)
                if not listener.notification or not Evaluator.evaluate_condition(listener.notification_enabled,
                                                                                 context):
                    continue
                for recipient, template in listener.notification.items():
                    if not Evaluator.evaluate_condition(listener.recipient_enabled.get(recipient, 1), context):
                        continue
                    target = "broadcast" if recipient == "broadcast" else context.get(recipient)
                    if target is None:
                        continue            # a role that did not resolve: nobody to send it to
                    template = self._message_template(template, context, event.event_name)
                    if template is None:
                        continue                    # a named message this server has no text for (or no case of applies)
                    message = TEMPLATE_TOKEN.sub(
                        lambda match, token_context=context: self._format_template_token(
                            match.group(1), token_context, event.event_name),
                        template,
                    )
                    self.send_notification(target, message)
            except (EvaluationError, ValueError, TypeError, ArithmeticError) as e:
                self._warn_once(("listener", event.event_name, index, str(e)), "[%s] listener %d of '%s': %s",
                                server.short_name, index, event.event_name, e)

    def _apply_rules(self, event: Event, payload: dict[str, Any], participants: dict[str, Entity],
                     standins: Mapping[str, Entity] | None = None,
                     standin_changes: list[StatChange] | None = None) -> list[StatChange]:
        server = self.server
        rules = server.entity_manager.stat_manager.rules_for_event(event.event_name)
        if not rules:
            return []

        # Context every expression sees: event.*, <role>.* (attacker.stats.kills ...), server.*, config.*, now
        resolver = ContextResolver({"now": now_ts()})
        resolver.add_object("event", {"name": event.event_name, **payload})
        # the declared roles, null where one did not resolve - the same contract the notifications get, so
        # `"if": "victim and victim.stats.skill > 0"` reads the same in a rule as in a template. An unvalidated
        # client counted around (#737) reads as its stand-in: a kill's skill formula still has a victim to read.
        standin_contexts = _standin_contexts(standins)
        for key in event.roles:
            resolver.add_object(key, participants[key] if key in participants else standin_contexts.get(key))
        resolver.add_object("server", server)
        resolver.add_object("config", server.config.to_context())
        # the server's own managers, callable from this rule and from nowhere a value is merely READ:
        # see Server.namespaces and Evaluator.NAMESPACE_FUNCTIONS
        for namespace, functions in server.namespaces.items():
            resolver.add_object(namespace, functions)
        context = {**resolver.build(), "variables": {}}
        if any(rule.reads_online_players for _definition, rule in rules):
            # the players a loop goes through are part of the snapshot too: built now, before a rule's
            # `entity_manager.set_entity_stat` moves one of them, rather than when the loop first opens them
            load_online_players(context)

        # ---- phase 1: evaluate EVERY rule against the same snapshot ---------------------------------
        # This is what makes `attacker.stats.skill` / `victim.stats.skill` formulas fair: both sides are
        # computed from the values BEFORE the event, whatever order the stats are in.
        pending: list[tuple[Entity, Any, Any, Any, dict, dict[str, str], Any, dict[str, Any]]] = []
        # `this` of a rule, built once per entity for the whole event. Every rule reads the values from before
        # the event, so the context of an entity is the same for all of them - and building it (every stat and
        # info of the type, the entity infos expanded) was most of the daemon's CPU: a css_default kill runs
        # dozens of rules on the same two players, and each one rebuilt both contexts from scratch. The roles'
        # own contexts, built just above, are the first entries.
        this_contexts: dict[int, dict[str, Any]] = {}
        for key in event.roles:
            participant = participants.get(key)
            if callable(getattr(participant, "to_context", None)) and isinstance(context.get(key), dict):
                this_contexts[id(participant)] = context[key]
        for definition, rule in rules:
            standin = (standins or {}).get(rule.role) if rule.role else None
            if standin is not None and definition.entity_type.is_player:
                # #737: the rule of an unvalidated client counted around runs on its stand-in - the victim's loss
                # of a kill is the attacker's gain worked out here - and what it moves goes nowhere (phase 2)
                rule_context = {**context, "this": context[rule.role]}
                try:
                    operations = definition.value_resolver.evaluate_rule(rule, rule_context)
                except EvaluationError as e:
                    self.logger.debug("Stat '%s' on '%s' for an unvalidated client: %s", definition.stat_key,
                                      event.event_name, e)
                    continue
                for operation, operand in operations:
                    pending.append((standin, definition, operation, operand, rule_context, rule.notification,
                                    rule.notification_enabled, rule.recipient_enabled))
                continue
            try:
                targets = self.resolve_rule_targets(event, rule, definition.entity_type, participants)
            except ValueError as e:
                self._warn_once((event.event_name, definition.stat_key, str(e)), "Stat '%s': %s", definition.stat_key, e)
                continue

            for entity in targets:
                this_context = this_contexts.get(id(entity))
                if this_context is None:
                    this_context = this_contexts[id(entity)] = entity.to_context()
                rule_context = {**context, "this": this_context}
                if rule.role == "this":
                    # one variables scope per player, otherwise the 2nd player fails with "Duplicate variable"
                    rule_context["variables"] = dict(context["variables"])
                try:
                    operations = definition.value_resolver.evaluate_rule(rule, rule_context)
                except EvaluationError as e:
                    self._warn_once((event.event_name, definition.stat_key, str(e)), "Stat '%s' on '%s': %s",
                                    definition.stat_key, event.event_name, e)
                    continue
                for operation, operand in operations:
                    pending.append((entity, definition, operation, operand, rule_context, rule.notification,
                                    rule.notification_enabled, rule.recipient_enabled))

        # ---- phase 2: apply -------------------------------------------------------------------------------
        changes: list[StatChange] = []
        standin_ids = {id(standin) for standin in (standins or {}).values()}
        for entity, definition, operation, operand, rule_context, notification, notification_enabled, recipient_enabled in pending:
            old = entity.get_stat_value(definition.stat_key)
            try:
                new = definition.handle_operation(operation, old, operand)
                new = definition.apply_limits(new, rule_context)
            except (ValueError, EvaluationError, TypeError, ArithmeticError) as e:
                self._warn_once((event.event_name, definition.stat_key, str(e)), "Stat '%s' on '%s': %s",
                                definition.stat_key, event.event_name, e)
                continue
            # An unchanged value is not a change, except on the first event that gives the entity this stat:
            # a stat with no row is absent from the leaderboards and the ranks, so the first one is stored
            # (and reported) even when it equals the initial value. Documented in docs/guides/.
            if new == old and definition.stat_key in entity.stats:
                continue
            if id(entity) in standin_ids:
                # a stand-in (#737): moved for the messages to read, never stored, logged or counted in a period
                entity.set_stat_value(definition.stat_key, new, mark_dirty=False)
                if standin_changes is not None:
                    standin_changes.append(StatChange(entity, definition.stat_key, old, new, notification,
                                                      notification_enabled, recipient_enabled))
                continue
            entity.set_stat_value(definition.stat_key, new)
            changes.append(StatChange(entity, definition.stat_key, old, new, notification,
                                      notification_enabled, recipient_enabled))
        return changes
