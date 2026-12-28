"""
Reads and untrackable ids must not create entities, a restart keeps what an admin changed on built-in events,
and the server's runtime data (current map, last connection) reaches the database.
"""
import asyncio
import unittest
import unittest.mock
from types import SimpleNamespace

from pulsestats.Constants import COUNTRY_ENTITY_TYPE, PLAYER_ENTITY_TYPE
from pulsestats.entity.EntityManager import EntityManager
from pulsestats.player.PlayerManager import normalize_unique_id
from tests.test_integration import IntegrationBase, FakeGameServer, death, A, B
from tests.MemoryRepository import MemoryRepository


class BuiltinEntityTypeTests(IntegrationBase):
    def test_country_is_created_as_a_builtin_type(self):
        manager = EntityManager(self.server, MemoryRepository())
        manager.load()

        country_type = manager.get_entity_type(code=COUNTRY_ENTITY_TYPE)
        self.assertIsNotNone(country_type)
        self.assertTrue(country_type.auto_create)

    def test_a_stored_builtin_without_auto_create_is_corrected_on_load(self):
        # a defaults clone written before auto_create existed (or by an older import_pack_to_defaults.py) can
        # leave a builtin's row with data={}: load() must still enforce auto_create, not just skip it because
        # the row already exists (regression: this broke the real-MySQL smoke test after the default flipped).
        repo = MemoryRepository()
        repo.entity_types[(1, PLAYER_ENTITY_TYPE)] = {"id": 99, "code": PLAYER_ENTITY_TYPE, "display_name": "Players", "data": {}}
        manager = EntityManager(self.server, repo)
        manager.load()

        player_type = manager.get_entity_type(code=PLAYER_ENTITY_TYPE)
        self.assertIsNotNone(player_type)
        self.assertTrue(player_type.auto_create)
        self.assertTrue(repo.entity_types[(1, PLAYER_ENTITY_TYPE)]["data"]["auto_create"])

    async def test_registering_a_builtin_without_auto_create_keeps_it(self):
        """A pack that only sets the players' columns (or turns the flag off) must not stop new players from counting."""
        c = await self.client()
        for code in ("player", "server", "country", "clan"):
            for data in ({"ranking_columns": ["@name"]}, {"auto_create": False}):
                with self.subTest(code=code, data=data):
                    reply = await c.request({"method": "register", "register": {"type": "entity_type", "entity_type": {
                        "code": code, "display_name": code, "data": data}}})
                    self.assertTrue(reply["success"], reply)
                    self.assertTrue(self.server.entity_manager.get_entity_type(code=code).auto_create)
                    self.assertTrue(self.repo.entity_types[(1, code)]["data"]["auto_create"])
        reply = await c.connect_player(A, "Alice", 1)
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        self.assertIsNotNone(self.server.player_manager.sessions[A].player)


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
        self.assertEqual(self.server.player_manager.counted_count, 1)
        reply = await c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                            "player": {"unique_id": 76561198000000001}}})
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        self.assertEqual(self.server.player_manager.counted_count, 0)

    def test_normalize_unique_id(self):
        self.assertEqual(normalize_unique_id(" 76561198000000001 "), "76561198000000001")
        self.assertEqual(normalize_unique_id(76561198000000001), "76561198000000001")
        for raw in ("STEAM_ID_PENDING", "STEAM_ID_LAN", "STEAM_ID_STOP_IGNORING_RETVALS", "", "0", None, True, 1.5, "x" * 65):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_unique_id(raw))


