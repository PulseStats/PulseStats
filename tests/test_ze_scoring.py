"""
What css_ze_scoring pays for a boss and for a round won: who gets it, how much, and what each css_zescape.* setting changes.

The fights are sent the way BossHP sends them: boss_dead / boss_win with how the fight ended, one boss_fight_end per
hitter with their share. An older BossHP sends none of those fields, and its hitters are all paid the same.
"""
from __future__ import annotations

import time
import unittest

from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer
from tests.test_pack_scenarios import plain

ALICE, BOB, CARL, DAVE = (f"7656119800000000{n}" for n in range(1, 5))
DAY = 86400


class ScoringTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, **config):
        """A ZE server: Alice is the zombie, Bob, Carl and Dave the humans. 4 players fill it."""
        config = {"css_zescape.map_full_server": 4, **{f"css_zescape.{key}": value for key, value in config.items()}}
        self.handler, self.repo = await start_pack_server(load_pack("css_ze_scoring.json"), config=config)
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.entities = self.server.entity_manager
        self.client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.client.close)
        self.seq = 0
        self.said: list[str] = []
        for userid, (steam, name) in enumerate(((ALICE, "Alice"), (BOB, "Bob"), (CARL, "Carl"), (DAVE, "Dave")), 11):
            self.assertTrue((await self.client.connect_player(steam, name, userid=userid))["success"])
        await self.push("map_start", map="ze_test")
        for steam in (ALICE, BOB, CARL, DAVE):
            await self.push("player_team", player=steam, team="zombies" if steam == ALICE else "humans", oldteam="none")

    async def push(self, name, **data):
        self.seq += 1
        reply = await self.client.push_events({"name": name, "seq": self.seq, "data": data})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["errors"], [], name)
        self.said += [note["message"] for report in reply["data"].get("reports") or []
                      for note in report.get("notifications") or []]

    async def told(self, text):
        """How many chat messages so far contain `text`, their color tags left out."""
        await self.server.flush()
        lines = self.said + [note["message"] for notify in self.client.notified for note in notify.get("notifications") or []]
        return sum(text in plain(line) for line in lines)

    def entity(self, code, name):
        return self.entities.get_entity_type(code=code).get_entity_by_targetname(name)

    def stat(self, code, name, key):
        return self.entities.get_entity_stat(code, name, key)

    def points(self):
        """What Bob, Carl and Dave have above the 1000 points everybody starts with."""
        return tuple(self.stat("player", steam, "skill") - 1000 for steam in (BOB, CARL, DAVE))

    async def fight(self, dealt, boss="ze_test_Bahamut", humans=3, health=5000, left=0, hits=600, won=True, old=False):
        """One fight. `dealt` is {player: damage}; `left` the health it ends with; `old` an older BossHP."""
        base = {"boss": boss, "map": "ze_test", "humans_count": humans, "zombies_count": 1}
        total = sum(dealt.values())
        end = {} if old else {"kind": "breakable", "unit": "damage", "max_health": health, "health_left": left,
                              "dealt": total, "total_hits": hits, "hitters": len(dealt), "duration": 60}
        await self.push("boss_start", **base, max_health=health, **({} if old else {"kind": "breakable", "unit": "damage"}))
        if not won:
            await self.push("boss_win", **base, **end, team="zombies")
            return
        await self.push("boss_dead", **base, **end, team="humans")
        for rank, player in enumerate(sorted(dealt, key=lambda one: -dealt[one]), start=1):
            share = {} if old else {"share": dealt[player] / total}
            await self.push("boss_fight_end", attacker=player, **base, **end, **share, rank=rank, hits=dealt[player])

    # ---- the bosses ----------------------------------------------------------------------------------
    async def test_only_the_players_who_helped_are_paid(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000})
        # a new boss is x1. Bob did 1.5 times the average: 8 x 1.5 + 5 as the top hitter. Carl half of it: 8 x 0.5
        self.assertEqual(self.points(), (17, 4, 0))
        self.assertEqual([self.stat("player", one, "bosses_beaten") for one in (BOB, CARL, DAVE)], [1, 1, 0])

    async def test_a_stray_bullet_is_no_help(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 3000, DAVE: 20})
        self.assertEqual(self.points()[2], 0)
        self.assertEqual(self.stat("player", DAVE, "bosses_beaten"), 0)
        self.assertEqual(self.stat("player", DAVE, "bosses_fights_count"), 1)      # they were in the fight

    async def test_one_hit_is_enough_when_the_server_says_so(self):
        await self.start(boss_helper_min_percent=0)
        await self.fight({BOB: 3000, CARL: 3000, DAVE: 20})
        self.assertEqual(self.points()[2], 4)

    async def test_the_same_points_for_every_helper(self):
        await self.start(boss_split="flat")
        await self.fight({BOB: 3000, CARL: 1000})
        self.assertEqual(self.points(), (13, 8, 0))

    async def test_the_whole_team_when_the_server_says_so(self):
        await self.start(boss_reward_who="team", boss_split="flat")
        await self.fight({BOB: 3000, CARL: 1000})
        self.assertEqual(self.points(), (5 + 3 + 5, 5 + 3, 5))
        self.assertEqual([self.stat("player", one, "bosses_beaten") for one in (BOB, CARL, DAVE)], [1, 1, 1])

    async def test_a_boss_the_map_removed_pays_nobody(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000}, left=4000)                      # 80% of its health left
        self.assertEqual(self.points(), (0, 0, 0))
        self.assertEqual(self.entity("boss", "ze_test_Bahamut").get_info_value("last_health_left"), 80.0)
        self.assertEqual(self.stat("player", BOB, "bosses_beaten"), 0)

    async def test_an_older_bosshp_pays_every_hitter_the_same(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000}, old=True)
        self.assertEqual(self.points(), (13, 8, 0))

    async def test_a_boss_that_wins_pays_more(self):
        await self.start(boss_split="flat", boss_difficulty="record")
        for _ in range(4):
            await self.fight({BOB: 100}, won=False, left=2000)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.stat("boss", "ze_test_Bahamut", "worth"), 1.5)       # 2 x (4 + 2) / (4 + 4)
        self.assertEqual(self.points()[1], 12)
        self.assertEqual(await self.told("wiped the humans (3 of them) with 40% health left"), 4)

    async def test_a_boss_with_more_health_pays_more_whatever_its_health_is_counted_in(self):
        await self.start(boss_split="flat", boss_difficulty="health")
        for _ in range(20):
            await self.fight({BOB: 100}, boss="ze_test_Small", hits=30)
            await self.fight({BOB: 100}, boss="ze_test_Big", hits=600, health=30)  # a counter: few points, many hits
        small, big = (self.stat("boss", name, "worth") for name in ("ze_test_Small", "ze_test_Big"))
        self.assertLess(small, 0.6)
        self.assertGreater(big, 1.5)
        self.assertEqual(self.stat("boss", "ze_test_Big", "hits_per_human"), 200)

    async def test_a_multiplier_typed_on_the_boss_wins(self):
        await self.start(boss_split="flat")
        await self.fight({BOB: 100, CARL: 100}, won=False)
        self.entity("boss", "ze_test_Bahamut").set_info_value("multiplier", 0.0)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.points(), (0, 0, 0))
        self.entity("boss", "ze_test_Bahamut").set_info_value("multiplier", 3.0)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.points()[1], 24)

    # ---- the maps ------------------------------------------------------------------------------------
    async def win(self, winner="humans", alive=(BOB,), duration=300):
        for steam in (ALICE, BOB, CARL, DAVE):
            await self.client.request({"method": "push", "push": {
                "type": "player", "action": "alive", "player": {"unique_id": steam, "alive": steam in alive}}})
        await self.push("round_end", winner=winner, map="ze_test", duration=duration)

    async def test_the_humans_who_escaped_are_paid(self):
        await self.start()
        await self.win(alive=(BOB, CARL))
        self.assertEqual(self.points(), (10, 10, 0))
        self.assertEqual(self.stat("player", ALICE, "skill"), 1000)
        await self.win(winner="zombies", alive=(ALICE,))
        await self.win(duration=30)                                               # shorter than MinRoundSeconds
        self.assertEqual(self.points(), (10, 10, 0))
        self.assertEqual((self.stat("map", "ze_test", "human_wins"), self.stat("map", "ze_test", "zombie_wins")), (1, 1))

    async def test_every_human_or_nobody_when_the_server_says_so(self):
        await self.start(map_win_who="team", map_win_points=20)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points(), (20, 20, 20))
        self.server.config.set_override("css_zescape.map_win_points", 0)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points(), (20, 20, 20))

    async def test_a_quiet_server_pays_less(self):
        await self.start(map_full_server=8)
        await self.win()
        self.assertEqual(self.points(), (5, 0, 0))

    async def test_a_map_the_humans_lose_pays_more_from_its_next_start(self):
        await self.start(map_popularity="off")
        for _ in range(4):
            await self.win(winner="zombies", alive=(ALICE,))
        self.assertEqual(self.stat("map", "ze_test", "worth"), 1)                 # kept until the map ends
        await self.push("map_start", map="ze_test")
        self.assertEqual(self.stat("map", "ze_test", "worth"), 1.5)
        self.entity("map", "ze_test").set_info_value("difficulty", 0.7)
        await self.push("map_start", map="ze_test")
        self.assertEqual(self.stat("map", "ze_test", "worth"), 0.7)

    async def maps(self, count, **stats):
        """`count` other maps, map 1 with the most of every stat of `stats`."""
        for n in range(1, count + 1):
            entity = await self.entities.get_or_create_entity("map", f"ze_other_{n}")
            for key, value in stats.items():
                entity.set_stat_value(key, value(n))

    async def test_the_friends_curve_is_a_setting(self):
        """The most played map pays 10%, the next 11%... and 100% from the 91st on."""
        await self.start(map_popularity="all_time", map_popularity_floor=10, map_popularity_ranks=91, map_difficulty="off")
        await self.maps(120, played=lambda n: 1000 - n)
        for played, rank, worth in ((5000, 1, 0.1), (998.5, 2, 0.11), (989.5, 11, 0.2), (1, 121, 1)):
            self.entity("map", "ze_test").set_stat_value("played", played)
            await self.push("map_start", map="ze_test")
            with self.subTest(rank=rank):
                self.assertEqual(self.stat("map", "ze_test", "popularity_rank"), rank)
                self.assertEqual(self.stat("map", "ze_test", "worth"), worth)

    async def test_a_map_nobody_plays_any_more_is_not_popular(self):
        await self.start(map_difficulty="off")
        now = int(time.time())
        # ten times the hours, but half a year ago: 6 half-lives leave less than a tenth of them
        await self.maps(20, popularity=lambda n: 100.0, popularity_at=lambda n: now - 180 * DAY)
        self.entity("map", "ze_test").set_stat_value("popularity", 10.0)
        self.entity("map", "ze_test").set_stat_value("popularity_at", now)
        await self.push("map_start", map="ze_test")
        self.assertEqual((self.stat("map", "ze_test", "popularity_rank"), self.stat("map", "ze_test", "worth")), (1, 0.4))

    async def test_popularity_waits_for_enough_maps(self):
        await self.start(map_difficulty="off")
        await self.win()
        await self.push("map_start", map="ze_test")
        self.assertEqual((self.stat("map", "ze_test", "popularity_rank"), self.stat("map", "ze_test", "worth")), (1, 1))

    async def test_a_round_adds_its_length_and_its_players_to_the_popularity(self):
        await self.start(map_full_server=8)
        await self.win(duration=1800)                                             # half an hour, half full
        self.assertAlmostEqual(self.stat("map", "ze_test", "popularity"), 0.25, places=3)

    async def test_what_a_win_pays_is_told_when_the_map_starts(self):
        await self.start()
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on ze_test pays x1"), 1)
        self.entity("map", "ze_test").set_stat_value("last_played", int(time.time()) - 600)
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on"), 1)


    async def test_mapchooser_extended_fills_the_maps_page_and_its_tier_pays(self):
        """What pulsestats_mce sends: the tiers, then the maps with every info."""
        await self.start(map_popularity="off")
        for push in (
            {"entity_type": "map_tier", "entities": [{"target_name": "3", "display_name": "Extreme"}]},
            {"entity_type": "map", "entities": [{"target_name": "ze_test", "display_name": "Test", "infos": {
                "description": "A test", "tier": "3", "min_players": 30, "max_players": 0,
                "nominate_hours": "22:00 - 09:30", "nominate_only": "VIP", "max_extends": 3, "extend_minutes": 15,
                "cooldown_maps": 20, "available_at": 0}}]},
        ):
            reply = await self.client.request({"method": "push", "push": {"type": "entity", **push}})
            self.assertTrue(reply["success"], reply)
            self.assertEqual([one for one in reply["data"]["results"] if "error" in one], [])
        self.assertEqual(self.entity("map", "ze_test").display_name, "Test")
        self.assertEqual(self.entity("map", "ze_test").get_info_value("nominate_hours"), "22:00 - 09:30")

        await self.push("map_start", map="ze_test")
        self.assertEqual(self.stat("map", "ze_test", "worth"), 1)                 # nothing typed on the tier yet
        self.entity("map_tier", "3").set_info_value("difficulty", 2.0)
        await self.push("map_start", map="ze_test")
        self.assertEqual(self.stat("map", "ze_test", "worth"), 2)
        self.entity("map", "ze_test").set_info_value("difficulty", 1.2)           # the map's own goes first
        await self.push("map_start", map="ze_test")
        self.assertEqual(self.stat("map", "ze_test", "worth"), 1.2)


