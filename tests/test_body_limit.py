"""The size limit on request bodies (api/web/body_limit.py) and what a 422 says back."""
from __future__ import annotations

import base64
import json
from unittest import mock

from pulsestats.api.web import body_limit, packs
from pulsestats.api.web.routes.images import MAX_BYTES
from tests.test_web_api import WebBase
from tests.WebClient import WebClient


class BodyLimitTests(WebBase):
    async def _raw(self, client: WebClient, path: str, chunks: list[bytes], announce: bool) -> tuple[int, int]:
        """POST a body in pieces: (status, how many pieces the server read)."""
        headers = [(b"host", b"testserver"), (b"content-type", b"application/json"), (b"x-requested-with", b"x")]
        if client.cookies:
            headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in client.cookies.items()).encode()))
        if announce:
            headers.append((b"content-length", str(sum(map(len, chunks))).encode()))
        left = list(chunks)
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": left.pop(0), "more_body": bool(left)}

        async def send(message: dict) -> None:
            sent.append(message)

        await self.app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
                        "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
                        "query_string": b"", "root_path": "", "headers": headers, "client": ("127.0.0.1", 1),
                        "server": ("testserver", 80)}, receive, send)
        return sent[0]["status"], len(chunks) - len(left)

    async def test_a_large_body_nobody_signed_in_for_is_not_read(self):
        chunks = [b" " * 32 * 1024] * 100
        self.assertEqual(await self._raw(self.web, "/api/auth/login", chunks, announce=True), (413, 0))
        # chunked: nothing announced, so it stops at the first piece over the limit
        self.assertEqual(await self._raw(self.web, "/api/auth/login", chunks, announce=False), (413, 3))
        # the large routes are large for who may use them only
        self.assertEqual(await self._raw(self.web, "/api/packs", chunks, announce=True), (413, 0))

    async def test_the_last_piece_counts(self):
        chunks = [b" " * body_limit.ANONYMOUS_BYTES, b"{}"]
        self.assertEqual((await self._raw(self.web, "/api/auth/login", chunks, announce=False))[0], 413)

    async def test_a_body_in_pieces_is_put_back_together(self):
        body = json.dumps({"username": "admin", "password": "not-the-password"}).encode()
        self.assertEqual((await self._raw(self.web, "/api/auth/login", [body[:9], body[9:20], body[20:]], False))[0], 401)

    async def test_a_large_last_piece_that_was_not_announced_is_answered(self):
        """The session raises the limit once the body is whole: nothing more is read, there is nothing more to come."""
        admin = await self.as_admin()
        for chunks in ([b" " * 100_000], [b" " * 1000, b" " * 100_000]):
            status, read = await self._raw(admin, "/api/auth/password", chunks, announce=False)
            self.assertEqual((status, read), (422, len(chunks)))

    async def test_signed_in_limits_follow_the_permissions(self):
        admin = await self.as_admin()
        over = [b" " * (body_limit.SIGNED_IN_BYTES + 1)]
        # through the limit, refused by the route itself: the body is not JSON
        self.assertEqual((await self._raw(admin, "/api/packs", over, True))[0], 422)
        self.assertEqual((await self._raw(admin, "/api/packs/css_ze/copy", over, True))[0], 422)
        self.assertEqual((await self._raw(admin, "/api/images-manage/upload", over, True))[0], 422)
        self.assertEqual((await self._raw(admin, "/api/auth/password", over, True))[0], 413)
        self.assertEqual((await self._raw(admin, "/api/auth/password", [b" " * 100_000], True))[0], 422)
        viewer = await self.as_role("Viewer")
        self.assertEqual((await self._raw(viewer, "/api/packs", over, True))[0], 413)

    async def test_the_largest_picture_and_pack_fit(self):
        picture = json.dumps({"name": "a" * 200 + ".png",
                              "data": "data:image/png;base64," + base64.b64encode(b"\0" * MAX_BYTES).decode()})
        self.assertLess(len(picture), body_limit.IMAGE_BYTES)
        # a pack is sent as an object, and saved indented: the body is smaller than the file
        self.assertLess(packs.MAX_PACK_BYTES + 64 * 1024, body_limit.PACK_BYTES)

    async def test_a_small_body_costs_no_session_lookup(self):
        with mock.patch.object(body_limit.BodyLimit, "_limit", side_effect=AssertionError("looked up")):
            self.assertEqual((await self.web.login("admin", "wrong-password")).status, 401)

    async def test_a_422_does_not_repeat_what_was_sent(self):
        response = await self.web.request("POST", "/api/auth/login", json_body={"username": ["x"], "password": ["s3cret-word"]})
        self.assertEqual(response.status, 422)
        self.assertNotIn("s3cret-word", response.text)
        self.assertEqual({tuple(item["loc"]) for item in response.json()["detail"]},
                         {("body", "username"), ("body", "password")})
