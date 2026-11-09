"""How the values of a player or a stat are written in a notification."""
from tests.test_integration import A, B, IntegrationBase

HURT = {"name": "player_hurt", "seq": 1, "data": {"attacker": A, "victim": B, "damage": 1}}


class NotificationTextTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()

    async def rendered(self, template):
        """The message of a stat rule that adds 1 to the attacker's `note` on player_hurt."""
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "note", "display_name": "Note", "value_config": {
                "type": "int", "initial": 0, "events": {"player_hurt": {
                    "role": "attacker", "increment": 1, "notification": {"attacker": template}}}}}}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events(HURT)
        return reply["data"]["reports"][0]["notifications"][0]["message"]

    async def test_a_player_name_cannot_add_color_tags(self):
        await self.c.connect_player(A, "{red}Alice", userid=11)
        self.assertEqual(await self.rendered("{green}{attacker.current_name}"), "{green}(red)Alice")

    async def test_a_player_without_a_profile_is_shown_by_id(self):
        await self.c.connect_player(A, "Alice", userid=11)                        # B never connected
        self.assertEqual(await self.rendered("{victim.current_name}"), B)

    async def test_a_large_float_has_no_exponent(self):
        await self.c.connect_player(A, "Alice", userid=11)
        self.assertEqual(await self.rendered("{attacker.stats.note * 1234567.5}"), "1234567.5")

    async def test_a_float_has_at_most_two_decimals_and_no_trailing_zero(self):
        await self.c.connect_player(A, "Alice", userid=11)
        self.assertEqual(await self.rendered("{attacker.stats.note / 4} {attacker.stats.note / 3} {attacker.stats.note * 2.0}"),
                         "0.25 0.33 2")


class ReservedRoleTests(IntegrationBase):
    async def test_variables_cannot_be_a_role_or_a_payload_field(self):
        c = await self.client()
        for extra in ({"roles": {"variables": "player"}}, {"event_data": {"variables": {"type": "int"}}}):
            with self.subTest(extra=extra):
                reply = await c.request({"method": "register", "register": {"type": "event", "event": {
                    "event_name": "custom", "event_displayname": "Custom", **extra}}})
                self.assertFalse(reply["success"])
