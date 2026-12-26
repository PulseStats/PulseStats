"""
#215: who won a round is worked out by the daemon from ONE event, with a `for` loop over the online players.

games/css_ze.json: the plugin pushes one round_end (winner "humans" / "zombies" / "none"), and two server stats
loop over `server.online_players`: `round_winners` gives everyone alive on the winning side their `human_wins` /
`zombie_wins`, `small_team_winners` counts them first and, when they are 1, 2 or 3, gives each one the solo, duo
or trio win as well.

games/css_default.json: a team reward (cts_win, bomb_defused...) is pushed once, naming the team, and the team's
`rewarded_players` stat gives each of its online players the skill - instead of one more copy of the event per
player, which is what pulsestats_css did before 1.1.3.
"""
import unittest

from pulsestats.core.Config import Config
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from pulsestats.utils.packfile import read_pack
from tests.MemoryRepository import MemoryRepository
from tests.test_integration import A, B, C, ROOT, ZE_CONFIG, FakeGameServer

D, E, F = "76561198000000004", "76561198000000005", "76561198000000006"
ZE_WIN_STATS = [f"{side}_{size}wins" for side in ("human", "zombie") for size in ("", "solo_", "duo_", "trio_")]


class PackBase(unittest.IsolatedAsyncioTestCase):
    """A daemon with a shipped pack installed the way the defaults import does it, its entities seeded."""
    PACK_FILE = None
    PERIODS = False         # the pack's period types too (a round opens a period), as a clone of the defaults has them

    async def asyncSetUp(self):
        self.pack = read_pack(ROOT / "games" / self.PACK_FILE)
        repo = MemoryRepository()
        repo.server_config.setdefault(1, {**self.pack.get("server_config", {}), **ZE_CONFIG})
        for row in self.pack.get("period_types", []) if self.PERIODS else []:
            repo.period_types.append({"server_id": 1, "open_event": None, "close_event": None, "scope_role": None,
                                      "interval_days": None, "is_active": True, "level": None, **row})
        handler = PulseStatsHandler(Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}}),
                                    repository=repo)
        await handler.start()
        self.addAsyncCleanup(handler.shutdown)
        self.server = handler.server_manager.get_server_by_id(1)
        await self.server.apply_schema_bundle(self.pack)
        entity_manager = self.server.entity_manager
        for item in self.pack.get("entities", []):
            await entity_manager.declare_entity(entity_manager.get_entity_type(code=item["entity_type"]),
                                                item["target_name"])
        self.c = await FakeGameServer.connect(handler.server.bound_port)
        self.addAsyncCleanup(self.c.close)
        self.seq = 0

    async def push(self, name, **data):
        self.seq += 1
        reply = await self.c.push_events({"name": name, "seq": self.seq, "data": data})
        self.assertTrue(reply["success"], reply)
        return reply

    async def join(self, unique_id, team, alive=True):
        await self.c.connect_player(unique_id, f"p{unique_id[-2:]}", userid=int(unique_id[-2:]))
        await self.push("player_team", player=unique_id, team=team, oldteam="none")
        await self.set_alive(unique_id, alive)

    async def set_alive(self, unique_id, alive):
        reply = await self.c.request({"method": "push", "push": {
            "type": "player", "action": "alive", "player": {"unique_id": unique_id, "alive": alive}}})
        self.assertTrue(reply["success"], reply)

    def stat(self, entity_type, target, key):
        entity = self.server.entity_manager.get_entity_type(code=entity_type).get_entity_by_targetname(target)
        return entity.get_stat_value(key)

    def logged(self, name):
        type_id = self.server.event_manager.get_event_by_name(name).id
        return [event for event in self.server.event_buffer if event.event_type_id == type_id]


class PeriodsKeepTheWins:
    """
    A win counts in a round, a map, a day and a week only when the periods keep its stat (PeriodManager.tracks: its
    `period_tracked`, else whether it is ranked). The humans' wins are ranked, the zombies' solo, duo and trio wins
    were neither: the players' totals had them, every period had none, and on a Zombie:Reloaded server six days of
    round periods showed 0 of the ~540 the rounds' rosters gave.
    """

    async def test_every_win_stat_is_kept_by_the_periods(self):
        stats = self.server.entity_manager.get_entity_type(code="player").stats
        self.assertEqual([key for key in ZE_WIN_STATS if key not in stats], [])
        self.assertEqual([key for key in ZE_WIN_STATS if not self.server.period_manager.tracks(stats[key])], [])

    async def test_a_round_the_zombies_won_as_a_duo_counts_in_the_round(self):
        await self.push("map_start", map="zm_test")
        await self.push("round_start", map="zm_test")
        round_period = self.server.period_manager.open["round"]
        await self.join(A, "zombies")
        await self.join(B, "zombies")
        await self.join(C, "humans", alive=False)

        await self.push("round_end", winner="zombies", team="zombies", map="zm_test")

        stats = self.server.entity_manager.get_entity_type(code="player").stats
        for player in (A, B):
            entity = self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(player)
            with self.subTest(player=player):
                self.assertEqual(self.stat("player", player, "zombie_duo_wins"), 1)
                self.assertEqual(round_period.counters.get((entity.id, stats["zombie_wins"].id)), 1.0)
                self.assertEqual(round_period.counters.get((entity.id, stats["zombie_duo_wins"].id)), 1.0)


