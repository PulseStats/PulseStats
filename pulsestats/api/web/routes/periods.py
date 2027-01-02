"""
api/web/routes/periods.py

Periods (a map, an event, a day, a week) and the awards they gave, and the editor for both.

The periods that are RUNNING come from `server.period_manager.open` — with their live counters, which are not in
the database yet. Closed periods, their counters and their awards come from the database. A period detail merges
both, so the page looks the same whether the map is still being played or ended last week.

The editor (`definitions.manage`) is the other half:

    GET/POST  /api/servers/{ref}/period-types                      what this server counts in, and add a kind
    PUT       /api/servers/{ref}/period-types/{kind}               replace it
    DELETE    /api/servers/{ref}/period-types/{kind}               only while it has no periods
    GET/POST  /api/servers/{ref}/award-definitions                 what a closing period gives out, and add one
    PUT/DELETE  .../award-definitions/{kind}/{key}                 replace or remove it (`?scope_target=`)

Period types and award definitions used to arrive one way only: a game pack, imported into a game's defaults
and cloned into a server. After that nothing but SQL could add a kind of period or change what an award ranks
— `PATCH .../awards/{kind}/{key}` could put a trophy beside one, and that was all. These routes are the rest
of it.

Two things make an edit safe to do while the server is running:

* **The period manager is updated in the same request.** `apply_period_type` / `apply_award_definition`
  replace one definition and resolve the awards again; `load()` is not called, because it is a startup path
  that also resumes, closes and aborts periods, and re-running that against periods that are open right now is
  not what an edited row asked for.
* **An award is saved even when it cannot be resolved yet, and says so.** A pack's awards routinely name stats
  a plugin has not registered: `refresh_awards` resolves them again on every registration, so "not usable yet"
  is a state the daemon already has. The answer carries `usable` and the `problem`, and the panel shows it,
  rather than refusing a definition that will be correct in a minute. A value that can never parse is a 400.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    NAIVE_UTC,
    Paging,
    can_see_type,
    client_ip,
    get_context,
    get_paging,
    get_server,
    require,
    unseen_types,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import AwardDefinitionBody, AwardPresentationBody, PeriodTypeBody
from pulsestats.Constants import HIDDEN_PLAYER_NAME, SERVER_ENTITY_TYPE
from pulsestats.period.PeriodManager import award_config, parse_award_config
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api/servers", tags=["periods"])

# How many of an award's past periods the trophy wall may ask for at once. Twelve is a row of thumbnails or a
# sparkline of winners; past that the wall is a log, which is what /awards already is.
MAX_AWARD_HISTORY = 12
# How many of a kind's most recent periods the per-period wall may ask for at once. Each one carries its whole
# podium, so this is a page of awards, not a page of rows; past it the log is the right tool.
MAX_AWARD_PERIODS = 25
# How many of one award's holders its own page may ask for. Ten is the list people read; past that the
# question is "every winner ever", which is the log with a `?winner=` on it.
MAX_AWARD_HOLDERS = 50

# How many stats a period's scoreboard has a column for: more than these do not fit beside the names.
SCOREBOARD_COLUMNS = 6

# How long what is counted over every award of a server is reused (the log's total, the medal table, the maps to
# filter by, how often each award was given): public pages, and awards are kept forever. The log's rows and the wall's
# podiums are read anew.
AWARDS_CACHE_SECONDS = 60.0


@router.get("/{server_ref}/periods")
async def list_periods(
    kind: str | None = Query(None, description="Only this period kind (map, day, week, event...)"),
    state: str = Query("any", pattern="^(any|open|closed)$", description="Only the open ones, or only the closed"),
    since: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only periods that started at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only periods that started at or before this moment")] = None,
    parent_id: int | None = Query(None, description="Only the sub-periods of this period (the maps of a day)"),
    roots: bool = Query(False, description="Only periods that are inside no other: where the nesting starts"),
    scope: str | None = Query(None, max_length=128, description="Only the periods about this (a map's name): every "
                                                               "time it was played"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The periods of a server, newest first, with the ones running right now in `open` (those come from the daemon's
    memory, so their counters are live). `state`, `kind` and the date range are the panel's search.
    """
    manager = server.period_manager
    rows, total = await context.run(repository.list_periods, server.id, kind, state == "closed", paging.limit,
                                    paging.offset, state == "open", since, until, parent_id, roots,
                                    scope or None)
    items = [{**ser.period_row(row, getattr(manager.types.get(row["kind"]), "display_name", None)),
              "scope": _scope_of(server, viewer, row["kind"], row.get("scope_target_name"))} for row in rows]
    # widest first (a week before a day before a map), which is the order the panel nests them in
    def widest_first(period_type: Any) -> tuple:
        return period_type.level is None, -(period_type.level or 0), period_type.kind

    kinds = sorted(manager.types.values(), key=widest_first)
    # the running ones in the same order, not in whatever order they happened to open (#361)
    running = sorted((period for period in manager.open.values() if (kind is None or period.kind == kind)
                      and (not scope or period.scope_target == scope)),
                     key=lambda period: (widest_first(manager.types[period.kind]) if period.kind in manager.types
                                         else (True, 0, period.kind)))
    return {
        **ser.page(items, total, paging.limit, paging.offset),
        "open": [] if state == "closed" else [ser.open_period(server, period) for period in running],
        "kinds": [{"kind": period_type.kind, "display_name": period_type.display_name,
                   "is_active": period_type.is_active, "level": period_type.level,
                   # what its periods are about (map), so a search can offer "every map period on ze_mako"
                   "scope_role": period_type.scope_role,
                   "is_open": period_type.kind in manager.open} for period_type in kinds],
        "parent_id": parent_id,
    }


