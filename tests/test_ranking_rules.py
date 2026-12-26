"""
The players' ranking leaves out the bots (ServerConfig_Default.RankingShowBots, off) and the players not seen for
RankingInactiveDays days (90): from the players page, the Ranking tab, `!top`, and from every rank number - a profile's
rank, `!rank` - so nobody is ranked behind a bot or behind somebody who left months ago. A search still finds them.
"""
from datetime import timedelta

from pulsestats.core.Repository import RankingRules
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, C, death  # noqa: F401 (death builds the kills)
from tests.test_web_api import WebBase

PLAYERS = "/api/servers/test1/players"
BOT = "BOT_Kevin"


class RankingRulesTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.connect_player(C, "Carol", 3)
        await self.game.push_events(death(4, C, B), death(5, C, A), death(6, A, B))
        # a bot (as #300's tests make one) with the most kills of all: Carol 2, Alice 1, Bob 0
        player_type = self.server.entity_manager.player_entity_type
        bot = await self.server.entity_manager.get_or_create_entity(player_type, BOT)
        bot.set_stat_value("kills", 50)
        await self.server.flush()
        # a bot a server counts (IncludeBotsPlayers) has its player row, as everybody does
        self.repo.players.setdefault(bot.id, {"current_name": "Kevin", "last_seen": utcnow(), "hide_rank": False,
                                             "hide_profile": False})

    def entity_id(self, target):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).id

    def away(self, target, days):
        self.repo.players[self.entity_id(target)]["last_seen"] = utcnow() - timedelta(days=days)

    async def ranking(self, **params):
        payload = (await self.web.get(PLAYERS, sort="stat", stat="kills", **params)).json()
        return [row["target_name"] for row in payload["items"]], payload

    async def test_the_bots_are_left_out_unless_the_server_shows_them(self):
        names, payload = await self.ranking()
        self.assertNotIn(BOT, names)
        self.assertTrue(payload["ranking_rules"]["hide_bots"])
        self.assertEqual(payload["ranking_rules"]["inactive_days"], 90)
        self.assertIn(BOT, (await self.ranking(bots="with"))[0])      # asked for: there they are
        self.server.config.set_override("RankingShowBots", True)
        self.assertIn(BOT, (await self.ranking())[0])

    async def test_who_is_kept_out_of_the_leaderboards_is_not_on_the_players_page(self):
        self.repo.players[self.entity_id(C)]["hide_rank"] = True                     # Carol, who would be first
        names, payload = await self.ranking()
        self.assertEqual((names, payload["total"]), ([A, B], 2))
        for asked in ({"sort": "last_seen"}, {"sort": "name"}, {"search": "Carol"}, {"online": "true"},
                      {"sort": "stat", "stat": "kpd"}):
            page = (await self.web.get(PLAYERS, **asked)).json()
            self.assertNotIn(C, [row["target_name"] for row in page["items"]], asked)
        listed = (await self.web.get("/api/servers/test1/entity-types/player/entities")).json()
        self.assertNotIn(C, [row["target_name"] for row in listed["items"]])
        found = await self.web.get(PLAYERS, sort="stat", stat="kills", around=C)
        self.assertEqual(found.status, 404)
        self.assertEqual((await self.web.get(f"{PLAYERS}/{C}")).status, 200)           # their profile is still public
        admin = await self.as_admin()                                                  # staff sees them, marked
        page = (await admin.get(PLAYERS, sort="stat", stat="kills")).json()
        self.assertEqual([(row["target_name"], row["hide_rank"]) for row in page["items"]][0], (C, True))

    async def test_nobody_is_ranked_behind_a_bot(self):
        leaderboard = (await self.web.get("/api/servers/test1/entity-types/player/leaderboard", stat="kills")).json()
        self.assertNotIn(BOT, [row["target_name"] for row in leaderboard["items"]])
        self.assertEqual(leaderboard["items"][0]["rank"], 1)
        rules = self.server.ranking_rules()
        kills = self.server.entity_manager.player_entity_type.stats["kills"]
        carol_kills = self.server.entity_manager.player_entity_type.get_entity_by_targetname(C).get_stat_value("kills")
        # Carol has the most kills after the bot: first, not second
        self.assertEqual(self.repo.stat_rank(kills.id, kills.stat_type, carol_kills, self.entity_id(C), True, rules), 1)
        self.assertEqual(self.repo.stat_rank(kills.id, kills.stat_type, carol_kills, self.entity_id(C)), 2)

    async def test_a_player_away_too_long_is_found_by_a_search_but_not_ranked(self):
        self.away(C, 120)
        names, _payload = await self.ranking()
        self.assertNotIn(C, names)
        found = (await self.web.get(PLAYERS, search="Carol")).json()["items"]
        self.assertEqual([row["target_name"] for row in found], [C])
        self.assertFalse(found[0]["ranked"])
        profile = (await self.web.get(f"{PLAYERS}/{C}")).json()
        self.assertIsNone(profile["rank"]["position"])
        self.assertTrue(profile["rank"]["not_ranked"])
        # ...and is in nobody's way: Alice moves up to Carol's place
        alice = (await self.web.get(f"{PLAYERS}/{A}")).json()
        self.assertFalse(alice["rank"]["not_ranked"])

    async def test_a_player_back_after_too_long_is_ranked_again_in_game(self):
        # Carol last played 120 days ago, and her entity has left the daemon's cache since (OFFLINE_PLAYER_TTL)
        await self.game.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                            "player": {"unique_id": C}}})
        await self.server.flush()
        self.away(C, 120)
        player_type = self.server.entity_manager.player_entity_type
        player_type.remove_entity(player_type.get_entity_by_targetname(C))
        await self.game.connect_player(C, "Carol", 7)                 # she is back, and playing
        rank = (await self.game.request({"method": "get", "get": {"type": "rank", "entity_type": "player",
                                                                  "target_name": C, "stat_key": "kills"}}))["data"]
        self.assertFalse(rank["hidden"])
        self.assertEqual(rank["position"], 1)                         # what her profile on the website says
        profile = (await self.web.get(f"{PLAYERS}/{C}")).json()
        self.assertEqual(profile["rank"]["position"], 1)

    async def test_zero_days_keeps_everybody(self):
        self.away(C, 400)
        self.server.config.set_override("RankingInactiveDays", 0)
        self.assertIn(C, (await self.ranking())[0])

    def test_the_rules_in_memory(self):
        rules = RankingRules(hide_bots=True, active_since=utcnow() - timedelta(days=90))
        self.assertFalse(rules.keeps("BOT", None))
        self.assertFalse(rules.keeps(A, utcnow() - timedelta(days=100)))
        self.assertTrue(rules.keeps(A, utcnow() - timedelta(days=10)))
        self.assertTrue(rules.keeps(A, None))                      # nothing says they went away
        self.assertTrue(rules.keeps("BOT", None, is_player=False))
