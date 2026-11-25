"""
Countdowns (pulsestats_countdowns, api/web/countdowns.py): "what is this server counting down to" (#232).

Two halves, tested as two:

  * the arithmetic (CountdownResolveTests) - given a schedule, an open period or a typed date, which moment is
    it counting down to, and what does a reader need to be told? No HTTP, no daemon.
  * the API (CountdownApiTests) - the CRUD, who may see it, and what a row whose target went away says. The
    point of the resolution happening on every read is that nothing is stored: a schedule that ran a minute ago
    moves its countdown without anything being written, and that is what the tests assert.
"""
import unittest
from datetime import datetime, timedelta

from pulsestats.api.web import countdowns as cd
from pulsestats.utils.common import utcnow
from tests.test_integration import A
from tests.test_periods_awards import PERIOD_EVENTS, period_type
from tests.WebClient import WebClient
from tests.test_web_api import WebBase

NOW = datetime(2026, 11, 25, 12, 0, 0)


def schedule(**fields):
    return {"id": 1, "name": "Daily reset", "interval_hours": 24, "is_active": 1, "last_run_at": None, **fields}


def row(**fields):
    return {"id": 1, "name": "c", "title": "C", "source": "manual", "schedule_id": None, "period_kind": None,
            "ends_at": None, "repeat_hours": None, "created_at": NOW - timedelta(days=1), **fields}


class FakePeriod:
    def __init__(self, started_at):
        self.started_at = started_at


class CountdownResolveTests(unittest.TestCase):
    """The arithmetic on its own: one function, no HTTP and no daemon to stand up."""

    # ---------------------------------------------------------------- a schedule's next run
    def test_a_schedule_counts_down_to_its_last_run_plus_its_interval(self):
        resolved = cd.resolve(row(source="schedule", schedule_id=1),
                              schedule=schedule(last_run_at=NOW - timedelta(hours=4), interval_hours=24), now=NOW)
        self.assertEqual(resolved["ends_at"], NOW + timedelta(hours=20))
        self.assertEqual(resolved["state"], cd.STATE_COUNTING)
        self.assertAlmostEqual(resolved["seconds_left"], 20 * 3600)

    def test_a_schedule_that_never_ran_is_due_rather_than_unknown(self):
        """It runs at the next check: "due" is the truth, and a clock would be a guess."""
        resolved = cd.resolve(row(source="schedule", schedule_id=1), schedule=schedule(last_run_at=None), now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_DUE)
        self.assertIsNone(resolved["ends_at"])

    def test_a_schedule_whose_interval_already_elapsed_is_due(self):
        resolved = cd.resolve(row(source="schedule", schedule_id=1),
                              schedule=schedule(last_run_at=NOW - timedelta(days=3), interval_hours=24), now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_DUE)
        self.assertLess(resolved["seconds_left"], 0)

    def test_a_schedule_that_is_gone_or_switched_off_has_nothing_to_count(self):
        for target in (None, schedule(is_active=0, last_run_at=NOW)):
            resolved = cd.resolve(row(source="schedule", schedule_id=1), schedule=target, now=NOW)
            self.assertEqual(resolved["state"], cd.STATE_UNKNOWN)
            self.assertIsNone(resolved["ends_at"])

    # ---------------------------------------------------------------- a period's end
    def test_a_fixed_window_counts_down_to_where_it_rolls_over(self):
        """The same arithmetic PeriodManager uses, so the clock hits zero when the period actually closes."""
        resolved = cd.resolve(row(source="period", period_kind="today"),
                              period=FakePeriod(NOW - timedelta(hours=12)), interval_days=1, now=NOW)
        self.assertEqual(resolved["ends_at"], datetime(2026, 11, 26))
        self.assertEqual(resolved["state"], cd.STATE_COUNTING)
        self.assertEqual(resolved["started_at"], NOW - timedelta(hours=12))

    def test_a_period_that_ends_on_an_event_counts_up_instead(self):
        """A map has no predictable end, so the honest answer is "it started then", not a made-up deadline."""
        resolved = cd.resolve(row(source="period", period_kind="map"),
                              period=FakePeriod(NOW - timedelta(minutes=9)), interval_days=None, now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_OPEN)
        self.assertIsNone(resolved["ends_at"])
        self.assertEqual(resolved["started_at"], NOW - timedelta(minutes=9))

    def test_a_kind_with_nothing_open_has_nothing_to_count(self):
        resolved = cd.resolve(row(source="period", period_kind="today"), period=None, interval_days=1, now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_UNKNOWN)

    # ---------------------------------------------------------------- a date somebody typed
    def test_a_manual_date_in_the_future_counts_down_to_it(self):
        resolved = cd.resolve(row(ends_at=NOW + timedelta(days=2)), now=NOW)
        self.assertEqual(resolved["ends_at"], NOW + timedelta(days=2))
        self.assertEqual(resolved["state"], cd.STATE_COUNTING)

    def test_a_one_off_date_that_passed_has_ended(self):
        resolved = cd.resolve(row(ends_at=NOW - timedelta(hours=1)), now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_ENDED)
        self.assertLess(resolved["seconds_left"], 0)

    def test_a_repeating_date_rolls_forward_in_whole_steps(self):
        """A weekly event at 20:00 nobody touched for a month is still at 20:00: whole steps, not now + delta."""
        start = datetime(2026, 11, 6, 20, 0, 0)                      # a Friday, three weeks before NOW
        resolved = cd.resolve(row(ends_at=start, repeat_hours=24 * 7), now=NOW)
        self.assertEqual(resolved["ends_at"], datetime(2026, 11, 27, 20, 0, 0))
        self.assertEqual(resolved["ends_at"].hour, 20)
        self.assertEqual(resolved["state"], cd.STATE_COUNTING)

    def test_a_repeating_date_still_in_the_future_is_left_alone(self):
        resolved = cd.resolve(row(ends_at=NOW + timedelta(hours=2), repeat_hours=24), now=NOW)
        self.assertEqual(resolved["ends_at"], NOW + timedelta(hours=2))

    def test_a_manual_countdown_with_no_date_has_nothing_to_count(self):
        resolved = cd.resolve(row(ends_at=None), now=NOW)
        self.assertEqual(resolved["state"], cd.STATE_UNKNOWN)


