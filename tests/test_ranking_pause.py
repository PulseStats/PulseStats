"""
#753: the ranking pause of an event (sm_pulsestats_paused on the game server).

The plugin puts the pause in its event stream, a `ranking_pause` item, and flags every event it queued while it
was on (`"paused": true`). So:
  * what was queued before the pause counts, what was queued during it does not, however late either arrives and
    however often it is resent;
  * a paused event is state only: its info rules run, no stat rule, no stat a listener sets, no event log row,
    no period it opens or closes;
  * the daemon's own events follow the pause too, except the ones that carry seconds earned before it, whose
    seconds leave the pause out (sessions, states, teams);
  * the periods of an event (map, round) close when the pause starts, with no awards, and open again for what is being
    played when it ends; a calendar window that ends during the pause closes at its end;
  * a new connection is told the state by the first `push server`, an older plugin that never says ends it.
"""
import time
from datetime import timedelta
from types import SimpleNamespace

from pulsestats.player.PlayerManager import PlayerSession
from pulsestats.utils.common import from_unix, utcnow
from tests.test_integration import A, B, C, PACK, IntegrationBase, death
from tests.test_period_events import PeriodEventBase, leveled
from tests.test_periods_awards import award
from tests.test_web_api import WebBase


D = "76561198000000004"


def marker(seq, paused=True, at=None):
    """The `ranking_pause` item the core plugin queues when sm_pulsestats_paused changes."""
    item = {"name": "ranking_pause", "seq": seq, "data": {"paused": paused}}
    if at is not None:
        item["time"] = at
    return item


def paused(item):
    return {**item, "paused": True}


def server_push(**server):
    return {"method": "push", "push": {"type": "server", "server": {"max_players": 64, **server}}}


