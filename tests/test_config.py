"""Tests for core/Config.py: the environment, the checks of validate(), and reading settings (see also test_periods_sessions_config)."""
import unittest
from pathlib import Path

from pulsestats.core.Config import Config, ConfigError
from tests.MemoryRepository import MemoryRepository

ROOT = Path(__file__).resolve().parent.parent


class EnvironmentTests(unittest.TestCase):
    def test_defaults_without_any_variable(self):
        config = Config.from_env({})
        self.assertEqual(config["Database"], {"host": "127.0.0.1", "port": 3306, "user": "pulsestats", "password": "",
                                              "database": "pulsestats", "pool_size": 5})
        self.assertEqual(config.path("sql_schema"), ROOT / "schema.sql")
        self.assertEqual(config.path("sql_migrations"), ROOT / "migrations")
        self.assertEqual(config.bootstrap["log_level"], "INFO")
        self.assertFalse(config.settings_loaded)                     # until load_settings()

    def test_every_bootstrap_variable(self):
        config = Config.from_env({
            "PULSESTATS_DB_HOST": "db", "PULSESTATS_DB_PORT": "3307", "PULSESTATS_DB_USER": "u", "PULSESTATS_DB_PASSWORD": "p",
            "PULSESTATS_DB_NAME": "stats", "PULSESTATS_DB_POOL_SIZE": "9", "PULSESTATS_SCHEMA": "/s.sql",
            "PULSESTATS_MIGRATIONS": "/m", "PULSESTATS_LOG_LEVEL": "DEBUG",
        })
        self.assertEqual(config["Database"], {"host": "db", "port": 3307, "user": "u", "password": "p", "database": "stats", "pool_size": 9})
        self.assertEqual((config.path("sql_schema"), config.path("sql_migrations")), (Path("/s.sql"), Path("/m")))
        self.assertEqual(config.bootstrap["log_level"], "DEBUG")

    def test_an_empty_number_is_the_default_and_a_bad_one_is_an_error(self):
        self.assertEqual(Config.from_env({"PULSESTATS_DB_PORT": ""})["Database"]["port"], 3306)
        with self.assertRaisesRegex(ConfigError, "PULSESTATS_DB_POOL_SIZE must be a number, got 'five'"):
            Config.from_env({"PULSESTATS_DB_POOL_SIZE": "five"})

    def test_setting_overrides_are_json_or_plain_strings(self):
        config = Config.from_env({
            "PULSESTATS__PulseStats__WhitelistedIPs": '["10.0.0.0/8"]',
            "PULSESTATS__PulseStats__port": "27200",
            "PULSESTATS__ServerConfig_Default__IncludeBots": "true",
            "PULSESTATS__PulseStats__host": '"0.0.0.0"',                 # quoted JSON string
            "PULSESTATS__Logging__level": "DEBUG",                      # not JSON: kept as written
        })
        self.assertEqual(config.get("PulseStats.WhitelistedIPs"), ["10.0.0.0/8"])
        self.assertEqual(config.get("PulseStats.port"), 27200)
        self.assertIs(config.get("ServerConfig_Default.IncludeBots"), True)
        self.assertIs(config.get("ServerConfig_Default.IncludeBotsPlayers"), True)
        self.assertIs(config.get("ServerConfig_Default.IncludeBotsInvoled"), True)
        self.assertEqual(config.get("PulseStats.host"), "0.0.0.0")
        self.assertEqual(config.get("Logging.level"), "DEBUG")
        config.validate()

    def test_an_upper_cased_name_still_finds_its_setting(self):
        """
        Windows upper-cases every name it puts in a process's environment block, so the documented
        `PULSESTATS__PulseStats__port` arrives as `PULSESTATS__PULSESTATS__PORT` and used to produce the key
        "PULSESTATS.PORT" - a setting that does not exist. The override was dropped without a word and the
        daemon came up on the default port. A name is matched against the known settings, case-insensitively.
        """
        config = Config.from_env({
            "PULSESTATS__PULSESTATS__PORT": "27200",
            "PULSESTATS__WEBAPI__PORT": "5055",
            "PULSESTATS__LOGGING__LEVEL": "DEBUG",
        })
        self.assertEqual(config.get("PulseStats.port"), 27200)
        self.assertEqual(config.get("WebAPI.port"), 5055)
        self.assertEqual(config.get("Logging.level"), "DEBUG")
        config.validate()

    def test_an_unknown_override_keeps_the_name_it_was_given(self):
        # nothing to match it against, so it is left alone rather than guessed at
        config = Config.from_env({"PULSESTATS__Nonsense__key": "1"})
        self.assertEqual(config.overrides, {"Nonsense.key": 1})

    def test_other_variables_are_ignored(self):
        config = Config.from_env({"PULSESTATS__": "x", "PULSESTATS_PORT": "1", "PATH": "/bin"})
        self.assertEqual(config.overrides, {})

    def test_the_database_connection_only_comes_from_the_db_variables(self):
        config = Config.from_env({"PULSESTATS__Database__host": "elsewhere"})
        self.assertEqual(config["Database"]["host"], "127.0.0.1")


