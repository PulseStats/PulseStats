"""
`push info` and `push entity_stat` name a target directly, without an event: a bot must not become a player entity through
them while IncludeBotsPlayers is off, and a value of the wrong type is a normal error.
"""
from tests.test_integration import A, IntegrationBase

BOT = "BOT_Ricky"


class PushRequestBase(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()

    async def push_team(self, target):
        return await self.c.request({"method": "push", "push": {
            "type": "info", "entity_type": "player", "target_name": target, "info_key": "current_team", "value": "ct"}})

    async def push_kills(self, target, value, operation="increment"):
        return await self.c.request({"method": "push", "push": {
            "type": "entity_stat", "entity_type": "player", "target_name": target, "stat_key": "kills",
            "operation": operation, "value": value}})

    def has_entity(self, target):
        players = self.server.entity_manager.player_entity_type
        return players.get_entity_by_targetname(target) is not None or (players.id, target) in self.repo.entities


class BotPushTests(PushRequestBase):
    async def test_a_bot_gets_no_entity_from_an_info_push(self):
        reply = await self.push_team(BOT)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"], {"ignored": "bot"})
        self.assertFalse(self.has_entity(BOT))

    async def test_a_bot_gets_no_entity_from_a_stat_push(self):
        reply = await self.push_kills(BOT, 1)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"], {"ignored": "bot"})
        self.assertFalse(self.has_entity(BOT))

    async def test_with_include_bots_players_a_bot_is_a_player_like_the_others(self):
        self.server.config.set_override("IncludeBotsPlayers", True)
        reply = await self.push_team(BOT)
        self.assertEqual(reply["data"]["new"], "ct")
        self.assertTrue(self.has_entity(BOT))

    async def test_a_player_still_gets_the_info(self):
        reply = await self.push_team(A)
        self.assertEqual(reply["data"]["new"], "ct")
        self.assertTrue(self.has_entity(A))


class StatValueTests(PushRequestBase):
    async def test_a_value_of_the_wrong_type_is_a_normal_error(self):
        for value in ("abc", None, [1]):
            with self.subTest(value=value):
                reply = await self.push_kills(A, value)
                self.assertFalse(reply["success"])
                self.assertEqual(reply["error"]["message"], "Invalid value for stat 'kills'")

    async def test_a_number_still_works(self):
        reply = await self.push_kills(A, 3)
        self.assertEqual(reply["data"], {"old": 0, "new": 3})


class PushEntityTests(PushRequestBase):
    """
    `push entity` — "this thing exists, and here is what it is called".

    The gap it fills: a plugin could push a stat or an info for a boss, which created a nameless row (or nothing
    at all, for a type without auto_create), but it had no way to say that `ze_boss_mako` should read "Mako". The
    panel was the only place a display name could be set.
    """

    async def declare(self, **fields):
        return await self.c.request({"method": "push", "push": {"type": "entity", **fields}})

    def entity(self, code, target):
        entity_type = self.server.entity_manager.get_entity_type(code=code)
        return entity_type.get_entity_by_targetname(target)

    async def test_an_entity_is_created_with_its_display_name(self):
        reply = await self.declare(entity_type="map", target_name="ze_boss_mako", display_name="Mako")
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["created"], 1)
        self.assertEqual(reply["data"]["results"][0]["name"], "Mako")

        entity = self.entity("map", "ze_boss_mako")
        self.assertIsNotNone(entity)
        self.assertEqual(entity.display_name, "Mako")
        self.assertEqual(self.repo.entity_data[entity.id]["display_name"], "Mako")

    async def test_the_image_and_the_raw_data_come_through(self):
        reply = await self.declare(entity_type="map", target_name="ze_a", display_name="Map A",
                                   image="/img/a.png", data={"author": "someone"})
        self.assertTrue(reply["success"], reply)
        entity = self.entity("map", "ze_a")
        self.assertEqual(entity.data["image"], "/img/a.png")
        self.assertEqual(entity.data["author"], "someone")

    async def test_starting_values_go_through_the_stat_limits(self):
        reply = await self.declare(entity_type="map", target_name="ze_b", display_name="Map B",
                                   stats={"played": 3})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.entity("map", "ze_b").get_stat_value("played"), 3)

    async def test_a_second_push_does_not_overwrite_an_edited_name(self):
        """
        A plugin re-sends its pack on every connect. If that quietly reverted a display name somebody fixed in
        the panel, the panel's edit would last until the next map change — so the stored name wins by default.
        """
        await self.declare(entity_type="map", target_name="ze_c", display_name="From the plugin")
        entity = self.entity("map", "ze_c")
        entity.data = {**entity.data, "display_name": "Edited by hand"}

        reply = await self.declare(entity_type="map", target_name="ze_c", display_name="From the plugin")
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["created"], 0)                  # it already existed
        self.assertEqual(self.entity("map", "ze_c").display_name, "Edited by hand")

    async def test_the_stored_name_wins_for_an_entity_that_is_not_in_memory(self):
        map_type = self.server.entity_manager.get_entity_type(code="map")
        await self.declare(entity_type="map", target_name="ze_c", display_name="By hand", image="/img/c.png")
        map_type.remove_entity(self.entity("map", "ze_c"))             # what evict_transient_entities does

        reply = await self.declare(entity_type="map", target_name="ze_c", display_name="From the plugin")
        self.assertEqual(reply["data"]["results"][0]["name"], "By hand", reply)
        self.assertEqual(self.repo.entity_data[self.entity("map", "ze_c").id],
                         {"display_name": "By hand", "image": "/img/c.png"})

    async def test_overwrite_is_there_for_when_the_plugin_really_owns_the_name(self):
        await self.declare(entity_type="map", target_name="ze_d", display_name="Old")
        reply = await self.declare(entity_type="map", target_name="ze_d", display_name="New", overwrite=True)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.entity("map", "ze_d").display_name, "New")

    async def test_a_whole_pack_of_them_in_one_request(self):
        reply = await self.declare(entity_type="map", entities=[
            {"target_name": "ze_one", "display_name": "One"},
            {"target_name": "ze_two", "display_name": "Two"},
            {"target_name": "", "display_name": "Nameless"},          # one bad entry
        ])
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["created"], 2)
        # the good ones are not lost to the bad one, and the bad one says why
        self.assertEqual(self.entity("map", "ze_one").display_name, "One")
        self.assertEqual(self.entity("map", "ze_two").display_name, "Two")
        self.assertIn("error", reply["data"]["results"][2])

    async def test_it_works_for_a_type_that_does_not_auto_create(self):
        """
        auto_create stops *events* from inventing rows for every name they mention, which is a guess. A plugin
        naming an entity outright is a statement, and it is already authenticated.
        """
        entity_type = self.server.entity_manager.get_entity_type(code="map")
        entity_type.data = {**entity_type.data, "auto_create": False}
        self.assertFalse(entity_type.auto_create)
        reply = await self.declare(entity_type="map", target_name="ze_manual", display_name="Manual")
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.entity("map", "ze_manual").display_name, "Manual")

    async def test_players_and_the_server_entity_are_refused(self):
        players = await self.declare(entity_type="player", target_name=A, display_name="Alice")
        self.assertIn("error", players["data"]["results"][0])
        self.assertIn("connect", players["data"]["results"][0]["error"])

        # the server entity is reported per-entity too: one bad name in a pack must not fail the whole push
        server = await self.declare(entity_type="server", target_name="test1", display_name="x")
        self.assertIn("error", server["data"]["results"][0])
        self.assertIn("already exists", server["data"]["results"][0]["error"])

    async def test_an_unknown_type_is_an_error(self):
        reply = await self.declare(entity_type="nonsense", target_name="x", display_name="x")
        self.assertFalse(reply["success"], reply)
        self.assertIn("nonsense", reply["error"]["message"])
