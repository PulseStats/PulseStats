"""
The built-in period events: period_start when a period opens, period_end when it closes (once its awards are written),
then one award_given per award rank, with the period in flat `period_*` fields. Their notifications reach the game
server in a "notify" message, since no plugin push waits for a reply.
"""
import logging
from datetime import timedelta

from pulsestats.period.PeriodManager import unix
from tests.test_integration import A, B
from tests.test_periods_awards import PERIOD_EVENTS, PeriodBase, award, period_type

EVENT_STATS = {
    "stats": [
        {"entity_type": "player", "stat_key": "awards_won", "display_name": "Awards won", "value_config": {
            "type": "int", "initial": 0, "events": {"award_given": {
                "role": "player", "increment": [{"if": "event.award_rank == 1", "then": 1}],
                "notification": {"player": "You won {event.award_name} on {event.period_scope} ({event.award_value} kills)"}}}}},
        {"entity_type": "server", "stat_key": "maps_closed", "display_name": "Maps closed", "value_config": {
            "type": "int", "initial": 0, "events": {"period_end": {
                "increment": [{"if": "event.period_kind == 'map'", "then": 1}],
                "notification": {"broadcast": "{event.period_name} over after {event.period_duration}s"}}}}},
        {"entity_type": "server", "stat_key": "periods_started", "display_name": "Periods started", "value_config": {
            "type": "int", "initial": 0, "events": {"period_start": {"increment": 1}}}},
    ],
}


def leveled(level, *args, **kwargs):
    return {**period_type(*args, **kwargs), "level": level}


class PeriodEventBase(PeriodBase):
    PERIOD_TYPES = [leveled(10, "map", "map_start", "map_end", "map"), leveled(30, "day", interval_days=1)]
    AWARDS = [award("best_killer", "kills", top=2)]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.server.apply_schema_bundle(EVENT_STATS)
        self.fired = []
        events = self.server.event_manager
        original = events.process_event

        async def spy(name, data, *args, **kwargs):
            if name in ("period_start", "period_end", "award_given"):
                self.fired.append((name, dict(data)))
            return await original(name, data, *args, **kwargs)
        events.process_event = spy

    def server_stat(self, key):
        return self.server.entity.get_stat_value(key)

    async def close_a_map(self):
        pid = await self.play_a_map()                        # Alice kills Carl twice, Bob kills Carl once
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        return pid


