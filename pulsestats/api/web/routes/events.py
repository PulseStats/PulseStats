"""
api/web/routes/events.py

The raw event log of a server (`pulsestats_events` + its participants): what actually happened, which is how you
check why a stat moved. Append-only and the biggest table of the database, so these routes are always paged and
always ordered by id DESC (newest first), never by a column without an index.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pulsestats.api.web import activity
from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    NAIVE_UTC,
    PERIOD_FILTER,
    Paging,
    get_context,
    get_entity_type,
    get_paging,
    get_server,
    require,
    split_period_filter,
    unseen_types,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes import summary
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


# the words of a search that are looked for one by one
SEARCH_WORDS = 4


def _searched(repository: WebRepository, types: list[int], text: str, hidden: bool) -> list[list[int]]:
    """What a search names, as list_events' `involving`: the one name it is ("ze_mako", "Blue Fox"), else each word's."""
    whole = repository.find_participants(types, text, hidden)
    words = text.split()
    if whole or len(words) < 2:
        return [whole]
    return [repository.find_participants(types, word, hidden) for word in words[:SEARCH_WORDS]]


# how many plays of a map a search looks into, the latest ones
MAX_WINDOWS = 200


async def _period_windows(context: WebContext, repository: WebRepository, server: Any,
                          period: str) -> list[tuple[datetime, datetime | None]]:
    """The spans of time a `period` filter names. A period is kept to the second: one more on each side keeps its events."""
    if period.isdigit():
        row = await context.run(repository.get_period, int(period))
        if row is None or int(row["server_id"]) != server.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
        rows = [row]
    else:
        kind, scope = split_period_filter(server, period)
        rows = sorted(await context.run(repository.scope_periods, server.id, kind, scope),
                      key=lambda one: one["started_at"], reverse=True)[:MAX_WINDOWS]
    second = timedelta(seconds=1)
    return [(row["started_at"] - second, row["ended_at"] + second if row.get("ended_at") is not None else None)
            for row in rows]


async def _add_images(context: WebContext, repository: WebRepository, server: Any, parts: list[dict[str, Any]]) -> None:
    """The picture of every entity named: from memory, else in one query for the page."""
    types = {entity_type.code: entity_type for entity_type in server.entity_manager.entity_types.values()}
    unknown = []
    for part in (part for part in parts if "target_name" in part):
        entity_type = types[part["entity_type"]]
        held = entity_type.get_entity_by_targetname(part["target_name"])
        if held is not None:
            part["image"] = ser.entity_image(held.data, entity_type, part["target_name"])
        else:
            unknown.append((part, entity_type))
    if unknown:
        data = await context.run(repository.entity_data_for, {(kind.id, part["target_name"]) for part, kind in unknown})
        for part, kind in unknown:
            part["image"] = ser.entity_image(data.get((kind.id, part["target_name"])), kind, part["target_name"])


@router.get("/{server_ref}/activity-log")
async def server_activity(
    group: str | None = Query(None, max_length=64, description="Only this group (kills, joins, maps...)"),
    since: Annotated[datetime | None, NAIVE_UTC, Query(description="Only what happened at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC, Query(description="Only what happened at or before this moment")] = None,
    q: str | None = Query(None, max_length=128, description="Only what somebody or something of this name took part in: a "
                                                            "player (their name or SteamID), a map, a weapon, a boss. "
                                                            "Several words that are no one name must all have taken part"),
    by: str | None = Query(None, max_length=128, description="Only what this player did (the killer, the nominator)"),
    to: str | None = Query(None, max_length=128, description="Only what was done to this player (killed, infected)"),
    event: str | None = Query(None, max_length=64, description="Only this event (player_death, boss_dead...)"),
    notify: bool = Query(False, description="Only the events the overview page notifies of (the pack's activity_notify)"),
    period: str | None = Query(None, max_length=200, pattern=PERIOD_FILTER,
                               description="Only what happened during this period: its id (one round, one day), or "
                                           "<kind>:<scope> for every period of a kind about one thing (map:ze_mako)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    What happened on the server, newest first, as sentences (api/web/activity.py): who joined and left, who killed
    whom, the maps, the nominations. Each item has its `parts`: a text, or an entity to link to. `groups` are the
    filters there are, in the game pack's order, and `group_tabs` their names and icons. A player who hid their profile is not named, except to staff; what was played while the stats
    were paused is not in the log, so it is not here either.
    """
    told = activity.sentences(server)
    wanted = {name for name, (one, _sentence) in told.items()
              if (group is None or one == group) and (event is None or name == event)}
    popping = activity.notified(server) & told.keys()
    if notify:
        wanted &= popping
    ids = [one.id for one in server.event_manager.events.values() if one.event_name in wanted]
    unseen = {entity_type.code for entity_type in unseen_types(server, viewer)}
    sensitive = viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    periods = viewer.can(perms.PERM_PERIODS_VIEW)
    involving: list[tuple[list[int], tuple[str, ...]]] = []
    types = sorted({role.entity_type.id for one in server.event_manager.events.values() if one.event_name in wanted
                    for role in one.roles.values() if role.entity_type.code not in unseen})
    for text, roles in ((q, ()), (by, activity.DOER_ROLES), (to, activity.TARGET_ROLES)):
        if text and text.strip():
            found = await context.run(_searched, repository, types, text.strip(), sensitive)
            involving += [(one, roles) for one in found]
    windows = None
    if period is not None:
        if not periods:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs {perms.PERM_PERIODS_VIEW}")
        windows = await _period_windows(context, repository, server, period)
    rows, total = await context.run(repository.list_events, server.id, None, None, paging.limit, paging.offset,
                                    since, until, ids, involving, windows)
    items = []
    banners = activity.banners_of(server)
    for row in rows:
        logged = server.event_manager.events.get(int(row.get("event_type_id") or 0))
        if logged is None or logged.event_name not in told:
            continue
        one, sentence = told[logged.event_name]
        parts = activity.tell(server, row, sentence, unseen, sensitive)
        if parts is not None:
            items.append({"id": int(row["id"]), "event": logged.event_name, "group": one, "at": ser.iso(row["occurred_at"]),
                          "banner": logged.event_name in banners,
                          "parts": parts, "more": activity.has_more(server, row, unseen, sensitive, periods)})
    await _add_images(context, repository, server, [part for item in items for part in item["parts"]])
    payload = ser.page(items, total, paging.limit, paging.offset)
    # the filters, in the pack's order, with their names and pictures (activity_groups)
    payload["group_tabs"] = activity.groups_of(server, told)
    # whether the overview has anything to notify of: without, it offers no switch
    payload["notifies"] = bool(popping)
    payload["groups"] = [tab["group"] for tab in payload["group_tabs"]]
    # what the search can be narrowed to, by group
    payload["events"] = sorted(({"event": one.event_name, "display_name": one.event_displayname,
                                 "group": told[one.event_name][0]} for one in server.event_manager.events.values()
                                if one.event_name in told), key=lambda one: (one["group"], one["display_name"]))
    # rows read, not told: a page of events nobody is told about is not the last page
    payload["has_more"] = len(rows) >= paging.limit
    return payload