class ValidateTests(unittest.TestCase):
    def check(self, settings):
        Config.from_dict(settings).validate()

    def test_the_defaults_are_valid(self):
        Config.from_dict().validate()

    def test_accepted_values(self):
        for settings in ({"PulseStats": {"port": 0}}, {"PulseStats": {"port": 65535}}, {"Logging": {"level": "debug"}},
                         {"CleanupTimeDays": 0}, {"CleanupTimeDays": 2.5}, {"PulseStats": {"FlushIntervalSeconds": 0.5}},
                         {"PeriodCleanupTimeDays": 0}, {"PeriodCleanupTimeDays": 365},
                         {"PulseStats": {"WhitelistedIPs": ["10.0.0.0/8", "1.2.3.4"]}}):
            with self.subTest(settings=settings):
                self.check(settings)

    def test_refused_values(self):
        cases = [
            ({"PulseStats": {"port": 65536}}, "PulseStats.port"),
            ({"PulseStats": {"port": -1}}, "PulseStats.port"),
            ({"PulseStats": {"port": True}}, "PulseStats.port"),
            ({"PulseStats": {"port": "27132"}}, "PulseStats.port"),
            ({"PulseStats": {"WhitelistedIPs": [1]}}, "WhitelistedIPs"),
            ({"PulseStats": {"WhitelistedIPs": "1.2.3.4"}}, "WhitelistedIPs"),
            ({"Logging": {"level": "LOUD"}}, "Logging.level"),
            ({"CleanupTimeDays": True}, "CleanupTimeDays"),
            ({"CleanupTimeDays": "7"}, "CleanupTimeDays"),
            ({"PeriodCleanupTimeDays": -1}, "PeriodCleanupTimeDays"),
            ({"PeriodCleanupTimeDays": False}, "PeriodCleanupTimeDays"),
            ({"PeriodCleanupTimeDays": None}, "PeriodCleanupTimeDays"),
        ]
        for key in ("FlushIntervalSeconds", "MaxMessagesPerSecond", "IdleTimeoutSeconds"):
            cases += [({"PulseStats": {key: value}}, f"PulseStats.{key}") for value in (0, -1, "5", True, None)]
        for settings, message in cases:
            with self.subTest(settings=settings):
                with self.assertRaisesRegex(ConfigError, message):
                    self.check(settings)


class ReadingTests(unittest.TestCase):
    def test_get_item_contains_and_path(self):
        config = Config.from_dict({"PulseStats": {"port": 1234}})
        self.assertEqual(config.get("PulseStats.port"), 1234)
        self.assertEqual(config.get("PulseStats.TLS.certfile"), "")
        self.assertEqual(config.get("PulseStats.port.deeper", "d"), "d")        # a value has no keys
        self.assertIsNone(config.get("Nope.x"))
        self.assertEqual(config["PulseStats"]["port"], 1234)
        self.assertIn("Logging", config)
        self.assertNotIn("Nope", config)
        with self.assertRaises(KeyError) as raised:                             # ConfigError is a KeyError
            config["Nope"]
        self.assertIsInstance(raised.exception, ConfigError)
        self.assertEqual(str(raised.exception), "Missing config key: 'Nope'")   # no quotes around the message
        self.assertEqual(str(ConfigError()), "")
        self.assertEqual(config.path("nope"), Path(""))

    def test_set_wins_over_the_database(self):
        repo = MemoryRepository()
        repo.settings["PulseStats.port"] = 1111
        config = Config.from_env({})
        config.load_settings(repo)
        config.set("PulseStats.port", 2222)
        self.assertEqual(config.get("PulseStats.port"), 2222)

    def test_nothing_is_seeded_when_every_setting_is_stored(self):
        class Repo(MemoryRepository):
            def seed_settings(self, rows):
                raise AssertionError("nothing is missing")
        repo = Repo()
        repo.settings.update(Config.flat_defaults())
        repo.settings["CleanupTimeDays"] = 3
        config = Config.from_env({})
        config.load_settings(repo)
        self.assertTrue(config.settings_loaded)
        self.assertEqual(config.get("CleanupTimeDays"), 3)

    def test_from_dict_needs_no_database(self):
        config = Config.from_dict({"PulseStats": {"port": 0}}, database={"host": "db"})
        self.assertTrue(config.settings_loaded)
        self.assertEqual(config["Database"], {"host": "db"})
        self.assertEqual(config.get("PulseStats.port"), 0)

    def test_a_setting_changed_while_running_is_this_configs_only(self):
        before = Config.flat_defaults()
        config = Config.from_dict({"PulseStats": {"port": 0}})
        self.assertTrue(config.set_runtime("Steam.WebAPIKey", "x" * 32))
        self.assertEqual(config.get("Steam.WebAPIKey"), "x" * 32)
        self.assertEqual(Config.flat_defaults(), before)
        self.assertEqual(Config.from_dict().get("Steam.WebAPIKey"), before["Steam.WebAPIKey"])

    def test_every_description_is_for_a_setting(self):
        # a typo in a description key would leave the panel without the description of the real setting
        self.assertEqual(set(Config.DESCRIPTIONS) - set(Config.flat_defaults()), set())

    def test_every_setting_has_a_description(self):
        # #499: the Settings page shows what each setting is for, so none may be left without one
        self.assertEqual(set(Config.flat_defaults()) - set(Config.DESCRIPTIONS), set())


if __name__ == "__main__":
    unittest.main()
