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
import mimetypes
import os
import re
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, TYPE_CHECKING

import fastapi
import uvicorn
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pulsestats import updater
from pulsestats.api.web.body_limit import BodyLimit
from pulsestats.api.web.context import ADMIN_PASSWORD_ENV, WebContext
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes import ROUTERS

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler

logger = logging.getLogger("pulsestats.webapi")

# How long a shutdown waits for uvicorn to finish the requests in flight before cancelling it. The daemon closes the
# database pool right after, so this wait is what keeps those requests from failing with "not connected".
_SHUTDOWN_TIMEOUT_SECONDS = 5.0

DEFAULT_CONFIG: dict[str, Any] = {
    "Enabled": True,
    "host": "127.0.0.1",
    "port": 5000,
    "RootPath": "",
    "ImagesPath": "",
    "PanelPath": "",
    "CORSOrigins": [],
    "TrustedProxies": ["127.0.0.1"],
}

# Requests that change something must carry this header (any value): a cross-site form or <img> cannot add a custom
# header, and a cross-origin fetch() that adds one needs a CORS preflight that only CORSOrigins pass. The session
# cookie is SameSite=Lax, which already blocks most of it; this also covers sibling subdomains (same site).
CSRF_HEADER = "x-requested-with"
# how many mistakes a 422 lists: enough for a form, not for a list of a million wrong items
_MAX_VALIDATION_ERRORS = 50
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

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
        context = WebContext(handler, _web_repository(handler))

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
        if running is not None:
            running.close()

    settings = dict((handler.config.get("WebAPI") if handler is not None else None) or DEFAULT_CONFIG)
    app = fastapi.FastAPI(
        title="PulseStats Web API",
        description=DESCRIPTION,
        version="1",
        root_path=str(settings.get("RootPath", "") or ""),
        lifespan=lifespan,
    )
    app.state.context = context

    # added first, so it is the innermost: it sees a route's whole answer at once, and leaves the small ones alone
    app.add_middleware(_CompressedAnswers, minimum_size=_COMPRESS_FROM_BYTES, compresslevel=_COMPRESS_LEVEL)

    origins = list(settings.get("CORSOrigins") or [])
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            # cookies are only sent when the origin is named explicitly; "*" would make the browser refuse them
            allow_credentials="*" not in origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
        )

    @app.middleware("http")
    async def csrf_guard(request: fastapi.Request, call_next: Any) -> Any:
        """
        A browser sends the session cookie by itself; a script using `Authorization: Bearer` cannot be forged by
        another site. So only cookie-authenticated writes need the header (the panel's client always sends it).
        """
        if (request.method not in _SAFE_METHODS and CSRF_HEADER not in request.headers
                and "authorization" not in request.headers and request.cookies):
            return JSONResponse(status_code=403, content={"detail": f"Missing the {CSRF_HEADER} header"})
        return await call_next(request)

    for router in ROUTERS:
        app.include_router(router)
    _mount_images(app, settings.get("ImagesPath"))
    panel = _panel_folder(settings.get("PanelPath"))

    @app.exception_handler(ValueError)
    async def value_error_handler(_request: fastapi.Request, error: ValueError) -> JSONResponse:
        """A ValueError from the daemon (an invalid stat value, an unknown entity type) is the caller's mistake."""
        return JSONResponse(status_code=400, content={"detail": str(error)})

    @app.exception_handler(RequestValidationError)
    async def invalid_request_handler(_request: fastapi.Request, error: RequestValidationError) -> JSONResponse:
        """FastAPI's 422 without `input`: it sent the refused value back, a password included, whatever its size."""
        found = [{key: item[key] for key in ("type", "loc", "msg") if key in item}
                 for item in error.errors()[:_MAX_VALIDATION_ERRORS]]
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(found)})

    # outside everything that reads a body
    app.add_middleware(BodyLimit)
    # added last, so it is the outermost: every route below sees a GET
    app.add_middleware(_HeadAsGet)

    if panel is None:
        @app.get("/", include_in_schema=False)
        async def root() -> dict:
            return {"name": "PulseStats Web API", "docs": "/docs", "health": "/api/health"}
    else:
        _serve_panel(app, panel)

    return app


# The JSON of a page of players or events shrinks about tenfold. Level 4 is nearly as small as 9 for a fraction of the
# time, which matters here: it is spent in the event loop that also answers the game servers.
_COMPRESS_FROM_BYTES = 1024
_COMPRESS_LEVEL = 4