@router.get("/{server_ref}/activity-log/{event_id}")
async def activity_details(
    event_id: int,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What "View more" opens under one line of the Activity tab: its `facts` (label, parts), its `list` (a line of parts
    for every event logged with it, a boss fight's hitters) and, when it began or ended a period - a map, a round - that
    `period`: how long, how many players, the server's `numbers` and the `top` players by their main stat in it.
    """
    told = activity.sentences(server)
    row = await context.run(repository.get_event, server.id, event_id)
    event = server.event_manager.events.get(int(row["event_type_id"])) if row else None
    unseen = {entity_type.code for entity_type in unseen_types(server, viewer)}
    sensitive = viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    # what the list does not tell has no details either
    if row is None or event is None or event.event_name not in told \
            or activity.tell(server, row, told[event.event_name][1], unseen, sensitive) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such activity on this server")

    facts = activity.facts(server, row, unseen, sensitive)
    lines = []
    listed = activity.list_of(server, event.event_name)
    if listed is not None:
        other, sentence = listed
        near = timedelta(seconds=activity.LIST_SECONDS)
        rows, _total = await context.run(repository.list_events, server.id, other.id, None, 200, 0,
                                         row["occurred_at"] - near, row["occurred_at"] + near)
        own = {key: found["entity_id"] for key, found in row["participants"].items()}
        for one in reversed(rows):                                # as they were logged
            if all(one["participants"].get(key, {}).get("entity_id", entity) == entity for key, entity in own.items()):
                parts = activity.tell(server, one, sentence, unseen, sensitive)
                if parts is not None:
                    lines.append(parts)

    period = None
    if viewer.can(perms.PERM_PERIODS_VIEW):
        for ptype, closed in sorted(activity.periods_of(server, event.event_name), key=lambda one: not one[1]):
            period_id = await context.run(repository.period_at, server.id, ptype.kind, row["occurred_at"], closed)
            if period_id is not None:
                period = await summary.period_digest(context, repository, server, viewer, period_id)
                break
    top = [one["player"] for one in (period or {}).get("top", [])]
    await _add_images(context, repository, server, [*(part for fact in facts for part in fact["parts"]),
                                                    *(part for line in lines for part in line), *top])
    return {"id": event_id, "facts": facts, "list": lines, "period": period}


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
