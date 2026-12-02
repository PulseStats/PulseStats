"""
Periods and awards: awards that wait for stats registered later, failed closes, restarts with several open periods,
window alignment, daily periods and periods without a scope entity, ranking robustness.
"""
import logging
import unittest
from datetime import datetime, timedelta

from pulsestats.period.PeriodManager import window_start
from tests.test_integration import IntegrationBase, death, A, B, C

# what a plugin registers on connect, on top of the css pack: a map type and the events that open/close periods
PERIOD_EVENTS = {
    "entity_types": [{"code": "map", "display_name": "Maps"}],
    "events": [
        {"event_name": "map_start", "event_displayname": "Map start", "roles": {"map": "map"}},
        {"event_name": "map_end", "event_displayname": "Map end", "roles": {"map": "map"}},
        {"event_name": "round_start", "event_displayname": "Round start"},
        {"event_name": "round_over", "event_displayname": "Round over"},
    ],
}


def period_type(kind, open_event=None, close_event=None, scope_role=None, interval_days=None, level=None):
    return {"server_id": 1, "kind": kind, "display_name": kind, "open_event": open_event, "close_event": close_event,
            "scope_role": scope_role, "interval_days": interval_days, "is_active": True, "level": level}


def award(key, expr, kind="map", top=1, minimum=1, image=None):
    return {"server_id": 1, "period_kind": kind, "award_key": key, "display_name": key, "description": None,
            "entity_type_code": "player", "value_expression": expr, "sort_order": "desc", "min_value": minimum,
            "top_n": top, "scope_target": "", "is_active": True, "image": image}


class PeriodBase(IntegrationBase):
    """
    The daemon starts with period types and award definitions in the database but WITHOUT the stats they use:
    IntegrationBase registers the pack after start(), exactly like a plugin does on connect.
    """
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map"), period_type("day", interval_days=1),
                    period_type("round", "round_start", "round_over")]
    AWARDS = [award("best_killer", "kills", top=2), award("daily_killer", "kills", kind="day"),
              award("round_killer", "kills", kind="round"), award("kd", "kills / deaths", minimum=0.1)]

    async def asyncSetUp(self):
        from tests.MemoryRepository import MemoryRepository
        self.repo = MemoryRepository()
        self.repo.period_types.extend(dict(p) for p in self.PERIOD_TYPES)
        self.repo.award_defs.extend(dict(a) for a in self.AWARDS)
        self.clients = []
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.pm = self.server.period_manager
        self.c = await self.client()
        for uid, name, userid in ((A, "Alice", 1), (B, "Bob", 2), (C, "Carl", 3)):
            await self.c.connect_player(uid, name, userid)

    def awards(self, period_id, key=None):
        names = {eid: t for (_, t), eid in self.repo.entities.items()}
        return sorted((k, names[e], rank, value) for p, k, e, rank, value in self.repo.awards
                      if p == period_id and (key is None or k == key))

    async def play_a_map(self, name="ze_a", kills=((A, C), (A, C), (B, C))):
        await self.c.push_events({"name": "map_start", "data": {"map": name}})
        pid = self.pm.open["map"].id
        await self.c.push_events(*(death(None, attacker, victim) for attacker, victim in kills))
        return pid


class AwardsWaitForStatsTests(PeriodBase):
    async def test_awards_use_stats_registered_after_the_start(self):
        self.assertIn("best_killer", {d.award_key for d in self.pm.awards["map"]})
        pid = await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.awards(pid, "best_killer"), [("best_killer", A, 1, 2.0), ("best_killer", B, 2, 1.0)])

    async def test_an_award_problem_is_logged_once(self):
        self.repo.award_defs.append(award("broken", "no_such_stat"))
        self.pm._award_rows = self.repo.load_award_definitions(1)
        with self.assertLogs("PeriodManager", logging.WARNING) as logs:
            for _ in range(3):
                self.pm.refresh_awards()
        self.assertEqual(len([line for line in logs.output if "broken" in line]), 1)

    async def test_top_n_must_fit_the_rank_column(self):
        self.repo.award_defs.extend([award("too_many", "kills", top=256), award("max_ranks", "kills", top=255)])
        self.pm._award_rows = self.repo.load_award_definitions(1)
        with self.assertLogs("PeriodManager", logging.WARNING):
            self.pm.refresh_awards()
        keys = {d.award_key for d in self.pm.awards["map"]}
        self.assertIn("max_ranks", keys)
        self.assertNotIn("too_many", keys)


class RankingTests(PeriodBase):
    # `kills * deaths ** -1` is the kill/death ratio written the one way that still FAILS on a zero: a
    # division by zero is 0 (Evaluator._divide), `0 ** -1` is not a number at all. Which is what this test
    # needs - an entity the award's value cannot be worked out for, while the others are ranked anyway.
    AWARDS = [*PeriodBase.AWARDS[:-1], award("kd", "kills * deaths ** -1", minimum=0.1)]

    async def test_one_failing_entity_does_not_stop_the_ranking(self):
        # Bob kills first (so he is the first entity of the period), with 0 deaths: the value fails for him only
        pid = await self.play_a_map(kills=((B, A), (A, C), (A, C)))
        with self.assertLogs("PeriodManager", logging.WARNING):
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.awards(pid, "kd"), [("kd", A, 1, 2.0)])      # Alice: 2 kills / 1 death