class ZombieRoundWinsInPeriodsTests(PeriodsKeepTheWins, PackBase):
    PACK_FILE = "css_zombie.json"
    PERIODS = True


class ZombieEscapeRoundWinsInPeriodsTests(PeriodsKeepTheWins, PackBase):
    PACK_FILE = "css_ze.json"
    PERIODS = True


class ZombieEscapeRoundWinsTests(PackBase):
    PACK_FILE = "css_ze.json"

    def wins(self, *players):
        """{player: {stat: value}} of the win stats that are not 0, so a test says only what it expects."""
        out = {}
        for player in players:
            values = {key: self.stat("player", player, key) for key in ZE_WIN_STATS}
            out[player] = {key: value for key, value in values.items() if value}
        return out

    async def test_a_humans_win_gives_each_alive_human_one_win_from_one_event(self):
        for player in (A, B, C, D):
            await self.join(player, "humans")
        await self.join(E, "humans", alive=False)       # a human who died during the round did not win it
        await self.join(F, "zombies")

        await self.push("round_end", winner="humans", team="humans")

        self.assertEqual(len(self.logged("round_end")), 1)
        self.assertEqual(self.wins(A, B, C, D, E, F), {**{p: {"human_wins": 1} for p in (A, B, C, D)}, E: {}, F: {}})
        self.assertEqual(self.stat("server", self.server.short_name, "round_winners"), 4)
        self.assertEqual(self.stat("server", self.server.short_name, "small_team_winners"), 0)  # 4 is not a small team

        await self.push("round_end", winner="humans", team="humans")
        self.assertEqual([self.stat("player", p, "human_wins") for p in (A, B, C, D)], [2, 2, 2, 2])

    async def test_a_survivor_still_wins_after_the_connection_dropped(self):
        """The plugin announces them again, alive: it pushes a change only, and none is coming until they die."""
        for player in (A, B):
            await self.join(player, "humans")
        await self.join(C, "zombies")
        await self.server.player_manager.clear()          # the daemon restarted, or the link went down
        for player, team, alive in ((A, "humans", True), (B, "humans", False), (C, "zombies", True)):
            reply = await self.c.request({"method": "push", "push": {
                "type": "player", "action": "connect", "player": {
                    "unique_id": player, "name": "p", "userid": int(player[-2:]), "resumed": True, "alive": alive}}})
            self.assertTrue(reply["success"], reply)
            await self.push("player_team", player=player, team=team, oldteam="none")

        await self.push("round_end", winner="humans", team="humans")

        self.assertEqual([self.stat("player", p, "human_wins") for p in (A, B)], [1, 0])

    async def test_how_many_humans_won_says_solo_duo_or_trio(self):
        for player in (A, B, C, D):
            await self.join(player, "humans")
        await self.join(E, "zombies")
        expected = {p: {} for p in (A, B, C, D)}
        # (who is still alive when the humans win, the stat each of them gets on top of human_wins)
        for alive, size in (((A,), "solo"), ((A, B), "duo"), ((A, B, C), "trio"), ((A, B, C, D), None)):
            with self.subTest(alive=len(alive)):
                for player in (A, B, C, D):
                    await self.set_alive(player, player in alive)
                await self.push("round_end", winner="humans", team="humans")
                for player in alive:
                    expected[player]["human_wins"] = expected[player].get("human_wins", 0) + 1
                    if size:
                        key = f"human_{size}_wins"
                        expected[player][key] = expected[player].get(key, 0) + 1
                self.assertEqual(self.wins(A, B, C, D), expected)
        self.assertEqual(self.wins(E), {E: {}})
        self.assertEqual(self.stat("server", self.server.short_name, "round_winners"), 1 + 2 + 3 + 4)
        self.assertEqual(self.stat("server", self.server.short_name, "small_team_winners"), 1 + 2 + 3)
        self.assertEqual(len(self.logged("round_end")), 4)

    async def test_below_min_players_nobody_gets_a_solo_duo_or_trio_win(self):
        """
        MinPlayers pauses the stats, and round_end is not one of the events that ignore it (only the boss fights
        are, #254): on a server below the minimum a round still ends, is still logged, and gives no win - a solo,
        duo or trio win least of all. At the minimum they count again.
        """
        for player in (A, B, C, D):
            await self.join(player, "humans")
        await self.join(E, "zombies")
        self.assertFalse(self.server.event_manager.get_event_by_name("round_end").ignore_min_players)
        self.server.config.set_override("MinPlayers", 10)
        self.assertEqual(self.server.min_players_state(), (False, 5, 10))
        for alive in ((A,), (A, B), (A, B, C)):
            for player in (A, B, C, D):
                await self.set_alive(player, player in alive)
            await self.push("round_end", winner="humans", team="humans")
        for player in (A, B, C, D):
            await self.set_alive(player, False)
        await self.push("round_end", winner="zombies", team="zombies")      # E, the only zombie alive: a solo
        self.assertEqual(self.wins(A, B, C, D, E), {player: {} for player in (A, B, C, D, E)})
        self.assertEqual(self.stat("server", self.server.short_name, "small_team_winners"), 0)
        self.assertEqual(len(self.logged("round_end")), 4)                    # logged all the same

        self.server.config.set_override("MinPlayers", 5)
        for player in (A, B, C, D):
            await self.set_alive(player, player == A)
        await self.push("round_end", winner="humans", team="humans")
        self.assertEqual(self.wins(A), {A: {"human_wins": 1, "human_solo_wins": 1}})

    async def test_zombies_win_the_same_way(self):
        await self.join(A, "zombies")
        await self.join(B, "zombies")
        await self.join(C, "zombies", alive=False)
        await self.join(D, "humans", alive=False)       # infected or killed: the round is the zombies'

        await self.push("round_end", winner="zombies", team="zombies")

        self.assertEqual(self.wins(A, B, C, D), {A: {"zombie_wins": 1, "zombie_duo_wins": 1},
                                                 B: {"zombie_wins": 1, "zombie_duo_wins": 1}, C: {}, D: {}})

    async def test_the_mother_zombies_get_points_when_the_zombies_win(self):
        """Every Mother Zombie of the round, alive or not at the end: dying does not clear round_mz."""
        self.server.config.set_override("css_zescape.crowd_full_players", 0)  # paid in full (test_ze_scoring has the rest)
        await self.join(A, "zombies")
        await self.join(B, "zombies")
        await self.join(C, "zombies")
        await self.join(D, "humans", alive=False)
        await self.push("player_infect", victim=A, mother=True)
        await self.push("player_infect", victim=B, mother=True)
        await self.push("player_infect", victim=C, mother=False)
        await self.push("player_death", victim=B, attacker=D, weapon="p90")    # killed, still a Mother Zombie
        await self.set_alive(B, False)
        points = self.server.config.get("css_zescape.mother_zombie_win_points")
        before = {p: self.stat("player", p, "skill") for p in (A, B, C)}
        self.c.notified.clear()

        await self.push("round_end", winner="zombies", team="zombies")

        self.assertEqual({p: self.stat("player", p, "mother_zombie_wins") for p in (A, B, C)}, {A: 1, B: 1, C: 0})
        self.assertEqual({p: self.stat("player", p, "skill") - before[p] for p in (A, B, C)},
                         {A: points, B: points, C: 0})
        self.assertEqual(self.stat("server", self.server.short_name, "mother_zombie_winners"), 2)
        told = [n for notify in self.c.notified for n in notify["notifications"] if "Mother Zombie" in n["message"]]
        self.assertEqual(len(told), 2)
        # what they got, and their points after it
        for item in told:
            with self.subTest(player=item["target_name"]):
                self.assertIn(f"You got {{yellow}}{points} points{{default}} "
                              f"({self.stat('player', item['target_name'], 'skill'):,})", item["message"])

    async def test_no_mother_zombie_points_when_the_humans_win_or_from_last_round(self):
        await self.join(A, "zombies")
        await self.join(B, "humans")
        await self.push("player_infect", victim=A, mother=True)
        await self.push("round_end", winner="humans", team="humans")
        self.assertEqual(self.stat("player", A, "mother_zombie_wins"), 0)

        await self.push("round_start")              # a new round: last round's Mother Zombie is not this one's
        await self.push("round_end", winner="zombies", team="zombies")
        self.assertEqual(self.stat("player", A, "mother_zombie_wins"), 0)

    async def test_round_mz_is_cleared_by_a_new_round_and_by_leaving(self):
        await self.join(A, "zombies")
        await self.join(B, "zombies")
        await self.push("player_infect", victim=A, mother=True)
        await self.push("player_infect", victim=B, mother=True)
        info = lambda p: self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(p) \
            .get_info_value("round_mz")
        self.assertEqual((info(A), info(B)), (True, True))

        reply = await self.c.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": B}}})
        self.assertTrue(reply["success"], reply)
        self.assertIs(info(B), False)

        await self.push("round_start")
        self.assertIs(info(A), False)

    async def test_the_side_is_the_one_they_are_on_when_the_round_ends(self):
        """A human infected during the round is on the zombies when it ends: their team is what is read."""
        await self.join(A, "humans")
        await self.join(B, "humans")
        await self.push("player_team", player=B, team="zombies", oldteam="humans")

        await self.push("round_end", winner="humans", team="humans")

        self.assertEqual(self.wins(A, B), {A: {"human_wins": 1, "human_solo_wins": 1}, B: {}})

    async def test_a_round_nobody_won_or_nobody_alive_won_gives_nothing_and_fails_nothing(self):
        await self.join(A, "humans")
        await self.join(B, "zombies", alive=False)
        with self.assertNoLogs(level="WARNING"):
            await self.push("round_end", winner="none")
            await self.push("round_end", winner="zombies", team="zombies")    # no zombie alive to credit
        self.assertEqual(self.wins(A, B), {A: {}, B: {}})
        self.assertEqual(self.stat("server", self.server.short_name, "rounds_played"), 2)

    async def test_a_round_with_nobody_online_fails_nothing(self):
        """A bots-only round (bots are not online players without IncludeBotsPlayers): the loops have no item."""
        with self.assertNoLogs(level="WARNING"):
            await self.push("round_end", winner="humans", team="humans")
        self.assertEqual(self.stat("server", self.server.short_name, "rounds_played"), 1)

    def test_the_pack_has_no_per_player_win_event(self):
        """
        The wins come from round_end and nowhere else: no event a plugin would push once per winner.

        `boss_win` is a win of a different kind - the boss wiped the humans (#225) - and it is pushed once,
        naming the boss and the zombies: what makes an event "per player" is a player role, so that is what is
        checked rather than the word in its name.
        """
        for event in self.pack["events"]:
            if "win" not in event["event_name"]:
                continue
            with self.subTest(event=event["event_name"]):
                players = [key for key, code in (event.get("roles") or {}).items() if code == "player"]
                self.assertEqual(players, [], "a win event with a player role is one push per winner")
        for stat in self.pack["stats"]:
            # the players' only: a map counts its own rounds won, one event for one map
            if stat["entity_type"] == "player" and stat["stat_key"] in ZE_WIN_STATS:
                with self.subTest(stat=stat["stat_key"]):
                    self.assertNotIn("events", stat["value_config"])


