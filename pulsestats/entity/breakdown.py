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

import math
from datetime import datetime
from typing import Any, Collection, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.entity.EntityType import FavouriteSpec

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType

# What a breakdown counts itself, on top of the player's stats: in how many periods of the scope entity the player
# was, and for how long they were playing during them (not AFK, not spectating). They are named like stats, and a weight or a sort names
# them the same way; a player stat with one of these keys is shadowed by them on a breakdown, which is why they are
# words no pack uses for a stat.
COUNTS = {
    "periods": {"display_name": "Times played", "type": ValueType.INT.value},
    "seconds": {"display_name": "Time played", "type": ValueType.DURATION.value},
}


def breakdown_types(entity_manager: Any) -> list[EntityType]:
    """The types that keep a breakdown, by period or by event (#776), by code: the sections a player's profile has."""
    return sorted((entity_type for entity_type in entity_manager.entity_types.values()
                   if entity_type.keeps_breakdown),
                  key=lambda entity_type: entity_type.code)


def has_counts(scope_type: EntityType) -> bool:
    """
    Whether a breakdown has its own two counts (COUNTS): a period breakdown does, it is made of periods a player
    played and for how long. One kept by event (#776, a boss) has no period to count, so it has neither column.
    """
    return scope_type.breakdown_period is not None