class HelperTests(unittest.IsolatedAsyncioTestCase):
    def test_decay_halves_every_half_life(self):
        self.assertEqual(Evaluator.evaluate("decay(80, 60, 30)"), 20)
        self.assertEqual(Evaluator.evaluate("decay(80, 60, 0)"), 80)              # no half-life: never
        self.assertEqual(Evaluator.evaluate("decay(80, -5, 30)"), 80)             # the clock went back
        self.assertEqual(Evaluator.evaluate("decay(80, 1764547200, 1)"), 0)       # "never touched" is no overflow
        with self.assertRaises(EvaluationError):
            Evaluator.evaluate("decay('80', 60, 30)")

    async def test_entity_rank(self):
        handler, _repo = await start_pack_server(load_pack("css_ze_scoring.json"))
        self.addAsyncCleanup(handler.shutdown)
        entities = handler.server_manager.get_server_by_id(1).entity_manager
        for name, played in (("a", 5), ("b", 9), ("c", 5), ("d", 0)):
            (await entities.get_or_create_entity("map", name)).set_stat_value("played", played)
        self.assertEqual([entities.entity_rank("map", name, "played") for name in "abcd"], [2, 1, 2, 0])
        self.assertEqual(entities.entity_rank("map", "nobody", "played"), 0)
        self.assertEqual(entities.ranked_count("map", "played"), 3)
        for wrong in (("map", "a", "no_such_stat"), ("nothing", "a", "played"), ("map", "a", "human_win_rate"),
                      ("player", ALICE, "skill")):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                entities.entity_rank(*wrong)


if __name__ == "__main__":
    unittest.main()
