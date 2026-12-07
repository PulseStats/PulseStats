"""
Who MinPlayers counts: `MinPlayersActive` (on by default) and `MinPlayersBot` (off by default).

A server filled up with bots, or with players who are AFK or spectating, is not a server where anybody is playing
against anybody: by default only the humans who are playing count towards `MinPlayers`. The shipped packs say so
at every round start while it holds (`server.counting` in a listener of `round_start`).
"""
import unittest

from tests.test_event_reports import ReportBase
from tests.test_integration import A, B, death

BOT = "BOT"


class WhoCountsTests(ReportBase):
    """A and B are online, both humans, both playing."""

    async def set_state(self, unique_id, state):
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "state", "player": {"unique_id": unique_id, "state": state}}})

    def counting(self):
        return self.server.counting_state()

    async def test_by_default_only_the_humans_who_are_playing_count(self):
        self.server.config.set_overrides({"MinPlayers": 2, "IncludeBotsPlayers": True, "IncludeBotsInvoled": True})
        await self.c.connect_player(BOT, "Bot", userid=13, bot=True)
        self.assertEqual((self.counting()["players"], self.counting()["counted"]), (2, True))

        await self.set_state(B, "afk")
        state = self.counting()
        self.assertEqual((state["players"], state["counted"]), (1, False))   # the bot does not make up for Bob
        await self.c.push_events(death(1, A, BOT))
        self.assertEqual(self.stat("player", A, "kills"), 0)

        await self.set_state(B, "active")
        await self.c.push_events(death(2, A, BOT))
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_a_spectator_does_not_count(self):
        self.server.config.set_overrides({"MinPlayers": 2})
        await self.set_state(B, "spec")
        self.assertFalse(self.counting()["counted"])

    async def test_min_players_active_off_counts_everybody_connected(self):
        self.server.config.set_overrides({"MinPlayers": 2, "MinPlayersActive": False})
        await self.set_state(B, "afk")
        self.assertEqual((self.counting()["players"], self.counting()["counted"]), (2, True))
        self.assertFalse(self.counting()["min_players_active"])

    async def test_min_players_bot_counts_the_bots(self):
        self.server.config.set_overrides({"MinPlayers": 3, "MinPlayersBot": True})
        self.assertFalse(self.counting()["counted"])
        await self.c.connect_player(BOT, "Bot", userid=13, bot=True)     # IncludeBotsPlayers is off: still counted
        self.assertEqual((self.counting()["players"], self.counting()["counted"]), (3, True))
        self.assertTrue(self.counting()["min_players_bot"])

    async def test_going_afk_is_announced_to_the_plugin(self):
        self.server.config.set_overrides({"MinPlayers": 2})
        self.server.remember_counting()
        self.c.counting.clear()
        await self.set_state(B, "afk")
        await self.c.request({"method": "ping"})        # whatever comes after it, so the frame has arrived
        frames = list(self.c.counting)
        self.assertTrue(frames)
        self.assertEqual((frames[-1]["counted"], frames[-1]["players"]), (False, 1))


class RoundStartNoticeTests(ReportBase):
    def sent(self, event_name):
        return [notification for notify in self.c.notified if notify["event"] == event_name
                for notification in notify["notifications"]]

    @staticmethod
    def round_start(seq):
        return {"name": "round_start", "seq": seq, "data": {"map": "de_dust2"}}

    async def test_the_round_start_says_stats_are_paused(self):
        self.server.config.set_override("MinPlayers", 5)
        await self.c.push_events(self.round_start(1))
        [notice] = self.sent("round_start")
        self.assertEqual(notice["recipient"], "broadcast")
        self.assertIn("Stats are paused this round", notice["message"])
        self.assertIn("2/5{default} active players. ", notice["message"])
        self.assertNotIn("{active players}", notice["message"])
        self.assertIn("3{default} more needed", notice["message"])

    async def test_nothing_is_said_while_stats_count(self):
        self.server.config.set_override("MinPlayers", 2)
        await self.c.push_events(self.round_start(1))
        self.assertEqual(self.sent("round_start"), [])

    async def test_the_context_says_how_many_more(self):
        self.server.config.set_override("MinPlayers", 4)
        counting = self.server.to_context()["counting"]
        self.assertEqual((counting["counted"], counting["players"], counting["min_players"], counting["needed"]),
                         (False, 2, 4, 2))


if __name__ == "__main__":
    unittest.main()
