"""
A player's profile reads the database at once, not one query after the other: with a database on another host every
query is a round trip, and sixteen of them in a row made the profile a second or two (#652).
"""
from __future__ import annotations

import asyncio
import time

from tests.test_integration import A, B, death
# the module, not the class: a TestCase imported by name is collected (and run) a second time in this file
from tests import test_web_api

ROUND_TRIP = 0.05


class ProfileReadsTests(test_web_api.WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B))
        await self.server.flush()

    async def profile(self):
        response = await self.web.get(f"/api/servers/test1/players/{A}")
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_the_profile_reads_at_once(self):
        expected = await self.profile()
        real, calls = self.context.run, []

        async def far(function, *args, **kwargs):
            calls.append(function)
            await asyncio.sleep(ROUND_TRIP)            # the database on another host
            return await real(function, *args, **kwargs)

        self.context.run = far
        started = time.monotonic()
        payload = await self.profile()
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(len(calls), 8)
        # one after the other it would be len(calls) round trips; read at once, a handful
        self.assertLess(elapsed, ROUND_TRIP * len(calls) / 2, (elapsed, len(calls)))
        # the same answer (the live playtime and the in-memory timestamps move between two calls, not the rest)
        for key in ("awards", "awards_total", "rank", "favourites", "online"):
            self.assertEqual(payload[key], expected[key], key)
        for key in ("player_number", "players_total", "name", "steam_ids"):
            self.assertEqual(payload["profile"][key], expected["profile"][key], key)
        self.assertEqual([name["changed_value"] for name in payload["names"]], ["Alice"])
        self.assertEqual(len(payload["sessions"]), len(expected["sessions"]))
