import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats import __version__, updater

ROOT = Path(__file__).resolve().parents[1]


class VersionTests(unittest.TestCase):
    def test_every_copy_of_the_version_agrees(self):
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "version.py")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), __version__)

    def test_plugins_use_the_shared_version(self):
        for name in ("pulsestats_core", "pulsestats_css", "pulsestats_zombie", "pulsestats_mce", "pulsestats_commands"):
            self.assertIn("PULSESTATS_VERSION,", (ROOT / "sourcemod" / "scripting" / f"{name}.sp").read_text(encoding="utf-8"))

    def test_parse_orders_versions(self):
        self.assertGreater(updater.parse("v1.10.0"), updater.parse("1.9.3"))
        self.assertEqual(updater.parse("junk"), ())



class ReleaseImagesTests(unittest.TestCase):
    """
    An update installed from the website runs from updates/<version>/ and the pictures its packs name are in that
    release's pulsestats_images/, not in the installation's: they are served first, the installation's folder (the
    uploads) behind them.
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.origin = Path(folder.name) / "install"
        self.release = Path(folder.name) / "install" / "updates" / "9.9.9"
        for path, body in {"pulsestats_images/uploads/mine.png": b"upload",
                           "pulsestats_images/flags/old.png": b"installation",
                           "updates/9.9.9/pulsestats_images/games/tf2/weapons/scattergun.png": b"release",
                           "updates/9.9.9/pulsestats_images/flags/old.png": b"newer"}.items():
            (self.origin / path).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / path).write_bytes(body)

    def running(self):
        return mock.patch.dict(os.environ, {"PULSESTATS_RELEASE": str(self.release),
                                            "PULSESTATS_ORIGIN": str(self.origin)})

    def test_the_release_comes_first_and_the_installation_keeps_the_uploads(self):
        configured = (self.origin / "pulsestats_images").resolve()
        with self.running():
            folders = updater.images_folders(configured)
        self.assertEqual(folders, [(self.release / "pulsestats_images").resolve(), configured])

    def test_without_a_release_or_with_a_folder_of_your_own_nothing_changes(self):
        configured = (self.origin / "pulsestats_images").resolve()
        self.assertEqual(updater.images_folders(configured), [configured])
        elsewhere = (self.origin / "updates").resolve()
        with self.running():
            self.assertEqual(updater.images_folders(elsewhere), [elsewhere])

    def test_the_mount_serves_both(self):
        import fastapi
        from pulsestats.api.web import API

        app = fastapi.FastAPI()
        with self.running():
            API._mount_images(app, str(self.origin / "pulsestats_images"))
        files = next(route for route in app.routes if getattr(route, "name", None) == "images").app
        found = {name: Path(files.lookup_path(name)[0]).read_bytes()
                 for name in ("games/tf2/weapons/scattergun.png", "uploads/mine.png", "flags/old.png")}
        self.assertEqual(found, {"games/tf2/weapons/scattergun.png": b"release", "uploads/mine.png": b"upload",
                                 "flags/old.png": b"newer"})
        self.assertIsNone(files.lookup_path("../install/pulsestats_images/uploads/mine.png")[1])

    def test_the_release_archive_ships_the_pictures_but_not_the_uploads(self):
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("pulsestats_images", workflow.split("tar --exclude")[1].split("\n\n")[0])
        self.assertIn("--exclude='pulsestats_images/uploads'", workflow)


if __name__ == "__main__":
    unittest.main()
