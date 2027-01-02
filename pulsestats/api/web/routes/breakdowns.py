"""
api/web/routes/breakdowns.py

A player's stats on each map, and a map's players: the two sides of a breakdown (EntityType.breakdown_period).

    GET /api/servers/{ref}/players/{target}/breakdowns/{code}    one player, one row per map they played
    GET .../players/{target}/breakdowns/{code}/{scope}/periods   one of those maps, every time the player played it
    GET /api/servers/{ref}/entities/{code}/{target}/players      one map, its players ranked by any column

A breakdown is the closed periods' totals plus the periods still open (Repository.breakdown_*), so the map being
played right now is on both pages as of the last flush. The columns are the breakdown's own counts - times played
and time played - then every player stat that adds up over a period (entity/breakdown.py stat_columns).

The privacy is the players' own: a hidden profile is a 404 on its table and is not in a map's ranking, and neither
is a hidden rank, exactly like the leaderboards (players.view_sensitive sees them all).
"""
from __future__ import annotations

from typing import Any, Collection

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    Paging,
    can_see_type,
    get_context,
    get_entity_type,
    get_paging,
    get_server,
    get_viewer,
    require,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.entity import breakdown
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api/servers", tags=["breakdowns"])


def _sensitive(viewer: Viewer) -> bool:
    return viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)


def _scope_type(server: Any, code: str, viewer: Viewer) -> Any:
    """The type `code`, when it keeps a breakdown: anything else has no per-player table to show."""
    scope_type = get_entity_type(server, code, viewer)
    if not scope_type.keeps_breakdown:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"'{code}' keeps no breakdown of its players' stats (data.breakdown)")
    return scope_type


def describe_types(server: Any, viewer: Viewer) -> list[dict[str, Any]]:
    """The breakdowns a player's profile has a section for, for this viewer: `[{entity_type, display_name, period}]`."""
    return [{"entity_type": scope_type.code, "display_name": scope_type.display_name,
             "period": scope_type.breakdown_period, **({"events": True} if scope_type.breakdown_events else {})}
            for scope_type in breakdown.breakdown_types(server.entity_manager)
            if can_see_type(server, scope_type, viewer)]


async def player_favourites(context: WebContext, server: Any, player_id: int, with_stats: bool = False,
                            hidden: Collection[str] = ()) -> list[dict[str, Any]]:
    """
    A player's breakdown favourites - their favourite map - in the shape of the categorised ones, so the
    profile's row of favourites has it next to their favourite team and weapon. Which ones and how they are
    scored is the player type's `data.favourites` (EntityType.favourite_specs), time played without it.
    """
    player_type = server.entity_manager.player_entity_type
    rows = []
    now = utcnow()
    for scope_type, spec in breakdown.favourite_specs(player_type, server.entity_manager):
        presence, stats = await context.run(breakdown.read_player, context.repository, server.id, scope_type.id,
                                            scope_type.breakdown_period, player_id, now)
        # every stat, hidden ones included: a favourite is the same answer whoever asks
        totals = breakdown.describe(player_type, presence, stats, include_hidden=True)
        rows.append(breakdown.favourite(scope_type, totals, spec, player_type))
    return ser.describe_favourites(rows, server.entity_manager, with_stats, hidden)


async def group_favourites(context: WebContext, server: Any, player_ids: list[int], with_stats: bool = False,
                           hidden: Collection[str] = ()) -> list[dict[str, Any]]:
    """The breakdown favourites of a group's players together (#385): the map a clan or a country plays most."""
    player_type = server.entity_manager.player_entity_type
    rows = []
    now = utcnow()
    for scope_type, spec in breakdown.favourite_specs(player_type, server.entity_manager):
        presence, stats = await context.run(breakdown.read_players, context.repository, server.id, scope_type.id,
                                            scope_type.breakdown_period, player_ids, now,
                                            breakdown.favourite_stat_ids(player_type, spec))
        totals = breakdown.describe(player_type, presence, stats, include_hidden=True)
        rows.append(breakdown.favourite(scope_type, totals, spec, player_type))
    return ser.describe_favourites(rows, server.entity_manager, with_stats, hidden)


def _default_sort(player_type: Any, columns: list[dict[str, Any]]) -> str | None:
    """
    What a breakdown kept by event (#776) is sorted by when nothing is asked: it has no times played, so the
    players' main stat (the points gained against it) when it is a column, else its first stored column.
    """
    keys = [column["stat_key"] for column in columns if not column["is_derived"]]
    main = next((definition.stat_key for definition in player_type.stats.values() if definition.is_main), None)
    return main if main in keys else (keys[0] if keys else None)