class _CompressedAnswers(GZipMiddleware):
    """
    Gzip for the API's JSON only, so the website needs no web server in front just for that. Not the pictures (PNG and
    JPEG do not shrink), nor the panel's own files, which were compressed when it was built (_serve_panel).
    """

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if "/api/" in path and f"{IMAGES_URL_PATH}/" not in path:
            await super().__call__(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class _HeadAsGet:
    """
    HEAD is GET without the body (RFC 9110), and every GET here answers it the same way.

    FastAPI's routes only take the methods they are declared with: a HEAD of the website, of a page, of
    /api/health or of a signature.svg was "405 Method Not Allowed". HEAD is what an uptime monitor sends by default,
    what a link checker and a forum checking a remote picture send, and they all reported the site as broken.
    The answer is the GET's - status, headers, Content-Length - with its body left out; nothing that writes is a
    GET, so answering it changes nothing either.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "HEAD":
            await self.app(scope, receive, send)
            return

        async def headers_only(message: dict) -> None:
            if message["type"] == "http.response.body":
                if message.get("more_body", False):
                    return
                message = {"type": "http.response.body", "body": b"", "more_body": False}
            await send(message)

        await self.app({**scope, "method": "GET"}, receive, headers_only)


# The panel's hashed bundles never change (a new build has new names); index.html must always be asked again, or
# a browser keeps a page that points at bundles the last upgrade deleted. The same headers as web/Caddyfile.
_PANEL_ASSET_CACHE = "public, max-age=31536000, immutable"
_PANEL_PAGE_CACHE = "no-cache"
# the compressed copies the build writes next to each bundle, the smallest first
_PANEL_ENCODINGS = (("br", ".br"), ("gzip", ".gz"))
# Sent with every page and file of the panel, the same as web/Caddyfile. Only what cannot break a working panel:
# no MIME sniffing, no full URL (a player's page, a filter) in the Referer sent to other sites, and no framing by
# another site (clickjacking a button an administrator is logged in for). There is deliberately no script-src or
# img-src: index.html has an inline script (the theme before the first paint), the logo and the avatars are
# pictures on any https host, and VITE_API_BASE can put the API on another origin, so a policy narrow enough to
# matter would have to be written per installation.
_PANEL_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'self'",
}


def _panel_folder(folder: Any) -> Path | None:
    """WebAPI.PanelPath as a folder holding the built panel's index.html, or None (and why, once)."""
    text = str(folder or "").strip()
    if not text:
        return None
    path = updater.panel_folder(Path(text).expanduser().resolve())
    if not (path / "index.html").is_file():
        logger.warning("WebAPI.PanelPath %r holds no index.html (run 'npm run build' in web/): the panel is not "
                       "served, only the API", text)
        return None
    return path


def _accepted_encodings(header: str) -> set[str]:
    """The encodings an Accept-Encoding header names, without those it refuses (`br;q=0`)."""
    accepted = set()
    for item in header.lower().split(","):
        name, _, parameters = item.partition(";")
        if not re.fullmatch(r"\s*q\s*=\s*0(\.0*)?\s*", parameters):
            accepted.add(name.strip())
    return accepted


def _serve_panel(app: fastapi.FastAPI, root: Path) -> None:
    """
    Serve the built panel (WebAPI.PanelPath) from the API's own port: the whole website is then ONE process and
    one origin, which is what the Docker image does - no Caddy or nginx in front just to put the panel and /api/
    together, and no CORS (README "Deploy it").

    The panel is a single-page app: a file that exists is sent as it is, and every other path is index.html, whose
    router draws the page. Nothing under /api/ ever falls back to it - an unknown API route stays a JSON 404
    rather than a page of HTML a script would choke on - and /docs and /openapi.json are FastAPI's own routes,
    registered before this one.
    """
    index = root / "index.html"
    logger.info("Serving the panel from %s", root)

    def bundle(target: Path, accepted: str) -> FileResponse:
        """A hashed bundle: the copy compressed by the build (web/vite.config.ts) when there is one the browser takes."""
        headers = {"Cache-Control": _PANEL_ASSET_CACHE, "Vary": "Accept-Encoding", **_PANEL_HEADERS}
        encodings = _accepted_encodings(accepted)
        for encoding, suffix in _PANEL_ENCODINGS:
            copy = target.with_name(target.name + suffix)
            if encoding in encodings and copy.is_file():
                media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                return FileResponse(copy, media_type=media_type, headers={**headers, "Content-Encoding": encoding})
        return FileResponse(target, headers=headers)

    def page() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": _PANEL_PAGE_CACHE, **_PANEL_HEADERS})

    @app.get("/", include_in_schema=False)
    async def panel_index() -> FileResponse:
        return page()

    @app.get("/{path:path}", include_in_schema=False)
    async def panel_file(path: str, request: fastapi.Request) -> Any:
        if path == "api" or path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        target = (root / path).resolve()
        # resolve() then is_relative_to: "../" in a path never reaches a file outside the panel's folder
        if path and target.is_relative_to(root) and target.is_file():
            if path.startswith("assets/"):
                return bundle(target, request.headers.get("accept-encoding", ""))
            return FileResponse(target, headers={"Cache-Control": _PANEL_PAGE_CACHE, **_PANEL_HEADERS})
        return page()


# What every picture under /api/images/ is sent with: the same as signature.svg (routes/players.py). An SVG that
# is OPENED rather than embedded (a link, "open image in new tab") is a document on the panel's own origin, and
# the uploads folder holds SVGs that whoever has a .manage permission put there. The policy forbids script and
# every request from it, so a drawing that got past the upload check still cannot act as the administrator who
# opens it. Inside an <img> none of this changes anything: a picture there runs nothing anyway.
_IMAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
}


