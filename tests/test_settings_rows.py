"""Saving a setting (WebRepository.update_setting / create_setting) with MySQL's own way of counting rows."""
import json
import unittest

from pulsestats.api.web.repository import WebRepository
from pulsestats.core.Config import Config


class SettingsTable:
    """pulsestats_settings as a strict MySQL: an update counts the rows it CHANGED, a text too long is an error."""

    def __init__(self, **rows):
        self.rows = {key: json.dumps(value) for key, value in rows.items()}

    def execute(self, query, params):
        if query.startswith("UPDATE"):
            value, key = params
            if self.rows.get(key) in (None, value):
                return 0
            self.rows[key] = value
            return 1
        key, value, description = params
        if len(description or "") > 255:
            raise ValueError("Data too long for column 'description'")
        return 0 if key in self.rows else self.rows.setdefault(key, value) and 1

    def fetch_all(self, _query, params):
        return [{"1": 1}] if params[0] in self.rows else []


class SettingRowTests(unittest.TestCase):
    def test_a_value_saved_again_as_it_was_is_not_a_missing_row(self):
        repository = WebRepository(SettingsTable(Message="hello"))
        self.assertEqual(repository.update_setting("Message", "hello"), 1)
        self.assertEqual(repository.update_setting("Message", "bye"), 1)
        self.assertEqual(repository.update_setting("Mesage", "bye"), 0)          # a typo creates nothing

    def test_every_setting_can_be_created_however_long_its_description(self):
        db = SettingsTable()
        for key, value in Config.flat_defaults().items():
            self.assertEqual(WebRepository(db).create_setting(key, value, Config.DESCRIPTIONS[key]), 1, key)
        self.assertEqual(set(db.rows), set(Config.flat_defaults()))


if __name__ == "__main__":
    unittest.main()
