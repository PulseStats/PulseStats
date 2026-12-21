"""
A round that ended too fast does not count (MinRoundSeconds, 120 by default).

Its outcome - round_end and the wins, MVPs and podiums sent with it (MinRoundEvents) - is logged, but the stat
rules of those events do not run, and the chat is told once (MinRoundAnnounce, MinRoundMessage). The round is
measured from the round_start the daemon saw; a round whose start it did not see counts.
"""
from __future__ import annotations

import re
import time
import unittest

from pulsestats.core.Config import Config
from pulsestats.resolvers.ValueResolver import is_color_token
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer

ALICE = "76561198000000001"


def plain(message: str) -> str:
    return re.sub(r"\{([^{}]*)\}", lambda match: "" if is_color_token(match.group(1)) else match.group(0), message)


class MinRoundSecondsTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, **config):
        self.handler, _repo = await start_pack_server(load_pack("css_default.json"), config)
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.client.close)
        self.assertTrue((await self.client.connect_player(ALICE, "Alice", userid=11))["success"])
        self.seq = 0
        self.t0 = int(time.time()) - 3600
        await self.push("map_start", 0, map="de_dust2")

    async def push(self, name, at, **data):
        self.seq += 1
        reply = await self.client.push_events({"name": name, "seq": self.seq, "time": self.t0 + at, "data": data})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["errors"], [], name)

    async def round(self, start, lasted, winner="CT"):
        if start is not None:
            await self.push("round_start", start)
        end = (start or 0) + lasted
        await self.push("round_end", end, winner=winner, team=winner)
        await self.push("cts_win" if winner == "CT" else "terrorists_win", end, team=winner)

    def rounds(self):
        return self.server.entity.get_stat_value("rounds_played")

    def team_wins(self, team="CT"):
        entity = self.server.entity_manager.get_entity_type(code="team").get_entity_by_targetname(team)
        return entity.get_stat_value("round_wins") if entity is not None else 0

    def said(self):
        return [plain(item["message"]) for notify in self.client.notified for item in notify.get("notifications") or []
                if "does not count" in item["message"]]

    async def test_the_default_is_two_minutes(self):
        self.assertEqual(Config.flat_defaults()["ServerConfig_Default.MinRoundSeconds"], 120)

    async def test_a_round_too_short_counts_nothing_and_says_so_once(self):
        await self.start(ChatTag="[PS]")
        before = (self.rounds(), self.team_wins())
        await self.round(10, 45)                          # 0:45 < 2:00
        self.assertEqual((self.rounds(), self.team_wins()), before)
        self.assertEqual(self.said(), ["[PS] This round lasted 0:45: shorter than 2:00, it does not count."])
        await self.round(100, 130)                        # 2:10: counts
        self.assertEqual((self.rounds(), self.team_wins()), (before[0] + 1, before[1] + 1))
        self.assertEqual(len(self.said()), 1)

    async def test_the_outcome_sent_a_moment_after_a_short_round_end_counts_nothing_either(self):
        await self.start()
        before = self.team_wins()
        await self.push("round_start", 10)
        await self.push("round_end", 129, winner="CT", team="CT")     # 1:59
        await self.push("cts_win", 131, team="CT")                    # 2:01, but of the same short round
        self.assertEqual(self.team_wins(), before)

    async def test_a_round_whose_start_was_not_seen_counts(self):
        await self.start()
        before = self.rounds()
        await self.round(None, 5)                         # the map started, no round_start came
        self.assertEqual(self.rounds(), before + 1)

    async def test_zero_turns_it_off_and_the_announcement_can_be_silenced(self):
        await self.start(MinRoundSeconds=0)
        before = self.rounds()
        await self.round(10, 5)
        self.assertEqual(self.rounds(), before + 1)
        await self.handler.shutdown()
        await self.start(MinRoundAnnounce=False)
        before = self.rounds()
        await self.round(10, 5)
        self.assertEqual((self.rounds(), self.said()), (before, []))
