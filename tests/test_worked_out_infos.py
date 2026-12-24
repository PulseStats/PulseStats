"""
An info worked out from the entity's others (`from_stats` reading `infos`: a map's category from its description), and
the functions a pack ranks and sorts its entities with: `entity_manager.entity_rank()` and `has_word()`.
"""
from __future__ import annotations

import unittest

from pulsestats.resolvers.Evaluator import Evaluator
from tests.packs import load_pack, start_pack_server

DEFINITIONS = {"infos": [
    {"entity_type": "map", "info_key": "about", "display_name": "About",
     "value_config": {"type": "string", "initial": ""}},
    {"entity_type": "map", "info_key": "kind", "display_name": "Kind", "value_config": {
        "type": "string", "initial": "",
        "from_stats": [{"if": "has_word(infos.about, 'surf')", "then": "'Surf'"}, {"else": "'Normal'"}]}},
]}


class WorkedOutInfoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler, _repo = await start_pack_server(load_pack("css_default.json"))
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.entities = self.server.entity_manager

    async def test_the_entities_already_there_get_it_when_the_pack_is_loaded(self):
        old = await self.entities.get_or_create_entity("map", "de_old")
        await self.server.apply_schema_bundle(DEFINITIONS)
        self.assertEqual(old.get_info_value("kind"), "Normal")
        self.assertIn("kind", old.dirty_infos)                    # written, so the database can list it

    async def test_it_follows_an_info_set_by_a_plugin_or_an_admin(self):
        await self.server.apply_schema_bundle(DEFINITIONS)
        new = await self.entities.get_or_create_entity("map", "de_new")
        for about, kind in (("A SURF map", "Surf"), ("surfing", "Normal")):
            await self.entities.edit_values("map", "de_new", {}, {"about": about}, {})
            self.assertEqual(new.get_info_value("kind"), kind)

    async def test_entity_rank_among_the_same_info(self):
        await self.server.apply_schema_bundle(DEFINITIONS)
        for name, about, played in (("a", "surf", 5), ("b", "", 9), ("c", "surf", 7)):
            await self.entities.get_or_create_entity("map", name)
            await self.entities.edit_values("map", name, {"played": played}, {"about": about}, {})
        self.assertEqual([self.entities.entity_rank("map", name, "played", "kind") for name in "abc"], [2, 1, 1])
        with self.assertRaises(ValueError):
            self.entities.entity_rank("map", "a", "played", "no_such_info")

    async def test_entity_rank(self):
        for name, played in (("a", 5), ("b", 9), ("c", 5), ("d", 0)):
            (await self.entities.get_or_create_entity("map", name)).set_stat_value("played", played)
        self.assertEqual([self.entities.entity_rank("map", name, "played") for name in "abcd"], [2, 1, 2, 0])
        self.assertEqual(self.entities.entity_rank("map", "nobody", "played"), 0)
        for wrong in (("map", "a", "no_such_stat"), ("nothing", "a", "played"), ("player", "76561198000000001", "skill")):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.entities.entity_rank(*wrong)


class HasWordTests(unittest.TestCase):
    def test_has_word(self):
        for text, found in (("Fun MG map", True), ("mg_course", True), ("MG2", True), ("omg", False), ("DMG", False), ("", False)):
            with self.subTest(text=text):
                self.assertIs(Evaluator.evaluate("has_word(text, 'MG')", {"text": text}), found)


if __name__ == "__main__":
    unittest.main()
