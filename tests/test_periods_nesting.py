"""
Super and sub periods (issue #78): a period nests in the open period of the nearest higher level, the order periods open
in, a super that closes before its sub, restarts. And what an open period keeps: every stat (counter, value before and
after), every info, and the players who played in it.
"""
import logging
from datetime import timedelta

from tests.test_integration import FakeGameServer, death, A, B, C
from tests.test_periods_awards import PERIOD_EVENTS, PeriodBase, award, period_type

D, E, F = "76561198000000004", "76561198000000005", "76561198000000006"

NESTING_EVENTS = {
    "entity_types": PERIOD_EVENTS["entity_types"],
    "events": [*PERIOD_EVENTS["events"],
               {"event_name": "event_start", "event_displayname": "Event start"},
               {"event_name": "event_end", "event_displayname": "Event end"},
               {"event_name": "vote_start", "event_displayname": "Vote start"},
               {"event_name": "vote_end", "event_displayname": "Vote end"}],
    "stats": [{"entity_type": "player", "stat_key": "rank_name", "display_name": "Rank",
               "value_config": {"type": "string", "initial": "none", "period_tracked": True}}],
    "infos": [{"entity_type": "player", "info_key": "last_victim", "display_name": "Last victim", "value_config": {
        "type": "string", "initial": "", "events": {"player_death": {"role": "attacker", "absolute": "victim.target_name"}}}}],
}


def leveled(level, *args, **kwargs):
    return {**period_type(*args, **kwargs), "level": level}