class BuiltinEventTests(IntegrationBase):
    async def test_name_change_updates_profile_alias_history_and_fires_event(self):
        c = await self.client()
        await c.connect_player(A, "Alice", userid=11)

        reply = await c.change_player_name(A, "Alice renamed")

        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["accepted"], 1)
        self.assertEqual(self.server.player_manager.sessions[A].name, "Alice renamed")
        player = self.server.player_manager.get_player(A)
        self.assertEqual(player.current_name, "Alice renamed")
        self.assertEqual(self.repo.players[player.id]["current_name"], "Alice renamed")
        self.assertEqual(self.repo.changes[(player.id, "name", "Alice renamed")], 1)
        self.assertEqual(len(self.logged(self.server.event_buffer, "player_changename")), 1)

        reply = await c.change_player_name(A, "Alice renamed")
        self.assertEqual(reply["data"]["accepted"], 0)
        self.assertEqual(self.repo.changes[(player.id, "name", "Alice renamed")], 1)
        self.assertEqual(len(self.logged(self.server.event_buffer, "player_changename")), 1)

    async def test_name_change_is_a_daemon_owned_builtin_event(self):
        event = self.server.event_manager.get_event_by_name("player_changename")
        self.assertIsNotNone(event)
        self.assertTrue(event.builtin)
        self.assertEqual(set(event.event_data), {"oldname", "newname"})
        self.assertEqual(set(event.roles), {"player"})

    async def test_player_privacy_settings_persist_and_filter_leaderboards_and_profiles(self):
        c = await self.client()
        await c.connect_player(A, "Alice", userid=11)
        await c.connect_player(B, "Bob", userid=12)
        alice = self.server.player_manager.get_player(A)
        bob = self.server.player_manager.get_player(B)
        alice.set_stat_value("kills", 20)
        bob.set_stat_value("kills", 10)
        await self.server.flush()

        updated = await c.set_player_privacy(A, True, False)
        self.assertTrue(updated["success"], updated)
        self.assertEqual(updated["data"]["privacy"], {"hide_rank": True, "hide_profile": False})

        # out of the ranking for everybody: another player, an admin, and themselves
        for viewer in ({"viewer_id": B}, {"viewer_id": B, "admin": True}, {"viewer_id": A}, {"viewer_id": A, "admin": True}):
            with self.subTest(**viewer):
                leaderboard = await c.request({"method": "get", "get": {
                    "type": "leaderboard", "entity_type": "player", "stat_key": "kills", "limit": 10, **viewer}})
                self.assertTrue(leaderboard["success"], leaderboard)
                self.assertEqual([row["target_name"] for row in leaderboard["data"]["rows"]], [B])

        updated = await c.set_player_privacy(A, False, True)
        self.assertTrue(updated["success"], updated)
        hidden = await c.get_entity("player", A, viewer_id=B)
        self.assertFalse(hidden["success"])
        self.assertIn("hidden their profile", hidden["error"]["message"])

        own = await c.get_entity("player", A, viewer_id=A)
        self.assertTrue(own["success"], own)
        self.assertEqual(own["data"]["privacy"], {"hide_rank": False, "hide_profile": True})
        admin = await c.get_entity("player", A, viewer_id=B, admin=True)
        self.assertTrue(admin["success"], admin)

    async def test_entity_stat_order_is_persisted_and_latest_change_is_first(self):
        c = await self.client()
        await c.connect_player(A, "Alice", userid=11)
        player = self.server.player_manager.get_player(A)
        player.set_stat_value("kills", 1)
        await self.server.flush()
        await asyncio.sleep(0.002)
        player.set_stat_value("deaths", 2)
        await self.server.flush()

        reply = await c.get_entity("player", A, viewer_id=A)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["stat_order"][:2], ["deaths", "kills"])
        self.assertIsNotNone(self.repo.stat_values[(player.id, player.type.stats["deaths"].id)]["updated_at"])

        restarted = await self.make_handler(self.repo)
        client = await FakeGameServer.connect(restarted.server.bound_port)
        self.addAsyncCleanup(client.close)
        reply = await client.get_entity("player", A, viewer_id=A)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["stat_order"][:2], ["deaths", "kills"])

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
    async def register_entity_info(self, info_key="active_region"):
        em = self.server.entity_manager
        await em.manage_entity_type_registry({"code": "region", "display_name": "Regions", "data": {"auto_create": True}})
        await em.info_manager.manage_info_registry({
            "entity_type": "server", "info_key": info_key, "display_name": "Active region",
            "value_type": "entity_region", "default_value": "",
        })

    async def push_server_info(self, client, info_key, value):
        return await client.request({"method": "push", "push": {
            "type": "info", "entity_type": "server", "target_name": self.server.short_name,
            "info_key": info_key, "value": value,
        }})

    async def test_server_push_updates_runtime_counts_without_special_info(self):
        c = await self.client()
        await c.request({"method": "push", "push": {"type": "server", "server": {"max_players": 64}}})
        self.assertEqual(self.server.max_players_count, 64)
        self.assertNotIn("map", self.repo.server_runtime.get(1, {}))

    async def test_entity_typed_info_push_is_saved_and_returned(self):
        await self.register_entity_info()
        c = await self.client()
        reply = await self.push_server_info(c, "active_region", "west")
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["new"], "west")
        definition = self.server.entity_manager.server_entity_type.infos["active_region"]
        self.assertEqual(self.server.entity.get_info_value("active_region"), "west")
        await self.server.flush()
        self.assertIn((self.server.entity.id, definition.id), self.repo.info_values)
        self.assertEqual(self.repo.info_values[(self.server.entity.id, definition.id)], "west")
        reply = await c.request({"method": "get", "get": {"type": "server"}})
        # setting the info loaded the region entity, so the context expands it (one level)
        self.assertEqual(reply["data"]["infos"]["active_region"]["target_name"], "west")

    async def test_get_server_lists_the_online_players_as_objects(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        built = []
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        original = type(player).to_context
        with unittest.mock.patch.object(type(player), "to_context", lambda entity: built.append(entity) or original(entity)):
            reply = await c.request({"method": "get", "get": {"type": "server"}})
        self.assertEqual(reply["data"]["online_players"], [{"target_name": A, "name": "Alice", "team": ""},
                                                           {"target_name": B, "name": "Bob", "team": ""}])
        self.assertEqual(reply["data"]["players"], 2)
        self.assertNotIn(player, built)              # a summary: no player's whole context is built for it

    async def test_invalid_entity_info_target_is_rejected(self):
        await self.register_entity_info()
        c = await self.client()
        for value in ("   ", "x" * 129, None):
            reply = await self.push_server_info(c, "active_region", value)
            self.assertFalse(reply["success"], reply)
        self.assertEqual(self.server.entity.get_info_value("active_region"), "")

    async def test_an_empty_entity_info_names_nobody_again(self):
        """Its default is "": the next map, once it is the one being played (#829)."""
        await self.register_entity_info()
        c = await self.client()
        self.assertTrue((await self.push_server_info(c, "active_region", "west"))["success"])
        reply = await self.push_server_info(c, "active_region", "")
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.server.entity.get_info_value("active_region"), "")

    async def test_push_info_uses_the_declared_info_value_type(self):
        c = await self.client()
        reply = await c.request({"method": "push", "push": {
            "type": "info", "entity_type": "weapon", "target_name": "ak47",
            "info_key": "slot", "value": "primary",
        }})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"], {"old": "unknown", "new": "primary"})

    async def test_geoip_city_database_is_read_with_city(self):
        """A GeoLite2-City file (what game servers ship) refuses country(): the daemon reads it with city()."""
        class FakeCityReader:
            def metadata(self):
                return SimpleNamespace(database_type="GeoLite2-City")

            def country(self, ip):
                raise TypeError("The country method cannot be used with the GeoLite2-City database")

            def city(self, ip):
                return SimpleNamespace(country=SimpleNamespace(iso_code="FR", name="France"))

            def close(self):
                pass

        self.handler.geoip_reader = FakeCityReader()
        client = await self.client()
        await client.connect_player(A, "Alice", 1)

        player = self.server.player_manager.get_player(A)
        country = self.server.entity_manager.get_entity_type(code=COUNTRY_ENTITY_TYPE).get_entity_by_targetname("FR")
        self.assertEqual(player.get_info_value("country"), "FR")
        self.assertEqual(country.get_info_value("name"), "France")

    async def test_connect_sets_last_connected(self):
        await self.client()
        self.assertIsNotNone(self.repo.server_runtime[1].get("last_connected"))

    async def test_geoip_connect_saves_player_country_and_country_name(self):
        class FakeGeoIPReader:
            def __init__(self):
                self.looked_up_ip = None

            def country(self, ip):
                self.looked_up_ip = ip
                return SimpleNamespace(
                    country=SimpleNamespace(iso_code="US", name="United States")
                )

            def close(self):
                pass

        reader = FakeGeoIPReader()
        self.handler.geoip_reader = reader
        client = await self.client()

        await client.connect_player(A, "Alice", 1)

        entity_manager = self.server.entity_manager
        player = self.server.player_manager.get_player(A)
        country = entity_manager.get_entity_type(code=COUNTRY_ENTITY_TYPE).get_entity_by_targetname("US")
        self.assertEqual(reader.looked_up_ip, "1.2.3.4")
        self.assertEqual(player.get_info_value("country"), "US")
        self.assertEqual(country.get_info_value("name"), "United States")

        await self.server.flush()
        self.assertEqual(
            self.repo.info_values[(player.id, player.type.infos["country"].id)],
            "US",
        )
        self.assertEqual(
            self.repo.info_values[(country.id, country.type.infos["name"].id)],
            "United States",
        )