def read_player(repository: Any, server_id: int, scope_type_id: int, kind: str | None, player_id: int,
                now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(presence rows, stat rows) of one player over every entity of one scope type. Blocking: a worker thread."""
    return (repository.breakdown_presence(server_id, kind, scope_type_id, now, player_ids=[player_id]),
            repository.breakdown_stats(server_id, kind, scope_type_id, player_ids=[player_id]))


def read_players(repository: Any, server_id: int, scope_type_id: int, kind: str | None, player_ids: list[int],
                 now: datetime, stat_ids: Collection[int] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    (presence rows, stat rows) of a group's members over every entity of one scope type (#385), folded into
    one: what they did together on each map, as if they were one player. The database adds them up: a big country has
    hundreds of thousands of (player, map, stat) totals. `stat_ids`: only these stats. Blocking: a worker thread.
    """
    if not player_ids:
        return [], []
    return repository.breakdown_together(server_id, kind, scope_type_id, now, player_ids, stat_ids)


def read_scope(repository: Any, server_id: int, scope_type_id: int, kind: str | None, scope_entity_id: int,
               player_ids: list[int], now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(presence rows, stat rows) of some players on one scope entity: a page of its ranking. Blocking."""
    return (repository.breakdown_presence(server_id, kind, scope_type_id, now, player_ids=player_ids,
                                          scope_entity_id=scope_entity_id),
            repository.breakdown_stats(server_id, kind, scope_type_id, player_ids=player_ids,
                                       scope_entity_id=scope_entity_id))


def stat_columns(player_type: EntityType, include_hidden: bool = False, counts: bool = True) -> list[dict[str, Any]]:
    """
    The columns a breakdown has: its own two counts, then every player stat that adds up over a period, then the
    derived stats, computed from those totals (derived_values). A stat that does not add up - a point in time, a
    text - is left out, since a period counts nothing for it, and so is the length of whole visits
    (EntityStatDefinition.counts_whole_visits), which would all go to the map a player left on. `counts` False leaves the two counts out: a
    breakdown kept by event has none (has_counts).

    `is_derived` on a column says the value is computed rather than stored, which is also what makes it
    unsortable in the database: `breakdown_ranking` ranks by a stored column only.
    """
    columns = [{"stat_key": key, **column, "is_main": True, "is_leaderboard": True, "is_derived": False}
               for key, column in COUNTS.items() if counts]
    derived = []
    for definition in player_type.stats.values():
        if not definition.is_derived and (not definition.stat_type.is_cumulative or definition.counts_whole_visits):
            continue
        if definition.is_hidden and not include_hidden:
            continue
        # the flags say which columns a page shows before anybody picks one: a pack with fifty stats per player
        # has a breakdown with fifty columns, and the ones it ranks players by are the ones worth seeing first
        column = {"stat_key": definition.stat_key, "display_name": definition.display_name,
                  "type": definition.stat_type.value, "is_main": definition.is_main,
                  "is_leaderboard": definition.is_leaderboard, "is_derived": definition.is_derived,
                  # not one of a kind per weapon: the ones a table opens on
                  "is_headline": (definition.is_main or definition.is_leaderboard) and definition.category is None}
        (derived if definition.is_derived else columns).append(column)
    return columns + derived


def derived_definitions(player_type: EntityType, include_hidden: bool = False) -> list[Any]:
    """The player's derived stats a breakdown computes per scope entity, in the type's order."""
    return [definition for definition in player_type.stats.values()
            if definition.is_derived and (include_hidden or not definition.is_hidden)]


def derived_values(player_type: EntityType, values: dict[str, Any], include_hidden: bool = False) -> None:
    """
    Add each derived stat to one row's `values`, its formula worked out over the totals of that scope entity.

    A player's K/D on a map is the kills they got there over the deaths they took there - the formula applied to
    the map's totals, never a sum of ratios, which is how the same question is answered for the players of a
    country together (serializers.combined_stats). A stat the breakdown has no total for reads its `initial`,
    because that is what it is worth before anything happened, and a formula that cannot be worked out at all
    gives `initial` too (formula_value).

    The totals are only ever what the periods kept (value_config.period_tracked, #177), so a formula over a stat
    the periods do not keep reads that stat as its initial here while the profile shows the real one. That is
    the same limit every other breakdown column has, not one of the formula's.
    """
    definitions = derived_definitions(player_type, include_hidden)
    if not definitions:
        return
    # one entity holding this map's totals, which is what a formula needs to be about this map
    on_scope = player_type.entity_class(id=0, type=player_type, target_name="", data={})
    for key, value in values.items():
        if key not in COUNTS and value is not None and player_type.stats.get(key) is not None:
            on_scope.set_stat_value(key, value, mark_dirty=False)
    context = on_scope.to_context()
    for definition in definitions:
        values[definition.stat_key] = definition.formula_value(context)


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
        if definition is None or entry is None or definition.is_derived \
                or not definition.stat_type.is_cumulative or definition.counts_whole_visits:
            continue
        if definition.is_hidden and not include_hidden:
            continue
        if definition.stat_key not in COUNTS:
            entry["values"][definition.stat_key] = _typed(definition.stat_type, row["value"])
    for entry in out.values():
        # after every stored total of the row is in, so a formula sees all of them (#182)
        derived_values(player_type, entry["values"], include_hidden)
    return out


# What a breakdown favourite is scored by when the pack does not say: the entity they spent the most time on.
DEFAULT_SCORE = {"seconds": 1.0}


def favourite_specs(player_type: EntityType, entity_manager: Any) -> list[tuple[EntityType, FavouriteSpec]]:
    """
    The breakdown favourites a player has, with the type each one is about: the `breakdown` entries of the
    player type's `data.favourites` (EntityType.favourite_specs) whose type does keep a breakdown, or - when the
    pack says nothing - one per breakdown type, named after it and scored by time played.
    """
    types = {scope_type.code: scope_type for scope_type in breakdown_types(entity_manager)}
    specs = player_type.favourite_specs
    if specs is None:
        # scored by time played, which a breakdown kept by event does not have (has_counts): it is a favourite
        # only when the pack names it, with a score
        return [(scope_type, FavouriteSpec(code, breakdown=code)) for code, scope_type in types.items()
                if has_counts(scope_type)]
    return [(types[spec.breakdown], spec) for spec in specs if spec.breakdown in types]


def favourite_stat_ids(player_type: EntityType, spec: FavouriteSpec) -> list[int] | None:
    """The stats favourite() reads to score by `spec`; None, all of them, when one is worked out by a formula."""
    definitions = [player_type.stats[key] for key in {**(spec.score or {}), **(spec.multiply or {})}
                   if key not in COUNTS and key in player_type.stats]
    if any(definition.is_derived for definition in definitions):
        return None
    return [definition.id for definition in definitions]


def order_favourites(player_type: EntityType, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every favourite in the order the pack declared them (`data.favourites`), or as they came without one."""
    specs = player_type.favourite_specs
    if specs is None:
        return rows
    order = {spec.key: index for index, spec in enumerate(specs)}
    return sorted(rows, key=lambda row: order.get(row["group"], len(order)))


def favourite(scope_type: EntityType, rows: dict[int, dict[str, Any]], spec: FavouriteSpec | None = None,
              player_type: EntityType | None = None) -> dict[str, Any]:
    """
    A player's favourite entity of `scope_type` from their breakdown, in the shape of EntityType.favourites()
    rows: the one whose totals score highest by `spec.score` - a weight per column of the breakdown (`periods`,
    `seconds`, a stat key) - or, without one, the one they spent the most time on - times 1 + weight x log2(1 + value) for
    each column `spec.multiply` names: x2 for one nomination, x3 for three, x4 for seven, so that liking a map weighs a lot
    and nominating it every day does not outweigh hours of play. A stat the type does not have (any more) is left out,
    and so is what multiplies nothing for this player: they are scored by the rest. The longest time
    played breaks a tie, then the times played. A player with no breakdown yet has
    no favourite rather than an arbitrary one, the same rule as the categorised favourites.

    `player_type` names the stats in each ranked entry's `stats`; without it they carry only their keys.
    """
    spec = spec or FavouriteSpec(scope_type.code, breakdown=scope_type.code)
    definitions = player_type.stats if player_type is not None else {}

    def known(key: str) -> bool:
        if player_type is None or key in COUNTS:
            return True
        return key in definitions and not definitions[key].counts_whole_visits     # not a column (stat_columns)

    score = {key: weight for key, weight in (spec.score or {}).items() if known(key)} or dict(DEFAULT_SCORE)
    multiply = {key: weight for key, weight in (spec.multiply or {}).items()
                if known(key) and any(float((row.get("values") or {}).get(key) or 0) > 0 for row in rows.values())}

    def column(key: str) -> dict[str, Any]:
        if key in COUNTS:
            return {"display_name": COUNTS[key]["display_name"], "type": COUNTS[key]["type"]}
        definition = definitions.get(key)
        return ({"display_name": definition.display_name, "type": definition.stat_type.value}
                if definition is not None else {"display_name": key, "type": ValueType.FLOAT.value})

    ranked = []
    for row in rows.values():
        if row.get("scope_target") is None:
            continue
        values = row.get("values") or {"periods": row["periods"], "seconds": row["seconds"]}
        stats = [{"stat_key": key, **column(key), "value": values.get(key, 0), "weight": weight}
                 for key, weight in score.items()]
        total = sum(float(stat["value"]) * stat["weight"] for stat in stats)
        for key, weight in multiply.items():
            factor = 1 + weight * math.log2(1 + max(0.0, float(values.get(key, 0))))
            total *= factor
            stats.append({"stat_key": key, **column(key), "value": values.get(key, 0), "weight": weight,
                          "factor": round(factor, 2)})
        ranked.append((row["scope_target"], total, (float(row["seconds"]), row["periods"]), stats))
    ranked.sort(key=lambda item: (-item[1], -item[2][0], -item[2][1], item[0]))
    best = ranked[0] if ranked and ranked[0][1] > 0 else None
    return {
        "group": spec.key,
        "display_name": spec.display_name,
        "source": {"breakdown": scope_type.code},
        "score": score,
        "multiply": multiply,
        "entity_type": scope_type.code,
        "target_name": best[0] if best else None,
        "value": best[1] if best else None,
        "stat_keys": [stat["stat_key"] for stat in best[3] if stat["value"]] if best else [],
        "ranking": [{"target_name": name, "value": total, "stats": stats} for name, total, _played, stats in ranked],
    }
