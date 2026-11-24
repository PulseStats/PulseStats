"""
api/web/routes/games.py

The website's entry point: the games and, under each one, its servers — all of it from the daemon's
`game_manager` / `server_manager`, so a page load costs one query (the new players of the last day; the
rest is in memory).

`single_server` on a game is the short_name when that game has exactly one visible server. The UI uses it to skip
the "pick a server" step and show the server itself, which is what a community with one server wants.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import get_context, get_viewer, require, web_repository
from pulsestats.api.web.repository import WebRepository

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
    return {
        "games": games,
        "servers": servers,
        "totals": {
            "games": len(games),
            "servers": len(servers),
            "servers_online": sum(1 for server in servers if server["is_online"]),
            "players_online": sum(server["players_online"] for server in servers),
            # counted here and not from the new-players chart: the tile is part of the overview, and the chart
            # is only fetched when the site enables charts and the viewer may see them
            "new_players_24h": await context.run(
                repository.new_players_count, [server["id"] for server in servers], 24),
            **({"entities_cached": sum(s.entity_manager.cached_entity_count for s in context.servers(True))}
               if operator else {}),
        },
        "daemon": {
            "flush_interval_seconds": context.config.get("PulseStats.FlushIntervalSeconds"),
            "protocol_port": context.config.get("PulseStats.port"),
        } if operator else {},
    }
