"""
api/web/listings.py

The one thing a listing does that a serializer cannot: read the values of a whole page in one go.

A page of players or of entities shows the type's main stats as columns, each with the direction it has been
moving. Both of those are queries - `stat_values_for` and the trend query - and both are per page, never per
row, which is the whole reason this lives in its own function instead of inside the loop that builds the rows.

**The trend.** Two decisions live here, and both of them used to be wrong.

* *Which periods count.* A server's period kinds overlap: one kill is a row under the round, another under the
  map, another under the day, another under the week. Summing them all multiplied every trend by however many
  kinds the pack defined. `trend_kind` picks exactly one - the finest nested one, whose periods tile the
  timeline instead of nesting - and the query counts only that.
* *Over what window.* For a player, the honest window is their **last session**: one sitting, ended when they
  left. "Up 1,284 over the last 7 days" is true of everyone who plays here and says nothing. Everything that is
  not a player (a map, a weapon, a team) has no sessions, so those keep a day window.

`trend_meta` is what the route puts in its payload, so the browser can label the arrow instead of guessing.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import WebContext
from pulsestats.api.web.favourites import FavouriteHolders
from pulsestats.api.web.repository import WebRepository
from pulsestats.Constants import HIDDEN_PLAYER_NAME, ValueType
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.period.PeriodManager import wholes
from pulsestats.utils.common import utcnow


def trend_kind(server: Any) -> str | None:
    """
    The one period kind a trend is counted over: the finest **nested** kind the server defines.

    `level` is the nesting a pack gave its period types (map 10 < day 30 < week 40). The lowest one is the
    finest, and periods of a single kind do not overlap, so summing them cannot count the same change twice.
    A round is nested inside the map but is a part of it (`is_part`, #535): what happens between two rounds is in
    no round, so it is not the one either. A kind with no level is not nested and there may be several of them (a round and something else); those are
    only used when the server defines nothing else, where there is nothing to double-count against anyway.

    `None` means the server has no period type at all: nothing ever recorded a change, so there is no trend.
    """
    types = [period_type for period_type in server.period_manager.types.values() if period_type.is_active]
    if not types:
        types = list(server.period_manager.types.values())
    if not types:
        return None
    nested = wholes(period_type for period_type in types if period_type.level is not None)
    if nested:
        return min(nested, key=lambda period_type: (period_type.level, period_type.kind)).kind
    return min(types, key=lambda period_type: period_type.kind).kind


def subtype_filter(server: Any, part: Any) -> tuple[tuple[int, str] | None, tuple[int, str, str, Any] | None] | None:
    """
    How a filter sub-type narrows its super type's listing: (the info id, the value it must hold), None - the Nemesis
    maps - or (#329) None, (the stat id, its column, the operator, the value) - the maps played 50 times. None for a
    type that is no filter sub-type, or whose rule names something its super type does not have.
    """
    rule = part.subtype
    link = server.entity_manager.subtype_link(part) if rule is not None else None
    if rule is None or rule.groups or link is None or rule.value is None:
        return None
    if rule.source == "stat":
        column = link[1].stat_type.column
        try:
            value: Any = float(rule.value) if column != "value_text" else rule.value
        except ValueError:
            value = rule.value
        return None, (link[1].id, column, rule.op, value)
    return (link[1].id, rule.value), None


# how long the count of a filter sub-type is kept: a query each, on every view of the server's page
SUBTYPE_TOTAL_SECONDS = 20.0


def _subtype_total(repository: WebRepository, type_id: int, by_info: tuple[int, str] | None, by_stat: Any) -> int:
    _rows, total = repository.list_entities(type_id, limit=1, info_id=by_info[0] if by_info else None,
                                            info_value=by_info[1] if by_info else None, stat_filter=by_stat)
    return total


async def type_counts(context: WebContext, repository: WebRepository, server: Any,
                      types: Sequence[Any]) -> dict[int, int]:
    """
    type id -> how many entities it has. A filter sub-type (the Nemesis maps) has no rows of its own: it is counted as
    its listing is, the entities of its super type its rule holds.
    """
    counts = await context.run(repository.count_entities_by_type, [entity_type.id for entity_type in types])
    for part in types:
        narrowed = subtype_filter(server, part)
        super_type = server.entity_manager.get_entity_type_by_code(part.subtype.of) if narrowed is not None else None
        if narrowed is not None and super_type is not None:
            counts[part.id] = await context.cached(("subtype_total", part.id, super_type.id, repr(narrowed)),
                                                   SUBTYPE_TOTAL_SECONDS, _subtype_total, repository, super_type.id,
                                                   *narrowed)
    return counts


async def attach_stats(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                        definitions: Sequence[Any], rows: Sequence[Any], items: Sequence[dict[str, Any]],
                        trend_days: int) -> dict[str, Any]:
    """
    Fill `stats` on every row of a listing, in two queries for the whole page: the stored values, and how much
    each stat moved over the window this kind of entity is measured over.

    A cached entity answers from memory instead of from the page's query, which is why the cached object is
    looked up per row. When one of the columns is a derived stat, the page reads every stored stat of the type
    rather than only the columns: a formula is computed from the others, so the ones it names have to be there.

    Returns the trend's description (`trend_meta`), which the route copies into its payload.
    """
    if not definitions:
        for item in items:
            item["stats"] = []
        return trend_meta(None, entity_type, trend_days)
    derived = any(definition.is_derived for definition in definitions)
    wanted = entity_type.stats.values() if derived else definitions
    stat_ids = [definition.id for definition in wanted if not definition.is_derived]
    entity_ids = [int(row["id"]) for row in rows]
    stat_rows = await context.run(repository.stat_values_for, entity_ids, stat_ids)

    kind = trend_kind(server)
    trend_stat_ids = [definition.id for definition in definitions if not definition.is_derived]
    trends: dict[int, dict[int, float]] = {}
    if kind is not None and trend_stat_ids and entity_ids:
        if entity_type.is_player:
            trends = await context.run(repository.session_stat_trends, server.id, entity_ids, trend_stat_ids, kind)
        else:
            trends = await context.run(repository.stat_trends, server.id, entity_ids, trend_stat_ids,
                                       utcnow() - timedelta(days=trend_days), kind)

    for row, item in zip(rows, items, strict=False):
        entity_id = int(row["id"])
        entity = entity_type.get_entity_by_targetname(str(row["target_name"]))
        if entity is None and derived:
            entity = ser.detached_entity(entity_type, entity_id, row["target_name"], row.get("data"),
                                         stat_rows.get(entity_id) or {})
        item["stats"] = ser.listed_stats(definitions, entity_id, stat_rows, trends, entity)
    return trend_meta(kind, entity_type, trend_days)


def trend_meta(kind: str | None, entity_type: Any, trend_days: int) -> dict[str, Any]:
    """
    What the arrow next to a value means, in the payload rather than in the browser's head.

    `basis` is "session" or "days"; `period_kind` is the kind that was counted, so somebody reading the API can
    tell that a figure is "per map" rather than "every period row there is"; `days` is only set for a window.
    """
    if kind is None:
        return {"basis": "none", "period_kind": None, "days": None}
    if entity_type.is_player:
        return {"basis": "session", "period_kind": kind, "days": None}
    return {"basis": "days", "period_kind": kind, "days": trend_days}


async def mask_hidden_players(context: WebContext, repository: WebRepository, server: Any,
                              infos: Iterable[dict[str, Any]]) -> None:
    """
    The infos that name a player who hid their profile (who sent a chat message), for a viewer who may not see them:
    what was said stays, not who said it. One query for all of them.
    """
    player_type = server.entity_manager.player_entity_type
    naming = [info for info in infos if player_type is not None and info.get("entity_type") == player_type.code
              and isinstance(info.get("value"), str) and info["value"]]
    if not naming:
        return
    hidden = await context.run(repository.hidden_profiles, player_type.id, {info["value"] for info in naming})
    for info in naming:
        if info["value"] in hidden:
            info.update(value=None, display=HIDDEN_PLAYER_NAME, image=None)


async def attach_infos(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                       definitions: Sequence[Any], rows: Sequence[Any], items: Sequence[dict[str, Any]],
                       sensitive: bool) -> None:
    """
    Fill `infos` on every row of a listing, in at most two queries for the whole page.

    The same shape `attach_stats` has, for the types whose interesting content is not a number. A chat message
    has no stats at all - what was said and who said it are both infos - so without this a listing of them can
    only show synthetic ids and a timestamp, which is what made that page useless.

    The second query resolves names. An `entity_<code>` info stores a target name, which for a player is their
    SteamID; a "Sent by" column full of SteamIDs is not a chat log anybody can read, so every target name the
    page references is looked up once and each value carries the name to print beside the id to link to. Without
    `sensitive` (players.view_sensitive) a player who hid their profile is not named (mask_hidden_players).
    """
    if not definitions:
        for item in items:
            item["infos"] = []
        return
    info_rows = await context.run(repository.info_values_for, [int(row["id"]) for row in rows],
                                  [definition.id for definition in definitions])

    # every (type, target name) the page's entity infos point at, gathered before anything is serialized so the
    # lookup is one query rather than one per row
    linked = {definition.id: definition.value_entity_type
              for definition in definitions if definition.value_entity_type_code}
    wanted: set[tuple[int, str]] = set()
    cached_names: dict[str, dict[str, str]] = {}
    images: dict[str, dict[str, str | None]] = {}
    for row in rows:
        stored = info_rows.get(int(row["id"])) or {}
        for definition_id, target_type in linked.items():
            value = stored.get(definition_id)
            if isinstance(value, str) and value and target_type is not None:
                # an entity the daemon already holds needs no query: its display name is in memory
                in_memory = target_type.get_entity_by_targetname(value)
                if in_memory is not None:
                    cached_names.setdefault(target_type.code, {})[value] = in_memory.display_name
                    images.setdefault(target_type.code, {})[value] = ser.entity_image(in_memory.data, target_type,
                                                                                      value)
                else:
                    wanted.add((target_type.id, value))
    names = cached_names
    if wanted:
        by_id = {entity_type_object.id: entity_type_object.code
                 for entity_type_object in server.entity_manager.entity_types.values()}
        for (type_id, target_name), name in (await context.run(repository.entity_names_for, wanted)).items():
            code = by_id.get(type_id)
            if code is not None:
                names.setdefault(code, {})[target_name] = name
        types_by_id = {one.id: one for one in server.entity_manager.entity_types.values()}
        for (type_id, target_name), data in (await context.run(repository.entity_data_for, wanted)).items():
            target_type = types_by_id.get(type_id)
            if target_type is not None:
                images.setdefault(target_type.code, {})[target_name] = ser.entity_image(data, target_type,
                                                                                        target_name)

    for row, item in zip(rows, items, strict=False):
        entity = entity_type.get_entity_by_targetname(str(row["target_name"]))
        item["infos"] = ser.listed_infos(definitions, int(row["id"]), info_rows, entity, names, images)
    if not sensitive:
        await mask_hidden_players(context, repository, server, [info for item in items for info in item["infos"]])


async def attach_players_stats(context: WebContext, repository: WebRepository, link: Any, player_type: Any,
                               definitions: Sequence[Any], items: list[dict[str, Any]]) -> None:
    """
    `players_stats` on each row of a page of countries: what the players of each one did together in
    `definitions` (ser.combined_stats). One query for the whole page - a GROUP BY over the player -> country
    link `link` and the values - never one per row and never one per player.

    `players_count` is usually on the rows already (the listing counted it to rank by), and it is what the
    players with no row for a stat are counted from; a page ranked by a stat of the country's own did not count
    it, so it is counted here.
    """
    codes = [str(item["target_name"]) for item in items]
    if any("players_count" not in item for item in items):
        counts = await context.run(repository.players_per_info_value, link.id, codes)
        for item in items:
            item.setdefault("players_count", int(counts.get(str(item["target_name"]), 0)))
    if not items or not definitions:
        for item in items:
            item["players_stats"] = []
        return
    inputs = ser.combined_inputs(player_type, definitions)
    totals = await context.run(repository.holders_stat_totals, link.id, [definition.id for definition in inputs],
                               codes)
    for item in items:
        item["players_stats"] = ser.combined_stats(player_type, definitions, int(item.get("players_count") or 0),
                                                   totals.get(str(item["target_name"]), {}), inputs)


async def group_members(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                        target_name: str) -> tuple[Any, list[int]] | None:
    """
    (the members' type, their ids) when `entity_type` is a group of another type's entities (#319) - a country,
    a clan - so its page can show what they did together: their favourites, their charts, their days, their
    stat changes (#385). None for a type that is no group.
    """
    link = ser.group_link(server.entity_manager, entity_type)
    if link is None:
        return None
    members_type, definition = link
    ids = await context.run(repository.info_holder_ids, definition.id, target_name)
    return members_type, ids


# A formula has no column to ORDER BY: every entity of the type is computed and sorted here, once for everybody who
# reads that ranking within FORMULA_ORDER_SECONDS, whatever their filters and their page. A slice at a time, because
# formulas are evaluated on the event loop (they read the live entities), which serves the game servers too.
FORMULA_ORDER_SECONDS = 60.0
INFO_ORDER_SECONDS = 3.0
FORMULA_SLICE = 200
# ...and the stats those formulas read, this many rows a query: one round trip per 200 rows was a tenth of the time
# on 44,000 players
FORMULA_READ = 2000


async def derived_values(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                         rows: Sequence[Any], stat_rows: Mapping[int, Any] | None = None) -> dict[int, Any]:
    """
    entity id -> the value of a derived stat (a KPD) for each row: from memory when cached, else from its stats.
    `stat_rows` (formula_stat_rows()) when the caller read them already, for more rows than these.
    """
    if stat_rows is None:
        stat_rows = await formula_stat_rows(context, repository, entity_type, definition, rows)
    # an entity that is not cached is built for the formula alone: only the stats it reads, not the 150 of a zombie
    # pack's players, which made ranking 44,000 players by KPD take half a minute of the event loop
    read = definition.formula_stat_keys
    values: dict[int, Any] = {}
    for row in rows:
        entity_id = int(row["id"])
        entity = entity_type.get_entity_by_targetname(str(row["target_name"]))
        if entity is None:
            entity = ser.detached_entity(entity_type, entity_id, row["target_name"], row.get("data"),
                                         stat_rows.get(entity_id) or {}, read)
            values[entity_id] = definition.formula_value(entity.to_context(read))
        else:
            values[entity_id] = definition.formula_value(entity.to_context())
    return values


async def formula_stat_rows(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                            rows: Sequence[Any]) -> dict[int, Any]:
    """The stored values a derived stat's formula reads, for `rows` (stat_values_for)."""
    inputs = ser.combined_inputs(entity_type, [definition])
    ids = [int(row["id"]) for row in rows]
    if not inputs or not ids:
        return {}
    return await context.run(repository.stat_values_for, ids, [stat.id for stat in inputs])


def _formula_orders(values: Mapping[int, Any]) -> dict[bool, list[int]]:
    """descending -> the entity ids in that order: a value that is not a number after the ones that are, ties by id."""
    ids = sorted(values)
    numbers = [one for one in ids if isinstance(values[one], (int, float)) and not isinstance(values[one], bool)]
    others = [one for one in ids if not isinstance(values[one], (int, float)) or isinstance(values[one], bool)]
    return {descending: sorted(numbers, key=values.__getitem__, reverse=descending) + others
            for descending in (True, False)}


def _info_orders(ids: Collection[int], keys: Mapping[int, Any]) -> dict[bool, list[int]]:
    """descending -> the entity ids by their `keys`: whoever has none last from either end, ties by id."""
    ids = sorted(ids)
    held = [one for one in ids if keys.get(one) is not None]
    blank = [one for one in ids if keys.get(one) is None]
    return {descending: sorted(held, key=keys.__getitem__, reverse=descending) + blank for descending in (True, False)}


async def info_order(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                     descending: bool) -> list[int]:
    """
    Every entity of the type ranked by one of its infos (a map's cooldown, a player's country): a number or a moment by
    its size, a text by its letters, one that names an entity by that entity's name - or by its place when the named
    type is a ladder (a badge by what it needs). One that says nothing (an empty text, a moment that never was) comes
    last from either end.
    """
    target_type = definition.value_entity_type
    ladder = target_type.ranked_by_info if target_type is not None else None

    async def compute() -> dict[bool, list[int]]:
        rows = await context.run(repository.entities_of_type, entity_type.id)
        stored = await context.run(repository.info_values_of, definition.id)
        values: dict[int, Any] = {}
        for index, row in enumerate(rows):
            # what the daemon holds is what the page shows: ahead of the database by a flush
            entity = entity_type.get_entity_by_targetname(str(row["target_name"]))
            values[int(row["id"])] = (entity.get_info_value(definition.info_key) if entity is not None
                                      else stored.get(int(row["id"]), definition.default_value))
            if index % FORMULA_READ == 0:
                await asyncio.sleep(0)
        names: dict[Any, Any] = {}
        if target_type is not None:
            unknown = []
            for name in {value for value in values.values() if isinstance(value, str) and value}:
                target = target_type.get_entity_by_targetname(name)
                if target is None:
                    unknown.append((target_type.id, name))
                elif ladder is not None:
                    names[name] = target.get_info_value(ladder.info_key)
                else:
                    names[name] = target.display_name.casefold()
            for start in range(0, len(unknown) if ladder is None else 0, 500):
                found = await context.run(repository.entity_names_for, unknown[start:start + 500])
                names |= {name: str(found.get((type_id, name), name)).casefold()
                          for type_id, name in unknown[start:start + 500]}

        def key(value: Any) -> Any:
            if target_type is not None:
                return names.get(value)
            if definition.value_type.is_numeric or isinstance(value, bool):
                number = float(value) if isinstance(value, (int, float)) else None
                return None if definition.value_type is ValueType.TIME and not number else number
            return str(value).casefold() if value not in (None, "") else None

        return await context.run(_info_orders, list(values), {one: key(value) for one, value in values.items()})

    # the players' is a big read, kept as a formula's is; any other type's is small, and its numbers are watched live
    kept = FORMULA_ORDER_SECONDS if entity_type.is_player else INFO_ORDER_SECONDS
    once = context.refreshed_async if entity_type.is_player else context.cached_async
    return (await once(("info_order", entity_type.id, definition.id, entity_type.definitions_version),
                       kept, compute))[descending]


PLAYTIME_ORDER_SECONDS = 300.0


async def playtime_order(context: WebContext, repository: WebRepository, player_type: Any, sort: str,
                         descending: bool) -> list[int]:
    """
    Every player by their playtime, or by the active part of it (`sort`). It adds up every session the server ever had,
    seconds of work on a million of them, so both orders are made in one read, kept, and made again meanwhile.
    """
    async def compute() -> dict[str, dict[bool, list[int]]]:
        rows = await context.run(repository.players_playtimes, player_type.id)
        return {key: await context.run(_formula_orders, {int(row["id"]): int(row[key] or 0) for row in rows})
                for key in ("playtime", "active_playtime")}

    return (await context.refreshed_async(("playtime_order", player_type.id), PLAYTIME_ORDER_SECONDS,
                                          compute))[sort][descending]


async def _formula_order(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                         descending: bool) -> list[int]:
    """
    Every entity of the type ranked by a derived stat, made again every FORMULA_ORDER_SECONDS (refreshed_async) - or by
    an info, which has no order of its own in SQL either (info_order), or by how many players have each one as their
    favourite (a favourites.FavouriteHolders).
    """
    if isinstance(definition, FavouriteHolders):
        rows = await context.run(repository.entities_of_type, entity_type.id)
        return _formula_orders({int(row["id"]): len(definition.players.get(row["target_name"], ())) for row in rows})[descending]
    if isinstance(definition, str):
        return await playtime_order(context, repository, entity_type, definition, descending)
    if isinstance(definition, EntityInfoDefinition):
        return await info_order(context, repository, entity_type, definition, descending)
    key = ("formula_order", entity_type.id, definition.id, entity_type.definitions_version)

    async def compute() -> dict[bool, list[int]]:
        rows = await context.run(repository.entities_of_type, entity_type.id)
        values: dict[int, Any] = {}
        for read_start in range(0, len(rows), FORMULA_READ):
            read = rows[read_start:read_start + FORMULA_READ]
            stat_rows = await formula_stat_rows(context, repository, entity_type, definition, read)
            for start in range(0, len(read), FORMULA_SLICE):
                values |= await derived_values(context, repository, entity_type, definition,
                                               read[start:start + FORMULA_SLICE], stat_rows)
                await asyncio.sleep(0)
        return await context.run(_formula_orders, values)

    # a minute old, the order is still answered while the next one is computed: on a server of 44,000 players that
    # takes seconds, and the visitor who came at the wrong minute used to wait for all of them. Only the first
    # reader of a ranking (or of a changed definition, a new key) waits.
    return (await context.refreshed_async(key, FORMULA_ORDER_SECONDS, compute))[descending]


def _page_of(order: Sequence[int], found: Collection[int], offset: int, limit: int) -> list[int]:
    """One page of `found` in `order`; an entity created since the order was computed comes last."""
    wanted = set(found)
    ranked = [one for one in order if one in wanted]
    if len(ranked) < len(wanted):
        ranked += sorted(wanted.difference(ranked))
    return ranked[offset:offset + limit]


async def page_by_formula(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                          listing: Callable[..., tuple[list[dict[str, Any]], int]], descending: bool, offset: int,
                          limit: int) -> tuple[list[dict[str, Any]], int]:
    """
    One page of a listing ranked by a derived stat, and how many it has: the best KPD first (or last), in the order
    a stored stat gets from SQL. `listing` is list_players or list_entities with the filters of the request. Each
    row gets its `value`, computed now: like a stored stat's, it can be ahead of the position. `definition` may be an
    info too (?sort_info=), a favourite (?sort_favourite=), or "playtime" / "active_playtime" (?sort=): its rows have
    no `value`.
    """
    order = await _formula_order(context, repository, entity_type, definition, descending)
    found, total = await context.run(listing, ids_only=True)
    page = await context.run(_page_of, order, [int(row["id"]) for row in found], offset, limit)
    if not page:
        return [], total
    rows, _ = await context.run(listing, limit=len(page), offset=0, entity_ids=page)
    if not isinstance(definition, (EntityInfoDefinition, FavouriteHolders, str)):
        values = await derived_values(context, repository, entity_type, definition, rows)
        for row in rows:
            row["value"] = values[int(row["id"])]
    return sorted(rows, key=lambda row: page.index(int(row["id"]))), total


async def formula_places(context: WebContext, repository: WebRepository, entity_type: Any, definition: Any,
                         listing: Callable[..., tuple[list[dict[str, Any]], int]], descending: bool) -> dict[int, int]:
    """entity id -> its place in the whole ranking by a derived stat, of everybody `listing` keeps: what a search shows."""
    order = await _formula_order(context, repository, entity_type, definition, descending)
    kept, _total = await context.run(listing, ids_only=True)
    ids = await context.run(_page_of, order, [int(row["id"]) for row in kept], 0, len(kept))
    return {entity_id: place for place, entity_id in enumerate(ids, start=1)}


async def name_entity_infos(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                            infos: Sequence[dict[str, Any]], sensitive: bool) -> None:
    """
    An entity's infos that point at another entity (a player's `clan`, their `country`) store its target name: a
    Steam group's SteamID64, a country code. Each gets the type it points at (`entity_type`) and the name to print
    (`display`) - from memory when that entity is loaded, else in one query for all of them - so a page shows
    "Blue Team" linking to the clan rather than 103582791461799180. A plain info gets `display` null. `sensitive` is
    attach_infos()'s.
    """
    wanted: list[tuple[int, str]] = []
    pending: list[tuple[dict[str, Any], Any]] = []
    for info in infos:
        definition = entity_type.infos.get(info.get("info_key"))
        target_type = definition.value_entity_type if definition is not None else None
        value = info.get("value")
        info.setdefault("display", None)
        if target_type is None or not isinstance(value, str) or not value:
            continue
        info["entity_type"] = target_type.code
        cached = target_type.get_entity_by_targetname(value)
        if cached is not None:
            info["display"] = cached.display_name
            # ...and its picture, drawn beside the name: a player's badge, their country's flag
            info["image"] = ser.entity_image(cached.data, target_type, value)
        else:
            wanted.append((target_type.id, value))
            pending.append((info, target_type))
    if wanted:
        names = await context.run(repository.entity_names_for, wanted)
        data = await context.run(repository.entity_data_for, wanted)
        for info, target_type in pending:
            info["display"] = names.get((target_type.id, info["value"]), info["value"])
            info["image"] = ser.entity_image(data.get((target_type.id, info["value"])), target_type, info["value"])
    if not sensitive:
        await mask_hidden_players(context, repository, server, infos)


def stat_columns(definitions: Sequence[Any]) -> list[dict[str, Any]]:
    """What the listing's `stats` columns are, so the page can render a header without guessing."""
    return [{"stat_key": definition.stat_key, "display_name": definition.display_name,
             "type": definition.stat_type.value, "is_main": definition.is_main,
             "is_derived": definition.is_derived} for definition in definitions]
