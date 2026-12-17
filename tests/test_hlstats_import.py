"""
Importing an HLstats database: pulsestats/importers/hlstats.py, the panel's api/web/routes/hlstats.py and
tools/import_hlstats.py.

The HLstats side is a fake source with the rows its queries answer (or a fake database answering
information_schema, for the schema detection); the PulseStats side is a server running games/css_default.json,
whose stat keys are HLstats' CS:S ones.
"""
import asyncio
import threading
import unittest
from datetime import datetime

from pulsestats.api.web.routes import hlstats as hlstats_routes
from pulsestats.importers.hlstats import HLstatsImporter, HLstatsSource, ImportOptions, list_servers, steam64
from tests.test_integration import IntegrationBase
from tests.test_web_api import WebBase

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
        }
        self.game = "css"

    def server_totals(self):
        return {"kills": 1000, "rounds": 50, "suicides": 3, "headshots": 300, "bombs_planted": 7, "ct_wins": 20,
                "ts_wins": 30, "map_changes": 9}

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

    async def test_only_a_chosen_or_banned_hideranking_hides_the_rank(self):
        """
        HLstatsX:CE's hideranking: 1 hidden (the player's hlx_hideranking, or an admin), 2 banned, 3 inactive - set by
        hlstats-awards.pl once a player's activity runs out, cleared by their next event. An inactive player who
        comes back to the PulseStats server is not hiding (PulseStats leaves the inactive out of its rankings itself).
        """
        carol, dave, erin = "76561197960265768", "76561197960265788", "76561197960265808"     # [U:1:40] [U:1:60] [U:1:80]
        source = FakeSource()
        source.rows["players"] = [player(1, "Alice", hideranking=3), player(3, "Bob", hideranking=1),
                                  player(5, "Carol", hideranking=2), player(6, "Dave", hideranking=0),
                                  player(7, "Erin", hideranking=3), player(8, "Erin old", hideranking=1)]
        source.rows["unique_ids"] = [{"playerId": 1, "uniqueId": "1:2"}, {"playerId": 3, "uniqueId": "[U:1:20]"},
                                     {"playerId": 5, "uniqueId": "[U:1:40]"}, {"playerId": 6, "uniqueId": "[U:1:60]"},
                                     {"playerId": 7, "uniqueId": "[U:1:80]"}, {"playerId": 8, "uniqueId": "0:40"}]
        HLstatsImporter(self.repo, 1, "test1", source, ImportOptions()).run()

        def hidden(steam):
            return bool(self.repo.players[self.repo.find_entity(self.type_id("player"), steam)]["hide_rank"])

        self.assertFalse(hidden(ALICE))         # 3: inactive in HLstatsX, not hidden
        self.assertTrue(hidden(BOB))            # 1: hidden
        self.assertTrue(hidden(carol))          # 2: banned
        self.assertFalse(hidden(dave))
        self.assertTrue(hidden(erin))           # one account, an inactive row and a hidden one: hidden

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


# ---- every kind of HLstats: the queries only name the columns this database has --------------------------
OLD_HLSTATS = {          # an HLstats 1.x: no last_event / connection_time / flag / headshots, no Maps_Counts
    "hlstats_Players": ["playerId", "lastName", "kills", "deaths", "suicides", "skill", "game", "hideranking"],
    "hlstats_PlayerUniqueIds": ["playerId", "uniqueId", "game"],
    "hlstats_Servers": ["serverId", "address", "port", "name", "game"],
    "hlstats_Games": ["code", "name"],
    "hlstats_Weapons": ["weaponId", "game", "code", "name", "modifier"],
    "hlstats_Events_Frags": ["id", "eventTime", "serverId", "map", "killerId", "victimId", "weapon"],
    "hlstats_Events_Connects": ["id", "eventTime", "serverId", "map", "playerId", "ipAddress"],
}


