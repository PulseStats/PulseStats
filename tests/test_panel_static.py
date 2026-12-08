"""
WebAPI.PanelPath: the web API serves the built panel itself, so the Docker image is one process and one origin
(the daemon, its API and the website). A file is sent as it is, any other path is the single-page app's
index.html, and nothing under /api/ ever turns into a page.
"""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats.api.web import API
from tests.WebClient import WebClient


class PanelStaticTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "dist"
        (self.root / "assets").mkdir(parents=True)
        (self.root / "index.html").write_text("<html>panel</html>", encoding="utf-8")
        (self.root / "assets" / "app-1234.js").write_text("console.log(1)", encoding="utf-8")
        (self.root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
        (Path(folder.name) / "secret.txt").write_text("outside", encoding="utf-8")

    async def client(self, panel: str) -> WebClient:
        with mock.patch.dict(API.DEFAULT_CONFIG, {"PanelPath": panel}):
            app = API.create_app()
        web = WebClient(app)
        await web.startup()
        self.addAsyncCleanup(web.shutdown)
        return web

    async def test_the_root_and_any_page_of_the_app_are_its_index(self):
        web = await self.client(str(self.root))
        for path in ("/", "/servers/css1/players", "/login"):
            with self.subTest(path=path):
                response = await web.request("GET", path)
                self.assertEqual(response.status, 200)
                self.assertIn("panel", response.text)
                self.assertEqual(response.header("cache-control"), "no-cache")

    async def test_a_file_is_sent_and_the_hashed_bundles_are_cached_for_good(self):
        web = await self.client(str(self.root))
        bundle = await web.request("GET", "/assets/app-1234.js")
        self.assertEqual((bundle.status, bundle.text), (200, "console.log(1)"))
        self.assertIn("immutable", bundle.header("cache-control"))
        icon = await web.request("GET", "/favicon.svg")
        self.assertEqual(icon.text, "<svg/>")

    async def test_a_bundle_is_sent_compressed_when_the_build_wrote_it_and_the_browser_takes_it(self):
        assets = self.root / "assets"
        (assets / "app-1234.js.br").write_bytes(b"brotli")
        (assets / "app-1234.js.gz").write_bytes(b"gzipped")
        (assets / "old-1234.css").write_text("a{}", encoding="utf-8")        # a build without the copies
        web = await self.client(str(self.root))
        for accepted, body, encoding in (
            ("gzip, deflate, br, zstd", "brotli", "br"),
            ("gzip, deflate", "gzipped", "gzip"),
            ("gzip;q=0.5, br;q=0", "gzipped", "gzip"),
            ("identity", "console.log(1)", None),
            ("", "console.log(1)", None),
        ):
            with self.subTest(accepted=accepted):
                response = await web.request("GET", "/assets/app-1234.js", headers={"accept-encoding": accepted})
                self.assertEqual((response.status, response.text), (200, body))
                self.assertEqual(response.header("content-encoding"), encoding)
                self.assertIn("javascript", response.header("content-type"))
                self.assertIn("Accept-Encoding", response.header("vary"))
                self.assertIn("immutable", response.header("cache-control"))
                self.assertEqual(response.header("x-content-type-options"), "nosniff")
        plain = await web.request("GET", "/assets/old-1234.css", headers={"accept-encoding": "gzip, br"})
        self.assertEqual((plain.text, plain.header("content-encoding")), ("a{}", None))

    async def test_only_the_api_answers_are_compressed_on_the_fly(self):
        with mock.patch.dict(API.DEFAULT_CONFIG, {"PanelPath": str(self.root), "ImagesPath": str(self.root)}):
            app = API.create_app()

        @app.router.get("/api/big")
        async def big() -> dict:
            return {"text": "a" * 5000}

        @app.router.get("/api/small")
        async def small() -> dict:
            return {"text": "a"}

        app.router.routes.insert(0, app.router.routes.pop())        # before the panel's catch-all
        app.router.routes.insert(0, app.router.routes.pop())
        (self.root / "big.svg").write_text("<svg>" + " " * 5000 + "</svg>", encoding="utf-8")
        web = WebClient(app)
        await web.startup()
        self.addAsyncCleanup(web.shutdown)
        for path, encoding in (("/api/big", "gzip"), ("/api/small", None), ("/api/images/big.svg", None), ("/big.svg", None)):
            with self.subTest(path=path):
                response = await web.request("GET", path, headers={"accept-encoding": "gzip"})
                self.assertEqual((response.status, response.header("content-encoding")), (200, encoding))
        response = await web.request("GET", "/api/big")
        self.assertEqual((response.header("content-encoding"), response.json()["text"]), (None, "a" * 5000))

    async def test_every_page_and_file_carries_the_security_headers(self):
        """The same set as web/Caddyfile: the panel cannot be framed by another site, nor sniffed."""
        web = await self.client(str(self.root))
        for path in ("/", "/servers/css1/players", "/assets/app-1234.js", "/favicon.svg"):
            with self.subTest(path=path):
                response = await web.request("GET", path)
                self.assertEqual(response.header("x-content-type-options"), "nosniff")
                self.assertEqual(response.header("referrer-policy"), "strict-origin-when-cross-origin")
                self.assertEqual(response.header("x-frame-options"), "SAMEORIGIN")
                self.assertIn("frame-ancestors 'self'", response.header("content-security-policy"))

    def test_the_caddyfile_sends_the_same_headers(self):
        """The pulsestats-web image serves the panel with Caddy instead: it has to send the same set."""
        caddyfile = (Path(__file__).resolve().parent.parent / "web" / "Caddyfile").read_text(encoding="utf-8")
        for name, value in API._PANEL_HEADERS.items():
            with self.subTest(header=name):
                self.assertRegex(caddyfile, rf"\n\t+{name} \"?{re.escape(value)}\"?\n")

    async def test_the_api_is_never_a_page(self):
        web = await self.client(str(self.root))
        response = await web.request("GET", "/api/no-such-route")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.json(), {"detail": "Not Found"})
        self.assertEqual((await web.request("GET", "/openapi.json")).status, 200)

    async def test_a_path_out_of_the_folder_is_not_followed(self):
        web = await self.client(str(self.root))
        response = await web.request("GET", "/../secret.txt")
        self.assertNotIn("outside", response.text)

    async def test_without_a_built_panel_the_root_says_what_the_api_is(self):
        for panel in ("", str(self.root / "missing")):
            with self.subTest(panel=panel):
                web = await self.client(panel)
                response = await web.request("GET", "/")
                self.assertEqual(response.json()["docs"], "/docs")


if __name__ == "__main__":
    unittest.main()
