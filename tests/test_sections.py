"""
The categories (sections) of a type's stats and infos (entity/sections.py): what a pack declares, how the panel
changes them, what a stat or info must name, and what the game server's `get entity` sends for !stats.
"""
import unittest

from pulsestats.entity.sections import GENERAL, merged_sections, parse_sections, unsectioned
from tests.test_integration import IntegrationBase
from tests.test_web_api import WebBase

SECTIONS = {"combat": {"name": "Combat", "order": 10}, "weapons": {"name": "Weapons", "order": 20}}


class SectionParsingTests(unittest.TestCase):
    def test_sections_are_shown_by_order_with_general_first(self):
        self.assertEqual([s["key"] for s in merged_sections(SECTIONS, None)], [GENERAL, "combat", "weapons"])
        placed = {**SECTIONS, GENERAL: {"name": "Basics", "order": 15}}
        self.assertEqual([(s["key"], s["name"]) for s in merged_sections(placed, None)],
                         [("combat", "Combat"), (GENERAL, "Basics"), ("weapons", "Weapons")])

    def test_the_admins_are_laid_over_the_packs(self):
        admin = {"weapons": None, "streaks": {"name": "Kill streaks", "order": 5}, "combat": {"name": "Fights", "order": 30}}
        self.assertEqual([(s["key"], s["name"]) for s in merged_sections(SECTIONS, admin)],
                         [(GENERAL, "General"), ("streaks", "Kill streaks"), ("combat", "Fights")])

    def test_what_a_section_is(self):
        for bad in ([], {"bad key": {"name": "x"}}, {"a": {"name": ""}}, {"a": {"name": "x", "order": "1"}},
                    {"a": {"name": "x", "colour": "red"}}, {"a": None}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_sections(bad)
        self.assertEqual(parse_sections({"a": None}, allow_removal=True), {"a": None})


class GetEntityTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        em = self.server.entity_manager
        await em.manage_entity_type_registry({"code": "boss", "display_name": "Bosses",
                                              "data": {"auto_create": True, "sections": SECTIONS, "main_stat": "wins"}})
        self.c = await self.client()
        for key, section in (("wins", "combat"), ("hits", "combat"), ("knife_hits", "weapons"), ("odd", "nope"),
                             ("loose", None)):
            config = {"type": "int", "initial": 0, **({"section": section} if section else {})}
            reply = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
                "entity_type": "boss", "stat_key": key, "display_name": key.title(), "is_leaderboard": True,
                "value_config": config}}})
            self.assertTrue(reply["success"], reply)

    async def test_the_reply_has_the_main_stat_then_the_categories(self):
        await self.c.request({"method": "edit", "edit": {"type": "entity", "entity_type": "boss", "target_name": "rex",
                                                         "stats": {"wins": 2}}})
        reply = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "boss",
                                                               "target_name": "rex"}})
        data = reply["data"]
        self.assertEqual(data["main_stat"], {"key": "wins", "name": "Wins"})
        sections = {row["key"]: row for row in data["sections"]}
        self.assertEqual([row["key"] for row in data["sections"]], [GENERAL, "combat", "weapons"])
        self.assertEqual(sections["combat"]["stats"], ["hits"])               # the main stat is in none
        self.assertEqual(sections["weapons"]["stats"], ["knife_hits"])
        self.assertEqual(sorted(sections[GENERAL]["stats"]), ["loose", "odd"])  # none, or one the type lacks

    async def test_a_stat_with_no_category_of_its_type_is_named(self):
        boss = self.server.entity_manager.get_entity_type(code="boss")
        self.assertEqual(sorted(unsectioned([boss], self.server.main_stat)), ["boss.loose", "boss.odd"])


class PanelTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(applied.json()["errors"], [])
        self.assertEqual(applied.json()["warnings"], [])        # every stat and info of a shipped pack has one

    async def player_type(self):
        return (await self.admin.get("/api/servers/test1/entity-types/player")).json()

    async def put(self, sections):
        return await self.admin.put("/api/servers/test1/entity-types/player/sections", {"sections": sections})

    async def test_the_type_lists_its_categories_and_each_definition_its_own(self):
        player = await self.player_type()
        keys = [s["key"] for s in player["sections"]]
        self.assertLessEqual({GENERAL, "combat", "weapons", "hitgroups", "teams"}, set(keys))
        stats = {s["stat_key"]: s["section"] for s in player["stats"]}
        self.assertEqual((stats["kills"], stats["kills_ak47"], stats["head_hits"]), ("combat", "weapons", "hitgroups"))

    async def test_categories_are_added_renamed_ordered_and_kept_when_the_pack_is_applied_again(self):
        current = [{"key": s["key"], "name": s["name"]} for s in (await self.player_type())["sections"]]
        current[1]["name"] = "Fights"
        changed = await self.put([{"key": "mine", "name": "Mine"}, *current])
        self.assertEqual(changed.status, 200, changed.text)
        self.assertEqual(changed.json()["sections"][0]["key"], "mine")
        await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        again = (await self.player_type())["sections"]
        self.assertEqual(again[0]["key"], "mine")
        self.assertIn("Fights", [s["name"] for s in again])

    async def test_general_and_a_category_in_use_stay(self):
        current = [{"key": s["key"], "name": s["name"]} for s in (await self.player_type())["sections"]]
        self.assertEqual((await self.put([s for s in current if s["key"] != GENERAL])).status, 400)
        refused = await self.put([s for s in current if s["key"] != "weapons"])
        self.assertEqual(refused.status, 409)
        self.assertIn("headshots_ak47", refused.text)

    async def test_a_new_stat_or_info_must_name_a_category_of_its_type(self):
        base = "/api/servers/test1/entity-types/player"
        stat = {"stat_key": "boss_hits", "display_name": "Boss hits", "value_config": {"type": "int", "initial": 0}}
        self.assertEqual((await self.admin.post(f"{base}/stats", stat)).status, 400)
        stat["value_config"]["section"] = "nope"
        self.assertEqual((await self.admin.post(f"{base}/stats", stat)).status, 400)
        stat["value_config"]["section"] = "combat"
        created = await self.admin.post(f"{base}/stats", stat)
        self.assertEqual((created.status, created.json()["section"]), (201, "combat"), created.text)
        # replaced without one, it keeps its own
        stat["value_config"].pop("section")
        self.assertEqual((await self.admin.put(f"{base}/stats/boss_hits", stat)).json()["section"], "combat")
        info = {"info_key": "motto", "display_name": "Motto", "value_config": {"type": "string", "initial": ""}}
        self.assertEqual((await self.admin.post(f"{base}/infos", info)).status, 400)
        info["value_config"]["section"] = GENERAL
        self.assertEqual((await self.admin.post(f"{base}/infos", info)).status, 201)