class FakeDatabase:
    """Answers information_schema from a table -> columns dict; records every other query."""

    def __init__(self, tables, lower=False):
        self.tables = tables
        self.lower = lower
        self.queries = []

    def fetch_all(self, sql, params=()):
        if "information_schema" in sql:
            return [{"t": table.lower() if self.lower else table, "c": column}
                    for table, columns in self.tables.items() for column in columns]
        self.queries.append(sql)
        if "FROM `hlstats_servers`" in sql.lower().replace("`", "`") or " s left join" in sql.lower():
            return [{"serverId": 3, "name": "My CS:S", "address": "203.0.113.10", "port": 27015,
                     "publicaddress": "", "game": "css", "kills": 0, "players": 0, "game_name": "CS:S",
                     "realgame": ""}]
        return []

    def fetch_one(self, sql, params=()):
        self.queries.append(sql)
        if "serverId, game FROM" in sql:
            return {"serverId": 3, "game": "css"}
        return None


class HLstatsSchemaTests(unittest.TestCase):
    def test_an_old_hlstats_is_read_with_the_columns_it_has(self):
        db = FakeDatabase(OLD_HLSTATS)
        source = HLstatsSource(db, 3)
        self.assertEqual(source.game, "css")
        self.assertEqual(source.schema.version(), "HLstats 1.x")
        source.players()
        players = next(query for query in db.queries if "FROM `hlstats_Players`" in query)
        self.assertIn("0 AS `last_event`", players)            # missing: its default, not the column
        self.assertIn("'' AS `flag`", players)
        self.assertIn("`kills` AS `kills`", players)
        source.maps()                                          # no Maps_Counts: counted from the frags
        self.assertTrue(any("FROM `hlstats_Events_Frags`" in query and "GROUP BY map" in query
                            for query in db.queries))
        self.assertEqual(source.hitgroups(), [])               # no Statsme2 table: nothing, no error

    def test_lower_case_table_names_are_found(self):
        db = FakeDatabase(OLD_HLSTATS, lower=True)
        source = HLstatsSource(db, 3)
        self.assertEqual(source.schema.t("Players"), "`hlstats_players`")

    def test_a_database_that_is_no_hlstats_is_refused(self):
        with self.assertRaises(ValueError):
            HLstatsSource(FakeDatabase({"other_Table": ["id"]}), 3)

    def test_the_servers_are_listed_with_their_game(self):
        found = list_servers(FakeDatabase(OLD_HLSTATS))
        self.assertEqual(found["servers"][0]["id"], 3)
        self.assertEqual(found["servers"][0]["game_servers"], 1)


# ---- the panel ---------------------------------------------------------------------------------------------
class FakeSchema:
    def version(self):
        return "HLstatsX:CE 1.7.0"


