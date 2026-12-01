"""
Importing an HLstatsX:CE database (#hlstats): tools/import_hlstats.py, pulsestats/importers/hlstats.py.

The HLstats side is a fake source with the rows its queries answer; the PulseStats side is a server running
games/css_default.json, whose stat keys are HLstats' CS:S ones.
"""
import unittest
from datetime import datetime

from pulsestats.importers.hlstats import HLstatsImporter, ImportOptions, steam64
from tests.test_integration import IntegrationBase

ALICE = "76561197960265733"          # 0:1:2 -> base + 2 * 2 + 1
BOB = "76561197960265748"            # [U:1:20]


def player(player_id, name, **values):
    row = {"playerId": player_id, "lastName": name, "lastAddress": "10.0.0.1", "flag": "fr", "kills": 0,
           "deaths": 0, "suicides": 0, "skill": 1000, "shots": 0, "hits": 0, "teamkills": 0, "headshots": 0,
           "connection_time": 0, "hideranking": 0, "last_event": 1700000000, "createdate": 1600000000}
    row.update(values)
    return row


class FakeSource:
    def __init__(self):
        self.rows = {
            "players": [player(1, "Alice", kills=10, deaths=4, headshots=3, skill=1100, connection_time=3600),
                        player(2, "Alice old", kills=5, skill=1050, last_event=1650000000, createdate=1500000000),
                        player(3, "Bob", kills=1, flag="", hideranking=1),
                        player(4, "Bot", kills=99)],
            "unique_ids": [{"playerId": 1, "uniqueId": "1:2"}, {"playerId": 2, "uniqueId": "STEAM_0:1:2"},
                           {"playerId": 3, "uniqueId": "[U:1:20]"}, {"playerId": 4, "uniqueId": "BOT:Bot"}],
            "player_names": [{"playerId": 1, "name": "Alice", "lastuse": datetime(2023, 1, 1), "numuses": 3},
                             {"playerId": 2, "name": "Alice old", "lastuse": None, "numuses": 1}],
            "weapon_frags": [{"playerId": 1, "weapon": "ak47", "kills": 6, "headshots": 2},
                             {"playerId": 2, "weapon": "ak47", "kills": 1, "headshots": 0},
                             {"playerId": 1, "weapon": "laser", "kills": 1, "headshots": 0}],
            "actions": [{"playerId": 1, "code": "Planted_The_Bomb", "count": 2}],
            "hitgroups": [{"playerId": 1, "head": 5, "chest": 7, "stomach": 0, "leftarm": 0, "rightarm": 0,
                           "leftleg": 0, "rightleg": 1}],
            "connections": [{"playerId": 1, "count": 4}],
            "player_ips": [],
            "weapons": [{"code": "ak47", "name": "AK-47", "kills": 500, "headshots": 100}],
            "maps": [{"map": "de_dust2", "kills": 900, "headshots": 200}],
            "servers": [{"serverId": 1, "name": "x", "kills": 1000, "rounds": 50, "suicides": 3, "headshots": 300,
                         "bombs_planted": 7, "bombs_defused": 2, "ct_wins": 20, "ts_wins": 30, "ct_shots": 0,
                         "ct_hits": 0, "ts_shots": 0, "ts_hits": 0, "map_changes": 9}],
        }

    def __getattr__(self, name):
        if name in self.rows:
            return lambda: list(self.rows[name])
        raise AttributeError(name)


class SteamIdTests(unittest.TestCase):
    def test_every_spelling_of_an_hlstats_unique_id(self):
        self.assertEqual(steam64("1:2"), ALICE)
        self.assertEqual(steam64("STEAM_0:1:2"), ALICE)
        self.assertEqual(steam64("STEAM_1:1:2"), ALICE)
        self.assertEqual(steam64("[U:1:20]"), BOB)
        self.assertEqual(steam64(ALICE), ALICE)
        self.assertIsNone(steam64("BOT:Bob"))
        self.assertIsNone(steam64("192.168.0.4"))


class HLstatsImportTests(IntegrationBase):
    def run_import(self, **options):
        importer = HLstatsImporter(self.repo, 1, "test1", FakeSource(), ImportOptions(**options))
        return importer.run()

    def value(self, code, target, key):
        type_id = next(row["id"] for (server, type_code), row in self.repo.entity_types.items()
                       if server == 1 and type_code == code)
        entity_id = self.repo.find_entity(type_id, target)
        stat_id = next(row["id"] for (type_key, stat_key), row in self.repo.stat_defs.items()
                       if row.get("entity_type_id") == type_id and stat_key == key)
        stored = self.repo.stat_values.get((entity_id, stat_id)) or {}
        return next((stored[column] for column in ("value_int", "value_real") if stored.get(column) is not None),
                    None)

    async def test_players_weapons_maps_and_the_server_come_over(self):
        report = self.run_import()
        self.assertEqual(report.players_created, 2)
        self.assertEqual(report.bots_or_invalid, 1)
        self.assertEqual(report.merged, 1)               # Alice's two HLstats rows are one account

        self.assertEqual(self.value("player", ALICE, "kills"), 15)
        self.assertEqual(self.value("player", ALICE, "skill"), 1100)
        self.assertEqual(self.value("player", ALICE, "playtime"), 3600)
        self.assertEqual(self.value("player", ALICE, "kills_ak47"), 7)
        self.assertEqual(self.value("player", ALICE, "action_planted_the_bomb"), 2)
        self.assertEqual(self.value("player", ALICE, "head_hits"), 5)
        self.assertEqual(self.value("player", ALICE, "connections"), 4)
        self.assertIn("player.kills_laser", report.unmapped)       # no such stat in the pack: reported

        self.assertEqual(self.value("weapon", "ak47", "kills"), 500)
        self.assertEqual(self.value("map", "de_dust2", "kills"), 900)
        self.assertEqual(self.value("server", "test1", "ct_wins"), 20)

        alice = self.repo.players[self.repo.find_entity(self.type_id("player"), ALICE)]
        self.assertEqual(alice["current_name"], "Alice")            # the most recent of the two rows
        self.assertEqual(alice["first_joined"], datetime(2017, 7, 14, 2, 40))    # the earlier createdate
        self.assertTrue(self.repo.players[self.repo.find_entity(self.type_id("player"), BOB)]["hide_rank"])

    def type_id(self, code):
        return next(row["id"] for (server, type_code), row in self.repo.entity_types.items()
                    if server == 1 and type_code == code)

    async def test_existing_players_are_skipped_added_to_or_replaced(self):
        self.run_import()
        report = self.run_import()                            # skip: nothing changes
        self.assertEqual(report.players_skipped, 2)
        self.assertEqual(self.value("player", ALICE, "kills"), 15)

        self.run_import(existing="add")
        self.assertEqual(self.value("player", ALICE, "kills"), 30)
        self.assertEqual(self.value("player", ALICE, "skill"), 1200)    # 1100 + what HLstats gained over 1000

        self.run_import(existing="replace")
        self.assertEqual(self.value("player", ALICE, "kills"), 15)

    async def test_a_dry_run_writes_nothing(self):
        report = self.run_import(dry_run=True)
        self.assertEqual(report.players_created, 2)
        self.assertIsNone(self.repo.find_entity(self.type_id("player"), ALICE))
