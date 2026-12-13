"""
An info can be a column of its type's ranking (#274).

`value_config.ranking` on an info - `true`, or a number for its place - makes it a column of the type's leaderboard
and of its listing: a map's `level` beside its rounds played. A type whose infos flag nothing keeps the listing it
always had (its first infos, the entity ones first) and a leaderboard of stats alone.

The flags are the defaults of a type whose columns nobody chose (#394): a choice (`data.ranking_columns`) is exactly
its columns. css_default chooses the players' ones, so these tests clear that choice first.
"""
import unittest

from pulsestats.utils.common import parse_column_flag
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.WebClient import WebClient

BOARD = "/api/servers/test1/entity-types/player/leaderboard"
CHAT = "/api/servers/test1/entity-types/chat/entities"


class InfoRankingTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(
            death(1, A, B), death(2, A, B),
            {"name": "chat_message", "data": {"player": A, "chat": "m1", "text": "hello everyone"}},
            {"name": "chat_message", "data": {"player": B, "chat": "m2", "text": "rush B"}},
        )
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_score", value=17)
        await self.push(type="info", entity_type="player", target_name=A, info_key="current_deaths", value=4)
        await self.server.flush()
        # without css_default's columns of the players (#394), so the `ranking` flags are what decides
        await self.as_admin()
        self.types("player").data.pop("pack_ranking_columns")
        # ...nor the pack's own flagged info, the player's badge: these tests' flags are the only ones
        self.types("player").infos["badge"].ranking = None

    async def push(self, **fields):
        reply = await self.game_client.request({"method": "push", "push": fields})
        self.assertTrue(reply["success"], reply)

    def types(self, code):
        return self.server.entity_manager.get_entity_type_by_code(code)

    async def put_info(self, client, code, info_key, is_hidden=None, **value_config):
        definition = self.types(code).infos[info_key]
        return await client.put(f"/api/servers/test1/entity-types/{code}/infos/{info_key}", {
            "info_key": info_key, "display_name": definition.display_name,
            "is_hidden": definition.is_hidden if is_hidden is None else is_hidden,
            "value_config": {**definition.value_config, **value_config},
        })

    async def flag(self, code, info_key, ranking, **extra):
        admin = await self.as_admin()
        response = await self.put_info(admin, code, info_key, ranking=ranking, **extra)
        self.assertEqual(response.status, 200, response.text)
        return admin

    # ---------------------------------------------------------------- nothing flagged: nothing changes
    async def test_a_leaderboard_without_flags_has_no_info_column(self):
        payload = (await self.web.get(BOARD, stat="kills")).json()
        self.assertEqual(payload["infos"], [])
        self.assertTrue(all(row["infos"] == [] for row in payload["items"]))

    async def test_a_listing_without_flags_keeps_its_columns(self):
        admin = await self.as_admin()
        payload = (await admin.get(CHAT)).json()
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["player", "text"])

    # ---------------------------------------------------------------- the leaderboard
    async def test_a_flagged_info_is_a_column_of_the_leaderboard(self):
        await self.flag("player", "current_deaths", True)
        admin = await self.flag("player", "current_score", 1)
        payload = (await admin.get(BOARD, stat="kills")).json()
        # the numbered one first, then the true one
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["current_score", "current_deaths"])
        rows = {row["target_name"]: {info["info_key"]: info["value"] for info in row["infos"]}
                for row in payload["items"]}
        self.assertEqual(rows[A], {"current_score": 17, "current_deaths": 4})

    async def test_the_definition_says_where_it_ranks(self):
        admin = await self.flag("player", "current_score", 2)
        detail = (await admin.get("/api/servers/test1/entity-types/player")).json()
        infos = {info["info_key"]: info for info in detail["infos"]}
        self.assertEqual(infos["current_score"]["ranking"], 2)
        self.assertIsNone(infos["current_deaths"]["ranking"])

    async def test_a_hidden_flagged_info_is_a_column_only_for_who_may_see_it(self):
        admin = await self.as_admin()
        response = await self.put_info(admin, "player", "current_score", is_hidden=True, ranking=True)
        self.assertEqual(response.status, 200, response.text)
        public = (await WebClient(self.app).get(BOARD, stat="kills")).json()
        self.assertEqual(public["infos"], [])
        allowed = (await admin.get(BOARD, stat="kills")).json()
        self.assertEqual([column["info_key"] for column in allowed["infos"]], ["current_score"])

    # ---------------------------------------------------------------- the listing
    async def test_once_an_info_is_flagged_the_listing_shows_exactly_the_flagged_ones(self):
        admin = await self.flag("chat", "text", True)
        payload = (await admin.get(CHAT)).json()
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["text"])
        self.assertEqual({row["infos"][0]["value"] for row in payload["items"]}, {"hello everyone", "rush B"})

    async def test_a_column_choice_never_narrows_a_search(self):
        """The sender is no longer a column, but the chat is still searched by who sent it."""
        admin = await self.flag("chat", "text", True)
        payload = (await admin.get(CHAT, search="Alice")).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["infos"][0]["value"], "hello everyone")

    async def test_a_bad_ranking_value_is_refused(self):
        admin = await self.as_admin()
        for bad in (0, -1, "yes", 1.5):
            response = await self.put_info(admin, "player", "current_score", ranking=bad)
            self.assertEqual(response.status, 400, f"{bad!r}: {response.text}")
        self.assertIsNone(self.types("player").infos["current_score"].ranking)

    async def test_unflagging_gives_the_listing_back_its_columns(self):
        admin = await self.flag("chat", "text", True)
        response = await self.put_info(admin, "chat", "text", ranking=False)
        self.assertEqual(response.status, 200, response.text)
        payload = (await admin.get(CHAT)).json()
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["player", "text"])


class ParseColumnFlagTests(unittest.TestCase):
    def test_values(self):
        self.assertIsNone(parse_column_flag(None, "x", "ranking"))
        self.assertIsNone(parse_column_flag(False, "x", "ranking"))
        self.assertIs(parse_column_flag(True, "x", "ranking"), True)
        self.assertEqual(parse_column_flag(3, "x", "ranking"), 3)
        for bad in (0, -3, 1.0, "1", [1]):
            with self.assertRaises(ValueError) as raised:
                parse_column_flag(bad, "level", "ranking")
            self.assertIn("'ranking' of 'level'", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
