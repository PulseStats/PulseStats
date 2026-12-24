"""
api/web/routes/events.py

The raw event log of a server (`pulsestats_events` + its participants): what actually happened, which is how you
check why a stat moved. Append-only and the biggest table of the database, so these routes are always paged and
always ordered by id DESC (newest first), never by a column without an index.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pulsestats.api.web import activity
from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    NAIVE_UTC,
    Paging,
    get_context,
    get_entity_type,
    get_paging,
    get_server,
    require,
    unseen_types,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.Constants import SERVER_ENTITY_TYPE

router = APIRouter(prefix="/api/servers", tags=["events"])


def server_role_event_ids(server: Any) -> list[int]:
    """The event types with a role of type 'server': the events the server's own entity takes part in."""
    return [event.id for event in server.event_manager.events.values()
            if any(role.entity_type.code == SERVER_ENTITY_TYPE for role in event.roles.values())]


def with_server_roles(server: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Put the server-typed roles back into a page of logged events (#265).

    A role of type 'server' is always the server the event happened on, which the event row already holds, so
    the daemon no longer writes a participant row for it (EventManager.process_event). The log reads the same as
    before: `srv` is filled in from the server's entity, the way an older row still has it stored.
    """
    entity = server.entity
    if entity is None:
        return rows
    for row in rows:
        event = server.event_manager.events.get(int(row.get("event_type_id") or 0))
        if event is None:
            continue
        for key, role in event.roles.items():
            if role.entity_type.code == SERVER_ENTITY_TYPE:
                participants = row.setdefault("participants", {}) or {}
                participants.setdefault(key, {"entity_id": int(entity.id), "target_name": entity.target_name,
                                              "name": entity.target_name})
                row["participants"] = participants
    return rows


def without_unseen_types(server: Any, rows: list[dict[str, Any]], viewer: Viewer) -> list[dict[str, Any]]:
    """
    A page of logged events without the roles whose entity type the viewer may not see: the participant, and the
    field of the payload that named it. The event itself stays, as do its other fields.
    """
    unseen = {entity_type.id for entity_type in unseen_types(server, viewer)}
    for row in rows if unseen else []:
        event = server.event_manager.events.get(int(row.get("event_type_id") or 0))
        hidden = {key for key, role in event.roles.items() if role.entity_type.id in unseen} if event else set()
        for column in ("participants", "event_data") if hidden else ():
            row[column] = {key: value for key, value in (row.get(column) or {}).items() if key not in hidden}
    return rows


@router.get("/{server_ref}/activity-log")
async def server_activity(
    group: str | None = Query(None, max_length=64, description="Only this group (kills, joins, maps...)"),
    since: Annotated[datetime | None, NAIVE_UTC, Query(description="Only what happened at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC, Query(description="Only what happened at or before this moment")] = None,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    What happened on the server, newest first, as sentences (api/web/activity.py): who joined and left, who killed
    whom, the maps, the nominations. Each item has its `parts`: a text, or an entity to link to. `groups` are the
    filters there are. A player who hid their profile is not named, except to staff; what was played while the stats
    were paused is not in the log, so it is not here either.
    """
    told = activity.sentences(server)
    wanted = {name for name, (one, _sentence) in told.items() if group is None or one == group}
    ids = [event.id for event in server.event_manager.events.values() if event.event_name in wanted]
    rows, total = await context.run(repository.list_events, server.id, None, None, paging.limit, paging.offset,
                                    since, until, ids)
    unseen = {entity_type.code for entity_type in unseen_types(server, viewer)}
    items = []
    for row in rows:
        event = server.event_manager.events.get(int(row.get("event_type_id") or 0))
        if event is None or event.event_name not in told:
            continue
        one, sentence = told[event.event_name]
        parts = activity.tell(server, row, sentence, unseen, viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE))
        if parts is not None:
            items.append({"id": int(row["id"]), "event": event.event_name, "group": one, "at": ser.iso(row["occurred_at"]),
                          "parts": parts})
    payload = ser.page(items, total, paging.limit, paging.offset)
    payload["groups"] = sorted({one for one, _sentence in told.values()})
    # rows read, not told: a page of events nobody is told about is not the last page
    payload["has_more"] = len(rows) >= paging.limit
    return payload


@router.get("/{server_ref}/events")
async def list_events(
    event: str | None = Query(None, description="Only this event name (player_death, round_end...)"),
    target_name: str | None = Query(None, description="Only events this entity took part in"),
    entity_type: str | None = Query(None, description="The type of `target_name` (default: player)"),
    since: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only events that happened at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only events that happened at or before this moment")] = None,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_EVENTS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    event_type_id = None
    if event:
        event_object = server.event_manager.get_event_by_name(event)
        if event_object is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no event '{event}'")
        event_type_id = event_object.id

    entity_id = None
    event_type_ids = None
    if target_name:
        code = entity_type or "player"
        type_object = get_entity_type(server, code, viewer)
        row = await context.run(repository.get_entity_row, type_object.id, target_name)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
        entity_id = int(row["id"])
        if code == SERVER_ENTITY_TYPE:
            # the server's own entity has no participant rows any more (#265): what it took part in is every
            # event of a type with a server role, which is what those rows used to say
            entity_id, event_type_ids = None, server_role_event_ids(server)

    rows, total = await context.run(repository.list_events, server.id, event_type_id, entity_id,
                                    paging.limit, paging.offset, since, until, event_type_ids)
    with_server_roles(server, rows)
    without_unseen_types(server, rows, viewer)
    payload = ser.page([ser.event_row(row) for row in rows], total, paging.limit, paging.offset)
    payload["event_names"] = sorted(e.event_name for e in server.event_manager.events.values())
    # The types that keep no row (`dont_save`, #253): they are in the filter because they are events of this
    # server, and the filter says so - picking one and getting nothing back is otherwise read as a broken page.
    payload["unlogged_event_names"] = sorted(e.event_name for e in server.event_manager.events.values() if e.dont_save)
    payload["buffered"] = len(server.event_buffer)       # events not written yet (the next flush takes them)
    return payload
