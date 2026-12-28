"""
What costs points on Zombie Escape (css_zescape.*_points_lost): being infected, a boss that wipes the humans, a round lost
on an easy map or as a Mother Zombie, leaving as one - and what protects a player from losing too much.
"""
from tests.test_ze_scoring import ALICE, BOB, CARL, DAVE, ZeServer

ALL = (ALICE, BOB, CARL, DAVE)


class PenaltyTests(ZeServer):
    async def begin(self, skill=2000, **config):
        await self.start(**config)
        for steam in ALL:
            self.entities.set_entity_stat("player", steam, "skill", "absolute", skill)
        for steam in ALL:
            await self.client.request({"method": "push", "push": {"type": "player", "action": "alive",
                                                                  "player": {"unique_id": steam, "alive": True}}})
        await self.push("round_start", map="ze_test")

    def skills(self):
        return tuple(self.stat("player", steam, "skill") for steam in ALL)

    async def infect(self, victim, attacker=ALICE, **data):
        await self.push("player_infect", victim=victim, **({"attacker": attacker} if attacker else {}), **data)

    async def boss(self, won=False, humans=3):
        base = {"boss": "ze_test_Bahamut", "map": "ze_test", "humans_count": humans, "zombies_count": 1}
        await self.push("boss_start", **base, max_health=5000)
        await self.push("boss_dead" if won else "boss_win", **base, team="humans" if won else "zombies")

    async def test_being_infected_costs_a_point(self):
        await self.begin()
        await self.infect(BOB)
        await self.infect(CARL, killed=True)
        self.assertEqual(self.skills()[1:], (1999, 1999, 2000))
        self.assertEqual(await self.told("You lost 1 point (1,999) for being infected"), 1)
        self.assertEqual(await self.told("You lost 1 point (1,999) for being killed"), 1)
        self.assertEqual(self.stat("player", BOB, "points_lost"), 1)
        self.assertEqual(self.stat("server", self.server.entity.target_name, "penalties_given"), 2)

    async def test_the_mother_zombies_own_turning_costs_nothing(self):
        await self.begin()
        await self.infect(BOB, attacker=None, mother=True)
        self.assertEqual(self.skills(), (2000,) * 4)

    async def test_spawning_as_a_zombie_costs_nothing(self):
        await self.begin(mother_zombie_win_points=0)
        await self.infect(BOB, attacker=None, mother=False)                        # nobody infected them
        await self.push("player_team", player=BOB, team="zombies", oldteam="humans")
        self.assertEqual(self.skills(), (2000,) * 4)
        self.assertEqual(await self.told("You lost"), 0)
        self.assertEqual((await self.lose(30, 10))[1], 0)                          # nor were they a human of the round

    async def test_a_boss_that_wipes_the_humans(self):
        await self.begin()
        # Dave was dead when the fight began, Alice is the zombie
        await self.client.request({"method": "push", "push": {"type": "player", "action": "alive",
                                                              "player": {"unique_id": DAVE, "alive": False}}})
        await self.boss()
        self.assertEqual(self.skills(), (2000, 1999, 1999, 2000))
        self.assertEqual(await self.told("for losing to a boss"), 2)
        await self.push("boss_win", boss="ze_test_Other", map="ze_test", humans_count=3, zombies_count=1, team="zombies")
        self.assertEqual(self.skills(), (2000, 1999, 1999, 2000))                 # one wipe is lost once

    async def test_a_boss_they_usually_beat_costs_more(self):
        await self.begin(boss_fight_skill_points=0, boss_kill_skill_points=0)
        for _ in range(3):
            await self.boss(won=True)
        before = self.skills()
        await self.boss()
        self.assertEqual([was - now for was, now in zip(before, self.skills(), strict=True)], [0, 2, 2, 2])

    async def test_a_mother_zombie_loses_a_point_when_the_humans_win(self):
        await self.begin(map_win_points=0)
        await self.infect(ALICE, attacker=None, mother=True)
        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=60)     # too short to count
        self.assertEqual(self.skills()[0], 2000)
        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
        self.assertEqual(self.skills(), (1999, 2000, 2000, 2000))
        self.assertEqual(await self.told("You lost 1 point (1,999) for losing the round as a Mother Zombie"), 1)

    async def test_a_mother_zombie_who_leaves_loses_5_and_everybody_hears_it(self):
        await self.begin()
        # their session is closed before the event comes: the core sends the two on their own
        reply = await self.client.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                                      "player": {"unique_id": ALICE}}})
        self.assertTrue(reply["success"], reply)
        await self.push("mother_zombie_left", player=ALICE)
        self.assertEqual(self.skills()[0], 1995)
        self.assertEqual(await self.told("Alice left as a Mother Zombie and lost 5 points"), 1)
        await self.server.flush()
        self.assertEqual(self.stat("player", ALICE, "points_lost"), 5)

    async def test_a_round_costs_5_at_most(self):
        await self.begin(infected_points_lost=3)
        await self.infect(BOB)
        self.assertEqual(self.skills()[1], 1997)
        self.assertEqual(await self.told("You lost 3 points (1,997) for being infected"), 1)
        await self.infect(BOB)
        self.assertEqual(self.skills()[1], 1995)
        self.assertEqual(await self.told("You lost 2 points (1,995) for being infected"), 1)
        await self.infect(BOB)
        self.assertEqual(self.skills()[1], 1995)
        await self.push("round_start", map="ze_test")
        await self.infect(BOB)
        self.assertEqual(self.skills()[1], 1992)

    async def reconnect(self, player, name, rounds=0):
        """They leave, `rounds` rounds start without them, and they come back as a human."""
        await self.client.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                              "player": {"unique_id": player}}})
        for _ in range(rounds):
            await self.push("round_start", map="ze_test")
        self.assertTrue((await self.client.connect_player(player, name, userid=44))["success"])
        await self.push("player_team", player=player, team="humans", oldteam="none")

    async def test_the_limits_of_a_round_are_not_those_of_the_round_they_left(self):
        await self.begin(crowd_full_players=4, infected_points_lost=5)

        async def gained_and_lost():
            start = self.skills()[1]
            await self.push("player_hurt", attacker=BOB, victim=ALICE, weapon="p90", hitgroup="1", damage=100000, hits=1)
            gained = self.skills()[1]
            await self.infect(BOB)
            return gained - start, gained - self.skills()[1]

        self.assertEqual(await gained_and_lost(), (5, 5))
        await self.reconnect(BOB, "Bob")                                           # the same round: nothing is renewed
        self.assertEqual(await gained_and_lost(), (0, 0))
        await self.reconnect(BOB, "Bob", rounds=2)
        self.assertEqual(await gained_and_lost(), (5, 5))

    async def test_who_has_few_points_loses_none(self):
        await self.begin(skill=1499)
        await self.infect(BOB)
        self.assertEqual(self.skills()[1], 1499)
        self.assertEqual(await self.told("You lost"), 0)

    async def test_no_loss_goes_below_the_floor(self):
        await self.begin(skill=1002, loss_from_points=0, loss_round_most=0, infected_points_lost=3)
        for _ in range(2):
            await self.infect(BOB)
            self.assertEqual(self.skills()[1], 1000)

    async def test_fewer_players_lose_less(self):
        await self.begin(crowd_full_players=8)                                     # 4 of 8: half
        await self.infect(BOB)
        await self.push("mother_zombie_left", player=ALICE)
        self.assertEqual(self.skills()[:2], (1998, 1999))                          # Alice got 1 for infecting Bob

    async def test_every_one_of_them_can_be_turned_off(self):
        await self.begin(map_win_points=0, **{f"{one}_points_lost": 0 for one in (
            "infected", "mother_left", "mother_loss", "boss_wipe", "boss_wipe_easy")})
        await self.infect(ALICE, attacker=None, mother=True)
        await self.boss()
        await self.infect(CARL, attacker=DAVE)
        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
        await self.push("mother_zombie_left", player=ALICE)
        self.assertEqual(self.skills(), (2000, 2000, 2000, 2001))                  # Dave got 1 for infecting Carl
        self.assertEqual(await self.told("lost"), 0)

    async def lose(self, wins, losses, **data):
        """The zombies win a round on a map with this record: what everybody has lost."""
        for key, value in (("human_wins", wins), ("zombie_wins", losses)):
            self.entities.set_entity_stat("map", "ze_test", key, "absolute", value)
        before = self.skills()
        await self.push("round_end", **{"team": "zombies", "winner": "zombies", "map": "ze_test", "duration": 300, **data})
        return tuple(was - now for was, now in zip(before, self.skills(), strict=True))

    async def test_the_humans_who_lose_a_round_on_an_easy_map(self):
        await self.begin(mother_zombie_win_points=0, infected_points_lost=0)
        # Alice is the Mother Zombie; Bob was infected, the map killed Carl, Dave is still alive
        await self.infect(ALICE, attacker=None, mother=True)
        await self.infect(BOB)
        await self.push("player_team", player=BOB, team="zombies", oldteam="humans")
        await self.push("player_death", victim=CARL)
        await self.push("player_team", player=CARL, team="zombies", oldteam="humans")
        self.assertEqual(await self.lose(30, 10), (0, 2, 2, 2))
        self.assertEqual(await self.told("for losing the round on an easy map"), 3)

    async def test_who_was_no_human_loses_nothing_on_an_easy_map(self):
        await self.begin(mother_zombie_win_points=0)
        # Bob joined as a zombie, and was a human of the round before
        await self.infect(BOB)
        await self.push("player_team", player=BOB, team="zombies", oldteam="humans")
        await self.push("round_start", map="ze_test")
        await self.infect(ALICE, attacker=None, mother=True)
        await self.push("player_death", victim=BOB, attacker=CARL, weapon="p90")                # a zombie's death is not one
        await self.push("player_death", victim=BOB)
        self.assertEqual(await self.lose(30, 10), (0, 0, 2, 2))

    async def spectate(self, player, was, back=None):
        """They go to spectate, and come back on `back`, alive."""
        await self.push("player_team", player=player, team="spec", oldteam=was)
        if back:
            await self.push("player_team", player=player, team=back, oldteam="spec")
            await self.client.request({"method": "push", "push": {"type": "player", "action": "alive",
                                                                  "player": {"unique_id": player, "alive": True}}})

    async def test_a_mother_zombie_who_spectates_still_loses(self):
        for back in (None, "humans", "zombies"):
            with self.subTest(back=back):
                await self.begin(map_win_points=0)
                await self.infect(ALICE, attacker=None, mother=True)
                await self.spectate(ALICE, "zombies", back)
                if back == "zombies":
                    await self.infect(ALICE, attacker=None, mother=False)          # they spawn as a zombie again
                await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
                self.assertEqual(self.skills()[0], 1999)

    async def test_an_infected_human_who_spectates_got_nothing_back(self):
        await self.begin(mother_zombie_win_points=0)
        await self.infect(BOB)
        await self.push("player_team", player=BOB, team="zombies", oldteam="humans")
        await self.spectate(BOB, "zombies", "humans")
        self.assertEqual(self.skills()[1], 1999)
        self.assertEqual((await self.lose(30, 10))[1], 2)

    async def test_a_zombie_who_is_back_as_a_human_gets_no_points_for_the_win(self):
        await self.begin(map_win_points=25, trio_win_points=5, mother_loss_points_lost=0, infected_points_lost=0,
                         infect_skill_points=0)
        await self.infect(ALICE, attacker=None, mother=True)
        await self.infect(BOB)
        for player in (ALICE, BOB):
            await self.push("player_team", player=player, team="zombies", oldteam="humans")
            await self.spectate(player, "zombies", "humans")
        await self.infect(CARL, killed=True)                                       # killed, never a zombie
        await self.client.request({"method": "push", "push": {"type": "player", "action": "alive",
                                                              "player": {"unique_id": DAVE, "alive": False}}})
        before = self.skills()
        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
        self.assertEqual([now - was for was, now in zip(before, self.skills(), strict=True)], [0, 0, 30, 0])
        await self.push("round_start", map="ze_test")                              # the next round pays them again
        before = self.skills()
        await self.push("round_end", team="humans", winner="humans", map="ze_test", duration=300)
        self.assertEqual([now - was for was, now in zip(before, self.skills(), strict=True)], [30, 30, 30, 0])

    async def test_a_zombie_back_as_a_zombie_is_paid_for_the_zombies_win(self):
        await self.begin(zombie_win_points=0, mother_zombie_win_points=5)
        await self.infect(ALICE, attacker=None, mother=True)
        await self.push("round_end", team="zombies", winner="zombies", map="ze_test", duration=300)
        self.assertEqual(self.skills()[0], 2005)

    async def test_a_human_who_spectates_still_loses_the_round_on_an_easy_map(self):
        await self.begin(mother_zombie_win_points=0)
        await self.spectate(BOB, "humans")                                         # and stays there
        await self.spectate(CARL, "humans", "zombies")                             # and spawns as a zombie
        self.assertEqual(await self.lose(30, 10), (0, 2, 2, 2))
        await self.push("round_start", map="ze_test")
        self.assertEqual(await self.lose(30, 10), (0, 0, 0, 2))                    # who only watches this one loses nothing

    async def alive(self, player, alive=True):
        await self.client.request({"method": "push", "push": {"type": "player", "action": "alive",
                                                              "player": {"unique_id": player, "alive": alive}}})

    async def test_who_joined_too_late_to_spawn_loses_nothing_on_an_easy_map(self):
        await self.begin(mother_zombie_win_points=0)
        await self.push("player_death", victim=CARL)                               # the map killed him
        await self.alive(CARL, False)
        await self.alive(DAVE, False)                                              # a suicide: no player_death is sent
        late = "76561198000000005"
        self.assertTrue((await self.client.connect_player(late, "Late", userid=15))["success"])
        self.entities.set_entity_stat("player", late, "skill", "absolute", 2000)
        await self.push("player_team", player=late, team="humans", oldteam="none")
        self.assertEqual((await self.lose(30, 10))[1:], (2, 2, 2))
        self.assertEqual(self.stat("player", late, "skill"), 2000)
        # dead at the start of the next round still, then spawned late: they are in it from then on
        await self.push("round_start", map="ze_test")
        await self.lose(30, 10)
        self.assertEqual(self.stat("player", late, "skill"), 2000)
        await self.alive(late)
        await self.lose(30, 10)
        self.assertEqual(self.stat("player", late, "skill"), 1998)

    async def test_which_maps_are_easy(self):
        await self.begin(mother_zombie_win_points=0, loss_round_most=0)
        for wins, losses, lost in ((30, 10, 2), (12, 8, 2), (11, 9, 0), (5, 30, 0), (8, 0, 0), (0, 0, 0)):
            with self.subTest(wins=wins, losses=losses):
                self.assertEqual((await self.lose(wins, losses))[1], lost)
        self.assertEqual(await self.lose(30, 10, duration=60), (0, 0, 0, 0))                    # too short to count
        self.server.config.set_override("css_zescape.easy_map_points_lost", 0)
        self.assertEqual(await self.lose(30, 10), (0, 0, 0, 0))

    async def test_pointsinfo_lists_what_costs_points(self):
        await self.begin()
        reply = await self.client.request({"method": "get", "get": {"type": "points"}})
        losses = next(group for group in reply["data"]["groups"] if group["group"] == "losses")
        self.assertEqual({line["label"]: line["value"] for line in losses["lines"]}, {
            "Being infected": "-1", "A boss wipes the humans": "-1", "A boss they usually beat does": "-2",
            "The humans win and you were a Mother Zombie": "-1", "Leaving as a Mother Zombie": "-5",
            "The most in a round": "-5", "Nobody loses any below": "1500 points"})
        for key, value in (("human_wins", 30), ("zombie_wins", 10)):
            self.entities.set_entity_stat("map", "ze_test", key, "absolute", value)
        reply = await self.client.request({"method": "get", "get": {"type": "points"}})
        losses = next(group for group in reply["data"]["groups"] if group["group"] == "losses")
        self.assertIn({"label": "The humans lose the round, on this easy map", "value": "-2"}, losses["lines"])
