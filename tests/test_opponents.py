"""
Who a player's stats were against, derived from a pack's own rules rather than from any hardcoded event or role:
the zombie pack counts a human's infection as their death and an infection as the infector's, and both name the
other player of the event.
"""
import unittest

from pulsestats.api.web import opponents
from tests.MemoryWebRepository import MemoryWebRepository
from tests.packs import load_pack, start_pack_server
from tests.test_integration import A, B, C, FakeGameServer, death


class ZombieOpponentsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler, self.repo = await start_pack_server(load_pack("css_zombie.json"), {"MinPlayers": 0})
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.web_repo = MemoryWebRepository(self.repo)
        self.game = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.game.close)
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.connect_player(C, "Carol", 3)

    async def push(self, events):
        reply = await self.game.push_events(*events)
        self.assertTrue(reply["success"], reply)
        await self.server.flush()

    async def opponents_of(self, target):
        player_type = self.server.entity_manager.player_entity_type
        entity_id = int(self.web_repo.get_entity_row(player_type.id, target)["id"])
        stats = opponents.plan(self.server, True)
        types = sorted({event_type_id for stat in stats for event_type_id in stat.rules})
        events, capped = self.web_repo.player_events(self.server.id, entity_id, types)
        participants = self.web_repo.event_participants([row["id"] for row in events])
        return (opponents.aggregate(self.server, stats, entity_id, events, participants),
                {stat.definition.stat_key for stat in stats}, capped)

    async def test_infections_deaths_and_kills_name_the_other_player(self):
        await self.push([
            {"name": "player_infect", "seq": 1, "data": {"attacker": B, "victim": A}},
            {"name": "player_infect", "seq": 2, "data": {"attacker": A, "victim": C}},
            death(3, A, B),
        ])

        alice, keys, capped = await self.opponents_of(A)
        self.assertFalse(capped)
        # `player_hurt` has the attacker and the victim as its player pair, so dealt damage has opponents too (it is
        # only empty here because no hurt happened); `infections_super` is counted for the `super` role, outside
        # the event's player pair, so it has none
        self.assertNotIn("infections_super", keys)
        self.assertIn("damage_total", keys)
        by_key = {section["stat_key"]: section for section in alice}
        self.assertNotIn("damage_total", by_key)
        self.assertEqual([(one["name"], one["count"]) for one in by_key["deaths"]["opponents"]], [("Bob", 1)])
        self.assertEqual([(one["name"], one["count"]) for one in by_key["infections"]["opponents"]], [("Carol", 1)])
        self.assertEqual([(one["name"], one["count"]) for one in by_key["zombie_kills"]["opponents"]], [("Bob", 1)])

        bob, _keys, _capped = await self.opponents_of(B)
        by_key = {section["stat_key"]: section for section in bob}
        self.assertEqual([(one["name"], one["count"]) for one in by_key["infections"]["opponents"]],
                         [("Alice", 1)])
        self.assertEqual([(one["name"], one["count"]) for one in by_key["deaths"]["opponents"]], [("Alice", 1)])
