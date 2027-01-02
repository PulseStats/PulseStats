"""
What css_ze pays for a boss and for a round won: who gets it, how much, and what each css_zescape.* setting changes.

The fights are sent the way BossHP sends them: boss_dead / boss_win with how the fight ended, one boss_fight_end per
hitter with their share. An older BossHP sends none of those fields, and its hitters are all paid the same.
"""
from __future__ import annotations

import time
import unittest

from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer
from tests.test_pack_scenarios import plain

ALICE, BOB, CARL, DAVE = (f"7656119800000000{n}" for n in range(1, 5))
DAY = 86400


class ZeServer(unittest.IsolatedAsyncioTestCase):
    async def start(self, pack="css_ze.json", **config):
        """A ZE server: Alice is the zombie, Bob, Carl and Dave the humans. Four players are a full server here."""
        # ...and a win pays the same however few escaped, but in the tests of the solo, duo and trio wins
        small = {f"{fixed}{size}_win_points": 0 for fixed in ("", "fixed_") for size in ("solo", "duo", "trio")}
        # ...and a map pays its popularity's part from the first time it is played, but in the test of the new maps
        # ...and the most played map pays 10%, whatever the pack ships
        config = {"crowd_full_players": 0, "new_map_plays": 0, "map_first_percent": 10, **small, **config}
        config = {f"css_zescape.{key}": value for key, value in config.items()} if pack == "css_ze.json" else {}
        self.handler, self.repo = await start_pack_server(load_pack(pack), config=config)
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

    async def describe(self, **descriptions):
        """What pulsestats_mce sends about these maps."""
        reply = await self.client.request({"method": "push", "push": {"type": "entity", "entity_type": "map", "entities": [
            {"target_name": name, "infos": {"description": text}} for name, text in descriptions.items()]}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual([one for one in reply["data"]["results"] if "error" in one], [])


class ScoringTests(ZeServer):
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
    async def test_every_human_gets_a_point_and_the_rest_goes_by_the_hits(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000})
        # 1 for every human, and 7 x their hits next to the top hitter's
        self.assertEqual(self.points(), (8, 3, 1))
        self.assertEqual(self.stat("player", ALICE, "skill"), 1000)                 # a zombie
        self.assertEqual(await self.told("the humans took down"), 3)
        self.assertEqual(await self.told("You got 7 points (1,008) for your hits on ze_test_Bahamut as its top hitter"), 1)
        self.assertEqual([self.stat("player", one, "bosses_beaten") for one in (BOB, CARL, DAVE)], [1, 1, 0])

    async def test_a_sides_win_rate_counts_the_rounds_the_other_side_won(self):
        await self.start()
        # a server that counted wins long before it counted losses: its first round makes the losses right
        self.entities.set_entity_stat("team", "humans", "round_wins", "absolute", 29)
        self.entities.set_entity_stat("team", "zombies", "round_wins", "absolute", 69)

        def sides(key):
            return self.stat("team", "humans", key), self.stat("team", "zombies", key)

        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
        self.assertEqual((sides("round_wins"), sides("rounds_lost")), ((30, 69), (69, 30)))
        await self.push("round_end", team="zombies", winner="zombies", map="ze_test", duration=300)
        self.assertEqual((sides("round_wins"), sides("rounds_lost"), sides("win_rate")), ((30, 70), (70, 30), (30.0, 70.0)))
        await self.push("round_end", team="zombies", winner="zombies", map="ze_test", duration=5)          # too short
        await self.push("round_end", team="none", winner="none", map="ze_test", duration=300)              # nobody won
        self.assertEqual((sides("rounds_lost"), sides("win_rate")), ((70, 30), (30.0, 70.0)))

    async def test_a_teams_ranking_is_about_rounds_and_not_bosses(self):
        await self.start()
        team = self.entities.get_entity_type(code="team")
        self.assertEqual([key for kind, key in team.ranking_columns if kind == "stat"], ["round_wins", "rounds_lost", "win_rate"])
        self.assertEqual([key for key, stat in team.stats.items() if stat.is_leaderboard], ["round_wins"])

    async def test_a_bosss_fights_are_the_ones_it_lost_and_won(self):
        await self.start()
        for won in (True, True, False):
            await self.fight({BOB: 3000}, won=won)
        self.assertEqual([self.stat("boss", "ze_test_Bahamut", key) for key in ("fights", "fights_count", "wins")], [3, 2, 1])
        self.assertAlmostEqual(self.stat("boss", "ze_test_Bahamut", "win_rate"), 33.3)

    async def test_more_hits_are_more_points(self):
        await self.start(boss_by_record=False)
        await self.fight({BOB: 6000, CARL: 3000, DAVE: 1500})
        self.assertEqual(self.points(), (8, 5, 3))                                 # 1 + 7, 1 + 3.5, 1 + 1.75
        # a fight of its own: the top hitter of the last one is not this one's
        await self.fight({CARL: 100, DAVE: 50})
        self.assertEqual(self.points(), (8 + 1, 5 + 8, 3 + 5))

    async def test_a_hitter_who_was_turned_keeps_what_their_hits_give(self):
        await self.start()
        await self.push("player_team", player=CARL, team="zombies", oldteam="humans")
        await self.fight({BOB: 1000, CARL: 500})
        self.assertEqual(self.points(), (8, 5, 1))

    async def test_a_top_hitter_nobody_knows(self):
        """A bot's event is dropped: the others are paid next to twice the average hitter."""
        await self.start()
        end = {"boss": "B", "map": "ze_test", "humans_count": 3, "zombies_count": 1, "hitters": 4, "max_health": 100}
        await self.push("boss_start", boss="B", map="ze_test", humans_count=3, zombies_count=1, max_health=100)
        await self.push("boss_dead", **end, team="humans")
        await self.push("boss_fight_end", attacker=BOB, **end, share=0.25, rank=2, hits=25)
        self.assertEqual(self.points(), (5, 1, 1))

    async def test_a_boss_gives_nothing_below_min_players(self):
        await self.start()
        self.server.config.set_override("MinPlayers", 10)
        await self.fight({BOB: 3000})
        self.assertEqual(self.points(), (0, 0, 0))

    async def test_a_stray_bullet_is_no_help(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 3000, DAVE: 20})
        self.assertEqual(self.points(), (8, 8, 1))                                 # the point every human gets
        self.assertEqual(self.stat("player", DAVE, "bosses_beaten"), 0)
        self.assertEqual(self.stat("player", DAVE, "bosses_fights_count"), 1)      # they were in the fight

    async def test_one_hit_beats_a_boss_when_the_server_says_so(self):
        await self.start(boss_helper_min_percent=0)
        await self.fight({BOB: 3000, CARL: 3000, DAVE: 20})
        self.assertEqual(self.stat("player", DAVE, "bosses_beaten"), 1)

    async def test_the_top_hitter_can_have_a_bonus(self):
        await self.start(boss_top_hitter_skill_points=5, boss_max_points=30)
        await self.fight({BOB: 9000, CARL: 500, DAVE: 500})
        self.assertEqual(self.points(), (1 + 5 + 7, 1, 1))

    async def test_the_boss_points_typed_on_the_map(self):
        await self.start()
        self.entity("map", "ze_test").set_info_value("boss_points", 20.0)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.points(), (8, 8, 1))                                 # boss_max_points
        self.entity("map", "ze_test").set_info_value("boss_points", 0.0)
        await self.fight({BOB: 100, CARL: 100}, boss="ze_test_Shiva")
        self.assertEqual(self.points(), (9, 9, 2))

    async def test_the_whole_team_when_the_server_says_so(self):
        await self.start(boss_reward_who="team")
        await self.fight({BOB: 3000, CARL: 1000})
        self.assertEqual(self.points(), (7 + 1, 7 + 1, 7))
        self.assertEqual([self.stat("player", one, "bosses_beaten") for one in (BOB, CARL, DAVE)], [1, 1, 1])

    async def test_a_boss_pays_at_most_8_and_the_part_a_win_pays(self):
        shipped = load_pack("css_ze.json")["server_config"]
        self.assertEqual([shipped[f"css_zescape.{key}"] for key in (
            "crowd_full_players", "map_first_percent", "map_win_points", "boss_max_points")], [40, 30, 25, 8])
        await self.start(crowd_full_players=4, boss_by_record=False)

        async def most(players=4, worth=1.0):
            """What the top hitter of a boss gets, and a human who wins the round."""
            self.server.config.set_override("css_zescape.crowd_full_players", players)
            self.entity("map", "ze_test").set_stat_value("worth", worth)
            before = self.points()[0]
            await self.fight({BOB: 9000, CARL: 100, DAVE: 100})
            boss = self.points()[0]
            await self.win(alive=(BOB,))
            return boss - before, self.points()[0] - boss

        self.assertEqual(await most(), (8, 25))                                  # a full server, a map that pays 100%
        self.assertEqual(await most(players=8), (4, 13))                          # half full
        self.assertEqual(await most(worth=0.5), (4, 13))                          # a map that pays half
        self.assertEqual(await most(players=8, worth=0.5), (2, 6))
        self.assertEqual(await most(worth=0.1), (1, 3))                           # the most played map
        await self.describe(ze_test="Nemesis")
        self.assertEqual(await most(players=400), (1, 3))                         # fixed: 3 of 25, so 1 of 8

    async def test_a_boss_the_map_removed_pays_nobody(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000}, left=4000)                      # 80% of its health left
        self.assertEqual(self.points(), (0, 0, 0))
        self.assertEqual(self.entity("boss", "ze_test_Bahamut").get_info_value("last_health_left"), 80.0)
        self.assertEqual(self.stat("player", BOB, "bosses_beaten"), 0)

    async def test_an_older_bosshp_pays_every_hitter_the_same(self):
        await self.start()
        await self.fight({BOB: 3000, CARL: 1000}, old=True)
        self.assertEqual(self.points(), (5, 5, 1))

    async def test_a_boss_the_humans_usually_beat_pays_less(self):
        await self.start()
        await self.fight({BOB: 100, CARL: 50}, won=False, left=2000)
        self.assertEqual(await self.told("wiped the humans (3 of them) with 40% health left"), 1)
        boss = self.entity("boss", "ze_test_Bahamut")
        paid = []
        for wins, defeats in ((0, 0), (10, 10), (15, 5), (5, 15), (1, 19), (0, 100)):
            boss.set_stat_value("wins", wins)
            boss.set_stat_value("fights_count", defeats)
            before = self.points()
            await self.fight({BOB: 100, CARL: 50})
            paid.append((boss.get_stat_value("worth"), *(now - then for now, then in zip(self.points(), before, strict=True))))
        # x1 for a new boss and from half its fights won: never more than 8. The one who hit half as much is always under
        self.assertEqual(paid, [(1.0, 8, 5, 1), (1.0, 8, 5, 1), (1.0, 8, 5, 1), (0.79, 7, 4, 1), (0.62, 5, 3, 1), (0.52, 5, 3, 1)])

    async def test_a_boss_that_wins_gets_its_points_by_the_players_it_beat(self):
        await self.start(crowd_full_players=40)
        given = []
        for number, (humans, zombies) in enumerate(((45, 10), (30, 10), (15, 5), (2, 1), (1, 1))):
            boss = {"boss": f"ze_test_{number}", "map": "ze_test", "humans_count": humans, "zombies_count": zombies}
            await self.push("boss_start", **boss, max_health=5000)
            await self.push("boss_win", **boss, team="zombies")
            given.append(self.stat("boss", f"ze_test_{number}", "points"))
        self.assertEqual(given, [23, 15, 8, 1, 1])                                       # half a point for each human
        self.assertEqual(await self.told("wiped the humans (15 of them) and took 8 points"), 1)
        self.assertEqual(await self.told("wiped the humans (1 of them) and took 1 point"), 1)
        await self.push("boss_kill", victim=BOB, boss="ze_test_0", team="humans", map="ze_test")
        self.assertEqual(self.stat("boss", "ze_test_0", "points"), 25)                 # each human it kills: always 2

    async def test_a_boss_gets_nothing_for_a_wipe_just_after_the_fight_began(self):
        await self.start()

        async def wipe(**end):
            before = self.stat("boss", "ze_test_Bahamut", "points") or 0 if self.entity("boss", "ze_test_Bahamut") else 0
            boss = {"boss": "ze_test_Bahamut", "map": "ze_test", "humans_count": 40, "zombies_count": 10}
            await self.push("boss_start", **boss, max_health=5000)
            await self.push("boss_win", **boss, team="zombies", **end)
            return self.stat("boss", "ze_test_Bahamut", "points") - before

        self.assertEqual([await wipe(max_health=5000, duration=seconds) for seconds in (0, 1, 29, 30, 31, 200)], [0, 0, 0, 20, 20, 20])
        self.assertEqual(await self.told("wiped the humans"), 3)                                 # nothing earned, nothing said
        self.assertEqual(self.stat("boss", "ze_test_Bahamut", "wins"), 6)                         # its record has them all
        self.assertEqual(await wipe(), 20)                                                       # an older BossHP: no time
        self.server.config.set_override("css_zescape.boss_wipe_min_seconds", 0)
        self.assertEqual(await wipe(max_health=5000, duration=5), 20)

    async def test_a_multiplier_typed_on_the_boss_wins(self):
        await self.start()
        await self.fight({BOB: 100, CARL: 100}, won=False)
        self.entity("boss", "ze_test_Bahamut").set_info_value("multiplier", 0.0)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.points(), (0, 0, 0))
        self.entity("boss", "ze_test_Bahamut").set_info_value("multiplier", 3.0)
        await self.fight({BOB: 100, CARL: 100})
        self.assertEqual(self.points()[1], 8)                                  # 1 + 7 x 3, 8 at most

    # ---- the maps ------------------------------------------------------------------------------------
    async def win(self, winner="humans", alive=(BOB,), duration=300, map_name="ze_test"):
        for steam in (ALICE, BOB, CARL, DAVE):
            await self.client.request({"method": "push", "push": {
                "type": "player", "action": "alive", "player": {"unique_id": steam, "alive": steam in alive}}})
        await self.push("round_end", winner=winner, map=map_name, duration=duration)

    async def test_the_humans_who_escaped_are_paid(self):
        await self.start()                                                        # a map never played before: 100%
        await self.win(alive=(BOB, CARL))
        self.assertEqual(self.points(), (25, 25, 0))
        self.assertEqual(self.stat("player", ALICE, "skill"), 1000)
        await self.win(winner="zombies", alive=(ALICE,))
        await self.win(duration=30)                                               # shorter than MinRoundSeconds
        self.assertEqual(self.points(), (25, 25, 0))
        self.assertEqual((self.stat("map", "ze_test", "human_wins"), self.stat("map", "ze_test", "zombie_wins")), (1, 1))
        await self.win()                                                          # every round won pays, not one a map
        self.assertEqual(self.points(), (50, 25, 0))

    async def test_who_was_alive_when_the_round_was_won_is_paid_and_nobody_else(self):
        """
        round_end waits in the plugin's queue while a spawn or a death is told at once: a dead human who had respawned by the
        time it arrived was paid, and a winner the map killed after the win was not. The event says who was alive.
        """
        await self.start(duo_win_points=10)
        for steam, alive in ((BOB, False), (CARL, True), (DAVE, False)):          # as it is once round_end arrives:
            await self.client.request({"method": "push", "push": {                 # Carl respawned, Bob and Dave died after the win
                "type": "player", "action": "alive", "player": {"unique_id": steam, "alive": alive}}})
        await self.push("round_end", winner="humans", map="ze_test", duration=300, alive=",12,", alive_more=",14,")
        self.assertEqual(self.points(), (35, 0, 35))                               # Bob and Dave won it, as a duo
        for key in ("human_wins", "human_duo_wins"):
            self.assertEqual([self.stat("player", one, key) for one in (BOB, CARL, DAVE)], [1, 0, 1], key)
        await self.push("round_end", winner="humans", map="ze_test", duration=300, alive=",")       # nobody was
        self.assertEqual(self.points(), (35, 0, 35))
        await self.push("round_end", winner="humans", map="ze_test", duration=300, alive=",113,112,1,")     # nobody here
        self.assertEqual(self.points(), (35, 0, 35))

    async def test_every_human_or_nobody_when_the_server_says_so(self):
        await self.start(map_win_who="team", map_win_points=20)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points(), (20, 20, 20))
        self.server.config.set_override("css_zescape.map_win_points", 0)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points(), (20, 20, 20))

    async def maps(self, count, **stats):
        """`count` other maps, map 1 with the most of every stat of `stats`."""
        for n in range(1, count + 1):
            await self.entities.get_or_create_entity("map", f"ze_other_{n}")
            await self.entities.edit_values("map", f"ze_other_{n}", {key: value(n) for key, value in stats.items()}, {}, {})

    async def test_the_most_played_map_pays_10_percent_and_each_next_one_1_more(self):
        await self.start()
        await self.maps(120, played=lambda n: 1000 - n)
        for played, rank, worth, points in ((5000, 1, 0.1, 3), (998.5, 2, 0.11, 3), (989.5, 11, 0.2, 5),
                                            (909.5, 91, 1, 25), (1, 121, 1, 25), (0, 0, 1, 25)):
            self.entity("map", "ze_test").set_stat_value("played", played)
            await self.push("map_start", map="ze_test")
            with self.subTest(rank=rank):
                self.assertEqual(self.stat("map", "ze_test", "popularity_rank"), rank)
                self.assertAlmostEqual(self.stat("map", "ze_test", "worth"), worth)
                before = self.points()[0]
                await self.win()
                self.assertEqual(self.points()[0] - before, points)               # 2.5 is 3, 2.75 is 3

    async def test_a_map_is_ranked_among_the_maps_of_its_category(self):
        await self.start(nemesis_fixed_win=False)
        await self.maps(5, played=lambda n: 1000 - n)                             # five Normal maps, played more
        for name, said, played in (("ze_nem_1", "Nemesis", 50), ("ze_nem_2", "NEMESIS map", 9), ("ze_knife", "knife", 3)):
            await self.describe(**{name: said})
            self.entity("map", name).set_stat_value("played", played)
        self.entity("map", "ze_test").set_stat_value("played", 1)
        for name, rank, worth in (("ze_nem_1", 1, 0.1), ("ze_nem_2", 2, 0.11), ("ze_knife", 1, 0.1), ("ze_test", 6, 0.15)):
            await self.push("map_start", map=name)
            with self.subTest(map=name):
                self.assertEqual(self.stat("map", name, "popularity_rank"), rank)
                self.assertAlmostEqual(self.stat("map", name, "worth"), worth)
        await self.push("map_start", map="ze_nem_2")
        await self.push("round_start", map="ze_nem_2")
        self.assertEqual(await self.told("pays 3 points (11%, #2 most played Nemesis map)"), 1)

    async def test_the_podiums_are_paid_like_a_win(self):
        await self.start()
        await self.maps(5, played=lambda n: 1000 - n)

        async def podium(event, name):
            """What Bob (first), Carl (second) and Dave (third) get."""
            before = self.points()
            for rank, one in enumerate((BOB, CARL, DAVE), start=1):
                await self.push(event, player=one, team="humans", map=name, rank=rank)
            return tuple(after - first for after, first in zip(self.points(), before, strict=True))

        self.assertEqual(await podium("round_top_defender", "ze_test"), (8, 5, 3))    # never played before: 100%
        self.assertEqual(await podium("round_top_infector", "ze_test"), (6, 4, 2))
        self.entity("map", "ze_test").set_stat_value("played", 5000)
        await self.push("map_start", map="ze_test")
        for event in ("round_top_defender", "round_top_infector"):
            self.assertEqual(await podium(event, "ze_test"), (1, 1, 1))               # the most played: 10%
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode")
        for name, defender, infector in (("ze_nem", (2, 1, 1), (5, 3, 2)), ("ze_knife", (0, 0, 0), (5, 3, 2))):
            await self.push("map_start", map=name)
            self.assertEqual(await podium("round_top_defender", name), defender)
            self.assertEqual(await podium("round_top_infector", name), infector)
        self.assertEqual(self.stat("player", BOB, "top_defender_rounds"), 4)          # counted, whatever it pays
        self.server.config.set_override("css_zescape.knife_fixed_win", False)         # like the Normal maps, both podiums
        self.assertEqual(await podium("round_top_defender", "ze_knife"), (8, 5, 3))

    async def test_the_podiums_of_a_round_too_short_to_count_pay_nothing(self):
        for pack in ("css_ze.json", "css_zombie.json"):
            for event, side, stat in (("round_top_defender", "humans", "top_defender"),
                                      ("round_top_infector", "zombies", "top_infector")):
                with self.subTest(pack=pack, event=event):
                    await self.start(pack=pack)
                    # 0 is an older plugin, which does not say
                    for duration, counted in ((20, 0), (300, 1), (0, 2)):
                        before = self.stat("player", BOB, "skill")
                        length = {"duration": duration} if duration else {}
                        await self.push(event, player=BOB, team=side, map="ze_test", rank=1, humans_count=30,
                                        zombies_count=10, winner="humans", **length)
                        self.assertEqual(self.stat("player", BOB, "skill") > before, duration != 20)
                        self.assertEqual([self.stat("player", BOB, f"{stat}_{key}") for key in ("rounds", "podiums")],
                                         [counted, counted])
                        self.assertEqual(self.stat("team", side, f"{stat}s"), counted)

    async def test_the_infectors_of_a_round_the_zombies_won_are_paid_like_defenders(self):
        await self.start()

        async def places(event, **more):
            got = []
            for rank in (1, 2, 3, 4):
                before = self.points()[0]
                await self.push(event, player=BOB, team="humans", map="ze_test", rank=rank, **more)
                got.append(self.points()[0] - before)
            return got

        self.assertEqual(await places("round_top_infector", winner="zombies"), [8, 5, 3, 2])
        for more in ({"winner": "humans"}, {}):                                       # {}: an older plugin
            self.assertEqual(await places("round_top_infector", **more), [6, 4, 2, 2])
            self.assertEqual(await places("round_top_defender", **more), [8, 5, 3, 2])
        await self.describe(ze_nem="Nemesis")                                         # fixed points, whoever won
        await self.push("map_start", map="ze_nem")
        before = self.points()[0]
        await self.push("round_top_infector", player=BOB, team="zombies", map="ze_nem", rank=1, winner="zombies")
        self.assertEqual(self.points()[0] - before, 5)

    async def test_a_server_with_few_maps_has_the_same_curve(self):
        await self.start()
        await self.maps(2, played=lambda n: 100 - n)
        self.entity("map", "ze_test").set_stat_value("played", 5)
        await self.push("map_start", map="ze_test")
        self.assertAlmostEqual(self.stat("map", "ze_test", "worth"), 0.12)

    async def test_few_players_pay_less(self):
        await self.start(crowd_full_players=8)                                    # 4 of 8 are playing: half
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on ze_test pays 13 points (100%, x50% for 4 playing)"), 1)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points(), (13, 0, 0))                               # half of 25
        await self.fight({CARL: 100, DAVE: 100})
        self.assertEqual(self.points(), (14, 4, 4))                               # half of 8, as the win is half; Bob never hit it
        await self.push("player_infect", victim=ALICE, mother=True)
        await self.win(winner="zombies", alive=(ALICE,))
        self.assertEqual(self.stat("player", ALICE, "skill"), 1003)               # half of 5
        self.server.config.set_override("css_zescape.crowd_full_players", 400)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points()[0], 14 + 6)                                # crowd_min_percent: a quarter
        self.server.config.set_override("css_zescape.crowd_full_players", 4)
        await self.win(alive=(BOB,))
        self.assertEqual(self.points()[0], 14 + 6 + 25)

    async def test_the_podiums_pay_by_the_players_of_the_round(self):
        await self.start(crowd_full_players=40)

        async def first(event, **counts):
            before = self.points()[0]
            await self.push(event, player=BOB, team="humans", map="ze_test", rank=1, **counts)
            return self.points()[0] - before

        for event, paid in (("round_top_defender", [8, 4, 2]), ("round_top_infector", [6, 3, 2])):
            self.assertEqual([await first(event, humans_count=humans, zombies_count=zombies)
                              for humans, zombies in ((30, 20), (5, 15), (1, 3))], paid)
            self.assertEqual(await first(event), 2)                               # an older plugin: the 4 who are on

    async def test_every_place_pays_its_part_by_the_players_of_the_round(self):
        await self.start(crowd_full_players=64)

        async def places(event, players, worth=1.0):
            self.entity("map", "ze_test").set_stat_value("worth", worth)
            got = []
            for rank in (1, 2, 3):
                before = self.points()[0]
                await self.push(event, player=BOB, team="humans", map="ze_test", rank=rank, humans_count=players - 5, zombies_count=5)
                got.append(self.points()[0] - before)
            return got

        for event, paid in (("round_top_defender", [[8, 5, 3], [6, 4, 2], [4, 3, 2], [2, 1, 1]]),
                            ("round_top_infector", [[6, 4, 2], [5, 3, 2], [3, 2, 1], [2, 1, 1]])):
            self.assertEqual([await places(event, players) for players in (64, 48, 32, 16)], paid)
            self.assertEqual(await places(event, 16, worth=0.1), [1, 1, 1])        # a place is worth a point at least

    async def takes(self, damage, zombies=20):
        """Whether a point takes exactly this much damage now."""
        given = []
        self.entities.set_entity_stat("player", BOB, "damage_total", "absolute", 0)
        for one in (damage - 1, 1):
            before = self.points()[0]
            await self.push("player_hurt", attacker=BOB, victim=ALICE, weapon="p90", hitgroup="1", damage=one, hits=1,
                            humans_count=30, zombies_count=zombies)
            given.append(self.points()[0] - before)
        return given == [0, 1]

    async def test_defending_takes_more_damage_with_more_players(self):
        await self.start(damage_by_map=False, defending_round_most=0)
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode")
        for name, amounts in (("ze_test", (4000, 3083, 2167, 2167, 2167)), ("ze_nem", (10000, 8333, 6667, 6667, 6667)),
                              ("ze_knife", (20000, 15000, 10000, 10000, 10000))):
            await self.push("map_start", map=name)
            # 4 active of so many: a full server, 75%, 50%, and a quiet one needs what half a server does
            for full, damage in zip((4, 16 / 3, 8, 16, 64), amounts, strict=True):
                self.server.config.set_override("css_zescape.crowd_full_players", full)
                self.server.config.set_override("css_zescape.damage_least_players", full / 2)
                self.assertTrue(await self.takes(damage), (name, full))
        self.assertTrue(await self.takes(10000, zombies=60))                       # not by the zombies

    async def test_defending_takes_more_damage_on_a_map_played_more(self):
        await self.start(defending_round_most=0)
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode")
        for name, ranks in (("ze_test", ((0, 4000), (1, 8000), (24, 6978), (41, 6222), (91, 4000), (300, 4000))),
                            ("ze_nem", ((0, 10000), (1, 20000), (2, 19000), (6, 15000), (11, 10000), (40, 10000))),
                            ("ze_knife", ((1, 40000), (11, 20000)))):
            await self.push("map_start", map=name)
            for rank, damage in ranks:
                self.entities.set_entity_stat("map", name, "popularity_rank", "absolute", rank)
                self.assertTrue(await self.takes(damage), (name, rank))

    async def test_defending_gives_so_many_points_a_round_by_the_active_players(self):
        await self.start(damage_by_map=False)

        async def farmed(rounds=1, hits=30):
            """What 4,000 damage 30 times gives in a round."""
            before = self.points()[0]
            for _ in range(rounds):
                await self.push("round_start", map="ze_test")
                for _ in range(hits):
                    await self.push("player_hurt", attacker=BOB, victim=ALICE, weapon="p90", hitgroup="1", damage=4000, hits=1)
            return self.points()[0] - before

        self.assertEqual(await farmed(), 5)
        self.assertEqual(await farmed(rounds=2, hits=8), 10)                       # each round begins again
        self.assertEqual(await farmed(hits=2), 2)
        self.assertEqual(self.stat("player", BOB, "damage_total"), 4000 * 48)      # the damage itself all counts
        # one hit worth more than what is left gives what is left
        await self.push("round_start", map="ze_test")
        before = self.points()[0]
        await self.push("player_hurt", attacker=BOB, victim=ALICE, weapon="p90", hitgroup="1", damage=400000, hits=1)
        self.assertEqual(self.points()[0] - before, 5)
        for full, most in ((5, 4), (8, 3), (16, 2), (21, 1), (200, 1)):            # 4 active of so many
            self.server.config.set_override("css_zescape.crowd_full_players", full)
            self.assertEqual(await farmed(), most, full)
        self.server.config.set_override("css_zescape.defending_round_most", 0)
        self.server.config.set_override("css_zescape.crowd_full_players", 0)
        self.assertEqual(await farmed(), 30)

    async def test_what_a_win_pays_is_told_when_the_map_starts(self):
        await self.start()
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on ze_test pays 25 points (100%)"), 1)
        # every round start of the map, not only the first minutes': it moves with the players
        self.entity("map", "ze_test").set_stat_value("last_played", int(time.time()) - 600)
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on"), 2)
        self.server.config.set_override("css_zescape.map_announce_seconds", 240)   # only the map's first 4 minutes
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on"), 2)
        self.server.config.set_override("css_zescape.map_announce_seconds", 0)     # never
        self.entity("map", "ze_test").set_stat_value("last_played", int(time.time()))
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.told("A win on"), 2)

    async def test_a_round_that_does_not_count_says_no_win_points(self):
        await self.start(map_announce_seconds=-1)
        self.server.config.set_override("PauseStatsWhen", "scope.type == 'map'")
        await self.push("map_start", map="ze_test")
        await self.push("round_start", map="ze_test")
        self.assertTrue(self.server.stats_held)
        self.assertEqual(await self.told("A win on"), 0)

    async def test_the_maps_are_split_by_their_description(self):
        await self.start()
        said = {"ze_a": ("Nemesis map", "Nemesis"), "ze_b": ("nemesis, KNIFE and MG", "Nemesis"), "ze_c": ("mg KNIFE", "Knife"),
                "ze_d": ("Fun mg map", "MG"), "ze_e": ("[MG]", "MG"), "ze_f": ("omg so much dmg", "Normal"),
                "ze_g": ("4 stages", "Normal"), "ze_h": ("", "Normal"), "ze_i": ("SuperKnifeFight", "Knife")}
        await self.describe(**{name: text for name, (text, _category) in said.items()})
        for name, (text, category) in said.items():
            with self.subTest(text=text):
                self.assertEqual(self.entity("map", name).get_info_value("category"), category)
        await self.describe(ze_a="Normal again")                                  # the line changed in the config
        self.assertEqual(self.entity("map", "ze_a").get_info_value("category"), "Normal")
        self.assertEqual(self.entity("map", "ze_test").get_info_value("category"), "Normal")       # it was only played
        # the list of each category, by its own type
        lists = {code: {one.target_name for one in self.entities.get_entity_type(code="map").entities.values()
                        if self.entities.get_entity_type(code=code).subtype.holds(one)}
                 for code in ("nemesis_maps", "knife_maps", "mg_maps")}
        self.assertEqual(lists, {"nemesis_maps": {"ze_b"}, "knife_maps": {"ze_c", "ze_i"}, "mg_maps": {"ze_d", "ze_e"}})

    async def test_the_favourite_map_is_by_time_and_nominations(self):
        from pulsestats.entity import breakdown
        from pulsestats.entity.EntityType import parse_favourites
        await self.start()
        player_type = self.entities.player_entity_type
        scope, spec = next(one for one in breakdown.favourite_specs(player_type, self.entities) if one[1].key == "map")
        self.assertEqual((spec.score, spec.multiply), ({"seconds": 1}, {"nominations": 1}))

        def played(name, seconds, nominations):
            return {"scope_target": name, "seconds": seconds, "periods": 1,
                    "values": {"seconds": seconds, "periods": 1, "nominations": nominations}}

        # x3 for three nominations: a map never nominated keeps its time, one never played has nothing to multiply
        rows = {1: played("ze_long", 7200, 0), 2: played("ze_loved", 3600, 3), 3: played("ze_wished", 0, 1)}
        best = breakdown.favourite(scope, rows, spec, player_type)
        self.assertEqual([(row["target_name"], row["value"]) for row in best["ranking"]],
                         [("ze_loved", 10800), ("ze_long", 7200), ("ze_wished", 0)])
        self.assertEqual([stat.get("factor") for stat in best["ranking"][0]["stats"]], [None, 3.0])
        # fifty nominations of a map hardly played do not outweigh hours on another
        spam = {1: played("ze_long", 8 * 3600, 0), 2: played("ze_spam", 600, 50)}
        self.assertEqual(breakdown.favourite(scope, spam, spec, player_type)["target_name"], "ze_long")
        # no nominations at all (no map chooser plugin), or no such stat: the time played, and nothing else said
        never = {1: played("ze_long", 7200, 0), 2: played("ze_loved", 3600, 0)}
        for without in ("none made", "no such stat"):
            if without == "no such stat":
                player_type.stats.pop("nominations")
            plain = breakdown.favourite(scope, never if without == "none made" else rows, spec, player_type)
            self.assertEqual((plain["target_name"], plain["value"], plain["multiply"]), ("ze_long", 7200, {}), without)
            self.assertEqual([stat["stat_key"] for stat in plain["ranking"][0]["stats"]], ["seconds"])
        for wrong in ({"group": "weapon", "multiply": {"kills": 1}}, {"breakdown": "map", "multiply": {}},
                      {"breakdown": "map", "multiply": {"nominations": "2"}}):
            with self.assertRaises(ValueError):
                parse_favourites({"map": wrong})

    async def test_the_maps_ranking_shows_their_cooldown(self):
        await self.start()
        maps = self.entities.get_entity_type(code="map")
        self.assertEqual([key for key, info in maps.infos.items() if info.ranking], ["category", "cooldown_maps", "available_at"])

    async def test_nominations_votes_and_the_next_map(self):
        await self.start()
        await self.push("map_nominated", player=BOB, map="ze_a", vip=True)
        await self.push("map_nominated", player=CARL, map="ze_a")
        await self.push("map_unnominated", player=CARL, map="ze_a")                # Carl changes his mind
        await self.push("map_nominated", player=CARL, map="ze_b")
        self.assertEqual([self.stat("map", name, "nominations") for name in ("ze_a", "ze_b")], [1, 1])
        self.assertEqual([self.stat("player", one, "nominations") for one in (BOB, CARL)], [1, 1])
        self.assertEqual(self.entities.get_entity_stat("server", None, "nominations"), 2)
        # nominating, leaving, coming back and nominating again is one nomination: taken off once they are gone too
        await self.server.player_manager.remove_player(CARL)
        await self.push("map_unnominated", player=CARL, map="ze_b")
        self.assertEqual((self.stat("map", "ze_b", "nominations"), self.stat("player", CARL, "nominations"),
                          self.entities.get_entity_stat("server", None, "nominations")), (0, 0, 1))
        self.server.config.set_override("MinPlayers", 50)                          # too few to count, but it still goes
        await self.push("map_unnominated", player=BOB, map="ze_a")
        self.assertEqual(self.stat("map", "ze_a", "nominations"), 0)
        self.server.config.set_override("MinPlayers", 0)
        await self.push("map_nominated", player=BOB, map="ze_a")
        # who nominated a map the most: on the map nominated, not on ze_test they are playing
        async def nominators(name):
            await self.server.flush()
            maps, players = self.entities.get_entity_type(code="map"), self.entities.player_entity_type
            stat = players.stats["nominations"].id
            rows = self.repo.breakdown_stats(1, "map", maps.id, scope_entity_id=maps.get_entity_by_targetname(name).id)
            return {players.get_entity_by_id(row["player_id"]).target_name: row["value"] for row in rows
                    if row["stat_id"] == stat and row["value"]}

        self.assertEqual([await nominators(name) for name in ("ze_a", "ze_b", "ze_test")], [{BOB: 1}, {}, {}])
        await self.push("map_vote_won", map="ze_a")
        await self.push("map_extended", map="ze_test")
        self.assertEqual((self.stat("map", "ze_a", "votes_won"), self.stat("map", "ze_a", "vote_rate"),
                          self.stat("map", "ze_test", "extends_voted")), (1, 100, 1))
        await self.push("next_map", map="ze_a")
        self.assertEqual(self.server.entity.get_info_value("next_map"), "ze_a")
        await self.push("map_start", map="ze_a")                                   # it is the one played now
        self.assertEqual((self.server.entity.get_info_value("next_map"), self.server.entity.get_info_value("current_map")),
                         ("", "ze_a"))

    async def test_a_nomination_under_min_players_taken_back_removes_nobody_elses(self):
        await self.start()
        for player in (BOB, CARL, DAVE):
            await self.push("map_nominated", player=player, map="ze_a")
        self.server.config.set_override("MinPlayers", 10)
        name = self.server.entity.target_name

        def nominations():
            return self.stat("map", "ze_a", "nominations"), self.stat("player", ALICE, "nominations"), self.stat("server", name, "nominations")

        for _ in range(2):
            await self.push("map_nominated", player=ALICE, map="ze_a")
            self.assertEqual(nominations(), (4, 1, 4))
            await self.push("map_unnominated", player=ALICE, map="ze_a")
            self.assertEqual(nominations(), (3, 0, 3))

    async def test_nemesis_knife_and_mg_maps_pay_fixed_points(self):
        await self.start()
        self.server.config.set_override("PauseStatsWhen", "")                      # MG maps are paused by default
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode", ze_mg="MG")
        for number, name in enumerate(("ze_nem", "ze_knife", "ze_mg"), start=1):
            await self.push("map_start", map=name)
            await self.push("round_start", map=name)
            self.assertFalse(self.server.stats_held)                              # an MG map counts like the others
            category = self.entity("map", name).get_info_value("category")
            self.assertEqual(await self.told(f"pays 3 points{' for each Nemesis' if name == 'ze_nem' else ''} ({category} map, 1 for the zombies)"), 1)
            await self.win(alive=(BOB,), map_name=name)
            await self.win(winner="zombies", alive=(ALICE,), map_name=name)
            self.assertEqual((self.points(), self.stat("player", ALICE, "skill")), ((3 * number, 0, 0), 1000 + number))
        self.server.config.set_override("css_zescape.mg_fixed_win", False)         # like the Normal maps
        await self.win(alive=(BOB,), map_name="ze_mg")
        await self.win(winner="zombies", alive=(ALICE,), map_name="ze_mg")
        self.assertEqual((self.points()[0], self.stat("player", ALICE, "skill")), (9 + 25, 1003))

    async def test_a_fixed_win_is_the_same_however_many_are_playing(self):
        await self.start(crowd_full_players=16)                                   # 4 playing: a quarter of a full server
        await self.describe(ze_nem="Nemesis")
        await self.push("map_start", map="ze_nem")
        await self.push("round_start", map="ze_nem")
        self.assertEqual(await self.told("pays 3 points for each Nemesis (Nemesis map, 1 for the zombies)"), 1)
        await self.win(alive=(BOB,), map_name="ze_nem")
        await self.win(winner="zombies", alive=(ALICE,), map_name="ze_nem")
        self.assertEqual((self.points(), self.stat("player", ALICE, "skill")), ((3, 0, 0), 1001))
        await self.win(alive=(CARL,))                                             # a Normal map: 25 x a quarter
        self.assertEqual(self.points(), (3, 6, 0))

    async def test_a_nemesis_win_pays_for_each_nemesis_of_the_round(self):
        await self.start()
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode")
        await self.push("map_start", map="ze_nem")

        async def won(*mothers, map_name="ze_nem"):
            """What Bob gets for a round won against these Mother Zombies."""
            before = self.points()[0]
            await self.push("round_start", map=map_name)
            for mother in mothers:
                await self.push("player_infect", victim=mother, mother=True)
            await self.win(alive=(BOB,), map_name=map_name)
            return self.points()[0] - before

        self.assertEqual([await won(ALICE), await won(ALICE, DAVE), await won()], [3, 6, 3])   # none left: one at least
        self.server.config.set_override("css_zescape.nemesis_win_points", 0)
        self.assertEqual(await won(ALICE, DAVE), 3)                               # 0: as on a Knife map
        self.server.config.set_override("css_zescape.nemesis_win_points", 3)
        await self.push("map_start", map="ze_knife")
        self.assertEqual(await won(ALICE, DAVE, map_name="ze_knife"), 3)

    async def test_a_mother_zombie_paid_twice_is_told_the_points_they_have(self):
        await self.start(mother_zombie_win_points=5)
        await self.describe(ze_nemesis_test="Nemesis")
        await self.push("map_start", map="ze_nemesis_test")
        await self.push("round_start", map="ze_nemesis_test")
        await self.push("player_infect", victim=ALICE, mother=True)
        await self.push("round_end", team="zombies", winner="zombies", map="ze_nemesis_test", duration=300, alive=",11,")
        self.assertEqual(self.stat("player", ALICE, "skill"), 1006)
        self.assertEqual(await self.told("You got 5 points (1,005) as a winning Mother Zombie"), 1)
        self.assertEqual(await self.told("You got 1 point (1,006) for winning the round"), 1)

    async def test_a_map_hardly_played_yet_pays_from_a_lower_base(self):
        shipped = load_pack("css_ze.json")["server_config"]
        self.assertEqual((shipped["css_zescape.new_map_plays"], shipped["css_zescape.new_map_win_points"]), (5, 15))
        await self.start(new_map_plays=5, solo_win_points=15)
        paid = []
        for _ in range(7):                                                        # the only Normal map: rank 0, then 1
            await self.push("map_start", map="ze_new")
            before = self.points()[0]
            await self.win(alive=(BOB,), map_name="ze_new")
            paid.append(self.points()[0] - before)
        # 15 + 9 for the solo at first (100%), then its part of 15; played 5 times already, its part of 25 again
        self.assertEqual(paid[0], 15 + 9)
        self.assertEqual(self.stat("map", "ze_new", "played"), 7)
        self.assertAlmostEqual(self.stat("map", "ze_new", "worth"), 0.1 if self.stat("map", "ze_new", "popularity_rank") == 1 else 0.11)
        self.assertLess(paid[4], paid[5])
        self.assertEqual(paid[5], paid[6])
        # the podiums the same way: 8 and 5 are 5 and 3 on a map never played
        await self.push("map_start", map="ze_other")
        before = self.points()
        for player, rank in ((BOB, 1), (CARL, 2)):
            await self.push("round_top_defender", player=player, rank=rank, map="ze_other", team="humans")
        self.assertEqual(tuple(now - then for now, then in zip(self.points(), before, strict=True))[:2], (5, 3))
        await self.push("round_start", map="ze_other")
        self.assertEqual(await self.told("A win on ze_other pays 15 points (60%)"), 1)

    async def test_solo_duo_and_trio_wins_pay_on_top_of_the_win(self):
        full = {"solo_win_points": 15, "duo_win_points": 10, "trio_win_points": 5,
                "fixed_solo_win_points": 3, "fixed_duo_win_points": 2, "fixed_trio_win_points": 1}
        shipped = load_pack("css_ze.json")["server_config"]
        self.assertEqual({key: shipped[f"css_zescape.{key}"] for key in full}, full)
        await self.start(crowd_full_players=8, **full)                            # 4 playing: half
        await self.describe(ze_nem="Nemesis", ze_knife="Knife Mode")

        async def won(alive, name, **more):
            before = self.points()
            await self.win(alive=alive, map_name=name, **more)
            return tuple(now - then for now, then in zip(self.points(), before, strict=True))

        # fixed on a Nemesis or a Knife map, whoever is on: 3 for the win, and 3, 2 or 1
        for name in ("ze_nem", "ze_knife"):
            await self.push("map_start", map=name)
            self.assertEqual([await won(alive, name) for alive in ((BOB,), (BOB, CARL), (BOB, CARL, DAVE))],
                             [(6, 0, 0), (5, 5, 0), (4, 4, 4)], name)
        self.assertEqual(await self.told("You got 3 more points for a solo win"), 2)
        self.assertEqual(await self.told("You got 1 more point for a trio win"), 6)
        # a Normal map as its win: its part (100%, never played) x the players' (half)
        await self.push("map_start", map="ze_new")
        self.assertEqual([await won(alive, "ze_new") for alive in ((BOB,), (BOB, CARL), (BOB, CARL, DAVE))],
                         [(13 + 8, 0, 0), (13 + 5, 13 + 5, 0), (13 + 3,) * 3])
        self.assertEqual(await won((BOB,), "ze_new", duration=30), (0, 0, 0))     # too short to count
        skill = self.stat("player", ALICE, "skill")
        await self.win(winner="zombies", alive=(ALICE,), map_name="ze_new")       # the zombies have none
        self.assertEqual(self.stat("player", ALICE, "skill"), skill)

    async def test_an_mg_map_counts_nothing(self):
        await self.start()
        await self.describe(ze_mg="Fun MG map", ze_next="4 stages")
        await self.push("map_end", map="ze_test")
        await self.push("map_start", map="ze_mg")
        self.assertTrue(self.server.stats_held)                                   # the playtime too
        await self.push("round_start", map="ze_mg")
        self.assertEqual(await self.told("Stats are paused this round: MG maps do not count"), 1)
        await self.push("player_infect", attacker=ALICE, victim=CARL, mother=False)
        await self.push("round_end", winner="humans", map="ze_mg", duration=300)
        self.assertEqual((self.stat("player", ALICE, "infections"), self.points()), (0, (0, 0, 0)))
        self.assertEqual((self.stat("map", "ze_mg", "played"), self.stat("map", "ze_mg", "human_wins")), (0, 0))

        await self.push("map_end", map="ze_mg")
        await self.push("map_start", map="ze_next")                                # the next map counts, its start too
        self.assertFalse(self.server.stats_held)
        self.assertEqual(self.stat("map", "ze_next", "played"), 1)
        await self.push("player_infect", attacker=ALICE, victim=DAVE, mother=False)
        self.assertEqual(self.stat("player", ALICE, "infections"), 1)

        await self.describe(ze_next="now an mg map")                                # Mapchooser said it after the start
        self.assertTrue(self.server.stats_held)
        self.server.config.set_override("PauseStatsWhen", "")                       # a server that counts them
        await self.server.period_manager.tick()
        self.assertFalse(self.server.stats_held)
        await self.push("player_infect", attacker=ALICE, victim=BOB, mother=False)
        self.assertEqual(self.stat("player", ALICE, "infections"), 2)

    async def test_the_maps_already_there_are_split_when_the_pack_is_loaded(self):
        await self.start()
        old = self.entity("map", "ze_test")
        old.set_info_value("category", "")
        await self.server.apply_schema_bundle(load_pack("css_ze.json"))
        self.assertEqual(old.get_info_value("category"), "Normal")
        self.assertIn("category", old.dirty_infos)                                # written, so the database can list it

    async def test_mapchooser_extended_fills_the_maps_page(self):
        await self.start()
        for push in (
            {"entity_type": "map_tier", "entities": [{"target_name": "3", "display_name": "Extreme"}]},
            {"entity_type": "map", "entities": [{"target_name": "ze_test", "display_name": "Test", "infos": {
                "description": "A test", "tier": "3", "min_players": 30, "max_players": 0,
                "nominate_hours": "22:00 - 09:30", "nominate_only": "VIP", "max_extends": 3, "extend_minutes": 15,
                "cooldown_maps": 20, "available_at": 0, "fixed_cooldown": 60, "fixed_cooldown_time": 18000}}]},
        ):
            reply = await self.client.request({"method": "push", "push": {"type": "entity", **push}})
            self.assertTrue(reply["success"], reply)
            self.assertEqual([one for one in reply["data"]["results"] if "error" in one], [])
        self.assertEqual(self.entity("map", "ze_test").display_name, "Test")
        self.assertEqual(self.entity("map", "ze_test").get_info_value("tier"), "3")
        self.assertEqual([self.entity("map", "ze_test").get_info_value(key)
                          for key in ("fixed_cooldown", "fixed_cooldown_time", "cooldown_maps")], [60, 18000, 20])



