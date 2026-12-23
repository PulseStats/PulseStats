"""
A badge earned is announced (#779): the milestone of the ladder.

The player's `badge` info is worked out from their stats (`value_config.from_stats`), and its own `notification`
(the same object a stat's is) is sent when an event's changes earn them a higher one: "Alice just earned the Soldier
badge!", once. One lost, or one worked out again when a player connects, is not announced; nor is anything with
MilestoneAnnounce off. The points have no milestone of their own any more.
"""
from __future__ import annotations

import re
import unittest

from pulsestats.resolvers.ValueResolver import is_color_token
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer

ALICE, BOB = "76561198000000001", "76561198000000002"


def plain(message: str) -> str:
    return re.sub(r"\{([^{}]*)\}", lambda match: "" if is_color_token(match.group(1)) else match.group(0), message)


class BadgeAnnouncementTests(unittest.IsolatedAsyncioTestCase):
    PACK = "source_default.json"

    async def start(self, **config):
        self.handler, _repo = await start_pack_server(load_pack(self.PACK), config)
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        em = self.server.entity_manager
        # the pack's first three badges as an import gives them (the test server declares the entities bare), the
        # second one kill away and the third out of reach
        for target, name, order, needed in (("recruit", "Recruit", 1, 0), ("soldier", "Soldier", 2, 1001),
                                            ("veteran", "Veteran", 3, 10 ** 9)):
            em.set_entity_info("badge", target, "name", "absolute", name)
            em.set_entity_info("badge", target, "order", "absolute", order)
            em.set_entity_info("badge", target, "needed", "absolute", needed)
        self.client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.client.close)
        self.messages: list[str] = []
        for userid, (steam, name) in enumerate(((ALICE, "Alice"), (BOB, "Bob")), start=11):
            reply = await self.client.connect_player(steam, name, userid=userid)
            self.assertTrue(reply["success"], reply)
        self.seq = 0

    async def kill(self, attacker, victim):
        self.seq += 1
        reply = await self.client.push_events({"name": "player_death", "seq": self.seq, "data": {
            "attacker": attacker, "victim": victim, "weapon": "pistol", "headshot": False, "map": "dm_lockdown"}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["errors"], [])

    def said(self) -> list[str]:
        return [plain(item["message"]) for notify in self.client.notified
                for item in notify.get("notifications") or []]

    def badge(self, steam):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(steam).get_info_value("badge")

    async def test_a_badge_earned_is_announced_once(self):
        await self.start()
        self.assertEqual((self.badge(ALICE), self.badge(BOB)), ("recruit", "recruit"))
        self.assertFalse([m for m in self.said() if "badge" in m])      # the first one, at a connection: nothing
        await self.kill(ALICE, BOB)                                     # Soldier (1001) is one kill away
        alice = self.server.entity_manager.player_entity_type.get_entity_by_targetname(ALICE)
        points = alice.get_stat_value("skill")
        await self.kill(ALICE, BOB)
        self.assertEqual(self.badge(ALICE), "soldier")
        earned = [m for m in self.said() if "badge" in m]
        self.assertEqual(len(earned), 1, earned)
        self.assertIn("Alice just earned the Soldier badge!", earned[0])
        # ...and the points that took her there, in parentheses
        self.assertIn(f"badge! ({points:,} points)", earned[0])
        # the points themselves are not announced any more
        self.assertFalse([m for m in self.said() if "skill of" in m or "points!" in m])

    async def test_a_badge_lost_is_not_announced(self):
        await self.start()
        await self.kill(ALICE, BOB)
        self.server.entity_manager.set_entity_info("badge", "soldier", "needed", "absolute", 10 ** 8)
        before = len([m for m in self.said() if "badge" in m])
        await self.kill(BOB, ALICE)                                    # Alice goes back to Recruit
        self.assertEqual(self.badge(ALICE), "recruit")
        self.assertEqual(len([m for m in self.said() if "badge" in m]), before)

    async def test_milestone_announce_off_says_nothing(self):
        await self.start(MilestoneAnnounce=False)
        await self.kill(ALICE, BOB)
        self.assertEqual(self.badge(ALICE), "soldier")
        self.assertFalse([m for m in self.said() if "badge" in m])


class ZombieBadgeAnnouncementTests(BadgeAnnouncementTests):
    """css_ze is built on css_default, which declares its own badge: the same announcement."""
    PACK = "css_ze.json"

    async def kill(self, attacker, victim):
        # a zombie killed by a human is points on the zombie packs
        for name, data in (("player_team", {"player": victim, "team": "zombies", "oldteam": "none"}),
                           ("player_team", {"player": attacker, "team": "humans", "oldteam": "none"}),
                           ("player_death", {"attacker": attacker, "victim": victim, "weapon": "p90"})):
            self.seq += 1
            reply = await self.client.push_events({"name": name, "seq": self.seq, "data": data})
            self.assertTrue(reply["success"], reply)
            self.assertEqual(reply["data"]["errors"], [])

    async def test_a_badge_lost_is_not_announced(self):
        self.skipTest("a zombie kill takes no points from the zombie")
