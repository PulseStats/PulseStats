"""
Which stat players are ranked by, and who gets to decide it (#207).

The order is: the server's `main_player_stat` column, the admin's "Ranked by" (the player type's `data.main_stat`),
the pack's `config.MainPlayerStat`, the type's `data.pack_main_stat`, then is_main / the first leaderboard stat. The pack's layer is the one #207 added: ranking
players was a per-server column only, so a pack could say how every other type was ranked (`data.main_stat`) but
not its own players, and a community with eight servers set the same value eight times by hand.
"""
import unittest

from tests.test_integration import A, B, IntegrationBase, death
from tests.test_web_api import WebBase


class MainPlayerStatTests(IntegrationBase):
    @property
    def players(self):
        return self.server.entity_manager.player_entity_type

    def ranked_by(self) -> str | None:
        definition = self.server.main_stat(self.players)
        return definition.stat_key if definition is not None else None

    def choose(self, value):
        """What the pack's server_config does once it is the game's defaults.

        The test server is built like a clone of the defaults, so it already has the pack's value as an override
        row; clearing it is what leaves the game's defaults to answer.
        """
        self.server.config.clear_override("MainPlayerStat")
        self.server.config.set_game_default("MainPlayerStat", value)
        self.server._main_stat_warned.clear()

    async def test_the_pack_decides_when_no_server_does(self):
        self.server.main_player_stat = None
        self.choose("deaths")
        self.assertEqual(self.ranked_by(), "deaths")

    async def test_the_shipped_pack_ranks_players_by_skill(self):
        """
        games/css_default.json says `skill`, so that is the ranking out of the box: !top, the website's default
        leaderboard and the rank a connect announces.

        Without the key it was whichever stat happened to carry `is_main`, which is `kills` - a count of kills
        is a measure of how long somebody has played, and skill is a measure of how well.
        """
        self.assertEqual(self.server.config.get("MainPlayerStat"), "skill")
        self.server.main_player_stat = None
        self.assertEqual(self.ranked_by(), "skill")

    async def test_the_server_column_still_wins(self):
        """An admin's per-server choice is not something a pack may take back."""
        self.choose("skill")
        self.server.main_player_stat = "deaths"
        self.assertEqual(self.ranked_by(), "deaths")

    async def test_a_key_that_names_nothing_rankable_is_skipped_with_one_warning(self):
        self.server.main_player_stat = None
        self.choose("nonsense")
        with self.assertLogs("Server", level="WARNING") as logs:
            first = self.ranked_by()
        self.assertEqual(first, "skill")                      # is_main, the layer below: a fallback, not nothing
        self.assertIn("config.MainPlayerStat", logs.output[0])
        # and not once per leaderboard request
        with self.assertNoLogs("Server", level="WARNING"):
            self.assertEqual(self.ranked_by(), "skill")

    async def test_a_stat_that_is_not_a_leaderboard_stat_is_not_a_ranking(self):
        """Ranking by something no leaderboard can order is the same mistake as naming a stat that is gone."""
        self.server.main_player_stat = None
        unrankable = next(d for d in self.players.stats.values() if not d.is_leaderboard or d.is_derived)
        self.choose(unrankable.stat_key)
        self.assertNotEqual(self.ranked_by(), unrankable.stat_key)
        self.assertEqual(self.ranked_by(), "skill")

    async def test_a_hidden_stat_is_not_a_ranking_whichever_layer_names_it(self):
        """The stat players are ranked by is on every public page, so a hidden one is skipped like a deleted one."""
        self.players.stats["deaths"].is_hidden = True
        self.server.main_player_stat = "deaths"
        self.choose("deaths")
        self.players.data["main_stat"] = "deaths"
        with self.assertLogs("Server", level="WARNING"):
            self.assertEqual(self.ranked_by(), "skill")
        self.players.stats["skill"].is_hidden = True              # the fallback, hidden too: the next visible one
        self.assertFalse(self.server.main_stat(self.players).is_hidden)
        for definition in self.players.stats.values():
            definition.is_hidden = True
        self.assertIsNone(self.ranked_by())

    async def test_the_types_own_choice_is_the_next_layer_down(self):
        """A pack may still choose per type; the player-wide key is only read for players."""
        self.server.main_player_stat = None
        self.choose("")                                       # no pack-wide choice
        self.players.data["pack_main_stat"] = "deaths"
        self.assertEqual(self.ranked_by(), "deaths")
        self.choose("skill")
        self.assertEqual(self.ranked_by(), "skill")

    async def test_what_an_admin_chose_for_the_type_wins_over_the_pack(self):
        self.server.main_player_stat = None
        self.choose("skill")
        self.players.data["main_stat"] = "deaths"
        self.assertEqual(self.ranked_by(), "deaths")
        self.server.main_player_stat = "kills"
        self.assertEqual(self.ranked_by(), "kills")


class HiddenMainStatWebTests(WebBase):
    """Players are ranked by skill (the pack), then an admin hides skill."""

    async def test_the_public_pages_rank_by_the_next_visible_stat(self):
        game = await self.client()
        await game.connect_player(A, "Alice", 1)
        await game.connect_player(B, "Bob", 2)
        await game.push_events(death(1, A, B))
        await self.server.flush()
        admin, server = await self.as_admin(), "/api/servers/test1"
        self.server.entity_manager.player_entity_type.stats["skill"].is_hidden = True
        ranked_by = self.server.main_stat(self.server.entity_manager.player_entity_type).stat_key
        self.assertNotEqual(ranked_by, "skill")

        visitor = self.web.__class__(self.app)
        table = await visitor.get(f"{server}/entity-types/player/leaderboard")
        self.assertEqual((table.status, table.json()["stat"]["stat_key"]), (200, ranked_by))
        online = (await visitor.get(f"{server}/players/online")).json()["items"]
        self.assertEqual({row["main_stat"]["stat_key"] for row in online}, {ranked_by})
        for changes in (f"players/{A}/stat-changes", f"entities/player/{A}/stat-changes"):
            self.assertEqual((await visitor.get(f"{server}/{changes}")).json()["stat"]["stat_key"], ranked_by)
        ranking = await visitor.get(f"{server}/entity-types/player/stat-change-ranking", reason="player_death")
        self.assertEqual(ranking.json()["stat"]["stat_key"], ranked_by)
        self.assertEqual((await visitor.get(f"{server}/players/{A}")).json()["rank"]["stat_key"], ranked_by)

        # and it cannot be chosen again while it is hidden, without locking the rest of the type's editor
        refused = await admin.patch(f"{server}/settings", {"main_player_stat": "skill"})
        self.assertEqual(refused.status, 400, refused.text)
        refused = await admin.patch(f"{server}/entity-types/player", {"main_stat": "skill"})
        self.assertEqual(refused.status, 400, refused.text)
        self.server.entity_manager.player_entity_type.data["main_stat"] = "skill"
        renamed = await admin.patch(f"{server}/entity-types/player", {"display_name": "People"})
        self.assertEqual(renamed.status, 200, renamed.text)


if __name__ == "__main__":
    unittest.main()
