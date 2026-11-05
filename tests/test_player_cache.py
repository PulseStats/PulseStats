"""
#14: players are only kept in memory while they are online. Once a player is offline, written and unused for
OFFLINE_PLAYER_TTL_SECONDS, the flush removes it from the cache; whoever needs it next loads it again from the database.
Every other entity (weapons, maps, the server...) is loaded at startup.
"""
import unittest

from pulsestats.Constants import OFFLINE_PLAYER_TTL_SECONDS
from tests.test_integration import IntegrationBase, death, A, B


class PlayerCacheTests(IntegrationBase):
    @property
    def players(self):
        return self.server.entity_manager.player_entity_type

    def cached(self, unique_id):
        return unique_id in self.players.entities

    def age(self, *unique_ids):
        """Pretend nothing used these players for longer than the TTL."""
        for unique_id in unique_ids:
            self.players.entities[unique_id].last_used -= OFFLINE_PLAYER_TTL_SECONDS + 1

    async def disconnect(self, client, unique_id):
        return await client.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                                "player": {"unique_id": unique_id}}})

    async def test_an_offline_player_leaves_the_cache_after_the_flush(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))                  # B is not connected: loaded by SteamID
        await self.disconnect(c, A)
        await self.server.flush()
        self.assertTrue(self.cached(A) and self.cached(B))   # used a moment ago: kept for now
        self.age(A, B)
        await self.server.flush()
        self.assertFalse(self.cached(A) or self.cached(B))

        await c.connect_player(A, "Alice", 1)                # back: loaded again with its stats
        self.assertEqual(self.stat("player", A, "kills"), 1)
        reply = await c.get_entity("player", B)
        self.assertEqual(reply["data"]["stats"]["deaths"], 1, reply)

    async def test_online_players_stay(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        self.age(A)
        await self.server.flush()
        self.assertTrue(self.cached(A))

    async def test_a_player_with_unwritten_changes_stays_until_they_are_written(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        self.age(A, B)
        original = self.repo.write_batch

        def failing(batch):
            raise RuntimeError("database down")
        self.repo.write_batch = failing
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.assertTrue(self.cached(B))                      # its death is not in the database yet
        self.repo.write_batch = original
        await self.server.flush()
        self.assertFalse(self.cached(B))
        self.assertEqual(self.repo.stat_values[(self.repo.entities[(self.players.id, B)],
                                                self.players.stats["deaths"].id)]["value_int"], 1)

    async def test_a_late_event_after_the_eviction_counts_on_the_stored_value(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()
        self.age(B)
        await self.server.flush()
        self.assertFalse(self.cached(B))
        await c.push_events(death(3, A, B))
        self.assertEqual(self.stat("player", B, "deaths"), 3)

    async def test_an_evicted_player_changed_by_a_running_event_comes_back(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        await self.server.flush()
        held = self.players.entities[B]                      # what an event that started before the eviction holds
        self.age(B)
        await self.server.flush()
        self.assertFalse(self.cached(B))
        held.set_stat_value("deaths", 5)                     # the event applies its change after the eviction
        self.assertIs(self.players.get_entity_by_targetname(B), held)
        self.assertIn(held, self.server.entity_manager.dirty_entities)


class StartupLoadTests(IntegrationBase):
    async def test_a_restart_loads_every_entity_except_the_players(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events({"name": "map_start", "seq": 1, "data": {"map": "ze_x"}}, death(2, A, B, weapon="awp"))
        await c.request({"method": "push", "push": {"type": "info", "entity_type": "weapon", "target_name": "awp",
                                                    "info_key": "slot", "value": "primary"}})
        await c.request({"method": "push", "push": {"type": "info", "entity_type": "server", "target_name": "test1",
                                                    "info_key": "current_map", "value": "ze_x"}})
        await self.server.flush()

        loads = []
        original = self.repo.get_or_create_entity
        self.repo.get_or_create_entity = lambda *args: (loads.append(args), original(*args))[1]
        handler = await self.make_handler(self.repo)                 # a fresh daemon on the same database
        em = handler.server_manager.get_server_by_id(1).entity_manager
        awp = em.get_entity_type(code="weapon").get_entity_by_targetname("awp")
        self.assertIsNotNone(awp)
        self.assertEqual(awp.get_stat_value("kills"), 1)
        self.assertEqual(awp.get_info_value("slot"), "primary")
        self.assertIsNotNone(em.get_entity_type(code="map").get_entity_by_targetname("ze_x"))
        self.assertEqual(em.player_entity_type.entities, {})           # players only when they connect
        self.assertEqual(loads, [])                                    # nothing was looked up one by one, not even the server
        # an entity info that names a map expands right after the restart
        server = handler.server_manager.get_server_by_id(1)
        self.assertEqual(server.to_context()["infos"]["current_map"]["target_name"], "ze_x")


if __name__ == "__main__":
    unittest.main()
