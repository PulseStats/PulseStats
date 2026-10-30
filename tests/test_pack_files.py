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
