"""
api/web/activity.py

The Activity tab of a server's page: its event log told as sentences - who joined, who killed whom, which map was
nominated - instead of the raw rows of routes/events.py.

What each event says is a config key, `activity.<group>.<event>`, so a pack words its own events and a server changes
or hides them (an empty one) on its Configuration page:

    "activity.kills.player_death": "{attacker} killed {victim} with {weapon}{' (headshot)' if event.headshot else ''} || {victim} died"

* `{attacker}`, a role of the event, is that entity, drawn as a link to its page;
* `{...}` anything else is an expression on `event` and the roles, as in a chat message;
* `||` separates versions: the first one whose roles all took part is used, and one that names the same entity twice (a
  suicide told as a kill) is passed over. None that fits: the event is not told.

What "View more" opens under a sentence is told the same way:

    "activity_more.boss_dead": "Lasted: {format_duration(event.duration)} | Health: {event.max_health or ''}"
    "activity_list.boss_dead": "boss_fight_end: {attacker}: {event.hits} hits"

`activity_more.<event>` is its facts, `label: value` with `|` between them, a value that is empty or cannot be read left
out. `activity_list.<event>` is a line for every event of another kind logged with it (within LIST_SECONDS) about the
same things: the hitters of a boss fight. An event that opens or closes a period (a map, a round) has that period's
numbers and best players besides (routes/events.py).

The group is the filter it is under (kills, joins, maps...). An event the pack says nothing about is left out. Which
filters there are, in which order, their names and pictures, and which events are drawn as a banner is the pack's too:

    "activity_groups": "bosses: Bosses, boss | kills: Kills, kill"
    "activity_banners": "map_start"
    "activity_notify": "all"

`activity_notify` is the events a server's overview pops up as they happen, for whoever has it open: `all` of the ones
the tab tells, or their names.

A group left out of `activity_groups` comes after the ones in it. DEFAULTS is what a pack loaded before it said any of
this gets: the joins it never had a word on.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pulsestats.Constants import HIDDEN_PLAYER_NAME, SERVER_ENTITY_TYPE
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator

PREFIX = "activity."
MORE = "activity_more."
LIST = "activity_list."
GROUPS = "activity_groups"
BANNERS = "activity_banners"
NOTIFY = "activity_notify"
LIST_SECONDS = 10
# the search's "who did it" and "to whom": the roles the packs give the two sides of an event
DOER_ROLES = ("attacker", "player")
TARGET_ROLES = ("victim",)
MORE_DEFAULTS = {
    "player_disconnect": "Played: {format_duration(event.playtime) if event.playtime else ''} | "
                         "AFK: {format_duration(event.afk_time) if event.afk_time else ''} | "
                         "Spectating: {format_duration(event.spec_time) if event.spec_time else ''} | "
                         "Rank: {concat('#', event.rank) if event.rank else ''}",
    "player_connect": "Rank: {concat('#', event.rank) if event.rank else ''}",
}
DEFAULTS = {
    "activity.joins.player_connect": "{player} joined",
    "activity.joins.player_disconnect": "{player} left{concat(' after ', format_duration(event.session_time)) if event.session_time else ''}",
    "activity.joins.player_changename": "{player} was called {event.oldname}",
}
_DEFAULT_BANNERS = "map_start"
_TOKEN = re.compile(r"\{([^{}]+)\}")


def sentences(server: Any) -> dict[str, tuple[str, str]]:
    """event name -> (group, its sentence), of the events this server has: the config's, else the defaults."""
    own = {key: value for key, value in server.config.merged().items() if isinstance(key, str) and key.startswith(PREFIX)}
    config = {**DEFAULTS, **own}
    # a server's word wins over the default for the same event, whatever group it files it under
    config = {key: value for key, value in config.items() if key not in DEFAULTS or key in own
              or not any(other.endswith("." + key.rpartition(".")[2]) for other in own)}
    known = {event.event_name for event in server.event_manager.events.values() if not event.dont_save}
    told = {}
    for key, value in config.items():
        group, _, name = key[len(PREFIX):].partition(".")
        if name in known and isinstance(value, str) and value.strip():
            told[name] = (group, value)
    return told


def groups_of(server: Any, told: Mapping[str, tuple[str, str]]) -> list[dict[str, str]]:
    """
    The filters of the tab, in the pack's order: {"group", "name", "icon"} of every group an event of `told` is in.
    `activity_groups` is `group: name, icon` with `|` between them; a group it does not name comes last, by its key.
    """
    used = {group for group, _sentence in told.values()}
    value = server.config.get(GROUPS, "")
    tabs: dict[str, dict[str, str]] = {}
    for one in value.split("|") if isinstance(value, str) else ():
        group, _, look = one.partition(":")
        name, _, icon = look.partition(",")
        if group.strip() in used:
            tabs.setdefault(group.strip(), {"group": group.strip(), "name": name.strip(), "icon": icon.strip()})
    for group in sorted(used - tabs.keys()):
        tabs[group] = {"group": group, "name": "", "icon": ""}
    for tab in tabs.values():
        tab["name"] = tab["name"] or tab["group"].replace("_", " ").capitalize()
        tab["icon"] = tab["icon"] or tab["group"]
    return list(tabs.values())


