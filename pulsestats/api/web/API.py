"""
api/web/API.py

The website's HTTP API: one FastAPI app served by uvicorn inside the daemon's own event loop, so every route can
read the live managers (`handler.game_manager`, `handler.server_manager`, ...) instead of polling the database.

`PulseStatsHandler.start()` calls `start_api(handler)`, which returns the asyncio task of the server (or None when
`WebAPI.Enabled` is false); `shutdown()` cancels it like the other background tasks.

Layout of the package:

    permissions.py    the permission catalog and the built-in roles
    security.py       password hashing, session tokens, the login throttle
    repository.py     WebRepository: every SQL statement of the panel
    context.py        WebContext (the daemon + the panel's SQL) and Viewer (who is asking)
    dependencies.py   the FastAPI dependencies (context, viewer, require(permission), server, paging)
    serializers.py    daemon objects -> JSON
    schemas.py        the request bodies
    routes/           one module per area

Interactive documentation of every route is at /docs (OpenAPI at /openapi.json).
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, TYPE_CHECKING

import fastapi
import uvicorn
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from pulsestats.api.web.context import ADMIN_PASSWORD_ENV, WebContext
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes import ROUTERS

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler

logger = logging.getLogger("pulsestats.webapi")

DEFAULT_CONFIG: dict[str, Any] = {
    "Enabled": True,
    "host": "127.0.0.1",
    "port": 5000,
    "RootPath": "",
    "CORSOrigins": ["http://localhost:5173"],
}

DESCRIPTION = """
The API of the PulseStats website and panel.

* Live data (games, servers, who is online, open periods, definitions) comes from the running daemon.
* History (players, leaderboards, sessions, closed periods, awards, events) comes from the database.
* Every route checks one permission of the signed-in user's role. Visitors who are not signed in get the role
  named by the `WebAPI.AnonymousRole` setting, which is how the public stats pages work.

Sign in with `POST /api/auth/login`; the session cookie is set for the browser and the same token works as
`Authorization: Bearer <token>` for scripts. `GET /api/auth/me` says what the current viewer may do.
""".strip()


def create_app(handler: PulseStatsHandler | None = None, admin_password: str | None = None) -> fastapi.FastAPI:
    """
    Build the app. `handler` is the running daemon; the tests build an app around a daemon that uses
    MemoryRepository, which is why this is a factory and not a module-level `app`.
    """
    context: WebContext | None = None
    if handler is not None:
        web_repository = WebRepository(handler.database_handler) if handler.database_handler is not None else None
        context = WebContext(handler, web_repository)

    @asynccontextmanager
    async def lifespan(app: fastapi.FastAPI) -> AsyncIterator[None]:
        # app.state.context, not the local one: the tests replace it with a context built on their memory
        # repository before the app starts, and the bootstrap has to use that one.
        running: WebContext | None = getattr(app.state, "context", None)
        if running is not None:
            try:
                await running.bootstrap(admin_password or os.environ.get(ADMIN_PASSWORD_ENV) or None)
            except Exception:
                logger.exception("The panel could not be bootstrapped (roles/administrator)")
        yield

    settings = dict((handler.config.get("WebAPI") if handler is not None else None) or DEFAULT_CONFIG)
    app = fastapi.FastAPI(
        title="PulseStats Web API",
        description=DESCRIPTION,
        version="1",
        root_path=str(settings.get("RootPath", "") or ""),
        lifespan=lifespan,
    )
    app.state.context = context

    origins = list(settings.get("CORSOrigins") or [])
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            # cookies are only sent when the origin is named explicitly; "*" would make the browser refuse them
            allow_credentials="*" not in origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    for router in ROUTERS:
        app.include_router(router)

    @app.exception_handler(ValueError)
    async def value_error_handler(_request: fastapi.Request, error: ValueError) -> JSONResponse:
        """A ValueError from the daemon (an invalid stat value, an unknown entity type) is the caller's mistake."""
        return JSONResponse(status_code=400, content={"detail": str(error)})

    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        return {"name": "PulseStats Web API", "docs": "/docs", "health": "/api/health"}

    return app


def start_api(handler: PulseStatsHandler) -> asyncio.Task | None:
    """
    Start the web API in the daemon's event loop and return its task (None when it is disabled). Uvicorn is
    configured without its own signal handlers: the daemon owns Ctrl+C / SIGTERM and cancels this task itself.
    """
    if handler is None:
        return None
    settings = dict(handler.config.get("WebAPI") or DEFAULT_CONFIG)
    if not settings.get("Enabled", True):
        logger.info("Web API is disabled (WebAPI.Enabled)")
        return None

    app = create_app(handler)
    host = str(settings.get("host", DEFAULT_CONFIG["host"]))
    port = int(settings.get("port", DEFAULT_CONFIG["port"]))
    config = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        log_config=None,            # keep the daemon's logging setup (core/Config.py's Logging settings)
        access_log=False,
        proxy_headers=True,         # X-Forwarded-For, so a login is throttled per real client IP
        forwarded_allow_ips="*",
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None       # type: ignore[method-assign]

    async def serve() -> None:
        """
        Cancelling this task is how the daemon stops the API (PulseStatsHandler.shutdown). Uvicorn wants to be
        asked (`should_exit`) rather than cancelled mid-request, so the cancellation is translated into that and
        the real serve task gets a few seconds to finish: otherwise every shutdown logs a cancelled lifespan.
        """
        logger.info("Web API listening on http://%s:%d (docs at /docs)", host, port)
        serving = asyncio.create_task(server.serve(), name="webapi-uvicorn")
        try:
            await asyncio.shield(serving)
        except asyncio.CancelledError:
            server.should_exit = True
            try:
                await asyncio.wait_for(asyncio.shield(serving), _SHUTDOWN_TIMEOUT_SECONDS)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                serving.cancel()
            except Exception:
                logger.exception("The web API did not shut down cleanly")
            raise

    return asyncio.create_task(serve(), name="webapi")
