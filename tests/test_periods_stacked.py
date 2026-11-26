"""
Issue #255: a period type stacked on another kind (`requires_kind`).

A `round` that only runs during an `event`: while no event period is open, `round_start` opens nothing; while
one is, rounds open exactly as they always did, with their super period, counters and awards; and closing the
event closes the round with it, because its `round_end` is never coming.

The daemon half is here. The API's half - the cycle refusal, what the panel reads - is in tests/test_web_api.py.
"""
import asyncio
from datetime import timedelta

from tests.test_integration import A, B, C, death
from tests.test_period_events import PeriodEventBase
from tests.test_periods_awards import PeriodBase, award, period_type

EVENT_TYPES = {"events": [{"event_name": "event_start", "event_displayname": "Event start"},
                          {"event_name": "event_end", "event_displayname": "Event end"}]}


def stacked(kind, requires, *args, **kwargs):
    return {**period_type(kind, *args, **kwargs), "requires_kind": requires}


class StackedBase(PeriodEventBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("event", "event_start", "event_end", level=20),
                    stacked("round", "event", "round_start", "round_over", level=5)]
    AWARDS = [award("round_killer", "kills", kind="round")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.server.apply_schema_bundle(EVENT_TYPES)

    async def start_event(self):
        await self.c.push_events({"name": "event_start", "data": {}})
        return self.pm.open["event"].id

    async def start_round(self):
        await self.c.push_events({"name": "round_start", "data": {}})
        period = self.pm.open.get("round")
        return period.id if period is not None else None


class StackedPeriodTests(StackedBase):
    async def test_no_round_opens_while_the_event_is_not_running(self):
        self.assertIsNone(await self.start_round())
        self.assertNotIn("round", self.pm.open)
        # and the stats of the round still count: only the window is missing
        await self.c.push_events(death(None, A, C))
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertEqual([row for row in self.repo.periods.values() if row["kind"] == "round"], [])

    async def test_the_type_says_why_it_is_not_opening(self):
        self.assertEqual(self.pm.requirement_problem(self.pm.types["round"]), "no 'event' period is open")
        await self.start_event()
        self.assertIsNone(self.pm.requirement_problem(self.pm.types["round"]))
        self.assertIsNone(self.pm.requirement_problem(self.pm.types["map"]))      # not stacked on anything

    async def test_a_round_opens_once_the_event_is_running_with_its_super_and_awards(self):
        event_id = await self.start_event()
        round_id = await self.start_round()
        self.assertIsNotNone(round_id)
        self.assertEqual(self.repo.periods[round_id]["parent_id"], event_id)      # the nesting is unaffected
        await self.c.push_events(death(None, A, C), death(None, A, C))
        await self.c.push_events({"name": "round_over", "data": {}})
        self.assertEqual(self.awards(round_id, "round_killer"), [("round_killer", A, 1, 2.0)])

    async def test_closing_the_event_closes_the_round_stacked_on_it(self):
        await self.start_event()
        round_id = await self.start_round()
        await self.c.push_events(death(None, B, C))
        event_id = self.pm.open["event"].id
        await self.c.push_events({"name": "event_end", "data": {}})
        self.assertNotIn("round", self.pm.open)
        self.assertNotIn("event", self.pm.open)
        # the same instant for both, and the round's awards were given: it is a close, not an abort
        self.assertIsNotNone(self.repo.periods[round_id]["ended_at"])
        self.assertEqual(self.repo.periods[round_id]["ended_at"], self.repo.periods[event_id]["ended_at"])
        self.assertEqual(self.awards(round_id, "round_killer"), [("round_killer", B, 1, 1.0)])

    async def test_the_round_closes_before_the_event(self):
        await self.start_event()
        await self.start_round()
        self.fired.clear()
        await self.c.push_events({"name": "event_end", "data": {}})
        ends = [data["period_kind"] for name, data in self.fired if name == "period_end"]
        self.assertEqual(ends, ["round", "event"])          # narrowest first, like an offline close

    async def test_a_new_event_opens_rounds_again(self):
        await self.start_event()
        first = await self.start_round()
        await self.c.push_events({"name": "event_end", "data": {}})
        self.assertIsNone(await self.start_round())          # between two events: nothing
        await self.start_event()
        second = await self.start_round()
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)

    async def test_a_round_already_running_is_not_what_the_event_adopts(self):
        """Nothing re-opens a window retroactively: the round that was being played was never counted."""
        self.assertIsNone(await self.start_round())
        await self.start_event()
        self.assertNotIn("round", self.pm.open)              # it opens at the NEXT round_start
        self.assertIsNotNone(await self.start_round())

    async def test_an_unknown_required_kind_keeps_it_shut_and_says_so(self):
        self.pm.types["round"].requires_kind = "ceremony"
        self.assertEqual(self.pm.requirement_problem(self.pm.types["round"]),
                         "requires the 'ceremony' period, which this server does not have")
        self.assertIsNone(await self.start_round())

    async def test_a_type_that_requires_itself_never_opens(self):
        self.pm.types["round"].requires_kind = "round"
        self.assertEqual(self.pm.requirement_problem(self.pm.types["round"]), "'round' requires itself")
        self.assertIsNone(await self.start_round())

    async def test_stacked_on_reads_the_other_way_round(self):
        self.assertEqual([t.kind for t in self.pm.stacked_on("event")], ["round"])
        self.assertEqual(self.pm.stacked_on("round"), [])

    async def test_the_server_going_offline_closes_both(self):
        await self.start_event()
        round_id = await self.start_round()
        await self.c.close()
        for _ in range(100):                                 # the daemon notices the closed socket
            if self.server.offline_since is not None:
                break
            await asyncio.sleep(0.02)
        since = self.server.offline_since
        self.assertIsNotNone(since)

        closed = await self.pm.close_offline_periods(since + timedelta(seconds=120))
        self.assertEqual(sorted(period.kind for period in closed), ["event", "round"])
        self.assertNotIn("round", self.pm.open)
        self.assertEqual(self.repo.periods[round_id]["ended_at"], since)


class StackedWindowTests(PeriodBase):
    """A fixed window stacked on an event-driven kind: it waits for it, and does not reopen itself."""
    PERIOD_TYPES = [{**period_type("event", "event_start", "event_end"), "level": 20},
                    stacked("day", "event", interval_days=1)]
    AWARDS = []

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.server.apply_schema_bundle(EVENT_TYPES)

    async def test_the_window_waits_for_the_kind_it_needs(self):
        await self.pm.tick()
        self.assertNotIn("day", self.pm.open)
        await self.c.push_events({"name": "event_start", "data": {}})
        await self.pm.tick()
        self.assertIn("day", self.pm.open)

    async def test_closing_the_event_closes_the_window_and_the_next_tick_does_not_reopen_it(self):
        await self.c.push_events({"name": "event_start", "data": {}})
        await self.pm.tick()
        day_id = self.pm.open["day"].id
        await self.c.push_events({"name": "event_end", "data": {}})
        self.assertNotIn("day", self.pm.open)
        self.assertIsNotNone(self.repo.periods[day_id]["ended_at"])
        await self.pm.tick()
        self.assertNotIn("day", self.pm.open)
