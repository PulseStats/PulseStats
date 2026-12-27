"""
api/game/points.py

What each action gives right now (`get points`, the game's !pointsinfo): on the map being played, with the players on.

A pack says it in its config, so a server rewords or hides a line on its Configuration page:

    "css_zescape.points_groups": "round: Winning a round | boss: Bosses"
    "css_zescape.points_list.round": "Round win: {config.css_zescape.map_win_payout} | Solo win [small_win_alive=1]: {config.css_zescape.small_win_payout}"

* The packs of one game share their config, so a list is under its pack's prefix (`css_zescape.`) and only told on a server
  whose player stats read that prefix. One without a prefix is told on any server.
* `points_list.<group>` is `label: value` with `|` between the lines, like `activity_more`. A line all of whose {...} come
  to 0 or nothing is left out: the action gives nothing here.
* `[field=value, ...]` after a label is the event the line is about, for a formula that reads `event.<field>` or
  `variables.<field>`. Every other field of the pack's events is 0 or empty.
* `points_groups` names the groups and gives their order; one it does not name comes last, by its key.

A pack without a list (the classic games) shows its `skill.<event>` formulas that are an amount, by their names.
"""
from __future__ import annotations

import json
import re
from typing import Any

from pulsestats.resolvers.ContextResolver import ContextResolver
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator
from pulsestats.server.ServerConfig import NOTIFICATION, kind_of
from pulsestats.utils.common import now_ts

GROUPS = "points_groups"
_LIST_KEY = re.compile(r"(?:(\w+)\.)?points_list\.(\w+)")
KILL = "skill.kill_base_points"
_TOKEN = re.compile(r"\{([^{}]+)\}")
_GIVEN = re.compile(r"\s*\[([^\]]*)\]$")
_EMPTY = {"int": 0, "float": 0.0, "bool": False}


def _name(group: str) -> str:
    return group.replace("_", " ").capitalize()


def current_map(server: Any) -> Any:
    """The entity of the map being played, None when the daemon does not know it."""
    maps = server.entity_manager.get_entity_type(code="map")
    name = server.entity.get_info_value("current_map") if server.entity is not None else None
    return maps.get_entity_by_targetname(str(name)) if maps is not None and name else None


def lists(server: Any) -> tuple[str, dict[str, str]]:
    """(prefix, group -> its lines) of the pack this server runs, its own lists without a prefix over them."""
    rules = json.dumps([stat.value_config for stat in server.entity_manager.player_entity_type.stats.values()], default=str)
    found: dict[str, dict[str, str]] = {}
    for key, value in server.config.merged().items():
        match = _LIST_KEY.fullmatch(key)
        if match and isinstance(value, str):
            prefix, group = match.groups()
            if not prefix or f"config.{prefix}." in rules:
                found.setdefault(f"{prefix}." if prefix else "", {})[group] = value
    own = found.pop("", {})
    prefix = min(found, default="")
    return prefix, {group: value for group, value in {**found.get(prefix, {}), **own}.items() if value.strip()}


def _context(server: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for event in server.event_manager.events.values():
        fields.update(dict.fromkeys(event.roles, ""))
        for key, spec in (event.event_data or {}).items():
            fields[key] = _EMPTY.get(str((spec or {}).get("type")), "")
    resolver = ContextResolver({"now": now_ts()})
    resolver.add_object("server", server)
    resolver.add_object("config", server.config.to_context())
    resolver.add_object("map", current_map(server))
    return {**resolver.build(), "event": fields, "variables": {}}


def _given(text: str) -> dict[str, Any]:
    """`rank=1, weapon=knife` as {"rank": 1, "weapon": "knife"}."""
    given: dict[str, Any] = {}
    for one in text.split(","):
        key, _, value = one.partition("=")
        value = value.strip()
        given[key.strip()] = int(value) if value.lstrip("-").isdigit() else value
    return given


def _text(value: Any) -> str:
    if value is None or value is False:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _line(template: str, context: dict[str, Any]) -> dict[str, str] | None:
    label, _, value = template.strip().partition(":")
    given = _GIVEN.search(label)
    if given is not None:
        fields = _given(given.group(1))
        label = label[:given.start()]
        context = {**context, "event": {**context["event"], **fields}, "variables": {**context["variables"], **fields}}
    if not value.strip():
        return None
    try:
        worth = [_text(Evaluator.evaluate(token.strip(), context)) for token in _TOKEN.findall(value)]
    except (EvaluationError, ValueError, TypeError, ArithmeticError):
        return None                                           # a formula this server changed to read what is not here
    if worth and worth[0] in ("", "0"):
        return None
    values = iter(worth)
    return {"label": label.strip(), "value": _TOKEN.sub(lambda _match: next(values), value).strip()}


def _amounts(server: Any, context: dict[str, Any]) -> list[dict[str, Any]]:
    """The groups of a pack without a list: the amount of every `skill.<event>` formula of an event it has."""
    config, found = server.config, {}
    for key in server.config.formula_keys():
        meta = config.formula_of(key) or {}
        event = server.event_manager.get_event_by_name(key.removeprefix("skill."))
        if kind_of(meta) == NOTIFICATION or not key.startswith("skill.") or (key != KILL and (event is None or not event.is_active)):
            continue
        line = _line(f"_: {{config.{key}}}", context)
        if line is not None:
            label = str(meta.get("display_name") or key).removeprefix("Points: ")
            found.setdefault(meta.get("category") or "Points", []).append({**line, "label": label})
    return [{"group": group, "name": group, "lines": lines} for group, lines in found.items()]


def points(server: Any) -> dict[str, Any]:
    """{"map", "map_name", "players", "groups": [{"group", "name", "lines": [{"label", "value"}]}]}."""
    context = _context(server)
    prefix, listed = lists(server)
    if listed:
        names: dict[str, str] = {}
        order = server.config.get(GROUPS) or server.config.get(prefix + GROUPS)
        for one in order.split("|") if isinstance(order, str) else ():
            group, _, name = one.partition(":")
            names.setdefault(group.strip(), name.strip())
        groups = []
        for group in [*(one for one in names if one in listed), *sorted(listed.keys() - names.keys())]:
            lines = [line for one in listed[group].split("|") if (line := _line(one, context)) is not None]
            if lines:
                groups.append({"group": group, "name": names.get(group) or _name(group), "lines": lines})
    else:
        groups = _amounts(server, context)
    played = current_map(server)
    return {"map": played.target_name if played is not None else None,
            "map_name": played.display_name if played is not None else None,
            "players": server.counting_context()["players"], "groups": groups}
