"""
Stat pauses (pulsestats_stat_pauses, the panel's "Stat pauses" page): no stat counts while a period a pause matches is
open - a map period about one map, a specific day, a specific week, any kind of period the server has.

  * the daemon (StatPauseDaemonTests): the events of a paused period are state only, the periods still open and close,
    the pause ends with its period, a pause added or removed mid-period holds or releases at once;
  * the matching (StatPauseMatchTests): the scope, the dates, a window that overlaps them;
  * the API (StatPauseApiTests): the CRUD, what is refused, and "holds now".
"""
from datetime import date, datetime, timedelta
from unittest import mock

from pulsestats.period.PeriodManager import PauseRule, unix
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, C, death
from tests.test_periods_awards import PERIOD_EVENTS, PeriodBase, award, period_type
from tests.test_web_api import WebBase


def rule(pause_id=1, kind="map", scope=None, from_date=None, to_date=None, active=True, name="pause", condition=None):
    return {"id": pause_id, "name": name, "period_kind": kind, "scope_target": scope, "from_date": from_date,
            "to_date": to_date, "is_active": active, "condition_expr": condition}


class StatPauseDaemonTests(PeriodBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("day", interval_days=1, level=30),
                    period_type("round", "round_start", "round_over", level=5)]
    AWARDS = [award("best_killer", "kills", top=2)]

    def kills(self, who=A):
        return self.stat("player", who, "kills")

    async def test_a_map_pause_holds_only_that_map(self):
        self.pm.set_pause_rules([rule(scope="ze_mako_reactor")])
        await self.play_a_map("ze_a")                                   # Alice 2, Bob 1
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.kills(), 2)
        self.assertFalse(self.server.stats_held)

        mako = await self.play_a_map("ze_mako_reactor")
        self.assertTrue(self.server.stats_held)
        self.assertEqual((self.kills(), self.kills(B)), (2, 1))       # nothing counted on the paused map
        self.assertTrue(self.server.to_context()["counting"]["paused"])
        # its rounds still open and close
        await self.c.push_events({"name": "round_start", "data": {}})
        self.assertIn("round", self.pm.open)
        await self.c.push_events({"name": "round_over", "data": {}})
        self.assertNotIn("round", self.pm.open)
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako_reactor"}})
        self.assertNotIn("map", self.pm.open)                          # the period closed...
        self.assertEqual(self.awards(mako), [])                        # ...with nothing to give
        self.assertFalse(self.server.stats_held)                        # and the pause ended with it

        await self.play_a_map("ze_b")
        self.assertEqual(self.kills(), 4)

    async def test_a_map_paused_for_a_part_gives_no_awards_after_a_restart_either(self):
        pid = await self.play_a_map("ze_a")
        self.pm.set_pause_rules([rule(scope="ze_a")])
        self.pm.set_pause_rules([])                                     # paused and counted again, mid map
        await self.server.flush()
        self.assertEqual(self.repo.periods[pid]["data"], {"interrupted": True})
        await self.handler.shutdown()

        handler = await self.make_handler(self.repo)
        periods = handler.server_manager.get_server_by_id(1).period_manager
        self.assertEqual(periods.open["map"].id, pid)
        await periods.close_period("map", utcnow())
        self.assertEqual(self.awards(pid), [])

    async def test_a_flush_that_fails_writes_the_interruption_again(self):
        pid = await self.play_a_map("ze_a")
        self.pm.set_pause_rules([rule(scope="ze_a")])
        with mock.patch.object(self.repo, "write_batch", side_effect=RuntimeError("Lost connection")):
            with self.assertRaises(RuntimeError):
                await self.server.flush()
        await self.server.flush()
        self.assertEqual(self.repo.periods[pid]["data"], {"interrupted": True})

    async def test_the_config_pauses_what_a_period_is_about(self):
        """PauseStatsWhen: an expression on the period's entity, which a pack ships and a server overrides."""
        self.server.config.set_override("PauseStatsWhen", "startswith(scope.target_name, 'fun_')")
        await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.kills(), 2)
        await self.play_a_map("fun_race")
        self.assertEqual((self.kills(), self.server.stats_held), (2, True))
        self.assertEqual(self.pm.active_pause()[0].name, "PauseStatsWhen")
        await self.c.push_events({"name": "map_end", "data": {"map": "fun_race"}})
        self.assertFalse(self.server.stats_held)
        self.server.config.set_override("PauseStatsWhen", "scope.infos.nothing == 1")      # broken: it holds nothing
        await self.play_a_map("ze_b")
        self.assertEqual(self.kills(), 4)

    async def test_a_condition_holds_only_the_events_it_is_true_for(self):
        self.pm.set_pause_rules([rule(condition='event.weapon == "knife"')])
        await self.play_a_map("ze_a")                                   # Alice 2 with an ak47: counted
        self.assertEqual(self.kills(), 2)
        self.assertFalse(self.server.stats_held)                        # the sessions' seconds still count
        await self.c.push_events(death(None, A, C, weapon="knife"), death(None, A, C, weapon="knife"))
        self.assertEqual(self.kills(), 2)                               # the knife kills are held
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.kills(), 3)

    async def test_a_condition_that_fails_holds_nothing(self):
        self.pm.set_pause_rules([rule(condition="event.weapon > 3")])  # a string against a number
        await self.play_a_map("ze_a")
        self.assertEqual(self.kills(), 2)

    async def test_a_condition_and_a_scope_both_apply(self):
        self.pm.set_pause_rules([rule(scope="ze_mako_reactor", condition='event.weapon == "knife"')])
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.c.push_events(death(None, A, C, weapon="knife"))
        self.assertEqual(self.kills(), 2)                               # another map: the knife counts
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.play_a_map("ze_mako_reactor", kills=((A, C),))
        await self.c.push_events(death(None, A, C, weapon="knife"))
        self.assertEqual(self.kills(), 3)                               # the mako ak47 counts, its knife does not

    async def test_the_scope_is_matched_without_case(self):
        self.pm.set_pause_rules([rule(scope="ZE_Mako_Reactor")])
        await self.play_a_map("ze_mako_reactor")
        self.assertEqual(self.kills(), 0)

    async def test_the_paused_maps_events_are_not_in_the_event_log(self):
        self.pm.set_pause_rules([rule(scope="ze_mako_reactor")])
        before = len(self.logged(self.server.event_buffer, "player_death"))
        await self.play_a_map("ze_mako_reactor")
        self.assertEqual(len(self.logged(self.server.event_buffer, "player_death")), before)

    async def test_a_pause_added_mid_map_holds_at_once_and_removing_it_releases(self):
        await self.play_a_map("ze_a")                                   # Alice 2
        self.pm.set_pause_rules([rule(scope="ze_a")])
        self.assertTrue(self.server.stats_held)
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.kills(), 2)
        session = self.server.player_manager.find(A)
        self.assertIsNotNone(session.paused_since)                      # the seconds stop too
        self.pm.set_pause_rules([])
        self.assertFalse(self.server.stats_held)
        self.assertIsNone(session.paused_since)
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.kills(), 3)

    async def test_a_map_paused_in_the_middle_gives_no_awards(self):
        paused = await self.play_a_map("ze_a")                          # Alice 2, Bob 1
        self.pm.set_pause_rules([rule(scope="ze_a")])
        self.pm.set_pause_rules([])                                     # resumed before the map ends
        await self.c.push_events(death(None, A, C), {"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual((self.kills(), self.awards(paused)), (3, []))
        whole = await self.play_a_map("ze_b")                           # the next map is a whole one
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_b"}})
        self.assertEqual(self.awards(whole)[0][:3], ("best_killer", A, 1))

    async def test_a_paused_round_leaves_its_map_the_awards(self):
        played = await self.play_a_map("ze_a")
        self.pm.set_pause_rules([rule(kind="round")])
        await self.c.push_events({"name": "round_start", "data": {}})
        self.assertTrue(self.server.stats_held)
        self.assertEqual([self.pm.open[kind].interrupted for kind in ("round", "map", "day")], [True, False, False])
        await self.c.push_events({"name": "round_over", "data": {}}, {"name": "map_end", "data": {"map": "ze_a"}})
        self.assertEqual(self.awards(played)[0][:3], ("best_killer", A, 1))

    async def test_an_inactive_pause_holds_nothing(self):
        self.pm.set_pause_rules([rule(scope="ze_a", active=False)])
        await self.play_a_map("ze_a")
        self.assertEqual(self.kills(), 2)

    async def test_a_day_pause_by_date(self):
        today = self.pm.open["day"].started_at.date()
        self.pm.set_pause_rules([rule(kind="day", from_date=today + timedelta(days=1), to_date=today + timedelta(days=1))])
        await self.play_a_map("ze_a")
        self.assertEqual(self.kills(), 2)                               # tomorrow's pause: today counts
        self.pm.set_pause_rules([rule(kind="day", from_date=today, to_date=today)])
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.kills(), 2)
        # midnight: the paused day closes, the next one counts
        await self.pm.tick(datetime.combine(today + timedelta(days=1), datetime.min.time()) + timedelta(minutes=1))
        self.assertFalse(self.server.stats_held)
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.kills(), 3)

    async def test_the_paused_periods_own_end_gives_nothing_but_another_ones_does(self):
        self.pm.set_pause_rules([rule(scope="ze_mako_reactor")])
        await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.play_a_map("ze_mako_reactor")
        events = self.server.event_manager
        held = [events._held_by_stat_pause(events.get_event_by_name("period_end"),
                                           {"period_kind": "map", "period_scope": scope,
                                            "period_started_at": unix(self.pm.open["map"].started_at)},
                                           {}, self.pm.open["map"].started_at)
                for scope in ("ze_mako_reactor", "ze_a")]
        self.assertEqual(held, [True, False])

    async def test_a_disconnect_is_not_held(self):
        self.pm.set_pause_rules([rule(scope="ze_mako_reactor")])
        await self.play_a_map("ze_mako_reactor")
        events = self.server.event_manager
        self.assertFalse(events._held_by_stat_pause(events.get_event_by_name("player_disconnect"), {}, {},
                                                    self.pm.open["map"].started_at))