class PauseBase(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

    def kills(self, target=A):
        return self.stat("player", target, "kills")

    def broadcasts(self, event_name):
        return [message["message"] for notify in self.c.notified if notify["event"] == event_name
                for message in notify["notifications"]]


class PauseStreamTests(PauseBase):
    async def test_the_events_after_the_pause_count_nothing_and_the_ones_before_it_count(self):
        reply = await self.c.push_events(death(1, A, B), marker(2), paused(death(3, A, B)), paused(death(4, A, B)),
                                         marker(5, False), death(6, A, B))
        self.assertEqual(reply["data"]["errors"], [])
        self.assertEqual(reply["data"]["processed"], 6)
        self.assertEqual((self.kills(A), self.stat("player", B, "deaths")), (2, 2))
        self.assertEqual(self.server.last_seq, 6)
        # the event log has only what counted: the website rebuilds head-to-head numbers from it
        self.assertEqual([event.seq for event in self.logged(self.server.event_buffer)], [1, 6])
        self.assertFalse(self.server.ranking_paused)

    async def test_a_resend_keeps_each_event_on_its_side(self):
        await self.c.push_events(death(1, A, B), marker(2), paused(death(3, A, B)))
        self.assertTrue(self.server.ranking_paused)
        # the plugin did not get its reply: it reconnects and sends the same items again, then the rest
        again = await self.client()
        self.assertEqual(again.hello["last_seq"], 3)
        await again.request(server_push(ranking_paused=True))
        await again.connect_player(A, "Alice", userid=11)
        await again.connect_player(B, "Bob", userid=12)
        reply = await again.push_events(death(1, A, B), marker(2), paused(death(3, A, B)), paused(death(4, A, B)),
                                        marker(5, False), death(6, A, B))
        self.assertEqual((reply["data"]["duplicates"], reply["data"]["processed"]), (3, 3))
        self.assertEqual(self.kills(A), 2)

    async def test_a_paused_event_still_sets_the_state(self):
        await self.c.push_events(marker(1), paused({"name": "map_start", "seq": 2, "data": {"map": "ze_event_map"}}))
        self.assertEqual(self.server.entity.get_info_value("current_map"), "ze_event_map")
        self.assertEqual(self.server.entity.get_stat_value("map_started"), 0)

    async def test_a_listener_sets_no_stat_while_paused(self):
        round_start = next(event for event in PACK["events"] if event["event_name"] == "round_start")
        _counts, errors = await self.server.apply_schema_bundle({"events": [{**round_start, "listeners": [
            {"run": ["entity_manager.set_entity_stat('server', server, 'rounds_played', 'increment', 100)"]}]}]})
        self.assertEqual(errors, [])
        await self.c.push_events(marker(1), paused({"name": "round_start", "seq": 2, "data": {}}))
        self.assertEqual(self.server.entity.get_stat_value("rounds_played"), 0)
        await self.c.push_events(marker(3, False), {"name": "round_start", "seq": 4, "data": {}})
        self.assertEqual(self.server.entity.get_stat_value("rounds_played"), 100)

    async def test_a_pause_twice_is_one_pause(self):
        await self.c.push_events(marker(1))
        await self.c.push_events(marker(2))
        await self.c.request({"method": "ping"})
        self.assertEqual(len(self.broadcasts("ranking_pause")), 1)

    async def test_everybody_is_told_when_it_stops_and_when_it_resumes(self):
        await self.c.push_events(marker(1))
        await self.c.push_events(marker(2, False))
        await self.c.request({"method": "ping"})
        said = self.broadcasts("ranking_pause")
        self.assertEqual(len(said), 2, said)
        self.assertIn("Ranking paused for an event", said[0])
        self.assertIn("Ranking resumed", said[1])

    async def test_every_round_start_says_why_nothing_counts(self):
        """One message, for the reason that holds: an event, a stat pause by its name, the warmup, MinPlayers."""
        seq = iter(range(1, 99))

        async def said(**item):
            self.c.notified.clear()
            await self.c.push_events({"name": "round_start", "seq": next(seq), "data": {}, **item})
            answer = (await self.c.request({"method": "get", "get": {"type": "counting"}}))["data"]
            return self.broadcasts("round_start"), answer["reason"]

        self.assertEqual(await said(), ([], ""))
        messages, reason = await said(warmup=True)
        self.assertEqual((len(messages), reason), (1, "warmup"))
        self.assertIn("warmup", messages[0])
        self.assertEqual(await said(), ([], ""))                       # it ended with the first event after it

        self.server.config.set_override("MinPlayers", 10)
        messages, reason = await said()
        self.assertEqual((len(messages), reason), (1, "min_players"))
        self.assertIn("/10", messages[0])

        manager = self.server.period_manager
        real, manager.active_pause = manager.active_pause, lambda: (SimpleNamespace(name="Mako night"), None)
        messages, reason = await said(warmup=True)
        self.assertEqual((len(messages), reason), (1, "stat_pause"))
        self.assertIn("Mako night", messages[0])

        await self.c.push_events(marker(next(seq)))
        messages, reason = await said(paused=True)
        self.assertEqual((len(messages), reason), (1, "event"))
        self.assertIn("paused for an event", messages[0])
        manager.active_pause = real

    async def test_the_command_says_the_warmup_itself(self):
        async def reason(**get):
            return (await self.c.request({"method": "get", "get": {"type": "counting", **get}}))["data"]["reason"]
        self.assertEqual([await reason(warmup=True), await reason(), await reason(warmup=False)], ["warmup", "warmup", ""])

    async def test_the_min_players_notice_does_not_repeat_the_pause(self):
        self.server.config.set_override("MinPlayers", 10)
        await self.c.push_events({"name": "round_start", "seq": 1, "data": {}})
        await self.c.request({"method": "ping"})
        self.assertEqual(len(self.broadcasts("round_start")), 1)       # what MinPlayers says, as before
        self.c.notified.clear()
        await self.c.push_events(marker(2), paused({"name": "round_start", "seq": 3, "data": {}}))
        await self.c.request({"method": "ping"})
        said = self.broadcasts("round_start")
        self.assertEqual(len(said), 1)                                 # the pause, and not MinPlayers on top
        self.assertNotIn("more needed", said[0])

    async def test_a_trigger_and_a_direct_stat_push_change_nothing_while_paused(self):
        await self.c.push_events(marker(1))
        reply = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                                                      "data": {"attacker": A, "victim": B}}})
        self.assertEqual(reply["data"]["changes"], [])
        reply = await self.c.request({"method": "push", "push": {
            "type": "entity_stat", "entity_type": "player", "target_name": A, "stat_key": "kills",
            "operation": "increment", "value": 5}})
        self.assertEqual(reply["data"], {"ignored": "paused"})
        self.assertEqual(self.kills(A), 0)