class PeriodEventTests(PeriodEventBase):
    async def test_period_start_carries_the_period(self):
        day = self.pm.open["day"]
        pid = await self.play_a_map()
        name, data = self.fired[0]
        self.assertEqual(name, "period_start")
        self.assertEqual(data, {"period_id": pid, "period_kind": "map", "period_name": "map", "period_level": 10,
                                "period_parent_id": day.id, "period_parent_kind": "day", "period_scope": "ze_a",
                                "period_scope_type": "map", "period_started_at": unix(self.pm.open["map"].started_at)})
        self.assertEqual(self.server_stat("periods_started"), 1)         # the day opened before the pack was registered
        self.assertEqual(len(self.logged(self.server.event_buffer, "period_start")), 2)      # the day, then the map

    async def test_period_end_then_one_award_given_per_rank(self):
        pid = await self.close_a_map()
        names = [name for name, _data in self.fired]
        self.assertEqual(names, ["period_start", "period_end", "award_given", "award_given"])
        end = self.fired[1][1]
        self.assertEqual((end["period_id"], end["period_kind"], end["period_players"], end["period_awards"], end["period_replaced"]),
                         (pid, "map", 3, 2, False))
        self.assertEqual(end["period_ended_at"] - end["period_started_at"], end["period_duration"])
        given = [(d["player"], d["award_key"], d["award_rank"], d["award_value"], d["award_target"], d["period_id"])
                 for name, d in self.fired if name == "award_given"]
        self.assertEqual(given, [(A, "best_killer", 1, 2.0, A, pid), (B, "best_killer", 2, 1.0, B, pid)])

    async def test_stat_rules_react_to_the_period_events(self):
        await self.close_a_map()
        self.assertEqual(self.server_stat("maps_closed"), 1)
        self.assertEqual((self.stat("player", A, "awards_won"), self.stat("player", B, "awards_won")), (1, 0))
        await self.pm.tick(self.pm.open["day"].started_at + timedelta(days=1, minutes=1))
        self.assertEqual(self.server_stat("maps_closed"), 1)                # the day closed: not a map
        self.assertEqual(self.server_stat("periods_started"), 2)            # map, then the new day

    async def test_the_notifications_are_sent_to_the_game_server(self):
        await self.close_a_map()
        self.assertEqual(self.c.notified, [
            {"event": "period_end", "notifications": [
                {"recipient": "broadcast", "target_name": "", "message": f"map over after {self.fired[1][1]['period_duration']}s"}]},
            {"event": "award_given", "notifications": [
                # the pack's own skill reward for a first place (games/css_default.json), then the rule above
                {"recipient": "player", "target_name": A, "message":
                    "{green}[PulseStats]{default} You got {olive}10 points{default} (1,019) for the award "
                    "{olive}best_killer{default}."},
                {"recipient": "player", "target_name": A, "message": "You won best_killer on ze_a (2 kills)"}]},
        ])                                                                   # Bob is second: no rule changed a stat of his

    async def test_they_ignore_min_players(self):
        self.server.config.set_overrides({"MinPlayers": 64})
        await self.pm.close_period("day", self.pm.open["day"].started_at + timedelta(days=1))
        self.assertEqual(self.server_stat("periods_started"), 0)            # nothing opened since
        self.pm.open.pop("map", None)
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        self.assertEqual(self.server_stat("periods_started"), 1)

    async def test_a_failed_close_fires_once_when_the_retry_works(self):
        await self.play_a_map()
        good = self.repo.close_period
        self.repo.close_period = lambda *args: (_ for _ in ()).throw(RuntimeError("database restarted"))
        with self.assertLogs("PeriodManager", logging.ERROR):
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.assertNotIn("period_end", [name for name, _data in self.fired])
        self.repo.close_period = good
        await self.pm.tick()
        await self.pm.tick()
        self.assertEqual([name for name, _data in self.fired].count("period_end"), 1)
        self.assertEqual(self.server_stat("maps_closed"), 1)

    async def test_a_plugin_cannot_push_them(self):
        reply = await self.c.push_events({"name": "award_given", "data": {"player": A, "award_rank": 1}})
        self.assertEqual(reply["data"]["processed"], 0)
        self.assertEqual(self.stat("player", A, "awards_won"), 0)


class PeriodEventLoopTests(PeriodEventBase):
    """A period type bound to a period event would open a period on every period_start: they never drive periods."""
    PERIOD_TYPES = [*PeriodEventBase.PERIOD_TYPES, period_type("echo", "period_start", "period_end")]

    async def test_the_period_events_do_not_open_or_close_periods(self):
        await self.close_a_map()
        self.assertNotIn("echo", self.pm.open)
        self.assertFalse([p for p in self.repo.periods.values() if p["kind"] == "echo"])


class ResumedPeriodEventTests(PeriodEventBase):
    async def test_a_resumed_period_knows_its_super_and_scope_type(self):
        pid = await self.play_a_map()
        await self.server.flush()
        handler = await self.make_handler(self.repo)
        server2 = handler.server_manager.get_server_by_id(1)
        await server2.apply_schema_bundle(PERIOD_EVENTS)
        fields = server2.period_manager.period_fields(server2.period_manager.open["map"])
        self.assertEqual((fields["period_id"], fields["period_parent_kind"], fields["period_scope"], fields["period_scope_type"]),
                         (pid, "day", "ze_a", "map"))