class KeepInMemoryTests(IntegrationBase):
    """EntityType.keep_in_memory=false (chat messages are the first user): written, then thrown away."""

    async def register_transient_type(self):
        em = self.server.entity_manager
        await em.manage_entity_type_registry({
            "code": "region", "display_name": "Regions",
            "data": {"auto_create": True, "keep_in_memory": False},
        })
        await em.info_manager.manage_info_registry({
            "entity_type": "server", "info_key": "active_region", "display_name": "Active region",
            "value_type": "entity_region", "default_value": "",
        })

    async def set_active_region(self, client, value):
        return await client.request({"method": "push", "push": {
            "type": "info", "entity_type": "server", "target_name": self.server.short_name,
            "info_key": "active_region", "value": value,
        }})

    async def test_transient_entity_leaves_the_cache_after_flush(self):
        await self.register_transient_type()
        c = await self.client()
        reply = await self.set_active_region(c, "west")
        self.assertTrue(reply["success"], reply)

        region_type = self.server.entity_manager.get_entity_type(code="region")
        self.assertIsNotNone(region_type.get_entity_by_targetname("west"))

        await self.server.flush()

        self.assertIsNone(region_type.get_entity_by_targetname("west"))
        self.assertIn((region_type.id, "west"), self.repo.entities)       # written, just not cached

        reply = await c.request({"method": "get", "get": {
            "type": "entity", "entity_type": "region", "target_name": "west",
        }})
        self.assertTrue(reply["success"], reply)      # a cache miss still loads it from the database

    async def test_transient_type_is_not_bulk_loaded_at_startup(self):
        await self.register_transient_type()
        c = await self.client()
        await self.set_active_region(c, "west")
        await self.server.flush()

        from pulsestats.entity.EntityManager import EntityManager
        manager = EntityManager(self.server, self.repo)
        manager.load()
        region_type = manager.get_entity_type(code="region")
        self.assertIsNotNone(region_type)
        self.assertEqual(len(region_type.entities), 0)


if __name__ == "__main__":
    unittest.main()
