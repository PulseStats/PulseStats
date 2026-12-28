"""
The chat of one period (#273): what was said during a map, a day, a week.

`GET .../entity-types/<code>/entities?period=<id>` narrows a listing to the entities created while that period was
open - an open one runs until now - the same range `created_since` / `created_before` narrow, which it is
intersected with. The answer's `period` names it, so the page can say whose chat it is.
"""
from datetime import timedelta

from pulsestats.utils.common import utcnow
from tests.test_integration import A, B
from tests.test_web_api import PERIOD_EVENTS, WebBase, period_type

CHAT = "/api/servers/test1/entity-types/chat/entities"


class ChatPerPeriodTests(WebBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", 1)
        await self.c.connect_player(B, "Bob", 2)

        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        self.first_map = self.server.period_manager.open["map"].id
        await self.c.push_events(
            {"name": "chat_message", "data": {"player": A, "chat": "m1", "text": "gl hf"}},
            {"name": "chat_message", "data": {"player": B, "chat": "m2", "text": "rush B"}},
        )
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_b"}})
        self.second_map = self.server.period_manager.open["map"].id
        await self.c.push_events({"name": "chat_message", "data": {"player": A, "chat": "m3", "text": "gg"}})
        await self.server.flush()

        # everything above happened within one second: spread it out, so the windows are unambiguous
        start = utcnow() - timedelta(hours=2)
        periods = self.server.repository.periods
        periods[self.first_map].update(started_at=start, ended_at=start + timedelta(minutes=30))
        periods[self.second_map].update(started_at=start + timedelta(minutes=40))
        chat_type = self.server.entity_manager.get_entity_type_by_code("chat")
        for target_name, minutes in (("m1", 5), ("m2", 25), ("m3", 45)):
            entity_id = self.server.repository.entities[(chat_type.id, target_name)]
            self.server.repository.entity_created_at[entity_id] = start + timedelta(minutes=minutes)
        self.start = start

    async def listing(self, expected=200, **query):
        admin = await self.as_admin()
        response = await admin.get(CHAT, **query)
        self.assertEqual(response.status, expected, response.text)
        return response.json()

    @staticmethod
    def said(payload):
        return sorted(next(info["value"] for info in row["infos"] if info["info_key"] == "text")
                      for row in payload["items"])

    async def test_the_chat_of_one_map(self):
        payload = await self.listing(period=self.first_map)
        self.assertEqual(self.said(payload), ["gl hf", "rush B"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["period"]["id"], self.first_map)
        self.assertEqual(payload["period"]["kind"], "map")

    async def test_an_open_period_runs_until_now(self):
        payload = await self.listing(period=self.second_map)
        self.assertEqual(self.said(payload), ["gg"])
        self.assertTrue(payload["period"]["is_open"])

    async def test_the_last_line_of_somebody_who_left_is_kept(self):
        """The plugin sends its lines a few seconds later: their player may be gone by then."""
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                         "player": {"unique_id": B}}})
        await self.c.push_events({"name": "chat_message", "data": {"player": B, "chat": "m4", "text": "bye"}})
        await self.server.flush()
        payload = await self.listing()
        self.assertIn("bye", self.said(payload))
        line = next(row for row in payload["items"] if row["target_name"] == "m4")
        self.assertIn(B, str(next(info["value"] for info in line["infos"] if info["info_key"] == "player")))

    async def test_no_period_is_the_whole_log(self):
        payload = await self.listing()
        self.assertEqual(self.said(payload), ["gg", "gl hf", "rush B"])
        self.assertIsNone(payload["period"])

    async def test_a_range_sent_with_it_narrows_it_further(self):
        since = (self.start + timedelta(minutes=10)).isoformat() + "Z"
        payload = await self.listing(period=self.first_map, created_since=since)
        self.assertEqual(self.said(payload), ["rush B"])

    async def test_it_combines_with_a_search(self):
        payload = await self.listing(period=self.first_map, search="Alice")
        self.assertEqual(self.said(payload), ["gl hf"])

    async def test_an_unknown_period_is_a_404(self):
        await self.listing(expected=404, period=999999)

    async def test_a_period_of_another_server_is_a_404(self):
        self.server.repository.periods[self.first_map]["server_id"] = 999
        await self.listing(expected=404, period=self.first_map)

    async def test_go_to_message_leaves_the_period(self):
        """?around= opens the whole log: it refuses a period like any other narrowing (#272)."""
        payload = await self.listing(expected=400, period=self.first_map, around=1)
        self.assertIn("period", str(payload))
