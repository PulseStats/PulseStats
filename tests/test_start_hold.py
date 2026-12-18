"""
The start hold (#736): at a server start pulsestats_core holds its event queue for sm_pulsestats_start_hold seconds.

The daemon is not changed for it; these tests pin what it relies on there:
- released, the held events arrive after the sessions of the players who joined meanwhile (their pushes are not held),
  carrying their own older times: the map period starts when the map did, and those players are in it;
- dropped, nothing of the startup map arrives: the next map's map_start opens the only map period, and the startup
  map has no `played`.

The plugin half (when the hold starts, what it holds, the drop at the next map) is tests/test_plugin_contract.py.
"""
import time

from pulsestats.utils.common import from_unix
from tests.test_integration import A, B, C
from tests.test_periods_awards import PeriodBase


class StartHoldTests(PeriodBase):
    # PeriodBase connects Alice, Bob and Carl before any event: the players who joined during the hold

    def player_ids(self, *targets):
        return {self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(t).id for t in targets}

    async def test_held_events_keep_their_time_after_the_sessions_that_overtook_them(self):
        started = int(time.time()) - 10                     # the startup map started 10 s before the release
        await self.c.push_events(
            {"name": "map_start", "seq": 1, "time": started, "data": {"map": "ze_start", "is_change": False}},
            {"name": "round_start", "seq": 2, "time": started, "data": {}},
            {"name": "player_death", "seq": 3, "time": started + 6, "data": {"attacker": A, "victim": C, "weapon": "ak47"}},
        )
        period = self.pm.open["map"]
        self.assertEqual(period.started_at, from_unix(started))
        self.assertEqual(self.pm.open["round"].started_at, from_unix(started))
        self.assertLessEqual(self.player_ids(A, B, C), period.players)
        self.assertEqual(self.stat("map", "ze_start", "played"), 1)

        await self.c.push_events({"name": "map_end", "seq": 4, "time": started + 30, "data": {"map": "ze_start"}})
        self.assertEqual(self.repo.periods[period.id]["ended_at"], from_unix(started + 30))
        self.assertEqual(self.awards(period.id, "best_killer"), [("best_killer", A, 1, 1.0)])

    async def test_a_dropped_startup_map_leaves_nothing_but_the_sessions(self):
        # nothing of ze_start was sent: the next map is the first thing the daemon hears of this server start
        await self.c.push_events({"name": "map_start", "seq": 1, "data": {"map": "ze_next", "is_change": True}})
        maps = [row for row in self.repo.periods.values() if row["kind"] == "map"]
        self.assertEqual(len(maps), 1)
        self.assertEqual(self.pm.open["map"].scope_target, "ze_next")
        self.assertLessEqual(self.player_ids(A, B, C), self.pm.open["map"].players)
        self.assertEqual(self.stat("map", "ze_next", "played"), 1)
        self.assertIsNone(self.server.entity_manager.get_entity_type(code="map").get_entity_by_targetname("ze_start"))