class PausedBuiltinsTests(PauseBase):
    async def test_a_join_during_the_pause_counts_no_connection_and_is_told(self):
        await self.c.push_events(marker(1))
        self.c.notified.clear()
        await self.c.connect_player(C, "Carl", userid=13)
        await self.c.request({"method": "ping"})
        self.assertEqual(self.stat("player", C, "connections"), 0)
        told = [message for notify in self.c.notified if notify["event"] == "player_connect"
                for message in notify["notifications"]]
        self.assertEqual([(message["recipient"], message["target_name"]) for message in told], [("player", C)])
        self.assertIn("The ranking is paused", told[0]["message"])
        # after it, a join counts again and is not told anything
        await self.c.push_events(marker(2, False))
        self.c.notified.clear()
        await self.server.player_manager.remove_player(C)
        await self.c.connect_player(C, "Carl", userid=13)
        await self.c.request({"method": "ping"})
        self.assertEqual(self.stat("player", C, "connections"), 1)
        self.assertEqual([m for n in self.c.notified if n["event"] == "player_connect" for m in n["notifications"]], [])

    async def test_the_playtime_leaves_the_pause_out(self):
        session = self.server.player_manager.sessions[A]
        session.connected_at = session.state_since = time.monotonic() - 100      # on the server for 100 s
        session.state_paused = 0.0
        # paused 60 s ago (the time of the plugin's marker), resumed now: 40 s of play
        await self.c.push_events(marker(1, at=time.time() - 60), marker(2, False))
        await self.server.player_manager.remove_player(A)
        self.assertAlmostEqual(self.stat("player", A, "playtime"), 40, delta=2)

    async def test_somebody_who_joins_during_the_pause_counts_from_its_end(self):
        await self.c.push_events(marker(1))
        await self.c.connect_player(C, "Carl", userid=13)
        session = self.server.player_manager.sessions[C]
        self.assertIsNotNone(session.paused_since)
        self.assertEqual(session.totals(time.monotonic() + 30)["total"], 0)


