"""
The map as the server's `current_map` info (an entity_map info, games/css.json): what the plugins push since the
daemon stopped reading `push server`'s "map" (#29). A game server only changes its OWN server entity.
"""
import unittest

from tests.test_integration import IntegrationBase


def push_info(info_key, value, **extra):
    return {"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": info_key, "value": value, **extra}}


class CurrentMapTests(IntegrationBase):
    def maps(self):
        return self.server.entity_manager.get_entity_type(code="map")

    async def test_the_plugin_sets_the_current_map(self):
        c = await self.client()
        reply = await c.request(push_info("current_map", "ze_mako_reactor"))       # no target_name needed
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"], {"old": "", "new": "ze_mako_reactor"})
        self.assertEqual(self.server.entity.get_info_value("current_map"), "ze_mako_reactor")
        # the map entity is loaded (created here), so rules see the whole entity
        self.assertIsNotNone(self.maps().get_entity_by_targetname("ze_mako_reactor"))
        current = self.server.to_context()["infos"]["current_map"]
        self.assertEqual((current["type"], current["target_name"]), ("map", "ze_mako_reactor"))
        await self.server.flush()
        info_id = self.server.entity_manager.server_entity_type.infos["current_map"].id
        self.assertEqual(self.repo.info_values[(self.server.entity.id, info_id)], "ze_mako_reactor")

    async def test_a_rule_can_use_the_current_map(self):
        c = await self.client()
        reply = await c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "server", "stat_key": "mako_rounds", "display_name": "Rounds on Mako",
            "value_config": {"type": "int", "initial": 0, "events": {"round_end": {"increment": [
                {"if": "server.infos.current_map.target_name == 'ze_mako_reactor'", "then": 1}]}}}}}})
        self.assertTrue(reply["success"], reply)
        await c.request(push_info("current_map", "ze_mako_reactor"))
        await c.push_events({"name": "round_end", "seq": 1, "data": {"winner": "humans"}})
        await c.request(push_info("current_map", "ze_other"))
        await c.push_events({"name": "round_end", "seq": 2, "data": {"winner": "humans"}})
        self.assertEqual(self.server.entity.get_stat_value("mako_rounds"), 1)

    async def test_another_server_entity_is_refused(self):
        c = await self.client()
        before = len(self.repo.entities)
        for request in (
            push_info("current_map", "de_dust2", target_name="not-me"),
            {"method": "push", "push": {"type": "entity_stat", "entity_type": "server", "target_name": "not-me",
                                        "stat_key": "rounds_played", "value": 3}},
            {"method": "edit", "edit": {"type": "entity", "entity_type": "server", "target_name": "not-me",
                                        "stats": {"rounds_played": 3}}},
        ):
            with self.subTest(request=request["method"]):
                reply = await c.request(request)
                self.assertFalse(reply["success"], reply)
                self.assertIn("its own server entity", reply["error"]["message"])
        self.assertEqual(len(self.repo.entities), before)
        self.assertEqual(sorted(self.server.entity_manager.server_entity_type.entities), [self.server.short_name])

    async def test_the_own_server_entity_with_or_without_its_name(self):
        c = await self.client()
        reply = await c.request({"method": "push", "push": {"type": "entity_stat", "entity_type": "server",
                                                            "stat_key": "rounds_played", "value": 3}})
        self.assertEqual(reply["data"]["new"], 3, reply)
        reply = await c.request({"method": "edit", "edit": {"type": "entity", "entity_type": "server",
                                                            "target_name": self.server.short_name, "stats": {"rounds_played": 4}}})
        self.assertTrue(reply["success"], reply)
        reply = await c.request({"method": "get", "get": {"type": "entity", "entity_type": "server"}})
        self.assertEqual(reply["data"]["stats"]["rounds_played"], 4, reply)

    async def test_a_reference_to_an_entity_that_cannot_be_created_is_refused(self):
        em = self.server.entity_manager
        await em.manage_entity_type_registry({"code": "region", "display_name": "Regions", "data": {"auto_create": False}})
        await em.info_manager.manage_info_registry({"entity_type": "server", "info_key": "region", "display_name": "Region",
                                                    "value_type": "entity_region", "default_value": ""})
        c = await self.client()
        reply = await c.request(push_info("region", "west"))
        self.assertFalse(reply["success"], reply)
        self.assertIn("unknown region 'west'", reply["error"]["message"])
        self.assertEqual(self.server.entity.get_info_value("region"), "")


if __name__ == "__main__":
    unittest.main()
