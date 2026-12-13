"""
api/web/bars.py

The bars an admin draws in a type's ranking tables (`data.ranking_bars`, EntityType.parse_ranking_bars): how full
each row's bar of a column is, worked out here and sent as `bars` on every row - never in the browser, because what
a bar is counted from (`config.*`, `server.*`, the stats a table does not show) is the daemon's.

Every table has them - the players page and its days, a type's listing (a group's member columns too) and its
Ranking tab - the same way: `payload["bars"]` says which columns have one and how it is drawn (`show_value`, the
`high` / `low` percentages it turns yellow and red under), and each row's `bars` is `{column: percent | null}`,
null being a bar that could not be counted for that row (an operand that failed, a value that is not a number).

A column with no bar is drawn as it always was; the players page's Activity keeps its own bar until one is chosen.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import WebContext
from pulsestats.resolvers.ContextResolver import LazyView
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.resolvers.ValueResolver import ValueResolver
from pulsestats.utils.common import now_ts, utcnow

_STAT_NAME = re.compile(r"\bstats\.([A-Za-z_]\w*)")
_INFO_NAME = re.compile(r"\binfos\.([A-Za-z_]\w*)")
# the row's own numbers an operand reads as `row.<name>`, and the item field each one is
_ROW_FIELDS = {"value": "value", "playtime": "playtime", "active_playtime": "active_playtime",
               "activity": "activity", "sessions": "sessions_count", "players": "players_count", "rank": "rank"}


def column_key(column: Mapping[str, Any]) -> str:
    """A column as `data.ranking_columns` (and `data.ranking_bars`) writes it: "kills", "info:x", "@activity"."""
    kind, key = column["kind"], column["key"]
    return {"stat": key, "info": f"info:{key}", "builtin": f"@{key}", "member": f"member:{key}",
            "member_avg": f"member_avg:{key}"}.get(kind, key)


def column_value(column: Mapping[str, Any], item: Mapping[str, Any]) -> Any:
    """What one row shows in a column: the value a "ratio" bar is counted from (`value` in its operands)."""
    kind, key = column["kind"], column["key"]
    if kind == "stat":
        return next((stat.get("value") for stat in item.get("stats") or [] if stat.get("stat_key") == key), None)
    if kind == "info":
        return next((info.get("value") for info in item.get("infos") or [] if info.get("info_key") == key), None)
    if kind in ("member", "member_avg"):
        combined = next((stat for stat in item.get("players_stats") or [] if stat.get("stat_key") == key), None)
        if combined is None:
            return None
        return combined.get("average") if kind == "member_avg" else combined.get("value")
    field = _ROW_FIELDS.get(key)
    return item.get(field) if field else None


def public_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    """What the page needs to draw a bar: not its operands, which can read what a visitor is not shown."""
    return {"mode": spec["mode"], "show_value": spec["show_value"], "high": spec["high"], "low": spec["low"],
            **({"days": spec["days"]} if spec["mode"] == "active_playtime" else {})}


class _Operands:
    """The specs' operands parsed once per request (ValueResolver.resolve_this_value), then evaluated per row."""

    def __init__(self) -> None:
        self.resolver = ValueResolver({})
        self.parsed: dict[str, Any] = {}

    def evaluate(self, operand: Any, context: Mapping[str, Any]) -> float | None:
        if operand is None:
            return None
        cache_key = json.dumps(operand, sort_keys=True, default=str)
        try:
            if cache_key not in self.parsed:
                self.parsed[cache_key] = self.resolver.resolve_this_value(operand)
            matched, value = self.resolver.evaluate_operand(self.parsed[cache_key], context)
        except (EvaluationError, ValueError, TypeError, ArithmeticError, KeyError, AttributeError):
            return None
        if not matched or isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)


