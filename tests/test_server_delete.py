"""Deleting a server deletes it with all its data, once its short name confirms it."""
import unittest
from unittest import mock

from pulsestats.api.web.repository import WebRepository
from tests.test_web_api import WebBase


class FakeDb:
    """Records the deletes; a table "holds" rows until a delete returns fewer than a chunk."""

    def __init__(self, rows):
        self.rows = dict(rows)
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append(query)
        table = query.split("FROM ")[1].split(" ")[0]
        chunk = WebRepository._DELETE_CHUNK
        left = self.rows.get(table, 0)
        gone = min(left, chunk) if "LIMIT" in query else left or 1
        self.rows[table] = left - gone
        return gone


class DeleteServerSqlTests(unittest.TestCase):
    def test_the_data_goes_first_in_the_order_the_foreign_keys_allow_and_in_chunks(self):
        db = FakeDb({"pulsestats_events": WebRepository._DELETE_CHUNK * 2 + 3, "pulsestats_entities": 10})
        WebRepository(db).delete_server(7)
        tables = [query.split("FROM ")[1].split(" ")[0] for query in db.queries]
        self.assertEqual(tables[:3], ["pulsestats_events"] * 3)         # 5000, 5000, then 3: done
        order = list(dict.fromkeys(tables))
        for before, after in (("pulsestats_events", "pulsestats_event_types"),
                              ("pulsestats_award_definitions", "pulsestats_entity_types"),
                              ("pulsestats_stat_definitions", "pulsestats_entity_types"),
                              ("pulsestats_entities", "pulsestats_entity_types"),
                              ("pulsestats_periods", "pulsestats_period_types")):
            self.assertLess(order.index(before), order.index(after), (before, after))
        self.assertEqual(order[-1], "pulsestats_servers")
        self.assertIn("WHERE id = %s", db.queries[-1])


class DeleteServerApiTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        created = await self.admin.post("/api/servers", {"game": "css", "name": "Gone soon", "short_name": "gone",
                                                         "ip": "203.0.113.30", "port": 27017})
        self.assertEqual(created.status, 201, created.text)

    async def test_it_needs_the_short_name_to_confirm(self):
        refused = await self.admin.delete("/api/servers/gone")
        self.assertEqual(refused.status, 400)
        self.assertIn("confirm=gone", refused.text)
        self.assertEqual((await self.admin.delete("/api/servers/gone", confirm="Gone soon")).status, 400)
        self.assertEqual((await self.admin.get("/api/servers/gone")).status, 200)        # still there

    async def test_confirmed_it_is_deleted_and_audited(self):
        deleted = await self.admin.delete("/api/servers/gone", confirm="gone")
        self.assertEqual(deleted.status, 200, deleted.text)
        self.assertEqual((await self.admin.get("/api/servers/gone")).status, 404)
        self.assertIn("server.delete", [row["action"] for row in self.web_repo.audit])

    async def test_a_connected_server_is_not_deleted(self):
        server = next(s for s in self.handler.server_manager.servers.values() if s.short_name == "gone")
        with mock.patch.object(type(server), "is_online", new_callable=mock.PropertyMock, return_value=True):
            self.assertEqual((await self.admin.delete("/api/servers/gone", confirm="gone")).status, 409)
