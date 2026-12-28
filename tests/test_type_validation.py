"""
A `type` that is not a string (null, a number, a list) is a normal validation error, not "Internal server error", and
an entity info must name a type that exists and have a default that can match a target name.
"""
import copy
import unittest

from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.event.Event import check_fields_schema
from tests.test_defaults_import import MINI, imp
from tests.test_integration import IntegrationBase

BAD_TYPES = (None, 5, ["int"], {"t": "int"}, "entity", "entity_map", "nope")


class DefinitionTests(unittest.TestCase):
    def test_a_stat_type_must_be_a_scalar_type_name(self):
        for bad in BAD_TYPES:
            with self.subTest(type=bad), self.assertRaisesRegex(ValueError, "Invalid stat type"):
                EntityStatDefinition(0, "x", "X", None, {"type": bad, "initial": 0})

    def test_an_event_field_type_must_be_a_scalar_type_name(self):
        for bad in BAD_TYPES:
            with self.subTest(type=bad):
                self.assertFalse(check_fields_schema({"field": {"type": bad}}))
        self.assertFalse(check_fields_schema({"field": {}}))
        self.assertTrue(check_fields_schema({"field": {"type": "int", "default": 1}}))

    def test_an_entity_info_default_is_empty_or_a_target_name(self):
        for good in ("", "de_dust2", "76561198000000001"):
            with self.subTest(default=good):
                self.assertEqual(EntityInfoDefinition(0, "m", "M", None, "entity_map", good).default_value, good)
        for bad in (" de_dust2", "de_dust2 ", "x" * 129, "a\nb", 5, None):
            with self.subTest(default=bad), self.assertRaises(ValueError):
                EntityInfoDefinition(0, "m", "M", None, "entity_map", bad)


class RequestTests(IntegrationBase):
    async def test_register_answers_with_the_validation_error(self):
        c = await self.client()
        for bad in BAD_TYPES:
            with self.subTest(type=bad):
                reply = await c.request({"method": "register", "register": {"type": "stat", "stat": {
                    "entity_type": "player", "stat_key": "x", "display_name": "X", "value_config": {"type": bad, "initial": 0}}}})
                self.assertFalse(reply["success"], reply)
                self.assertIn("Invalid stat type", reply["error"]["message"])

    async def test_one_bad_stat_does_not_stop_a_bundle(self):
        c = await self.client()
        reply = await c.request({"method": "register", "register": {"type": "bundle", "bundle": {"stats": [
            {"entity_type": "player", "stat_key": "broken", "display_name": "Broken", "value_config": {"type": None, "initial": 0}},
            {"entity_type": "player", "stat_key": "fine", "display_name": "Fine", "value_config": {"type": "int", "initial": 0}},
        ]}}})
        self.assertFalse(reply["success"], reply)
        self.assertIn("stats[broken]", reply["error"]["message"])
        self.assertIn("fine", self.server.entity_manager.player_entity_type.stats)

    async def test_an_item_that_is_no_object_does_not_stop_a_bundle(self):
        c = await self.client()
        reply = await c.request({"method": "register", "register": {"type": "bundle", "bundle": {"stats": [
            5, {"entity_type": "player", "stat_key": "fine", "display_name": "Fine", "value_config": {"type": "int", "initial": 0}},
        ]}}})
        self.assertFalse(reply["success"], reply)
        self.assertIn("stats[0]: must be an object", reply["error"]["message"])
        self.assertIn("fine", self.server.entity_manager.player_entity_type.stats)

    async def test_an_entity_whose_data_is_no_object_does_not_stop_the_push(self):
        c = await self.client()
        reply = await c.request({"method": "push", "push": {"type": "entity", "entity_type": "weapon", "entities": [
            {"target_name": "bad", "data": 5}, {"target_name": "fine"}]}})
        self.assertTrue(reply["success"], reply)
        bad, fine = reply["data"]["results"]
        self.assertEqual(bad, {"target_name": "bad", "error": "'data' must be an object"})
        self.assertTrue(fine["created"])
        self.assertIsNotNone(self.server.entity_manager.get_entity_type(code="weapon").get_entity_by_targetname("fine"))

    async def test_a_stored_stat_with_a_bad_type_does_not_stop_the_daemon(self):
        players = self.server.entity_manager.player_entity_type
        row = self.repo.stat_defs[(players.id, "kills")]
        row["value_config"] = {**row["value_config"], "type": None}          # what a panel could write
        handler = await self.make_handler(self.repo)                          # starts, the row is skipped
        reloaded = handler.server_manager.get_server_by_id(1).entity_manager.player_entity_type
        self.assertIn("deaths", reloaded.stats)


class PackTests(unittest.TestCase):
    def problems(self, info):
        bundle = copy.deepcopy(MINI)
        bundle["infos"].append(info)
        return " | ".join(imp.validate_pack(bundle))

    def test_an_entity_info_must_name_a_type_of_the_pack(self):
        info = {"entity_type": "server", "info_key": "current_map", "display_name": "Map", "default_value": ""}
        self.assertEqual(self.problems({**info, "value_type": "entity_map"}), "")
        self.assertIn("unknown entity type 'mapp'", self.problems({**info, "value_type": "entity_mapp"}))

    def test_a_bad_stat_type_is_reported_not_raised(self):
        bundle = copy.deepcopy(MINI)
        bundle["stats"].append({"entity_type": "player", "stat_key": "x", "display_name": "X", "value_config": {"type": None, "initial": 0}})
        self.assertIn("Invalid stat type", " | ".join(imp.validate_pack(bundle)))


if __name__ == "__main__":
    unittest.main()
