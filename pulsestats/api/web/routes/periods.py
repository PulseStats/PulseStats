"""
api/web/routes/periods.py

Periods (a map, an event, a day, a week) and the awards they gave.

The periods that are RUNNING come from `server.period_manager.open` — with their live counters, which are not in
the database yet. Closed periods, their counters and their awards come from the database. A period detail merges
both, so the page looks the same whether the map is still being played or ended last week.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    NAIVE_UTC,
    Paging,
    client_ip,
    get_context,
    get_paging,
    get_server,
    require,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api/servers", tags=["periods"])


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
                                    paging.offset, state == "open", since, until, parent_id, roots)
    items = [ser.period_row(row, getattr(manager.types.get(row["kind"]), "display_name", None)) for row in rows]
    # widest first (a week before a day before a map), which is the order the panel nests them in
    kinds = sorted(manager.types.values(),
                   key=lambda period_type: (period_type.level is None, -(period_type.level or 0), period_type.kind))
    return {
        **ser.page(items, total, paging.limit, paging.offset),
        "open": [] if state == "closed" else [ser.open_period(server, period) for period in manager.open.values()
                                              if kind is None or period.kind == kind],
        "kinds": [{"kind": period_type.kind, "display_name": period_type.display_name,
                   "is_active": period_type.is_active, "level": period_type.level,
                   "is_open": period_type.kind in manager.open} for period_type in kinds],
        "parent_id": parent_id,
    }


@router.get("/{server_ref}/periods/{period_id}")
async def get_period(
    period_id: int,
    stat: str | None = Query(None, description="Only this stat's counters"),
    entity_type: str | None = Query(None, description="Only the counters of entities of this type"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    One period with its counters (what each entity gained while it was open) and its awards. A still-open period's
    counters are read from memory, so the page follows the map that is being played.
    """
    row = await context.run(repository.get_period, period_id)
    if row is None or int(row["server_id"]) != server.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
    manager = server.period_manager
    period_type = manager.types.get(row["kind"])
    payload = ser.period_row(row, getattr(period_type, "display_name", None))

    open_period = next((period for period in manager.open.values() if period.id == period_id), None)
    type_filter = None
    if entity_type is not None:
        type_object = server.entity_manager.get_entity_type(code=entity_type)
        if type_object is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No entity type '{entity_type}' on this server")
        type_filter = type_object.id
    stat_filter: list[int] | None = None
    if stat:
        # every type that has this stat key (kills of players AND of weapons), unless ?entity_type= narrows it
        stat_filter = [definition.id for type_object in server.entity_manager.entity_types.values()
                       if (entity_type is None or type_object.code == entity_type)
                       and (definition := type_object.stats.get(stat)) is not None]
        if not stat_filter:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No stat '{stat}' on this server")

    if open_period is not None:
        payload["counters"] = _live_counters(server, open_period, stat, entity_type)
        payload["is_open"] = True
        payload["players_count"] = len(open_period.players)
        payload["duration_seconds"] = int((utcnow() - open_period.started_at).total_seconds())
        payload["awards"] = []
        # what the awards would be if the period closed right now (compute_awards gives key, entity, rank, value)
        titles = {award.award_key: award.display_name for award in manager.applicable_awards(open_period)}
        pending = []
        for award_key, entity_id, rank, value in manager.compute_awards(open_period):
            type_code, target_name = open_period.meta.get(entity_id, (None, None))
            pending.append({"award_key": award_key, "display_name": titles.get(award_key) or award_key,
                            "entity_id": entity_id, "entity_type": type_code, "rank": rank, "value": value,
                            "target_name": target_name, "name": _live_name(server, type_code, entity_id, target_name)})
        payload["pending_awards"] = pending
    else:
        counters = await context.run(repository.period_stats, period_id, stat_filter, 500, type_filter)
        payload["counters"] = [_counter_row(server, counter) for counter in counters]
        awards = await context.run(repository.period_awards, period_id)
        definitions = {award.award_key: award for award in manager.applicable_awards(_period_stub(row))} \
            if period_type is not None else {}
        payload["awards"] = [ser.award_row({**award, "period_id": period_id}, definitions) for award in awards]
    return payload


def _type_code(server: Any, type_id: Any) -> str | None:
    entity_type = server.entity_manager.entity_types.get(int(type_id)) if type_id is not None else None
    return entity_type.code if entity_type is not None else None


def _stat_key(server: Any, stat_id: Any) -> str | None:
    for entity_type in server.entity_manager.entity_types.values():
        definition = entity_type.get_stat_by_id(int(stat_id))
        if definition is not None:
            return definition.stat_key
    return None


def _counter_row(server: Any, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "entity_id": int(row["entity_id"]),
        "entity_type": _type_code(server, row.get("type_id")),
        "target_name": row.get("target_name"),
        "name": row.get("current_name") or row.get("target_name"),
        "stat_key": _stat_key(server, row["stat_id"]),
        "value": row["value"],
        "start_value": row.get("start_value"),
        "end_value": row.get("end_value"),
    }


