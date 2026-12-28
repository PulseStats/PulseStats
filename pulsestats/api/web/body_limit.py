"""
api/web/body_limit.py

How big a request body may be. FastAPI reads and parses the whole JSON before a route checks who is asking, and all of
it runs on the event loop that also answers the game servers: without a limit, one request nobody signed in for could
hold the daemon for as long as its body is large.

    nobody signed in                      64 KB (the login is the only body a visitor sends)
    signed in                             1 MB
    whoever may upload a picture          3 MB on the upload route (a 2 MB picture as base64)
    whoever may write a pack              9 MB on the packs routes (a pack is at most 8 MB)

The body is read here and handed to the app in one piece. Only a body over the visitors' limit costs the lookup of the
session, and nothing past the limit is ever kept.
"""
from __future__ import annotations

from typing import Any, Iterable

import fastapi
from fastapi.responses import JSONResponse

from pulsestats.api.web.context import WebContext
from pulsestats.api.web.dependencies import session_token
from pulsestats.api.web.permissions import PERM_DEFINITIONS_MANAGE
from pulsestats.api.web.routes.images import UPLOADERS
from pulsestats.utils.common import hash_token

ANONYMOUS_BYTES = 64 * 1024
SIGNED_IN_BYTES = 1024 * 1024
IMAGE_BYTES = 3 * 1024 * 1024
PACK_BYTES = 9 * 1024 * 1024

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# the routes that take more than SIGNED_IN_BYTES: the path, whether what comes after it counts, the limit, and the
# permissions of the route (one of them is enough)
_LARGE: tuple[tuple[str, bool, int, Iterable[str]], ...] = (
    ("/api/images-manage/upload", False, IMAGE_BYTES, UPLOADERS),
    ("/api/packs", True, PACK_BYTES, (PERM_DEFINITIONS_MANAGE,)),
)


class BodyLimit:
    """Answers 413 to a body over the limit, before anything parses it."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return

        limit = ANONYMOUS_BYTES
        announced = fastapi.Request(scope).headers.get("content-length", "")
        size = int(announced) if announced.isascii() and announced.isdigit() and len(announced) < 20 else 0
        chunks: list[bytes] = []
        received = 0
        looked_up = complete = False
        while True:
            # what the header says first, then what really came: a chunked body announces nothing
            if max(size, received) > limit:
                if not looked_up:
                    looked_up = True
                    limit = await self._limit(scope)
                if max(size, received) > limit:
                    await self._refuse(scope, receive, send, limit)
                    return
            if complete:
                break
            message = await receive()
            if message["type"] != "http.request":
                return                                    # the client hung up in the middle of its body
            chunk = message.get("body", b"")
            received += len(chunk)
            chunks.append(chunk)
            complete = not message.get("more_body", False)      # its size is checked once more, then it goes on

        body: bytes | None = b"".join(chunks)
        chunks.clear()

        async def replay() -> dict:
            nonlocal body
            if body is None:
                return await receive()                    # the disconnect, for whoever waits for it
            message = {"type": "http.request", "body": body, "more_body": False}
            body = None
            return message

        await self.app(scope, replay, send)

    @staticmethod
    async def _limit(scope: Any) -> int:
        request = fastapi.Request(scope)
        context: WebContext | None = getattr(scope["app"].state, "context", None) if "app" in scope else None
        token = session_token(request, context) if context is not None else None
        viewer = await context.viewer_for_token(hash_token(token)) if context is not None and token else None
        if viewer is None:
            return ANONYMOUS_BYTES
        path = scope["path"].removeprefix(scope.get("root_path") or "").rstrip("/")
        for route, below, limit, permissions in _LARGE:
            if (path == route or (below and path.startswith(route + "/"))) and any(map(viewer.can, permissions)):
                return limit
        return SIGNED_IN_BYTES

    @staticmethod
    async def _refuse(scope: Any, receive: Any, send: Any, limit: int) -> None:
        # close: the rest of the body is still coming, and is not the start of another request
        response = JSONResponse({"detail": f"The request is too large (at most {limit // 1024} KB)"}, 413,
                                headers={"Connection": "close"})
        await response(scope, receive, send)
