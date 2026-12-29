"""
The online scoreboard's columns are the pack's choice (#165).

A player stat or info whose `value_config` has `"scoreboard": true` - or a number, for its place - is a column
of `GET .../players/online`, with its label and its value type so the page can format it. A pack that flags
nothing keeps the columns every server showed before: the game's score and deaths, then the ranked stat.
"""

from pulsestats.utils.packfile import read_pack
import unittest
from pathlib import Path
from unittest import mock

from pulsestats.utils.common import parse_scoreboard
from tests.test_integration import A, B, death
from tests.WebClient import WebClient
from tests.test_web_api import WebBase

ONLINE = "/api/servers/test1/players/online"


class ScoreboardTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, A, B))
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_score", value=17)
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_deaths", value=4)
        await self.server.flush()

    async def push(self, **fields):
        reply = await self.game_client.request({"method": "push", "push": fields})
        self.assertTrue(reply["success"], reply)

    @property
    def player_type(self):
        return self.server.entity_manager.player_entity_type

    async def put_stat(self, client, stat_key, **value_config):
        definition = self.player_type.stats[stat_key]
        return await client.put(f"/api/servers/test1/entity-types/player/stats/{stat_key}", {
            "stat_key": stat_key, "display_name": definition.display_name,
            "is_leaderboard": definition.is_leaderboard, "is_main": definition.is_main,
            "is_hidden": definition.is_hidden,
            "value_config": {**definition.value_config, **value_config},
        })

    async def put_info(self, client, info_key, is_hidden=None, **value_config):
        definition = self.player_type.infos[info_key]
        return await client.put(f"/api/servers/test1/entity-types/player/infos/{info_key}", {
            "info_key": info_key, "display_name": definition.display_name,
            "is_hidden": definition.is_hidden if is_hidden is None else is_hidden,
            "value_config": {**definition.value_config, **value_config},
        })

    def unflag_everything(self):
        """A pack that never heard of `scoreboard`, which is every pack written before it."""
        for definition in [*self.player_type.stats.values(), *self.player_type.infos.values()]:
            if definition.scoreboard is not None:
                config = {key: value for key, value in definition.value_config.items() if key != "scoreboard"}
                definition.update(value_config=config)

    # ---------------------------------------------------------------- the pack's columns
    async def test_the_pack_chooses_the_columns_and_their_order(self):
        """games/css_default.json flags the score, the deaths and its main stat, in that order."""
        payload = (await self.web.get(ONLINE)).json()
        self.assertEqual([column["key"] for column in payload["scoreboard"]],
                         ["infos.current_score", "infos.current_deaths", "stats.kills"])
        kills = payload["scoreboard"][2]
        self.assertEqual((kills["source"], kills["name"], kills["type"]), ("stat", "kills", "int"))
        self.assertEqual(kills["display_name"], self.player_type.stats["kills"].display_name)

        rows = {player["target_name"]: player["scoreboard"] for player in payload["items"]}
        self.assertEqual(rows[A], {"infos.current_score": 17, "infos.current_deaths": 4, "stats.kills": 2})
        # Bob was never pushed a score: each info's own initial value, never a missing key
        self.assertEqual(rows[B], {"infos.current_score": 0, "infos.current_deaths": 0, "stats.kills": 0})

    async def test_a_pack_that_flags_nothing_keeps_the_old_columns(self):
        """Nothing regresses: score, deaths and the stat the server ranks by, which is what was hard-coded."""
        self.unflag_everything()
        ranked = self.server.main_stat(self.player_type)

        payload = (await self.web.get(ONLINE)).json()
        self.assertEqual([column["key"] for column in payload["scoreboard"]],
                         ["infos.current_score", "infos.current_deaths", f"stats.{ranked.stat_key}"])
        row = next(player for player in payload["items"] if player["target_name"] == A)
        self.assertEqual(row["scoreboard"]["infos.current_score"], row["score"])
        self.assertEqual(row["scoreboard"]["infos.current_deaths"], row["deaths"])
        self.assertEqual(row["scoreboard"][f"stats.{ranked.stat_key}"], row["main_stat"]["value"])

    async def test_a_flag_from_the_definitions_api_adds_a_column(self):
        """A bool info (round_mz on ZE) and a duration, flagged from the panel: numbers first, then `true`."""
        admin = await self.as_admin()
        registered = await admin.post("/api/servers/test1/entity-types/player/infos", {
            "info_key": "round_mz", "display_name": "Mother Zombie",
            "value_config": {"type": "bool", "initial": False, "scoreboard": True, "section": "rounds"},
        })
        self.assertEqual(registered.status, 201, registered.text)
        self.assertIs(registered.json()["scoreboard"], True)
        response = await self.put_stat(admin, "playtime", scoreboard=1)
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["scoreboard"], 1)
        await self.push(type="info", entity_type="player", target_name=A, info_key="round_mz", value=True)

        payload = (await self.web.get(ONLINE)).json()
        columns = [(column["key"], column["type"]) for column in payload["scoreboard"]]
        # playtime takes place 1, the pack's 1/2/3 follow (a tie keeps stats before infos), `true` comes last
        self.assertEqual(columns, [("stats.playtime", "duration"), ("infos.current_score", "int"),
                                   ("infos.current_deaths", "int"), ("stats.kills", "int"), ("infos.round_mz", "bool")])
        rows = {player["target_name"]: player["scoreboard"] for player in payload["items"]}
        self.assertIs(rows[A]["infos.round_mz"], True)
        self.assertIs(rows[B]["infos.round_mz"], False)

        # and false takes it off again
        response = await self.put_info(admin, "round_mz", scoreboard=False)
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(response.json()["scoreboard"])
        payload = (await self.web.get(ONLINE)).json()
        self.assertNotIn("infos.round_mz", [column["key"] for column in payload["scoreboard"]])

    async def test_an_entity_info_column_shows_the_entity_name(self):
        admin = await self.as_admin()
        response = await self.put_info(admin, "country", scoreboard=4)
        self.assertEqual(response.status, 200, response.text)
        await self.push(type="info", entity_type="player", target_name=A, info_key="country", value="FR")
        await self.push(type="info", entity_type="country", target_name="FR", info_key="name", value="France")
        await self.push(type="info", entity_type="player", target_name=B, info_key="country", value="JP")

        payload = (await self.web.get(ONLINE)).json()
        column = payload["scoreboard"][-1]
        self.assertEqual((column["key"], column["type"]), ("infos.country", "entity"))
        rows = {player["target_name"]: player["scoreboard"] for player in payload["items"]}
        self.assertEqual(rows[A]["infos.country"], self.player_type.infos["country"].value_entity_type
                         .get_entity_by_targetname("FR").display_name)
        self.assertEqual(rows[B]["infos.country"], "JP")       # nobody named Japan: its code, not a blank

    async def test_a_hidden_column_is_only_for_who_can_see_hidden_things(self):
        admin = await self.as_admin()
        response = await self.put_info(admin, "current_deaths", is_hidden=True)
        self.assertEqual(response.status, 200, response.text)

        # as_admin() signs self.web in, so the public is a fresh client
        public = (await WebClient(self.app).get(ONLINE)).json()
        self.assertNotIn("infos.current_deaths", [column["key"] for column in public["scoreboard"]])
        self.assertTrue(all("infos.current_deaths" not in player["scoreboard"] for player in public["items"]))
        allowed = (await admin.get(ONLINE)).json()
        self.assertIn("infos.current_deaths", [column["key"] for column in allowed["scoreboard"]])

    async def test_a_hidden_player_is_listed_without_a_stat_or_an_info(self):
        await self.push(type="info", entity_type="player", target_name=A, info_key="country", value="FR")
        admin = await self.as_admin()
        for hide_rank, hide_profile in ((True, False), (False, True)):
            with self.subTest(hide_rank=hide_rank, hide_profile=hide_profile):
                await self.game_client.set_player_privacy(A, hide_rank, hide_profile)
                public = (await WebClient(self.app).get(ONLINE)).json()
                self.assertEqual(public["players_online"], 2)
                rows = {player["name"]: player for player in public["items"]}
                alice = rows["Alice"]
                self.assertIs(alice["hidden"], True)
                self.assertEqual(alice["scoreboard"], {})
                for key in ("main_stat", "score", "deaths", "country", "clan"):
                    self.assertIsNone(alice[key], key)
                self.assertNotIn("ip", alice)
                self.assertIn("total", alice["seconds"])
                # a hidden rank still has a profile to open; a hidden profile gives no id at all
                self.assertEqual((alice["target_name"], alice["entity_id"] is None),
                                 (None, True) if hide_profile else (A, False))
                self.assertIs(rows["Bob"]["hidden"], False)
                self.assertEqual(rows["Bob"]["scoreboard"]["stats.kills"], 0)

                seen = next(player for player in (await admin.get(ONLINE)).json()["items"] if player["name"] == "Alice")
                self.assertEqual((seen["hidden"], seen["target_name"], seen["scoreboard"]["stats.kills"]), (False, A, 2))

                # the last known list of a server that is gone keeps the same privacy
                with mock.patch.object(type(self.server), "is_online", new_callable=mock.PropertyMock,
                                       return_value=False):
                    gone = (await WebClient(self.app).get(ONLINE)).json()["items"]
                alice = next(player for player in gone if player["name"] == "Alice")
                self.assertEqual((alice["hidden"], alice["target_name"]), (True, None if hide_profile else A))

    async def test_a_bad_scoreboard_value_is_refused(self):
        admin = await self.as_admin()
        for bad in (0, -1, "yes", 1.5):
            response = await self.put_stat(admin, "kills", scoreboard=bad)
            self.assertEqual(response.status, 400, f"{bad!r}: {response.text}")
            response = await self.put_info(admin, "current_score", scoreboard=bad)
            self.assertEqual(response.status, 400, f"{bad!r}: {response.text}")
        self.assertEqual(self.player_type.stats["kills"].scoreboard, 3)        # unchanged
        self.assertEqual(self.player_type.infos["current_score"].scoreboard, 1)

    async def test_an_offline_server_lists_the_columns_without_values(self):
        with mock.patch.object(type(self.server), "is_online", new_callable=mock.PropertyMock, return_value=False):
            payload = (await self.web.get(ONLINE)).json()
        self.assertEqual(payload["source"], "database")
        self.assertEqual(len(payload["scoreboard"]), 3)
        self.assertTrue(all(player["scoreboard"] == {} for player in payload["items"]))


class ParseScoreboardTests(unittest.TestCase):
    def test_values(self):
        self.assertIsNone(parse_scoreboard(None, "x"))
        self.assertIsNone(parse_scoreboard(False, "x"))
        self.assertIs(parse_scoreboard(True, "x"), True)
        self.assertEqual(parse_scoreboard(2, "x"), 2)
        for bad in (0, -3, 1.0, "1", [1]):
            with self.assertRaises(ValueError):
                parse_scoreboard(bad, "x")

    def test_both_packs_flag_their_columns(self):
        root = Path(__file__).resolve().parents[1] / "games"
        for pack, expected in (("css_default.json", {"current_score": 1, "current_deaths": 2, "kills": 3}),
                               ("css_ze.json", {"current_score": 1, "current_deaths": 2, "skill": 3,
                                                "round_mz": True})):
            data = read_pack(root / pack)
            flagged = {item.get("stat_key") or item.get("info_key"): item["value_config"]["scoreboard"]
                       for item in [*data["stats"], *data["infos"]]
                       if item["entity_type"] == "player" and "scoreboard" in item.get("value_config", {})}
            self.assertEqual(flagged, expected, pack)
