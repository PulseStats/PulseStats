"""
api/web/routes/entities.py

Browsing and editing the entities of a type: players, maps, weapons, teams, countries, bosses, the server
entity — whatever the game pack defines. One set of routes covers all of them, because the daemon treats them all
as entities with stats and infos.

    GET  /api/servers/{ref}/entity-types/{code}/entities      paged, searchable, sortable by any stat
    POST /api/servers/{ref}/entity-types/{code}/entities      add one by hand (a weapon, a map, a team...)
    GET  /api/servers/{ref}/entity-types/{code}/leaderboard   the type's main stat unless ?stat= says otherwise
    GET  /api/servers/{ref}/entities/{code}/{target_name}     one entity, every stat and info, with its rank
    GET  /api/servers/{ref}/entities/{code}/{target_name}/links   its rankings' first rows ("Most P90 kills")
    GET  /api/servers/{ref}/entities/{code}/{target_name}/links/{key}   one of them, ranked and paged (a tab)
    GET  /api/servers/{ref}/entities/{code}/{target_name}/best    a group's best member in every stat
    GET  /api/servers/{ref}/best                              the #1 of each type, for the server page's card
    PATCH/DELETE on that last one for the panel's corrections

Reading one entity prefers the cached object (`entity_type.get_entity_by_targetname`): that is the value the game
server is working with right now, which can be a flush newer than the database. An entity that is not cached is
read from the database and its values are merged into the type's definitions, so the shape is identical.

Writing goes through `entity_manager.edit_values(...)`, never through SQL: the next flush would otherwise
overwrite a direct UPDATE with the value still held in memory.
"""
from __future__ import annotations

import asyncio
import functools
import math
import time

from datetime import datetime
from typing import Annotated, Any, Collection

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import bars, listings, serializers as ser
from pulsestats.api.web.favourites import sortable_favourite
from pulsestats.core.Repository import RankingRules
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    NAIVE_UTC,
    Paging,
    can_see_type,
    client_ip,
    extra_columns,
    get_context,
    get_entity_type,
    get_paging,
    get_server,
    get_viewer,
    require,
    restricted_allowed,
    SORT_FAVOURITE,
    SORT_INFO,
    sortable_info,
    unseen_types,
    web_repository,
)
from pulsestats.api.web.repository import (
    INFO_NUMBER_OPS,
    INFO_TEXT_OPS,
    INFO_VALUE_OPS,
    TEXT_MAX_WORDS,
    InfoFilter,
    RankingSearch,
    WebRepository,
)
from pulsestats.api.web.routes import breakdowns, players as player_routes
from pulsestats.entity import breakdown
from pulsestats.entity import links as entity_link_specs
from pulsestats.api.web.schemas import EntityCreateBody, EntityValuesBody
from pulsestats.Constants import ValueType
from pulsestats.utils.common import utcnow, valid_target_name

router = APIRouter(prefix="/api/servers", tags=["entities"])

# How long a ranking's total (WebRepository.leaderboard_total) is kept: it counts every ranked row, ~130 ms on a
# server of 139k players, at every page of every ranking (17/12/2026)
LEADERBOARD_TOTAL_SECONDS = 60.0
MAX_INFO_FILTERS = 8
# how long the values a filter offers are kept (info_choices)
INFO_CHOICES_SECONDS = 60.0


def _hidden_allowed(viewer: Viewer) -> bool:
    return viewer.can(perms.PERM_HIDDEN_VIEW)


def _sensitive(viewer: Viewer) -> bool:
    return viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)


def _read_permission(entity_type: Any) -> str:
    """Players have their own permission: a role may browse players without seeing the rest of the schema."""
    return perms.PERM_PLAYERS_VIEW if entity_type.is_player else perms.PERM_ENTITIES_VIEW


def _require(viewer: Viewer, permission: str) -> None:
    if not viewer.can(permission):
        if not viewer.is_authenticated:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Sign in to use this ({permission})")
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({viewer.role_name}) is missing '{permission}'")


def _players_link(server: Any, entity_type: Any) -> Any:
    """
    The info of the members that makes them the people of this type's entities - a player's `country` - or
    None. A type says it is a group of another one's entities with its `data.subtype` rule (#319): the country
    and clan types do by default, and a pack can make any other the same way. None too when the rule names an
    info the members do not have, and then a group has no people.
    """
    return ser.group_info(server.entity_manager, entity_type)


def _members_type(server: Any, entity_type: Any) -> Any:
    """The type a group's members are of (a country's: the players), when it is a group (#319)."""
    link = ser.group_link(server.entity_manager, entity_type)
    return link[0] if link is not None else server.entity_manager.player_entity_type


async def _attach_players(context: WebContext, repository: WebRepository, server: Any,
                          entity_type: Any, payload: dict[str, Any], include_hidden: bool) -> None:
    """
    `players_count` and `players_stats` on one country.

    A country is the one built-in type whose content is not its own stats: nothing in a game ever increments a
    country's anything. Its people are what it has - a player's country is an info on the player - so how many
    of them there are is its number, and its page then lists them (`GET .../players?country=`).

    `players_stats` is what those people did together, the way a player's profile lists what one player did:
    every stat of the players that adds up (`ser.combined_aggregate`), summed in one GROUP BY - a point in time
    is the latest one, a derived stat is its formula over the totals, a bool or a string is left out.
    """
    definition = _players_link(server, entity_type)
    if definition is None:
        return
    code = payload["target_name"]
    counts = await context.run(repository.players_per_info_value, definition.id, [code])
    players = int(counts.get(code, 0))
    payload["players_count"] = players

    player_type = _members_type(server, entity_type)
    # what the members are, so the page can list them: the players page for players, else their type's listing
    payload["group_of"] = player_type.code
    payload["group_info_key"] = definition.info_key
    definitions = [stat for stat in player_type.stats.values()
                   if (include_hidden or not stat.is_hidden) and ser.combined_aggregate(stat) is not None]
    inputs = ser.combined_inputs(player_type, definitions)
    totals = await context.run(repository.holders_stat_totals, definition.id, [stat.id for stat in inputs], [code])
    payload["players_stats"] = ser.combined_stats(player_type, definitions, players, totals.get(code, {}), inputs)
    # the categories of the members' type, which is what `section` of each of those stats names
    payload["players_sections"] = player_type.sections
    main = server.main_stat(player_type)
    payload["players_main_stat"] = main.stat_key if main is not None else None
    # The head of its page (#330): what the members' own ranking list shows of each of them - their main stats,
    # in that order - added up, and how long they played together. The defaults of its tiles (`tiles`, #545).
    combined = {stat["stat_key"] for stat in payload["players_stats"]}
    payload["players_main"] = [stat.stat_key for stat in ser.listing_columns(player_type, server, include_hidden)[0]
                               if stat.stat_key in combined]
    if player_type.is_player:
        playtime = await context.run(repository.holders_playtime, definition.id, code)
        now = time.monotonic()
        for target_name, live in server.player_manager.sessions.items():   # the sittings not written yet
            member = player_type.get_entity_by_targetname(target_name)
            held = member.get_info_value(definition.info_key) if member is not None else None
            if isinstance(held, str) and held.strip() == code:
                playtime += int(live.totals(now).get("total") or 0)
        payload["players_playtime"] = playtime
    payload["tiles"] = ser.overview_tiles(entity_type, "group", include_hidden, player_type, payload["players_main"])


async def _group_favourites(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                            code: str, players: int, with_stats: bool = False,
                            hidden: Collection[str] = ()) -> list[dict[str, Any]]:
    """
    What a group's members prefer together (#385): their favourite team and weapon from the sum of their
    categorised stats (the way `players_stats` adds them up), and - for players - their favourite map from
    their breakdowns folded into one.
    """
    link = ser.group_link(server.entity_manager, entity_type)
    if link is None:
        return []
    members_type, definition = link
    favourites: list[dict[str, Any]] = []
    if members_type.favourites_available:
        definitions = [stat for stat in members_type.stats.values() if ser.combined_aggregate(stat) == "sum"]
        totals = await context.run(repository.holders_stat_totals, definition.id,
                                   [stat.id for stat in definitions], [code])
        values = {stat["stat_key"]: stat["value"]
                  for stat in ser.combined_stats(members_type, definitions, players, totals.get(code, {}))}
        favourites = ser.describe_favourites(members_type.favourites(lambda stat: values.get(stat.stat_key)),
                                             server.entity_manager, with_stats, hidden)
    if members_type.is_player:
        ids = await context.run(repository.info_holder_ids, definition.id, code)
        favourites = breakdown.order_favourites(
            members_type, favourites + await breakdowns.group_favourites(context, server, ids, with_stats, hidden))
    return favourites


def _filter_subtype(server: Any, code: str, subtype: str,
                    viewer: Viewer) -> tuple[tuple[int, str] | None, tuple[int, str, str, Any] | None]:
    """
    How `subtype`, a filter sub-type of `code` (#319), narrows a listing: (the info id, the value it must hold) -
    the Nemesis maps - or (#329) (the stat id, its column, the operator, the value) - the maps played 50 times.
    A sub-type the viewer may not see is no sub-type.
    """
    part = server.entity_manager.get_entity_type_by_code(subtype)
    if part is not None and not can_see_type(server, part, viewer):
        part = None
    narrowed = listings.subtype_filter(server, part) if part is not None and part.subtype is not None \
        and part.subtype.of == code else None
    if narrowed is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{subtype}' is not a sub-type of '{code}'")
    return narrowed


async def _info_filters(context: WebContext, repository: WebRepository, entity_type: Any, asked: list[str] | None,
                        viewer: Viewer) -> list[InfoFilter]:
    """
    ?info_filter=key:op:value, each one a condition on an info of the type: `is`, `not`, `has` (contains), `lacks`,
    `min`, `max` (a number, a unix time), and `empty` / `filled`, which take no value. An info that names another
    entity is looked for by its target name or its name, as ?info_value= is.
    """
    if asked and len(asked) > MAX_INFO_FILTERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"At most {MAX_INFO_FILTERS} info filters at once")
    filters = []
    for one in asked or []:
        key, _, rest = one.partition(":")
        op, _, value = rest.partition(":")
        value = value.strip()
        definition = entity_type.infos.get(key)
        if definition is None or (definition.is_hidden and not _hidden_allowed(viewer)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' is not an info of '{entity_type.code}'")
        numeric = definition.value_type.is_numeric
        ops = (*(INFO_NUMBER_OPS if numeric else INFO_TEXT_OPS), *INFO_VALUE_OPS)
        if op not in ops:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"info_filter '{key}' takes {', '.join(ops)}, not '{op}'")
        if op not in INFO_VALUE_OPS and not value:
            continue                                      # being typed: it narrows nothing yet
        values: tuple[Any, ...] = (value,)
        if op in INFO_VALUE_OPS:
            values = ()
        elif numeric:
            try:
                number = float(value)
            except ValueError:
                number = math.nan
            if not math.isfinite(number):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"info_filter '{key}' compares with a number") from None
            values = (number,)
        elif definition.value_entity_type is not None:
            target_type = definition.value_entity_type
            if await context.run(repository.get_entity_row, target_type.id, value) is None:
                values = tuple(await context.run(repository.entity_ids_named, target_type.id, value, _sensitive(viewer)))
            elif await _keeps_out(context, repository, target_type, value, viewer):
                values = ()
            op = {"has": "is", "lacks": "not"}.get(op, op)
        filters.append(InfoFilter(definition.id, op, values, definition.default_value, numeric))
    return filters


