"""The Formulas page's API: list, preview, add, edit, reset, delete and copy the formulas of a server."""
from tests.test_web_api import WebBase

BASE = "/api/servers/test1/formulas"


class FormulasPageTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(applied.json()["errors"], [])

    async def listing(self):
        response = await self.admin.get(BASE)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def item(self, key):
        return next((item for item in (await self.listing())["items"] if item["key"] == key), None)

    async def test_the_pack_formulas_are_listed_by_category_with_what_reads_them(self):
        body = await self.listing()
        self.assertLessEqual({"Player", "Team", "Round"}, set(body["categories"]))
        kill = next(item for item in body["items"] if item["key"] == "skill.player_death.attacker")
        self.assertEqual((kill["display_name"], kill["category"]), ("Points for a kill", "Player"))
        self.assertTrue(kill["is_pack"] and kill["is_expression"])
        self.assertFalse(kill["modified"])          # the test server holds its pack's values as its own: the same
        self.assertIn({"kind": "stat", "entity_type": "player", "key": "skill", "name": "Skill", "event": "player_death"},
                      kill["used_by"])
        # the victim's formula reads SkillMaxChange and SkillMode, not the attacker's formula: only plain keys
        self.assertNotIn("SkillMode", {item["key"] for item in body["items"]})
        plant = next(item for item in body["items"] if item["key"] == "skill.planted_the_bomb")
        self.assertEqual(plant["value"], 10)
        self.assertEqual(plant["used_by"][0]["event"], "planted_the_bomb")

    async def test_a_preview_works_a_value_out_on_a_sample(self):
        sample = (await self.listing())["sample"]
        kill = await self.item("skill.player_death.attacker")
        preview = await self.admin.post(f"{BASE}/preview", {"value": kill["value"], "key": kill["key"]})
        self.assertEqual(preview.json(), {"value": 5})
        sample["victim"]["stats"]["skill"] = 2000
        preview = await self.admin.post(f"{BASE}/preview", {"value": kill["value"], "key": kill["key"], "sample": sample})
        self.assertEqual(preview.json(), {"value": 10})
        # what it is changed to, read by the formula that reads it
        preview = await self.admin.post(f"{BASE}/preview", {"value": "variables.attacker_skill_change * 2",
                                                            "key": "skill.player_death.victim",
                                                            "sample": {**sample, "variables": {"attacker_skill_change": 4}}})
        self.assertEqual(preview.json(), {"value": 8})
        broken = await self.admin.post(f"{BASE}/preview", {"value": "attacker.stats.nope + 1"})
        self.assertIn("error", broken.json())

    async def test_a_pack_formula_is_edited_and_reset_never_renamed_or_deleted(self):
        key = "skill.planted_the_bomb"
        edited = await self.admin.patch(f"{BASE}/{key}", {"value": "15 if server.players > 10 else 10"})
        self.assertEqual(edited.status, 200, edited.text)
        self.assertTrue(edited.json()["modified"])
        self.assertEqual(edited.json()["pack"], 10)
        self.assertEqual(self.server.config.get(key), "15 if server.players > 10 else 10")
        self.assertEqual((await self.admin.patch(f"{BASE}/{key}", {"display_name": "Mine"})).status, 400)
        self.assertEqual((await self.admin.delete(f"{BASE}/{key}")).status, 400)
        reset = await self.admin.post(f"{BASE}/{key}/reset")
        self.assertEqual(reset.status, 200, reset.text)
        self.assertFalse(reset.json()["modified"])
        self.assertEqual(self.server.config.get(key), 10)
        self.assertEqual((await self.admin.post(f"{BASE}/{key}/reset")).status, 409)

    async def test_a_value_must_be_something_to_work_out(self):
        key = "skill.planted_the_bomb"
        for bad in ("hello", "10 +", "attackr.stats.skill * 2", ""):
            with self.subTest(value=bad):
                self.assertEqual((await self.admin.patch(f"{BASE}/{key}", {"value": bad})).status, 400)
        self.assertEqual((await self.admin.patch(f"{BASE}/{key}", {"value": 12})).status, 200)

    async def test_a_formula_of_the_servers_own_is_added_edited_and_deleted(self):
        created = await self.admin.post(BASE, {"key": "points.boss", "display_name": "Boss points", "category": "Boss",
                                               "description": "For the boss", "value": "2 if event.headshot else 1"})
        self.assertEqual(created.status, 201, created.text)
        self.assertEqual((created.json()["category"], created.json()["is_pack"]), ("Boss", False))
        self.assertEqual(self.server.config.get("points.boss"), "2 if event.headshot else 1")
        self.assertIn("Boss", (await self.listing())["categories"])
        self.assertEqual((await self.admin.post(BASE, {"key": "points.boss", "display_name": "x", "value": 1})).status, 409)
        self.assertEqual((await self.admin.post(BASE, {"key": "bad key", "display_name": "x", "value": 1})).status, 400)

        renamed = await self.admin.patch(f"{BASE}/points.boss", {"display_name": "Boss kill", "category": "Bosses",
                                                                 "value": 3})
        self.assertEqual(renamed.status, 200, renamed.text)
        self.assertEqual((renamed.json()["display_name"], renamed.json()["category"], renamed.json()["value"]),
                         ("Boss kill", "Bosses", 3))
        self.assertEqual(self.repo.server_config_formulas[self.server.id]["points.boss"]["display_name"], "Boss kill")

        # another formula reads it: it cannot go
        await self.admin.post(BASE, {"key": "points.double_boss", "display_name": "Twice", "value": "config.points.boss * 2"})
        boss = await self.item("points.boss")
        self.assertEqual(boss["used_by"], [{"kind": "formula", "key": "points.double_boss"}])
        refused = await self.admin.delete(f"{BASE}/points.boss")
        self.assertEqual(refused.status, 409)
        self.assertIn("points.double_boss", refused.text)
        self.assertEqual((await self.admin.delete(f"{BASE}/points.double_boss")).status, 200)
        self.assertEqual((await self.admin.delete(f"{BASE}/points.boss")).status, 200)
        self.assertIsNone(await self.item("points.boss"))
        self.assertIsNone(self.server.config.get("points.boss"))
        self.assertEqual((await self.admin.delete(f"{BASE}/points.boss")).status, 404)

    async def test_a_formula_is_copied_to_another_server(self):
        created = await self.admin.post("/api/servers", {"game": "css", "name": "CS:S #2", "short_name": "test2",
                                                         "ip": "203.0.113.20", "port": 27016})
        other = self.handler.server_manager.servers[created.json()["id"]]
        await self.admin.patch(f"{BASE}/skill.revenge", {"value": 7})
        await self.admin.post(BASE, {"key": "points.mine", "display_name": "Mine", "category": "Extra", "value": 4})
        copied = await self.admin.post(f"{BASE}/skill.revenge/copy", {"servers": ["test2"]})
        self.assertEqual(copied.json()["copied"], ["test2"])
        self.assertEqual(other.config.get("skill.revenge"), 7)
        await self.admin.post(f"{BASE}/points.mine/copy", {"servers": ["test2"]})
        self.assertEqual(other.config.formula_of("points.mine"), {"display_name": "Mine", "category": "Extra"})
        await self.admin.patch(f"{BASE}/skill.revenge", {"value": 9})
        kept = await self.admin.post(f"{BASE}/skill.revenge/copy", {"servers": ["test2"]})
        self.assertEqual(kept.json()["kept"], ["test2"])
        self.assertEqual(other.config.get("skill.revenge"), 7)
        forced = await self.admin.post(f"{BASE}/skill.revenge/copy", {"servers": ["test2"], "overwrite": True})
        self.assertEqual(forced.json()["copied"], ["test2"])
        self.assertEqual(other.config.get("skill.revenge"), 9)
        self.assertEqual((await self.admin.post(f"{BASE}/skill.revenge/copy", {"servers": ["nope"]})).status, 404)

    async def test_it_needs_servers_manage_and_is_audited(self):
        viewer = await self.as_role("Viewer")
        self.assertIn((await viewer.get(BASE)).status, (401, 403))
        self.assertIn((await viewer.post(BASE, {"key": "a.b", "display_name": "x", "value": 1})).status, (401, 403))
        await self.admin.patch(f"{BASE}/skill.revenge", {"value": 4})
        self.assertIn("server.formula.update", [row["action"] for row in self.web_repo.audit])