class DirectPushTests(PauseBase):
    """
    A player push or a stat push goes out at once; the pause item waits its turn in the event queue (0.25 s, or the
    whole backlog after a reconnection). The plugin stamps those requests with the pause they were sent under.
    """

    def player_push(self, action, unique_id, paused_since=None, **player):
        request = {"method": "push", "push": {"type": "player", "action": action,
                                              "player": {"unique_id": unique_id, **player}}}
        if paused_since is not None:
            request["paused_since"] = paused_since
        return request

    async def test_without_the_stamp_a_join_ahead_of_the_pause_item_counts(self):
        # what an older core does, and did before the stamp: the join reaches the daemon first and counts
        await self.c.request(self.player_push("connect", C, name="Carl", userid=13))
        await self.c.push_events(marker(1))
        self.assertEqual(self.stat("player", C, "connections"), 1)

    async def test_a_join_ahead_of_the_pause_item_counts_nothing(self):
        since = int(time.time()) - 1
        await self.c.request(self.player_push("connect", C, since, name="Carl", userid=13))
        self.assertIsNotNone(self.server.player_manager.sessions[C].paused_since)
        await self.c.push_events(marker(1, at=since))
        self.assertEqual(self.stat("player", C, "connections"), 0)

    async def test_a_leave_ahead_of_the_pause_item_counts_only_the_time_before_it(self):
        session = self.server.player_manager.sessions[A]
        session.connected_at = session.state_since = time.monotonic() - 100
        session.state_paused = 0.0
        await self.c.request(self.player_push("disconnect", A, int(time.time()) - 60))     # paused 60 s ago
        self.assertAlmostEqual(self.stat("player", A, "playtime"), 40, delta=2)

    async def test_a_join_after_the_resume_counts_before_its_item_arrives(self):
        await self.c.push_events(marker(1))
        await self.c.request(self.player_push("connect", C, 0, name="Carl", userid=13))
        self.assertEqual(self.stat("player", C, "connections"), 1)
        self.assertIsNone(self.server.player_manager.sessions[C].paused_since)

    async def test_a_join_is_told_the_pause_it_was_sent_under(self):
        await self.c.request(self.player_push("connect", C, int(time.time()), name="Carl", userid=13))
        await self.c.request({"method": "ping"})
        told = [m["message"] for n in self.c.notified if n["event"] == "player_connect" for m in n["notifications"]]
        self.assertTrue(any("The ranking is paused" in message for message in told), told)
        self.c.notified.clear()
        await self.c.push_events(marker(1))
        await self.c.request(self.player_push("connect", D, 0, name="Dave", userid=14))
        await self.c.request({"method": "ping"})
        told = [m["message"] for n in self.c.notified if n["event"] == "player_connect" for m in n["notifications"]]
        self.assertFalse(any("The ranking is paused" in message for message in told), told)

    async def test_a_stamp_that_is_no_unix_time_is_no_stamp(self):
        for stamp in (10 ** 309, 2 ** 31, -5, 1.5, "1", True):
            with self.subTest(stamp=stamp):
                request = self.player_push("state", A, state="afk")
                request["paused_since"] = stamp
                reply = await self.c.request(request)
                self.assertTrue(reply["success"], reply)
                self.assertIsNone(self.server.player_manager.sessions[A].paused_since)

    async def test_a_stat_push_ahead_of_the_pause_item_is_ignored(self):
        reply = await self.c.request({"method": "push", "paused_since": int(time.time()), "push": {
            "type": "entity_stat", "entity_type": "player", "target_name": A, "stat_key": "kills",
            "operation": "increment", "value": 5}})
        self.assertEqual(reply["data"], {"ignored": "paused"})
        self.assertEqual(self.kills(A), 0)

    async def test_a_daemon_down_across_the_resume_learns_when_the_pause_began(self):
        began = int(time.time()) - 600
        again = await self.client()
        await again.request(server_push(ranking_paused=True, paused_since=began))
        self.assertEqual(self.server.ranking_paused_since, from_unix(began))      # the API's value
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, *args, **kwargs):
            fired.append((name, dict(data)))
            return await original(name, data, *args, **kwargs)
        self.server.event_manager.fire_builtin = spy
        await again.push_events(marker(9, False))
        self.assertAlmostEqual(dict(fired)["ranking_pause"]["seconds"], 600, delta=5)
        await again.request({"method": "ping"})
        said = [n for n in again.notified if n["event"] == "ranking_pause"]
        self.assertEqual(len(said), 1)


class SessionClockTests(IntegrationBase):
    """PlayerSession's own arithmetic, with the monotonic times given."""

    def session(self, connected_at=100.0):
        session = PlayerSession("x", "x", "", 1, False, None, connected_at)
        session.state_since = connected_at
        return session

    def test_the_pause_is_in_no_total(self):
        session = self.session()
        session.pause(160.0)
        self.assertEqual(session.totals(200.0)["total"], 60)
        session.resume(260.0)
        self.assertEqual(session.totals(300.0), {"total": 100, "active": 100, "afk": 0, "spec": 0})

    def test_a_span_that_started_before_the_pause_loses_what_fell_inside_it(self):
        session = self.session()
        session.state, session.state_since, session.state_paused = "afk", 150.0, session.paused_clock(150.0)
        session.team, session.team_since, session.team_paused = "zombies", 150.0, session.paused_clock(150.0)
        session.pause(200.0)
        session.resume(300.0)
        self.assertEqual(session.totals(350.0), {"total": 150, "active": 50, "afk": 100, "spec": 0})
        self.assertEqual(session.team_totals(350.0), {"zombies": 100})
        self.assertEqual(session.counted_span(150.0, session.state_paused, 350.0), 100.0)

    def test_a_span_that_started_during_the_pause_counts_from_its_end(self):
        session = self.session()
        session.pause(150.0)
        session.state, session.state_since, session.state_paused = "spec", 170.0, session.paused_clock(170.0)
        session.resume(200.0)
        self.assertEqual(session.counted_span(170.0, session.state_paused, 230.0), 30.0)
        self.assertEqual(session.totals(230.0), {"total": 80, "active": 50, "afk": 0, "spec": 30})

    def test_a_visit_that_starts_paused(self):
        session = self.session(500.0)
        session.pause(400.0)                       # the pause began before the visit: it counts from the visit
        self.assertEqual(session.paused_since, 500.0)
        session.resume(520.0)
        self.assertEqual(session.totals(530.0)["total"], 10)


