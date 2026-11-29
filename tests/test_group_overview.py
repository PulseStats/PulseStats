"""
A country's page leads with what its players' own ranking list shows, added up, and their playtime (#330).
"""
from tests.test_country_combined_stats import CountryCombinedStatsTests


class GroupOverviewTests(CountryCombinedStatsTests):
    async def test_the_head_is_the_players_main_stats_and_their_playtime(self):
        everybody = (await self.web.get("/api/servers/test1/players")).json()
        france = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        self.assertEqual(france["players_main"], [column["stat_key"] for column in everybody["stats"]])
        self.assertIsInstance(france["players_playtime"], int)
        self.assertGreaterEqual(france["players_playtime"], 0)


# only the new test runs from this module
for name in [name for name in vars(CountryCombinedStatsTests) if name.startswith("test_")]:
    setattr(GroupOverviewTests, name, None)
