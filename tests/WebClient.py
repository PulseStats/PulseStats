"""
tests/WebClient.py

A tiny ASGI client for the web API tests.

Why not `fastapi.testclient.TestClient`? It needs httpx, and the daemon's requirements deliberately stay small
(mysql-connector, fastapi, uvicorn, dotenv, geoip2). Driving the ASGI app directly is about forty lines, needs
nothing, and is closer to what uvicorn does anyway.

It keeps cookies, so a login is followed by requests that are signed in, exactly like a browser.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode


@dataclass
class Response:
    status: int
    headers: list[tuple[bytes, bytes]]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body or b"null")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def header(self, name: str) -> str | None:
        for key, value in self.headers:
            if key.decode().lower() == name.lower():
                return value.decode()
        return None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class WebClient:
    app: Any
    cookies: dict[str, str] = field(default_factory=dict)
    client_ip: str = "127.0.0.1"
    # the panel's client sends it on every request; API.py refuses cookie-authenticated writes without it (CSRF)
    csrf_header: bool = True

    async def startup(self) -> None:
        """Run the app's lifespan (the panel's bootstrap: built-in roles, the first administrator)."""
        await self._lifespan("startup")

    async def shutdown(self) -> None:
        await self._lifespan("shutdown")

    async def _lifespan(self, message_type: str) -> None:
        """The app's lifespan runs as its own task; startup and shutdown are two messages on the same channel."""
        if getattr(self, "_lifespan_task", None) is None:
            self._incoming: asyncio.Queue = asyncio.Queue()
            self._outgoing: asyncio.Queue = asyncio.Queue()
            self._lifespan_task: asyncio.Task | None = asyncio.create_task(
                self.app({"type": "lifespan", "asgi": {"version": "3.0"}}, self._incoming.get, self._outgoing.put)
            )
        await self._incoming.put({"type": f"lifespan.{message_type}"})
        message = await self._outgoing.get()
        assert message["type"].endswith(".complete"), message
        if message_type == "shutdown" and self._lifespan_task is not None:
            await self._lifespan_task
            self._lifespan_task = None

    async def request(self, method: str, path: str, params: dict | None = None, json_body: Any = None,
                      headers: dict | None = None) -> Response:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None}, doseq=True)
        body = b"" if json_body is None else json.dumps(json_body).encode()
        raw_headers = [(b"host", b"testserver")]
        if body:
            raw_headers.append((b"content-type", b"application/json"))
        if self.csrf_header:
            raw_headers.append((b"x-requested-with", b"PulseStats"))
        if self.cookies:
            cookie = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
            raw_headers.append((b"cookie", cookie.encode()))
        for name, value in (headers or {}).items():
            raw_headers.append((name.lower().encode(), str(value).encode()))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": raw_headers,
            "client": (self.client_ip, 12345),
            "server": ("testserver", 80),
        }

        sent: list[dict] = []
        received = [{"type": "http.request", "body": body, "more_body": False}]
        answered = asyncio.Event()

        async def receive() -> dict:
            # Like uvicorn: once the body is read, receive() waits while the client is still there, and only says
            # http.disconnect after the response is sent. Saying it at once is a client that hung up: Starlette's
            # FileResponse and StreamingResponse watch receive() while they send (ASGI spec < 2.4) and stop, so
            # the panel's index.html and bundles came back with an empty body.
            if received:
                return received.pop(0)
            await answered.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            sent.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                answered.set()

        await self.app(scope, receive, send)

        start = next(message for message in sent if message["type"] == "http.response.start")
        chunks = b"".join(message.get("body", b"") for message in sent if message["type"] == "http.response.body")
        response = Response(int(start["status"]), [(k, v) for k, v in start.get("headers", [])], chunks)
        self._store_cookies(response)
        return response

    def _store_cookies(self, response: Response) -> None:
        for key, value in response.headers:
            if key.decode().lower() != "set-cookie":
                continue
            pair = value.decode().split(";")[0]
            name, _, cookie_value = pair.partition("=")
            if not cookie_value or 'Max-Age=0' in value.decode():
                self.cookies.pop(name.strip(), None)
            else:
                self.cookies[name.strip()] = cookie_value

    # ---- shortcuts ---------------------------------------------------------------------------
    async def get(self, path: str, **params: Any) -> Response:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, json_body: Any = None, **params: Any) -> Response:
        return await self.request("POST", path, params=params, json_body=json_body)

    async def patch(self, path: str, json_body: Any = None, **params: Any) -> Response:
        return await self.request("PATCH", path, params=params, json_body=json_body)

    async def put(self, path: str, json_body: Any = None, **params: Any) -> Response:
        return await self.request("PUT", path, params=params, json_body=json_body)

    async def delete(self, path: str, **params: Any) -> Response:
        return await self.request("DELETE", path, params=params)

    async def login(self, username: str, password: str) -> Response:
        return await self.post("/api/auth/login", {"username": username, "password": password})

    def logout(self) -> None:
        self.cookies.clear()