def configured(key, value_config, order="desc", top=3, minimum=0):
    """An award stored with a value_config only (value_expression NULL), like the pack import writes it."""
    return {**award(key, None, top=top, minimum=minimum), "value_config": value_config, "sort_order": order}


class AwardCandidateTests(PeriodBase):
    """The candidates of an award are the entities that changed a stat it reads, minus those no if/elif branch applies to."""
    AWARDS = [
        {**award("fewest_deaths", "deaths", top=3, minimum=0), "sort_order": "asc"},
        configured("clean_killer", {"variables": {"kd": "kills / max(deaths, 1)"},
                                    "value": [{"if": "kills >= 2", "then": "variables.kd"}, {"elif": "kills == 1", "then": 0.5}]}),
        configured("fewest_deaths_of_killers", {"value": [{"if": "kills >= 1", "then": "deaths"}]}, order="asc"),
    ]

    async def close_a_map(self):
        pid = await self.play_a_map()                               # Alice kills Carl twice, Bob kills Carl once
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        return pid

    async def test_an_asc_award_only_ranks_who_changed_a_stat_it_reads(self):
        pid = await self.close_a_map()
        # Alice and Bob changed kills and skill, not deaths: they are not "0 deaths" candidates
        self.assertEqual(self.awards(pid, "fewest_deaths"), [("fewest_deaths", C, 1, 3.0)])

    async def test_conditions_and_variables(self):
        pid = await self.play_a_map()
        with self.assertNoLogs("PeriodManager", logging.WARNING):                 # no branch for Carl is not an error
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        # Carl has no kills: no branch applies to him, so min_value 0 does not make him a candidate
        self.assertEqual(self.awards(pid, "clean_killer"), [("clean_killer", A, 1, 2.0), ("clean_killer", B, 2, 0.5)])

    async def test_a_condition_chooses_the_candidates_of_an_asc_award(self):
        pid = await self.close_a_map()
        self.assertEqual(self.awards(pid, "fewest_deaths_of_killers"),
                         [("fewest_deaths_of_killers", A, 1, 0.0), ("fewest_deaths_of_killers", B, 2, 0.0)])

    async def test_a_value_config_that_reads_no_stat_is_not_used(self):
        self.repo.award_defs.append(configured("constant", {"value": 1}))
        self.pm._award_rows = self.repo.load_award_definitions(1)
        with self.assertLogs("PeriodManager", logging.WARNING) as logs:
            self.pm.refresh_awards()
        self.assertTrue(any("constant" in line and "reads no stat" in line for line in logs.output), logs.output)
        self.assertNotIn("constant", {d.award_key for d in self.pm.awards["map"]})


class FailedCloseTests(PeriodBase):
    async def test_a_failed_close_is_retried_on_the_next_tick(self):
        pid = await self.play_a_map()
        good, calls = self.repo.close_period, []
        def fail_once(*args):
            calls.append(args)
            if len(calls) == 1:
                raise RuntimeError("database restarted")
            return good(*args)
        self.repo.close_period = fail_once
        with self.assertLogs("PeriodManager", logging.ERROR):
            reply = await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertTrue(reply["success"], reply)
        self.assertIsNone(self.repo.periods[pid]["ended_at"])               # not written yet, but not lost
        await self.pm.tick()
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])
        self.assertEqual(self.awards(pid, "best_killer")[0], ("best_killer", A, 1, 2.0))

    async def test_a_period_error_does_not_fail_the_push(self):
        self.repo.insert_period = lambda *args: (_ for _ in ()).throw(RuntimeError("database down"))
        with self.assertLogs("PeriodManager", logging.ERROR):
            reply = await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}}, death(None, A, C))
        self.assertTrue(reply["success"], reply)                            # was "Internal server error"
        self.assertEqual(reply["data"]["processed"], 2)
        self.assertEqual(self.stat("player", A, "kills"), 1)                # the event after map_start still counted

    async def test_a_restart_closes_the_stale_period_and_resumes_the_newest(self):
        first = await self.play_a_map("ze_a")
        self.repo.close_period = lambda *args: (_ for _ in ()).throw(RuntimeError("database down"))
        with self.assertLogs("PeriodManager", logging.ERROR):
            second = await self.play_a_map("ze_b", kills=((B, C),))          # map_start: closing ze_a fails
        await self.server.flush()
        still_open = sorted(p["id"] for p in self.repo.periods.values() if p["ended_at"] is None and p["kind"] == "map")
        self.assertEqual(still_open, [first, second])

        del self.repo.close_period                                           # the database is back; the daemon restarts
        handler2 = await self.make_handler(self.repo)
        pm2 = handler2.server_manager.get_server_by_id(1).period_manager
        await handler2.server_manager.get_server_by_id(1).apply_schema_bundle(PERIOD_EVENTS)
        self.assertEqual(pm2.open["map"].id, second)                        # the NEWEST one goes on
        stale = self.repo.periods[first]
        self.assertEqual(stale["ended_at"], self.repo.periods[second]["started_at"])
        self.assertTrue(stale["data"]["replaced"])
        self.assertEqual(self.awards(first, "best_killer"), [("best_killer", A, 1, 2.0), ("best_killer", B, 2, 1.0)])


