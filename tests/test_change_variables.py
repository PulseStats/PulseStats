"""
The change variables of a notification template are worked out when a template reads one (the GunGame report,
28/11): the lazy mapping must say exactly what the dict built up front said.
"""
from pulsestats.event.EventManager import ChangeVariables
from tests.test_integration import A, B, IntegrationBase, death


class ChangeVariablesTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", 1)
        await self.c.connect_player(B, "Bob", 2)
        self.players = self.server.entity_manager.player_entity_type
        self.alice = self.players.get_entity_by_targetname(A)
        self.bob = self.players.get_entity_by_targetname(B)
        self.changes = await self.server.event_manager.process_event(
            "player_death", death(1, A, B)["data"], seq=1)
        self.stat_manager = self.server.entity_manager.stat_manager
        self.config = self.server.config.to_context()

    def eager(self, prefix, entity):
        return self.server.event_manager._change_variables(prefix, entity, self.changes, self.config)

    async def test_it_says_what_the_eager_dict_said(self):
        lazy = ChangeVariables(self.stat_manager, {"attacker": self.alice, "victim": self.bob}, self.changes,
                               self.config)
        expected = {**self.eager("attacker", self.alice), **self.eager("victim", self.bob)}
        self.assertTrue(any(value for key, value in expected.items() if key.endswith("_change")))
        for key, value in expected.items():
            self.assertIn(key, lazy)
            self.assertEqual(lazy[key], value, key)
        self.assertEqual(dict(lazy), expected)
        self.assertNotIn("attacker_nothing_change", lazy)
        self.assertNotIn("nobody_kills_change", lazy)

    async def test_this_is_its_own_for_each_entity_and_falls_back_to_the_roles(self):
        base = ChangeVariables(self.stat_manager, {"attacker": self.alice}, self.changes, self.config)
        as_alice, as_bob = base.with_role("this", self.alice), base.with_role("this", self.bob)
        self.assertEqual(as_alice["this_kills_new"], self.eager("this", self.alice)["this_kills_new"])
        self.assertEqual(as_bob["this_kills_new"], self.eager("this", self.bob)["this_kills_new"])
        self.assertEqual(as_bob["attacker_kills_change"], 1)
        self.assertNotIn("this_kills_new", base)