class NestingBase(PeriodBase):
    # listed narrowest first on purpose: the order periods open in must come from the levels, not from this list
    PERIOD_TYPES = [leveled(10, "map", "map_start", "map_end", "map"), leveled(30, "day", interval_days=1),
                    leveled(40, "week", interval_days=7), leveled(20, "event", "event_start", "event_end"),
                    period_type("round", "round_start", "round_over")]                   # no level: not nested
    AWARDS = [award("best_killer", "kills")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.server.apply_schema_bundle(NESTING_EVENTS)

    async def restart(self):
        """A second daemon on the same database (the first one has flushed everything)."""
        handler = await self.make_handler(self.repo)
        server = handler.server_manager.get_server_by_id(1)
        await server.apply_schema_bundle(PERIOD_EVENTS)
        await server.apply_schema_bundle(NESTING_EVENTS)
        return handler, server

    def parent(self, period_id):
        return self.repo.periods[period_id]["parent_id"]

    async def start(self, kind, **data):
        await self.c.push_events({"name": {"map": "map_start", "event": "event_start", "round": "round_start", "vote": "vote_start"}[kind],
                                  "data": data})
        return self.pm.open[kind].id


class SuperPeriodTests(NestingBase):
    async def test_the_day_nests_in_the_week_whatever_order_the_types_are_listed_in(self):
        week, day = self.pm.open["week"], self.pm.open["day"]                      # opened by the startup tick
        self.assertIsNone(self.parent(week.id))
        self.assertEqual((self.parent(day.id), day.parent_id), (week.id, week.id))

    async def test_a_map_nests_in_the_event_while_it_runs_and_in_the_day_otherwise(self):
        day = self.pm.open["day"].id
        first = await self.start("map", map="ze_a")
        self.assertEqual(self.parent(first), day)
        event = await self.start("event")
        self.assertEqual(self.parent(event), day)                                  # the running map is not wider than the event
        self.assertEqual(self.parent(first), day)                                  # and keeps the super it started in
        second = await self.start("map", map="ze_b")                               # map_end was missed: ze_a is replaced
        self.assertEqual(self.parent(second), event)
        await self.c.push_events({"name": "event_end", "data": {}})
        third = await self.start("map", map="ze_c")
        self.assertEqual(self.parent(third), day)
        self.assertEqual(sorted(p["id"] for p in self.repo.periods.values() if p["parent_id"] == event), [second])

    async def test_a_sub_period_keeps_the_super_it_started_in(self):
        old_day = self.pm.open["day"]
        game = await self.start("map", map="ze_a")
        await self.pm.tick(old_day.started_at + timedelta(days=1, minutes=1))      # midnight during the map
        new_day = self.pm.open["day"]
        self.assertEqual(self.parent(new_day.id), self.pm.open["week"].id)
        self.assertIsNotNone(self.repo.periods[old_day.id]["ended_at"])
        self.assertEqual(self.parent(game), old_day.id)                            # the map started in the old day
        self.assertEqual(self.parent(await self.start("map", map="ze_b")), new_day.id)

    async def test_a_type_without_a_level_is_never_nested(self):
        rnd = await self.start("round")
        self.assertIsNone(self.parent(rnd))
        game = await self.start("map", map="ze_a")
        self.assertEqual(self.parent(game), self.pm.open["day"].id)                # not the round: it has no level

    async def test_nothing_wider_is_open(self):
        await self.pm.close_period("week", self.pm.open["week"].started_at + timedelta(days=7))
        await self.pm.close_period("day", self.pm.open["day"].started_at + timedelta(days=1))
        self.assertIsNone(self.parent(await self.start("event")))

    async def test_two_open_types_on_the_same_level_the_newest_is_the_super(self):
        self.pm.types["vote"] = self.pm.types["event"].__class__(**{**vars(self.pm.types["event"]), "kind": "vote",
                                                                 "open_event": "vote_start", "close_event": "vote_end"})
        await self.start("event")
        vote = await self.start("vote")
        self.assertEqual(self.parent(await self.start("map", map="ze_a")), vote)

    async def test_the_super_survives_a_restart(self):
        event = await self.start("event")
        game = await self.start("map", map="ze_a")
        _handler2, server2 = await self.restart()
        pm2 = server2.period_manager
        self.assertEqual((pm2.open["map"].id, pm2.open["map"].parent_id), (game, event))
        await pm2.close_period("map", pm2.open["map"].started_at + timedelta(minutes=20))
        self.assertEqual(pm2.super_period(pm2.types["map"]).id, event)            # the resumed event is still the super


class TrackingBase(NestingBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.players = self.server.entity_manager.player_entity_type

    def entity_id(self, target, type_code="player"):
        type_id = self.server.entity_manager.get_entity_type(code=type_code).id
        return self.repo.entities[(type_id, target)]

    def stat_row(self, period_id, target, key):
        """(counter, value before, value after) of one player stat in pulsestats_period_stats."""
        k = (period_id, self.entity_id(target), self.players.stats[key].id)
        return (self.repo.period_stats[k], *self.repo.period_values[k]) if k in self.repo.period_stats else None

    def info_row(self, period_id, target, key):
        return self.repo.period_infos.get((period_id, self.entity_id(target), self.players.infos[key].id))

    def played(self, period_id):
        names = {eid: t for (_, t), eid in self.repo.entities.items()}
        return sorted(names[p] for pid, p in self.repo.period_players if pid == period_id)

    async def push(self, **push):
        reply = await self.c.request({"method": "push", "push": push})
        self.assertTrue(reply["success"], reply)


class EveryStatTests(TrackingBase):
    async def test_a_tracked_stat_is_counted_in_every_open_period_not_only_the_award_ones(self):
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C), death(None, A, B))
        await self.server.flush()
        for period_id in (game, self.pm.open["day"].id, self.pm.open["week"].id):
            with self.subTest(period=self.repo.periods[period_id]["kind"]):
                self.assertEqual(self.stat_row(period_id, A, "kills"), (2.0, 0, 2))
                self.assertEqual(self.stat_row(period_id, C, "deaths"), (1.0, 0, 1))       # no award reads deaths
                counter, before, after = self.stat_row(period_id, A, "skill")
                self.assertEqual((before + counter, after > before), (after, True))         # skill 1000 -> 10xx
        weapon = (game, self.entity_id("ak47", "weapon"), self.server.entity_manager.get_entity_type(code="weapon").stats["kills"].id)
        self.assertEqual(self.repo.period_stats[weapon], 2.0)                                # other entity types too

    async def test_a_text_stat_keeps_its_values_without_a_counter(self):
        game = await self.start("map", map="ze_a")
        for rank in ("silver", "gold"):
            await self.push(type="entity_stat", entity_type="player", target_name=A, stat_key="rank_name", operation="absolute", value=rank)
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.stat_row(game, A, "rank_name"), (0.0, "none", "gold"))

    async def test_a_plugin_push_counts_and_an_admin_edit_does_not(self):
        game = await self.start("map", map="ze_a")
        await self.push(type="entity_stat", entity_type="player", target_name=A, stat_key="kills", operation="increment", value=3)
        reply = await self.c.request({"method": "edit", "edit": {"type": "entity", "entity_type": "player", "target_name": A,
                                                                  "stats": {"kills": 50, "deaths": 7}}})
        self.assertTrue(reply["success"], reply)
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "kills"), (3.0, 0, 3))
        self.assertIsNone(self.stat_row(game, A, "deaths"))

    async def test_infos_keep_the_value_before_and_after(self):
        game = await self.start("map", map="ze_a")
        for team in ("ct", "t", "ct", "t"):
            await self.push(type="info", entity_type="player", target_name=A, info_key="current_team", value=team)
        await self.server.flush()
        self.assertEqual(self.info_row(game, A, "current_team"), ("", "t"))
        self.assertEqual(self.info_row(self.pm.open["week"].id, A, "current_team"), ("", "t"))
        self.assertIsNone(self.info_row(game, B, "current_team"))                  # Bob's team never changed

    async def test_an_info_set_by_an_event_rule(self):
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C), death(None, A, B))
        await self.server.flush()
        self.assertEqual(self.info_row(game, A, "last_victim"), ("", B))

    async def test_nothing_is_kept_outside_a_period(self):
        for kind in ("week", "day"):
            await self.pm.close_period(kind, self.pm.open[kind].started_at + timedelta(days=7))
        rows = len(self.repo.period_stats)
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        self.assertEqual(len(self.repo.period_stats), rows)


