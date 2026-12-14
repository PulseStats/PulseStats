"""
The overview's ladder of badges is the server's choice (ShowBadgesOnOverview, on), and the server's page names the
stats the badges are about so the ladder can say "10h play time".
"""
from tests.test_web_api import WebBase


class BadgesOnOverviewTests(WebBase):
    async def test_the_server_says_whether_it_shows_the_ladder(self):
        payload = (await self.web.get("/api/servers/test1")).json()
        self.assertEqual(payload["badges"]["on_overview"], True)
        self.server.config.set_override("ShowBadgesOnOverview", False)
        payload = (await self.web.get("/api/servers/test1")).json()
        self.assertEqual(payload["badges"]["on_overview"], False)

    async def test_it_is_a_server_setting(self):
        admin = await self.as_admin()
        config = (await admin.get("/api/servers/test1/config")).json()
        self.assertIn("ShowBadgesOnOverview", str(config))
