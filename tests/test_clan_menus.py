"""
Five clans of six to nine players each, asked the way !clans and !clan ask (pulsestats_commands.sp).

Every player's !clan is their own clan with exactly its players, best first; !clans ranks the five by what their
players did together, and the place each clan has in it is the place its own page says. Nothing of one clan leaks
into another, and every reply stays far below what the core plugin forwards to a command (PS_FORWARD_MAX).
"""
import json
import random

from pulsestats.Constants import STEAM_GROUP_ID64_BASE
from tests.test_integration import death
from tests.test_web_api import WebBase

SIZES = (6, 6, 7, 8, 9)
CLAN_NAMES = ("Elite Snipers Of The Night [EU] ★", "Les Fous du Dust2", "Ωmega Squad", "x",
              "龍" * 64)                     # a Steam group's 64 characters, 192 bytes
FORWARD_MAX = 256 * 1024


def gid(index):
    return str(STEAM_GROUP_ID64_BASE + 100 + index)


class FakeGroups:
    async def details(self, group):
        index = int(group) - STEAM_GROUP_ID64_BASE - 100
        return {"name": CLAN_NAMES[index], "url": f"https://steamcommunity.com/groups/clan{index}",
                "avatar": "https://avatars.example/g.jpg", "members": "3"}


class ManyClansTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.handler.steam_groups = FakeGroups()
        self.game = await self.client()
        self.clan_of = {}
        unique_id, userid = 76561198000001000, 1
        for clan, size in enumerate(SIZES):
            for number in range(size):
                unique_id, userid = unique_id + 1, userid + 1
                reply = await self.game.request({"method": "push", "push": {
                    "type": "player", "action": "connect", "player": {
                        "unique_id": str(unique_id), "name": f"Clan{clan} Player{number} ★", "userid": userid,
                        "ip": "1.2.3.4", "clan_id": str(100 + clan)}}})
                self.assertTrue(reply["success"], reply)
                self.clan_of[str(unique_id)] = clan
        tasks = list(self.server.player_manager._avatar_tasks)
        while tasks:
            for task in tasks:
                await task
            tasks = [task for task in self.server.player_manager._avatar_tasks if not task.done()]
        players = sorted(self.clan_of)
        pick = random.Random(7)
        events = []
        for seq in range(1, 301):
            attacker, victim = pick.sample(players, 2)
            events.append(death(seq, attacker, victim, weapon=pick.choice(["ak47", "m4a1", "awp", "deagle"])))
        for start in range(0, len(events), 50):
            self.assertTrue((await self.game.push_events(*events[start:start + 50]))["success"])
        await self.server.flush()

    async def get(self, **body):
        reply = await self.game.request({"method": "get", "get": body})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    async def test_clans_ranks_the_five_by_what_their_players_did_together(self):
        data = await self.get(type="groups", entity_type="clan", limit=10)
        rows = data["rows"]
        self.assertEqual(data["total"], 5)
        self.assertEqual(sorted(row["target_name"] for row in rows), sorted(gid(i) for i in range(5)))
        self.assertEqual([row["value"] for row in rows], sorted((row["value"] for row in rows), reverse=True))
        self.assertEqual({row["target_name"]: row["members"] for row in rows}, {gid(i): SIZES[i] for i in range(5)})
        self.assertEqual({row["target_name"]: row["name"] for row in rows}, {gid(i): CLAN_NAMES[i] for i in range(5)})

    async def test_every_players_clan_is_their_own_and_only_its_players(self):
        places = {row["target_name"]: index + 1
                  for index, row in enumerate((await self.get(type="groups", entity_type="clan", limit=10))["rows"])}
        for player, clan in self.clan_of.items():
            with self.subTest(player=player):
                data = await self.get(type="group", entity_type="clan", player=player, members_limit=100,
                                      admin=False, viewer_id=player)
                mates = sorted(p for p, c in self.clan_of.items() if c == clan)
                listed = data["members_list"]
                self.assertEqual(data["target_name"], gid(clan))
                self.assertEqual(sorted(row["target_name"] for row in listed), mates)
                self.assertEqual(data["members"], len(mates))
                self.assertEqual([row["value"] for row in listed],
                                 sorted((row["value"] for row in listed), reverse=True))
                self.assertEqual((data["position"], data["total"]), (places[gid(clan)], 5))

    async def test_a_clan_opened_from_clans_is_the_same_clan_and_fits_a_command(self):
        for clan in range(5):
            with self.subTest(clan=clan):
                reply = await self.game.request({"method": "get", "get": {
                    "type": "group", "entity_type": "clan", "target_name": gid(clan), "members_limit": 100,
                    "admin": False}})
                self.assertTrue(reply["success"], reply)
                data = reply["data"]
                self.assertEqual(data["members"], SIZES[clan])
                self.assertEqual(len(data["members_list"]), SIZES[clan])
                self.assertTrue(data["stats"])
                kills = next(row for row in data["stats"] if row["stat_key"] == "kills")
                self.assertAlmostEqual(kills["average"], kills["value"] / SIZES[clan])
                self.assertLess(len(json.dumps(reply, ensure_ascii=False).encode()), FORWARD_MAX // 4)
