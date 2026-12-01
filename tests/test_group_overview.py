"""
A country's page leads with what its players' own ranking list shows, added up, and their playtime (#330).
"""
from tests.test_country_combined_stats import CountryCombinedStatsTests
from tests.test_integration import A, B


class GroupOverviewTests(CountryCombinedStatsTests):
    async def test_the_head_is_the_players_main_stats_and_their_playtime(self):
        everybody = (await self.web.get("/api/servers/test1/players")).json()
        france = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        self.assertEqual(france["players_main"], [column["stat_key"] for column in everybody["stats"]])
        self.assertIsInstance(france["players_playtime"], int)
        self.assertGreaterEqual(france["players_playtime"], 0)


    async def test_a_group_shows_what_its_members_did_like_a_profile(self):
        """Favourites, charts, days and stat changes of a country are its players' together (#385)."""
        france = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        self.assertIsInstance(france["favourites"], list)

        # the players' main stats, not the country's own (it has none); this fixture defines no period to chart
        charts = await self.web.get("/api/servers/test1/charts/entities/country/FR")
        if charts.status != 404:
            self.assertEqual(charts.status, 200, charts.text)
            everybody = (await self.web.get("/api/servers/test1/players")).json()
            main = {column["stat_key"] for column in everybody["stats"]}
            self.assertTrue({series["stat_key"] for series in charts.json()["series"]} <= main)
        else:
            self.assertIn("no periods", charts.text)

        daily = await self.web.get("/api/servers/test1/entities/country/FR/daily")
        self.assertEqual(daily.status, 200, daily.text)

        changes = await self.web.get("/api/servers/test1/entities/country/FR/stat-changes")
        self.assertEqual(changes.status, 200, changes.text)
        for item in changes.json()["items"]:
            self.assertIn(item["player"]["target_name"] if item["player"] else None, (A, B, None))
        # any other entity answers with its own main stat's changes, none of them naming a player
        player = await self.web.get(f"/api/servers/test1/entities/player/{A}/stat-changes")
        self.assertEqual(player.status, 200, player.text)
        self.assertTrue(all("player" not in item for item in player.json()["items"]))


# only the new test runs from this module
for name in [name for name in vars(CountryCombinedStatsTests) if name.startswith("test_")]:
    setattr(GroupOverviewTests, name, None)
