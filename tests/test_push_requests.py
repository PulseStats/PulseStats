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