def kill_counter(key, **flags):
    """A player stat Alice's kills increment, with the given flags (is_leaderboard) and value_config keys (period_tracked)."""
    value_config = {"type": "int", "initial": 0, "events": {"player_death": {"role": "attacker", "increment": 1}}}
    if "period_tracked" in flags:
        value_config["period_tracked"] = flags.pop("period_tracked")
    return {"entity_type": "player", "stat_key": key, "display_name": key, "value_config": value_config, **flags}


class TrackedStatsTests(TrackingBase):
    """value_config.period_tracked: which stats the periods keep (main and ranked ones by default, award ones always)."""

    async def register(self, *stats):
        counts, errors = await self.server.apply_schema_bundle({"stats": list(stats)})
        self.assertEqual(errors, [])
        return counts

    async def test_by_default_only_the_main_and_ranked_stats_are_kept(self):
        await self.register(kill_counter("quiet"), kill_counter("ranked", is_leaderboard=True),
                            kill_counter("main", is_leaderboard=True, is_main=True))
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        self.assertIsNone(self.stat_row(game, A, "quiet"))
        self.assertEqual(self.stat_row(game, A, "ranked"), (1.0, 0, 1))
        self.assertEqual(self.stat_row(game, A, "main"), (1.0, 0, 1))

    async def test_a_stat_opts_in_or_out(self):
        await self.register(kill_counter("followed", period_tracked=True),
                            kill_counter("ranked_only", is_leaderboard=True, period_tracked=False))
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        for period_id in (game, self.pm.open["day"].id, self.pm.open["week"].id):
            self.assertEqual(self.stat_row(period_id, A, "followed"), (1.0, 0, 1))
            self.assertIsNone(self.stat_row(period_id, A, "ranked_only"))

    async def test_a_stat_an_award_reads_is_always_kept(self):
        await self.register(kill_counter("frags"), kill_counter("refused", period_tracked=False))
        with self.assertLogs("PeriodManager", logging.WARNING) as logs:
            self.pm.apply_award_definition(award("fragger", "frags + refused"))
        self.assertTrue(any("refused" in line and "period_tracked: false" in line for line in logs.output), logs.output)
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C), death(None, A, B))
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.stat_row(game, A, "frags"), (2.0, 0, 2))
        self.assertEqual(self.stat_row(game, A, "refused"), (2.0, 0, 2))
        self.assertEqual(self.awards(game, "fragger"), [("fragger", A, 1, 4.0)])

    async def test_an_untracked_change_still_makes_a_participant_and_a_player(self):
        await self.register(kill_counter("quiet"))
        game = await self.start("map", map="ze_a")
        await self.push(type="entity_stat", entity_type="player", target_name=E, stat_key="quiet",
                        operation="increment", value=2)                         # Eve is not even connected
        self.assertIn(self.entity_id(E), self.pm.open["map"].meta)                # counted in data.participants
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertIsNone(self.stat_row(game, E, "quiet"))
        self.assertIn(E, self.played(game))

    async def test_the_flag_changes_with_the_definition(self):
        await self.register(kill_counter("quiet"))
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.register(kill_counter("quiet", period_tracked=True))           # the panel's stat editor
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "quiet"), (1.0, 1, 2))           # from the change it was kept for

    async def test_a_bad_flag_is_refused(self):
        counts, errors = await self.server.apply_schema_bundle({"stats": [
            {**kill_counter("maybe"), "value_config": {"type": "int", "initial": 0, "period_tracked": "yes"}},
            {"entity_type": "player", "stat_key": "ratio", "display_name": "Ratio",
             "value_config": {"type": "float", "initial": 0, "formula": "stats.kills / 2", "period_tracked": True}},
        ]})
        self.assertEqual(counts["stats"], 0)
        self.assertIn("must be true, false or absent", errors[0])
        self.assertIn("derived stat", errors[1])