def _live_counters(server: Any, period: Any, stat: str | None, entity_type: str | None) -> list[dict[str, Any]]:
    """The counters of an open period, straight from the Period object in memory."""
    items = []
    for (entity_id, stat_id), value in period.counters.items():
        type_code, target_name = period.meta.get(entity_id, (None, None))
        if entity_type is not None and type_code != entity_type:
            continue
        stat_key = _stat_key(server, stat_id)
        if stat is not None and stat_key != stat:
            continue
        before, after = (period.values.get((entity_id, stat_id)) or [None, None])[:2]
        items.append({
            "entity_id": entity_id,
            "entity_type": type_code,
            "target_name": target_name,
            "name": _live_name(server, type_code, entity_id, target_name),
            "stat_key": stat_key,
            "value": value,
            "start_value": before,
            "end_value": after,
        })
    items.sort(key=lambda item: item["value"], reverse=True)
    return items[:500]


def _live_name(server: Any, type_code: str | None, entity_id: int, target_name: str | None) -> str | None:
    """The display name of a cached entity (a player's nickname, not their SteamID), else its target_name."""
    entity_type = server.entity_manager.get_entity_type(code=type_code) if type_code else None
    entity = entity_type.get_entity_by_id(entity_id) if entity_type is not None else None
    return (getattr(entity, "display_name", None) if entity is not None else None) or target_name


def _period_stub(row: dict[str, Any]) -> Any:
    """`applicable_awards` only reads .kind and .scope_target of a period."""
    class _Stub:
        kind = row["kind"]
        scope_target = row.get("scope_target_name")

    return _Stub()


@router.get("/{server_ref}/awards")
async def list_awards(
    award_key: str | None = Query(None),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """Every award given on this server, newest first (the "hall of fame" of the website)."""
    rows, total = await context.run(repository.list_awards, server.id, None, award_key, paging.limit, paging.offset)
    definitions = {definition.award_key: definition
                   for definitions_of_kind in server.period_manager.awards.values()
                   for definition in definitions_of_kind}
    payload = ser.page([ser.award_row(row, definitions) for row in rows], total, paging.limit, paging.offset)
    payload["definitions"] = [
        {
            "award_key": definition.award_key,
            "display_name": definition.display_name,
            "period_kind": definition.period_kind,
            "entity_type": definition.entity_type_code,
            "top_n": definition.top_n,
            "scope_target": definition.scope_target,
        }
        for definitions_of_kind in server.period_manager.awards.values() for definition in definitions_of_kind
    ]
    return payload


@router.get("/{server_ref}/awards/showcase")
async def award_showcase(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Who holds each award right now: one entry per award the server defines, with the podium of the last period
    that gave it.

    This is a different question from `/awards`, which is the log of every award ever given, newest first - a
    page of which one busy award can fill on its own. Here every award gets its own place whether it was given
    an hour ago or never, so the page reads as a trophy wall rather than as a feed.
    """
    podiums = await context.run(repository.latest_award_podiums, server.id)
    counts = await context.run(repository.award_counts, server.id)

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
            items.append(_showcase_entry(server, definition, by_key.get(definition.award_key, []),
                                         counts.get(definition.award_key, 0)))
    # an award whose definition was removed still has winners: they are history, and dropping them would make
    # the wall quietly disagree with the awards page
    for key, rows in by_key.items():
        if key not in seen:
            items.append(_showcase_entry(server, None, rows, counts.get(key, 0), key))
    items.sort(key=lambda entry: (entry["winners"] == [], entry["display_name"].lower()))
    return {"items": items}


def _showcase_entry(server: Any, definition: Any, rows: list[dict[str, Any]], total: int,
                    key: str | None = None) -> dict[str, Any]:
    entity_type = server.entity_manager.get_entity_type(code=getattr(definition, "entity_type_code", None))         if definition is not None else None
    winners = [
        {
            "rank": int(row["rank_position"]),
            "target_name": row.get("target_name"),
            "name": row.get("current_name") or (ser.json_data(row).get("display_name")) or row.get("target_name"),
            "image": ser.entity_image(ser.json_data(row), entity_type) if entity_type is not None else None,
            "value": row["value"],
            "entity_type": _type_code(server, row.get("type_id")),
        }
        for row in sorted(rows, key=lambda entry: int(entry["rank_position"]))
    ]
    last = rows[0] if rows else {}
    return {
        "award_key": getattr(definition, "award_key", key),
        "display_name": getattr(definition, "display_name", None) or key,
        "description": getattr(definition, "description", None),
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
    """
    manager = server.period_manager
    period = manager.open.get(kind)
    if period is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No open '{kind}' period on {server.short_name}")
    closed = await manager.close_period(kind, utcnow(), replaced=replaced)
    await context.audit(viewer, "period.close", f"server:{server.short_name}/{kind}",
                        {"period_id": period.id, "replaced": replaced}, client_ip(request))
    # a failed write is queued and retried on the next tick: the period is closed in memory, not yet in the database
    queued = closed is not None and manager.is_closing(closed)
    return {"success": closed is not None and not queued, "queued_for_retry": queued, "period_id": period.id,
            "kind": kind, "replaced": replaced}
