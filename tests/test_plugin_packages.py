"""
One download per game (pulsestats/plugin_packages.json, tools/package_plugins.py): every game plugin and every pack
has its game, each game's zip has what a game server needs, and the install page lists the same games.
"""
from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from pulsestats import plugin_packages

ROOT = Path(__file__).resolve().parent.parent
SCRIPTING = ROOT / "sourcemod" / "scripting"
GAMES = ROOT / "games"


def load_tool():
    spec = importlib.util.spec_from_file_location("package_plugins", ROOT / "tools" / "package_plugins.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CatalogTests(unittest.TestCase):
    def test_every_plugin_it_names_exists(self):
        for package in plugin_packages.packages():
            for name in plugin_packages.plugins_of(package):
                with self.subTest(package=package["key"], plugin=name):
                    self.assertTrue((SCRIPTING / f"{name}.sp").is_file())

    def test_every_game_plugin_is_in_a_download(self):
        named = {name for package in plugin_packages.packages() for name in package["plugins"]}
        plugins = {path.stem for path in SCRIPTING.glob("*.sp")} - set(plugin_packages.always())
        self.assertEqual(plugins - named, set())

    def test_every_pack_is_some_game_s_and_each_game_has_one(self):
        packs = [package["pack"] for package in plugin_packages.packages()]
        self.assertEqual(sorted(path.name for path in GAMES.glob("*.json")), sorted(set(packs)))
        self.assertEqual(len(packs), len(set(packs)), "two games with one pack: by_pack could not tell them apart")

    def test_a_game_s_pack_is_one_its_plugin_runs(self):
        """The pack says which plugins are its own (tests.plugins / shared_plugins): the download must have one."""
        for package in plugin_packages.packages():
            raw = json.loads((GAMES / package["pack"]).read_text(encoding="utf-8"))
            tests = raw.get("tests") or {}
            declared = {Path(name).stem for name in (tests.get("plugins") or []) + (tests.get("shared_plugins") or [])}
            with self.subTest(package=package["key"]):
                self.assertTrue(declared & set(package["plugins"]), (declared, package["plugins"]))

    def test_keys_are_file_name_safe_and_unique(self):
        keys = [package["key"] for package in plugin_packages.packages()]
        self.assertEqual(len(keys), len(set(keys)))
        for key in keys:
            self.assertRegex(key, r"^[a-z0-9_]+$")

    def test_the_install_page_lists_the_same_games(self):
        page = (ROOT / "docs" / "game-servers" / "install-by-game.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"pulsestats-plugins-([a-z0-9_]+)\.zip", page))
        self.assertEqual(listed, {package["key"] for package in plugin_packages.packages()})

    def test_lookups(self):
        self.assertEqual(plugin_packages.by_pack("tf2.json")["key"], "tf2")
        self.assertEqual(plugin_packages.by_pack("css_default")["key"], "css")
        self.assertIsNone(plugin_packages.by_pack("nope.json"))
        self.assertEqual(plugin_packages.by_key("TF2")["pack"], "tf2.json")
        described = plugin_packages.describe(plugin_packages.by_key("css_ze"), "1.3.0", "https://github.com/x/y/")
        self.assertEqual(described["url"], "https://github.com/x/y/releases/download/v1.3.0/pulsestats-plugins-css_ze.zip")
        self.assertEqual(described["plugins"], ["pulsestats_core", "pulsestats_zombie", "pulsestats_mce", "pulsestats_commands"])
        self.assertTrue(described["requires"])


class PackageToolTests(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.smx = Path(self.tmp.name) / "smx"
        self.smx.mkdir()
        for path in SCRIPTING.glob("*.sp"):
            (self.smx / f"{path.stem}.smx").write_bytes(path.stem.encode())

    def test_one_zip_per_game_with_the_core_its_plugin_and_the_commands(self):
        out = Path(self.tmp.name) / "dist"
        written = self.tool.build(self.smx, out)
        self.assertEqual(len(written), len(plugin_packages.packages()))
        with zipfile.ZipFile(out / "pulsestats-plugins-tf2.zip") as archive:
            self.assertEqual(sorted(archive.namelist()), sorted([
                "README.txt",
                "addons/sourcemod/plugins/pulsestats_core.smx",
                "addons/sourcemod/plugins/pulsestats_tf2.smx",
                "addons/sourcemod/plugins/pulsestats_commands.smx",
            ]))
            self.assertEqual(archive.read("addons/sourcemod/plugins/pulsestats_tf2.smx"), b"pulsestats_tf2")
            readme = archive.read("README.txt").decode()
            self.assertIn("tf2.json", readme)
            self.assertIn("sm-ext-socket", readme)
        with zipfile.ZipFile(out / "pulsestats-plugins-css_ze.zip") as archive:
            self.assertIn("BossHP", archive.read("README.txt").decode())

    def test_a_plugin_that_was_not_built_fails_the_run(self):
        (self.smx / "pulsestats_tf2.smx").unlink()
        with self.assertRaises(SystemExit) as raised:
            self.tool.build(self.smx, Path(self.tmp.name) / "dist")
        self.assertIn("pulsestats_tf2", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