class PlainKillTests(ZeServer):
    async def test_killing_a_zombie_gives_no_points(self):
        await self.start()
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        self.assertEqual(self.stat("player", BOB, "zombie_kills"), 1)
        self.assertEqual(self.points(), (0, 0, 0))
        self.assertEqual(await self.told("for killing"), 0)
        self.server.config.set_override("css_zescape.zombie_kill_skill_points", 5)      # a server may still want it
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        self.assertEqual(self.points()[0], 5)

    async def test_a_knife_kill_pays_on_a_knife_map_only(self):
        await self.start()
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="knife")             # a Normal map
        self.assertEqual(self.points(), (0, 0, 0))
        reply = await self.client.request({"method": "push", "push": {"type": "entity", "entity_type": "map", "entities": [
            {"target_name": "ze_knife", "infos": {"description": "Winter|Knife Mode"}}]}})
        self.assertTrue(reply["success"], reply)
        await self.push("map_start", map="ze_knife")
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        self.assertEqual(self.points(), (0, 0, 0))
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="knife")
        self.assertEqual(self.points(), (2, 0, 0))
        self.assertEqual(await self.told("got 2 points for killing"), 2)
        self.server.config.set_override("css_zescape.knife_map_knife_kill_points", 7)
        await self.push("player_death", attacker=CARL, victim=ALICE, weapon="knife")
        self.assertEqual(self.points(), (2, 7, 0))
        await self.push("map_start", map="ze_test")
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="knife")
        self.assertEqual(self.points(), (2, 7, 0))

    async def test_a_zombie_killing_a_human_is_worth_more_than_an_infection(self):
        await self.start()
        await self.push("player_infect", attacker=ALICE, victim=BOB, killed=True)               # a Nemesis zombie
        self.assertEqual((self.stat("player", ALICE, "skill"), self.stat("player", ALICE, "humans_killed")), (1002, 1))
        self.assertEqual(await self.told("got 2 points for killing"), 2)                        # both of them are told
        await self.push("player_infect", attacker=ALICE, victim=CARL)
        self.assertEqual(self.stat("player", ALICE, "skill"), 1003)
        self.assertEqual(self.points()[:2], (0, 0))                                             # their victims lose nothing
        await self.describe(ze_knife="Knife Mode", ze_nem="Nemesis")
        for name, skill in (("ze_knife", 1005), ("ze_nem", 1006)):                              # 2 on a Knife map only
            await self.push("map_start", map=name)
            await self.push("player_infect", attacker=ALICE, victim=CARL)
            self.assertEqual(self.stat("player", ALICE, "skill"), skill, name)

    async def test_the_weapons_are_ranked_by_defending_damage(self):
        await self.start()
        weapon = self.entities.get_entity_type(code="weapon")
        self.assertEqual(self.server.main_stat(weapon).stat_key, "damage")
        self.assertTrue(weapon.stats["kills"].is_leaderboard)


if __name__ == "__main__":
    unittest.main()
