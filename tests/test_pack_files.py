"""The pack files shipped in games/ must load and validate, the same check CI runs with --dry-run."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
                    names = ([e["target_name"] for e in entities if e.get("entity_type") == entry["code"]]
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

    def test_the_command_line_reports_a_duplicate_key(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pack.json"
            path.write_text('{"stats": [], "stats": []}', encoding="utf-8")
            argv = ["import_pack_to_defaults.py", "--pack", str(path), "--dry-run"]
            with mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                self.assertEqual(imp.main(), 1)


if __name__ == "__main__":
    unittest.main()
