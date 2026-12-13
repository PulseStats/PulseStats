"""
The bars of a ranking table's columns (data.ranking_bars): how each row's bar is counted - a value against a
maximum, the active playtime of the last days against a target, or a formula that is the percentage - with any
operand a value_config takes (config.*, server.*, stats.*, if / elif / else), on every table.
"""
import unittest
from datetime import timedelta

from pulsestats.api.web import bars
from pulsestats.entity.EntityType import parse_ranking_bars
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase

PLAYERS = "/api/servers/test1/players"
PLAYER_TYPE = "/api/servers/test1/entity-types/player"


def row_of(payload, target):
    return next(row for row in payload["items"] if row["target_name"] == target)


class RankingBarsTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B), death(2, A, B), death(3, B, A))
        await self.server.flush()
        self.admin = await self.as_admin()

    async def choose(self, ranking_bars, status=200, **more):
        response = await self.admin.patch(PLAYER_TYPE, {"ranking_bars": ranking_bars, **more})
        self.assertEqual(response.status, status, response.text)
        return response

    async def test_no_bar_is_the_table_as_it_was(self):
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(payload["bars"], {})
        self.assertNotIn("bars", payload["items"][0])

    async def test_a_ratio_bar_is_the_value_against_its_maximum(self):
        await self.choose({"kills": {"mode": "ratio", "max": 4}})
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(payload["bars"]["kills"]["mode"], "ratio")
        self.assertTrue(payload["bars"]["kills"]["show_value"])
        self.assertNotIn("max", payload["bars"]["kills"])             # the operands stay the daemon's
        self.assertEqual(row_of(payload, A)["bars"]["kills"], 50.0)   # 2 of 4
        self.assertEqual(row_of(payload, B)["bars"]["kills"], 25.0)

    async def test_an_operand_reads_the_config_the_stats_and_takes_conditions(self):
        self.server.config.set_override("bar_max_kills", 8)
        await self.choose({
            "kills": {"mode": "ratio", "max": "config.bar_max_kills"},
            "deaths": {"mode": "ratio", "max": [{"if": "stats.kills >= 2", "then": 2}, {"else": 1}]},
            "@last_seen": {"mode": "formula", "value": "stats.kills * 10 + server.players"},
        }, ranking_columns=["@name", "kills", "deaths", "@last_seen"])
        payload = (await self.web.get(PLAYERS)).json()
        alice, bob = row_of(payload, A), row_of(payload, B)
        self.assertEqual(alice["bars"]["kills"], 25.0)                 # 2 of config's 8
        self.assertEqual(alice["bars"]["deaths"], 50.0)                # 1 death of 2: she has 2 kills
        self.assertEqual(bob["bars"]["deaths"], 100.0)                 # 2 deaths of 1, at most full
        self.assertEqual(alice["bars"]["@last_seen"], 22.0)            # 2 kills * 10 + 2 online

    async def test_the_activity_bar_can_be_counted_from_the_active_playtime(self):
        player_id = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).id
        self.repo.sessions[9101] = {"id": 9101, "server_id": self.server.id, "player_id": player_id,
                                    "connected_at": utcnow() - timedelta(days=1),
                                    "disconnected_at": utcnow() - timedelta(hours=20), "last_seen": utcnow(),
                                    "state": "active", "session_seconds": {"total": 4000, "active": 1800}}
        self.repo.sessions[9102] = {"id": 9102, "server_id": self.server.id, "player_id": player_id,
                                    "connected_at": utcnow() - timedelta(days=30),
                                    "disconnected_at": utcnow() - timedelta(days=29), "last_seen": utcnow(),
                                    "state": "active", "session_seconds": {"total": 3600, "active": 3600}}
        self.server.player_manager.sessions.pop(A, None)          # only the closed sittings: no live seconds
        await self.choose({"@activity": {"mode": "active_playtime", "days": 7, "target": "60 * 60"}})
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(payload["bars"]["@activity"], {"mode": "active_playtime", "show_value": True, "high": 50,
                                                        "low": 20, "days": 7})
        self.assertEqual(row_of(payload, A)["bars"]["@activity"], 50.0)   # half an hour of the hour, this week

    async def test_a_profiles_tiles_take_their_columns_bar(self):
        """The Activity tile of a profile is counted the admin's way too: one bar, drawn in the table and the tile."""
        player_id = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).id
        self.repo.sessions[9301] = {"id": 9301, "server_id": self.server.id, "player_id": player_id,
                                    "connected_at": utcnow() - timedelta(days=1),
                                    "disconnected_at": utcnow() - timedelta(hours=20), "last_seen": utcnow(),
                                    "state": "active", "session_seconds": {"total": 4000, "active": 900}}
        self.server.player_manager.sessions.pop(A, None)
        await self.choose({"@activity": {"mode": "active_playtime", "days": 7, "target": 3600},
                           "kills": {"mode": "ratio", "max": 4}},
                          ranking_columns=None)
        response = await self.admin.patch(PLAYER_TYPE, {"overview_tiles": ["@rank", "@activity", "kills"]})
        self.assertEqual(response.status, 200, response.text)
        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual(profile["bars"]["@activity"]["mode"], "active_playtime")
        self.assertEqual(profile["tile_bars"], {"@activity": 25.0, "kills": 50.0})

    async def test_a_bad_bar_is_refused(self):
        for wrong in ({"kills": {"mode": "loudest"}}, {"kills": {"mode": "ratio"}},
                      {"kills": {"mode": "ratio", "max": "1 +"}}, {"nope:x": {"mode": "formula", "value": 1}},
                      {"kills": {"mode": "formula", "value": 1, "colour": "red"}},
                      {"kills": {"mode": "active_playtime", "target": 60, "days": 0}},
                      {"kills": {"mode": "ratio", "max": 1, "low": 80, "high": 10}}):
            with self.subTest(wrong=wrong):
                await self.choose(wrong, status=400)

    async def test_saved_in_the_types_data_and_removed_with_an_empty_choice(self):
        await self.choose({"kills": {"mode": "ratio", "max": 10, "show_value": False}})
        detail = (await self.admin.get(PLAYER_TYPE)).json()
        self.assertEqual(detail["data"]["ranking_bars"], {"kills": {"mode": "ratio", "max": 10, "show_value": False}})
        await self.choose({})                                       # the admin's "none"
        detail = (await self.admin.get(PLAYER_TYPE)).json()
        self.assertEqual(detail["data"]["ranking_bars"], {})
        self.assertEqual((await self.web.get(PLAYERS)).json()["bars"], {})
        await self.choose(None)                                     # back to the pack's
        detail = (await self.admin.get(PLAYER_TYPE)).json()
        self.assertNotIn("ranking_bars", detail["data"])

    async def test_the_ranking_tab_draws_the_ranked_stats_bar_on_its_value(self):
        await self.choose({"kills": {"mode": "ratio", "max": 2}})
        payload = (await self.web.get("/api/servers/test1/entity-types/player/leaderboard", stat="kills")).json()
        self.assertIn("@value", payload["bars"])
        self.assertEqual(row_of(payload, A)["bars"]["@value"], 100.0)

    async def test_a_formula_that_fails_draws_no_bar_for_that_row(self):
        await self.choose({"kills": {"mode": "formula", "value": "stats.kills / 0 + undefined_name"}})
        payload = (await self.web.get(PLAYERS)).json()
        self.assertIsNone(row_of(payload, A)["bars"]["kills"])


