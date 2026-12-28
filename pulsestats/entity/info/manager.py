"""
entity/info/manager.py

Owns the INFO DEFINITIONS of one server. Infos are descriptive attributes (a weapon's slot, a map's
display name) as opposed to stats, which events change.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.resolvers.ContextResolver import ContextResolver, load_online_players
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.utils.common import check_patch_keys, merge_patch, validate_data
from pulsestats.utils.common import now_ts

# a ladder's from_stats and nothing else (EntityManager.badge_ladders)
_PLAIN_LADDER = re.compile(r"entity_manager\.highest_earned\(\s*['\"][A-Za-z0-9_]+['\"]\s*,\s*stats\s*\)")

if TYPE_CHECKING:
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityManager import EntityManager


class EntityInfoManager:
    def __init__(self, entity_manager: EntityManager):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.entity_manager = entity_manager
        self.event_index: dict[str, list[tuple[EntityInfoDefinition, Any]]] = {}
        self._warned: set[tuple[str, str, str]] = set()
        # the badges of the players who are offline have to be read again (refresh_ladders): at the start, and
        # whenever a ladder, or what the players hold, changed without an event of theirs
        self.ladders_stale = True

    def fetch_definitions(self) -> None:
        rows = self.entity_manager.repository.load_info_definitions(self.entity_manager.server.id)
        for row in rows:
            entity_type = self.entity_manager.get_entity_type(code=row["entity_type_code"])
            if entity_type is None:
                self.logger.warning("Info '%s' belongs to unknown entity type '%s'", row["info_key"], row["entity_type_code"])
                continue
            try:
                candidate = EntityInfoDefinition(
                    id=row["id"], info_key=row["info_key"], display_name=row["display_name"],
                    description=row["description"], value_type=row["value_type"],
                    default_value=row["default_value"], is_hidden=row["is_hidden"],
                    value_config=row.get("value_config"),
                )
                self._bind_value_entity_type(candidate)
                entity_type.add_or_modify_entity_info(
                    id=row["id"], info_key=row["info_key"], display_name=row["display_name"],
                    description=row["description"], value_type=row["value_type"],
                    default_value=row["default_value"], is_hidden=row["is_hidden"],
                    value_config=row.get("value_config"),
                )
                entity_type.infos[row["info_key"]].set_value_entity_type(candidate.value_entity_type)
            except ValueError as e:
                self.logger.error("Skipping invalid info definition '%s': %s", row["info_key"], e)
        self.rebuild_index()

    @staticmethod
    def normalize(data: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(data)
        if "entity_type" not in data and "entity_type_code" in data:
            data["entity_type"] = data.pop("entity_type_code")
        return data

    async def manage_info_registry(self, data: Mapping[str, Any]) -> int:
        data = self.normalize(data)
        data = dict(data)
        legacy_registration = "value_config" not in data
        extra = data.get("value_config")
        if (isinstance(extra, Mapping) and "type" not in extra and "initial" not in extra
                and "value_type" in data and "default_value" in data):
            # a type + default registration with only settings beside it (`{"section": "general"}`, the category it
            # is shown in): the settings are laid over it like the type and default are
            legacy_registration = True
            data["value_config"] = {"type": data["value_type"], "initial": data["default_value"], **extra}
        if legacy_registration and "value_config" not in data:
            if "value_type" not in data or "default_value" not in data:
                raise ValueError("Info needs 'value_config' or both 'value_type' and 'default_value'")
            data["value_config"] = {"type": data["value_type"], "initial": data["default_value"]}
        value_config = data["value_config"]
        if not isinstance(value_config, Mapping) or "type" not in value_config or "initial" not in value_config:
            raise ValueError("value_config must be an object with 'type' and 'initial' keys")
        data["value_type"], data["default_value"] = value_config["type"], value_config["initial"]
        validate_data(EntityInfoDefinition.FIELDS, data)

        em = self.entity_manager
        entity_type = em.get_entity_type(code=data["entity_type"])
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{data['entity_type']}', register it first")

        info_key = data["info_key"]
        existing = entity_type.infos.get(info_key)
        if legacy_registration and existing is not None:
            # type + default carry no rules: a plugin registering them on every connect must not erase the stored ones
            value_config = {**existing.value_config, **value_config}
        fields = {
            "display_name": data["display_name"],
            "description": data.get("description"),
            "value_type": data["value_type"],
            "default_value": data["default_value"],
            "value_config": dict(value_config),
            # kept when the pack or plugin leaves it out, as a stat's (an admin hid it in the panel)
            "is_hidden": data.get("is_hidden", existing.is_hidden if existing is not None else False),
        }

        candidate = EntityInfoDefinition(0, info_key, entity_type=None, **fields)
        self._bind_value_entity_type(candidate)
        if existing is not None and existing.persisted_fields() == candidate.persisted_fields():
            return existing.id

        definition_id = await asyncio.to_thread(
            em.repository.upsert_info_definition, em.server.id, entity_type.id, info_key,
            fields["display_name"], fields["description"], candidate.value_type_str,
            candidate.default_value, fields["is_hidden"], candidate.value_config,
        )
        entity_type.add_or_modify_entity_info(id=definition_id, info_key=info_key, **fields)
        entity_type.infos[info_key].set_value_entity_type(candidate.value_entity_type)
        self.rebuild_index()
        return definition_id

    def _bind_value_entity_type(self, definition: EntityInfoDefinition) -> None:
        code = definition.value_entity_type_code
        if code is None:
            return
        entity_type = self.entity_manager.get_entity_type(code=code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{code}' referenced by info value type")
        definition.set_value_entity_type(entity_type)

    async def edit_info(self, entity_type_code: Any, info_key: Any, patch: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """Same as EntityStatManager.edit_stat() for an info definition."""
        entity_type = self.entity_manager.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{entity_type_code}'")
        existing = entity_type.infos.get(info_key)
        if existing is None:
            raise ValueError(f"Unknown info '{entity_type.code}.{info_key}' (use register to create it)")
        check_patch_keys(patch, EntityInfoDefinition.UPDATABLE, "info")
        merged = merge_patch(existing.persisted_fields(), patch)
        if "value_config" in patch:
            config = merged.get("value_config")
            if not isinstance(config, Mapping) or "type" not in config or "initial" not in config:
                raise ValueError("value_config must be an object with 'type' and 'initial' keys")
            merged["value_type"], merged["default_value"] = config["type"], config["initial"]
        elif "value_type" in patch or "default_value" in patch:
            if "value_type" not in merged or "default_value" not in merged:
                raise ValueError("value_type and default_value cannot be removed from an info")
            merged["value_config"] = {**existing.value_config, "type": merged["value_type"], "initial": merged["default_value"]}
        definition_id = await self.manage_info_registry({"entity_type": entity_type.code, "info_key": existing.info_key, **merged})
        return definition_id, entity_type.infos[existing.info_key].persisted_fields()

    def rebuild_index(self) -> None:
        index: dict[str, list[tuple[EntityInfoDefinition, Any]]] = {}
        for entity_type in self.entity_manager.entity_types.values():
            for definition in entity_type.infos.values():
                for event_name, rules in definition.value_resolver.event_rules.items():
                    index.setdefault(event_name, []).extend((definition, rule) for rule in rules)
        self.event_index = index

    def rules_for_event(self, event_name: str) -> list[tuple[EntityInfoDefinition, Any]]:
        return self.event_index.get(event_name, [])

    async def apply_event_rules(self, event: Any, payload: Mapping[str, Any], participants: Mapping[str, Entity]) -> None:
        rules = self.rules_for_event(event.event_name)
        if not rules:
            return

        # Same contract as EventManager._apply_rules(): every rule reads the values from before the event, then
        # they are applied. The blocks of one event share their variables.
        resolver = ContextResolver({"now": now_ts()})
        resolver.add_object("event", {"name": event.event_name, **payload})
        # every declared role, null where one did not resolve (a world death, an untracked bot), as a stat rule
        # has them: `victim and ...` failed here with "Undefined variable key" and the info was not updated
        for key in event.roles:
            resolver.add_object(key, participants.get(key))
        resolver.add_object("server", self.entity_manager.server)
        resolver.add_object("config", self.entity_manager.server.config.to_context())
        # an info rule may call the managers too, like a stat rule (Server.namespaces)
        for namespace, functions in self.entity_manager.server.namespaces.items():
            resolver.add_object(namespace, functions)
        context = {**resolver.build(), "variables": {}}
        if any(rule.reads_online_players for _definition, rule in rules):
            load_online_players(context)      # the values from before the event, as in EventManager._apply_rules

        pending: list[tuple[Entity, EntityInfoDefinition, Any, Any]] = []
        for definition, rule in rules:
            try:
                targets = self.entity_manager.server.event_manager.resolve_rule_targets(
                    event, rule, definition.entity_type, participants
                )
            except ValueError as e:
                self._warn_once(event.event_name, definition.info_key, str(e))
                continue

            for entity in targets:
                rule_context = {**context, "this": entity.to_context()}
                if rule.role == "this":
                    # one variables scope per player, otherwise the 2nd player fails with "Duplicate variable"
                    rule_context["variables"] = dict(context["variables"])
                try:
                    operations = definition.value_resolver.evaluate_rule(rule, rule_context)
                except (ValueError, EvaluationError, TypeError, ArithmeticError) as e:
                    self._warn_once(event.event_name, definition.info_key, str(e))
                    continue
                pending.extend((entity, definition, operation, operand) for operation, operand in operations)

        for entity, definition, operation, operand in pending:
            try:
                old = entity.get_info_value(definition.info_key)
                value = definition.handle_operation(operation, old, operand)
                value = await self.entity_manager.check_info_value(definition, value)
                if value != old and entity.set_info_value(definition.info_key, value):
                    server = self.entity_manager.server
                    server.period_manager.count_info_change(entity, definition.info_key, old, value)
                    await server.player_manager.note_info_change(entity, definition.info_key, value)
            except (ValueError, TypeError, ArithmeticError) as e:
                self._warn_once(event.event_name, definition.info_key, str(e))

    async def apply_from_stats(self, entities: Any, event_name: str = "", recheck: bool = False,
                               changes: list[tuple[Any, Any, Any, Any]] | None = None) -> None:
        """
        The infos worked out from an entity's own stats (`value_config.from_stats`), for the entities an event
        involved or changed: a player's badge follows their skill. Written like an event rule's change - counted
        in the periods, announced to the plugin - and only when it is different.

        An entity whose stats (and infos, for a `from_stats` that reads them) are what they were the last time this
        worked them out is skipped: an event that hit a player without moving any of their numbers has nothing new
        for their badge, and working it out again for every participant of every event was a fifth to a third of
        the event's cost. Any change counts, whoever made it (a rule, a plugin's push, a reset, an import, an
        admin's edit), and so does a new definition of the type. What it cannot see - a setting, the badges' own
        thresholds, the clock - is read again at the entity's next change, or at once with `recheck` (a player who
        connects).

        `changes` collects what it changed, `(entity, definition, old, new)`: the infos' own notifications read them
        (#779, EventManager._queue_info_notifications).
        """
        server = self.entity_manager.server
        config = None
        seen: set[int] = set()
        for entity in entities:
            if entity is None or id(entity) in seen:
                continue
            seen.add(id(entity))
            definitions = [definition for definition in entity.type.infos.values() if definition.from_stats is not None]
            if not definitions:
                continue
            reads_infos = any(definition.from_stats_reads_infos for definition in definitions)
            if not recheck and entity.from_stats_key == _from_stats_key(entity, reads_infos):
                continue
            if config is None:
                config = server.config.to_context()
            # a ladder reads other entities: `entity_manager.highest_earned('badge', stats)`
            context = {**entity.to_context(), "config": config, "now": now_ts(), "variables": {},
                       **server.namespaces}
            for definition in definitions:
                try:
                    matched, value = definition.value_resolver.evaluate_operand(definition.from_stats, context)
                    if not matched:
                        continue
                    old = entity.get_info_value(definition.info_key)
                    # nothing reached (no badge left that the player has earned): the info is empty again, which is
                    # not a target name an entity info could otherwise take
                    if definition.value_type is ValueType.ENTITY and value in ("", None):
                        value = ""
                    else:
                        value = await self.entity_manager.check_info_value(definition, value)
                    if value != old and entity.set_info_value(definition.info_key, value):
                        server.period_manager.count_info_change(entity, definition.info_key, old, value)
                        await server.player_manager.note_info_change(entity, definition.info_key, value)
                        if changes is not None:
                            changes.append((entity, definition, old, value))
                except (ValueError, EvaluationError, TypeError, ArithmeticError) as e:
                    self._warn_once(event_name or "from_stats", definition.info_key, str(e))
            entity.from_stats_key = _from_stats_key(entity, reads_infos)    # after its own writes: nothing to redo

    async def refresh_worked_out(self) -> None:
        """
        Work the `from_stats` infos of every held entity out again, but the players' (theirs follow their events and
        their connection): a pack just loaded may define one, and a map nobody plays has no event to get it from.
        """
        for entity_type in list(self.entity_manager.entity_types.values()):
            if not entity_type.is_player and any(one.from_stats is not None for one in entity_type.infos.values()):
                await self.apply_from_stats(list(entity_type.entities.values()), recheck=True)

    async def refresh_ladders(self) -> int:
        """
        Give every player the rung they have earned on every ladder (EntityManager.badge_ladders), the offline ones
        too: a badge added, moved or removed, stats imported or reset, all of it reached a player only when they
        came back, and until then they were missing from the badge's page. Does nothing unless `ladders_stale`; the
        flush loop calls it after a flush, so what the database holds is current. Nothing is announced: nobody
        earned anything now. Returns how many offline players changed.
        """
        if not self.ladders_stale:
            return 0
        self.ladders_stale = False
        try:
            return await self._refresh_ladders()
        except Exception:
            self.ladders_stale = True            # the next flush tries again
            raise

    async def _refresh_ladders(self) -> int:
        em = self.entity_manager
        ladders = em.badge_ladders()
        if not ladders:
            return 0
        player_type = em.player_entity_type
        await self.apply_from_stats(list(player_type.entities.values()), recheck=True)     # the ones in memory
        changed = 0
        for definition, ladder in ladders:
            # only the plain ladder can be worked out from the stored stats: any other expression may read what only
            # a loaded player has, and waits for them to connect
            if not _PLAIN_LADDER.fullmatch(str(definition.value_config.get("from_stats") or "").strip()):
                continue
            keys = {rung.get_info_value("stat") if "stat" in ladder.infos else None
                    for rung in list(ladder.entities.values())}
            stats = {one.id: one for one in (player_type.stats.get(key or "skill") for key in keys)
                     if one is not None and not one.is_derived}
            changes = await asyncio.to_thread(self._ladder_changes, player_type, definition, ladder, stats)
            # who was loaded meanwhile had theirs worked out on the way in
            changes = [(entity_id, value) for entity_id, target, value in changes
                       if target not in player_type.entities]
            if changes:
                await asyncio.to_thread(em.repository.set_info_values, definition.id, changes)
                changed += len(changes)
                self.logger.info("[%s] '%s' worked out again for %d offline player(s)", em.server.short_name,
                                 definition.info_key, len(changes))
        return changed

    def _ladder_changes(self, player_type: Any, definition: Any, ladder: Any,
                        stats: dict[int, Any]) -> list[tuple[int, str, str]]:
        """(entity id, target name, rung) of every stored player who is not on the rung their stats have earned."""
        em = self.entity_manager
        players, values = em.repository.load_ladder_players(player_type.id, definition.id, list(stats))
        initial = {one.stat_key: one.initial_value for one in stats.values()}
        found = []
        for row in players:
            held = dict(initial)
            for stat_id, value in values.get(row["id"], {}).items():
                held[stats[stat_id].stat_key] = value
            earned = em.highest_earned(ladder.code, held)
            if earned != (row["info_value"] or definition.default_value or ""):
                found.append((row["id"], row["target_name"], earned))
        return found

    def _warn_once(self, event_name: str, info_key: str, message: str) -> None:
        key = (event_name, info_key, message)
        if key in self._warned:
            return
        if len(self._warned) > 5000:
            self._warned.clear()
        self._warned.add(key)
        self.logger.warning("Info '%s' on event '%s': %s", info_key, event_name, message)

    def populate_entity(self, entity: Entity, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            definition = entity.type.get_info_by_id(row["info_id"])
            if definition is None:
                continue
            value = row["info_value"]
            if not definition.check_value(value):
                try:
                    value = definition.value_type.coerce(value)
                except ValueError:
                    value = definition.default_value
            entity.add_info(definition, value)


def _from_stats_key(entity: Entity, reads_infos: bool) -> tuple[int, int | None, int]:
    """What `apply_from_stats` compares: the entity's stats, its infos when a from_stats reads them, its type."""
    return entity.stats_version, entity.infos_version if reads_infos else None, entity.type.definitions_version
