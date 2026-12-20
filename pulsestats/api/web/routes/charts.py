"""
api/web/routes/charts.py

The series the website draws: how busy a server is, how many people are finding it, and how far a player has
come.

Everything here is derived from rows the daemon already writes - there is no history table and this adds none:

* **Players per period.** `pulsestats_period_players` is who played in a period, so counting it per period of a
  kind is the server's attendance, one point per map, day, week or month - whatever period types the server's
  pack defines. The kinds themselves come from memory (`server.period_manager.types`), so the panel offers the
  ones that actually exist instead of a hardcoded list.
* **New players per hour.** `pulsestats_players.first_joined` is the moment somebody played here for the first
  time, which is exactly "new players in the last 24 hours" without a counter anywhere.
* **A stat over time.** `pulsestats_period_stats` keeps, per period, what a stat gained (`value`) and what it
  stood at when the period closed (`end_value`), so the same rows draw either curve.

Empty buckets are filled in here, not in the browser: a chart that simply skips the hours nobody joined would
draw a flat line over them and say something untrue.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import listings, serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    get_context,
    get_entity_type,
    get_server,
    get_viewer,
    web_repository,
)
from pulsestats.api.web.repository import PERIOD_PLAYER_MODES, WebRepository
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api", tags=["charts"])

# How many points a chart asks for by default, and the most it may ask for: past a few dozen points a line of
# map sessions is a solid block of ink, not a trend.
DEFAULT_POINTS = 30
MAX_POINTS = 200


def _require_activity(viewer: Viewer) -> None:
    """The charts are the public side of a server: whoever may see the server or its players may see them."""
    if not viewer.can(perms.PERM_PLAYERS_VIEW) and not viewer.can(perms.PERM_SERVERS_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot see this server's activity")


# the kinds a chart can be drawn over, finest first: the same list the award wall groups by (ser.period_kinds)
period_kinds = ser.period_kinds


def resolve_kind(server: Any, kind: str | None) -> str:
    kinds = period_kinds(server)
    if kind:
        if not any(entry["kind"] == kind for entry in kinds):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no '{kind}' period")
        return kind
    if not kinds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] defines no periods to chart")
    return kinds[0]["kind"]


def period_label(row: dict[str, Any], kind: str) -> str:
    """What a point is called: the map a map period was played on, and the moment it started otherwise."""
    scope = row.get("scope_target_name")
    if scope:
        return str(scope)
    started = row.get("started_at")
    if isinstance(started, datetime):
        return started.strftime("%Y-%m-%d" if kind == "day" else "%Y-%m-%d %H:%M")
    return str(started or kind)


def players_points(rows: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [
        {
            "period_id": int(row["id"]),
            "label": period_label(row, kind),
            "started_at": ser.iso(row.get("started_at")),
            "ended_at": ser.iso(row.get("ended_at")),
            "is_open": row.get("ended_at") is None,
            "players": int(row.get("players") or 0),
            "duration_seconds": (row.get("data") or {}).get("duration_seconds"),
        }
        for row in rows
    ]


def hour_key(value: Any) -> str | None:
    """
    "YYYY-MM-DDTHH:00:00" for an hour bucket, whatever type the driver handed it back as (#260).

    The query answers a DATETIME, but a string (" " or "T" between the date and the time) and bytes are read too:
    a bucket nobody can match is a bar that silently reads 0.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:00:00")
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("ascii", "replace")
    text = str(value).strip()
    if len(text) < 13:
        return None
    return f"{text[:10]}T{text[11:13]}:00:00"


def hourly_points(rows: list[dict[str, Any]], hours: int, now: datetime | None = None) -> list[dict[str, Any]]:
    """
    One point per hour over the window, oldest first, with the hours nobody joined present as zeroes.

    The buckets are the ones MySQL grouped by, so the gap filling only has to walk the same hours and look each
    one up. A bucket may come back as a datetime, a string or bytes: hour_key reads them all the same way.
    """
    counts: dict[str, int] = {}
    for row in rows:
        key = hour_key(row.get("hour"))
        if key is not None:
            counts[key] = counts.get(key, 0) + int(row.get("players") or 0)
    current = (now or utcnow()).replace(minute=0, second=0, microsecond=0)
    points = []
    for step in range(hours - 1, -1, -1):
        moment = current - timedelta(hours=step)
        points.append({"hour": ser.iso(moment), "players": counts.get(moment.strftime("%Y-%m-%dT%H:00:00"), 0)})
    return points


def daily_points(rows: list[dict[str, Any]], days: int, now: datetime | None = None) -> list[dict[str, Any]]:
    """One point per UTC day over the last `days` days, oldest first, from the hour buckets (#298)."""
    counts: dict[str, int] = {}
    for row in rows:
        key = hour_key(row.get("hour"))
        if key is not None:
            counts[key[:10]] = counts.get(key[:10], 0) + int(row.get("players") or 0)
    today = (now or utcnow()).replace(hour=0, minute=0, second=0, microsecond=0)
    points = []
    for step in range(days - 1, -1, -1):
        day = today - timedelta(days=step)
        points.append({"hour": ser.iso(day), "players": counts.get(day.strftime("%Y-%m-%d"), 0)})
    return points


# ======================================================================================
# One server
# ======================================================================================
@router.get("/servers/{server_ref}/charts/players")
async def players_per_period(
    kind: str | None = Query(None, description="Period kind to chart; defaults to the finest one (usually maps)"),
    limit: int = Query(DEFAULT_POINTS, ge=2, le=MAX_POINTS, description="How many periods to draw"),
    mode: str = Query("all", pattern=f"^({'|'.join(PERIOD_PLAYER_MODES)})$",
                      description="Which players a point counts: everyone who played in the period (all), the ones "
                                  "on the server when it started (start) or when it ended (end)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    How many players played in each of the last `limit` periods of a kind - the server's attendance graph.

    `mode` (#774): `all` (the default) counts everyone who played in the period, however briefly; `start` only
    the players on the server when it started (de_dust2 began with 60 players), and `end` the ones still on it
    when it ended - the current one: right now.
    """
    _require_activity(viewer)
    chosen = resolve_kind(server, kind)
    rows = await context.run(repository.period_player_counts, server.id, chosen, limit, mode)
    return {
        "server": {"short_name": server.short_name, "name": server.name},
        "kind": chosen,
        "mode": mode,
        "kinds": period_kinds(server),
        "points": players_points(rows, chosen),
    }


@router.get("/servers/{server_ref}/charts/new-players")
async def new_players(
    hours: int = Query(24, ge=1, le=24 * 30, description="How far back to count, in hours"),
    days: int | None = Query(None, ge=1, le=92,
                             description="Per day over the last N days instead (#298): up to 3 months"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Players who joined this server for the first time, per hour over the last `hours` (24 by default)."""
    _require_activity(viewer)
    if days is not None:
        # the hours of today count too, so the window reaches back to the start of the first day
        window = (days - 1) * 24 + utcnow().hour + 1
        rows = await context.run(repository.new_players_per_hour, server.id, window)
        points = daily_points(rows, days)
        hours = window
    else:
        rows = await context.run(repository.new_players_per_hour, server.id, hours)
        points = hourly_points(rows, hours)
    return {
        "server": {"short_name": server.short_name, "name": server.name},
        "hours": hours,
        "days": days,
        "total": sum(point["players"] for point in points),
        "points": points,
    }


@router.get("/servers/{server_ref}/charts/entities/{code}/{target_name}")
async def entity_history(
    code: str,
    target_name: str,
    stat: str | None = Query(None, description="Stat to chart; defaults to the stats chosen as the page's tiles "
                                                 "(data.overview_tiles), or the type's main stats"),
    kind: str | None = Query(None, description="Period kind to chart over; defaults to the finest one"),
    limit: int = Query(DEFAULT_POINTS, ge=2, le=MAX_POINTS, description="How many periods to draw"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    One entity's main stats over the last periods of a kind: `gained` is what the stat moved during a period and
    `total` is what it stood at when that period closed, so the same answer draws "what they did that map" and
    "how far they have come".

    Derived stats are not here: nothing increments a formula, so no period ever recorded a change to one.
    """
    entity_type = get_entity_type(server, code, viewer)
    permission = perms.PERM_PLAYERS_VIEW if entity_type.is_player else perms.PERM_ENTITIES_VIEW
    if not viewer.can(permission):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({viewer.role_name}) is missing '{permission}'")
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)

    row = await context.run(repository.get_entity_row, entity_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")
    if entity_type.is_player and not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE):
        profile = await context.run(repository.get_player, int(row["id"]))
        if profile and profile.get("hide_profile"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {code} '{target_name}' on {server.short_name}")

    # a group counts nothing of its own: its charts are its members' main stats, gained together (#385)
    group = await listings.group_members(context, repository, server, entity_type, row["target_name"])
    stats_type = group[0] if group is not None else entity_type
    subject: int | list[int] = group[1] if group is not None else int(row["id"])

    if stat:
        definition = stats_type.stats.get(stat)
        if definition is None or (definition.is_hidden and not include_hidden):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{stat}' is not a stat of '{code}'")
        definitions = [definition]
    else:
        definitions = ser.overview_chart_definitions(entity_type, stats_type, server, include_hidden)
    definitions = [definition for definition in definitions if not definition.is_derived]
    if not definitions:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{code}' has no stored stat to chart (a derived stat has no history of its own)")

    by_id = {definition.id: definition for definition in definitions}
    # Which kind to draw is not a property of the server, it is a property of this entity. A server defining
    # maps, days and weeks says nothing about which of them ever counted THIS player: picking the finest kind
    # and hoping drew three empty charts for everybody whose history happens to sit under another one. So the
    # kinds this entity actually has rows under are read first, and the caller's choice is honoured only when
    # it is one of them.
    available = await context.run(repository.entity_history_kinds, subject, list(by_id), server_id=server.id)
    order = [entry["kind"] for entry in period_kinds(server)]
    with_rows = [name for name in order if available.get(name)] +                 [name for name in available if name not in order]
    if kind:
        chosen = resolve_kind(server, kind)
    else:
        chosen = with_rows[0] if with_rows else resolve_kind(server, None)

    rows = await context.run(repository.entity_stat_history, subject, list(by_id), chosen, limit, server_id=server.id)

    series: dict[int, list[dict[str, Any]]] = {stat_id: [] for stat_id in by_id}
    for entry in rows:
        stat_id = int(entry["stat_id"])
        if stat_id not in series:
            continue
        total = entry.get("end_value")
        series[stat_id].append({
            "period_id": int(entry["period_id"]),
            "label": period_label(entry, chosen),
            "started_at": ser.iso(entry.get("started_at")),
            "ended_at": ser.iso(entry.get("ended_at")),
            "gained": float(entry.get("value") or 0.0),
            "total": total if isinstance(total, (int, float)) and not isinstance(total, bool) else None,
        })
    return {
        "entity": {"type": entity_type.code, "target_name": row["target_name"]},
        "kind": chosen,
        # every kind the server defines, each saying whether this entity has anything under it: the panel offers
        # the ones that would draw something and says so about the ones that would not
        "kinds": [{**entry, "rows": available.get(entry["kind"], 0)} for entry in period_kinds(server)],
        "available_kinds": with_rows,
        "series": [
            {
                "stat_key": by_id[stat_id].stat_key,
                "display_name": by_id[stat_id].display_name,
                "type": by_id[stat_id].stat_type.value,
                "is_main": by_id[stat_id].is_main,
                "points": points[-limit:],
            }
            for stat_id, points in series.items()
        ],
    }


# ======================================================================================
# Every server at once (the dashboard)
# ======================================================================================
@router.get("/overview/charts")
async def overview_charts(
    kind: str | None = Query(None, description="Period kind to chart; per server, the finest one by default"),
    limit: int = Query(20, ge=2, le=MAX_POINTS, description="How many periods per server"),
    hours: int = Query(24, ge=1, le=24 * 30, description="The window of the new-players series"),
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The dashboard's graphs, one request for every server: attendance per period, and new players per hour.

    A server whose pack defines no periods still answers - with an empty `points` and its new players - so the
    dashboard can draw the one series it does have instead of leaving a hole where that server should be.
    """
    if not viewer.can(perms.PERM_SERVERS_VIEW) and not viewer.can(perms.PERM_PLAYERS_VIEW):
        return {"servers": [], "kind": kind, "hours": hours}
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    servers = []
    for server in context.servers(include_hidden):
        kinds = period_kinds(server)
        chosen = kind if kind and any(entry["kind"] == kind for entry in kinds) else (
            kinds[0]["kind"] if kinds else None)
        points = (players_points(await context.run(repository.period_player_counts, server.id, chosen, limit),
                                 chosen) if chosen else [])
        new_points = hourly_points(await context.run(repository.new_players_per_hour, server.id, hours), hours)
        servers.append({
            "short_name": server.short_name,
            "name": server.name,
            "is_online": server.is_online,
            "players_online": server.current_players_count if server.is_online else 0,
            "thumbnail": server.thumbnail,
            "image": server.image,
            "kind": chosen,
            "kinds": kinds,
            "points": points,
            "new_players": {"hours": hours, "total": sum(point["players"] for point in new_points),
                            "points": new_points},
        })
    return {"servers": servers, "kind": kind, "hours": hours}