class PausePeriodTests(PeriodEventBase):
    PERIOD_TYPES = [leveled(10, "map", "map_start", "map_end", "map"), leveled(20, "round", "round_start", "round_over"),
                    leveled(30, "day", interval_days=1)]
    AWARDS = [award("best_killer", "kills", top=2), award("round_killer", "kills", kind="round"),
              award("daily_killer", "kills", kind="day")]

    async def test_the_map_and_the_round_close_at_the_pause_without_awards(self):
        await self.c.push_events({"name": "round_start", "data": {}})
        pid = await self.play_a_map()                        # Alice kills Carl twice, Bob kills Carl once
        round_id, day = self.pm.open["round"].id, self.pm.open["day"].id
        at = int(time.time())
        await self.c.push_events(marker(None, at=at))
        for period_id in (pid, round_id):
            self.assertIsNotNone(self.repo.periods[period_id]["ended_at"])
            self.assertTrue(self.repo.periods[period_id]["data"]["paused"])
            self.assertFalse(self.repo.periods[period_id]["data"]["offline"])
        self.assertEqual((self.awards(pid, "best_killer"), self.awards(round_id, "round_killer")), ([], []))
        self.assertEqual(self.stat("player", A, "awards_won"), 0)       # half a map has no best player
        self.assertEqual(self.stat("player", A, "kills"), 2)            # what came before the pause is kept
        self.assertEqual(self.pm.open["day"].id, day)

        # what is played during the pause opens no period and counts in none
        await self.c.push_events(paused({"name": "map_start", "data": {"map": "ze_b"}}),
                                 paused({"name": "round_start", "data": {}}), paused(death(None, A, C)))
        self.assertNotIn("map", self.pm.open)
        self.assertNotIn("round", self.pm.open)
        self.assertEqual(self.pm.open["day"].counters.get((self.entity_id(A), self.kills_id())), 2)
        self.assertEqual(self.stat("player", A, "kills"), 2)

        # after it, the next map is a period again
        await self.c.push_events(marker(None, False), {"name": "map_start", "data": {"map": "ze_c"}})
        self.assertIn("map", self.pm.open)

    async def test_the_map_opens_again_when_the_daemon_restarted_during_the_pause(self):
        await self.play_a_map("ze_a")
        await self.c.push_events(marker(None))
        await self.handler.shutdown()
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        pm, c = self.server.period_manager, await self.client()
        await c.request(server_push(ranking_paused=True))
        await c.request({"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": "current_map",
                                                    "value": "ze_b"}})          # another map by now
        self.assertNotIn("map", pm.open)
        await c.push_events(marker(None, False))
        self.assertEqual(pm.open["map"].scope_target, "ze_b")
        self.assertTrue(pm.open["map"].interrupted)

    async def test_a_map_that_ended_during_the_pause_does_not_open_again_after_a_restart(self):
        await self.play_a_map("ze_a")
        await self.c.push_events(marker(None))
        await self.handler.shutdown()
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        c = await self.client()
        await c.request(server_push(ranking_paused=True))
        await c.request({"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": "current_map",
                                                    "value": "ze_a"}})
        await c.push_events(paused({"name": "map_end", "data": {"map": "ze_a"}}), marker(None, False))
        self.assertNotIn("map", self.server.period_manager.open)

    async def test_the_map_and_the_round_played_at_the_resume_open_again(self):
        pid = await self.play_a_map()
        await self.c.push_events(marker(None), paused({"name": "map_end", "data": {"map": "ze_a"}}),
                                 paused({"name": "map_start", "data": {"map": "ze_event"}}),
                                 paused({"name": "round_start", "data": {}}), paused(death(None, A, C)))
        await self.c.push_events(marker(None, False))        # in the middle of ze_event: its map_start is long gone
        period, one_round = self.pm.open["map"], self.pm.open["round"]
        self.assertNotEqual(period.id, pid)
        self.assertEqual((period.scope_target, period.parent_kind), ("ze_event", "round"))   # rounds are the wider ones here
        self.assertIn(self.entity_id(A), period.players)
        await self.c.push_events(death(None, A, C), {"name": "map_end", "data": {"map": "ze_event"}})
        key = (self.entity_id(A), self.kills_id())
        self.assertEqual((period.counters.get(key), one_round.counters.get(key)), (1, 1))      # not the kill of the pause
        self.assertEqual(self.awards(period.id, "best_killer"), [])                            # half a map
        await self.play_a_map("ze_b")
        whole = self.pm.open["map"].id
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_b"}})
        self.assertEqual(len(self.awards(whole, "best_killer")), 2)                            # the next one is whole

    async def test_a_pause_inside_a_map_opens_the_same_map_again(self):
        pid = await self.play_a_map()
        await self.c.push_events(marker(None), marker(None, False))
        self.assertNotEqual(self.pm.open["map"].id, pid)
        self.assertEqual(self.pm.open["map"].scope_target, "ze_a")
        self.assertNotIn("round", self.pm.open)                       # none was being played

    async def test_what_ended_during_the_pause_does_not_open_again(self):
        await self.play_a_map()
        await self.c.push_events({"name": "round_start", "data": {}}, marker(None), paused({"name": "round_over", "data": {}}),
                                 paused({"name": "map_end", "data": {"map": "ze_a"}}), marker(None, False))
        self.assertEqual(set(self.pm.open), {"day"})                  # between two maps

    async def test_a_server_gone_offline_during_the_pause_opens_nothing_at_the_resume(self):
        await self.play_a_map()
        await self.c.push_events(marker(None))
        self.server.offline_since = utcnow() - timedelta(hours=1)
        connection, self.server.connection = self.server.connection, None
        await self.pm.tick()
        self.server.connection, self.server.offline_since = connection, None
        await self.c.push_events(marker(None, False))
        self.assertNotIn("map", self.pm.open)

    async def test_a_day_that_ends_during_the_pause_closes_at_its_end_after_the_pause(self):
        day = self.pm.open["day"]
        await self.play_a_map()
        await self.c.push_events(marker(None))
        day.started_at -= timedelta(days=2)               # the day is over while the event runs
        await self.pm.tick()
        self.assertIs(self.pm.open["day"], day)           # it waits: an award now would be points in the event
        self.assertIsNone(self.repo.periods[day.id]["ended_at"])
        await self.c.push_events(marker(None, False))     # resumed: it closes, at the end of its window
        self.assertIsNot(self.pm.open["day"], day)
        self.assertIsNotNone(self.repo.periods[day.id]["ended_at"])
        self.assertEqual(self.awards(day.id, "daily_killer")[0][:3], ("daily_killer", A, 1))

    async def test_a_period_that_cannot_close_does_not_lose_the_pause(self):
        await self.c.push_events({"name": "round_start", "data": {}})
        await self.play_a_map()
        round_id = self.pm.open["round"].id
        rows = self.pm._close_rows

        def close_rows(period, *args, **kwargs):          # a close that fails after the period left `open`
            if period.kind == "map":
                raise RuntimeError("an award could not be worked out")
            return rows(period, *args, **kwargs)
        self.pm._close_rows = close_rows
        reply = await self.c.push_events(marker(None))
        self.assertEqual(reply["data"]["errors"], [])
        self.assertTrue(self.server.ranking_paused)
        self.assertIsNotNone(self.server.player_manager.sessions[A].paused_since)
        self.assertIsNotNone(self.repo.periods[round_id]["ended_at"])     # the other one still closed
        # the daemon's own events follow the pause: a join during it counts no connection
        await self.c.connect_player(D, "Dave", userid=14)
        self.assertEqual(self.stat("player", D, "connections"), 0)

    async def test_a_day_that_ended_during_the_pause_does_not_get_its_players(self):
        day = self.pm.open["day"]
        await self.play_a_map()
        await self.c.push_events(marker(None))
        await self.c.connect_player(D, "Dave", userid=14)  # joins the event: in no period of the ranking
        day.started_at -= timedelta(days=2)
        await self.c.push_events(marker(None, False))
        dave = self.entity_id(D)
        self.assertNotIn((day.id, dave), self.repo.period_players)
        self.assertIn(dave, self.pm.open["day"].players)   # the new day has him

    async def test_a_join_after_a_resume_the_daemon_has_not_got_to_counts_in_the_new_day(self):
        day = self.pm.open["day"]
        await self.play_a_map()
        await self.c.push_events(marker(None))
        day.started_at -= timedelta(days=2)
        # the plugin resumed; its resume item is still behind a backlog: the join says it is counted
        await self.c.request({"method": "push", "paused_since": 0, "push": {"type": "player", "action": "connect",
                              "player": {"unique_id": D, "name": "Dave", "userid": 14}}})
        dave = self.entity_id(D)
        self.assertEqual(self.stat("player", D, "connections"), 1)
        self.assertIsNotNone(self.repo.periods[day.id]["ended_at"])       # the event is over: the day closed first
        self.assertNotIn(dave, day.players)
        await self.c.push_events(marker(None, False))
        self.assertNotIn((day.id, dave), self.repo.period_players)
        self.assertNotIn(dave, day.players)
        self.assertIn(dave, self.pm.open["day"].players)

    def entity_id(self, unique_id):
        return self.server.player_manager.get_player(unique_id).id

    def kills_id(self):
        return self.server.entity_manager.player_entity_type.stats["kills"].id