class PackBarsTests(WebBase):
    """css_default's maps come with bars: each map's share of what the whole server counted (pack_ranking_bars)."""

    async def test_the_maps_times_played_is_against_the_servers_maps_started(self):
        game = await self.client()
        await game.connect_player(A, "Alice", 1)
        for name in ("de_dust2", "de_dust2", "de_dust2", "cs_office"):
            await game.push_events({"name": "map_start", "data": {"map": name}})
        await self.server.flush()
        map_type = self.server.entity_manager.get_entity_type_by_code("map")
        self.assertIn("played", map_type.data.get("pack_ranking_bars") or {})
        self.assertNotIn("ranking_bars", map_type.data)            # the pack's, not an admin's choice
        payload = (await self.web.get("/api/servers/test1/entity-types/map/leaderboard", stat="played")).json()
        self.assertIn("@value", payload["bars"])
        shares = {row["target_name"]: row["bars"]["@value"] for row in payload["items"]}
        self.assertEqual(shares, {"de_dust2": 75.0, "cs_office": 25.0})

    async def test_an_admins_none_wins_over_the_packs(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/map", {"ranking_bars": {}})
        self.assertEqual(response.status, 200, response.text)
        payload = (await self.web.get("/api/servers/test1/entity-types/map/entities")).json()
        self.assertEqual(payload["bars"], {})


class GroupBarsTests(WebBase):
    """A group's table (a country's): bars on its members' columns, and its members' active playtime."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B), death(2, A, B))
        for player, code in ((A, "FR"), (B, "FR")):
            reply = await self.game.request({"method": "push", "push": {
                "type": "info", "entity_type": "player", "target_name": player, "info_key": "country", "value": code}})
            self.assertTrue(reply["success"], reply)
        await self.server.flush()
        self.admin = await self.as_admin()

    async def test_a_members_column_and_their_active_playtime_have_bars(self):
        for target in (A, B):
            player_id = self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).id
            self.repo.sessions[9200 + player_id] = {
                "id": 9200 + player_id, "server_id": self.server.id, "player_id": player_id,
                "connected_at": utcnow() - timedelta(days=2), "disconnected_at": utcnow() - timedelta(days=1),
                "last_seen": utcnow(), "state": "active", "session_seconds": {"total": 3600, "active": 900}}
            self.server.player_manager.sessions.pop(target, None)
        response = await self.admin.patch("/api/servers/test1/entity-types/country", {
            "ranking_columns": ["@name", "@players", "member:kills"],
            "ranking_bars": {"member:kills": {"mode": "ratio", "max": 4},
                             "@players": {"mode": "active_playtime", "target": "3600 * row.players"}}})
        self.assertEqual(response.status, 200, response.text)
        payload = (await self.web.get("/api/servers/test1/entity-types/country/entities")).json()
        france = row_of(payload, "FR")
        self.assertEqual(france["bars"]["member:kills"], 50.0)        # their 2 kills of 4
        self.assertEqual(france["bars"]["@players"], 25.0)            # 1800 s of 2 players * an hour


class BarUnitTests(unittest.TestCase):
    def test_the_defaults_are_filled_in(self):
        parsed = parse_ranking_bars({"member_avg:skill": {"mode": "ratio", "max": 100, "min": -100}})
        self.assertEqual(parsed["member_avg:skill"], {"max": 100, "min": -100, "mode": "ratio", "days": 14,
                                                      "show_value": True, "high": 50, "low": 20})

    def test_a_ratio_counts_from_its_minimum(self):
        spec = parse_ranking_bars({"kills": {"mode": "ratio", "max": 300, "min": 100}})["kills"]
        operands = bars._Operands()
        self.assertEqual(bars.bar_percent(spec, {}, operands, 200, None), 50.0)
        self.assertEqual(bars.bar_percent(spec, {}, operands, 50, None), 0.0)
        self.assertIsNone(bars.bar_percent(spec, {}, operands, "a name", None))

    def test_a_column_is_named_the_way_ranking_columns_names_it(self):
        self.assertEqual([bars.column_key(column) for column in (
            {"kind": "stat", "key": "kills"}, {"kind": "info", "key": "level"}, {"kind": "builtin", "key": "activity"},
            {"kind": "member_avg", "key": "skill"})], ["kills", "info:level", "@activity", "member_avg:skill"])