class CssTeamRewardTests(PackBase):
    PACK_FILE = "css_default.json"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.join(A, "ct")
        await self.join(B, "ct", alive=False)           # CS:S rewards the whole team, the dead included
        await self.join(C, "t")
        self.skill = {p: self.stat("player", p, "skill") for p in (A, B, C)}

    def gained(self):
        return {p: self.stat("player", p, "skill") - self.skill[p] for p in (A, B, C)}

    async def test_one_team_event_gives_every_player_of_the_team_the_skill(self):
        team_points = self.stat("team", "ct", "team_points")
        await self.push("cts_win", team="ct")
        self.assertEqual(self.gained(), {A: 2, B: 2, C: 0})
        self.assertEqual(self.stat("team", "ct", "rewarded_players"), 2)
        self.assertEqual(self.stat("team", "ct", "team_points"), team_points + 2)   # the team's own reward is as before
        self.assertEqual(len(self.logged("cts_win")), 1)

        await self.push("target_bombed", team="t")
        self.assertEqual(self.gained(), {A: 2, B: 2, C: 5})
        self.assertEqual(self.stat("team", "t", "rewarded_players"), 1)

    async def test_each_player_is_told_what_they_got_and_their_points_now(self):
        """"You got 2 points (1,002) for winning the round": the reward, then their points after it."""
        self.c.notified.clear()
        await self.push("cts_win", team="ct")
        told = {n["target_name"]: n["message"] for notify in self.c.notified for n in notify["notifications"]
                if n["recipient"] != "broadcast"}
        for player in (A, B):
            with self.subTest(player=player):
                now = f"{self.stat('player', player, 'skill'):,}"
                self.assertEqual(told[player], f"{self.server.config.get('ChatTag')} You got {{olive}}2 points{{default}} "
                                               f"({now}) for winning the round.")
        self.assertNotIn(C, told)

    async def test_an_older_plugins_per_player_copies_give_nothing_twice(self):
        """pulsestats_css 1.1.2 pushed the team event AND one copy per player (attacker, no team): both still parse."""
        await self.push("cts_win", team="ct")
        for player in (A, B):
            await self.push("cts_win", attacker=player)
        self.assertEqual(self.gained(), {A: 2, B: 2, C: 0})
        self.assertEqual(len(self.logged("cts_win")), 3)