class HLstatsWebTests(WebBase):
    CONNECTION = {"host": "127.0.0.1", "user": "hlstats", "password": "x", "database": "hlstats"}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        originals = (hlstats_routes.connect, hlstats_routes.HLstatsSource, hlstats_routes._servers)
        hlstats_routes.connect = lambda connection: object()

        def source(db, server_id, prefix, scope):
            fake = FakeSource()
            fake.schema = FakeSchema()
            return fake

        hlstats_routes.HLstatsSource = source
        hlstats_routes._servers = lambda connection: {"version": "HLstatsX:CE 1.7.0", "servers": [
            {"id": 3, "name": "My CS:S", "address": "203.0.113.10", "port": 27015, "game": "css"}]}

        def restore():
            hlstats_routes.connect, hlstats_routes.HLstatsSource, hlstats_routes._servers = originals
            hlstats_routes.JOBS.clear()

        self.addCleanup(restore)

    async def wait(self, job_id):
        for _ in range(200):
            job = (await self.web.get(f"/api/hlstats/imports/{job_id}")).json()
            if job["status"] != "running":
                return job
            await asyncio.sleep(0.02)
        self.fail("the import did not finish")

    async def test_list_then_import_into_a_running_server(self):
        weapon = await self.server.entity_manager.get_or_create_entity("weapon", "ak47")   # in the daemon's memory
        admin = await self.as_admin()
        listed = await admin.post("/api/hlstats/servers", self.CONNECTION)
        self.assertEqual(listed.status, 200, listed.text)
        self.assertEqual(listed.json()["servers"][0]["id"], 3)
        self.assertIn("test1", [target["short_name"] for target in listed.json()["targets"]])

        started = await admin.post("/api/hlstats/imports", {**self.CONNECTION, "hlstats_server_id": 3,
                                                            "server": "test1"})
        self.assertEqual(started.status, 202, started.text)
        job = await self.wait(started.json()["id"])
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(job["report"]["players_created"], 2)

        # the weapon is in the daemon's memory: it got the value there, for the next flush to write
        self.assertEqual(weapon.get_stat_value("kills"), 500)
        self.assertIn("kills", weapon.dirty_stats)
        self.assertEqual(self.stat("server", "test1", "ct_wins"), 20)
        # a player nobody loaded went straight to the database
        player_type = self.server.entity_manager.player_entity_type
        self.assertIsNotNone(self.repo.find_entity(player_type.id, ALICE))
        self.assertIsNone(player_type.get_entity_by_targetname(ALICE))

    async def test_a_dry_run_from_the_panel_writes_nothing(self):
        admin = await self.as_admin()
        started = await admin.post("/api/hlstats/imports", {**self.CONNECTION, "hlstats_server_id": 3,
                                                            "server": "test1", "dry_run": True})
        job = await self.wait(started.json()["id"])
        self.assertEqual(job["status"], "done", job)
        player_type = self.server.entity_manager.player_entity_type
        self.assertIsNone(self.repo.find_entity(player_type.id, ALICE))

    async def test_a_connection_error_says_nothing_of_the_network(self):
        """'Connection refused' against a timeout would map the daemon's network: the page gets one message."""
        def refused(connection):
            raise OSError("2003: Can't connect to MySQL server on '10.1.2.3:3306' (111 Connection refused)")

        hlstats_routes._servers = refused
        admin = await self.as_admin()
        with self.assertLogs("pulsestats.hlstats", "WARNING") as logged:
            response = await admin.post("/api/hlstats/servers", self.CONNECTION)
        self.assertEqual(response.status, 400, response.text)
        self.assertEqual(response.json()["detail"], hlstats_routes.CONNECT_FAILED)
        self.assertNotIn("refused", response.text)
        self.assertIn("Connection refused", "\n".join(logged.output))           # the operator still has it

    async def test_an_import_that_cannot_connect_says_nothing_of_the_network_either(self):
        def refused(connection):
            raise OSError("2003: Can't connect to MySQL server on '10.1.2.3:3306' (110 Connection timed out)")

        hlstats_routes.connect = refused
        admin = await self.as_admin()
        with self.assertLogs("pulsestats.hlstats", "WARNING"):
            started = await admin.post("/api/hlstats/imports", {**self.CONNECTION, "hlstats_server_id": 3,
                                                                "server": "test1"})
            job = await self.wait(started.json()["id"])
        self.assertEqual(job["status"], "failed", job)
        self.assertEqual(job["error"], hlstats_routes.CONNECT_FAILED)
        self.assertNotIn("timed out", " ".join(job["log"]))

    async def test_the_hlstats_work_runs_on_its_own_threads(self):
        """Not the event loop's default executor, which the daemon's flushes and entity loads use."""
        seen = []

        def listing(connection):
            seen.append(threading.current_thread().name)
            return {"version": "HLstatsX:CE 1.7.0", "servers": []}

        hlstats_routes._servers = listing
        admin = await self.as_admin()
        self.assertEqual((await admin.post("/api/hlstats/servers", self.CONNECTION)).status, 200)
        self.assertTrue(seen and seen[0].startswith("hlstats"), seen)

    async def test_it_needs_an_admin(self):
        response = await self.web.post("/api/hlstats/servers", self.CONNECTION)
        self.assertIn(response.status, (401, 403))