def _scope_row(scope_type: Any, row: dict[str, Any]) -> dict[str, Any]:
    """One map of a player's table: the map as a page names it, and the player's totals there."""
    cached = scope_type.get_entity_by_id(row["scope_entity_id"])
    target_name = row["scope_target"]
    return {
        "target_name": target_name,
        "name": cached.display_name if cached is not None else target_name,
        "image": ser.entity_image(cached.data if cached is not None else None, scope_type, target_name),
        # a breakdown's scope is a map far more often than not, and a map's picture is a screenshot (#196)
        "image_fit": ser.entity_image_fit(scope_type),
        "periods": row["periods"],
        "seconds": row["seconds"],
        "last_at": ser.iso(row["last_at"]),
        "values": row["values"],
    }


def _favourite_of(server: Any, scope_type: Any, rows: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """The favourite this table answers: the pack's first one about this type, or the default (time played)."""
    player_type = server.entity_manager.player_entity_type
    spec = next((spec for one_type, spec in breakdown.favourite_specs(player_type, server.entity_manager)
                 if one_type is scope_type), None)
    return breakdown.favourite(scope_type, rows, spec, player_type)


async def _player_id(context: WebContext, repository: WebRepository, server: Any, viewer: Viewer, target_name: str) -> int:
    """The entity id of a player whose profile this viewer may read; a 404 for anybody else."""
    row = await context.run(repository.get_entity_row, server.entity_manager.player_entity_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")
    return int(row["id"])


async def _scope_id(context: WebContext, server: Any, scope_type: Any, target_name: str) -> int:
    scope = scope_type.get_entity_by_targetname(target_name)
    if scope is not None:
        return scope.id
    found = await context.run(context.repository.find_entity, scope_type.id, target_name)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {scope_type.code} '{target_name}' on {server.short_name}")
    return int(found)


@router.get("/{server_ref}/players/{target_name}/breakdowns/{code}")
async def player_breakdown(
    target_name: str,
    code: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What one player did on each entity of `code` - every map they played: how many times, for how long, when last,
    and what they gained there in every stat that adds up. Not paged: it is one player, and a page sorts it.
    """
    scope_type = _scope_type(server, code, viewer)
    player_type = server.entity_manager.player_entity_type
    player_id = await _player_id(context, repository, server, viewer, target_name)
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    presence, stats = await context.run(breakdown.read_player, context.repository, server.id, scope_type.id,
                                        scope_type.breakdown_period, player_id, utcnow())
    rows = breakdown.describe(player_type, presence, stats, include_hidden=include_hidden)
    counts = breakdown.has_counts(scope_type)
    columns = breakdown.stat_columns(player_type, include_hidden, counts)
    # the most played first; a breakdown kept by event (#776) has no times played: its first column, then
    first = None if counts else _default_sort(player_type, columns)
    items = sorted((_scope_row(scope_type, one) for one in rows.values()),
                   key=lambda item: ((-item["periods"], -item["seconds"]) if first is None
                                     else (-float(item["values"].get(first) or 0), 0), item["target_name"] or ""))
    return {
        "entity_type": scope_type.code,
        "display_name": scope_type.display_name,
        "period": scope_type.breakdown_period,
        **({"events": True} if scope_type.breakdown_events else {}),
        "target_name": target_name,
        "columns": columns,
        "items": items,
        "favourite": ser.describe_favourites([_favourite_of(server, scope_type, rows)], server.entity_manager)[0],
    }


@router.get("/{server_ref}/players/{target_name}/breakdowns/{code}/{scope}/periods")
async def player_scope_periods(
    target_name: str,
    code: str,
    scope: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    _periods: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Every time one player played one entity of `code` (a map), the last one first: the period, how long they were
    playing in it (null: not known) and what they gained, in the columns of their breakdown - a derived stat worked
    out over that one period. Only the periods whose details are still kept (PeriodCleanupTimeDays): the totals of the
    breakdown count the older ones too.
    """
    scope_type = _scope_type(server, code, viewer)
    if scope_type.breakdown_period is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"The breakdown of '{code}' is not kept by period")
    player_id = await _player_id(context, repository, server, viewer, target_name)
    scope_id = await _scope_id(context, server, scope_type, scope)
    rows, total = await context.run(repository.player_scope_periods, server.id, scope_type.breakdown_period, scope_id,
                                    player_id, paging.limit, paging.offset)
    stats = await context.run(repository.entity_period_stats, player_id, [int(row["id"]) for row in rows])
    now = utcnow()
    described = breakdown.describe(
        server.entity_manager.player_entity_type,
        [{"period_id": int(row["id"]), "periods": 0 if row["data"].get("uncounted") else 1,
          "seconds": row["active_seconds"]} for row in rows],
        stats, key="period_id", include_hidden=viewer.can(perms.PERM_HIDDEN_VIEW))
    return ser.page([{
        "id": int(row["id"]),
        "started_at": ser.iso(row["started_at"]),
        "ended_at": ser.iso(row["ended_at"]),
        "is_open": row["ended_at"] is None,
        "duration_seconds": max(0, int(((row["ended_at"] or now) - row["started_at"]).total_seconds())),
        "values": described[int(row["id"])]["values"],
    } for row in rows], total, paging.limit, paging.offset)


@router.get("/{server_ref}/entities/{code}/{target_name}/players")
async def scope_players(
    code: str,
    target_name: str,
    sort: str = Query("periods", max_length=64,
                      description="A column of the breakdown: periods, seconds or a player stat key"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The players of one entity of `code` - everybody who played a period of this map - ranked by one column of
    the breakdown: who played it most, longest, or gained the most of any stat there.
    """
    scope_type = _scope_type(server, code, viewer)
    for permission in (perms.PERM_ENTITIES_VIEW, perms.PERM_PLAYERS_VIEW):
        if not viewer.can(permission):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED if not viewer.is_authenticated
                                else status.HTTP_403_FORBIDDEN, f"This needs '{permission}'")
    scope_id = await _scope_id(context, server, scope_type, target_name)

    player_type = server.entity_manager.player_entity_type
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    counts = breakdown.has_counts(scope_type)
    columns = breakdown.stat_columns(player_type, include_hidden, counts)
    if sort in breakdown.COUNTS and not counts:
        # a breakdown kept by event (#776) has no times played, which is what a page asks for first
        sort = _default_sort(player_type, columns) or sort
    if sort in breakdown.COUNTS and counts:
        order_by: int | str = sort
    else:
        definition = player_type.stats.get(sort)
        if definition is None or sort not in {column["stat_key"] for column in columns}:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{sort}' is not a column of this breakdown")
        if definition.is_derived:
            # a derived column is worked out from the totals of the rows on the page (breakdown.derived_values),
            # so there is nothing to ORDER BY: ranking a map's whole player list by one would mean computing it
            # for every player who ever played the map. Its inputs are columns, and they do sort.
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{sort}' is a derived stat: it is computed per {scope_type.code}, not stored, "
                                f"so a ranking cannot be ordered by it")
        order_by = definition.id

    now = utcnow()
    ranked, total = await context.run(context.repository.breakdown_ranking, server.id, scope_type.breakdown_period,
                                      scope_type.id, scope_id, now, order_by, order == "desc", paging.limit,
                                      paging.offset, not _sensitive(viewer))
    ids = [row["player_id"] for row in ranked]
    presence, stats = await context.run(breakdown.read_scope, context.repository, server.id, scope_type.id,
                                        scope_type.breakdown_period, scope_id, ids, now)
    rows = breakdown.describe(player_type, presence, stats, key="player_id", include_hidden=include_hidden)
    items = []
    for position, ranked_row in enumerate(ranked, start=paging.offset + 1):
        totals = rows.get(ranked_row["player_id"], {})
        items.append({
            "position": position,
            "target_name": ranked_row["target_name"],
            "name": ranked_row["current_name"] or ranked_row["target_name"],
            # their picture (their Steam avatar), like every other list of players draws it
            "image": ser.entity_image(ranked_row.get("data"), player_type, ranked_row["target_name"]),
            "online": server.player_manager.is_online(ranked_row["target_name"]),
            "value": totals.get("values", {}).get(sort, 0),
            "periods": totals.get("periods", 0),
            "seconds": totals.get("seconds", 0),
            "last_at": ser.iso(totals.get("last_at")),
            "values": totals.get("values", {}),
        })
    payload = ser.page(items, total, paging.limit, paging.offset)
    payload.update({"entity_type": scope_type.code, "target_name": target_name, "sort": sort, "order": order,
                    "columns": columns, **({"events": True} if scope_type.breakdown_events else {})})
    return payload
