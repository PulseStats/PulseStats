"""
The start hold (#736): at a server start pulsestats_core holds its event queue for sm_pulsestats_start_hold seconds.

What the daemon does with it:
- released, the held events arrive after the sessions of the players who joined meanwhile (their pushes are not held),
  carrying their own older times: the map period starts when the map did, and those players are in it;
- dropped, nothing of the startup map arrives: the next map's map_start opens the only map period, and the startup
  map has no `played`;
- a team change a held event makes is timed from when it was played (the push's `sent_at` against the event's
  `time`), within the visit, the span it closes and the ranking pause - not from the release, which took up to the
  whole hold off the first team span of everybody who joined during it.

The plugin half (when the hold starts, what it holds, the drop at the next map) is tests/test_plugin_contract.py and
a local game server: nothing here runs pulsestats_core.
"""
import math
import time

from pulsestats.api.game.Request import _event_lag
from pulsestats.utils.common import from_unix
from tests.test_integration import A, B, C
from tests.test_periods_awards import PeriodBase

TEAM_EVENTS = {
    "events": [{"event_name": "player_team", "event_displayname": "Team", "roles": {"player": "player"}}],
    "infos": [{"entity_type": "player", "info_key": "current_team", "display_name": "Team", "value_config": {
        "type": "string", "initial": "", "events": {"player_team": {"role": "player", "absolute": "event.team"}}}}],
    "stats": [{"entity_type": "player", "stat_key": "humans_time", "display_name": "Humans", "value_config": {
        "type": "int", "initial": 0, "period_tracked": True, "events": {"player_team_time": {
            "increment": [{"if": "event.team == 'humans'", "then": "event.seconds"}]}}}}],
}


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


class EventLagTests(PeriodBase):
    def test_the_lag_is_read_on_the_game_servers_clock_and_never_overstated(self):
        self.assertEqual(_event_lag(1000, 992), 7.0)        # whole seconds: played by the end of second 992 at the latest
        self.assertEqual(_event_lag(1000, 999), 0.0)        # sent as it happened (the second rolled over meanwhile)
        self.assertEqual(_event_lag(1000, 1000), 0.0)
        self.assertEqual(_event_lag(1000, 1005), 0.0)       # a time after the push: not a lag
        self.assertEqual(_event_lag(1601, 1000), 600.0)     # MAX_PAUSE_LAG_SECONDS, the bound of a pause's own time
        self.assertEqual(_event_lag(1602, 1000), 0.0)       # beyond: a clock step looks the same, processing time
        for sent_at, played in ((None, 992), (1000, None), (True, 992), ("1000", 992), (1000, math.nan),
                                (math.inf, 992)):
            self.assertEqual(_event_lag(sent_at, played), 0.0, (sent_at, played))