class TrackAllStatsTests(TrackingBase):
    """ServerConfig_Default.PeriodTrackAllStats: keep every countable stat, as servers did before the flag."""

    async def register(self, *stats):
        counts, errors = await self.server.apply_schema_bundle({"stats": list(stats)})
        self.assertEqual(errors, [])
        return counts

    async def test_it_keeps_a_stat_the_default_would_not(self):
        await self.register(kill_counter("quiet"))
        self.server.config.set_override("PeriodTrackAllStats", True)
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        for period_id in (game, self.pm.open["day"].id, self.pm.open["week"].id):
            self.assertEqual(self.stat_row(period_id, A, "quiet"), (1.0, 0, 1))

    async def test_it_still_obeys_a_stat_that_says_never(self):
        # `period_tracked: false` is written stat by stat, so it says what somebody decided about THAT stat
        await self.register(kill_counter("quiet"), kill_counter("refused", period_tracked=False))
        self.server.config.set_override("PeriodTrackAllStats", True)
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "quiet"), (1.0, 0, 1))
        self.assertIsNone(self.stat_row(game, A, "refused"))

    async def test_a_derived_stat_is_never_kept_under_it(self):
        counts, errors = await self.server.apply_schema_bundle({"stats": [
            kill_counter("kills_now"),
            {"entity_type": "player", "stat_key": "ratio", "display_name": "Ratio",
             "value_config": {"type": "float", "initial": 0, "formula": "stats.kills_now * 2"}},
        ]})
        self.assertEqual(errors, [])
        self.assertEqual(counts["stats"], 2)
        self.server.config.set_override("PeriodTrackAllStats", True)
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "kills_now"), (1.0, 0, 1))
        self.assertIsNone(self.stat_row(game, A, "ratio"))

    async def test_off_is_the_default_and_changing_it_applies_live(self):
        await self.register(kill_counter("quiet"))
        self.assertIs(self.server.config.get("PeriodTrackAllStats", False), False)
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))                      # not kept
        self.server.config.set_override("PeriodTrackAllStats", True)
        await self.c.push_events(death(None, A, C))                      # kept from here on
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "quiet"), (1.0, 1, 2))


class PlayersTests(TrackingBase):
    async def test_who_plays_in_a_period(self):
        game = await self.start("map", map="ze_a")                                  # Alice, Bob and Carl are online
        await self.c.connect_player(D, "Dave", 4)                                   # connects during the map
        await self.c.push_events(death(None, E, A))                                 # Eve is not connected: a late event
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.c.connect_player(F, "Fred", 6)                                   # after the map
        await self.server.flush()
        self.assertEqual(self.played(game), sorted([A, B, C, D, E]))
        self.assertEqual(self.played(self.pm.open["day"].id), sorted([A, B, C, D, E, F]))
        self.assertEqual(self.repo.periods[game]["data"]["players"], 5)

    async def test_a_player_who_connects_plays_even_without_a_stat_change(self):
        game = await self.start("map", map="ze_a")
        self.server.config.set_overrides({"MinPlayers": 64})                       # no stat rule runs: only the connect counts
        await self.c.connect_player(D, "Dave", 4)
        await self.server.flush()
        self.assertIn(D, self.played(game))
        self.assertFalse(any(e == self.entity_id(D) for (p, e, _s) in self.repo.period_stats if p == game))

    async def test_a_bot_does_not_play_unless_bots_are_players(self):
        await self.c.connect_player("BOT_Ricky", "Ricky", 9, bot=True)
        game = await self.start("map", map="ze_a")
        await self.server.flush()
        self.assertEqual(self.played(game), sorted([A, B, C]))