def bar_percent(spec: Mapping[str, Any], context: Mapping[str, Any], operands: _Operands,
                value: Any, active_seconds: float | None) -> float | None:
    """One row's bar, 0-100 (one decimal), or None when it cannot be counted."""
    mode = spec["mode"]
    if mode == "formula":
        percent = operands.evaluate(spec["value"], context)
    elif mode == "active_playtime":
        target = operands.evaluate(spec["target"], context)
        if active_seconds is None or target is None or target <= 0:
            return None
        percent = active_seconds / target * 100
    else:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        high = operands.evaluate(spec["max"], context)
        low = operands.evaluate(spec.get("min"), context) if spec.get("min") is not None else 0.0
        if high is None or low is None or high <= low:
            return None
        percent = (float(value) - low) / (high - low) * 100
    if percent is None:
        return None
    return round(max(0.0, min(100.0, percent)), 1)


async def attach_bars(context: WebContext, repository: Any, server: Any, entity_type: Any,
                      columns: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                      items: Sequence[dict[str, Any]], aliases: Mapping[str, str] | None = None) -> dict[str, Any]:
    """
    Fill `bars` on every row for the columns of `columns` that have one, and return `payload["bars"]`
    (column -> public_spec). `aliases` names the bar a shown column takes when it is not its own: the Ranking tab
    shows its ranked stat as "@value", whose bar is that stat's.
    """
    specs = entity_type.ranking_bars
    if not specs or not items:
        return {}
    aliases = aliases or {}
    shown: dict[str, tuple[Mapping[str, Any], dict[str, Any]]] = {}
    for column in columns:
        key = column_key(column)
        spec = specs.get(aliases.get(key, key))
        if spec is not None:
            shown[key] = (column, spec)
    if not shown:
        return {}

    # what the operands read beside the row: the stats and infos they name, from memory or one query each
    text = json.dumps([spec for _column, spec in shown.values()], default=str)
    stat_defs = [entity_type.stats[key] for key in sorted(set(_STAT_NAME.findall(text))) if key in entity_type.stats]
    info_defs = [entity_type.infos[key] for key in sorted(set(_INFO_NAME.findall(text))) if key in entity_type.infos]
    entity_ids = [int(row["id"]) for row in rows if row.get("id") is not None]
    stored = [definition for definition in stat_defs if not definition.is_derived]
    if any(definition.is_derived for definition in stat_defs):
        # a formula reads the others: every stored stat of the type is asked for
        stored = [definition for definition in entity_type.stats.values() if not definition.is_derived]
    stat_rows = await context.run(repository.stat_values_for, entity_ids, [definition.id for definition in stored]) \
        if stored and entity_ids else {}
    info_rows = await context.run(repository.info_values_for, entity_ids, [definition.id for definition in info_defs]) \
        if info_defs and entity_ids else {}

    # the seconds spent playing over each "active_playtime" bar's days: a player's own, a group's members' together
    active: dict[int, dict[Any, float]] = {}
    windows = sorted({spec["days"] for _column, spec in shown.values() if spec["mode"] == "active_playtime"})
    if windows:
        link = None if entity_type.is_player else ser.group_link(server.entity_manager, entity_type)
        monotonic = time.monotonic()
        for days in windows:
            since = utcnow() - timedelta(days=days)
            if entity_type.is_player:
                found = await context.run(repository.players_active_since, entity_ids, since)
                by_row = {int(row["id"]): float(found.get(int(row["id"]), 0)) for row in rows}
                for row in rows:
                    live = server.player_manager.sessions.get(str(row["target_name"]))
                    if live is not None:
                        by_row[int(row["id"])] += float(live.totals(monotonic).get("active") or 0)
            elif link is not None and link[0] is server.entity_manager.player_entity_type:
                targets = [str(row["target_name"]) for row in rows]
                found = await context.run(repository.holders_active_since, link[1].id, targets, since)
                by_row = {int(row["id"]): float(found.get(str(row["target_name"]), 0)) for row in rows}
                ids = {str(row["target_name"]): int(row["id"]) for row in rows}
                for session in list(server.player_manager.sessions.values()):
                    player = getattr(session, "player", None)
                    held = player.get_info_value(link[1].info_key) if player is not None else None
                    if isinstance(held, str) and held in ids:
                        by_row[ids[held]] += float(session.totals(monotonic).get("active") or 0)
            else:
                by_row = {}
            active[days] = by_row

    base = {"config": server.config.to_context(), "server": LazyView(server.to_context), "now": now_ts()}
    operands = _Operands()
    for row, item in zip(rows, items, strict=False):
        entity_id = int(row["id"]) if row.get("id") is not None else None
        cached = entity_type.get_entity_by_targetname(str(row["target_name"]))
        stats: dict[str, Any] = {}
        infos: dict[str, Any] = {}
        if cached is not None and (stat_defs or info_defs):
            known = cached.to_context()
            stats.update(known.get("stats") or {})
            infos.update(known.get("infos") or {})
        else:
            for definition in stored:
                found_row = (stat_rows.get(entity_id) or {}).get(definition.id)
                stats[definition.stat_key] = (ser.value_from_row(definition.stat_type, found_row)
                                              if found_row is not None else definition.initial_value)
            for definition in info_defs:
                infos[definition.info_key] = (info_rows.get(entity_id) or {}).get(definition.id,
                                                                                    definition.default_value)
        for definition in stat_defs:
            if definition.is_derived:
                stats[definition.stat_key] = definition.formula_value({"stats": dict(stats), "infos": infos})
        row_context = {name: item.get(field) for name, field in _ROW_FIELDS.items()}
        bars: dict[str, float | None] = {}
        for key, (column, spec) in shown.items():
            value = column_value(column, item)
            seconds = (active.get(spec["days"]) or {}).get(entity_id) if spec["mode"] == "active_playtime" else None
            evaluation = {**base, "value": value, "stats": stats, "infos": infos, "variables": {},
                          "row": {**row_context, "value": value,
                                  **({"active_seconds": seconds} if seconds is not None else {})}}
            bars[key] = bar_percent(spec, evaluation, operands, value, seconds)
        item["bars"] = bars
    return {key: public_spec(spec) for key, (_column, spec) in shown.items()}