class PauseHandshakeTests(PauseBase):
    async def test_the_handshake_says_the_daemon_knows_the_pause(self):
        self.assertIs(self.c.hello["ranking_pause"], True)

    async def test_the_first_server_push_restores_a_pause_quietly(self):
        again = await self.client()
        await again.request(server_push(ranking_paused=True, paused_since=int(time.time()) - 30))
        self.assertTrue(self.server.ranking_paused)
        await again.connect_player(A, "Alice", userid=11)
        self.assertIsNotNone(self.server.player_manager.sessions[A].paused_since)
        await again.request({"method": "ping"})
        self.assertEqual([n for n in again.notified if n["event"] == "ranking_pause"], [])

    async def test_an_older_plugin_ends_a_pause_and_a_later_push_keeps_it(self):
        await self.c.push_events(marker(1))
        again = await self.client()
        await again.request(server_push())                   # no `ranking_paused`: a plugin that knows nothing of it
        self.assertFalse(self.server.ranking_paused)
        await again.push_events(marker(2))
        await again.request(server_push())                   # a map change of the same connection: not a reset
        self.assertTrue(self.server.ranking_paused)

    async def test_a_daemon_restart_learns_the_pause_from_the_plugin(self):
        await self.c.push_events(marker(1))
        await self.server.flush()
        handler = await self.make_handler(self.repo)         # a restart on the same database
        server = handler.server_manager.get_server_by_id(1)
        self.assertFalse(server.ranking_paused)
        from tests.test_integration import FakeGameServer
        again = await FakeGameServer.connect(handler.server.bound_port)
        self.addAsyncCleanup(again.close)
        await again.request(server_push(ranking_paused=True))
        await again.connect_player(A, "Alice", userid=11)
        await again.connect_player(B, "Bob", userid=12)
        await again.push_events(paused(death(2, A, B)), marker(3, False), death(4, A, B))
        entity = server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(entity.get_stat_value("kills"), 1)


class PauseApiTests(WebBase):
    async def test_the_server_says_it_is_paused(self):
        c = await self.client()
        body = (await self.web.get("/api/servers/test1")).json()
        self.assertIs(body["ranking_paused"], False)
        self.assertIsNone(body["ranking_paused_since"])
        await c.push_events(marker(1))
        body = (await self.web.get("/api/servers/test1")).json()
        self.assertIs(body["ranking_paused"], True)
        self.assertIsNotNone(body["ranking_paused_since"])