class CountdownApiTests(WebBase):
    """The panel's CRUD, and what each source answers over HTTP."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend([period_type("map", "map_start", "map_end", "map", level=10),
                                       period_type("today", interval_days=1, level=30)])
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        await self.server.period_manager.tick()      # nothing ticks in a test: the day is opened by hand
        self.admin = await self.as_admin()

    async def make(self, **fields):
        body = {"name": "next-reset", "title": "Next reset", "source": "manual",
                "ends_at": (utcnow() + timedelta(hours=5)).isoformat(), **fields}
        response = await self.admin.post("/api/servers/test1/countdowns", body)
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    async def listing(self, client=None, **params):
        response = await (client or self.admin).get("/api/servers/test1/countdowns", **params)
        self.assertEqual(response.status, 200, response.text)
        return response.json()["items"]

    async def add_schedule(self, **fields):
        body = {"name": "Daily reset", "entity_type": "player", "action": "reset_stats", "interval_hours": 24,
                **fields}
        response = await self.admin.post("/api/servers/test1/schedules", body)
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    # ---------------------------------------------------------------- the CRUD
    async def test_a_countdown_is_created_read_edited_and_deleted(self):
        created = await self.make(description="Stats go back to zero.")
        self.assertEqual((created["title"], created["source"]), ("Next reset", "manual"))
        self.assertEqual(created["state"], "counting")
        self.assertGreater(created["seconds_left"], 0)

        self.assertEqual([item["name"] for item in await self.listing()], ["next-reset"])

        patched = await self.admin.patch(f"/api/servers/test1/countdowns/{created['id']}",
                                         {"title": "The big reset", "show_on_overview": False})
        self.assertEqual(patched.status, 200, patched.text)
        self.assertEqual(patched.json()["title"], "The big reset")
        self.assertFalse(patched.json()["show_on_overview"])

        self.assertEqual((await self.admin.delete(f"/api/servers/test1/countdowns/{created['id']}")).status, 200)
        self.assertEqual(await self.listing(), [])

    async def test_the_title_and_the_description_are_the_readers_words(self):
        """The issue's own ask: a countdown carries a title and a description of its own, not the target's name."""
        created = await self.make(title="Map vote night", description="We play the community's picks.")
        self.assertEqual(created["title"], "Map vote night")
        self.assertEqual(created["description"], "We play the community's picks.")

    async def test_two_countdowns_cannot_share_a_name(self):
        await self.make()
        duplicate = await self.admin.post("/api/servers/test1/countdowns", {
            "name": "next-reset", "title": "Another", "source": "manual", "ends_at": "2027-01-01T00:00:00Z"})
        self.assertEqual(duplicate.status, 409, duplicate.text)

    async def test_a_required_field_cannot_be_nulled(self):
        created = await self.make()
        nulled = await self.admin.patch(f"/api/servers/test1/countdowns/{created['id']}", {"title": None})
        self.assertEqual(nulled.status, 400, nulled.text)

    async def test_an_unknown_countdown_is_a_404(self):
        self.assertEqual((await self.admin.patch("/api/servers/test1/countdowns/999", {"title": "x"})).status, 404)
        self.assertEqual((await self.admin.delete("/api/servers/test1/countdowns/999")).status, 404)

    # ---------------------------------------------------------------- a source needs its target
    async def test_each_source_needs_the_field_it_counts_down_to(self):
        cases = [
            {"source": "manual", "ends_at": None},
            {"source": "schedule"},
            {"source": "period"},
        ]
        for extra in cases:
            body = {"name": f"c-{extra['source']}-{len(extra)}", "title": "C", **extra}
            response = await self.admin.post("/api/servers/test1/countdowns", body)
            self.assertEqual(response.status, 422, f"{extra}: {response.text}")

    async def test_a_patch_that_changes_the_source_is_checked_against_the_whole_row(self):
        """Only `source` is sent, so the check has to read the row as it WILL be, not as the body is."""
        created = await self.make()
        response = await self.admin.patch(f"/api/servers/test1/countdowns/{created['id']}", {"source": "period"})
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("period_kind", response.json()["detail"])

    async def test_a_source_must_point_at_something_this_server_has(self):
        missing_schedule = await self.admin.post("/api/servers/test1/countdowns", {
            "name": "c1", "title": "C", "source": "schedule", "schedule_id": 4242})
        self.assertEqual(missing_schedule.status, 404, missing_schedule.text)
        missing_kind = await self.admin.post("/api/servers/test1/countdowns", {
            "name": "c2", "title": "C", "source": "period", "period_kind": "fortnight"})
        self.assertEqual(missing_kind.status, 404, missing_kind.text)

    # ---------------------------------------------------------------- what each source reads
    async def test_a_schedule_countdown_follows_that_schedule(self):
        created_schedule = await self.add_schedule()
        created = await self.make(name="reset", source="schedule", ends_at=None,
                                  schedule_id=created_schedule["id"])
        self.assertEqual(created["source_name"], "Daily reset")      # the schedule's name, not its id
        self.assertEqual(created["state"], "due")                    # it never ran: the next check runs it

        # it ran: the countdown moves, and nothing about the countdown row was written
        self.repo.schedules[created_schedule["id"]]["last_run_at"] = utcnow()
        item = next(item for item in await self.listing() if item["id"] == created["id"])
        self.assertEqual(item["state"], "counting")
        self.assertAlmostEqual(item["seconds_left"], 24 * 3600, delta=60)

    async def test_a_schedule_countdown_dies_with_its_schedule(self):
        """ON DELETE CASCADE in MySQL; over HTTP the row simply stops having anything to count."""
        created_schedule = await self.add_schedule()
        created = await self.make(name="reset", source="schedule", ends_at=None,
                                  schedule_id=created_schedule["id"])
        self.repo.schedules.pop(created_schedule["id"])
        item = next(item for item in await self.listing() if item["id"] == created["id"])
        self.assertEqual(item["state"], "unknown")

    async def test_a_period_countdown_counts_down_to_the_end_of_the_open_day(self):
        created = await self.make(name="day", source="period", ends_at=None, period_kind="today")
        self.assertEqual(created["state"], "counting")
        self.assertIsNotNone(created["ends_at"])
        self.assertIsNotNone(created["started_at"])
        self.assertLessEqual(created["seconds_left"], 24 * 3600)

    async def test_a_period_countdown_names_the_open_period_so_it_can_be_opened(self):
        """A clock on a period that cannot be opened is a fact with no way in: the period page holds the rest."""
        created = await self.make(name="day", source="period", ends_at=None, period_kind="today")
        self.assertEqual(created["period_id"], self.server.period_manager.open["today"].id)

    async def test_a_countdown_on_nothing_open_has_no_period_to_open(self):
        await self.server.period_manager.close_period("today", utcnow())
        created = await self.make(name="day", source="period", ends_at=None, period_kind="today")
        self.assertIsNone(created["period_id"])
        self.assertEqual(created["state"], "unknown")

    async def test_only_a_period_countdown_has_a_period_to_open(self):
        manual = await self.make(name="date")
        self.assertIsNone(manual["period_id"])
        schedule = await self.make(name="reset", source="schedule", ends_at=None,
                                   schedule_id=(await self.add_schedule())["id"])
        self.assertIsNone(schedule["period_id"])

    async def test_a_period_that_ends_on_an_event_counts_up(self):
        game_client = await self.client()
        await game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        created = await self.make(name="map", source="period", ends_at=None, period_kind="map")
        self.assertEqual(created["state"], "open")
        self.assertIsNone(created["ends_at"])
        self.assertIsNotNone(created["started_at"])
        # the one that counts UP is the one most worth opening: "what is going on in this map" is the question
        self.assertEqual(created["period_id"], self.server.period_manager.open["map"].id)

    # ---------------------------------------------------------------- the entity it is about
    async def test_a_countdown_can_name_the_entity_it_is_about(self):
        """The issue's "append an entity to track it": the map they are going to play, with its picture."""
        game_client = await self.client()
        await game_client.push_events({"name": "map_start", "data": {"map": "ze_friday"}})
        await self.server.flush()
        created = await self.make(entity_type="map", target_name="ze_friday")
        self.assertEqual(created["target"]["target_name"], "ze_friday")
        self.assertEqual(created["target"]["type"], "map")
        self.assertIn("image", created["target"])

    async def test_an_entity_needs_both_halves_of_its_name(self):
        response = await self.admin.post("/api/servers/test1/countdowns", {
            "name": "half", "title": "C", "source": "manual", "ends_at": "2027-01-01T00:00:00Z",
            "entity_type": "map"})
        self.assertEqual(response.status, 422, response.text)

    async def test_an_entity_this_server_does_not_have_is_a_404(self):
        response = await self.admin.post("/api/servers/test1/countdowns", {
            "name": "ghost", "title": "C", "source": "manual", "ends_at": "2027-01-01T00:00:00Z",
            "entity_type": "map", "target_name": "ze_nowhere"})
        self.assertEqual(response.status, 404, response.text)

    async def test_a_player_is_an_entity_a_countdown_can_be_about(self):
        """Nothing restricts it to maps: any type the server tracks (an event entity, a team) can be the subject."""
        game_client = await self.client()
        await game_client.connect_player(A, "Alice", 1)
        await self.server.flush()
        created = await self.make(entity_type="player", target_name=A)
        self.assertEqual(created["target"]["target_name"], A)

    # ---------------------------------------------------------------- who sees what
    async def test_the_overview_asks_only_for_the_ones_an_operator_chose_to_show(self):
        shown = await self.make(name="shown")
        await self.make(name="hidden", show_on_overview=False)
        await self.make(name="inactive", is_active=False)
        self.assertEqual([item["name"] for item in await self.listing(shown="true")], [shown["name"]])
        self.assertEqual(len(await self.listing()), 3)                # the editor still sees all three

    async def test_a_reader_only_ever_gets_the_ones_switched_on_even_without_the_parameter(self):
        """`show_on_overview` off means "not for readers": dropping `?shown` must not hand over the drafts."""
        shown = await self.make(name="shown")
        await self.make(name="hidden", show_on_overview=False)
        await self.make(name="inactive", is_active=False)
        visitor = WebClient(self.app)
        self.assertEqual([item["name"] for item in await self.listing(visitor)], [shown["name"]])

    async def test_a_visitor_reads_countdowns_but_cannot_touch_them(self):
        """A countdown is for readers - that is the point of putting one on the overview."""
        created = await self.make()
        visitor = WebClient(self.app)        # self.admin is signed in; a visitor is nobody
        self.assertEqual([item["id"] for item in await self.listing(visitor, shown="true")], [created["id"]])
        for response in (
            await visitor.post("/api/servers/test1/countdowns",
                               {"name": "x", "title": "X", "source": "manual", "ends_at": "2027-01-01T00:00:00Z"}),
            await visitor.patch(f"/api/servers/test1/countdowns/{created['id']}", {"title": "X"}),
            await visitor.delete(f"/api/servers/test1/countdowns/{created['id']}"),
        ):
            self.assertIn(response.status, (401, 403), response.text)

    async def test_the_soonest_one_comes_first_and_the_ones_with_nothing_to_count_come_last(self):
        await self.make(name="later", ends_at=(utcnow() + timedelta(days=3)).isoformat())
        await self.make(name="sooner", ends_at=(utcnow() + timedelta(hours=1)).isoformat())
        await self.make(name="nothing", source="schedule", ends_at=None,
                        schedule_id=(await self.add_schedule())["id"])
        self.assertEqual([item["name"] for item in await self.listing()], ["sooner", "later", "nothing"])

    # ---------------------------------------------------------------- the editor's own view of a manual date
    async def test_the_editor_is_given_the_date_as_it_was_typed(self):
        """`ends_at` is rolled forward for the reader; `set_for` is the stored value, which is what a form edits."""
        start = (utcnow() - timedelta(days=2)).replace(microsecond=0)
        created = await self.make(ends_at=start.isoformat(), repeat_hours=24)
        self.assertEqual(created["set_for"][:19], start.isoformat()[:19])
        self.assertGreater(created["seconds_left"], 0)                # the reader sees the next occurrence
        self.assertNotEqual(created["ends_at"], created["set_for"])