async def _keeps_out(context: WebContext, repository: WebRepository, target_type: Any, target_name: str,
                     viewer: Viewer) -> bool:
    """Whether that entity is a player who hid their profile from this viewer: a filter by their SteamID finds nothing."""
    return (target_type.is_player and not _sensitive(viewer)
            and bool(await context.run(repository.hidden_profiles, target_type.id, [target_name])))


def _searched_info_ids(definitions: Any, viewer: Viewer) -> list[int]:
    """
    The infos a free-text search looks inside: the string-ish ones, never a number or a bool. Not the ones that name a
    player for who may not see the hidden ones: _search_targets finds the others by their name or SteamID.
    """
    return [one.id for one in definitions if one.value_type in (ValueType.STRING, ValueType.ENTITY)
            and (_sensitive(viewer) or one.value_entity_type is None or not one.value_entity_type.is_player)]


async def _search_targets(context: WebContext, repository: WebRepository, info_definitions: Any,
                          search: str | None, viewer: Viewer) -> dict[int, list[str]]:
    """
    "search the chat for Alice": info id -> the target names of the entities it may point at whose name matches. A
    message row holds the sender's SteamID and not their name, so without this a type whose subject is another entity
    could only ever match somebody who typed a full SteamID.
    """
    targets: dict[int, list[str]] = {}
    for definition in info_definitions if search else ():
        if definition.value_entity_type is not None:
            matches = await context.run(repository.entity_ids_named, definition.value_entity_type.id, search,
                                        _sensitive(viewer))
            if matches:
                targets[definition.id] = matches
    return targets


async def _ranking_search(context: WebContext, repository: WebRepository, entity_type: Any, viewer: Viewer, search: str | None,
                          info_filter: list[str] | None, min_value: float | None, max_value: float | None,
                          created_since: datetime | None, created_before: datetime | None) -> RankingSearch:
    """What a ranking is searched by, read as the listing of the entities reads the same parameters."""
    search = (search or "").strip()
    definitions = ser.listed_info_definitions(entity_type, _hidden_allowed(viewer)) if search else []
    targets = await _search_targets(context, repository, definitions, search, viewer)
    return RankingSearch(
        search=search,
        search_info_ids=tuple(_searched_info_ids(definitions, viewer)),
        search_info_targets=tuple((key, tuple(names)) for key, names in targets.items()),
        info_filters=tuple(await _info_filters(context, repository, entity_type, info_filter, viewer)),
        min_value=min_value, max_value=max_value, created_since=created_since, created_before=created_before)