class SafetyTests(TrackingBase):
    async def test_a_restart_resumes_counters_values_infos_and_players(self):
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_team", value="ct")
        await self.server.flush()
        before = self.pm.open["map"]
        handler2, server2 = await self.restart()
        resumed = server2.period_manager.open["map"]
        self.assertEqual((resumed.id, resumed.counters, resumed.values, resumed.infos, resumed.players),
                         (game, before.counters, before.values, before.infos, before.players))
        # the value before the first change survives the restart
        c2 = await FakeGameServer.connect(handler2.server.bound_port)
        self.addAsyncCleanup(c2.close)
        await c2.connect_player(A, "Alice", 1)
        await c2.connect_player(C, "Carl", 3)
        await c2.push_events(death(None, A, C))
        await c2.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.stat_row(game, A, "kills"), (2.0, 0, 2))
        self.assertEqual(self.info_row(game, A, "current_team"), ("", "ct"))

    async def test_a_failed_flush_keeps_values_infos_and_players(self):
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_team", value="ct")
        good = self.repo.write_batch
        self.repo.write_batch = lambda batch: (_ for _ in ()).throw(RuntimeError("db down"))
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = good
        await self.server.flush()
        self.assertEqual(self.stat_row(game, A, "kills"), (1.0, 0, 1))
        self.assertEqual(self.info_row(game, A, "current_team"), ("", "ct"))
        self.assertEqual(self.played(game), sorted([A, B, C]))

    async def test_a_failed_close_keeps_everything_for_the_retry(self):
        game = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C))
        good = self.repo.close_period
        self.repo.close_period = lambda *args: (_ for _ in ()).throw(RuntimeError("database restarted"))
        with self.assertLogs("PeriodManager", logging.ERROR):
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.repo.close_period = good
        await self.pm.tick()
        self.assertIsNotNone(self.repo.periods[game]["ended_at"])
        self.assertEqual(self.stat_row(game, A, "kills"), (1.0, 0, 1))
        self.assertEqual(self.played(game), sorted([A, B, C]))


class RetentionTests(TrackingBase):
    """PeriodCleanupTimeDays: the details of periods that ended long ago go, the periods and their awards stay."""

    async def test_old_period_details_are_deleted_and_the_awards_kept(self):
        old = await self.start("map", map="ze_a")
        await self.c.push_events(death(None, A, C), {"name": "map_end", "data": {"map": "ze_a"}})
        recent = await self.start("map", map="ze_b")
        await self.c.push_events(death(None, B, C), {"name": "map_end", "data": {"map": "ze_b"}})
        await self.server.flush()
        self.repo.periods[old]["ended_at"] -= timedelta(days=91)                    # PeriodCleanupTimeDays is 90 by default
        has_rows = lambda pid: (any(k[0] == pid for k in self.repo.period_stats), any(p == pid for p, _ in self.repo.period_players))
        self.assertEqual(has_rows(old), (True, True))
        await self.handler.run_cleanup()
        self.assertEqual(has_rows(old), (False, False))
        self.assertEqual(has_rows(recent), (True, True))
        self.assertEqual(has_rows(self.pm.open["week"].id), (True, True))         # an open period is never touched
        self.assertEqual(self.awards(old, "best_killer"), [("best_killer", A, 1, 1.0)])
        self.assertEqual(self.repo.periods[old]["data"]["players"], 3)

    async def test_infos_go_too_and_zero_keeps_everything(self):
        game = await self.start("map", map="ze_a")
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_team", value="ct")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.repo.periods[game]["ended_at"] -= timedelta(days=400)
        self.handler._period_cleanup_days = 0
        await self.handler.run_cleanup()
        self.assertIsNotNone(self.info_row(game, A, "current_team"))
        self.handler._period_cleanup_days = 365
        await self.handler.run_cleanup()
        self.assertIsNone(self.info_row(game, A, "current_team"))
        self.assertEqual(self.played(game), [])
