"""
api/web/routes/games.py

The website's entry point: the games and, under each one, its servers — all of it from the daemon's
`game_manager` / `server_manager`, so a page load costs no query but the overview's totals (the last day's
play, cached for 30 seconds); the rest is in memory.

`single_server` on a game is the short_name when that game has exactly one visible server. The UI uses it to skip
the "pick a server" step and show the server itself, which is what a community with one server wants.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import get_context, get_viewer, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.period.PeriodManager import wholes

router = APIRouter(prefix="/api", tags=["games"])


@router.get("/games")
async def list_games(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_GAMES_VIEW)),
) -> dict:
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    games = [ser.game(game, include_hidden) for game in context.games(include_hidden)]
    # a game whose only servers are hidden is itself empty for this viewer: not worth a card
    games = [game for game in games if game["servers_count"] or include_hidden]
    return {
        "items": games,
        "single_game": games[0]["short_name"] if len(games) == 1 else None,
        "players_online": sum(game["players_online"] for game in games),
        "servers_online": sum(game["servers_online"] for game in games),
    }


@router.get("/games/{game_ref}")
async def get_game(
    game_ref: str,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_GAMES_VIEW)),
) -> dict:
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    game = context.find_game(game_ref)
    if game is None or (game.hidden and not include_hidden):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{game_ref}'")
    return ser.game(game, include_hidden)


async def _highlights(context: WebContext, repository: WebRepository, servers: list[Any],
                      include_hidden: bool) -> list[dict[str, Any]]:
    """
    The stats a pack puts on the dashboard (#341), added up over every server for the last 24 hours: the player
    type's `data.dashboard`, a list of stat keys (`["kills", "headshots"]`). What was gained is read from one
    period kind per server - its narrowest, so a map inside a day is not counted twice, and not a round, which is a part
    of the map (`is_part`) - over the periods that
    were open during the last day. A server whose pack names none, or that has no period, adds nothing.
    """
    found: dict[str, dict[str, Any]] = {}
    for server in servers:
        player_type = server.entity_manager.player_entity_type
        keys = player_type.data.get("dashboard") if isinstance(player_type.data, dict) else None
        if not isinstance(keys, list) or not keys:
            continue
        kinds = [period_type for period_type in server.period_manager.types.values()
                 if period_type.is_active]
        if not kinds:
            continue
        kind = min(wholes(kinds), key=lambda period_type: (period_type.level is None, period_type.level or 0)).kind
        definitions = [player_type.stats[key] for key in keys
                       if isinstance(key, str) and key in player_type.stats and not player_type.stats[key].is_derived
                       and (include_hidden or not player_type.stats[key].is_hidden)]
        if not definitions:
            continue
        totals = await context.run(repository.stat_changes_since, server.id, kind,
                                   [definition.id for definition in definitions], 24)
        for definition in definitions:
            entry = found.setdefault(definition.stat_key, {"stat_key": definition.stat_key,
                                                           "display_name": definition.display_name,
                                                           "type": definition.stat_type.value, "value": 0})
            entry["value"] += totals.get(definition.id, 0)
    for entry in found.values():
        if float(entry["value"]).is_integer():
            entry["value"] = int(entry["value"])
    return list(found.values())


async def _stored_totals(context: WebContext, repository: WebRepository, server_ids: list[int],
                         include_hidden: bool) -> dict[str, Any]:
    """The overview's totals that are queries, not memory: what /api/overview caches."""
    activity = await context.run(repository.activity_since, server_ids, 24)
    return {
        # counted here and not from the new-players chart: the tile is part of the overview, and the chart
        # is only fetched when the site enables charts and the viewer may see them
        "new_players_24h": await context.run(repository.new_players_count, server_ids, 24),
        # what the servers have been doing (#341): everybody they track, and the last day's play
        "players_tracked": await context.run(repository.players_tracked, server_ids),
        "sessions_24h": activity["sessions"],
        "active_players_24h": activity["players"],
        "playtime_24h": activity["playtime"],
        "highlights_24h": await _highlights(context, repository, context.servers(include_hidden), include_hidden),
    }


@router.get("/overview")
async def overview(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The dashboard payload: every game with its servers, plus - for an operator - what the daemon itself is
    doing. Deliberately one request, so the landing page does not fan out into a dozen calls.

    How big the entity cache is and which port the game servers talk to are facts about the daemon, not stats:
    they answered nothing a visitor came to the site for, and the second is infrastructure nobody outside the
    team needs to be told. Both now need `settings.view`, the permission the other operator information is
    behind, and the landing page simply has one tile fewer for everybody else (#224).
    """
    if not viewer.can(perms.PERM_GAMES_VIEW) and not viewer.can(perms.PERM_SERVERS_VIEW):
        return {"games": [], "servers": [], "totals": {}}
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    operator = viewer.can(perms.PERM_SETTINGS_VIEW)
    games = [ser.game(game, include_hidden, with_servers=False) for game in context.games(include_hidden)]
    servers = [ser.server_summary(server) for server in context.servers(include_hidden)]
    server_ids = [server["id"] for server in servers]
    # Every open dashboard polls this, signed in or not: what the database has to say is read at most every
    # 30 seconds per set of servers (and hidden stats or not), in the background once there is a value to answer
    # with, and the live counts above stay live.
    stored = await context.refreshed_async(("overview_totals", tuple(server_ids), include_hidden), 30.0,
                                           lambda: _stored_totals(context, repository, server_ids, include_hidden))
    return {
        "games": games,
        "servers": servers,
        "totals": {
            "games": len(games),
            "servers": len(servers),
            "servers_online": sum(1 for server in servers if server["is_online"]),
            "players_online": sum(server["players_online"] for server in servers),
            **stored,
            **({"entities_cached": sum(s.entity_manager.cached_entity_count for s in context.servers(True))}
               if operator else {}),
        },
        "daemon": {
            "flush_interval_seconds": context.config.get("PulseStats.FlushIntervalSeconds"),
            "protocol_port": context.config.get("PulseStats.port"),
        } if operator else {},
    }