@router.get("/{server_ref}/entity-types/{code}/infos/{info_key}/choices")
async def info_choices(
    code: str,
    info_key: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The values the entities of a type hold for one info, the most common first, each with its `name` when it names an
    entity: what the info filter of the type's page offers. Empty for the players and the logs, whose values are as
    many as they are.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    definition = entity_type.infos.get(info_key)
    if definition is None or (definition.is_hidden and not _hidden_allowed(viewer)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{info_key}' is not an info of '{code}'")
    if entity_type.is_player or entity_type.is_log:
        return {"items": []}
    found = await context.cached(("info_choices", definition.id), INFO_CHOICES_SECONDS, repository.info_choices,
                                 definition.id)
    target_type = definition.value_entity_type
    names = (await context.run(repository.entity_names_for, [(target_type.id, one["value"]) for one in found])
             if target_type is not None and found else {})
    return {"items": [{**one, "name": names.get((target_type.id, one["value"])) if target_type is not None else None}
                      for one in found]}


@router.get("/{server_ref}/entity-types/{code}/entities")
async def list_entities(
    code: str,
    search: str | None = Query(None, max_length=128,
                               description="Matches the target name, a player's name, or any text info "
                                           "(a chat message's own text)"),
    stat: str | None = Query(None, description="Sort by this stat instead of by newest"),
    info: str | None = Query(None, description="Only entities whose `info` holds exactly `info_value`"),
    info_value: str | None = Query(None, max_length=255,
                                   description="The value `info` must hold (needs ?info=). For an info that points "
                                               "at another entity, a name works too: a player's name matches "
                                               "the messages of every player it names"),
    info_filter: Annotated[list[str] | None, Query(
        description="A condition on any info of the type, key:op:value (nominate_only:has:Leader, min_players:max:30, "
                    "nominate_only:empty). Ops: is, not, has, lacks for a text, is, not, min, max for a number, empty and "
                    "filled for both. Repeat it: all of them hold")] = None,
    order: str = Query("desc", pattern="^(asc|desc)$"),
    text: str | None = Query(None, max_length=128,
                             description="Only entities whose own text holds this (a chat message's words), "
                                         "case-insensitive and taken literally - never a name or an id"),
    text_match: str = Query("contains", pattern="^(contains|words|exact)$",
                            description="How ?text= is read: the phrase as typed, anywhere (contains); every "
                                        "word of it, in any order (words); or the whole text (exact)"),
    min_value: float | None = Query(None, allow_inf_nan=False,
                                    description="Only entities whose `stat` is at least this (needs ?stat=)"),
    max_value: float | None = Query(None, allow_inf_nan=False,
                                    description="Only entities whose `stat` is at most this (needs ?stat=)"),
    created_since: Annotated[datetime | None, NAIVE_UTC,
                             Query(description="Only entities created at or after this moment")] = None,
    created_before: Annotated[datetime | None, NAIVE_UTC,
                              Query(description="Only entities created at or before this moment")] = None,
    players_stat: str | None = Query(None, description="Countries only: rank them by what their players did "
                                                       "together in this player stat"),
    by_players_count: bool = Query(False, description="Countries only: rank them by how many players are from "
                                                      "each (#269), the way any stat ranks them"),
    players_how: str | None = Query(None, pattern="^(average|total)$",
                                    description="Groups only: rank by what one of their members holds on average "
                                                "in the players stat, or by all of it added up. Default: the "
                                                "type's choice (data.group_ranking), else the average"),
    subtype: str | None = Query(None, max_length=64,
                                description="Only the entities of this filter sub-type of the type (#319): the "
                                            "maps a 'nemesis_map' type's rule (infos.type == 'Nemesis') holds"),
    period: str | None = Query(None, max_length=200, pattern=player_routes.PERIOD_FILTER,
                               description="Only the entities created while this period was open (#273): "
                                                    "the chat of one map, one day, one week. Its id, as "
                                                    "GET .../periods answers it; an open period runs until now"),
    around: int | None = Query(None, ge=1, description="Open the page of the whole listing, newest first or as "
                                                    "?order= says, that holds this entity id (a chat message "
                                                    "found by a search, #272). Answers that page's offset"),
    trend_days: int = Query(7, ge=1, le=365, description="Over how many days a non-player trend is measured (players use their last session)"),
    sort_info: str | None = SORT_INFO,
    sort_favourite: str | None = SORT_FAVOURITE,
    extra: list[tuple[str, str]] = Depends(extra_columns),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    One page of the entities of a type. Everything but `limit`/`offset` is the panel's search: `search` over the
    name, a stat to sort by, a range on that stat (the weapons with more than 100 kills), a range on when the
    entity first appeared, and `info`/`info_value` for an exact match on one info. A value range needs `?stat=`:
    it is that stat's value being compared.

    Every row carries two sets of columns, because a type's content is not always a number:

    * `stats` - the type's main stats, each with the trend described by `trend`. A listing of weapons says how
      much each one is used without opening it, the same way a listing of players leads with their skill.
    * `infos` - the type's infos, in the order the pack defined them. This is what a type whose content *is* its
      infos needs: a chat message has no stats at all, so who said it and what they said are both here, and a
      listing of them without this could only show synthetic ids and a timestamp.

    `?search=` covers the text of those infos too, and `?info=player&info_value=<steamid>` is "only the ones
    this player sent". `?info_filter=` is a condition on any info, as many as needed: the maps a leader may nominate
    (`nominate_only:has:Leader`) with at most 30 players (`min_players:max:30`).

    `?text=` is the search a player's chat history has (#216): only the text infos themselves, never the name of
    who said it - on a history narrowed to Alice, `?search=Alice` matches every line she ever wrote, because
    she is the sender of all of them. `?text_match=` says how it is read (the phrase anywhere, every word in any
    order, or the whole message), and `created_since`/`created_before` are the date range of the same search.
    `?period=<id>` is that range taken from a period (#273) - the chat of one map, one day, one week - and the
    answer's `period` says which one it was.

    A country also carries what its players did together (#162): `players_stats` lists the players' main
    stats as columns, each row's `players_stats` holds the country's combined value of each - summed, the latest
    for a point in time, a derived stat computed from the totals - and `?players_stat=<player stat>` ranks the
    countries by one of them instead of by how many players they have. `?by_players_count=true` ranks them by
    that head count instead (#269), the `Players` column's own sort.
    """
    entity_type = get_entity_type(server, code, viewer)
    # a filter sub-type's own listing (#347) is its super type's, narrowed by its rule
    if entity_type.subtype is not None and not entity_type.subtype.groups and not subtype:
        super_type = server.entity_manager.get_entity_type_by_code(entity_type.subtype.of)
        if super_type is not None and super_type is not entity_type:
            code, subtype, entity_type = super_type.code, entity_type.code, super_type
    _require(viewer, _read_permission(entity_type))
    if (min_value is not None or max_value is not None) and not stat:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "min_value and max_value narrow the stat being sorted by: send ?stat= too")
    if info_value is not None and not info:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "info_value needs ?info= to say which info it matches")

    # "what was said on that map" (#273): a period is a window of time on this server, so it narrows the same
    # range as created_since / created_before, and a range sent with it narrows it further
    period_payload = None
    created_windows = None
    if period is not None and not period.isdigit():
        # every period of a kind that was about one thing (map:ze_mako): each time that map was played
        period_kind, scope = player_routes.split_period_filter(server, period)
        spans = await context.run(repository.scope_periods, server.id, period_kind, scope)
        created_windows = [(span.get("started_at"), span.get("ended_at")) for span in spans]
        period_type = server.period_manager.types.get(period_kind)
        period_payload = {"id": None, "key": period, "kind": period_kind, "scope_target_name": scope,
                          "display_name": getattr(period_type, "display_name", period_kind),
                          "periods": len(spans), "started_at": None, "ended_at": None, "is_open": False}
        period = None
    if period is not None:
        window = await context.run(repository.get_period, int(period))
        if window is None or int(window["server_id"]) != server.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
        started, ended = window.get("started_at"), window.get("ended_at")
        if started is not None:
            created_since = started if created_since is None else max(created_since, started)
        if ended is not None:
            created_before = ended if created_before is None else min(created_before, ended)
        period_type = server.period_manager.types.get(window["kind"])
        period_payload = {**ser.period_row(window, getattr(period_type, "display_name", None)), "key": str(period)}

    info_definitions = ser.listed_info_definitions(entity_type, _hidden_allowed(viewer))
    filter_info_id = None
    if info:
        chosen_info = entity_type.infos.get(info)
        if chosen_info is None or (chosen_info.is_hidden and not _hidden_allowed(viewer)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{info}' is not an info of '{code}'")
        filter_info_id = chosen_info.id
    # "only the messages Alice sent" (#270). An entity info stores a target name - for a player, a SteamID - so
    # an exact match alone made the advanced search useless to anybody who knows the sender by name. A value
    # that IS a target name of the type the info points at is still matched exactly; anything else is read as a
    # name and matches every entity of that type it names, the way ?search= resolves senders.
    info_values: list[str] | None = None
    if filter_info_id is not None and info_value is not None:
        info_values = [info_value]
        target_type = entity_type.infos[info].value_entity_type
        needle = info_value.strip()
        if target_type is not None and needle:
            exact = await context.run(repository.get_entity_row, target_type.id, needle)
            if exact is None:
                named = await context.run(repository.entity_ids_named, target_type.id, needle, _sensitive(viewer))
                if named:
                    info_values = named
            elif await _keeps_out(context, repository, target_type, needle, viewer):
                info_values = []
    info_filters = await _info_filters(context, repository, entity_type, info_filter, viewer)
    # "the Nemesis maps" (#319): a filter sub-type of this type is this listing, narrowed by the sub-type's rule
    stat_filter = None
    if subtype:
        if info:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Narrow by ?subtype= or by ?info=, not both")
        by_info, stat_filter = _filter_subtype(server, code, subtype, viewer)
        if by_info is not None:
            filter_info_id, info_values = by_info[0], [by_info[1]]
    searchable_infos = _searched_info_ids(info_definitions, viewer)
    # which infos ?text= looks inside: the type's own words only. An entity info holds a SteamID or a map's
    # target name, which is who or where, not what was said (#216).
    text = (text or "").strip() or None
    text_infos = [definition.id for definition in info_definitions if definition.value_type == ValueType.STRING]
    if text and not text_infos:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{code}' has no text info for ?text= to search")
    if text and text_match == "words" and len(text.split()) > TEXT_MAX_WORDS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"A search for every word takes at most {TEXT_MAX_WORDS} of them: search the "
                            "phrase instead")

    search_info_targets = await _search_targets(context, repository, info_definitions, search, viewer)

    sort_stat_id, sort_column = None, None
    derived_sort = None
    if stat:
        definition = entity_type.stats.get(stat)
        if definition is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{stat}' is not a stat of '{code}'")
        if definition.is_hidden and not _hidden_allowed(viewer):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{stat}' is not a stat of '{code}'")
        if definition.is_derived:
            # a computed stat has no column to order by, nor a value to narrow the listing with
            if min_value is not None or max_value is not None:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    f"'{stat}' is computed from other stats: it has no stored value to narrow by")
            derived_sort = definition
        else:
            sort_stat_id, sort_column = definition.id, definition.stat_type.column

    by_info_key = sortable_info(entity_type, sort_info, _hidden_allowed(viewer))
    if by_info_key is not None:
        if stat or players_stat or by_players_count:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rank by ?sort_info= alone, not with a stat as well")
        if sort_favourite:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rank by ?sort_info= or by ?sort_favourite=, not both")
        derived_sort = by_info_key                 # an order worked out apart from the listing, as a formula's is
        extra = [*extra, ("info", by_info_key.info_key)]

    by_favourite = await sortable_favourite(context, server, entity_type, sort_favourite, viewer)
    if by_favourite is not None:
        if stat or players_stat or by_players_count:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rank by ?sort_favourite= alone, not with a stat as well")
        derived_sort = by_favourite

    hide_private = entity_type.is_player and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    # A country counts no stat of its own, so what there is to rank it by is its players: how many are from it
    # (#152), or what they did together in one of their stats (#162). Hard-coded on the country type on
    # purpose - it is a built-in type, so what its entities are is not a pack's decision.
    country_definition = _players_link(server, entity_type)
    holders_info_id = country_definition.id if country_definition is not None else None
    player_type = _members_type(server, entity_type)
    holders_sort, ranked_by_players = None, None
    # A country with nothing chosen used to be ranked by how many players are from it, which on a server where
    # most countries have one or two players is the tie-breaker's order - the entity id, so first seen (#208).
    # The honest default is the same question the players page answers, asked of a country: what its players did
    # together in the stat this server ranks players by.
    if by_players_count:
        # "Players" is a column like every other on the countries page, so it sorts like one (#269): the head
        # count the repository already counts per row, ordered by itself (holders_sort stays None)
        if country_definition is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "by_players_count ranks countries by their players: this is not a country, or "
                                "its sub-type rule links it to no members (#319)")
        if stat or players_stat:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Rank by ?by_players_count= alone, not with ?stat= or ?players_stat=")
    info_sort = None
    if not players_stat and not stat and not by_players_count and by_info_key is None and country_definition is not None:
        # the type's own choice: how many members each has (a clan), or a number of its own (what a badge needs)
        by_players_count = entity_type.ranked_by_players and around is None
        info_sort = entity_type.ranked_by_info if around is None else None
        if info_sort is not None and info_sort.is_hidden and not _hidden_allowed(viewer):
            info_sort = None
        main = ser.players_ranking_stat(entity_type, server)
        if main is not None and (not main.is_hidden or _hidden_allowed(viewer)):
            players_stat = main.stat_key
    if players_stat:
        if country_definition is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "players_stat ranks countries by their players: this is not a country, or the "
                                "sub-type rule links it to no members (#319)")
        if stat:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rank by ?stat= or by ?players_stat=, not both")
        ranked_by_players = player_type.stats.get(players_stat)
        if ranked_by_players is None or (ranked_by_players.is_hidden and not _hidden_allowed(viewer)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{players_stat}' is not a stat of players")
        aggregate = ser.combined_aggregate(ranked_by_players)
        if aggregate not in ("sum", "max"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{players_stat}' has no stored total to rank by (a derived stat is computed "
                                "from the totals, a bool or a string does not add up)")
        # their average (the default, data.group_ranking) or their total; a point in time is always its latest
        players_how = players_how if aggregate == "sum" and players_how else \
            ser.players_ranking_how(entity_type, ranked_by_players)
        holders_sort = (ranked_by_players.id, ranked_by_players.stat_type.column, ranked_by_players.initial_value,
                        "AVG" if players_how == "average" else aggregate.upper())
    # "Go to message" (#272): the page of the whole log that holds one row, so what was said around it can be
    # read. It is the unfiltered listing on purpose - a search is what found the message, and the point is to
    # leave it - so it refuses to be combined with one rather than answering a page of something else.
    offset = paging.offset
    if around is not None:
        narrowed = [name for name, value in (("search", search), ("text", text), ("info", info), ("stat", stat),
                                             ("players_stat", players_stat), ("min_value", min_value),
                                             ("max_value", max_value), ("created_since", created_since),
                                             ("created_before", created_before), ("period", period),
                                             ("subtype", subtype), ("info_filter", info_filter or None))
                    if value not in (None, "")]
        if narrowed or by_players_count or derived_sort is not None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "?around= opens the whole listing at one entity: send it without "
                                + ", ".join(f"?{name}=" for name in narrowed or ["by_players_count"]))
        position = await context.run(repository.entity_position, entity_type.id, around, order == "desc")
        if position is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{around} is not an entity of '{code}'")
        offset = position // paging.limit * paging.limit
    listing = functools.partial(repository.list_entities, entity_type.id, search, sort_stat_id, sort_column,
                                order == "desc", exclude_hidden_profiles=hide_private, min_value=min_value,
                                max_value=max_value, created_since=created_since, created_before=created_before,
                                search_info_ids=searchable_infos, info_id=filter_info_id, info_value=info_values,
                                search_info_targets=search_info_targets, holders_info_id=holders_info_id,
                                holders_sort=holders_sort, text=text, text_info_ids=text_infos,
                                text_match=text_match, stat_filter=stat_filter, created_windows=created_windows,
                                info_filters=info_filters,
                                info_sort=(info_sort.id, info_sort.default_value) if info_sort is not None else None)
    if derived_sort is not None:
        rows, total = await listings.page_by_formula(context, repository, entity_type, derived_sort, listing,
                                                     order == "desc", offset, paging.limit)
    else:
        rows, total = await context.run(listing, limit=paging.limit, offset=offset)
    items = []
    for row in rows:
        item = ser.entity_row(row, entity_type)
        if derived_sort is not None:
            item["value"] = row.get("value")
        elif sort_stat_id is not None:
            cached = entity_type.get_entity_by_targetname(str(row["target_name"]))
            item["value"] = (cached.get_stat_value(stat) if cached is not None
                             else ser.value_from_row(entity_type.stats[stat].stat_type, row))
        if "holders" in row:
            item["players_count"] = int(row["holders"] or 0)
        items.append(item)

    # the columns: the admin's choice (data.ranking_columns), else the main stats and the infos the pack put in
    # the ranking (value_config.ranking, #274); the search above still looks inside the same infos it always did,
    # so choosing a column never narrows what a search finds
    definitions, shown_infos, columns = ser.listing_columns(entity_type, server, _hidden_allowed(viewer),
                                                            table="entities", extra=extra)
    trend = await listings.attach_stats(context, repository, server, entity_type, definitions, rows, items,
                                        trend_days)
    await listings.attach_infos(context, repository, server, entity_type, shown_infos, rows, items,
                                _sensitive(viewer))
    payload = ser.page(items, total, paging.limit, offset)
    payload["around"] = around
    # the period the listing is narrowed to (#273), so the page can say "the chat of ze_a, 28 Nov" without asking
    payload["period"] = period_payload
    payload["entity_type"] = ser.entity_type_summary(entity_type, total, server)
    payload["stats"] = listings.stat_columns(definitions)
    payload["infos"] = ser.info_columns(shown_infos)
    payload["columns"] = columns
    payload["sorted_by"] = stat
    payload["trend"] = trend
    payload["trend_days"] = trend["days"]
    if country_definition is not None:
        # its members' stats the table shows (its "member:" columns: by default the players' main stats, as the
        # players page leads with them), plus the one the page is ranked by
        player_stats = list({column["key"]: player_type.stats[column["key"]] for column in columns
                             if column["kind"] in ("member", "member_avg")}.values())
        if ranked_by_players is not None and ranked_by_players not in player_stats:
            player_stats.append(ranked_by_players)
        await listings.attach_players_stats(context, repository, country_definition, player_type, player_stats,
                                            items)
        payload["players_stats"] = listings.stat_columns(player_stats)
        payload["players_sorted_by"] = players_stat
        payload["players_sorted_how"] = players_how if players_stat else None
        payload["sorted_by_players_count"] = by_players_count
        payload["sorted_by_info"] = info_sort.info_key if info_sort is not None else None
    if by_info_key is not None:
        payload["sorted_by_info"] = by_info_key.info_key
    payload["sorted_by_favourite"] = by_favourite.group if by_favourite is not None else None
    # the bars an admin drew in the table (data.ranking_bars), a group's member columns' too
    payload["bars"] = await bars.attach_bars(context, repository, server, entity_type, columns, rows, items)
    return payload


@router.post("/{server_ref}/entity-types/{code}/entities", status_code=status.HTTP_201_CREATED)
async def create_entity(
    code: str,
    body: EntityCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_ENTITIES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add one entity of a type the game server does not create itself: a weapon the pack forgot, a map that is not
    in rotation yet, a team, a boss. Types with `auto_create` get theirs from the events; this is the way in for
    the ones that do not (which is the default since entity types stopped auto-creating).

    Players are refused on purpose: a player entity's target name is their SteamID and the daemon creates it when
    they connect, with their session and their profile. Adding one by hand would make a row no login matches.

    The row is inserted here (so a duplicate is a 409 instead of a silent no-op), then the entity is loaded
    through the entity manager, so the object the game server works with from now on is the one that was just
    created - and the starting values go through `edit_values`, which applies the stats' limits.
    """
    entity_type = get_entity_type(server, code)
    if entity_type.is_player:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Players are created by the game server when someone connects, not here")
    if entity_type.code == "server":
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{server.short_name}' already has its server entity")

    target_name = valid_target_name(body.target_name)
    if target_name is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "target_name must be 1-128 characters without leading or trailing spaces")
    if (entity_type.get_entity_by_targetname(target_name) is not None
            or await context.run(repository.get_entity_row, entity_type.id, target_name) is not None):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{code} '{target_name}' already exists on {server.short_name}")

    data = dict(body.data or {})
    if body.display_name:
        data["display_name"] = body.display_name
    if body.image:
        data["image"] = body.image
    if data.get("links") is not None:
        # the rankings its page shows (entity/links.py): refused here rather than ignored on every view
        try:
            entity_link_specs.parse_links(data["links"])
        except ValueError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    entity_id = await context.run(repository.create_entity, server.id, entity_type.id, target_name, data)

    entity = entity_type.create_entity(entity_id, target_name, data)
    if body.stats or body.infos:
        try:
            await server.entity_manager.edit_values(code, target_name, body.stats, body.infos,
                                                    server.config.to_context())
        except ValueError as error:
            # the row stays: it was created, and the panel shows the entity with the values that did apply
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None

    await context.audit(viewer, "entity.create", f"server:{server.short_name}/{code}:{target_name}",
                        {"entity_id": entity_id, "data": data, "stats": body.stats, "infos": body.infos},
                        client_ip(request))
    payload = ser.entity(entity, _hidden_allowed(viewer), entity_manager=server.entity_manager)
    payload["entity_id"] = entity_id
    return payload


@router.get("/{server_ref}/entity-types/{code}/leaderboard")
async def leaderboard(
    code: str,
    stat: str | None = Query(None, description="Defaults to the type's main stat (the server's main_player_stat)"),
    subtype: str | None = Query(None, max_length=64,
                                description="Only the entities of this filter sub-type of the type (#331): the "
                                            "ranking of the maps a 'nemesis_map' type's rule holds"),
    bots: str | None = Query(None, pattern="^(with|without|only)$",
                             description="Players only: with bots, without them (the server's best player is a "
                                         "person), or only them. Unset: the server's RankingShowBots (no bots by "
                                         "default)"),
    trend_days: int = Query(7, ge=1, le=365, description="Over how many days a non-player trend is measured (players use their last session)"),
    order: str = Query("desc", pattern="^(desc|asc)$",
                       description="desc: the highest first (the ranking), asc: the lowest first"),
    search: str | None = Query(None, max_length=128, description="Only the ones this finds: a name, a target name, a text "
                                                                "info. Each keeps its `rank` in the whole ranking"),
    info_filter: Annotated[list[str] | None, Query(
        description="A condition on any info of the type, key:op:value, as the listing of the entities takes it")] = None,
    min_value: float | None = Query(None, allow_inf_nan=False,
                                    description="Only the ones whose ranked stat is at least this"),
    max_value: float | None = Query(None, allow_inf_nan=False,
                                    description="Only the ones whose ranked stat is at most this"),
    created_since: Annotated[datetime | None, NAIVE_UTC,
                             Query(description="Only the ones first seen at or after this moment")] = None,
    created_before: Annotated[datetime | None, NAIVE_UTC,
                              Query(description="Only the ones first seen at or before this moment")] = None,
    sort_info: str | None = SORT_INFO,
    sort_favourite: str | None = SORT_FAVOURITE,
    extra: list[tuple[str, str]] = Depends(extra_columns),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The ranking of a type by one stat. Without `?stat=` it is the stat the daemon itself ranks by
    (`Server.main_stat`), which is what `!top` in game and the website's default leaderboard show.
    It takes the search and the filters of the listing of the entities; what they find keeps its place in the whole
    ranking.
    """
    entity_type = get_entity_type(server, code, viewer)
    # a filter sub-type's own ranking (#347) is its super type's, narrowed by its rule
    if entity_type.subtype is not None and not entity_type.subtype.groups and not subtype:
        super_type = server.entity_manager.get_entity_type_by_code(entity_type.subtype.of)
        if super_type is not None and super_type is not entity_type:
            code, subtype, entity_type = super_type.code, entity_type.code, super_type
    _require(viewer, _read_permission(entity_type))

    part = server.entity_manager.get_entity_type_by_code(subtype) if subtype else None
    if stat:
        definition = entity_type.stats.get(stat)
    else:
        # ...ranked by its own choice of the super type's stats when it makes one: the Nemesis maps by Nemesis
        # kills, while every map is ranked by boss wipes (#347)
        chosen = server.main_stat(part) if part is not None else None
        definition = chosen if chosen is not None and entity_type.stats.get(chosen.stat_key) is chosen \
            else server.main_stat(entity_type)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"'{code}' has no leaderboard stat" if not stat else f"'{stat}' is not a stat of '{code}'")
    if definition.is_hidden and not _hidden_allowed(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{definition.stat_key}' is not a stat of '{code}'")

    hide_privately = entity_type.is_player and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    by_info, by_stat = _filter_subtype(server, code, subtype, viewer) if subtype else (None, None)
    bot_filter = {None: None, "with": None, "without": False, "only": True}[bots] if entity_type.is_player else None
    # the server's ranking rules (RankingShowBots, RankingInactiveDays): no bots unless asked about, and nobody
    # away for too long - a ranking is of the players who play here
    server_rules = server.ranking_rules()
    rules = (RankingRules(hide_bots=bots is None and server_rules.hide_bots, active_since=server_rules.active_since)
             if entity_type.is_player else None)
    searched = await _ranking_search(context, repository, entity_type, viewer, search, info_filter, min_value, max_value,
                                     created_since, created_before)
    places: dict[int, int] = {}
    by_info_key = sortable_info(entity_type, sort_info, _hidden_allowed(viewer))
    by_favourite = await sortable_favourite(context, server, entity_type, sort_favourite, viewer)
    if by_info_key is not None and by_favourite is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rank by ?sort_info= or by ?sort_favourite=, not both")
    # an order of its own, apart from the stat: an info's, or how many players prefer each one
    apart = by_info_key or by_favourite
    ordered_by = apart or definition
    if by_info_key is not None:
        extra = [*extra, ("info", by_info_key.info_key)]
        if min_value is not None or max_value is not None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "min_value and max_value narrow a stat, not ?sort_info=")
    if definition.is_derived or apart is not None:
        if min_value is not None or max_value is not None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{definition.stat_key}' is computed from other stats: it has no stored value to narrow by")
        # a computed stat (a KPD) has no column to rank by: the order is worked out apart from the listing
        if entity_type.is_player:
            if by_info or by_stat:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    f"A sub-type's players cannot be ranked by '{sort_info or definition.stat_key}'")
            listing = functools.partial(repository.list_players, server.id, entity_type.id,
                                        include_hidden=not hide_privately, bots=bot_filter,
                                        exclude_hidden_ranks=hide_privately,      # a hidden rank is not ranked
                                        rules=rules)
        else:
            listing = functools.partial(repository.list_entities, entity_type.id,
                                        exclude_hidden_profiles=hide_privately,
                                        info_id=by_info[0] if by_info else None,
                                        info_value=by_info[1] if by_info else None, stat_filter=by_stat)
        whole = listing
        if searched.active:
            found, _count = await context.run(functools.partial(
                repository.list_entities, entity_type.id, searched.search or None, ids_only=True,
                exclude_hidden_profiles=hide_privately, search_info_ids=searched.search_info_ids,
                search_info_targets=dict(searched.search_info_targets), info_filters=searched.info_filters,
                created_since=created_since, created_before=created_before))
            listing = functools.partial(listing, entity_ids=[int(row["id"]) for row in found])
        rows, total = await listings.page_by_formula(context, repository, entity_type, ordered_by, listing,
                                                     order == "desc", paging.offset, paging.limit)
        if searched.active and rows:
            places = await listings.formula_places(context, repository, entity_type, ordered_by, whole, order == "desc")
    else:
        ranked = (definition.id, definition.stat_type.column, hide_privately, by_info[0] if by_info else None,
                  by_info[1] if by_info else None, by_stat, bot_filter)
        # the rules' active_since moves with the clock: the same minute is the same total
        since = rules.active_since.replace(second=0, microsecond=0) if rules and rules.active_since else None
        # a search's is counted with it: every text typed would be a key of its own in the cache
        total = None if searched.active else await context.cached(
            ("leaderboard_total", repr(ranked), rules and rules.hide_bots, since),
            LEADERBOARD_TOTAL_SECONDS, repository.leaderboard_total, *ranked, rules)
        rows, total = await context.run(repository.leaderboard, definition.id, definition.stat_type.column,
                                        paging.limit, paging.offset, hide_privately,
                                        by_info[0] if by_info else None, by_info[1] if by_info else None, by_stat,
                                        bot_filter, order == "desc", rules, total, searched)
        # a total kept from a minute ago can be behind the rows read now
        total = max(total, paging.offset + len(rows))
    items = []
    for index, row in enumerate(rows):
        cached = entity_type.get_entity_by_targetname(str(row["target_name"]))
        value = (row.get("value") if definition.is_derived or cached is None
                 else cached.get_stat_value(definition.stat_key))
        items.append({
            "rank": row.get("place") or places.get(int(row["id"])) or paging.offset + index + 1,
            "target_name": row["target_name"],
            "name": row.get("current_name") or (row.get("data") or {}).get("display_name") or row["target_name"],
            "image": ser.entity_image(row.get("data"), entity_type, row["target_name"]),
            "value": value,
            "last_seen": ser.iso(row.get("last_seen")),
            # the row's dates, for the "First seen" and "Last change" columns an admin can add (data.ranking_columns)
            "created_at": ser.iso(row.get("created_at") or row.get("first_joined")),
            "updated_at": ser.iso(row["entity_updated_at"] if "entity_updated_at" in row else row.get("updated_at")),
            "online": entity_type.is_player and server.player_manager.is_online(str(row["target_name"])),
        })

    # the ranked stat leads every row (it is what the ranking is), the table's other columns follow it: the admin's
    # choice (data.ranking_columns), else the main stats and the infos the pack put in the ranking (#274)
    listed, ranked_infos, columns = ser.listing_columns(entity_type, server, _hidden_allowed(viewer), leaderboard=True,
                                                         extra=extra)
    others = [other for other in listed if other.stat_key != definition.stat_key]
    # the ranked stat is the row's "value" column: where the choice put that stat, else right after the name
    ranked_ref = {"kind": "stat", "key": definition.stat_key}
    if ranked_ref in columns:
        columns = [{"kind": "builtin", "key": "value"} if column == ranked_ref else column for column in columns]
    else:
        names = [index for index, column in enumerate(columns)
                 if column["kind"] == "builtin" and column["key"] in ("rank", "image", "name", "target_name")]
        at = names[-1] + 1 if names else 0
        columns = [*columns[:at], {"kind": "builtin", "key": "value"}, *columns[at:]]
    trend = await listings.attach_stats(context, repository, server, entity_type, [definition, *others], rows,
                                        items, trend_days)
    await listings.attach_infos(context, repository, server, entity_type, ranked_infos, rows, items,
                                _sensitive(viewer))
    for item in items:
        ranked_stat = next((value for value in item["stats"] if value["stat_key"] == definition.stat_key), None)
        item["trend"] = ranked_stat["trend"] if ranked_stat else None
        if apart is not None:
            item["value"] = ranked_stat["value"] if ranked_stat else None    # not what the rows were read by
        item["stats"] = [value for value in item["stats"] if value["stat_key"] != definition.stat_key]
    payload = ser.page(items, total, paging.limit, paging.offset)
    payload["stat"] = ser.stat_definition(definition)
    payload["sorted_by_info"] = by_info_key.info_key if by_info_key is not None else None
    payload["sorted_by_favourite"] = by_favourite.group if by_favourite is not None else None
    payload["stats"] = listings.stat_columns(others)
    payload["infos"] = ser.info_columns(ranked_infos)
    payload["columns"] = columns
    payload["entity_type"] = ser.entity_type_summary(entity_type, total, server)
    payload["trend"] = trend
    payload["trend_days"] = trend["days"]
    # the bars an admin drew (data.ranking_bars): the ranked stat's column is "@value", and its bar is that stat's
    payload["bars"] = await bars.attach_bars(context, repository, server, entity_type, columns, rows, items,
                                             aliases={"@value": definition.stat_key})
    return payload


@router.get("/{server_ref}/best")
async def server_best(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The server page's "best of" card (#305): the first row of each type's own ranking, in one request.

    The card used to ask for the types, then one ranking per type, on every view of the page: six or more
    rankings for a ZE pack, the group ones (a clan's players added up) the heaviest. It is the same rows as
    before - each one IS that type's leaderboard (or, for a group, its listing) at limit 1 - kept for a minute
    per server and per what the viewer may see.
    """
    # what they may see includes which types: hiding one must not leave its best on the card for that minute
    key = ("server_best", server.id, _hidden_allowed(viewer), tuple(one.id for one in unseen_types(server, viewer)),
           viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE),
           viewer.can(perms.PERM_PLAYERS_VIEW), viewer.can(perms.PERM_ENTITIES_VIEW))
    # past its minute the card kept is answered while the next one is made: it is a few seconds of rankings on a
    # big server, and the visitor who came at the wrong moment waited for all of them
    return await context.refreshed_async(key, 60.0, lambda: _server_best(context, repository, server, viewer))


async def _server_best(context: WebContext, repository: WebRepository, server: Any, viewer: Viewer) -> dict:
    first = Paging(limit=1, offset=0)

    async def best_of(entity_type: Any) -> dict[str, Any] | None:
        """One type's tile, or None when it has none."""
        summary = ser.entity_type_summary(entity_type, None, server)
        if summary["is_server"] or summary["is_log"] or not viewer.can(_read_permission(entity_type)):
            return None
        tile = {"code": entity_type.code, "display_name": entity_type.display_name,
                "is_player": entity_type.is_player}
        try:
            if summary["main_stat"]:
                # the route functions themselves, so the card cannot disagree with the page it links to; every
                # argument is spelled out, a Query() default is not a value outside of a request
                payload = await leaderboard(code=entity_type.code, stat=None, subtype=None,
                                            # the server's best player is a person: not a bot topping the ranking
                                            bots="without" if entity_type.is_player else "with", trend_days=7, extra=(), sort_info=None, sort_favourite=None,
                                            order="desc", search=None, info_filter=None, min_value=None, max_value=None, created_since=None, created_before=None,
                                            context=context, server=server, viewer=viewer, repository=repository,
                                            paging=first)
                row = (payload.get("items") or [None])[0]
                if row is None:
                    return None
                value, unit = row["value"], summary["main_stat_display_name"] or summary["main_stat"]
            elif summary["players_main_stat"] or summary["ranked_by_players"]:
                # a country or a clan has no stat of its own: its #1 is the first row of its listing, ranked by
                # its players' main stat added up (#318)
                payload = await list_entities(
                    code=entity_type.code, search=None, stat=None, info=None, info_value=None, info_filter=None, order="desc",
                    text=None, text_match="contains", min_value=None, max_value=None, created_since=None,
                    created_before=None, players_stat=None, by_players_count=False, players_how=None,
                    subtype=None, period=None,
                    around=None, trend_days=7, extra=(), sort_info=None, sort_favourite=None, context=context, server=server, viewer=viewer,
                    repository=repository, paging=first)
                row = (payload.get("items") or [None])[0]
                if row is not None and payload.get("sorted_by_players_count"):
                    count = int(row.get("players_count") or 0)
                    return {**tile, "target_name": row["target_name"], "name": row["name"], "image": row.get("image"),
                            "value": count, "unit": "player" if count == 1 else "players"} if count else None
                by = payload.get("players_sorted_by")
                combined = next((stat for stat in (row or {}).get("players_stats") or []
                                 if stat.get("stat_key") == by), None)
                if row is None or combined is None or not combined.get("value"):
                    return None
                # ranked by their average (the default) or their total: the tile says the figure it was ranked by
                if payload.get("players_sorted_how") == "average" and combined.get("average") is not None:
                    value, unit = combined["average"], f"average {combined.get('display_name') or by}"
                else:
                    value, unit = combined["value"], combined.get("display_name") or by
            else:
                return None
        except HTTPException:
            return None     # nothing to rank it by, or a stat this viewer may not see: no tile, as before
        return {**tile, "target_name": row["target_name"], "name": row["name"], "image": row.get("image"),
                "value": value, "unit": unit}

    # every type's ranking at once, in the order of the types: one after the other it was a dozen round trips to
    # the database for a zombie pack (WebContext.run still holds them to the panel's pool)
    tiles = await asyncio.gather(*(best_of(entity_type) for entity_type in
                                   ser.sorted_types(server, _hidden_allowed(viewer), restricted_allowed(viewer))))
    return {"items": [tile for tile in tiles if tile is not None]}


@router.get("/{server_ref}/entities/{code}/{target_name}")
async def get_entity(
    code: str,
    target_name: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """One entity with every stat (derived ones computed) and info of its type, plus its rank for the main stat."""
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    include_hidden = _hidden_allowed(viewer)

    cached = entity_type.get_entity_by_targetname(target_name)
    row = None if cached is not None else await context.run(repository.get_entity_row, entity_type.id, target_name)
    if cached is None and row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    # the same privacy as /players/{target}: a hidden profile is a 404, a hidden rank shows no position
    profile = None
    if entity_type.is_player:
        profile = await context.run(repository.get_player, int(cached.id if cached is not None else row["id"]))
        if profile and profile.get("hide_profile") and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    if cached is not None:
        payload = ser.entity(cached, include_hidden, entity_manager=server.entity_manager)
        entity_id = cached.id
    else:
        # a throw-away object of the right type, filled with the stored values: the serializer then behaves
        # exactly as it does for a cached entity (derived stats included)
        detached = entity_type.entity_class(id=int(row["id"]), type=entity_type, target_name=row["target_name"],
                                            data=row["data"])
        if profile and hasattr(detached, "apply_profile"):
            detached.apply_profile(profile)         # an offline player is named by its nickname, not its SteamID
        stat_rows = await context.run(repository.stat_values, int(row["id"]))
        info_rows = await context.run(repository.info_values, int(row["id"]))
        for definition in entity_type.stats.values():
            if definition.is_derived:
                continue
            stored = stat_rows.get(definition.id)
            if stored is not None:
                detached.set_stat_value(definition.stat_key,
                                        ser.value_from_row(definition.stat_type, stored), mark_dirty=False)
        for definition in entity_type.infos.values():
            if definition.id in info_rows:
                detached.set_info_value(definition.info_key, info_rows[definition.id], mark_dirty=False)
        payload = ser.entity(detached, include_hidden, stat_rows, info_rows, server.entity_manager)
        payload["cached"] = False
        payload["created_at"] = ser.iso(row.get("created_at"))
        payload["updated_at"] = ser.iso(row.get("updated_at"))
        entity_id = int(row["id"])

    main = server.main_stat(entity_type)
    rank_hidden = bool(profile and (profile.get("hide_rank") or profile.get("hide_profile")))
    # a player: the server's ranking rules too (a bot, not seen for too long: no place, and in nobody's way)
    rules = server.ranking_rules() if entity_type.is_player else None
    not_ranked = rules is not None and not rules.keeps(target_name, (profile or {}).get("last_seen"))
    if main is not None and not main.is_derived:
        value = next((s["value"] for s in payload["stats"] if s["stat_key"] == main.stat_key), None)
        payload["rank"] = {
            "stat_key": main.stat_key,
            "display_name": main.display_name,
            "position": None if rank_hidden or not_ranked else await context.run(
                repository.stat_rank, main.id, main.stat_type.column, value, int(entity_id), True, rules),
            "value": value,
            "not_ranked": not_ranked,
        }
    payload["online"] = entity_type.is_player and server.player_manager.is_online(target_name)
    if entity_type.is_player:
        payload["favourites"] = breakdown.order_favourites(
            server.entity_manager.player_entity_type,
            payload["favourites"] + await breakdowns.player_favourites(context, server, int(entity_id)))
    # which breakdown this entity is a scope of (a map: its page lists its players, GET .../players)
    payload["breakdown"] = (None if not entity_type.keeps_breakdown
                            else {"period": entity_type.breakdown_period,
                                  **({"events": True} if entity_type.breakdown_events else {})})
    # the kinds of period that are about one of its type (a map's maps, then its rounds), the widest first: its page
    # lists its own, GET .../periods?kind=&scope=
    periods = server.period_manager
    payload["scope_kinds"] = [
        {"kind": one.kind, "display_name": one.display_name}
        for one in sorted(periods.types.values(), key=lambda one: (-(one.level or 0), one.kind))
        if one.is_active and periods.scope_type_code(one) == entity_type.code]
    # the tiles its page leads with: the admin's choice (data.overview_tiles, #545) or the defaults
    payload["tiles"] = ser.overview_tiles(entity_type, "entity", include_hidden)
    # the rankings it links to, each a tab of its page ("Most P90 kills", entity/links.py): .../links/{key} ranks one
    identity = _entity_identity(cached, row, target_name)
    payload["links"] = [_link_summary(link) for link in _visible_links(server, viewer, entity_type, *identity)]
    # ...and every ranking its type gives it, hidden ones too, for the editor that shows or hides each one here
    hidden = entity_link_specs.hidden_keys(identity[2])
    payload["type_links"] = [{**_link_summary(link), "hidden": link.key in hidden}
                             for link in _visible_links(server, viewer, entity_type, *identity, with_hidden=True)
                             if not link.owned]
    # a country's content is its people: how many, and what they did together, before listing them (?country=)
    await _attach_players(context, repository, server, entity_type, payload, include_hidden)
    if payload.get("group_of"):
        # a group counts nothing of its own: its favourites are its members', added up (#385)
        payload["favourites"] = await _group_favourites(context, repository, server, entity_type,
                                                        str(payload["target_name"]), int(payload["players_count"]))
    payload["favourites"] = ser.visible_favourites(server, payload["favourites"], include_hidden,
                                                   restricted_allowed(viewer))
    payload["server"] = {"id": server.id, "short_name": server.short_name, "name": server.name}
    payload["entity_id"] = entity_id
    # an info that points at another entity (a clan, a country, a map) by name, not by its target name
    await listings.name_entity_infos(context, repository, server, entity_type, payload.get("infos") or [],
                                     _sensitive(viewer))
    # its tiles with the bar their column has in the ranking tables (data.ranking_bars)
    await bars.tile_bars(context, repository, server, entity_type, target_name, payload)
    return payload


@router.get("/{server_ref}/entities/{code}/{target_name}/favourites/{group}")
async def entity_favourite(
    code: str,
    target_name: str,
    group: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    One of an entity's favourites in full, as a player's (`.../players/{id}/favourites/{group}`): every team by the
    rounds it won on a map, every map a country plays, with the stats each score was made of.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    if entity_type.is_player:
        return await player_routes.player_favourite(target_name, group, context, server, viewer, repository)
    entity = entity_type.get_entity_by_targetname(target_name)
    if entity is None:
        row = await context.run(repository.get_entity_row, entity_type.id, target_name)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
        entity = ser.detached_entity(entity_type, int(row["id"]), row["target_name"], row["data"],
                                     await context.run(repository.stat_values, int(row["id"])))
    include_hidden = _hidden_allowed(viewer)
    link = ser.group_link(server.entity_manager, entity_type)
    counted_type = entity_type if link is None else link[0]          # a group's are its members', added up (#385)
    hidden = set() if include_hidden else {stat.stat_key for stat in counted_type.stats.values() if stat.is_hidden}
    if link is None:
        rows = ser.describe_favourites(entity_type.favourites(lambda stat: entity.get_stat_value(stat.stat_key)),
                                       server.entity_manager, with_stats=True, hidden=hidden)
    else:
        counts = await context.run(repository.players_per_info_value, link[1].id, [target_name])
        rows = await _group_favourites(context, repository, server, entity_type, target_name,
                                       int(counts.get(target_name, 0)), with_stats=True, hidden=hidden)
    rows = ser.visible_favourites(server, rows, include_hidden, restricted_allowed(viewer))
    return player_routes.favourite_page(server, entity_type, counted_type, rows, group, hidden, {
        "target_name": target_name, "name": entity.display_name,
        "image": ser.entity_image(entity.data, entity_type, target_name)})


GROUP_BEST_PLACES = 3
GROUP_BEST_SECONDS = 60.0


@router.get("/{server_ref}/entities/{code}/{target_name}/best")
async def group_best(
    code: str,
    target_name: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The best of a group in every stat: who of a clan, a country or a badge has the most of each, and the two behind.

    `items` is every stat of the members that ranks them, in the type's order, each with its `holders` (the best
    first) and the category it is shown in (`section`, of `sections`); a stat nobody has done anything in is left out.
    `leaders` counts who is first in how many. Rankings of players keep their rules: who hides their rank or profile,
    a bot, and somebody away for too long hold nothing here. Kept for a minute.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    link = ser.group_link(server.entity_manager, entity_type)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' is no group: only a group has a best of its members")
    members_type, info = link
    _require(viewer, _read_permission(members_type))
    if not can_see_type(server, members_type, viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    target, name, _data = await _find_entity(context, repository, server, entity_type, code, target_name, viewer)
    include_hidden, sensitive = _hidden_allowed(viewer), _sensitive(viewer)
    key = ("group_best", server.id, entity_type.id, target, include_hidden, sensitive)
    best = await context.refreshed_async(key, GROUP_BEST_SECONDS, lambda: _group_best(
        context, repository, server, members_type, info, target, include_hidden, not sensitive))
    return {"entity": {"type": entity_type.code, "target_name": target, "name": name}, **best}


async def _group_best(context: WebContext, repository: WebRepository, server: Any, members_type: Any, info: Any,
                      target: str, include_hidden: bool, hide_privately: bool) -> dict[str, Any]:
    definitions = [definition for definition in members_type.stats.values()
                   if (include_hidden or not definition.is_hidden) and ser.combined_aggregate(definition) is not None]
    rules = server.ranking_rules() if members_type.is_player else None
    held = await context.run(repository.group_best, info.id, target,
                             [definition.id for definition in definitions if not definition.is_derived],
                             GROUP_BEST_PLACES, hide_privately, rules)
    formulas = [definition for definition in definitions if definition.is_derived]
    members = await context.run(repository.group_ranked, info.id, target, hide_privately, rules) if formulas else []
    for definition in formulas:
        # no column to order by: worked out for every member, a slice at a time (listings.FORMULA_SLICE)
        stat_rows = await listings.formula_stat_rows(context, repository, members_type, definition, members)
        values: dict[int, Any] = {}
        for start in range(0, len(members), listings.FORMULA_SLICE):
            values |= await listings.derived_values(context, repository, members_type, definition,
                                                    members[start:start + listings.FORMULA_SLICE], stat_rows)
            await asyncio.sleep(0)
        ranked = [{**row, "value": value} for row in members
                  if isinstance(value := values.get(int(row["id"])), (int, float)) and not isinstance(value, bool)
                  and math.isfinite(value) and value > 0]
        held[definition.id] = sorted(ranked, key=lambda row: (-row["value"], int(row["id"])))[:GROUP_BEST_PLACES]

    items, firsts = [], {}
    for definition in definitions:
        # the 1000 every skill starts at is nobody's best
        whole = not definition.is_derived and definition.stat_type.column == "value_int"
        holders = [{"target_name": row["target_name"], "value": int(row["value"]) if whole else float(row["value"]),
                    "name": row.get("current_name") or (row.get("data") or {}).get("display_name") or row["target_name"],
                    "image": ser.entity_image(row.get("data"), members_type, row["target_name"])}
                   for row in held.get(definition.id) or [] if row["value"] != definition.initial_value]
        if not holders:
            continue
        items.append({"stat_key": definition.stat_key, "display_name": definition.display_name,
                      "description": definition.description, "type": definition.stat_type.value,
                      "is_main": definition.is_main, "is_leaderboard": definition.is_leaderboard,
                      "is_derived": definition.is_derived, "section": members_type.section_of(definition),
                      "holders": holders})
        first = firsts.setdefault(holders[0]["target_name"], {**holders[0], "count": 0})
        first["count"] += 1
    main = server.main_stat(members_type)
    return {
        "members_type": {"code": members_type.code, "display_name": members_type.display_name,
                         "is_player": members_type.is_player, "image_fit": ser.entity_image_fit(members_type)},
        "sections": members_type.sections,
        "main_stat": main.stat_key if main is not None else None,
        "items": items,
        "leaders": [{key: value for key, value in leader.items() if key != "value"}
                    for leader in sorted(firsts.values(), key=lambda one: (-one["count"], str(one["name"]).casefold()))],
    }


def _entity_identity(cached: Any, row: dict[str, Any] | None, target_name: str) -> tuple[str, str, dict[str, Any]]:
    """(target name, name, data) of an entity, cached or read: what its links are worked out from."""
    if cached is not None:
        return cached.target_name, cached.display_name, cached.data
    data = (row or {}).get("data") or {}
    target = str((row or {}).get("target_name") or target_name)
    return target, str(data.get("display_name") or target), data


def _visible_links(server: Any, viewer: Viewer, entity_type: Any, target_name: str, name: str,
                   data: dict[str, Any], with_hidden: bool = False) -> list[Any]:
    """
    The links (entity/links.py) this viewer gets on one entity's page: its own `data.links`, then its type's, each
    worked out for it. A hidden stat, or a type the viewer may not see or list, is no link at all.
    """
    include_hidden = _hidden_allowed(viewer)
    return [link for link in entity_link_specs.resolve(entity_type, target_name, name, data, server.entity_manager,
                                                       with_hidden)
            if can_see_type(server, link.entity_type, viewer) and viewer.can(_read_permission(link.entity_type))
            and (include_hidden or link.definition is None or not link.definition.is_hidden)]


def _link_summary(link: Any) -> dict[str, Any]:
    """One link as a tab of the page names it: what it ranks, by what, and which way."""
    return {
        "key": link.key,
        "display_name": link.display_name,
        "source": link.spec.source,
        "entity_type": link.entity_type.code,
        "entity_type_display_name": link.entity_type.display_name,
        "is_player": link.entity_type.is_player,
        "image_fit": ser.entity_image_fit(link.entity_type),
        "stat_key": link.stat_key,
        "stat": {"display_name": link.stat_display_name, "type": link.stat_type},
        "order": link.spec.order,
        "owned": link.owned,
        # narrowed to the ones whose info of that key names this entity (#777): the bosses of a map
        "info": link.spec.info,
    }


async def _find_entity(context: WebContext, repository: WebRepository, server: Any, entity_type: Any, code: str,
                       target_name: str, viewer: Viewer) -> tuple[str, str, dict[str, Any]]:
    cached = entity_type.get_entity_by_targetname(target_name)
    row = None if cached is not None else await context.run(repository.get_entity_row, entity_type.id, target_name)
    if cached is None and row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    if await _keeps_out(context, repository, entity_type, target_name, viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    return _entity_identity(cached, row, target_name)


async def _link_rows(context: WebContext, server: Any, viewer: Viewer, repository: WebRepository, entity_type: Any,
                     target: str, link: Any, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    """
    One page of one ranking: (its rows, how many there are). A stat ranking is the ranked type's own leaderboard (GET
    .../entity-types/{code}/leaderboard, bots left out of a ranking of players) and a breakdown one the map's own
    players (GET .../entities/{code}/{target}/players), so the privacy is theirs: a hidden profile or rank is not in it.

    A ranking of "the most" leaves out who has none of it: the P90's lists who killed with it, not everybody. It is
    sorted, so the first row with none of it ends it, and the total stops there too. HTTPException when the viewer
    may not rank by it.
    """
    spec = link.spec
    # one more than the page: whether the ranking goes on past it with somebody who has any of it
    ask = Paging(limit=limit + 1, offset=offset)
    if spec.source == "breakdown":
        payload = await breakdowns.scope_players(code=entity_type.code, target_name=target, sort=link.stat_key,
                                                 order=spec.order, context=context, server=server, viewer=viewer,
                                                 paging=ask)
        position = "position"
    elif spec.info is not None:
        # the ones that name this entity (#777): the bosses whose map is this map, its type's listing narrowed to
        # them and sorted by the stat - every argument spelled out, as below
        payload = await list_entities(code=link.entity_type.code, search=None, stat=link.stat_key, info=spec.info,
                                      info_value=target, info_filter=None, order=spec.order, text=None, text_match="contains",
                                      min_value=None, max_value=None, created_since=None, created_before=None,
                                      players_stat=None, by_players_count=False, players_how=None, subtype=None,
                                      period=None, around=None, trend_days=7, extra=(), sort_info=None, sort_favourite=None, context=context, server=server,
                                      viewer=viewer, repository=repository, paging=ask)
        for index, item in enumerate(payload["items"], start=offset + 1):
            item["position"] = index
            item.setdefault("online", False)
        position = "position"
    else:
        # the route itself, every argument spelled out: a Query() default is not a value outside a request
        payload = await leaderboard(code=link.entity_type.code, stat=link.stat_key, subtype=None,
                                    bots="without" if link.entity_type.is_player else "with", trend_days=7, extra=(), sort_info=None, sort_favourite=None,
                                    order=spec.order, search=None, info_filter=None, min_value=None, max_value=None, created_since=None, created_before=None,
                                    context=context, server=server, viewer=viewer,
                                    repository=repository, paging=ask)
        position = "rank"
    rows = [{"position": item[position], "target_name": item["target_name"], "name": item["name"],
             "image": item.get("image"), "online": item["online"], "value": item["value"]}
            for item in payload["items"]]
    counted = []
    for row in rows:
        if spec.order == "desc" and not (isinstance(row["value"], (int, float)) and row["value"] > 0):
            break
        counted.append(row)
    total = int(payload.get("total") or 0) if len(counted) == len(rows) else offset + len(counted)
    return counted[:limit], total


@router.get("/{server_ref}/entities/{code}/{target_name}/links")
async def entity_links(
    code: str,
    target_name: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The rankings one entity links to (entity/links.py), with their first rows: the blocks of its Overview. "Most P90
    kills" on the P90, "Most Time as a CT" on the counter-terrorists, "Most kills on de_dust2" on the map - its own
    `data.links` first, then its type's. Each is a tab of the page too: the entity's own payload lists them as
    `links`, and .../links/{key} is one of them whole, paged.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    target, name, data = await _find_entity(context, repository, server, entity_type, code, target_name, viewer)

    async def block(link: Any) -> dict[str, Any] | None:
        try:
            rows, total = await _link_rows(context, server, viewer, repository, entity_type, target, link,
                                           link.spec.limit, 0)
        except HTTPException:
            return None             # a stat this viewer may not rank by, a type it may not list: no block
        return {**_link_summary(link), "limit": link.spec.limit, "more": total > len(rows), "items": rows}

    blocks = await asyncio.gather(*(block(link) for link in _visible_links(server, viewer, entity_type, target,
                                                                            name, data)))
    return {"entity_type": entity_type.code, "target_name": target, "name": name,
            "items": [one for one in blocks if one is not None]}


@router.get("/{server_ref}/entities/{code}/{target_name}/links/{key}")
async def entity_link_ranking(
    code: str,
    target_name: str,
    key: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    One of an entity's rankings, whole and paged: its tab of the page (the rows are _link_rows').
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    target, name, data = await _find_entity(context, repository, server, entity_type, code, target_name, viewer)
    link = next((one for one in _visible_links(server, viewer, entity_type, target, name, data) if one.key == key),
                None)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{code} '{target}' has no ranking '{key}'")
    rows, total = await _link_rows(context, server, viewer, repository, entity_type, target, link, paging.limit,
                                   paging.offset)
    result = ser.page(rows, total, paging.limit, paging.offset)
    result.update(_link_summary(link))
    result.update({"target_name": target, "name": name, "of": entity_type.code})
    return result


@router.get("/{server_ref}/entities/{code}/{target_name}/daily")
async def entity_daily_stats(
    code: str,
    target_name: str,
    days: int = Query(30, ge=1, le=366, description="How many days to read, most recent first"),
    kind: str | None = Query(None, description="Period kind to read as a day; the one-day kind by default"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What this entity gained on each of the last `days` days: one row per day, every stat that moved in it.

    The daemon already counts this. A period records what each entity's stats gained while it was open, and a
    pack's daily period type is a window that opens at midnight and closes the next one - so "how many points
    did they get on Tuesday" is a row that has existed all along with nothing reading it. The charts read the
    same rows, but a chart answers "is this going up" for a few named stats; this answers "what did they do
    that day", which needs all of them and the day as a label.

    A day they played and gained nothing on is still a day they played (see `entity_periods`), so it is here
    with an empty `stats`. Days they were away are not: a list padded with zeroes for a month of absence says
    they were losing, and they were simply elsewhere.

    `stats` at the top are the columns - every stat that moved at least once in the window, in the type's own
    order - and `totals` is what the whole window came to. Derived stats are absent on purpose: nothing ever
    increments a formula, so no period recorded a change to one.

    A day reads like a session of `.../players/{id}/sessions`: `played` is the maps of it, `seconds` how long it was
    played (_day_scopes), `main_stat` the stat it is summed up by and `available` the ones a reader can choose.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    include_hidden = _hidden_allowed(viewer)

    cached = entity_type.get_entity_by_targetname(target_name)
    row = None if cached is not None else await context.run(repository.get_entity_row, entity_type.id, target_name)
    if cached is None and row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    entity_id = int(cached.id if cached is not None else row["id"])
    name = cached.display_name if cached is not None else str(row["target_name"])
    # the same privacy as the profile: a hidden player is a 404, not a 403 that confirms they exist
    if entity_type.is_player and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE):
        profile = await context.run(repository.get_player, entity_id)
        if profile and profile.get("hide_profile"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")

    daily = ser.daily_kind(server)
    kinds = ser.period_kinds(server)
    if kind:
        chosen = next((entry for entry in kinds if entry["kind"] == kind), None)
        if chosen is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no '{kind}' period")
    else:
        chosen = daily
    entity_payload = {"type": entity_type.code, "target_name": target_name, "name": name,
                      "entity_id": entity_id}
    # a group's days are its members' together (#385): what they gained, in their own stats
    group = await listings.group_members(context, repository, server, entity_type, target_name)
    stats_type = group[0] if group is not None else entity_type
    subject: int | list[int] = group[1] if group is not None else entity_id
    if chosen is None:
        # no daily period type: the rows do not exist, and saying so is the answer. A pack can add one.
        return {"entity": entity_payload, "kind": None, "daily_kind": None, "kinds": kinds,
                "stats": [], "available": [], "main_stat": None, "stats_type": stats_type.code, "days": [], "totals": {}}

    period_rows = await context.run(repository.entity_periods, server.id, subject, chosen["kind"], days)
    stat_rows = await context.run(repository.entity_period_stats, subject,
                                  [int(period["id"]) for period in period_rows])

    by_id = {definition.id: definition for definition in stats_type.stats.values()
             if not definition.is_derived and (include_hidden or not definition.is_hidden)}
    gained: dict[int, dict[int, dict[str, Any]]] = {}
    totals: dict[str, float] = {}
    for entry in stat_rows:
        definition = by_id.get(int(entry["stat_id"]))
        if definition is None:
            continue
        value = float(entry.get("value") or 0.0)
        end = entry.get("end_value")
        gained.setdefault(int(entry["period_id"]), {})[definition.id] = {
            "gained": value,
            "total": end if isinstance(end, (int, float)) and not isinstance(end, bool) else None,
        }
        totals[definition.stat_key] = totals.get(definition.stat_key, 0.0) + value

    moved = [definition for definition in by_id.values()
             if any(definition.id in day for day in gained.values())]
    spent = await _day_scopes(context, repository, server, viewer, stats_type, subject, chosen["kind"], period_rows)
    main = server.main_stat(stats_type)

    def column(definition: Any) -> dict[str, Any]:
        return {"stat_key": definition.stat_key, "display_name": definition.display_name,
                "type": definition.stat_type.value, "is_main": definition.is_main,
                # what leads a day until its reader chooses, as a session (list_player_sessions)
                "is_headline": (definition.is_main or definition.is_leaderboard) and definition.category is None}

    return {
        "entity": entity_payload,
        "kind": chosen,
        "daily_kind": daily,
        "kinds": kinds,
        "stats": [column(definition) for definition in moved],
        # every stat a day can say the gain of, for a page that lets its reader choose
        "available": [column(definition) for definition in by_id.values()
                      if definition.stat_key in totals or definition.stat_type.is_cumulative],
        # the stat a day is summed up by, and whose stats these are: a clan's days are its players'
        "main_stat": main.stat_key if main is not None and main.id in by_id else None,
        "stats_type": stats_type.code,
        "days": [
            {**ser.period_day(period), **spent[int(period["id"])],
             "stats": {by_id[stat_id].stat_key: entry
                       for stat_id, entry in (gained.get(int(period["id"])) or {}).items()}}
            for period in period_rows
        ],
        "totals": totals,
    }


async def _day_scopes(context: WebContext, repository: WebRepository, server: Any, viewer: Viewer, stats_type: Any,
                      subject: int | list[int], day_kind: str, days: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """
    day id -> {"seconds", "played", "plays"}: the maps of each day (the scopes of the finest period kind), in the
    order they were first played, each with how many times.

    `seconds` is how long they were PLAYING, not AFK and not spectating - a group's players added up - or, on a map's
    own page, how long it ran (its `played` is then empty: it is the page's own). None for anything else, and for days
    from before it was counted. A map that went past midnight is in both days, its time split.
    """
    found: dict[int, dict[str, Any]] = {int(day["id"]): {"seconds": None, "played": [], "plays": 0} for day in days}
    kind = listings.trend_kind(server)
    if not days or kind is None or kind == day_kind:
        return found
    rows = await context.run(repository.entity_scopes, server.id, subject, kind,
                             min(day["started_at"] for day in days), stats_type.is_player)
    types = {entity_type.id: entity_type for entity_type in server.entity_manager.entity_types.values()
             if can_see_type(server, entity_type, viewer)}
    now = utcnow()
    for day in days:
        start, end, one = day["started_at"], day["ended_at"] or now, found[int(day["id"])]
        played: dict[int, dict[str, Any]] = {}
        for row in rows:
            row_end = row["ended_at"] or now
            overlap = (min(end, row_end) - max(start, row["started_at"])).total_seconds()
            if overlap < 0 or row["started_at"] >= end or row_end <= start:
                continue
            itself = row["scope_id"] == subject
            length = (row_end - row["started_at"]).total_seconds()
            ran = length if itself else row["active_seconds"]
            if ran is not None:
                one["seconds"] = (one["seconds"] or 0) + float(ran) * (overlap / length if length > 0 else 1)
            one["plays"] += 1
            entity_type = types.get(row["type_id"])
            if itself or entity_type is None:
                continue
            if row["scope_id"] not in played:
                cached = entity_type.get_entity_by_targetname(row["target_name"])
                played[row["scope_id"]] = {
                    "entity_type": entity_type.code, "target_name": row["target_name"], "plays": 0,
                    "name": cached.display_name if cached is not None else row["target_name"]}
            played[row["scope_id"]]["plays"] += 1
        one["played"] = list(played.values())
        if one["seconds"] is not None:
            one["seconds"] = round(one["seconds"])
    return found


@router.patch("/{server_ref}/entities/{code}/{target_name}")
async def edit_entity_values(
    code: str,
    target_name: str,
    body: EntityValuesBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_ENTITIES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Correct an entity's stat/info values. This is the panel's version of the plugin's `edit` request: it goes
    through the daemon, so limits are applied, the value is what the game server sees from now on, and the change
    is written by the next flush. Nothing is logged as an event and no period counter moves (it is a correction).

    A player needs `players.view` too: the answer is their whole page.
    """
    sent = body.model_dump(exclude_unset=True)
    media = [field for field in ("display_name", "image") if field in sent]
    if "links" in sent and sent["links"] is not None:
        try:
            entity_link_specs.parse_links(sent["links"], "links")
        except ValueError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    if "hidden_links" in sent and sent["hidden_links"] is not None:
        try:
            sent["hidden_links"] = entity_link_specs.check_hidden_keys(sent["hidden_links"])
        except ValueError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    own_links = [field for field in ("links", "hidden_links") if field in sent]
    if not body.stats and not body.infos and not media and not own_links:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    entity_type = get_entity_type(server, code)
    if entity_type.is_player:
        _require(viewer, perms.PERM_PLAYERS_VIEW)
    # a correction, never a creation: edit_values() would create an unknown name of an auto-create type, so a typo
    # in the panel would insert a junk entity
    row = await context.run(repository.get_entity_row, entity_type.id, target_name)
    if entity_type.get_entity_by_targetname(target_name) is None and row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    entity = entity_type.get_entity_by_targetname(target_name)
    if body.stats or body.infos:
        try:
            entity = await server.entity_manager.edit_values(code, target_name, body.stats, body.infos,
                                                             server.config.to_context())
        except ValueError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None

    if media or own_links:
        # `data` is the one column a flush never writes (it only writes stat and info values), so this UPDATE
        # cannot be overwritten by one; the cached object is changed too, so the next page load agrees with it
        data = dict(entity.data if entity is not None else (row or {}).get("data") or {})
        for field in media:
            value = (sent[field] or "").strip()
            if value:
                data[field] = value
            else:
                data.pop(field, None)       # an empty value removes it instead of storing ""
        if "image" in media:
            # Who owns the picture from now on. A player's is normally Steam's, looked up on every connect and
            # refreshed every so often; a picture chosen here has to survive that, so it is marked `manual` and
            # the daemon leaves it alone (PlayerManager.apply_steam_avatar). Clearing the field hands it back:
            # the next connect, or the panel's refresh button, fills it from Steam again.
            if data.get("image"):
                data["image_source"] = "manual"
            else:
                data.pop("image_source", None)
                data.pop("image_checked_at", None)
        if "links" in sent:
            # its own rankings (entity/links.py), marked as the panel's so a pack loaded again keeps them
            # (packs._apply_entity); null hands them back to the pack
            if sent["links"] is None:
                data.pop("links", None)
                data.pop("links_source", None)
            else:
                data["links"] = list(sent["links"])
                data["links_source"] = "manual"
        if "hidden_links" in sent:
            # the type's rankings it does not show: every entity shows them unless it says so
            if sent["hidden_links"]:
                data["hidden_links"] = sent["hidden_links"]
            else:
                data.pop("hidden_links", None)
        entity_id = int(entity.id) if entity is not None else int(row["id"])
        await context.run(repository.set_entity_data, entity_id, data)
        if entity is not None:
            entity.data = data

    await context.audit(viewer, "entity.edit", f"server:{server.short_name}/{code}:{target_name}",
                        {"stats": body.stats, "infos": body.infos,
                         **{field: sent[field] for field in [*media, *own_links]},
                         "reason": body.reason}, client_ip(request))
    if entity is not None:
        return ser.entity(entity, _hidden_allowed(viewer), entity_manager=server.entity_manager)
    # not cached (a type with keep_in_memory = false): answer with what is stored, like GET does
    return await get_entity(code, target_name, context, server, viewer, repository)


@router.delete("/{server_ref}/entities/{code}/{target_name}")
async def delete_entity(
    code: str,
    target_name: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_ENTITIES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete an entity and everything that belongs to it (values, sessions, period rows, awards: ON DELETE CASCADE).
    A player takes `players.manage` as well: their whole history goes with them.

    It runs under the server's flush lock, so no flush can start in between, and in this order: what the entity
    already changed is written, the cached object and its counters in the open periods are forgotten, the row is
    deleted, then a copy that a game event re-loaded meanwhile (from the row not yet deleted) is forgotten too.
    Otherwise the next flush or period close would write rows for an id that no longer exists, and keep failing.
    """
    entity_type = get_entity_type(server, code)
    if entity_type.is_player:
        _require(viewer, perms.PERM_PLAYERS_MANAGE)
    if entity_type.code == "server":
        raise HTTPException(status.HTTP_409_CONFLICT, "The server entity cannot be deleted")

    cached = entity_type.get_entity_by_targetname(target_name)
    row = await context.run(repository.get_entity_row, entity_type.id, target_name)
    if cached is None and row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    if entity_type.is_player and server.player_manager.is_online(target_name):
        raise HTTPException(status.HTTP_409_CONFLICT, "That player is online right now")
    entity_id = int(row["id"]) if row else int(cached.id)
    scoped = server.period_manager.scopes_entity(entity_id)
    if scoped is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"The open '{scoped.kind}' period is scoped to it: delete it after that period closes")

    await server.flush()                               # write what it already changed (takes the lock itself)
    async with server._flush_lock:
        _forget_entity(server, entity_type, target_name, entity_id)
        deleted = await context.run(repository.delete_entity, entity_id)
        await _settle_loading(server, entity_type, target_name)
        _forget_entity(server, entity_type, target_name, entity_id)
    await context.audit(viewer, "entity.delete", f"server:{server.short_name}/{code}:{target_name}",
                        {"entity_id": entity_id}, client_ip(request))
    return {"success": bool(deleted), "entity_id": entity_id}


def _forget_entity(server: Any, entity_type: Any, target_name: str, entity_id: int) -> None:
    """Drop the cached object of `entity_id` (if it is the one cached) and its state in the open periods."""
    cached = entity_type.get_entity_by_targetname(target_name)
    if cached is not None and int(cached.id) == entity_id:
        server.entity_manager.dirty_entities.discard(cached)
        entity_type.remove_entity(cached)
        if not entity_type.is_player:
            server.entity_manager.info_manager.ladders_stale = True      # it may have been a badge: who wears it moves
    server.period_manager.forget_entity(entity_id)
    server.forget_deleted_entities({int(entity_id)})          # nothing of it left for the next flush to write


async def _settle_loading(server: Any, entity_type: Any, target_name: str) -> None:
    """Wait for a load of this entity that a game event started while the row was being deleted."""
    loading = server.entity_manager._loading
    tasks = [task for (type_id, name, _create), task in list(loading.items())
             if type_id == entity_type.id and name == target_name]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@router.get("/{server_ref}/entities/{code}/{target_name}/stat-changes")
async def entity_stat_changes(
    code: str,
    target_name: str,
    search: player_routes.StatChangeSearch = Depends(player_routes.stat_change_search),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Why an entity's main stat is what it is: every gameplay change of it, newest first, with the event that
    caused it, and what each event added up to - a player profile's "Stat changes" (#363), for any type: a
    weapon's kills, a map's rounds, whatever `main_stat` ranks the type by.

    A group of players (a country, a clan) counts nothing of its own: its answer is its members' changes together,
    each saying whose it was (#385), and `player` narrows it to one of them. The same search as a player's (#500).
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    group = await listings.group_members(context, repository, server, entity_type, target_name)
    if group is not None:
        _require(viewer, perms.PERM_PLAYERS_VIEW)
        members_type, ids = group
        if not members_type.is_player:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' is no group of players")
        return await player_routes.stat_changes_payload(context, repository, server, members_type, ids, search,
                                                        paging, viewer)

    row = await context.run(repository.get_entity_row, entity_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    # the same privacy as the profile: a hidden player is a 404, not a 403 that confirms they exist
    if entity_type.is_player and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE):
        profile = await context.run(repository.get_player, int(row["id"]))
        if profile and profile.get("hide_profile"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    return await player_routes.stat_changes_payload(context, repository, server, entity_type, int(row["id"]), search,
                                                    paging)


STAT_CHANGE_ORDERS = ("total", "gained", "lost", "changes")
STAT_CHANGE_RANKING_SECONDS = 60.0         # how old the ranking over the whole log may be before the next one is made


@router.get("/{server_ref}/entity-types/{code}/stat-change-ranking")
async def stat_change_ranking(
    code: str,
    reason: str | None = Query(None, max_length=64, description="The reason: an event's name, or a plugin's push. "
                                                               "None: every reason, the whole change"),
    order: str = Query("total", pattern="^(total|gained|lost|changes)$",
                       description="What to rank by: the net change, what was gained, what was lost, how often"),
    group_type: str | None = Query(None, max_length=64, description="Only the members of one group: its type..."),
    group: str | None = Query(None, max_length=128, description="...and its target name (a country's code)"),
    since: Annotated[datetime | None, NAIVE_UTC, Query(description="Only the changes from this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC, Query(description="Only the changes before this moment")] = None,
    period: str | None = Query(None, max_length=200, pattern=player_routes.PERIOD_FILTER,
                               description="Only the changes made while this period was open: its id, or "
                                           "<kind>:<scope> for every period of a kind about one thing (map:ze_mako)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The entities of a type ranked by what one reason did to their main stat: who got the most skill from a kill,
    who lost the most to deaths, which weapon got the most kills from headshots - the leaderboard behind a reason
    of a "Stat changes" tab (#363). `group_type` + `group` narrow it to a clan's or a country's members, and
    `since`/`until` or a `period` to a time (#500): who got the most from a kill this week, on that map.
    Players who hide their rank are left out, as on every leaderboard.
    """
    entity_type = get_entity_type(server, code, viewer)
    _require(viewer, _read_permission(entity_type))
    main = server.main_stat(entity_type)
    if main is None or main.id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' is ranked by no stat")
    entity_ids = None
    group_payload = None
    if group_type or group:
        group_entity_type = get_entity_type(server, group_type or "", viewer)
        found = await listings.group_members(context, repository, server, group_entity_type, group or "")
        if found is None or found[0] is not entity_type:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{group_type}' is no group of '{code}'")
        entity_ids = found[1]
        # its name, not its id: a clan's target name is its Steam group's SteamID64
        group_entity = await server.entity_manager.get_or_create_entity(group_entity_type, group or "", create=False)
        group_payload = {"entity_type": group_entity_type.code, "type_name": group_entity_type.display_name,
                         "target_name": group,
                         "name": group_entity.display_name if group_entity is not None else group}
    hide = not (entity_type.is_player and viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE))
    since, until, period_row, period_ids = await player_routes.period_window(context, repository, server, period,
                                                                             since, until)
    reason = reason or None           # none: everything that moved the stat - who gained the most on ze_mako
    asked = (server.id, int(main.id), reason, entity_type.id, order, paging.limit, paging.offset, entity_ids, hide,
             since, until, period_ids)
    if entity_ids is None and since is None and until is None and period_ids is None:
        # nothing narrows it: it adds up the whole log, which nobody waits for twice. `hide` is part of the key, so a
        # viewer who sees the hidden players and one who does not never share an answer.
        rows, total = await context.refreshed(("stat_change_ranking", *asked[:7], hide), STAT_CHANGE_RANKING_SECONDS,
                                              repository.stat_change_ranking, *asked)
    else:
        rows, total = await context.run(repository.stat_change_ranking, *asked)
    names = await context.run(repository.entity_rows_by_ids, [int(row["entity_id"]) for row in rows])
    if hide:                              # who hid since the answer was kept is not in it any more
        rows = [row for row in rows if not any((names.get(int(row["entity_id"])) or {}).get(key)
                                               for key in ("hide_rank", "hide_profile"))]
    items = []
    for index, row in enumerate(rows):
        found_row = names.get(int(row["entity_id"])) or {}
        target = found_row.get("target_name") or str(row["entity_id"])
        data = found_row.get("data") or {}
        cached = entity_type.get_entity_by_targetname(target)
        name = (found_row.get("current_name") or data.get("display_name")
                or (cached.display_name if cached is not None else None) or target)
        items.append({"rank": paging.offset + index + 1, "target_name": target, "name": name,
                      "image": data.get("image"), "total": float(row["total"] or 0),
                      "gained": float(row["gained"] or 0), "lost": float(row["lost"] or 0),
                      "changes": int(row["changes"] or 0)})
    return {"entity_type": entity_type.code, "type_name": entity_type.display_name, "is_player": entity_type.is_player,
            "stat": {"stat_key": main.stat_key, "display_name": main.display_name},
            "reason": reason or "",
            "name": player_routes.reason_label(server, reason) if reason else "Every reason", "order": order,
            "group": group_payload,
            "period": player_routes.period_summary(period_row, {entry["kind"]: entry["display_name"]
                                                                for entry in ser.period_kinds(server)}),
            **ser.page(items, total, paging.limit, paging.offset)}
