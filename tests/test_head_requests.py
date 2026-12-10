"""
HEAD is answered like GET, without the body: an uptime monitor, a link checker or a forum checking a signature
picture sends HEAD, and FastAPI's routes answered it 405.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats.api.web import API
from tests import test_web_api
from tests.WebClient import WebClient
from tests.test_integration import A, B, death


class HeadRequestTests(test_web_api.WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        game = await self.client()
        await game.connect_player(A, "Alice", 1)
        await game.connect_player(B, "Bob", 2)
        await game.push_events(death(1, A, B))
        await self.server.flush()

    async def test_head_is_the_get_without_its_body(self):
        for path in ("/api/health", "/api/servers", f"/api/servers/test1/players/{A}",
                     f"/api/servers/test1/players/{A}/signature.svg"):
            with self.subTest(path=path):
                got = await self.web.request("GET", path)
                head = await self.web.request("HEAD", path)
                self.assertEqual(got.status, 200, got.text)
                self.assertEqual(head.status, 200)
                self.assertEqual(head.text, "")
                self.assertEqual(head.header("content-type"), got.header("content-type"))
                self.assertEqual(head.header("cache-control"), got.header("cache-control"))

    async def test_a_missing_page_is_still_a_404_and_a_write_still_refused(self):
        self.assertEqual((await self.web.request("HEAD", "/api/servers/nowhere")).status, 404)
        self.assertEqual((await self.web.request("HEAD", f"/api/servers/test1/players/{A}/nobody")).status, 404)
        # a route that only takes POST is not reached by HEAD (as GET it is not allowed either)
        self.assertEqual((await self.web.request("HEAD", "/api/auth/login")).status, 405)


class PanelHeadTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_website_answers_head(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "assets").mkdir()
        (root / "index.html").write_text("<html>panel</html>", encoding="utf-8")
        (root / "assets" / "app-1.js").write_text("console.log(1)", encoding="utf-8")
        with mock.patch.dict(API.DEFAULT_CONFIG, {"PanelPath": str(root)}):
            app = API.create_app()
        web = WebClient(app)
        await web.startup()
        self.addAsyncCleanup(web.shutdown)
        for path, length in (("/", 18), ("/servers/css1/players", 18), ("/assets/app-1.js", 14)):
            with self.subTest(path=path):
                head = await web.request("HEAD", path)
                self.assertEqual((head.status, head.text), (200, ""))
                self.assertEqual(head.header("content-length"), str(length))