class PeriodWithoutEntityTests(PeriodBase):
    async def test_a_daily_period_has_no_scope_entity(self):
        day = self.pm.open["day"]                                            # opened by the startup tick
        self.assertIsNone(self.repo.periods[day.id]["scope_entity_id"])
        await self.c.push_events(death(None, A, C), death(None, A, B), death(None, B, C))
        await self.pm.tick(day.started_at + timedelta(days=1, minutes=1))
        self.assertEqual(self.repo.periods[day.id]["ended_at"], day.started_at + timedelta(days=1))
        self.assertEqual(self.awards(day.id), [("daily_killer", A, 1, 2.0)])
        self.assertEqual(self.pm.open["day"].started_at, day.started_at + timedelta(days=1))

    async def test_an_event_period_without_scope_role(self):
        await self.c.push_events({"name": "round_start", "data": {}}, death(None, B, C), {"name": "round_over", "data": {}})
        rid = max(p["id"] for p in self.repo.periods.values() if p["kind"] == "round")
        self.assertIsNone(self.repo.periods[rid]["scope_entity_id"])
        self.assertEqual(self.awards(rid), [("round_killer", B, 1, 1.0)])

    async def test_after_a_downtime_a_window_ends_with_its_own_window(self):
        day = self.pm.open["day"]
        await self.pm.tick(day.started_at + timedelta(days=3, hours=5))     # the daemon was down for 3 days
        period = self.repo.periods[day.id]
        self.assertEqual(period["ended_at"], day.started_at + timedelta(days=1))
        self.assertEqual(period["data"]["duration_seconds"], 86400)
        self.assertEqual(self.pm.open["day"].started_at, day.started_at + timedelta(days=3))


class WindowTests(unittest.TestCase):
    def test_weeks_start_on_monday(self):
        monday = datetime(2026, 10, 26)
        for offset in range(7):
            moment = monday + timedelta(days=offset, hours=13)
            with self.subTest(day=moment.strftime("%a")):
                self.assertEqual(window_start(moment, 7), monday)
        self.assertEqual(window_start(datetime(2026, 11, 2, 0, 0), 7), datetime(2026, 11, 2))
        self.assertEqual(window_start(datetime(1970, 1, 1), 7), datetime(1969, 12, 29))     # before the anchor too

    def test_days_are_calendar_days(self):
        self.assertEqual(window_start(datetime(2026, 10, 29, 23, 59), 1), datetime(2026, 10, 29))
        self.assertEqual(window_start(datetime(2026, 10, 30, 0, 0), 1), datetime(2026, 10, 30))


class CloseWritesOnlyUnflushedRowsTests(PeriodBase):
    async def test_a_close_writes_only_what_no_flush_wrote_and_the_table_holds_it_all(self):
        """
        The rows a flush wrote are in the table with the same values: a close rewriting every one of them (players
        x tracked stats, for a week) held the server's flush lock for nothing.
        """
        pid = await self.play_a_map()                       # Alice kills Carl twice, Bob kills him once
        await self.server.flush()
        written = {}
        close = self.repo.close_period

        def spy(period_id, ended_at, data, stats, infos, players, awards, breakdown_type_id=None):
            written[period_id] = (stats, infos, players)
            return close(period_id, ended_at, data, stats, infos, players, awards, breakdown_type_id)

        self.repo.close_period = spy
        await self.c.push_events(death(None, B, C))         # after the flush: Alice does not move
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})

        player_type = self.server.entity_manager.player_entity_type
        ids = {uid: player_type.get_entity_by_targetname(uid).id for uid in (A, B, C)}
        stats, _infos, players = written[pid]
        self.assertTrue(stats)
        moved = {row[1] for row in stats}
        self.assertTrue({ids[B], ids[C]} <= moved)          # and the weapon's own kills
        self.assertNotIn(ids[A], moved)
        self.assertEqual(players, [])                       # all three were written by the flush already
        kills = player_type.stats["kills"].id
        self.assertEqual((self.repo.period_stats[(pid, ids[A], kills)], self.repo.period_stats[(pid, ids[B], kills)]),
                         (2.0, 2.0))
        self.assertEqual(self.awards(pid, "best_killer"), [("best_killer", A, 1, 2.0), ("best_killer", B, 2, 2.0)])
        self.assertEqual({player for p, player in self.repo.period_players if p == pid}, set(ids.values()))


if __name__ == "__main__":
    unittest.main()
