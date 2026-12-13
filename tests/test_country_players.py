"""
A country's content is its people (#152).

Nothing in a game ever increments a country's stat, so a country has nothing of its own to show. What it has is
the players who are from it - their country is an info ON THEM - so its page is the players page with one
filter, and the listing of countries is ranked by how many players each one has.
"""
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, C, death
from tests.test_periods_awards import PERIOD_EVENTS, period_type
from tests.test_web_api import WebBase


class CountryPlayerTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.connect_player(C, "Carol", 3)
        await self.game_client.push_events(death(1, A, B), death(2, A, B))
        await self.place(A, "FR")
        await self.place(B, "FR")
        await self.place(C, "DE")
        await self.game_client.push_events(death(3, C, B))
        await self.server.flush()

    async def place(self, player, code, name=None):
        """What the daemon itself does from GeoIP on a connect: the player's `country` info names a country."""
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "info", "entity_type": "player", "target_name": player,
            "info_key": "country", "value": code}})
        self.assertTrue(reply["success"], reply)
        if name:
            reply = await self.game_client.request({"method": "push", "push": {
                "type": "info", "entity_type": "country", "target_name": code, "info_key": "name",
                "value": name}})
            self.assertTrue(reply["success"], reply)

    # ---------------------------------------------------------------- the players of one country
    async def test_the_players_page_narrows_to_one_country(self):
        payload = (await self.web.get("/api/servers/test1/players", country="FR")).json()
        self.assertEqual(payload["country"], "FR")
        self.assertEqual(payload["total"], 2)
        self.assertEqual({row["target_name"] for row in payload["items"]}, {A, B})

    async def test_it_is_the_same_page_with_the_same_columns(self):
        """The point of filtering the players page instead of writing a second listing."""
        everybody = (await self.web.get("/api/servers/test1/players")).json()
        french = (await self.web.get("/api/servers/test1/players", country="FR")).json()
        self.assertEqual([column["stat_key"] for column in french["stats"]],
                         [column["stat_key"] for column in everybody["stats"]])
        self.assertEqual(french["ranked_by"], everybody["ranked_by"])
        self.assertEqual(french["trend"], everybody["trend"])
        row = next(row for row in french["items"] if row["target_name"] == A)
        self.assertTrue(row["stats"])                       # the stat columns are filled in, as on the page

    async def test_a_country_nobody_is_from_has_nobody(self):
        payload = (await self.web.get("/api/servers/test1/players", country="JP")).json()
        self.assertEqual((payload["total"], payload["items"]), (0, []))

    async def test_the_filter_combines_with_the_rest_of_the_search(self):
        payload = (await self.web.get("/api/servers/test1/players", country="FR", search="Alice")).json()
        self.assertEqual([row["target_name"] for row in payload["items"]], [A])

    async def test_without_a_country_the_page_is_everybody(self):
        payload = (await self.web.get("/api/servers/test1/players")).json()
        self.assertIsNone(payload["country"])
        self.assertEqual(payload["total"], 3)

    # ---------------------------------------------------------------- how many people a country has
    async def test_a_country_says_how_many_players_are_from_it(self):
        payload = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        self.assertEqual(payload["players_count"], 2)
        payload = (await self.web.get("/api/servers/test1/entities/country/DE")).json()
        self.assertEqual(payload["players_count"], 1)

    async def test_the_listing_of_countries_is_ranked_by_its_people(self):
        # by head count: the default is what its people did together (#208), averaged (#680)
        payload = (await self.web.get("/api/servers/test1/entity-types/country/entities", by_players_count="true")).json()
        counts = [(row["target_name"], row["players_count"]) for row in payload["items"]]
        self.assertEqual(counts[:2], [("FR", 2), ("DE", 1)])

    async def test_another_type_carries_no_player_count(self):
        """Hard-coded on the country type: every other type's content is its own stats."""
        payload = (await self.web.get("/api/servers/test1/entity-types/weapon/entities")).json()
        for row in payload["items"]:
            self.assertNotIn("players_count", row)
        payload = (await self.web.get("/api/servers/test1/entities/weapon/ak47")).json()
        self.assertNotIn("players_count", payload)


class CountryDailyRankingTests(WebBase):
    """
    A country's day is its own people's day (#231).

    The country page IS the players page with one filter, "Today" included. Picking a day used to drop the
    filter, so a country with two players answered with the whole server's ranking.
    """

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("today", interval_days=1, level=30)]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        # nothing ticks in a test, so the fixed one-day window is opened by hand
        await self.server.period_manager.tick()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.connect_player(C, "Carol", 3)
        for player, code in ((A, "FR"), (B, "DE"), (C, "DE")):
            reply = await self.game_client.request({"method": "push", "push": {
                "type": "info", "entity_type": "player", "target_name": player,
                "info_key": "country", "value": code}})
            self.assertTrue(reply["success"], reply)
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B), death(None, B, A), death(None, C, A))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

    async def ranking(self, **params):
        response = await self.web.get("/api/servers/test1/players/daily", **params)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_a_day_narrowed_to_a_country_ranks_only_its_people(self):
        payload = await self.ranking(stat="kills", country="DE")
        self.assertEqual(payload["country"], "DE")
        self.assertEqual({row["target_name"] for row in payload["items"]}, {B, C})
        self.assertEqual(payload["total"], 2)

    async def test_the_whole_server_is_still_the_whole_server(self):
        payload = await self.ranking(stat="kills")
        self.assertIsNone(payload["country"])
        self.assertEqual({row["target_name"] for row in payload["items"]}, {A, B, C})

    async def test_the_ranks_are_renumbered_for_the_country_alone(self):
        """The rank a country shows is a rank among its people, not the row's place on the server."""
        payload = await self.ranking(stat="kills", country="DE")
        self.assertEqual([row["rank"] for row in payload["items"]], [1, 2])

    async def test_a_country_nobody_is_from_has_no_day(self):
        payload = await self.ranking(stat="kills", country="JP")
        self.assertEqual((payload["total"], payload["items"]), (0, []))

    async def test_the_days_offered_are_the_servers_own(self):
        """Which dates there is a period for is not a property of a country: the picker must not shrink."""
        everybody = await self.ranking(stat="kills")
        german = await self.ranking(stat="kills", country="DE")
        self.assertEqual(german["days"], everybody["days"])
        self.assertEqual(german["day"], utcnow().strftime("%Y-%m-%d"))

    async def test_the_country_filter_combines_with_the_search(self):
        payload = await self.ranking(stat="kills", country="DE", search="Carol")
        self.assertEqual([row["target_name"] for row in payload["items"]], [C])
