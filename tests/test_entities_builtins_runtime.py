"""
Reads and untrackable ids must not create entities, a restart keeps what an admin changed on built-in events,
and the server's runtime data (current map, last connection) reaches the database.
"""
import unittest

from pulsestats.player.PlayerManager import normalize_unique_id
from tests.test_integration import IntegrationBase, death, A, B


class NoJunkEntityTests(IntegrationBase):
    def entity_rows(self):
        return len(self.repo.entities)

    async def test_get_entity_does_not_create_it(self):
        c = await self.client()
        before = self.entity_rows()
        reply = await c.get_entity("player", "76561198999999999")
        self.assertFalse(reply["success"])
        self.assertIn("Unknown target_name", reply["error"]["message"])
        self.assertEqual(self.entity_rows(), before)

    async def test_get_entity_still_finds_a_stored_entity(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        await self.server.flush()
        handler2 = await self.make_handler(self.repo)                 # a fresh daemon: nothing in its cache
        c2 = await self.client_of(handler2)
        reply = await c2.get_entity("player", A)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["stats"]["kills"], 1)

    async def client_of(self, handler):
        from tests.test_integration import FakeGameServer
        c = await FakeGameServer.connect(handler.server.bound_port)
        self.addAsyncCleanup(c.close)
        return c

    async def test_untrackable_ids_in_an_event_count_for_nobody(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        before = self.entity_rows()
        for seq, victim in enumerate(("STEAM_ID_PENDING", "STEAM_ID_LAN", "0", " "), start=1):
            reply = await c.push_events(death(seq, A, victim))
            self.assertTrue(reply["success"], reply)
        players = self.server.entity_manager.player_entity_type
        self.assertIsNone(players.get_entity_by_targetname("STEAM_ID_PENDING"))
        self.assertIsNone(players.get_entity_by_targetname("STEAM_ID_LAN"))
        self.assertEqual(self.entity_rows(), before + 1)              # + the weapon entity "ak47", no player

    async def test_a_numeric_unique_id_disconnects_too(self):
        c = await self.client()
        await c.request({"method": "push", "push": {"type": "player", "action": "connect",
                                                    "player": {"unique_id": 76561198000000001, "name": "Alice"}}})
        self.assertEqual(self.server.player_manager.human_count, 1)
        reply = await c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                            "player": {"unique_id": 76561198000000001}}})
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        self.assertEqual(self.server.player_manager.human_count, 0)

    def test_normalize_unique_id(self):
        self.assertEqual(normalize_unique_id(" 76561198000000001 "), "76561198000000001")
        self.assertEqual(normalize_unique_id(76561198000000001), "76561198000000001")
        for raw in ("STEAM_ID_PENDING", "STEAM_ID_LAN", "STEAM_ID_STOP_IGNORING_RETVALS", "", "0", None, True, 1.5, "x" * 65):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_unique_id(raw))


class BuiltinEventTests(IntegrationBase):
    async def test_disabling_a_builtin_event_survives_restarts(self):
        self.repo.event_types[(1, "player_connect")]["is_active"] = False        # what an admin does in the panel
        for _ in range(2):
            handler = await self.make_handler(self.repo)
            event = handler.server_manager.get_server_by_id(1).event_manager.get_event_by_name("player_connect")
            self.assertFalse(event.is_active)
            self.assertFalse(self.repo.event_types[(1, "player_connect")]["is_active"])
            self.assertTrue(event.builtin)

    async def test_builtin_roles_are_saved_when_they_change(self):
        row = self.repo.event_types[(1, "player_disconnect")]
        self.repo.event_roles[row["id"]] = []                                    # roles lost / changed in the database
        row["event_displayname"] = "old name"
        handler = await self.make_handler(self.repo)
        event = handler.server_manager.get_server_by_id(1).event_manager.get_event_by_name("player_disconnect")
        self.assertEqual(event.event_displayname, "Player disconnected")
        self.assertEqual([key for key, _type_id in self.repo.event_roles[row["id"]]], ["player"])

    async def test_an_unchanged_builtin_is_not_written(self):
        calls = []
        good = self.repo.upsert_event_type
        self.repo.upsert_event_type = lambda *args: calls.append(args[1]) or good(*args)
        await self.make_handler(self.repo)
        self.assertEqual(calls, [])


class RuntimeTests(IntegrationBase):
    async def test_the_current_map_is_saved_and_returned(self):
        c = await self.client()
        await c.request({"method": "push", "push": {"type": "server", "server": {"map": "ze_mako_reactor_v5_3", "max_players": 64}}})
        self.assertEqual(self.repo.server_runtime[1]["current_map"], "ze_mako_reactor_v5_3")
        # a map change right after is written at once (player counts are throttled, maps are not)
        await c.request({"method": "push", "push": {"type": "server", "server": {"map": "ze_atix_panic"}}})
        self.assertEqual(self.repo.server_runtime[1]["current_map"], "ze_atix_panic")
        reply = await c.request({"method": "get", "get": {"type": "server"}})
        self.assertEqual(reply["data"]["map"], "ze_atix_panic")

    async def test_bad_map_values_are_ignored(self):
        c = await self.client()
        for value in ("", "   ", "x" * 65, 42, None):
            await c.request({"method": "push", "push": {"type": "server", "server": {"map": value}}})
        self.assertEqual(self.server.current_map, "")

    async def test_connect_sets_last_connected(self):
        await self.client()
        self.assertIsNotNone(self.repo.server_runtime[1].get("last_connected"))


if __name__ == "__main__":
    unittest.main()