async def tile_bars(context: WebContext, repository: Any, server: Any, entity_type: Any, target_name: str,
                    payload: dict[str, Any]) -> None:
    """
    The bars of one entity's page: its tiles (`payload["tiles"]`, data.overview_tiles) take the bar the same column
    has in the ranking tables (data.ranking_bars) - a profile's Activity counted the way an admin chose, its
    kills against the server's - so a bar is set once and drawn in both. Fills `payload["bars"]` (tile -> how it
    is drawn) and `payload["tile_bars"]` (tile -> its percentage).
    """
    payload["bars"], payload["tile_bars"] = {}, {}
    tiles = payload.get("tiles") or []
    if not tiles or not entity_type.ranking_bars or payload.get("entity_id") is None:
        return
    playtime = payload.get("playtime")
    seconds = playtime if isinstance(playtime, Mapping) else {}
    # a group's (a country's, a clan's) stat tiles are its members' added up, which is what its page shows in them
    stats = payload.get("players_stats") if payload.get("group_of") else payload.get("stats")
    item: dict[str, Any] = {
        "stats": stats or [], "infos": payload.get("infos") or [],
        "playtime": seconds.get("total"), "active_playtime": seconds.get("active"),
        "activity": payload.get("activity"), "sessions_count": payload.get("sessions_count"),
        "players_count": payload.get("players_count"), "rank": (payload.get("rank") or {}).get("position"),
    }
    row = {"id": int(payload["entity_id"]), "target_name": target_name}
    payload["bars"] = await attach_bars(context, repository, server, entity_type, tiles, [row], [item])
    payload["tile_bars"] = item.get("bars") or {}