class _ImageFiles(StaticFiles):
    """StaticFiles that sends `_IMAGE_HEADERS` with every answer (a 304 and a 404 too: it costs nothing)."""

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers.update(_IMAGE_HEADERS)
        return response


# Where WebAPI.ImagesPath is served. Under /api/ because that is the one prefix every documented setup already
# forwards to the daemon (README "Deploy it": the panel's files from the web server, /api from here).
IMAGES_URL_PATH = "/api/images"


def _mount_images(app: fastapi.FastAPI, folder: Any) -> None:
    """
    Serve a folder of pictures (WebAPI.ImagesPath, `pulsestats_images/` by default) under /api/images/.

    The daemon stores an image as text, and until now that text had to point at a file somebody hosted
    elsewhere. The repository ships two hundred flags and the weapon silhouettes, and the daemon is the one
    process every installation already exposes to the website - so a pattern like
    `/api/images/flags/h32/{target_name_lower}.png` works out of the box, in the container (which mounts the
    folder, see the Dockerfile) or from a checkout.

    Pictures are public: a flag or a weapon drawing is not a stat anybody is denied, and an `<img>` sends no
    header a permission check could read. A relative path is relative to the daemon's working directory, the
    repository root it is started from. A folder that does not exist serves nothing and says so once, rather
    than stopping the panel.
    """
    text = str(folder or "").strip()
    if not text:
        return
    path = Path(text).expanduser()
    if not path.is_dir():
        logger.warning("WebAPI.ImagesPath %r is not a folder: %s/ serves nothing", text, IMAGES_URL_PATH)
        return
    folders = updater.images_folders(path.resolve())
    files = _ImageFiles(directory=folders[0])
    # an installed update's pictures first, the installation's own (the uploads) behind them: updater.images_folders
    files.all_directories = folders
    app.mount(IMAGES_URL_PATH, files, name="images")
    logger.info("Serving the pictures of %s under %s/", ", ".join(map(str, folders)), IMAGES_URL_PATH)


def _web_repository(handler: PulseStatsHandler) -> WebRepository | None:
    """
    The panel's SQL goes through its own small pool (WebAPI.DatabasePoolSize): mysql-connector's pool raises
    "pool exhausted" instead of waiting, so a busy panel page must never take the daemon's connections.
    """
    if handler.database_handler is None:
        return None
    from pulsestats.core.DatabaseHandler import DatabaseHandler

    size = int((handler.config.get("WebAPI") or {}).get("DatabasePoolSize", 4) or 4)
    try:
        return WebRepository(DatabaseHandler(handler.config, pool_name="pulsestats_web", pool_size=size))
    except Exception:
        logger.exception("The panel's own database pool could not be opened; it shares the daemon's")
        return WebRepository(handler.database_handler)


def _bind(host: str, port: int) -> socket.socket:
    """
    Bind the listening socket here, synchronously: when the port is taken this raises OSError, which
    PulseStatsHandler.start_web_api() catches (the daemon keeps running). Left to uvicorn, a bind error is a
    sys.exit() inside the serving task, and that SystemExit stops the whole daemon.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(2048)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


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

    host = str(settings.get("host", DEFAULT_CONFIG["host"]))
    port = int(settings.get("port", DEFAULT_CONFIG["port"]))
    sock = _bind(host, port)            # before anything else: a taken port fails here, not inside uvicorn
    app = create_app(handler)
    config = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        log_config=None,            # keep the daemon's logging setup (core/Config.py's Logging settings)
        access_log=False,
        # X-Forwarded-For is only believed from these peers (the reverse proxy): uvicorn then puts the real client
        # in request.client. Trusting every peer would let anyone pick their IP and dodge the login throttle.
        proxy_headers=True,
        forwarded_allow_ips=[str(ip) for ip in settings.get("TrustedProxies", DEFAULT_CONFIG["TrustedProxies"])],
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
        serving = asyncio.create_task(server.serve(sockets=[sock]), name="webapi-uvicorn")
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
