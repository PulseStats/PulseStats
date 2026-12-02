"""
The dashboard says what the servers have been doing (#341): everybody they track, the last day's play, and the
stats the pack puts on it (the player type's data.dashboard) added up over that day.
"""
from datetime import timedelta

from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, C, death
from tests.test_web_api import WebBase


class DashboardOverviewTests(WebBase):
    async def test_the_totals(self):
        game_client = await self.client()
        await game_client.connect_player(A, "Alice", 1)
        await game_client.connect_player(B, "Bob", 2)
        await game_client.push_events(death(1, A, B))
        await self.server.flush()
        totals = (await self.web.get("/api/overview")).json()["totals"]
        self.assertGreaterEqual(totals["players_tracked"], 2)
        self.assertGreaterEqual(totals["active_players_24h"], 2)
        self.assertGreaterEqual(totals["sessions_24h"], 2)
        self.assertIsInstance(totals["playtime_24h"], int)
        self.assertIsInstance(totals["highlights_24h"], list)
        for entry in totals["highlights_24h"]:
            self.assertEqual(set(entry), {"stat_key", "display_name", "type", "value"})

    async def test_the_stored_totals_are_read_once_every_30_seconds(self):
        """Every open dashboard polls /api/overview: its queries run once per 30 s, the live counts every time."""
        game_client = await self.client()
        await game_client.connect_player(A, "Alice", 1)
        calls = []
        activity_since = self.web_repo.activity_since
        self.web_repo.activity_since = lambda *args: calls.append(args) or activity_since(*args)
        first = (await self.web.get("/api/overview")).json()["totals"]
        await game_client.connect_player(B, "Bob", 2)
        second = (await self.web.get("/api/overview")).json()["totals"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(second["sessions_24h"], first["sessions_24h"])             # kept...
        self.assertEqual(second["players_online"], first["players_online"] + 1)     # ...but who is online is live
        self.context._cache.clear()                                                  # 30 seconds later
        third = (await self.web.get("/api/overview")).json()["totals"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(third["sessions_24h"], first["sessions_24h"] + 1)

    async def test_the_last_day_is_the_open_sessions_and_those_that_ended_in_it(self):
        game_client = await self.client()
        for steam_id, name, userid in ((A, "Alice", 1), (B, "Bob", 2), (C, "Carol", 3)):
            await game_client.connect_player(steam_id, name, userid)
        sessions = sorted(self.repo.sessions.values(), key=lambda session: session["id"])[-3:]
        now = utcnow()
        # Alice is still on; Bob left an hour ago; Carol played three days ago
        sessions[1].update(connected_at=now - timedelta(hours=2), disconnected_at=now - timedelta(hours=1),
                           session_seconds={"total": 3600})
        sessions[2].update(connected_at=now - timedelta(days=3), disconnected_at=now - timedelta(days=3, hours=-1),
                           session_seconds={"total": 3600})
        activity = self.web_repo.activity_since([self.server.id], 24)
        self.assertEqual(activity, {"sessions": 2, "players": 2, "playtime": 3600})

    async def test_a_pack_names_its_dashboard_stats(self):
        with self.assertRaises(ValueError):
            await self.server.entity_manager.register_entity_type("x", "X", {"dashboard": "kills"})
