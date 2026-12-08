"""The pack files from the panel (#293): list, read, create, save, copy, delete, and a pack made out of a server."""
import json
import shutil
import tempfile
from pathlib import Path

from pulsestats.api.web import packs
from tests.test_web_api import WebBase

ROOT = Path(__file__).resolve().parent.parent


class PackFilesBase(WebBase):
    """A copy of games/ and an empty custom folder to write in: a test never touches the packs that ship."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = Path(tempfile.mkdtemp(prefix="pulsestats-packs-"))
        self.addCleanup(shutil.rmtree, folder, True)
        self.games = folder / "games"
        shutil.copytree(ROOT / "games", self.games)
        self.custom = folder / "packs"
        for attribute, value in (("PACKS_DIR", self.games), ("CUSTOM_PACKS_DIR", self.custom)):
            self.addCleanup(setattr, packs, attribute, getattr(packs, attribute))
            setattr(packs, attribute, value)
        self.admin = await self.as_admin()

    def on_disk(self, name):
        """The file the name stands for: the custom one when there is one, as the daemon reads it."""
        path = self.custom / name if (self.custom / name).is_file() else self.games / name
        return json.loads(path.read_text(encoding="utf-8"))


class PackFileTests(PackFilesBase):
    async def test_the_list_says_which_pack_extends_which(self):
        items = {item["pack"]: item for item in (await self.admin.get("/api/packs")).json()["items"]}
        self.assertEqual(items["css_ze.json"]["extends"], "css_default.json")
        self.assertIn("css_ze.json", items["css_default.json"]["extended_by"])
        self.assertIsNone(items["css_default.json"]["extends"])
        self.assertTrue(items["css_default.json"]["counts"]["server_config"])

    async def test_a_pack_reads_as_written_or_resolved(self):
        raw = (await self.admin.get("/api/packs/css_ze.json")).json()
        self.assertEqual(raw["content"]["extends"], "css_default.json")
        whole = (await self.admin.get("/api/packs/css_ze", resolved=True)).json()
        self.assertNotIn("extends", whole["content"])
        self.assertEqual(whole["content"], packs.load("css_ze.json"))
        self.assertEqual((await self.admin.get("/api/packs/nothing.json")).status, 404)

    async def test_a_name_cannot_leave_games(self):
        for name in ("../tools/x.json", "..json", ".hidden.json", "a/b.json"):
            response = await self.admin.post("/api/packs", {"name": name})
            self.assertIn(response.status, (400, 404, 405), name)
        self.assertFalse((self.games.parent / "tools").exists())

    async def test_a_blank_pack_has_every_section(self):
        response = await self.admin.post("/api/packs", {"name": "mine", "description": "My game"})
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["pack"], "mine.json")
        content = self.on_disk("mine.json")
        self.assertEqual(content["_comment"], "My game")
        self.assertEqual(content["stats"], [])
        self.assertEqual(content["server_config"], {})
        self.assertEqual(response.json()["problems"], [])
        # it is a pack now: listed, and loadable into a server
        self.assertIn("mine.json", {item["pack"] for item in (await self.admin.get("/api/packs")).json()["items"]})
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "mine.json"})
        self.assertEqual(applied.status, 200, applied.text)

    async def test_a_new_pack_can_be_built_on_another(self):
        response = await self.admin.post("/api/packs", {"name": "child", "extends": "css_default.json"})
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(self.on_disk("child.json"), {"extends": "css_default.json"})
        self.assertEqual(response.json()["counts"], packs.counts_of(packs.load("css_default.json")))
        missing = await self.admin.post("/api/packs", {"name": "orphan", "extends": "nothing.json"})
        self.assertEqual(missing.status, 404, missing.text)

    async def test_an_uploaded_pack_is_written_as_given(self):
        content = {"_comment": "uploaded", "stats": [], "server_config": {"X": 1}}
        response = await self.admin.post("/api/packs", {"name": "up.json", "content": content})
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(self.on_disk("up.json"), content)

    async def test_create_and_copy_never_overwrite(self):
        response = await self.admin.post("/api/packs", {"name": "css_default"})
        self.assertEqual(response.status, 409, response.text)
        response = await self.admin.post("/api/packs/css_ze.json/copy", {"name": "css_default.json"})
        self.assertEqual(response.status, 409, response.text)

    async def test_a_copy_is_the_same_file_and_an_extend_is_a_child(self):
        copied = await self.admin.post("/api/packs/css_ze.json/copy", {"name": "ze2"})
        self.assertEqual(copied.status, 201, copied.text)
        self.assertEqual(self.on_disk("ze2.json"), self.on_disk("css_ze.json"))
        child = await self.admin.post("/api/packs/css_ze.json/copy", {"name": "ze3", "mode": "extend"})
        self.assertEqual(child.status, 201, child.text)
        self.assertEqual(self.on_disk("ze3.json")["extends"], "css_ze.json")
        self.assertEqual(packs.load("ze3.json")["stats"], packs.load("css_ze.json")["stats"])

    async def test_a_save_replaces_the_file_and_reports_what_the_import_would_say(self):
        await self.admin.post("/api/packs", {"name": "mine"})
        content = {"stats": [{"entity_type": "player", "stat_key": "x", "display_name": "X",
                              "value_config": {"type": "int", "initial": 0, "formula": "stats.nope +"}}]}
        response = await self.admin.put("/api/packs/mine.json", {"content": content})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.on_disk("mine.json"), content)
        self.assertTrue(response.json()["problems"])                 # saved, and the broken formula is said
        self.assertEqual((await self.admin.put("/api/packs/none.json", {"content": {}})).status, 404)

    async def test_a_pack_that_does_not_resolve_is_not_written(self):
        await self.admin.post("/api/packs", {"name": "mine"})
        before = self.on_disk("mine.json")
        for content in ({"extends": "nothing.json"}, {"extends": "mine.json"},
                        {"remove": {"stats": []}}):
            response = await self.admin.put("/api/packs/mine.json", {"content": content})
            self.assertEqual(response.status, 400, f"{content}: {response.text}")
        self.assertEqual(self.on_disk("mine.json"), before)
        # a circle through another pack
        await self.admin.post("/api/packs", {"name": "other", "extends": "mine.json"})
        response = await self.admin.put("/api/packs/mine.json", {"content": {"extends": "other.json"}})
        self.assertEqual(response.status, 400, response.text)

    async def test_a_change_that_breaks_a_child_says_so(self):
        await self.admin.post("/api/packs", {"name": "base", "content": {"events": [{"event_name": "a"}]}})
        await self.admin.post("/api/packs", {"name": "kid", "content": {"extends": "base.json",
                                                                       "remove": {"events": ["a"]}}})
        response = await self.admin.put("/api/packs/base.json", {"content": {"events": []}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(len(response.json()["broken_children"]), 1)
        self.assertIn("kid.json", response.json()["broken_children"][0])

    async def test_a_pack_others_extend_cannot_be_deleted(self):
        response = await self.admin.delete("/api/packs/css_default.json")
        self.assertEqual(response.status, 409, response.text)
        self.assertTrue((self.games / "css_default.json").is_file())
        await self.admin.post("/api/packs", {"name": "mine"})
        response = await self.admin.delete("/api/packs/mine.json")
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse((self.custom / "mine.json").exists())
        self.assertEqual((await self.admin.delete("/api/packs/mine.json")).status, 404)

    async def test_nothing_is_written_to_the_shipped_packs(self):
        # games/ is the code's own (the image, an update's folder): what the panel writes must outlive it
        shipped = {path.name: path.read_bytes() for path in self.games.glob("*.json")}
        await self.admin.post("/api/packs", {"name": "mine", "extends": "css_default.json"})
        await self.admin.post("/api/packs/css_ze.json/copy", {"name": "ze2"})
        await self.admin.put("/api/packs/css_zombie.json", {"content": {"extends": "css_default.json"}})
        await self.admin.post("/api/servers/test1/packs/generate", {"name": "gen"})
        self.assertEqual({path.name: path.read_bytes() for path in self.games.glob("*.json")}, shipped)
        self.assertEqual(sorted(path.name for path in self.custom.glob("*.json")),
                         ["css_zombie.json", "gen.json", "mine.json", "ze2.json"])
        items = {item["pack"]: item for item in (await self.admin.get("/api/packs")).json()["items"]}
        self.assertEqual((items["mine.json"]["custom"], items["mine.json"]["shipped"]), (True, False))
        self.assertEqual((items["css_zombie.json"]["custom"], items["css_zombie.json"]["shipped"]), (True, True))
        self.assertEqual((items["css_default.json"]["custom"], items["css_default.json"]["shipped"]), (False, True))
        # a custom pack is built on a shipped one, and Load a pack gives the whole of it
        self.assertEqual(packs.load("mine.json")["stats"], packs.load("css_default.json")["stats"])
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "mine.json"})
        self.assertEqual(applied.status, 200, applied.text)

    async def test_an_edited_shipped_pack_counts_until_its_changes_are_deleted(self):
        content = packs.read_file("css_default.json")
        content["server_config"]["X"] = 1
        response = await self.admin.put("/api/packs/css_default.json", {"content": content})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.on_disk("css_default.json"), content)
        self.assertEqual(packs.load("css_default.json")["server_config"]["X"], 1)
        # the packs built on it, shipped ones included, are built on the edited copy
        self.assertEqual(packs.load("css_ze.json")["server_config"]["X"], 1)
        # a circle through the shipped packs is seen before the copy is written
        response = await self.admin.put("/api/packs/css_default.json", {"content": {"extends": "css_ze.json"}})
        self.assertEqual(response.status, 400, response.text)
        # deleting the copy brings the shipped one back, even with packs built on it; the shipped one stays
        response = await self.admin.delete("/api/packs/css_default.json")
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse((self.custom / "css_default.json").exists())
        self.assertNotIn("X", packs.load("css_default.json").get("server_config", {}))
        response = await self.admin.delete("/api/packs/css_zombie.json")
        self.assertEqual(response.status, 409, response.text)
        self.assertTrue((self.games / "css_zombie.json").is_file())

    async def test_reading_and_writing_need_definitions_manage(self):
        viewer = await self.as_role("Viewer")
        for response in (await viewer.get("/api/packs"),
                         await viewer.get("/api/packs/css_ze.json"),
                         await viewer.post("/api/packs", {"name": "x"}),
                         await viewer.put("/api/packs/css_ze.json", {"content": {}}),
                         await viewer.post("/api/packs/css_ze.json/copy", {"name": "y"}),
                         await viewer.delete("/api/packs/css_ze.json"),
                         await viewer.post("/api/servers/test1/packs/generate", {})):
            self.assertIn(response.status, (401, 403), response.text)
        self.assertFalse((self.games / "x.json").exists())
        self.assertFalse((self.custom / "x.json").exists())

    async def test_writes_are_audited(self):
        await self.admin.post("/api/packs", {"name": "mine"})
        await self.admin.delete("/api/packs/mine.json")
        rows = [(row["action"], row["target"]) for row in self.web_repo.audit]
        self.assertIn(("pack.create", "pack:mine.json"), rows)
        self.assertIn(("pack.delete", "pack:mine.json"), rows)


class GeneratePackTests(PackFilesBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(applied.json()["errors"], [])

    async def test_a_server_becomes_a_pack_that_makes_another_server_the_same(self):
        response = await self.admin.post("/api/servers/test1/packs/generate", {"name": "from_test1"})
        self.assertEqual(response.status, 200, response.text)
        body = response.json()
        self.assertEqual(body["pack"], "from_test1.json")
        content = self.on_disk("from_test1.json")
        self.assertEqual(content, body["content"])
        shipped = packs.load("css_default.json")

        def keys(bundle, section, *fields):
            return {tuple(item[field] for field in fields) for item in bundle.get(section) or []}

        for section, fields in (("stats", ("entity_type", "stat_key")), ("infos", ("entity_type", "info_key")),
                                ("period_types", ("kind",)), ("awards", ("period_kind", "award_key"))):
            self.assertLessEqual(keys(shipped, section, *fields), keys(content, section, *fields), section)
        self.assertLessEqual(keys(shipped, "events", "event_name"), keys(content, "events", "event_name"))
        # the built-in events are the daemon's own
        self.assertNotIn("player_connect", {event["event_name"] for event in content["events"]}
                         - {event["event_name"] for event in shipped["events"]})
        # a declared-only type's entities (hit groups) are carried, an auto-created one's are not by default
        types = {entity["entity_type"] for entity in content["entities"]}
        self.assertIn("hitgroup", types)
        self.assertNotIn("player", types)
        self.assertEqual(body["entity_types"], packs.default_entity_types(self.server))
        # the config its rules read, not the daemon's settings
        self.assertIn("SkillMode", content["server_config"])
        self.assertNotIn("MinPlayers", content["server_config"])
        self.assertEqual(body["problems"], [])

    async def test_generating_changes_nothing_of_the_server(self):
        stat = self.server.entity_manager.player_entity_type.stats["kills"]
        before = json.dumps(stat.value_config, sort_keys=True)
        content = (await self.admin.post("/api/servers/test1/packs/generate", {})).json()["content"]
        self.assertEqual(json.dumps(stat.value_config, sort_keys=True), before)
        mine = next(item for item in content["stats"] if item["stat_key"] == "kills")
        self.assertIsNot(mine["value_config"], stat.value_config)

    async def test_without_a_name_it_is_only_answered(self):
        response = await self.admin.post("/api/servers/test1/packs/generate", {"entity_types": ["team"]})
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(response.json()["pack"])
        self.assertEqual({entity["entity_type"] for entity in response.json()["content"]["entities"]}, {"team"})
        self.assertEqual(sorted(p.name for p in self.games.glob("*.json")),
                         sorted(p.name for p in (ROOT / "games").glob("*.json")))

    async def test_a_generated_pack_applies_cleanly(self):
        await self.admin.post("/api/servers/test1/packs/generate", {"name": "again"})
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "again.json"})
        self.assertEqual(applied.status, 200, applied.text)
        self.assertEqual(applied.json()["errors"], [])

    async def test_a_built_in_events_listeners_are_carried_and_are_no_problem(self):
        listeners = [{"notification": {"player": "Hello {event.name}"}}]
        await self.server.event_manager.set_builtin_listeners("player_connect", {"listeners": listeners})
        body = (await self.admin.post("/api/servers/test1/packs/generate", {"name": "greets"})).json()
        self.assertIn({"event_name": "player_connect", "listeners": listeners}, body["content"]["events"])
        self.assertEqual(body["problems"], [])

    async def test_the_players_and_the_server_are_never_carried(self):
        for code in ("player", "server", "nothing"):
            response = await self.admin.post("/api/servers/test1/packs/generate", {"entity_types": [code]})
            self.assertEqual(response.status, 400, f"{code}: {response.text}")

    async def test_an_existing_name_is_refused_unless_told_to_overwrite(self):
        response = await self.admin.post("/api/servers/test1/packs/generate", {"name": "css_zombie.json"})
        self.assertEqual(response.status, 409, response.text)
        response = await self.admin.post("/api/servers/test1/packs/generate", {"name": "mine"})
        self.assertEqual(response.status, 200, response.text)
        response = await self.admin.post("/api/servers/test1/packs/generate", {"name": "mine", "overwrite": True})
        self.assertEqual(response.status, 200, response.text)
