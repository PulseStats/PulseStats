"""
entity/breakdown.py

A player's stats on each map: what the readers of a breakdown (EntityType.breakdown_period) do with the rows
Repository.breakdown_* return.

The daemon keeps the totals (Repository.close_period adds a closed period to them, the readers add the periods
still open); this turns those rows into what a page or a game server shows - stat keys instead of ids, numbers
of the stat's own type - and answers the favourite they imply. Nothing here knows what a map is: the scope type
is whichever type says it keeps a breakdown.

Reading is in two halves on purpose. `read_player` runs in a worker thread and only touches the database;
`describe` runs on the event loop and is the only one that reads the in-memory definitions - the rule every
repository call follows (core/Repository.py).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import ValueType

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType

# What a breakdown counts itself, on top of the player's stats: in how many periods of the scope entity the player
# was, and for how long they were connected during them. They are named like stats, and a weight or a sort names
# them the same way; a player stat with one of these keys is shadowed by them on a breakdown, which is why they are
# words no pack uses for a stat.
COUNTS = {
    "periods": {"display_name": "Times played", "type": ValueType.INT.value},
    "seconds": {"display_name": "Time played", "type": ValueType.DURATION.value},
}


def breakdown_types(entity_manager: Any) -> list[EntityType]:
    """The types that keep a breakdown, by code: the sections a player's profile has."""
    return sorted((entity_type for entity_type in entity_manager.entity_types.values()
                   if entity_type.breakdown_period is not None and not entity_type.is_player),
                  key=lambda entity_type: entity_type.code)


def read_player(repository: Any, server_id: int, scope_type_id: int, kind: str, player_id: int,
                now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(presence rows, stat rows) of one player over every entity of one scope type. Blocking: a worker thread."""
    return (repository.breakdown_presence(server_id, kind, scope_type_id, now, player_ids=[player_id]),
            repository.breakdown_stats(server_id, kind, scope_type_id, player_ids=[player_id]))


def read_scope(repository: Any, server_id: int, scope_type_id: int, kind: str, scope_entity_id: int,
               player_ids: list[int], now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(presence rows, stat rows) of some players on one scope entity: a page of its ranking. Blocking."""
    return (repository.breakdown_presence(server_id, kind, scope_type_id, now, player_ids=player_ids,
                                          scope_entity_id=scope_entity_id),
            repository.breakdown_stats(server_id, kind, scope_type_id, player_ids=player_ids,
                                       scope_entity_id=scope_entity_id))


def stat_columns(player_type: EntityType, include_hidden: bool = False) -> list[dict[str, Any]]:
    """
    The columns a breakdown has: its own two counts, then every player stat that adds up over a period. A
    derived stat is left out (it is computed from the totals, and its formula reads the player's whole history),
    and so is a stat that does not add up - a point in time, a text - since a period counts nothing for it.
    """
    columns = [{"stat_key": key, **column, "is_main": True, "is_leaderboard": True} for key, column in COUNTS.items()]
    for definition in player_type.stats.values():
        if definition.is_derived or not definition.stat_type.is_cumulative:
            continue
        if definition.is_hidden and not include_hidden:
            continue
        # the flags say which columns a page shows before anybody picks one: a pack with fifty stats per player
        # has a breakdown with fifty columns, and the ones it ranks players by are the ones worth seeing first
        columns.append({"stat_key": definition.stat_key, "display_name": definition.display_name,
                        "type": definition.stat_type.value, "is_main": definition.is_main,
                        "is_leaderboard": definition.is_leaderboard})
    return columns


def _typed(value_type: ValueType, value: float) -> Any:
    """A DOUBLE total as the stat's own type: a count is an int, a duration whole seconds."""
    if value_type in (ValueType.INT, ValueType.DURATION, ValueType.TIME):
        return int(round(value))
    return value


def describe(player_type: EntityType, presence: list[dict[str, Any]], stats: list[dict[str, Any]],
             key: str = "scope_entity_id", include_hidden: bool = False) -> dict[int, dict[str, Any]]:
    """
    The rows, grouped by `key` (the scope entity for one player's table, the player for one map's ranking):
    {id: {"scope_entity_id", "scope_target", "player_id", "periods", "seconds", "last_at", "values": {stat_key: value}}}.

    `values` has every column of stat_columns() the player has a total for; a stat nobody changed there is not
    listed rather than listed as zero, which is the same thing for a page and smaller for a map with fifty stats.
    """
    out: dict[int, dict[str, Any]] = {}
    for row in presence:
        out[row[key]] = {**row, "values": {"periods": row["periods"], "seconds": row["seconds"]}}
    definitions = {definition.id: definition for definition in player_type.stats.values()}
    for row in stats:
        definition = definitions.get(row["stat_id"])
        entry = out.get(row[key])
        if definition is None or entry is None or definition.is_derived or not definition.stat_type.is_cumulative:
            continue
        if definition.is_hidden and not include_hidden:
            continue
        if definition.stat_key not in COUNTS:
            entry["values"][definition.stat_key] = _typed(definition.stat_type, row["value"])
    return out


def favourite(scope_type: EntityType, rows: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """
    A player's favourite entity of `scope_type` from their breakdown, in the shape of EntityType.favourites()
    rows: the one they played the most periods of (their favourite map is the one they keep coming back to), the
    longest time played breaking a tie. A player with no breakdown yet has no favourite rather than an arbitrary
    one, the same rule as the categorised favourites.
    """
    ranking = sorted(((row["scope_target"], float(row["periods"]), float(row["seconds"]))
                      for row in rows.values() if row.get("scope_target") is not None),
                     key=lambda item: (-item[1], -item[2], item[0]))
    best = ranking[0] if ranking and ranking[0][1] > 0 else None
    return {
        "group": scope_type.code,
        "entity_type": scope_type.code,
        "target_name": best[0] if best else None,
        "value": best[1] if best else None,
        "stat_keys": ["periods"] if best else [],
        "ranking": [{"target_name": name, "value": periods} for name, periods, _seconds in ranking],
    }
