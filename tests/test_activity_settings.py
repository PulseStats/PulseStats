"""
The players' Activity bar, as the Website page sets it (#315): how many days it stays full after a player was last
here, what it loses every day after that, and over how many days its tooltip counts the days they played.
"""
from datetime import timedelta

from pulsestats.api.web.routes.players import activity_percent
from pulsestats.api.web.routes.website import activity_settings
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B
from tests.test_web_api import WebBase

PLAYERS = "/api/servers/test1/players"


class ActivitySettingsTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.server.flush()
        self.admin = await self.as_admin()

    def away(self, target, days):
        """Somebody who left `days` days ago: no open sitting, last seen then."""
        entity_id = self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).id
        self.server.player_manager.sessions.pop(target, None)
        for session in self.repo.sessions.values():
            if session["player_id"] == entity_id and session.get("disconnected_at") is None:
                session["disconnected_at"] = utcnow() - timedelta(days=days)
        self.repo.players[entity_id]["last_seen"] = utcnow() - timedelta(days=days)

    async def activity_of(self, target):
        payload = (await self.web.get(PLAYERS)).json()
        return payload, next(row for row in payload["items"] if row["target_name"] == target)["activity"]

    async def test_the_defaults_are_the_bar_it_always_was(self):
        site = (await self.web.get("/api/website")).json()
        self.assertEqual((site["activity_days"], site["activity_grace_days"], site["activity_decay_per_day"]),
                         (14, 2, 5))
        self.away(B, 5)
        payload, activity = await self.activity_of(B)
        self.assertEqual(activity, 85)                     # 3 days past the grace, 5% each
        self.assertEqual(payload["activity_days"], 14)

    async def test_an_admin_sets_its_days_its_grace_and_its_fall(self):
        response = await self.admin.put("/api/website", {"activity_days": 20, "activity_grace_days": 4,
                                                         "activity_decay_per_day": 10})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["activity_days"], 20)
        self.away(B, 5)
        payload, activity = await self.activity_of(B)
        self.assertEqual(activity, 90)                     # 1 day past 4 grace days, 10% a day
        self.assertEqual(payload["activity_days"], 20)
        profile = (await self.web.get(f"{PLAYERS}/{B}")).json()
        self.assertEqual((profile["activity"], profile["activity_days"]), (90, 20))

    async def test_out_of_range_is_refused(self):
        for wrong in ({"activity_days": 0}, {"activity_grace_days": -1}, {"activity_decay_per_day": 101}):
            with self.subTest(wrong=wrong):
                response = await self.admin.put("/api/website", wrong)
                self.assertIn(response.status, (400, 422), response.text)

    def test_the_numbers_bend_the_bar(self):
        now = utcnow()
        self.assertEqual(activity_percent(now - timedelta(days=6), False, now, 6, 50), 100)
        self.assertEqual(activity_percent(now - timedelta(days=8), False, now, 6, 50), 0)
        self.assertEqual(activity_percent(now - timedelta(days=300), False, now, 0, 0), 100)   # 0: never empties
        self.assertEqual(activity_settings({"Website.ActivityDays": "x"}), (14, 2, 5))       # a bad row: defaults
