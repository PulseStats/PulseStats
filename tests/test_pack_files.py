"""The pack files shipped in games/ must load and validate, the same check CI runs with --dry-run."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats.Constants import BUILTIN_TYPE_IMAGES

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)

PACKS = sorted((ROOT / "games").glob("*.json"))


class PackFileTests(unittest.TestCase):
    def test_there_are_packs(self):
        self.assertTrue(PACKS)

    def test_every_pack_is_valid(self):
        for path in PACKS:
            with self.subTest(pack=path.name):
                self.assertEqual(imp.validate_pack(imp.load_pack(path)), [])

    def test_the_packs_of_one_game_agree_on_the_config_they_share(self):
        """
        A pack's server_config is the defaults of the whole game, so on a game with a CS:S server and a zombie one the
        last pack loaded decides for both: a key they share must mean the same on both.
        """
        shared = {}
        for name in ("css_default.json", "css_zombie.json", "css_ze.json"):
            for key, value in imp.load_pack(ROOT / "games" / name)["server_config"].items():
                with self.subTest(pack=name, key=key):
                    self.assertEqual(shared.setdefault(key, value), value)

    def test_every_round_is_a_part_of_its_map(self):
        """
        A round is scoped to the map it is played on and nested under it (level 5 under the map's 10), in every
        pack: the zombie packs had theirs unscoped and unnested, so a ZE round had no map and no super period.
        """
        for path in PACKS:
            with self.subTest(pack=path.name):
                kinds = {item["kind"]: item for item in imp.load_pack(path).get("period_types") or []}
                if "round" not in kinds:
                    continue
                self.assertEqual((kinds["round"].get("scope_role"), kinds["round"].get("level")), ("map", 5))
                self.assertLess(kinds["round"]["level"], kinds["map"]["level"])

    def test_every_dashboard_stat_exists(self):
        """data.dashboard (#341) is inherited with the player type, and a key the pack has no stat for adds nothing."""
        for path in PACKS:
            bundle = imp.load_pack(path)
            stats = {s["stat_key"] for s in bundle["stats"] if s["entity_type"] == "player"
                     and "formula" not in s["value_config"]}
            player = next(t for t in bundle["entity_types"] if t["code"] == "player")
            for key in player["data"]["dashboard"]:
                with self.subTest(pack=path.name, stat=key):
                    self.assertIn(key, stats)

    # ---- pictures (#163) ---------------------------------------------------------------------------
    def test_every_entity_type_of_every_pack_has_its_own_picture(self):
        """A type with no `type_image` is a blank square in the sidebar and the listing."""
        for path in PACKS:
            for entry in imp.load_pack(path).get("entity_types") or []:
                with self.subTest(pack=path.name, type=entry["code"]):
                    self.assertTrue((entry.get("data") or {}).get("type_image"),
                                    f"{entry['code']} has no data.type_image")

    def test_every_picture_a_pack_names_is_a_file_that_exists(self):
        """
        A path under /api/images/ is served from pulsestats_images/ (WebAPI.ImagesPath), so a typo is a broken
        image nobody notices until a page is open. A `{target_name}` pattern is checked against the entities
        the pack itself ships, which is what makes the weapon pattern safe to use at all.
        """
        prefix = "/api/images/"
        for path in PACKS:
            bundle = imp.load_pack(path)
            entities = bundle.get("entities") or []
            for entry in bundle.get("entity_types") or []:
                data = entry.get("data") or {}
                for field in ("type_image", "image"):
                    pattern = data.get(field)
                    if not isinstance(pattern, str) or not pattern.startswith(prefix):
                        continue
                    # an entity with a picture of its own never reads the type's (serializers.entity_image): a
                    # weapon HLstatsX:CE has no icon for points at the weapon type's instead
                    names = ([e["target_name"] for e in entities if e.get("entity_type") == entry["code"]
                              and not (e.get("data") or {}).get("image")]
                             if "{target_name" in pattern else [None])
                    if not names:
                        # a type whose entities only exist at runtime (country: GeoIP names them, not the pack).
                        # The files cannot be listed from here, so the folder they live in is what is checked.
                        folder = ROOT / "pulsestats_images" / pattern[len(prefix):].rsplit("/", 1)[0]
                        with self.subTest(pack=path.name, folder=str(folder)):
                            self.assertTrue(folder.is_dir(), f"{pattern} points into no folder")
                        continue
                    for name in names:
                        resolved = (pattern.replace("{target_name_lower}", str(name).lower())
                                           .replace("{target_name_upper}", str(name).upper())
                                           .replace("{target_name}", str(name))) if name else pattern
                        file = ROOT / "pulsestats_images" / resolved[len(prefix):]
                        with self.subTest(pack=path.name, image=resolved):
                            self.assertTrue(file.is_file(), f"{resolved} is not a file")

    def test_every_entity_picture_a_pack_names_is_a_file_that_exists(self):
        """The same for a picture set on one entity (the hit group drawings)."""
        prefix = "/api/images/"
        for path in PACKS:
            for entity in imp.load_pack(path).get("entities") or []:
                image = (entity.get("data") or {}).get("image") or entity.get("image")
                if not isinstance(image, str) or not image.startswith(prefix):
                    continue
                with self.subTest(pack=path.name, image=image):
                    self.assertTrue((ROOT / "pulsestats_images" / image[len(prefix):]).is_file(), image)

    def test_every_icon_the_daemon_gives_a_type_it_creates_is_a_file_that_exists(self):
        """
        `player`, `server` and `country` are the daemon's own types, not a pack's: it creates them whether or
        not a pack ever registers one, so it carries their icons itself (Constants.BUILTIN_TYPE_IMAGES, #193).
        A typo there is a blank square on every server.
        """
        prefix = "/api/images/"
        for code, pattern in BUILTIN_TYPE_IMAGES.items():
            with self.subTest(type=code, image=pattern):
                self.assertTrue(pattern.startswith(prefix), pattern)
                self.assertTrue((ROOT / "pulsestats_images" / pattern[len(prefix):]).is_file(), pattern)

    def test_the_packs_and_the_daemon_agree_on_the_icon_of_a_type_they_both_know(self):
        """A `player` type drawn one way by the pack and another by the daemon would change on every pack."""
        for path in PACKS:
            for entry in imp.load_pack(path).get("entity_types") or []:
                expected = BUILTIN_TYPE_IMAGES.get(entry["code"])
                if expected is None:
                    continue
                with self.subTest(pack=path.name, type=entry["code"]):
                    self.assertEqual((entry.get("data") or {}).get("type_image"), expected)

    def test_no_two_weapons_of_a_pack_have_the_same_name(self):
        """Two rows, two stats and two awards nobody can tell apart. Allowed: one weapon under two engine names."""
        same = {"csgo.json": {"sg553", "sg556"}, "ges.json": {"rocket", "rocketlauncher"},
                "sgtls.json": {"grenade", "grenade_projectile"}}
        for path in PACKS:
            names = {}
            for entity in imp.load_pack(path).get("entities") or []:
                if entity["entity_type"] == "weapon":
                    names.setdefault(entity["display_name"], set()).add(entity["target_name"])
            for name, weapons in names.items():
                if weapons != same.get(path.name):
                    with self.subTest(pack=path.name, name=name):
                        self.assertEqual(len(weapons), 1, weapons)

    def test_every_pack_imports(self):
        for path in PACKS:
            with self.subTest(pack=path.name):
                bundle = imp.load_pack(path)
                counts = imp.import_pack(imp.MemoryStore(), 1, bundle)
                self.assertEqual(counts["stats"], len(bundle.get("stats", [])))

    def test_a_duplicate_key_is_an_error(self):
        # json.loads keeps the LAST value of a repeated key, so a second "stats" list silently replaced the first one
        text = '{"stats": [{"stat_key": "a"}], "events": [], "stats": [{"stat_key": "b"}]}'
        self.assertEqual(json.loads(text)["stats"], [{"stat_key": "b"}])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pack.json"
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate key 'stats'"):
                imp.load_pack(path)
            path.write_text('{"stats": [{"stat_key": "a", "display_name": "A", "stat_key": "b"}]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate key 'stat_key'"):
                imp.load_pack(path)

    def test_a_pack_made_in_the_panel_finds_the_shipped_pack_it_extends(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mine.json"                            # packs/, not next to games/
            path.write_text(json.dumps({"extends": "css_default.json", "server_config": {"Mine": 1}}), encoding="utf-8")
            bundle = imp.load_pack(path)
            self.assertEqual(bundle["stats"], imp.load_pack(ROOT / "games" / "css_default.json")["stats"])
            self.assertEqual(bundle["server_config"]["Mine"], 1)

    def test_the_command_line_reports_a_duplicate_key(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pack.json"
            path.write_text('{"stats": [], "stats": []}', encoding="utf-8")
            argv = ["import_pack_to_defaults.py", "--pack", str(path), "--dry-run"]
            with mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                self.assertEqual(imp.main(), 1)


if __name__ == "__main__":
    unittest.main()