class HeldTeamChangeTests(PeriodBase):
    """
    #736: the team changes of the players who join during the start hold reach the daemon with the release, up to
    sm_pulsestats_start_hold seconds after they happened. Timed from the processing, the first span of each of them
    lost that much (map period humans_time 16/16/6 instead of 20/19/8 on a local server), and a player infected
    before the release had no humans_time at all in the first round.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.server.apply_schema_bundle(TEAM_EVENTS)
        self.session = self.server.player_manager.sessions[A]
        # the visit began a minute ago: the bound of the visit is not what these tests are about (except the one)
        self.session.connected_at -= 60
        self.spans = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, *args, **kwargs):
            if name == "player_team_time":
                self.spans.append((data["player"], data["team"], data["seconds"]))
            return await original(name, data, *args, **kwargs)

        self.server.event_manager.fire_builtin = spy

    async def push(self, *events, sent_at=None):
        push = {"type": "event", "events": list(events)}
        if sent_at is not None:
            push["sent_at"] = sent_at
        reply = await self.c.request({"method": "push", "push": push})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["errors"], [], reply)

    def team(self, seq, played, team, player=A):
        return {"name": "player_team", "seq": seq, "time": played, "data": {"player": player, "team": team}}

    async def test_a_held_team_change_is_timed_from_when_it_was_played(self):
        now = int(time.time())
        await self.push({"name": "round_start", "seq": 1, "time": now - 10, "data": {}},
                        self.team(2, now - 8, "humans"), sent_at=now)
        round_period = self.pm.open["round"]
        # 8 s in the queue, one taken off for the whole seconds: the span began 7 s before it was processed
        self.assertAlmostEqual(time.monotonic() - self.session.team_since, 7.0, delta=0.5)
        await self.push(self.team(3, now, "zombies"), sent_at=now)              # infected as the hold ends
        self.assertEqual(self.spans, [(A, "humans", 7)])
        self.assertEqual(self.stat("player", A, "humans_time"), 7)
        alice = self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(A)
        stat_id = alice.type.stats["humans_time"].id
        self.assertEqual(round_period.counters.get((alice.id, stat_id)), 7)     # counted in the first round, too

    async def test_without_sent_at_a_team_change_is_timed_from_the_processing_as_before(self):
        now = int(time.time())
        await self.push(self.team(1, now - 8, "humans"))                       # a pulsestats_core from before
        self.assertLess(time.monotonic() - self.session.team_since, 0.5)
        await self.push(self.team(2, now, "zombies"))
        self.assertEqual(self.spans, [(A, "humans", 0)])

    async def test_a_direct_team_push_happens_now(self):
        reply = await self.c.request({"method": "push", "push": {
            "type": "info", "entity_type": "player", "target_name": A, "info_key": "current_team", "value": "humans"}})
        self.assertTrue(reply["success"], reply)
        self.assertLess(time.monotonic() - self.session.team_since, 0.5)

    async def test_never_before_the_visit_began(self):
        self.session.connected_at = time.monotonic() - 3                       # joined 3 s ago
        now = int(time.time())
        await self.push(self.team(1, now - 30, "humans"), sent_at=now)          # a time from before they joined
        self.assertEqual(self.session.team_since, self.session.connected_at)

    async def test_never_before_the_span_it_closes_and_never_in_the_future(self):
        now = int(time.time())
        await self.push(self.team(1, now, "humans"), sent_at=now)
        self.session.team_since -= 5                                            # humans for 5 s
        opened = self.session.team_since
        await self.push(self.team(2, now - 30, "zombies"), sent_at=now)          # an older time than that span
        self.assertEqual(self.spans, [(A, "humans", 0)])                        # closed where it began, not before
        self.assertEqual(self.session.team_since, opened)
        await self.push(self.team(3, now + 30, "humans"), sent_at=now)          # a time after the push
        self.assertLessEqual(self.session.team_since, time.monotonic())
        self.assertEqual(self.spans[-1][1:], ("zombies", 5))                    # the 5 s since `opened`, no more

    async def test_never_before_the_ranking_pause_began_or_ended(self):
        pm = self.server.player_manager
        now = int(time.time())
        mono = time.monotonic()
        # paused 20 s ago for 10 s: a team change played 30 s ago starts at the resume
        pm.pause_sessions(mono - 20)
        pm.resume_sessions(mono - 10)
        await self.push(self.team(1, now - 30, "humans"), sent_at=now)
        self.assertAlmostEqual(self.session.team_since, mono - 10, delta=0.01)
        self.assertEqual(self.session.team_totals(time.monotonic()), {"humans": 10})

        # paused again 4 s ago, still on: a change played 8 s ago starts when it began, and adds nothing meanwhile
        pm.pause_sessions(time.monotonic() - 4)
        paused_at = self.session.paused_since
        await self.push(self.team(2, int(time.time()) - 8, "zombies"), sent_at=int(time.time()))
        self.assertEqual(self.session.team_since, paused_at)
        self.assertEqual(self.spans[-1][1:], ("humans", 6))                     # 10 s, then 4 s of it were paused
        self.assertEqual(self.session.team_totals(time.monotonic()).get("zombies"), 0)

    async def test_several_changes_of_one_player_in_one_push_follow_each_other(self):
        self.session.connected_at = time.monotonic() - 30
        now = int(time.time())
        await self.push(self.team(1, now - 9, "humans"), self.team(2, now - 5, "zombies"),
                        self.team(3, now - 2, "humans"), sent_at=now)             # lags 8, 4 and 1
        # each span ends where the next begins, in the order they were played, and together they are the 8 s since
        # the first: no overlap, no gap
        self.assertEqual(self.spans, [(A, "humans", 4), (A, "zombies", 3)])
        open_span = time.monotonic() - self.session.team_since
        self.assertAlmostEqual(open_span, 1.0, delta=0.5)
        self.assertAlmostEqual(4 + 3 + open_span, 8.0, delta=0.5)

    async def test_a_lag_beyond_the_cap_counts_from_the_processing(self):
        # a game server clock stepped forward by half an hour while these waited: their lag says 1800 s
        self.session.connected_at = time.monotonic() - 8                       # joined during the hold
        now = int(time.time())
        await self.push(self.team(1, now - 1806, "humans"), self.team(2, now - 1803, "zombies"), sent_at=now)
        self.assertLess(time.monotonic() - self.session.team_since, 0.5)      # not the connection: as before sent_at
        self.assertEqual(self.spans, [(A, "humans", 0)])

    async def test_a_backlog_after_a_reconnection_stays_within_the_resumed_visit(self):
        self.session.connected_at = time.monotonic() - 5                       # resumed at the reconnection, 5 s ago
        now = int(time.time())
        # five minutes of queued changes: within the cap, they all fall before the resume, so the last one begins there
        await self.push(self.team(1, now - 300, "humans"), self.team(2, now - 200, "zombies"),
                        self.team(3, now - 100, "humans"), sent_at=now)
        self.assertEqual(self.session.team_since, self.session.connected_at)
        self.assertEqual([s for _p, _t, s in self.spans], [0, 0])
        self.assertEqual(self.session.team_totals(time.monotonic()), {"humans": 5, "zombies": 0})

    async def test_a_one_hour_backlog_after_a_reconnection_counts_from_the_processing(self):
        self.session.connected_at = time.monotonic() - 5
        now = int(time.time())
        await self.push(self.team(1, now - 3600, "humans"), self.team(2, now - 3000, "zombies"),
                        self.team(3, now - 100, "humans"), self.team(4, now - 50, "zombies"), sent_at=now)
        # beyond the cap the first two are processing time, and the later ones cannot go back before the span they close
        self.assertEqual([s for _p, _t, s in self.spans], [0, 0, 0])
        self.assertEqual(self.session.team, "zombies")
        self.assertLess(time.monotonic() - self.session.team_since, 0.5)
        visit = time.monotonic() - self.session.connected_at
        self.assertLessEqual(sum(self.session.team_totals(time.monotonic()).values()), visit)
