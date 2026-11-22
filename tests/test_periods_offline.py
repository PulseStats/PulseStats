"""
A server that goes offline closes the periods its events opened (map, round, event), ended when it went offline, once
PulseStats.OfflineGraceSeconds have passed without a reconnection. The calendar periods go on, a quick reconnection
keeps everything open, and a daemon that stops is not its servers going offline.
"""
import asyncio
from datetime import timedelta

from tests.test_integration import A, C, death
from tests.test_period_events import PeriodEventBase, leveled
from tests.test_periods_awards import PERIOD_EVENTS, award, period_type

GRACE = timedelta(seconds=120)


class OfflineBase(PeriodEventBase):
    PERIOD_TYPES = [leveled(10, "map", "map_start", "map_end", "map"), leveled(20, "event", "round_start", "round_over"),
                    leveled(30, "day", interval_days=1)]
    AWARDS = [award("best_killer", "kills", top=2), award("event_killer", "kills", kind="event")]

    async def go_offline(self, client=None):
        await (client or self.c).close()
        for _ in range(100):                                 # the daemon notices the closed socket
            if self.server.offline_since is not None and self.repo.server_runtime[1]["is_online"] == 0:
                break
            await asyncio.sleep(0.02)
        self.assertIsNotNone(self.server.offline_since)
        return self.server.offline_since


class OfflineTests(OfflineBase):
    async def test_the_event_periods_close_when_the_server_stays_offline(self):
        await self.c.push_events({"name": "round_start", "data": {}})
        pid = await self.play_a_map()                        # Alice kills Carl twice, Bob kills Carl once
        event, day = self.pm.open["event"].id, self.pm.open["day"].id
        since = await self.go_offline()

        await self.pm.tick(since + GRACE - timedelta(seconds=1))
        self.assertIsNone(self.repo.periods[pid]["ended_at"])          # it may still come back

        self.fired.clear()
        await self.pm.tick(since + GRACE)
        for period_id in (pid, event):
            self.assertEqual(self.repo.periods[period_id]["ended_at"], since)
            self.assertTrue(self.repo.periods[period_id]["data"]["offline"])
            self.assertFalse(self.repo.periods[period_id]["data"]["replaced"])
        self.assertEqual(self.awards(pid, "best_killer")[0][:3], ("best_killer", A, 1))
        self.assertEqual(self.awards(event, "event_killer")[0][:3], ("event_killer", A, 1))
        self.assertNotIn("map", self.pm.open)
        self.assertEqual(self.pm.open["day"].id, day)                     # a day ends with the clock
        self.assertIsNone(self.repo.periods[day]["ended_at"])
        ends = [data for name, data in self.fired if name == "period_end"]
        self.assertEqual([data["period_kind"] for data in ends], ["map", "event"])     # narrowest first
        self.assertTrue(all(data["period_offline"] for data in ends))

        await self.pm.tick(since + GRACE * 2)                           # nothing left to close
        self.assertEqual(self.repo.periods[pid]["ended_at"], since)

    async def test_a_normal_close_is_not_offline(self):
        pid = await self.close_a_map()
        self.assertFalse(self.repo.periods[pid]["data"]["offline"])
        end = next(data for name, data in self.fired if name == "period_end")
        self.assertFalse(end["period_offline"])

    async def test_a_reconnection_within_the_grace_keeps_the_map_open(self):
        pid = await self.play_a_map()
        since = await self.go_offline()
        again = await self.client()
        await again.connect_player(A, "Alice", 1)
        self.assertIsNone(self.server.offline_since)
        await self.pm.tick(since + GRACE * 10)
        self.assertEqual(self.pm.open["map"].id, pid)
        await again.push_events(death(None, A, C), {"name": "map_end", "data": {"map": "ze_a"}})
        self.assertFalse(self.repo.periods[pid]["data"]["offline"])
        self.assertEqual(self.awards(pid, "best_killer")[0], ("best_killer", A, 1, 3.0))

    async def test_a_grace_of_zero_closes_at_the_next_tick(self):
        self.handler.config.set("PulseStats.OfflineGraceSeconds", 0)
        pid = await self.play_a_map()
        since = await self.go_offline()
        await self.pm.tick(since)
        self.assertEqual(self.repo.periods[pid]["ended_at"], since)


class DaemonRestartTests(OfflineBase):
    async def test_a_daemon_that_stops_does_not_close_the_map(self):
        pid = await self.play_a_map()
        await self.handler.shutdown()
        self.assertIsNone(self.server.offline_since)                    # the game server did not go anywhere
        self.assertIsNone(self.repo.periods[pid]["ended_at"])

        handler = await self.make_handler(self.repo)                    # the next start resumes it
        server = handler.server_manager.get_server_by_id(1)
        await server.apply_schema_bundle(PERIOD_EVENTS)
        self.assertEqual(server.period_manager.open["map"].id, pid)
        started = server.offline_since                                  # offline until the plugin reconnects

        await server.period_manager.tick(started + GRACE - timedelta(seconds=1))
        self.assertIn("map", server.period_manager.open)
        await server.period_manager.tick(started + GRACE)               # it never did
        self.assertEqual(self.repo.periods[pid]["ended_at"], started)
        self.assertTrue(self.repo.periods[pid]["data"]["offline"])
        self.assertIn("day", server.period_manager.open)


class UntypedPeriodTests(OfflineBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map"), period_type("day", interval_days=1)]

    async def test_a_period_whose_type_was_deleted_closes_too(self):
        pid = await self.play_a_map()
        self.pm.remove_period_type("map")                               # the panel deleted it while the map ran
        since = await self.go_offline()
        await self.pm.tick(since + GRACE)
        self.assertEqual(self.repo.periods[pid]["ended_at"], since)
