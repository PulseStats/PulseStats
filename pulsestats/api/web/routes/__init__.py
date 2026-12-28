"""
api/web/routes/

One module per area of the panel; `ROUTERS` is the list `api/web/API.py` includes, in the order they appear in the
generated OpenAPI docs (/docs).
"""
from __future__ import annotations

from fastapi import APIRouter

from pulsestats.api.web.routes import (
    admin,
    auth,
    badges,
    breakdowns,
    charts,
    definitions,
    entities,
    events,
    formulas,
    games,
    hlstats,
    images,
    packs,
    pauses,
    periods,
    players,
    servers,
    summary,
    users,
    webhooks,
    website,
)

ROUTERS: tuple[APIRouter, ...] = (
    auth.router,
    games.router,
    servers.router,
    formulas.router,
    webhooks.router,
    packs.router,
    definitions.router,
    entities.router,
    badges.router,
    players.router,
    players.search_router,
    breakdowns.router,
    periods.router,
    pauses.router,
    events.router,
    charts.router,
    summary.router,
    admin.router,
    hlstats.router,
    users.router,
    images.router,
    website.router,
)
