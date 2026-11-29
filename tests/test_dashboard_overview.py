"""
The dashboard says what the servers have been doing (#341): everybody they track, the last day's play, and the
stats the pack puts on it (the player type's data.dashboard) added up over that day.
"""
from tests.test_integration import A, B, death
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

    async def test_a_pack_names_its_dashboard_stats(self):
        with self.assertRaises(ValueError):
            await self.server.entity_manager.register_entity_type("x", "X", {"dashboard": "kills"})
