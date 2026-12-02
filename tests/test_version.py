import subprocess
import sys
import unittest
from pathlib import Path

from pulsestats import __version__, updater

ROOT = Path(__file__).resolve().parents[1]


class VersionTests(unittest.TestCase):
    def test_every_copy_of_the_version_agrees(self):
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "version.py")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), __version__)

    def test_plugins_use_the_shared_version(self):
        for name in ("pulsestats_core", "pulsestats_css", "pulsestats_zombie", "pulsestats_commands"):
            self.assertIn("PULSESTATS_VERSION,", (ROOT / "sourcemod" / "scripting" / f"{name}.sp").read_text(encoding="utf-8"))

    def test_parse_orders_versions(self):
        self.assertGreater(updater.parse("v1.10.0"), updater.parse("1.9.3"))
        self.assertEqual(updater.parse("junk"), ())


if __name__ == "__main__":
    unittest.main()
