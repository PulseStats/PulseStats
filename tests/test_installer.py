"""install.sh, with a `docker` that does nothing: what it writes in .env, the first time and when it is run again."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("bash") and shutil.which("sed"), "needs bash")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in ("install.sh", "docker-compose.yml", "docker-compose.external-db.yml", ".env.example"):
            shutil.copy(ROOT / name, self.folder)
        (self.folder / "bin").mkdir()
        docker = self.folder / "bin" / "docker"
        docker.write_text("#!/bin/sh\nexit 0\n")
        docker.chmod(0o755)
        self.env_file = self.folder / ".env"

    def install(self, *options):
        return subprocess.run(["bash", "install.sh", "--yes", *options], cwd=self.folder, capture_output=True, text=True,
                              env={"PATH": f"{self.folder / 'bin'}:/usr/local/bin:/usr/bin:/bin"}, timeout=60)

    def env(self):
        lines = self.env_file.read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))

    def test_the_first_run_writes_an_env_only_its_owner_reads(self):
        done = self.install("--web-port", "9000")
        self.assertEqual(done.returncode, 0, done.stderr)
        env = self.env()
        self.assertEqual((env["PULSESTATS_WEB_PORT"], env["PULSESTATS_PORT"], env["PULSESTATS_WEB_BIND"]),
                         ("9000", "27132", "0.0.0.0"))
        self.assertEqual({len(env[key]) for key in ("PULSESTATS_DB_PASSWORD", "MYSQL_ROOT_PASSWORD")}, {24})
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)

    def test_what_is_no_port_is_refused_and_nothing_is_written(self):
        for options in (("--web-port", "80/tcp"), ("--web-port", "abc"), ("--game-port", "0"),
                        ("--game-port", "65536"), ("--web-port",)):
            with self.subTest(options):
                done = self.install(*options)
                self.assertEqual(done.returncode, 1)
                self.assertIn("a port is a number from 1 to 65535", done.stderr)
                self.assertFalse(self.env_file.exists())

    def test_an_empty_env_left_by_a_run_that_failed_is_written_again(self):
        self.env_file.touch()
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(len(self.env()["PULSESTATS_DB_PASSWORD"]), 24)

    def test_running_it_again_applies_the_options_and_keeps_the_rest(self):
        self.install()
        before = self.env()
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.env(), before)
        done = self.install("--local-only", "--web-port", "9000", "--game-port", "27200")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.env(), {**before, "PULSESTATS_WEB_BIND": "127.0.0.1", "PULSESTATS_WEB_PORT": "9000",
                                      "PULSESTATS_PORT": "27200", "PULSESTATS_TRUSTED_PROXIES": ""})
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)

    def test_an_option_whose_line_is_not_in_the_env_is_added(self):
        self.env_file.write_text("PULSESTATS_DB_PASSWORD=mine\nPULSESTATS_TRUSTED_PROXIES='[\"10.0.0.1\"]'")
        self.assertEqual(self.install("--local-only").returncode, 0)
        self.assertEqual(self.env(), {"PULSESTATS_DB_PASSWORD": "mine", "PULSESTATS_WEB_BIND": "127.0.0.1",
                                      "PULSESTATS_TRUSTED_PROXIES": "'[\"10.0.0.1\"]'"})


if __name__ == "__main__":
    unittest.main()
