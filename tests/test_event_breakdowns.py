"""
A boss's players (#776): the breakdown a type keeps by event (EntityType.breakdown_events).

css_ze's boss type says `{"breakdown": {"events": true}}`: every change an event a boss takes part in makes to a
player's stats that add up is added to that player's totals against that boss, at the next flush. Two bosses fought
at once stay apart, a boss's page ranks its players (its links and its Players tab), and a player's profile has a
Bosses section. Nothing else changes: a map's breakdown is still its periods'.
"""
from __future__ import annotations

import unittest

from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from pulsestats.entity import links
from pulsestats.entity.EntityType import EntityType
from pulsestats.utils.common import utcnow
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer
from tests.test_web_api import ADMIN_PASSWORD

ALICE, BOB, CARL = "76561198000000001", "76561198000000002", "76561198000000003"


class EventBreakdownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler, self.repo = await start_pack_server(load_pack("css_ze.json"))
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.client.close)
        for userid, (steam, name) in enumerate(((ALICE, "Alice"), (BOB, "Bob"), (CARL, "Carl")), start=11):
            self.assertTrue((await self.client.connect_player(steam, name, userid=userid))["success"])
        self.seq = 0
        await self.push("map_start", map="ze_test")
        await self.push("player_team", player=ALICE, team="zombies", oldteam="none")
        await self.push("player_team", player=BOB, team="humans", oldteam="none")
        await self.push("player_team", player=CARL, team="humans", oldteam="none")
        await self.push("round_start", map="ze_test")

    async def push(self, name, **data):
        self.seq += 1
        reply = await self.client.push_events({"name": name, "seq": self.seq, "data": data})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["errors"], [], name)

    async def fight(self, boss, damage, start=True, dead=True):
        """A fight Bob tops: `damage` is {player: damage}, and the boss dies unless `dead` is False."""
        fight = {"boss": boss, "map": "ze_test", "humans_count": 2, "zombies_count": 1}
        if start:
            await self.push("boss_start", **fight, max_health=5000)
        for player, amount in damage.items():
            await self.push("boss_damage", attacker=player, boss=boss, map="ze_test", team="humans",
                            damage=amount, hits=amount // 100)
        if dead:
            await self.push("boss_dead", **fight, team="humans")
            for rank, player in enumerate(sorted(damage, key=lambda one: -damage[one]), start=1):
                await self.push("boss_fight_end", attacker=player, **fight, rank=rank, hits=damage[player] // 100)

    def ids(self, code, target):
        return self.server.entity_manager.get_entity_type(code=code).get_entity_by_targetname(target).id

    def against(self, boss, player):
        """{stat key: total} of one player against one boss, as the readers give it."""
        boss_type = self.server.entity_manager.get_entity_type(code="boss")
        player_type = self.server.entity_manager.player_entity_type
        keys = {definition.id: key for key, definition in player_type.stats.items()}
        rows = self.repo.breakdown_stats(1, None, boss_type.id, [self.ids("player", player)],
                                         scope_entity_id=self.ids("boss", boss))
        return {keys[row["stat_id"]]: row["value"] for row in rows}

    async def test_a_fight_is_added_to_its_players_totals_against_the_boss(self):
        skill_before = self.server.entity_manager.player_entity_type.get_entity_by_targetname(BOB).get_stat_value("skill")
        await self.fight("lasermachine", {BOB: 3000, CARL: 500})
        await self.server.flush()
        bob = self.against("lasermachine", BOB)
        self.assertEqual((bob["boss_damage"], bob["boss_hits"]), (3000, 30))
        self.assertEqual((bob["bosses_fights_count"], bob["boss_top_hits"], bob["bosses_beaten"]), (1, 1, 1))
        # every point the fight gave: the kill the humans' loop rewards and the top hitter's
        skill_now = self.server.entity_manager.player_entity_type.get_entity_by_targetname(BOB).get_stat_value("skill")
        self.assertEqual(bob["skill"], skill_now - skill_before)
        carl = self.against("lasermachine", CARL)
        self.assertEqual((carl["boss_damage"], carl["boss_top_hits"] if "boss_top_hits" in carl else 0), (500, 0))
        self.assertEqual(carl["bosses_beaten"], 1)
        self.assertNotIn("damage_total", bob)                     # the zombie half is no event of a boss
        # a player is one of its players from the first thing they did against it
        presence = self.repo.breakdown_presence(1, None, self.server.entity_manager.get_entity_type(code="boss").id,
                                                utcnow(), scope_entity_id=self.ids("boss", "lasermachine"))
        self.assertEqual({row["player_id"] for row in presence}, {self.ids("player", BOB), self.ids("player", CARL)})
        self.assertEqual({(row["periods"], row["seconds"]) for row in presence}, {(0, 0)})

    async def test_two_bosses_fought_at_once_stay_apart(self):
        await self.push("boss_start", boss="left", map="ze_test", humans_count=2, zombies_count=1, max_health=10)
        await self.push("boss_start", boss="right", map="ze_test", humans_count=2, zombies_count=1, max_health=10)
        await self.fight("left", {BOB: 100}, start=False, dead=False)
        await self.fight("right", {BOB: 700, CARL: 200}, start=False, dead=False)
        await self.fight("left", {BOB: 50}, start=False, dead=False)
        await self.server.flush()
        self.assertEqual(self.against("left", BOB), {"boss_damage": 150, "boss_hits": 1})
        self.assertEqual(self.against("right", BOB), {"boss_damage": 700, "boss_hits": 7})
        self.assertEqual(self.against("left", CARL), {})
        self.assertEqual(self.against("right", CARL)["boss_damage"], 200)

    async def test_a_failed_flush_keeps_them_for_the_next_one(self):
        await self.fight("lasermachine", {BOB: 1000}, dead=False)
        write = self.repo.write_batch
        def fail(batch):
            raise RuntimeError("the database is down")
        self.repo.write_batch = fail
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = write
        await self.fight("lasermachine", {BOB: 500}, start=False, dead=False)
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB)["boss_damage"], 1500)

    async def lose_the_answer(self, stored):
        """A flush that fails: after the database committed it when `stored`, before otherwise."""
        write = self.repo.write_batch

        def fail(batch):
            if stored:
                write(batch)
            raise RuntimeError("Lost connection to MySQL server during query")
        self.repo.write_batch = fail
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = write

    async def test_a_flush_stored_without_an_answer_is_not_added_twice(self):
        await self.fight("lasermachine", {BOB: 1000}, dead=False)
        await self.lose_the_answer(stored=True)
        await self.fight("lasermachine", {BOB: 500}, start=False, dead=False)
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB)["boss_damage"], 1500)
        self.assertEqual(self.server.flushed_seq, self.seq)

    async def test_a_reset_drops_what_a_failed_flush_still_holds(self):
        await self.fight("lasermachine", {BOB: 1000}, dead=False)
        await self.lose_the_answer(stored=False)
        self.server.forget_event_breakdowns({self.ids("player", BOB)}, as_scope=False)
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB), {})

    async def test_nothing_is_lost_while_the_database_cannot_be_asked(self):
        await self.fight("lasermachine", {BOB: 1000}, dead=False)
        await self.lose_the_answer(stored=False)
        ask = self.repo.stored_seq

        def down(server_id):
            raise RuntimeError("the database is down")
        self.repo.stored_seq = down
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.stored_seq = ask
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB)["boss_damage"], 1000)

    async def test_a_reset_or_a_delete_drops_what_is_not_written_yet(self):
        await self.fight("lasermachine", {BOB: 1000}, dead=False)
        self.server.forget_event_breakdowns({self.ids("player", BOB)}, as_scope=False)
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB), {})
        await self.fight("lasermachine", {BOB: 1000}, start=False, dead=False)
        self.server.forget_event_breakdowns({self.ids("boss", "lasermachine")})
        await self.server.flush()
        self.assertEqual(self.against("lasermachine", BOB), {})

    async def test_nothing_is_kept_by_a_type_without_one(self):
        """The map keeps its breakdown by period: a boss event's changes are not added to the map by event."""
        await self.fight("lasermachine", {BOB: 3000})
        await self.server.flush()
        map_id = self.ids("map", "ze_test")
        self.assertFalse([key for key in self.repo.breakdown_stat_rows if key[0] == map_id])

    async def test_a_boss_page_ranks_its_players(self):
        await self.fight("lasermachine", {BOB: 3000, CARL: 500})
        await self.server.flush()
        em = self.server.entity_manager
        boss_type = em.get_entity_type(code="boss")
        self.assertTrue(boss_type.keeps_breakdown and boss_type.breakdown_period is None)
        resolved = links.resolve(boss_type, "lasermachine", "lasermachine", {}, em)
        self.assertEqual([link.stat_key for link in resolved],
                         ["boss_damage", "bosses_fights_count", "bosses_beaten", "boss_top_hits", "boss_deaths",
                          "skill"])
        # no periods to count: a ranking by times played is no ranking of a boss
        spec = links.parse_link({"source": "breakdown", "stat_key": "periods"}, "x")
        self.assertEqual(links._expand(spec, False, boss_type, "lasermachine", "lasermachine", em), [])

        self.repo.settings.update(Config.flat_defaults())
        app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        app.state.context = WebContext(self.handler, MemoryWebRepository(self.repo))
        web = WebClient(app)
        await web.startup()
        self.addAsyncCleanup(web.shutdown)

        page = (await web.get("/api/servers/test1/entities/boss/lasermachine")).json()
        self.assertEqual(page["breakdown"], {"period": None, "events": True})
        # its Players tab: no times played, so the page's first ask falls back to the points gained against it
        response = await web.get("/api/servers/test1/entities/boss/lasermachine/players")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["sort"], "skill")
        self.assertNotIn("periods", {column["stat_key"] for column in payload["columns"]})
        response = await web.get("/api/servers/test1/entities/boss/lasermachine/players", sort="boss_damage")
        self.assertEqual([(row["target_name"], row["value"]) for row in response.json()["items"]],
                         [(BOB, 3000), (CARL, 500)])
        blocks = (await web.get("/api/servers/test1/entities/boss/lasermachine/links")).json()
        first = blocks["items"][0]
        self.assertEqual((first["display_name"], [row["target_name"] for row in first["items"]]),
                         ("Most damage to it", [BOB, CARL]))

        # a player's profile: a Bosses section, a row per boss they took on
        profile = (await web.get(f"/api/servers/test1/players/{BOB}")).json()
        self.assertIn({"entity_type": "boss", "display_name": "Bosses", "period": None, "events": True},
                      profile["breakdowns"])
        table = (await web.get(f"/api/servers/test1/players/{BOB}/breakdowns/boss")).json()
        self.assertEqual([row["target_name"] for row in table["items"]], ["lasermachine"])
        self.assertEqual(table["items"][0]["values"]["boss_damage"], 3000)
        self.assertNotIn("periods", {column["stat_key"] for column in table["columns"]})


class SqlTests(unittest.TestCase):
    def test_a_breakdown_kept_by_event_reads_its_totals_alone(self):
        """No period kind: the readers leave out the open periods' half, and every placeholder has its value."""
        from pulsestats.core.Repository import Repository
        repository = Repository.__new__(Repository)
        for kind in ("map", None):
            for sql, params in (repository._breakdown_presence_sql(1, kind, 2, utcnow(), [5, 6], 7),
                                repository._breakdown_stats_sql(1, kind, 2, [5], None, 9)):
                with self.subTest(kind=kind, sql=sql[:40]):
                    self.assertEqual(sql.count("%s"), len(params))
                    self.assertEqual("pulsestats_periods" in sql, kind is not None)


class DataTests(unittest.TestCase):
    def test_the_shape_is_checked(self):
        EntityType.check_data({"breakdown": {"events": True}})
        for bad in ({"breakdown": {"events": False}}, {"breakdown": {"events": 1}},
                    {"breakdown": {"events": True, "period": "map"}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                EntityType.check_data(bad)
