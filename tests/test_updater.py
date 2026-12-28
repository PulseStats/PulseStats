"""Installing a release from the website and running it (pulsestats/updater.py), with no network and no real exec."""
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats import __main__ as daemon
from pulsestats import updater
from pulsestats.core.DatabaseHandler import DatabaseError, DatabaseUnreachable

NEW = "99.1.0"


def archive(daemon=True, **files):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, body in {**({"pulsestats/__init__.py": ""} if daemon else {}), "requirements.txt": "same", **files}.items():
            member = tarfile.TarInfo(name)
            member.size = len(body)
            tar.addfile(member, io.BytesIO(body.encode()))
    return data.getvalue()


class UpdaterBase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.origin = Path(folder.name).resolve()
        self.updates = self.origin / "updates"
        (self.origin / "requirements.txt").write_text("same")
        self.env(PULSESTATS_ORIGIN=str(self.origin))

    def env(self, **values):
        patch = mock.patch.dict(os.environ, values)
        patch.start()
        self.addCleanup(patch.stop)

    def release(self, version, starts=None):
        folder = self.updates / version
        folder.mkdir(parents=True)
        (folder / "VERSION").write_text(version + "\n")
        if starts is not None:
            (folder / ".starts").write_text(starts)
        return folder


class InstallTests(UpdaterBase):
    def install(self, data, digest=None, version=NEW):
        latest = {"version": version, "tag": f"v{version}", "asset_url": "https://example.org/a", "asset_digest": digest}
        with mock.patch.object(updater, "latest_release", return_value=latest), \
                mock.patch.object(updater, "_get", return_value=data):
            return updater.install([])

    def left(self):
        return sorted(path.name for path in self.updates.iterdir())

    def test_a_release_is_installed_and_nothing_else_is_left(self):
        data = archive()
        self.assertEqual(self.install(data, "sha256:" + hashlib.sha256(data).hexdigest()), NEW)
        self.assertEqual(self.left(), [NEW])
        self.assertEqual((self.updates / NEW / "VERSION").read_text(), NEW + "\n")
        self.assertTrue((self.updates / NEW / "pulsestats" / "__init__.py").is_file())

    def test_a_release_without_a_digest_is_installed(self):
        self.assertEqual(self.install(archive()), NEW)

    def test_an_archive_that_is_not_the_published_one_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "sha256"):
            self.install(archive(), "sha256:" + "0" * 64)
        self.assertEqual(self.left(), [])

    def test_what_cannot_be_installed_leaves_nothing_behind(self):
        for name, data in (("cut short", archive(**{"pulsestats/big.py": os.urandom(4000).hex()})[:2000]),
                           ("no archive", b"<html>"),
                           ("a path out of the folder", archive(**{"../../evil.py": "x"})),
                           ("no daemon in it", archive(daemon=False))):
            with self.subTest(name), self.assertRaises(Exception):   # noqa: B017 - tarfile, zlib and ours: any refusal
                self.install(data)
            self.assertEqual(self.left(), [], name)
            self.assertFalse((self.origin / "evil.py").exists())

    def test_the_version_that_runs_is_not_installed_again(self):
        for version in (updater.__version__, "0.9.0"):
            with self.subTest(version), self.assertRaisesRegex(RuntimeError, "already the latest"):
                self.install(archive(), version=version)
        self.assertFalse(self.updates.exists())

    def test_the_running_release_is_kept_and_the_older_ones_go(self):
        self.release("98.0.0")
        running = self.release("99.0.0")
        (running / "requirements.txt").write_text("same")
        self.env(PULSESTATS_RELEASE=str(running))
        self.install(archive())
        self.assertEqual(self.left(), ["99.0.0", NEW])

    def test_the_packages_are_installed_when_they_changed(self):
        failed = mock.Mock(returncode=1, stderr="no such package", stdout="")
        with mock.patch.object(updater.subprocess, "run", return_value=failed) as pip, \
                self.assertRaisesRegex(RuntimeError, "no such package"):
            self.install(archive(**{"requirements.txt": "another"}))
        self.assertIn("pip", pip.call_args.args[0])
        self.assertEqual(self.left(), [])
        with mock.patch.object(updater.subprocess, "run") as pip:
            self.install(archive())
        pip.assert_not_called()


class RelaunchTests(UpdaterBase):
    def relaunch(self):
        """The release that relaunch() runs, None for the installed code."""
        with mock.patch.object(updater.os, "execve") as execve, mock.patch.object(sys, "stderr", io.StringIO()) as said:
            updater.relaunch()
        self.said = said.getvalue()
        return Path(execve.call_args.args[2]["PULSESTATS_RELEASE"]).name if execve.called else None

    def test_the_newest_release_runs_only_when_it_is_newer(self):
        self.assertIsNone(self.relaunch())
        self.release("0.9.0")
        self.release(updater.__version__)
        self.assertIsNone(self.relaunch())
        self.release("99.0.0")
        self.release(NEW)
        self.assertEqual(self.relaunch(), NEW)

    def test_a_running_release_does_not_launch_itself_again(self):
        self.env(PULSESTATS_RELEASE=str(self.release(NEW)))
        self.assertIsNone(self.relaunch())

    def test_a_release_that_never_starts_is_given_up_for_the_one_before(self):
        self.release("99.0.0", "ok")
        self.release(NEW)
        self.assertEqual([self.relaunch() for _ in range(5)], [NEW, NEW, NEW, "99.0.0", "99.0.0"])
        self.assertIn(f"{NEW} did not start", self.said)

    def test_and_for_the_installed_code_when_there_is_none(self):
        self.release(NEW, "3")
        self.assertIsNone(self.relaunch())

    def test_a_release_that_was_ready_once_is_never_given_up(self):
        release = self.release(NEW)
        self.relaunch()
        with mock.patch.dict(os.environ, PULSESTATS_RELEASE=str(release)):
            updater.started()
        self.assertEqual([self.relaunch() for _ in range(5)], [NEW] * 5)

    def test_a_database_that_is_away_is_not_the_releases_fault(self):
        release = self.release(NEW)
        for error, tries in ((DatabaseUnreachable("not there"), 0), (DatabaseError("a migration failed"), 1)):
            with self.subTest(error=error):
                self.assertEqual(self.relaunch(), NEW)
                with mock.patch.dict(os.environ, PULSESTATS_RELEASE=str(release)), \
                        mock.patch.object(daemon, "PulseStatsHandler", side_effect=error), \
                        mock.patch.object(daemon.Config, "from_env"), mock.patch.object(daemon, "setup_logging"), \
                        self.assertLogs("pulsestats", "ERROR"):
                    self.assertEqual(daemon.main(), 1)
                self.assertEqual((release / ".starts").read_text(), f"{tries}\n")


if __name__ == "__main__":
    unittest.main()