class StatPauseMatchTests(PeriodBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("week", interval_days=7, level=40)]
    AWARDS = []

    def matches(self, kind, scope, started, **fields):
        return self.pm.pause_matches(PauseRule(1, "p", **fields), kind, scope, started)

    def test_kind_and_scope(self):
        at = datetime(2026, 12, 23, 20)
        self.assertTrue(self.matches("map", "ze_x", at, period_kind="map"))
        self.assertFalse(self.matches("week", None, at, period_kind="map"))
        self.assertFalse(self.matches("map", "ze_y", at, period_kind="map", scope_target="ze_x"))
        self.assertFalse(self.matches("map", None, at, period_kind="map", scope_target="ze_x"))

    def test_an_event_period_is_in_the_dates_it_started_in(self):
        at = datetime(2026, 12, 23, 20)
        self.assertTrue(self.matches("map", "ze_x", at, period_kind="map", from_date=date(2026, 12, 23),
                                     to_date=date(2026, 12, 23)))
        self.assertFalse(self.matches("map", "ze_x", at, period_kind="map", from_date=date(2026, 12, 24)))
        self.assertFalse(self.matches("map", "ze_x", at, period_kind="map", to_date=date(2026, 12, 22)))

    def test_a_week_is_in_the_dates_it_overlaps(self):
        monday = datetime(2026, 12, 21)                                 # the week of Wednesday the 23rd
        self.assertTrue(self.matches("week", None, monday, period_kind="week", from_date=date(2026, 12, 23),
                                     to_date=date(2026, 12, 23)))
        self.assertTrue(self.matches("week", None, monday, period_kind="week", to_date=date(2026, 12, 21)))
        self.assertFalse(self.matches("week", None, monday, period_kind="week", from_date=date(2026, 12, 28)))


class StatPauseApiTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend([period_type("map", "map_start", "map_end", "map", level=10),
                                       period_type("day", interval_days=1, level=30)])
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.admin = await self.as_admin()

    async def make(self, **fields):
        body = {"name": "Mako night", "period_kind": "map", "scope_target": "ze_mako_reactor", **fields}
        response = await self.admin.post("/api/servers/test1/stat-pauses", body)
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    async def test_a_pause_is_created_listed_replaced_and_deleted(self):
        created = await self.make(from_date="2026-12-23", to_date="2026-12-24")
        self.assertEqual((created["name"], created["period_kind"], created["scope_target"], created["from_date"],
                          created["to_date"], created["is_active"], created["in_effect"], created["problem"]),
                         ("Mako night", "map", "ze_mako_reactor", "2026-12-23", "2026-12-24", True, False, None))
        self.assertEqual([r.period_kind for r in self.server.period_manager.pause_rules], ["map"])

        listing = await self.admin.get("/api/servers/test1/stat-pauses")
        self.assertEqual(listing.status, 200, listing.text)
        self.assertEqual([item["name"] for item in listing.json()["items"]], ["Mako night"])
        self.assertIsNone(listing.json()["holding"])

        replaced = await self.admin.put(f"/api/servers/test1/stat-pauses/{created['id']}",
                                        {"name": "Christmas", "period_kind": "day", "from_date": "2026-12-25",
                                         "to_date": "2026-12-25", "is_active": False})
        self.assertEqual(replaced.status, 200, replaced.text)
        self.assertEqual((replaced.json()["period_kind"], replaced.json()["scope_target"],
                          replaced.json()["is_active"]), ("day", None, False))

        deleted = await self.admin.delete(f"/api/servers/test1/stat-pauses/{created['id']}")
        self.assertEqual(deleted.status, 200, deleted.text)
        self.assertEqual(self.server.period_manager.pause_rules, [])
        self.assertEqual((await self.admin.get("/api/servers/test1/stat-pauses")).json()["items"], [])

    async def test_a_pause_on_the_open_period_holds_at_once(self):
        c = await self.client()
        await c.push_events({"name": "map_start", "data": {"map": "ze_mako_reactor"}})
        created = await self.make()
        self.assertTrue(created["in_effect"])
        self.assertEqual(created["open_period"]["scope"], "ze_mako_reactor")
        self.assertTrue(self.server.stats_held)
        holding = (await self.admin.get("/api/servers/test1/stat-pauses")).json()["holding"]
        self.assertEqual((holding["name"], holding["period_kind"], holding["scope"]),
                         ("Mako night", "map", "ze_mako_reactor"))
        await self.admin.delete(f"/api/servers/test1/stat-pauses/{created['id']}")
        self.assertFalse(self.server.stats_held)

    async def test_a_condition_is_kept_and_handed_to_the_daemon(self):
        created = await self.make(condition='  event.weapon == "knife"  ')
        self.assertEqual(created["condition"], 'event.weapon == "knife"')
        self.assertEqual(self.server.period_manager.pause_rules[0].condition, 'event.weapon == "knife"')
        cleared = await self.admin.put(f"/api/servers/test1/stat-pauses/{created['id']}",
                                       {"name": "Mako night", "period_kind": "map", "condition": " "})
        self.assertIsNone(cleared.json()["condition"])
        self.assertIsNone(self.server.period_manager.pause_rules[0].condition)

    async def test_what_is_refused(self):
        cases = [({"period_kind": "nope"}, 400), ({"period_kind": "day", "scope_target": "ze_x"}, 400),
                 ({"condition": "event.weapon =="}, 400), ({"condition": "__import__('os')"}, 400),
                 ({"condition": 'entity_manager.set_entity_stat(attacker, "kills", 0)'}, 400),
                 ({"from_date": "2026-12-24", "to_date": "2026-12-23"}, 422), ({"name": "  "}, 422)]
        for fields, expected in cases:
            body = {"name": "p", "period_kind": "map", **fields}
            response = await self.admin.post("/api/servers/test1/stat-pauses", body)
            self.assertEqual(response.status, expected, (fields, response.text))
        self.assertEqual(self.repo.stat_pauses, {})
        missing = await self.admin.delete("/api/servers/test1/stat-pauses/99")
        self.assertEqual(missing.status, 404)

    async def test_it_needs_periods_manage(self):
        response = await self.web.__class__(self.app).get("/api/servers/test1/stat-pauses")
        self.assertIn(response.status, (401, 403))