def banners_of(server: Any) -> set[str]:
    """The events drawn as a banner over the lines they began: `activity_banners`, their names with commas between them."""
    value = server.config.get(BANNERS, _DEFAULT_BANNERS)
    return {name.strip() for name in value.split(",") if name.strip()} if isinstance(value, str) else set()


def notified(server: Any) -> set[str]:
    """The events the overview page notifies of: `activity_notify`, "all" or their names with commas. None: no pop-ups."""
    value = server.config.get(NOTIFY, "all")
    names = {name.strip() for name in value.split(",") if name.strip()} if isinstance(value, str) else set()
    return set(sentences(server)) if "all" in names else names


def more_of(server: Any, event_name: str) -> str:
    """The facts template of an event, "" when it has none."""
    value = server.config.get(MORE + event_name, MORE_DEFAULTS.get(event_name, ""))
    return value if isinstance(value, str) else ""


def list_of(server: Any, event_name: str) -> tuple[Any, str] | None:
    """(the other event, its line) of an event's list, None when it has none."""
    value = server.config.get(LIST + event_name, "")
    name, _, line = value.partition(":") if isinstance(value, str) else ("", "", "")
    event = server.event_manager.get_event_by_name(name.strip()) if name.strip() else None
    return (event, line.strip()) if event is not None and line.strip() else None


def periods_of(server: Any, event_name: str) -> list[tuple[Any, bool]]:
    """The period types an event closes (True) or opens (False)."""
    return [(ptype, ptype.close_event == event_name) for ptype in server.period_manager.types.values()
            if event_name in (ptype.close_event, ptype.open_event)]


def has_more(server: Any, row: Mapping[str, Any], unseen: frozenset[str] | set[str], sensitive: bool, periods: bool) -> bool:
    """Whether "View more" has something to open: a nomination of a map anybody may nominate has no facts."""
    name = server.event_manager.events[int(row["event_type_id"])].event_name
    return bool((periods and periods_of(server, name)) or list_of(server, name) or facts(server, row, unseen, sensitive))


def facts(server: Any, row: Mapping[str, Any], unseen: frozenset[str] | set[str], sensitive: bool) -> list[dict[str, Any]]:
    """[{"label", "parts"}] of an event's activity_more, without the ones that say nothing."""
    event = server.event_manager.events[int(row["event_type_id"])]
    told = []
    for fact in more_of(server, event.event_name).split("|"):
        label, _, value = fact.strip().partition(":")
        # the text around a value is no value: a fact all of whose {...} came to nothing is left out
        if not value.strip() or not tell(server, row, "".join(f"{{{one}}}" for one in _TOKEN.findall(value)) or value,
                                         unseen, sensitive):
            continue
        parts = tell(server, row, value.strip(), unseen, sensitive)
        if parts:
            told.append({"label": label.strip(), "parts": parts})
    return told


def tell(server: Any, row: Mapping[str, Any], template: str, unseen: frozenset[str] | set[str],
         sensitive: bool) -> list[dict[str, Any]] | None:
    """
    One logged event as the parts of its sentence: {"text"} or {"text", "entity_type", "target_name", "image"}.
    None when it is not to be told: no version fits, or it is about an entity of a type this viewer does not see.
    """
    event = server.event_manager.events.get(int(row.get("event_type_id") or 0))
    if event is None:
        return None
    entities: dict[str, dict[str, Any]] = {}
    for key, found in (row.get("participants") or {}).items():
        role = event.roles.get(key)
        if role is None or role.entity_type.code == SERVER_ENTITY_TYPE:
            continue
        code = role.entity_type.code
        if code in unseen:
            return None
        held = role.entity_type.get_entity_by_targetname(found["target_name"])
        name = found.get("name") if role.entity_type.is_player else (held.display_name if held is not None else None)
        part: dict[str, Any] = {"text": name or found["target_name"], "entity_type": code, "target_name": found["target_name"]}
        if role.entity_type.is_player and found.get("hidden") and not sensitive:
            if event.event_name == "player_changename":
                return None                                   # its old and new names are who they are
            part = {"text": HIDDEN_PLAYER_NAME}               # they hid their profile: what happened, not who
        entities[key] = {"part": part, "id": found["entity_id"]}

    context = {"event": {"name": event.event_name, **(row.get("event_data") or {})},
               **{key: None for key in event.roles},
               **{key: {"name": one["part"]["text"], "target_name": one["part"].get("target_name")}
                  for key, one in entities.items()}}
    for version in template.split("||"):
        named = [token.strip() for token in _TOKEN.findall(version) if token.strip() in event.roles]
        ids = [entities[key]["id"] for key in named if key in entities]
        if len(ids) < len(named) or len(set(ids)) < len(ids):
            continue
        parts: list[dict[str, Any]] = []
        at = 0
        version = version.strip()
        try:
            for match in _TOKEN.finditer(version):
                if match.start() > at:
                    parts.append({"text": version[at:match.start()]})
                token, at = match.group(1).strip(), match.end()
                if token in entities:
                    parts.append(dict(entities[token]["part"]))
                else:
                    value = Evaluator.evaluate(token, context)
                    if value not in (None, ""):
                        parts.append({"text": str(value)})
        except (EvaluationError, ValueError, TypeError):
            continue                                          # a field an older plugin did not send: the next version
        if at < len(version):
            parts.append({"text": version[at:]})
        return parts or None
    return None