@router.get("/{server_ref}/periods/scopes")
async def list_period_scopes(
    kind: str = Query(..., max_length=64, description="The kind of period (map)"),
    search: str | None = Query(None, max_length=128, description="Only the names that contain this"),
    limit: int = Query(200, ge=1, le=1000),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What a kind's periods were about - the maps the map periods were played on - each with how many periods it had
    and when the last one started, the most recent first. A search picks one ("map:ze_mako") instead of one period.
    """
    if kind not in server.period_manager.types:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No period kind '{kind}' on {server.short_name}")
    rows = await context.run(repository.period_scopes, server.id, kind, search or None, limit)
    return {"kind": kind, "items": [{"target_name": row["target_name"], "periods": int(row["periods"]),
                                     "last_started_at": ser.iso(row.get("last_started_at"))} for row in rows]}


@router.get("/{server_ref}/periods/{period_id}")
async def get_period(
    period_id: int,
    stat: str | None = Query(None, description="Only this stat's counters"),
    entity_type: str | None = Query(None, description="Only the counters of entities of this type. Without it, "
                                                     "every type but the server itself"),
    per_stat: int | None = Query(None, ge=1, le=50, description="The best of each stat, this many, instead of the "
                                                                "500 biggest counters of all. Each one says how many "
                                                                "moved its stat (stat_count) and what they came to "
                                                                "together (stat_total)"),
    counters: bool = Query(True, description="false: no counters, only the period and its awards (a running "
                                             "period's card on the periods page)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    One period with its counters (what each entity gained while it was open) and its awards. A still-open period's
    counters are read from memory, so the page follows the map that is being played.

    What the viewer may not see elsewhere is not here either: a hidden stat needs `hidden.view`, and a type that is
    hidden or staff only has no counter and no award on it. Asking for one answers like one that does not exist.
    The server's own stats are only here when asked for (`?entity_type=server`): they are one row each, the server.
    Without `players.view_sensitive`, a player who hid their rank or their profile is in no counter, as on the
    leaderboards, and an award they won keeps its place without naming them (ser.without_hidden_winners).
    """
    row = await context.run(repository.get_period, period_id)
    if row is None or int(row["server_id"]) != server.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
    manager = server.period_manager
    period_type = manager.types.get(row["kind"])
    payload = ser.period_row(row, getattr(period_type, "display_name", None))
    payload["scope"] = _scope_of(server, viewer, row["kind"], row.get("scope_target_name"))
    parent = await context.run(repository.get_period, int(row["parent_id"])) if row.get("parent_id") else None
    payload["parent"] = None if parent is None else ser.period_row(
        parent, getattr(manager.types.get(parent["kind"]), "display_name", None))

    open_period = next((period for period in manager.open.values() if period.id == period_id), None)
    type_filter = _asked_type(server, entity_type, viewer).id if entity_type is not None else None
    unseen = unseen_types(server, viewer)
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    definitions = [definition for type_object in server.entity_manager.entity_types.values()
                   for definition in type_object.stats.values()]
    # every type that has this stat key (kills of players AND of weapons), unless ?entity_type= narrows it. Not the
    # server: it is no entry of a ranking of who gained what
    shown = [definition.id for definition in definitions
             if definition.entity_type not in unseen and (include_hidden or not definition.is_hidden)
             and (definition.entity_type.code != SERVER_ENTITY_TYPE if type_filter is None
                  else definition.entity_type.id == type_filter)
             and (not stat or definition.stat_key == stat)]
    if stat and not shown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No stat '{stat}' on this server")
    # None: every stat, so the usual page (nothing asked for, nothing hidden) does not list them all in its query
    stat_filter = shown if len(shown) < len(definitions) else None

    private = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    if open_period is not None:
        # what the awards would be if the period closed right now (compute_awards gives key, entity, rank, value)
        computed = list(manager.compute_awards(open_period))
        # the entities this page needs that memory no longer holds - the players who have already left the map -
        # read from the database in one query, so no row of a running period is a bare SteamID (#223)
        stored = await context.run(
            repository.entity_rows_by_ids,
            _uncached_ids(server, open_period,
                          [entity_id for entity_id, _ in open_period.counters]
                          + [entity_id for _, entity_id, _, _ in computed]),
        )
        unnamed = _hidden_players(server, open_period, stored) if private else set()
        payload["counters"] = (_live_counters(server, open_period, stat_filter, stored, unnamed, per_stat)
                               if counters else [])
        payload["is_open"] = True
        payload["players_count"] = len(open_period.players)
        payload["duration_seconds"] = int((utcnow() - open_period.started_at).total_seconds())
        payload["awards"] = []
        applicable = {award.award_key: award for award in manager.applicable_awards(open_period)}
        pending = []
        for award_key, entity_id, rank, value in computed:
            type_code, target_name = open_period.meta.get(entity_id, (None, None))
            if any(type_object.code == type_code for type_object in unseen):
                continue
            name, image, image_fit = _live_winner(server, type_code, entity_id, target_name, stored)
            if entity_id in unnamed:
                entity_id, target_name, name, image = None, None, HIDDEN_PLAYER_NAME, None
            award = applicable.get(award_key)
            pending.append({"award_key": award_key, "display_name": getattr(award, "display_name", None) or award_key,
                            "description": getattr(award, "description", None),
                            "award_image": getattr(award, "image", None),
                            "entity_id": entity_id, "entity_type": type_code, "rank": rank, "value": value,
                            "value_type": getattr(award, "value_type", None), "target_name": target_name, "name": name,
                            "image": image, "image_fit": image_fit})
        payload["pending_awards"] = pending
    else:
        rows = (await context.run(repository.period_stats, period_id, stat_filter, 500, type_filter, private,
                                  per_stat)
                if counters and (stat_filter is None or stat_filter) else [])
        payload["counters"] = [_counter_row(server, counter) for counter in rows]
        awards = _seen_awards(await context.run(repository.period_awards, period_id), unseen, private)
        definitions = {award.award_key: award for award in manager.applicable_awards(_period_stub(row))} \
            if period_type is not None else {}
        # types_by_id is what gives a winner their entity type, and with it their link and their picture:
        # without it award_row answers entity_type and image as null for every award (#200)
        types_by_id = {entity_type.id: entity_type
                       for entity_type in server.entity_manager.entity_types.values()}
        payload["awards"] = [ser.award_row({**award, "period_id": period_id}, definitions, types_by_id)
                             for award in awards]
    return payload


@router.get("/{server_ref}/periods/{period_id}/scoreboard")
async def period_scoreboard(
    period_id: int,
    sort: str | None = Query(None, max_length=64, description="The column it is ranked by: the stat the server ranks "
                                                              "players by, unless another one is named"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(100, ge=1, le=200),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Everybody who played in a period, by what they gained in it: a row per player, a column per stat players are
    ranked by. `seconds` is how long they were playing, where that is counted (a map). `best` is the most of each
    column among the rows. A player who hid their rank or their profile is in it only for `players.view_sensitive`.
    """
    row = await context.run(repository.get_period, period_id)
    if row is None or int(row["server_id"]) != server.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
    player_type = server.entity_manager.player_entity_type
    chosen, others = _scoreboard_columns(server, viewer)
    columns = [*chosen, *others]
    by = next((one for one in columns if one.stat_key == sort), None) if sort else (columns[0] if columns else None)
    if sort and by is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{sort}' is not a column of the scoreboard")
    if by is None:
        return {"columns": [], "items": [], "total": 0, "sort": None, "order": order, "best": {}}
    private = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    period = next((one for one in server.period_manager.open.values() if one.id == period_id), None)
    if period is not None:
        known = {player_id: player_type.get_entity_by_id(player_id) for player_id in period.players}
        stored = await context.run(repository.entity_rows_by_ids, [one for one, player in known.items() if player is None])
        people = []
        for player_id, player in known.items():
            kept = stored.get(player_id) or {}
            hidden = (player.hide_rank or player.hide_profile) if player else (kept.get("hide_rank") or kept.get("hide_profile"))
            target_name = player.target_name if player else kept.get("target_name")
            if target_name is None or (private and hidden):
                continue
            people.append({"id": player_id, "target_name": target_name,
                           "current_name": player.display_name if player else kept.get("current_name"),
                           "data": player.data if player else kept.get("data")})
        people.sort(key=lambda one: (period.counters.get((one["id"], by.id), 0.0) * (-1 if order == "desc" else 1), one["id"]))
        total, people = len(people), people[:limit]
        gains = {one["id"]: {column.id: period.counters[(one["id"], column.id)] for column in columns
                             if (one["id"], column.id) in period.counters} for one in people}
        seconds: Mapping[int, float] = period.active
    else:
        people, total = await context.run(repository.period_ranking, [period_id], by.id, player_type.id, limit, 0,
                                          private, who="all", descending=order == "desc")
        ids = [int(one["id"]) for one in people]
        gains = await context.run(repository.period_gains_for, [period_id], ids, [column.id for column in columns])
        seconds = await context.run(repository.period_active_seconds, period_id, ids)
    # the columns the players' ranking has, then what else they are ranked by, of what anybody did here
    moved = {stat_id for gained in gains.values() for stat_id, value in gained.items() if value}
    columns = [*chosen, *(one for one in others if one.id in moved or one is by)][:SCOREBOARD_COLUMNS]
    if by not in columns:
        columns[-1] = by
    items = []
    for one in people:
        played = seconds.get(int(one["id"]))
        items.append({
            "target_name": one["target_name"],
            "name": one.get("current_name") or one["target_name"],
            "image": ser.entity_image(one.get("data"), player_type, one["target_name"]),
            "seconds": None if played is None else int(played),
            "values": {column.stat_key: (gains.get(int(one["id"])) or {}).get(column.id, 0) for column in columns},
        })
    return {
        "columns": [{"stat_key": column.stat_key, "display_name": column.display_name,
                     "type": column.stat_type.value} for column in columns],
        "items": items, "total": total, "sort": by.stat_key, "order": order,
        "best": {column.stat_key: max((item["values"][column.stat_key] for item in items), default=0)
                 for column in columns},
    }


def _scoreboard_columns(server: Any, viewer: Viewer) -> tuple[list[Any], list[Any]]:
    """
    The player stats a scoreboard can have, of the ones that add up over a period: the columns of the players' ranking
    (data.ranking_columns, or its defaults), and the others players are ranked by, for what room is left.
    """
    player_type = server.entity_manager.player_entity_type
    if not can_see_type(server, player_type, viewer):
        return [], []
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)

    def counted(one: Any) -> bool:
        return (not one.is_derived and one.stat_type.is_cumulative and not one.counts_whole_visits
                and one.category is None and server.period_manager.tracks(one))

    chosen = [one for one in ser.listing_columns(player_type, server, include_hidden, table="players")[0] if counted(one)]
    others = [one for one in ser.main_stat_definitions(player_type, server, include_hidden, limit=40)
              if counted(one) and one not in chosen]
    return chosen[:SCOREBOARD_COLUMNS], others


def _scope_of(server: Any, viewer: Viewer, kind: str, target_name: str | None) -> dict[str, Any] | None:
    """
    What a period was about, to draw it: the map, by its name and its picture. `entity_type` is None, so there is no
    link, when the viewer does not see that type: the name of a period's map is public, its page is not.
    """
    manager = server.period_manager
    period_type = manager.types.get(kind)
    code = manager.scope_type_code(period_type) if period_type is not None and target_name else None
    entity_type = server.entity_manager.get_entity_type(code=code) if code else None
    if entity_type is None:
        return None
    entity = entity_type.get_entity_by_targetname(target_name)
    return {
        "entity_type": entity_type.code if can_see_type(server, entity_type, viewer) else None,
        "target_name": target_name,
        "name": entity.display_name if entity is not None else target_name,
        "image": ser.entity_image(entity.data if entity is not None else None, entity_type, target_name),
        "image_fit": ser.entity_image_fit(entity_type),
    }


def _asked_type(server: Any, code: str, viewer: Viewer) -> Any:
    """The type of an `?entity_type=` filter: one that does not exist, or not for this viewer, is a 400."""
    entity_type = server.entity_manager.get_entity_type(code=code)
    if entity_type is None or not can_see_type(server, entity_type, viewer):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No entity type '{code}' on this server")
    return entity_type


def _seen_awards(rows: Iterable[dict[str, Any]], unseen: Iterable[Any], private: bool) -> list[dict[str, Any]]:
    """
    The award rows whose winner is of a type the viewer sees, for a query with no limit of its own. `private`: the
    players who hid their rank or their profile are not named.
    """
    hidden = {entity_type.id for entity_type in unseen}
    rows = [row for row in rows if row.get("type_id") not in hidden]
    return ser.without_hidden_winners(rows) if private else rows


def _type_code(server: Any, type_id: Any) -> str | None:
    entity_type = server.entity_manager.entity_types.get(int(type_id)) if type_id is not None else None
    return entity_type.code if entity_type is not None else None


def _stat_fields(server: Any, stat_id: Any) -> dict[str, Any]:
    """What a counter says of its stat: its key, the type it is a stat of by name, and how its value reads."""
    for entity_type in server.entity_manager.entity_types.values():
        definition = entity_type.get_stat_by_id(int(stat_id))
        if definition is not None:
            return {"stat_key": definition.stat_key, "stat_name": definition.display_name,
                    "entity_type_name": entity_type.display_name or entity_type.code,
                    "value_type": definition.stat_type.value,
                    # what the type is ranked by, and not one of a kind per weapon: what a page shows first
                    "is_headline": (definition.is_main or definition.is_leaderboard) and definition.category is None}
    return {"stat_key": None, "stat_name": None, "entity_type_name": None, "value_type": None, "is_headline": False}


def _counter_row(server: Any, row: dict[str, Any]) -> dict[str, Any]:
    """
    One counter of a closed period, from its database row.

    The page draws a picture beside every name in its per-stat leaderboards, so the row carries the entity's
    own one - a player's Steam avatar, a weapon's icon - resolved from its `data` the way every other listing
    resolves it. Without it the leaderboards were the one part of the site drawing initials for players whose
    face is everywhere else (#213).
    """
    type_id = row.get("type_id")
    entity_type = server.entity_manager.entity_types.get(int(type_id)) if type_id is not None else None
    data = ser.json_data(row, "entity_data")
    target_name = row.get("target_name")
    return {
        "entity_id": int(row["entity_id"]),
        "entity_type": entity_type.code if entity_type is not None else None,
        "target_name": target_name,
        "name": row.get("current_name") or data.get("display_name") or target_name,
        "image": ser.entity_image(data, entity_type, target_name) if entity_type is not None else None,
        "image_fit": ser.entity_image_fit(entity_type),
        **_stat_fields(server, row["stat_id"]),
        **({"stat_count": int(row["stat_count"]), "stat_total": row["stat_total"]} if "stat_count" in row else {}),
        "value": row["value"],
        "start_value": row.get("start_value"),
        "end_value": row.get("end_value"),
    }


def _hidden_players(server: Any, period: Any, stored: Mapping[int, Mapping[str, Any]]) -> set[int]:
    """The players of an open period who hid their rank or their profile: from memory, or `stored` for who left."""
    player_type = server.entity_manager.player_entity_type
    hidden = set()
    for entity_id, (type_code, _) in period.meta.items():
        if type_code != player_type.code:
            continue
        player, row = player_type.get_entity_by_id(entity_id), stored.get(entity_id) or {}
        if (player.hide_rank or player.hide_profile) if player else (row.get("hide_rank") or row.get("hide_profile")):
            hidden.add(entity_id)
    return hidden


def _live_counters(server: Any, period: Any, stat_ids: Collection[int] | None,
                   stored: Mapping[int, Mapping[str, Any]] | None = None,
                   without: Collection[int] = (), per_stat: int | None = None) -> list[dict[str, Any]]:
    """
    The counters of an open period for those stats (None: all), straight from the Period object in memory, without
    those of the entities in `without`. `per_stat`: the best of each stat, as WebRepository.period_stats().
    """
    items = []
    wanted = None if stat_ids is None else set(stat_ids)
    found = [(key, value) for key, value in period.counters.items()
             if key[0] not in without and (wanted is None or key[1] in wanted)]
    of_stat: dict[int, list[float]] = {}                 # stat id -> how many moved it, what they came to
    if per_stat is not None:
        found.sort(key=lambda one: (-one[1], one[0][0]))
        kept = []
        for (entity_id, stat_id), value in found:
            counted = of_stat.setdefault(stat_id, [0, 0.0])
            counted[0] += 1
            counted[1] += value
            if counted[0] <= per_stat:
                kept.append(((entity_id, stat_id), value))
        found = kept
    for (entity_id, stat_id), value in found:
        type_code, target_name = period.meta.get(entity_id, (None, None))
        before, after = (period.values.get((entity_id, stat_id)) or [None, None])[:2]
        # the picture too, not only the name: the leaderboards draw one beside every row (#213)
        name, image, image_fit = _live_winner(server, type_code, entity_id, target_name, stored)
        items.append({
            "entity_id": entity_id,
            "entity_type": type_code,
            "target_name": target_name,
            "name": name,
            "image": image,
            "image_fit": image_fit,
            **_stat_fields(server, stat_id),
            **({"stat_count": of_stat[stat_id][0], "stat_total": of_stat[stat_id][1]} if per_stat is not None else {}),
            "value": value,
            "start_value": before,
            "end_value": after,
        })
    items.sort(key=lambda item: item["value"], reverse=True)
    return items if per_stat is not None else items[:500]


def _live_winner(server: Any, type_code: str | None, entity_id: int, target_name: str | None,
                 stored: Mapping[int, Mapping[str, Any]] | None = None) -> tuple[str | None, str | None, str]:
    """
    The name, the picture and the picture's fit of an entity of an open period, as `award_row` gives them for a
    stored award.

    An open period's pending awards and live counters are built here rather than from a row, so everything the
    page draws has to be put on them explicitly - the name (a player's nickname, not their SteamID, falling back
    to the target name) and the entity's own face (#200, #213).

    Memory is the first source and `stored` - the database rows of the ids memory no longer has, fetched with
    `_uncached_ids` - the second. A player who leaves while the map is still being played is written and then
    dropped from the cache (EntityManager.evict_offline_players), and from that cache miss alone this answered
    the target name, which for a player is their SteamID, and no picture at all: the page of a running map read
    as a column of 17-digit numbers with blank faces, each of which turned back into a nickname only when that
    player reconnected (#223).
    """
    entity_type = server.entity_manager.get_entity_type(code=type_code) if type_code else None
    entity = entity_type.get_entity_by_id(entity_id) if entity_type is not None else None
    row = (stored or {}).get(entity_id) or {} if entity is None else {}
    data = getattr(entity, "data", None) if entity is not None else row.get("data")
    name = (getattr(entity, "display_name", None) if entity is not None else
            (row.get("current_name") or (data or {}).get("display_name"))) or target_name
    image = ser.entity_image(data, entity_type, target_name) if entity_type is not None else None
    return name, image, ser.entity_image_fit(entity_type)


def _uncached_ids(server: Any, period: Any, entity_ids: Iterable[int]) -> list[int]:
    """The ids of `period` whose entity is not in the daemon's memory, so one query can fetch all of them."""
    missing = []
    for entity_id in dict.fromkeys(entity_ids):
        type_code, _ = period.meta.get(entity_id, (None, None))
        entity_type = server.entity_manager.get_entity_type(code=type_code) if type_code else None
        if entity_type is None or entity_type.get_entity_by_id(entity_id) is None:
            missing.append(entity_id)
    return missing


def _period_stub(row: dict[str, Any]) -> Any:
    """`applicable_awards` only reads .kind and .scope_target of a period."""
    class _Stub:
        kind = row["kind"]
        scope_target = row.get("scope_target_name")

    return _Stub()


def _award_search(server: Any, award_name: str | None, entity_type: str | None,
                  viewer: Viewer) -> tuple[list[str] | None, int | None]:
    """
    The two filters of an award search the database cannot read as typed: an award's NAME and a winner's TYPE.

    Award names live on the definitions, which the daemon holds in memory - `pulsestats_awards` only has the
    key - so "killer" becomes the keys of every award whose display name (or key) has it, before the query, and
    the query stays an indexed `award_key IN (...)`. An empty list is an answer ("no award is called that"),
    which the repository returns as an empty page; None is "no name was asked for".

    The type is a code in the URL (`players`, `map`) and an id in the table; one that does not exist is a 400,
    the way `GET .../periods/{id}?entity_type=` answers it, rather than a quietly empty page.
    """
    award_keys = None
    if award_name and award_name.strip():
        needle = award_name.strip().lower()
        award_keys = sorted({definition.award_key
                             for definitions_of_kind in server.period_manager.awards.values()
                             for definition in definitions_of_kind
                             if needle in (definition.display_name or "").lower()
                             or needle in definition.award_key.lower()})
    return award_keys, _asked_type(server, entity_type, viewer).id if entity_type else None


async def _award_filter_options(context: WebContext, server: Any, repository: WebRepository,
                                unseen: Collection[Any]) -> dict[str, Any]:
    """
    What there is to filter the awards BY, for the page to build its controls from without a second request:
    the award definitions, the period kinds that define one, the scopes that have actually given one and the
    kinds of thing an award is won by. Without the awards of the `unseen` types.
    """
    hidden = {entity_type.code for entity_type in unseen}
    definitions = [definition for definitions_of_kind in server.period_manager.awards.values()
                   for definition in definitions_of_kind if definition.entity_type_code not in hidden]
    # The kinds that define an award, not every kind the server has: a filter that can only return nothing is
    # noise. `level` rides along (and orders them, finest first) because a reader groups awards by period the
    # way the pack nests them - a map, then a day, then a week.
    defines_an_award = {definition.period_kind for definition in definitions}
    scopes = await context.cached(("award_scopes", server.id), AWARDS_CACHE_SECONDS, repository.award_scopes, server.id)
    # who an award can be won by - players, maps, weapons, clans - named the way the rest of the panel names them
    won_by: dict[str, str] = {}
    for definition in definitions:
        code = definition.entity_type_code
        if code and code not in won_by:
            entity_type = server.entity_manager.get_entity_type(code=code)
            won_by[code] = getattr(entity_type, "display_name", None) or code
    return {
        "definitions": [
            {
                "award_key": definition.award_key,
                "display_name": definition.display_name,
                "period_kind": definition.period_kind,
                "entity_type": definition.entity_type_code,
                "top_n": definition.top_n,
                "scope_target": definition.scope_target,
            }
            for definition in definitions
        ],
        "period_kinds": [entry for entry in ser.period_kinds(server) if entry["kind"] in defines_an_award],
        "scopes": [{"target_name": row["target_name"], "awards": int(row["awards"])} for row in scopes],
        "entity_types": [{"code": code, "display_name": name}
                         for code, name in sorted(won_by.items(), key=lambda item: item[1].lower())],
    }


async def _period_summary(context: WebContext, server: Any, repository: WebRepository,
                          period_id: int | None) -> dict[str, Any] | None:
    """
    With `?period_id=`, which period that is - its kind, its map, when it ended - so a page opened from a link
    ("see these awards in the log") can say what it is showing. None for no period, or one of another server.
    """
    if period_id is None:
        return None
    period = await context.run(repository.get_period, period_id)
    if period is None or int(period.get("server_id") or 0) != server.id:
        return None
    period_type = server.period_manager.types.get(period["kind"])
    return {
        "id": int(period["id"]), "kind": period["kind"],
        "display_name": getattr(period_type, "display_name", None) or period["kind"],
        "scope_target_name": period.get("scope_target_name"),
        "started_at": ser.iso(period.get("started_at")), "ended_at": ser.iso(period.get("ended_at")),
    }


@router.get("/{server_ref}/awards")
async def list_awards(
    award_key: str | None = Query(None, description="Only this award"),
    award_name: str | None = Query(None, max_length=64,
                                   description="Only the awards whose name (or key) has this text"),
    period_kind: str | None = Query(None, description="Only awards from periods of this kind (map, day, week...)"),
    period_id: int | None = Query(None, ge=1, description="Only the awards this one period gave"),
    scope: str | None = Query(None, description="Only awards won on this scope entity (a map's target name)"),
    entity_type: str | None = Query(None, max_length=64,
                                    description="Only awards won by entities of this type (player, map, weapon...)"),
    target: str | None = Query(None, max_length=128,
                               description="Only the awards of this one winner, by target name (with entity_type)"),
    winner: str | None = Query(None, max_length=128, description="Name or target name of the winner, a substring"),
    rank: int | None = Query(None, ge=1, description="Only this placing (1 = the winners)"),
    since: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only awards given at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only awards given at or before this moment")] = None,
    sort: str = Query("newest", pattern="^(newest|oldest|value)$",
                      description="newest (default) or oldest first, or the biggest winning values first"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Every award given on this server, newest first (the "hall of fame" of the website), narrowed by any of the
    filters above: one award or the awards whose name has some text, one period kind or one period, the map it
    was won on, what kind of thing won it and which one, who won it, the placing, a date range.

    They are SQL, not a filter over one page, so `total` and the pager follow them. The payload also carries
    what there is to filter *by* — the award definitions, the period kinds and the scopes that have actually
    given an award, the types awards are won by — so the page can build its own controls without a second
    round of requests. With `period_id` it carries that period too (`period`), so a page opened from a link
    can say which map it is showing the awards of.

    Without `players.view_sensitive`, an award won by a player who hid their rank or their profile is in the log
    without naming them, and `winner` does not find them. `target` is the awards tab of one profile: it answers for
    whoever has a public one.
    """
    award_keys, type_id = _award_search(server, award_name, entity_type, viewer)
    unseen = unseen_types(server, viewer)
    private = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    search = {"award_key": award_key, "period_kind": period_kind, "scope": scope, "winner": winner, "rank": rank,
              "since": since, "until": until, "period_id": period_id, "type_id": type_id, "target": target,
              "award_keys": tuple(award_keys) if award_keys is not None else None,
              "exclude_types": tuple(one.id for one in unseen), "exclude_hidden_players": private and bool(winner),
              "exclude_hidden_profiles": private and bool(target)}
    if winner or target:                  # who can be found by name is up to them: never a minute late
        total = await context.run(repository.count_awards, server.id, **search)
    else:
        total = await context.cached_async(("awards_total", server.id, *search.items()), AWARDS_CACHE_SECONDS,
                                           lambda: context.run(repository.count_awards, server.id, **search))
    rows, _ = await context.run(repository.list_awards, server.id, limit=paging.limit, offset=paging.offset,
                                sort=sort, with_total=False, **search)
    if private and not target:
        rows = ser.without_hidden_winners(rows)
    definitions = {definition.award_key: definition
                   for definitions_of_kind in server.period_manager.awards.values()
                   for definition in definitions_of_kind}
    types_by_id = {entity_type.id: entity_type
                   for entity_type in server.entity_manager.entity_types.values()}
    payload = ser.page([ser.award_row(row, definitions, types_by_id) for row in rows],
                       total, paging.limit, paging.offset)
    payload.update(await _award_filter_options(context, server, repository, unseen))
    payload["period"] = await _period_summary(context, server, repository, period_id)
    payload["filters"] = {"award_key": award_key, "award_name": award_name, "period_kind": period_kind,
                          "period_id": period_id, "scope": scope, "entity_type": entity_type, "target": target,
                          "winner": winner, "rank": rank, "since": ser.iso(since), "until": ser.iso(until),
                          "sort": sort}
    return payload


@router.get("/{server_ref}/awards/leaders")
async def award_leaders(
    award_key: str | None = Query(None, description="Only this award"),
    award_name: str | None = Query(None, max_length=64,
                                   description="Only the awards whose name (or key) has this text"),
    period_kind: str | None = Query(None, description="Only awards from periods of this kind (map, day, week...)"),
    period_id: int | None = Query(None, ge=1, description="Only the awards this one period gave"),
    scope: str | None = Query(None, description="Only awards won on this scope entity (a map's target name)"),
    entity_type: str | None = Query(None, max_length=64,
                                    description="Only winners of this type (player, map, weapon...)"),
    since: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only awards given at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only awards given at or before this moment")] = None,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Who has the most awards: one row per winner with their medals - `golds` (firsts), `silvers`, `bronzes` and
    `podiums` (every placing) - ranked golds first, the way a medal table is read.

    `/awards/{key}/history` answers "whose trophy is THIS"; nothing answered "who has won the most" across
    every award, or across this month's, or across the awards of one map - the log is one row per placing,
    so its pages are a feed and not a table. The filters are the log's (one search, one piece of SQL), so a
    medal table and the log it was counted from always agree.

    Privacy is the leaderboard's: a medal table ranks people, so a player who hid their rank or their profile
    is left out of it for anyone without `players.view_sensitive` - who sees everyone, as they do on the
    leaderboard.
    """
    award_keys, type_id = _award_search(server, award_name, entity_type, viewer)
    unseen = unseen_types(server, viewer)
    exclude_hidden = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    search = {"limit": paging.limit, "offset": paging.offset, "award_key": award_key, "period_kind": period_kind,
              "scope": scope, "since": since, "until": until, "period_id": period_id, "type_id": type_id,
              "award_keys": tuple(award_keys) if award_keys is not None else None,
              "exclude_hidden_players": exclude_hidden, "exclude_types": tuple(one.id for one in unseen)}
    rows, total = await context.cached_async(("award_leaders", server.id, *search.items()), AWARDS_CACHE_SECONDS,
                                             lambda: context.run(repository.award_leaders, server.id, **search))
    types_by_id = {entity_type.id: entity_type
                   for entity_type in server.entity_manager.entity_types.values()}
    items = []
    for position, row in enumerate(rows, start=paging.offset + 1):
        type_object = types_by_id.get(int(row["type_id"])) if row.get("type_id") is not None else None
        data = ser.json_data(row, "entity_data")
        items.append({
            "position": position,
            "entity_id": int(row["entity_id"]),
            "entity_type": type_object.code if type_object is not None else None,
            "target_name": row.get("target_name"),
            "name": row.get("current_name") or data.get("display_name") or row.get("target_name"),
            "image": ser.entity_image(data, type_object, row.get("target_name")) if type_object is not None else None,
            "image_fit": ser.entity_image_fit(type_object),
            "golds": int(row.get("golds") or 0),
            "silvers": int(row.get("silvers") or 0),
            "bronzes": int(row.get("bronzes") or 0),
            "podiums": int(row.get("podiums") or 0),
            "last_won": ser.iso(row.get("last_won")),
        })
    payload = ser.page(items, total, paging.limit, paging.offset)
    payload.update(await _award_filter_options(context, server, repository, unseen))
    payload["period"] = await _period_summary(context, server, repository, period_id)
    payload["hidden_players_excluded"] = exclude_hidden
    payload["filters"] = {"award_key": award_key, "award_name": award_name, "period_kind": period_kind,
                          "period_id": period_id, "scope": scope, "entity_type": entity_type,
                          "since": ser.iso(since), "until": ser.iso(until)}
    return payload


@router.get("/{server_ref}/awards/showcase")
async def award_showcase(
    history: int = Query(1, ge=1, le=MAX_AWARD_HISTORY,
                         description="How many of each award's most recent periods to include"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Who holds each award, and who held it before: one entry per award the server defines, with the podium of the
    last period that gave it and - with `?history=` - the podiums of the periods before that.

    This is a different question from `/awards`, which is the log of every award ever given, newest first - a
    page of which one busy award can fill on its own. Here every award gets its own place whether it was given
    an hour ago or never, so the page reads as a trophy wall rather than as a feed.

    `history` is why the wall is worth scrolling. "Who holds it" alone says nothing about whether the same name
    keeps winning, which is the thing people look at an award for; the last few periods say it at a glance. The
    current holder stays in `winners` whatever `history` is, so a caller that only wants that is unaffected.
    """
    unseen = unseen_types(server, viewer)
    hidden = {entity_type.code for entity_type in unseen}
    podiums = await context.run(repository.latest_award_podiums, server.id, history, [one.id for one in unseen])
    if not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE):
        podiums = ser.without_hidden_winners(podiums)
    counts = await context.cached(("award_counts", server.id), AWARDS_CACHE_SECONDS, repository.award_counts, server.id)

    by_key: dict[str, list[dict[str, Any]]] = {}
    for row in podiums:
        by_key.setdefault(str(row["award_key"]), []).append(row)

    items = []
    seen: set[str] = set()
    for definitions_of_kind in server.period_manager.awards.values():
        for definition in definitions_of_kind:
            if definition.award_key in seen:
                continue
            seen.add(definition.award_key)
            if definition.entity_type_code in hidden:
                continue
            items.append(_showcase_entry(server, definition, by_key.get(definition.award_key, []),
                                         counts.get(definition.award_key, 0)))
    # an award whose definition was removed still has winners: they are history, and dropping them would make
    # the wall quietly disagree with the awards page
    for key, rows in by_key.items():
        if key not in seen:
            items.append(_showcase_entry(server, None, rows, counts.get(key, 0), key))
    items.sort(key=lambda entry: (entry["winners"] == [], entry["display_name"].lower()))
    # What kind of period gives each award is the first thing that tells two awards apart - "best of the map" and
    # "best of the week" are not the same trophy - so the wall groups by it, finest period first. The names and
    # the nesting live on the period types, not on the awards, which is why the list comes along.
    return {"items": items, "history": history, "period_kinds": ser.period_kinds(server)}


@router.get("/{server_ref}/awards/periods")
async def awards_by_period(
    kind: str | None = Query(None, description="Which kind of period (map, day, week...); the finest by default"),
    limit: int = Query(5, ge=1, le=MAX_AWARD_PERIODS,
                       description="How many of that kind's most recent periods to include"),
    latest_per_scope: bool = Query(False, description="One period per scope: what each map last gave out"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The awards of one kind of period, **one entry per period**, newest first: the map that just ended and what
    it gave out, then the one before it.

    This is the award wall read the way a server actually gives awards. `/awards/showcase` answers "who holds
    each award", which on a server that plays twenty maps a night is twenty periods collapsed into one name;
    and the log (`/awards`) answers "has anybody ever won X" but is a flat feed. Neither answers "what happened
    on ze_bathroom", which is the question a list of periods is.

    Each period carries what it was scoped to (the map, by target name and display name, with its type so the
    caller can link to it) and its awards, each with its own podium. `period_kinds` comes along so a caller can
    offer the other kinds without a second request - and `kind` defaults to the finest one, the period that
    actually moves. A kind's `scope_role` says whether its periods are about anything, which is what makes the
    next paragraph worth offering.

    `latest_per_scope=true` answers the other half of the same question: not the last periods but the last
    period of **each** scope - what every map has given out the last time it was played. On a rotation those
    are different lists, and only one of them can answer "what happened on ze_bathroom": five recent periods
    are five runs of whatever came up tonight, while five scoped ones are five maps. Periods about nothing are
    left out of it, since the default already lists those. The payload is the same shape either way, so one
    reader draws both.
    """
    kinds = ser.period_kinds(server)
    if kind:
        if not any(entry["kind"] == kind for entry in kinds):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no '{kind}' period")
    else:
        # the finest kind, and with latest_per_scope the finest kind that is ABOUT something: asking what each
        # map last gave out and being answered for a kind with no map in it is an empty list, not an answer
        offered = [entry for entry in kinds if entry["scope_role"]] if latest_per_scope else kinds
        kind = offered[0]["kind"] if offered else None
    if kind is None:
        return {"kind": None, "period_kinds": kinds, "latest_per_scope": latest_per_scope, "items": []}

    unseen = unseen_types(server, viewer)
    periods = await context.run(repository.award_periods, server.id, kind, limit, latest_per_scope,
                                [one.id for one in unseen])
    items = await _periods_given(context, server, viewer, repository, periods, unseen)
    return {"kind": kind, "period_kinds": kinds, "limit": limit,
            "latest_per_scope": latest_per_scope, "items": items}


@router.get("/{server_ref}/awards/latest")
async def latest_awards(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What the last period of **every** kind gave out - the last round, map, day, week - finest first: the server page's
    Latest awards. Each item is one of `/awards/periods`, with its kind's `kind_name`; a kind that has given nothing
    yet has none.
    """
    unseen = unseen_types(server, viewer)
    names, periods = {}, []
    for entry in ser.period_kinds(server):
        names[entry["kind"]] = entry["display_name"]
        periods += await context.run(repository.award_periods, server.id, entry["kind"], 1, False,
                                     [one.id for one in unseen])
    items = await _periods_given(context, server, viewer, repository, periods, unseen) if periods else []
    return {"items": [{**item, "kind_name": names.get(item["kind"], item["kind"])} for item in items]}


async def _periods_given(context: WebContext, server: Any, viewer: Viewer, repository: WebRepository,
                         periods: list[dict[str, Any]], unseen: Any) -> list[dict[str, Any]]:
    """These periods (`award_periods` rows), each with what it was about and every award it gave with its podium."""
    rows = _seen_awards(await context.run(repository.awards_of_periods, [row["id"] for row in periods]), unseen,
                        not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE))
    definitions = {definition.award_key: definition
                   for definitions_of_kind in server.period_manager.awards.values()
                   for definition in definitions_of_kind}
    types_by_id = {entity_type.id: entity_type
                   for entity_type in server.entity_manager.entity_types.values()}

    # the rows of one period, grouped under the award they belong to: a podium, not a list of placings
    by_period: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_period.setdefault(int(row["period_id"]), []).append(ser.award_row(row, definitions, types_by_id))

    items = []
    for period in periods:
        scope_data = ser.json_data(period, "scope_data")
        awards: dict[str, dict[str, Any]] = {}
        for award in by_period.get(int(period["id"]), []):
            entry = awards.get(award["award_key"])
            if entry is None:
                entry = awards[award["award_key"]] = {
                    "award_key": award["award_key"],
                    "display_name": award["display_name"],
                    "description": award["description"],
                    "image": award["award_image"],
                    "winners": [],
                }
            entry["winners"].append({key: award[key] for key in
                                     ("rank", "value", "value_type", "target_name", "name", "image", "entity_type")})
        items.append({
            "period_id": int(period["id"]),
            "kind": period["kind"],
            "started_at": ser.iso(period.get("started_at")),
            "ended_at": ser.iso(period.get("ended_at")),
            # what the period was about: the map it was played on, named the way the rest of the panel names it
            "scope_target_name": period.get("scope_target_name"),
            "scope_name": (scope_data.get("display_name") or period.get("scope_target_name")),
            "scope_entity_type": _type_code(server, period.get("scope_type_id")),
            # ...and its picture, to draw it with
            "scope": _scope_of(server, viewer, period["kind"], period.get("scope_target_name")),
            "awards_count": int(period.get("awards_count") or 0),
            "awards": list(awards.values()),
        })
    return items


@router.get("/{server_ref}/awards/{award_key}/history")
async def award_history(
    award_key: str,
    holders: int = Query(10, ge=1, le=MAX_AWARD_HOLDERS,
                         description="How many of the award's most decorated entities to include"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    One award, everything about it: what it is, whose it is, and every time it has ever been given, with when.

    The three award endpoints before this one are each a list of something else. `/awards/showcase` is a page
    of every award with the last winner of each; `/awards/periods` is a page of periods; `/awards` is a flat
    log that *can* be filtered to one award but has no identity - no name, no picture, no total, and no answer
    to the question people actually open a trophy for, which is whose it is. This is that page.

    * `award` is the definition as the wall knows it, plus `times_awarded`. An award whose definition was
      deleted still answers here, named by the key, because its winners are history.
    * `holders` is who owns it: every entity that has ever placed, by firsts taken, with the podiums they have
      placed in at all, when they last won and their best winning value. "Who holds best killer" is one map's
      answer; this is every map's.
    * `items` is the history, newest first and paged: one entry per period that gave the award, with what the
      period was about (the map) and the whole podium it gave - the time included, which is the closing of the
      period, because that is when an award is given.

    Privacy is the medal table's: `holders` ranks people, so it leaves out the players who hid their rank or their
    profile for anyone without `players.view_sensitive`, and the podiums of `items` do not name them.

    A `?limit=`/`?offset=` walks the history; `total` is the number of periods, which is not the number of
    rows: one period hands out a podium.
    """
    unseen = unseen_types(server, viewer)
    hidden, hidden_ids = {one.code for one in unseen}, [one.id for one in unseen]
    private = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    definition = next((candidate
                       for definitions_of_kind in server.period_manager.awards.values()
                       for candidate in definitions_of_kind
                       if candidate.award_key == award_key and candidate.entity_type_code not in hidden), None)
    periods, total = await context.run(repository.award_history_periods, server.id, award_key,
                                       paging.limit, paging.offset, hidden_ids)
    if definition is None and not total:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"[{server.short_name}] has no award '{award_key}' and has never given one")
    total_given = (await context.run(repository.award_counts, server.id)).get(award_key, 0)

    rows = _seen_awards(await context.run(repository.awards_of_periods, [row["id"] for row in periods], award_key),
                        unseen, private)
    holder_rows = await context.run(repository.award_holders, server.id, award_key, holders, hidden_ids, private)
    definitions = {definition.award_key: definition} if definition is not None else {}
    types_by_id = {entity_type.id: entity_type
                   for entity_type in server.entity_manager.entity_types.values()}
    entity_type = (server.entity_manager.get_entity_type(code=definition.entity_type_code)
                   if definition is not None else None)

    by_period: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_period.setdefault(int(row["period_id"]), []).append(ser.award_row(row, definitions, types_by_id))

    items = []
    for period in periods:
        scope_data = ser.json_data(period, "scope_data")
        winners = sorted(by_period.get(int(period["id"]), []), key=lambda award: award["rank"])
        items.append({
            "period_id": int(period["id"]),
            "kind": period["kind"],
            "started_at": ser.iso(period.get("started_at")),
            # when the award was given: a period hands its awards out as it closes
            "ended_at": ser.iso(period.get("ended_at")),
            "scope_target_name": period.get("scope_target_name"),
            "scope_name": (scope_data.get("display_name") or period.get("scope_target_name")),
            "scope_entity_type": _type_code(server, period.get("scope_type_id")),
            "winners": [{key: award[key] for key in
                         ("rank", "value", "value_type", "target_name", "name", "image", "entity_type")}
                        for award in winners],
        })

    return {
        **ser.page(items, total, paging.limit, paging.offset),
        "award": _award_identity(server, definition, award_key, total_given),
        "holders": [
            {
                "entity_id": int(row["entity_id"]),
                "target_name": row.get("target_name"),
                "name": (row.get("current_name") or ser.json_data(row, "entity_data").get("display_name")
                         or row.get("target_name")),
                "image": (ser.entity_image(ser.json_data(row, "entity_data"), entity_type, row.get("target_name"))
                          if entity_type is not None else None),
                "entity_type": _type_code(server, row.get("type_id")),
                "won": int(row.get("won") or 0),
                "podiums": int(row.get("podiums") or 0),
                "last_won": ser.iso(row.get("last_won")),
                "best_value": row.get("best_value"),
            }
            for row in holder_rows
        ],
        "period_kinds": ser.period_kinds(server),
    }


def _award_identity(server: Any, definition: Any, award_key: str, times_awarded: int) -> dict[str, Any]:
    """
    What an award IS, the way the wall's card knows it - without a podium, which the page has its own answer for.

    `defined` is false for an award whose definition was deleted: its winners are still history, and a page that
    404'd on them would disagree with the log that still lists them.
    """
    return {
        "award_key": award_key,
        "display_name": getattr(definition, "display_name", None) or award_key,
        "description": getattr(definition, "description", None),
        "image": getattr(definition, "image", None),
        "period_kind": getattr(definition, "period_kind", None),
        "entity_type": getattr(definition, "entity_type_code", None),
        "top_n": getattr(definition, "top_n", None),
        "scope_target": getattr(definition, "scope_target", "") or None,
        "sort_order": getattr(definition, "sort_order", None),
        "is_active": bool(getattr(definition, "is_active", True)),
        "defined": definition is not None,
        "times_awarded": int(times_awarded),
    }


@router.patch("/{server_ref}/awards/{period_kind}/{award_key}")
async def update_award_presentation(
    period_kind: str,
    award_key: str,
    body: AwardPresentationBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Give an award a picture, a name or a description.

    Awards arrive from a game pack, and until now nothing about one could be changed from the panel at all - so
    an installation that wanted a trophy next to "Player of the day" had to edit SQL. This is the presentation
    half only: what an award *ranks* stays the pack's (and `value_config`'s) business, because changing that
    means re-resolving the expression against the stat definitions and reporting which stats it can no longer
    read, which is a real editor rather than a column write.

    The change is live. The row is written, the period manager's copy of it is replaced and its awards are
    resolved again, so the next period that closes uses the new name without a restart.
    """
    sent = body.model_dump(exclude_unset=True)
    scope_target = str(sent.pop("scope_target", "") or "")
    if not sent:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")

    manager = server.period_manager
    row = next((candidate for candidate in manager._award_rows
                if candidate["period_kind"] == period_kind and candidate["award_key"] == award_key
                and (candidate.get("scope_target") or "") == scope_target), None)
    if row is None:
        where = f" for '{scope_target}'" if scope_target else ""
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"[{server.short_name}] has no award '{period_kind}.{award_key}'{where}")

    fields: dict[str, Any] = {}
    if "image" in sent:
        fields["image"] = (sent["image"] or "").strip() or None     # empty clears it rather than storing ""
    if "display_name" in sent and sent["display_name"]:
        fields["display_name"] = sent["display_name"].strip()
    if "description" in sent:
        fields["description"] = (sent["description"] or "").strip() or None

    changed = await context.run(repository.update_award_definition, server.id, period_kind, award_key,
                                scope_target, fields)
    if not changed:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"'{period_kind}.{award_key}' is in memory but not in the database: reload the server")
    row.update(fields)                      # the manager's own copy, so refresh_awards sees the new values
    manager.refresh_awards()
    await context.audit(viewer, "award.update", f"server:{server.short_name}/{period_kind}.{award_key}",
                        fields, client_ip(request))
    return {"success": True, "award_key": award_key, "period_kind": period_kind,
            "scope_target": scope_target, **fields}


def _showcase_entry(server: Any, definition: Any, rows: list[dict[str, Any]], total: int,
                    key: str | None = None) -> dict[str, Any]:
    entity_type = server.entity_manager.get_entity_type(code=getattr(definition, "entity_type_code", None))         if definition is not None else None
    def podium(of_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "rank": int(row["rank_position"]),
                "target_name": row.get("target_name"),
                "name": (row.get("current_name") or ser.json_data(row).get("display_name")
                         or row.get("target_name")),
                "image": (ser.entity_image(ser.json_data(row), entity_type, row.get("target_name"))
                          if entity_type is not None else None),
                "value": row["value"],
                "entity_type": _type_code(server, row.get("type_id")),
            }
            for row in sorted(of_rows, key=lambda entry: int(entry["rank_position"]))
        ]

    # Grouped by period, newest first. `recency` comes from the query's window function; a row without it (a
    # single-period call, or a repository that does not set it) lands in one group, which is the old behaviour.
    by_period: dict[Any, list[dict[str, Any]]] = {}
    for row in rows:
        by_period.setdefault(row.get("recency", 1), []).append(row)
    ordered = [by_period[place] for place in sorted(by_period)]

    history = [
        {
            "period_id": int(group[0]["period_id"]) if group[0].get("period_id") is not None else None,
            "kind": group[0].get("kind"),
            "scope_target_name": group[0].get("scope_target_name"),
            "started_at": ser.iso(group[0].get("started_at")),
            "ended_at": ser.iso(group[0].get("ended_at")),
            "winners": podium(group),
        }
        for group in ordered
    ]
    # the current holder on its own as well as first in the history: a card that names the holder wants one, a
    # card that draws the last few periods wants the other, and neither should have to slice the other's shape
    winners = history[0]["winners"] if history else []
    last = ordered[0][0] if ordered else {}
    return {
        "award_key": getattr(definition, "award_key", key),
        "display_name": getattr(definition, "display_name", None) or key,
        "description": getattr(definition, "description", None),
        "image": getattr(definition, "image", None),
        "period_kind": getattr(definition, "period_kind", None) or last.get("kind"),
        "entity_type": getattr(definition, "entity_type_code", None),
        "top_n": getattr(definition, "top_n", None) or len(winners),
        "scope_target": getattr(definition, "scope_target", "") or None,
        "is_active": bool(getattr(definition, "is_active", True)),
        "defined": definition is not None,
        "times_awarded": total,
        "period": {
            "id": int(last["period_id"]) if last.get("period_id") is not None else None,
            "kind": last.get("kind"),
            "scope_target_name": last.get("scope_target_name"),
            "ended_at": ser.iso(last.get("ended_at")),
        } if last else None,
        "winners": winners,
        "history": history,
    }


@router.post("/{server_ref}/periods/{kind}/close")
async def close_period(
    kind: str,
    request: Request,
    replaced: bool = Query(False, description="Record it as replaced rather than ended normally (data.replaced)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_MANAGE)),
) -> dict:
    """
    Close the open period of that kind now: exactly what its close event would do, awards included. Use it when a
    map ended without the plugin saying so (a crash), so the period does not stay open until the next restart.
    `replaced=true` only marks it in the period's `data`; the awards are still computed.

    The open periods **stacked** on this kind (`requires_kind`, #255) close with it, narrowest first and at the
    same instant - their close event is not coming once the thing that wanted them is over. `also_closed` says
    which ones they were.
    """
    manager = server.period_manager
    period = manager.open.get(kind)
    if period is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No open '{kind}' period on {server.short_name}")
    stacked = [ptype.kind for ptype in manager.stacked_on(kind) if ptype.kind in manager.open]
    closed = await manager.close_period(kind, utcnow(), replaced=replaced)
    await context.audit(viewer, "period.close", f"server:{server.short_name}/{kind}",
                        {"period_id": period.id, "replaced": replaced, "also_closed": stacked}, client_ip(request))
    # a failed write is queued and retried on the next tick: the period is closed in memory, not yet in the database
    queued = closed is not None and manager.is_closing(closed)
    return {"success": closed is not None and not queued, "queued_for_retry": queued, "period_id": period.id,
            "kind": kind, "replaced": replaced, "also_closed": stacked}


# ======================================================================================
# The editor: period types and award definitions
# ======================================================================================
def _period_type_payload(server: Any, period_type: Any) -> dict[str, Any]:
    """
    One period type as the panel reads it, plus the two things only the running server knows: whether one of
    its periods is open right now, and whether the events it names exist.

    An unknown event is reported and not refused. A period type is a row and the events are a plugin's: a pack
    is installed before the game server ever connects, so "map_start does not exist yet" is the normal state of
    a fresh installation, not a mistake.
    """
    open_period = server.period_manager.open.get(period_type.kind)
    missing = [name for name in (period_type.open_event, period_type.close_event)
               if name and server.event_manager.get_event_by_name(name) is None]
    return {
        "kind": period_type.kind,
        "display_name": period_type.display_name,
        "open_event": period_type.open_event,
        "close_event": period_type.close_event,
        "scope_role": period_type.scope_role,
        "interval_days": period_type.interval_days,
        "level": period_type.level,
        "requires_kind": period_type.requires_kind,
        # why a stacked type is not opening anything right now, in words (#255). None for a type that is not
        # stacked, and for one whose kind IS open - "it is running" rather than a reason it is not.
        "requirement_problem": server.period_manager.requirement_problem(period_type),
        # the narrower types that only run while THIS one does: deactivating it stops them too, and the panel
        # says so before somebody finds out by losing their rounds
        "required_by": [other.kind for other in server.period_manager.stacked_on(period_type.kind)],
        "is_active": bool(period_type.is_active),
        "is_open": open_period is not None,
        "open_period_id": open_period.id if open_period is not None else None,
        "unknown_events": missing,
        "awards": sum(1 for row in server.period_manager._award_rows
                      if row["period_kind"] == period_type.kind),
    }


def _award_payload(server: Any, row: dict[str, Any]) -> dict[str, Any]:
    """One award definition as stored, with whether the daemon can currently resolve it and why not."""
    problem = server.period_manager.award_problem(row["period_kind"], row["award_key"])
    resolved = any(definition.award_key == row["award_key"]
                   and (definition.scope_target or "") == (row.get("scope_target") or "")
                   for definition in server.period_manager.awards.get(row["period_kind"], []))
    return {
        "period_kind": row["period_kind"],
        "award_key": row["award_key"],
        "display_name": row["display_name"],
        "description": row.get("description"),
        "entity_type": row["entity_type_code"],
        "value_expression": row.get("value_expression"),
        "value_config": row.get("value_config"),
        "image": row.get("image"),
        "sort_order": row["sort_order"],
        "min_value": float(row["min_value"]),
        "top_n": int(row["top_n"]),
        "scope_target": row.get("scope_target") or "",
        "is_active": bool(row["is_active"]),
        # usable = the daemon has it compiled and the next period that closes will give it out
        "usable": resolved,
        "problem": None if resolved else (problem or ("inactive" if not row["is_active"] else None)),
    }


@router.get("/{server_ref}/period-types")
async def list_period_types(
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
) -> dict:
    """What this server counts in, widest window first — the order a period opens in, so the nesting reads."""
    types = sorted(server.period_manager.types.values(),
                   key=lambda t: (t.level is None, -(t.level or 0), -(t.interval_days or 0), t.kind))
    return {"items": [_period_type_payload(server, period_type) for period_type in types],
            "total": len(types)}


def _check_requirement(server: Any, body: PeriodTypeBody) -> None:
    """
    A stacked type (`requires_kind`, #255) must not close a loop: A only runs during B, B only runs during A,
    and neither could ever open. The chain is walked with this type's new requirement in place of its stored
    one, so editing `round` to require `event` is checked against what `event` requires now.

    An unknown kind is NOT refused: a pack sets a stacked type up before the kind it needs exists, exactly as a
    period type names an event no plugin has registered yet. The list says so (`requirement_problem`) instead.
    """
    requirements = {kind: ptype.requires_kind for kind, ptype in server.period_manager.types.items()}
    requirements[body.kind] = body.requires_kind
    seen = [body.kind]
    current = body.requires_kind
    while current:
        if current in seen:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "That would make a loop of periods that need each other: "
                                + " needs ".join([*seen, current]))
        seen.append(current)
        current = requirements.get(current)


async def _save_period_type(context: WebContext, server: Any, viewer: Viewer, request: Request,
                            repository: WebRepository, body: PeriodTypeBody, action: str) -> dict:
    _check_requirement(server, body)
    fields = body.model_dump()
    await context.run(repository.save_period_type, server.id, fields)
    server.period_manager.apply_period_type(fields)
    await context.audit(viewer, action, f"server:{server.short_name}/{body.kind}", fields, client_ip(request))
    return _period_type_payload(server, server.period_manager.types[body.kind])


@router.post("/{server_ref}/period-types", status_code=status.HTTP_201_CREATED)
async def create_period_type(
    body: PeriodTypeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add a kind of period. It starts counting at the next event that opens it, or at the next tick for a fixed
    window — nothing re-opens the window that is already running, because a day that began before the type
    existed has no counters for the hours it missed and would say it did.
    """
    if body.kind in server.period_manager.types:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"[{server.short_name}] already has a '{body.kind}' period")
    return await _save_period_type(context, server, viewer, request, repository, body, "period_type.create")


@router.put("/{server_ref}/period-types/{kind}")
async def replace_period_type(
    kind: str,
    body: PeriodTypeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Replace a period type. Renaming is refused: the awards of a kind point at it by that name and its periods
    are recorded under it, so a rename would orphan both — add the new kind and deactivate this one.

    A period of this kind that is open right now keeps running under the old definition until it closes. That
    is deliberate: a window is the thing its counters were collected in, and redefining it mid-flight would
    make the period that closes not the period that opened.
    """
    if kind not in server.period_manager.types:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no '{kind}' period")
    if body.kind != kind:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "A period type cannot be renamed (its periods and awards reference its kind): add "
                            "the new one and deactivate this one")
    return await _save_period_type(context, server, viewer, request, repository, body, "period_type.update")


@router.delete("/{server_ref}/period-types/{kind}")
async def delete_period_type(
    kind: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete a period type, and with it the award definitions that ranked its periods.

    Refused once it has periods: those are history — what was played, what each entity gained, who won what —
    and `is_active: false` is what stops a type from opening another one without throwing that away. Refused
    while one of its periods is open, too: close it first (`POST .../periods/{kind}/close`), so the counters it
    is holding are written instead of dropped.
    """
    if kind not in server.period_manager.types:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no '{kind}' period")
    if kind in server.period_manager.open:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"A '{kind}' period is open right now: close it first, so its counters are written")
    if await context.run(repository.count_periods_of_kind, server.id, kind):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{kind}' has periods in the history, which is why they can still be read. Set "
                            f"is_active to false to stop it from opening another one")

    awards = [row["award_key"] for row in server.period_manager._award_rows if row["period_kind"] == kind]
    # the types stacked on this one (#255) keep their `requires_kind` and stop opening anything, which the
    # list says in so many words ("requires the 'event' period, which this server does not have") rather than
    # being quietly dropped here: what they needed may be added again.
    stranded = [ptype.kind for ptype in server.period_manager.stacked_on(kind)]
    await context.run(repository.delete_period_type, server.id, kind)
    server.period_manager.remove_period_type(kind)
    await context.audit(viewer, "period_type.delete", f"server:{server.short_name}/{kind}",
                        {"deleted_awards": awards, "stranded_types": stranded}, client_ip(request))
    return {"success": True, "kind": kind, "deleted_awards": awards, "stranded_types": stranded}


@router.get("/{server_ref}/award-definitions")
async def list_award_definitions(
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
) -> dict:
    """
    Every award definition as stored, grouped by nothing and ordered by period kind then key.

    `/awards/showcase` answers "who holds this" and leaves out what the daemon cannot resolve; this is the
    definitions themselves, the unusable ones included, because an award that is not firing is exactly what
    somebody opening this page came to find. Not the ones of a type the viewer may not see.
    """
    hidden = {entity_type.code for entity_type in unseen_types(server, viewer)}
    rows = sorted((row for row in server.period_manager._award_rows if row["entity_type_code"] not in hidden),
                  key=lambda row: (row["period_kind"], row["award_key"], row.get("scope_target") or ""))
    return {"items": [_award_payload(server, row) for row in rows], "total": len(rows),
            "kinds": ser.period_kinds(server)}


async def _save_award(context: WebContext, server: Any, viewer: Viewer, request: Request,
                      repository: WebRepository, body: AwardDefinitionBody, action: str) -> dict:
    if body.period_kind not in server.period_manager.types:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"[{server.short_name}] has no '{body.period_kind}' period to give it")
    entity_type = server.entity_manager.get_entity_type(code=body.entity_type)
    if entity_type is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown entity type '{body.entity_type}'")

    row = {
        "period_kind": body.period_kind, "award_key": body.award_key, "display_name": body.display_name,
        "description": body.description, "entity_type_code": entity_type.code,
        "value_expression": body.value_expression, "value_config": body.value_config,
        "image": (body.image or "").strip() or None, "sort_order": body.sort_order,
        "min_value": float(body.min_value), "top_n": int(body.top_n),
        "scope_target": body.scope_target, "is_active": body.is_active,
    }
    # A value that cannot be parsed at all is never going to become valid: that is a 400 now. A value that
    # parses but names a stat nothing has registered is the normal state of a pack whose plugin has not
    # connected, so it is saved and reported (see this module's docstring).
    try:
        parse_award_config(award_config(row))
    except SyntaxError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The value cannot be parsed: {error}") from None
    except (ValueError, EvaluationError) as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None

    fields = {**row, "value_expression": body.value_expression, "value_config": body.value_config}
    await context.run(repository.save_award_definition, server.id, entity_type.id, fields)
    server.period_manager.apply_award_definition(row)
    await context.audit(viewer, action,
                        f"server:{server.short_name}/{body.period_kind}.{body.award_key}", fields,
                        client_ip(request))
    return _award_payload(server, row)


@router.post("/{server_ref}/award-definitions", status_code=status.HTTP_201_CREATED)
async def create_award_definition(
    body: AwardDefinitionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add an award. It is given by the next period of its kind that closes, to the `top_n` entities whose gain
    is highest (or lowest, with `sort_order: asc`) and at least `min_value`.
    """
    if server.period_manager.award_row(body.period_kind, body.award_key, body.scope_target) is not None:
        where = f" for '{body.scope_target}'" if body.scope_target else ""
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"[{server.short_name}] already has '{body.period_kind}.{body.award_key}'{where}")
    return await _save_award(context, server, viewer, request, repository, body, "award.create")


@router.put("/{server_ref}/award-definitions/{period_kind}/{award_key}")
async def replace_award_definition(
    period_kind: str,
    award_key: str,
    body: AwardDefinitionBody,
    request: Request,
    scope_target: str = Query("", max_length=128, description="Which variant ('' = the global one)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Replace an award definition, the whole thing: a PUT that dropped a variable from `value_config` really
    drops it. Its key, kind and scope are its identity and cannot move — that is a different award, which
    `POST` adds and `DELETE` removes.

    The awards it has already given are untouched. `pulsestats_awards` is who won what and when, and changing
    what an award ranks does not change who won it last Tuesday.
    """
    if server.period_manager.award_row(period_kind, award_key, scope_target) is None:
        where = f" for '{scope_target}'" if scope_target else ""
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"[{server.short_name}] has no award '{period_kind}.{award_key}'{where}")
    if (body.period_kind, body.award_key, body.scope_target) != (period_kind, award_key, scope_target):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "An award's kind, key and scope are its identity: add the new one and delete this one")
    return await _save_award(context, server, viewer, request, repository, body, "award.update")


@router.delete("/{server_ref}/award-definitions/{period_kind}/{award_key}")
async def delete_award_definition(
    period_kind: str,
    award_key: str,
    request: Request,
    scope_target: str = Query("", max_length=128, description="Which variant ('' = the global one)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete an award definition. What it has already given stays: who won it is history, and the award log and
    a player's trophies read `pulsestats_awards`, not this.
    """
    if server.period_manager.award_row(period_kind, award_key, scope_target) is None:
        where = f" for '{scope_target}'" if scope_target else ""
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"[{server.short_name}] has no award '{period_kind}.{award_key}'{where}")
    await context.run(repository.delete_award_definition, server.id, period_kind, award_key, scope_target)
    server.period_manager.remove_award_definition(period_kind, award_key, scope_target)
    await context.audit(viewer, "award.delete", f"server:{server.short_name}/{period_kind}.{award_key}",
                        {"scope_target": scope_target}, client_ip(request))
    return {"success": True, "period_kind": period_kind, "award_key": award_key, "scope_target": scope_target}
