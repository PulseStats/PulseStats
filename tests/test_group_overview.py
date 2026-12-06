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

    async def test_a_groups_stat_changes_count_from_its_reasons_kept_a_minute(self):
        """
        A group's reasons add up every change of all its members, so they are read once a minute, and its page's
        total is their count rather than a second pass over the same rows: the same numbers as before.
        """
        calls = {"reasons": 0, "totals": []}
        reasons, changes = self.web_repo.player_stat_change_reasons, self.web_repo.player_stat_changes

        def counted_reasons(*args, **kwargs):
            calls["reasons"] += 1
            return reasons(*args, **kwargs)

        def recorded_changes(*args, **kwargs):
            calls["totals"].append(args[6] if len(args) > 6 else kwargs.get("with_total", True))
            return changes(*args, **kwargs)

        self.web_repo.player_stat_change_reasons = counted_reasons
        self.web_repo.player_stat_changes = recorded_changes
        mine = [(await self.web.get(f"/api/servers/test1/entities/player/{who}/stat-changes")).json() for who in (A, B)]
        calls.update(reasons=0, totals=[])

        first = (await self.web.get("/api/servers/test1/entities/country/FR/stat-changes")).json()
        again = await self.web.get("/api/servers/test1/entities/country/FR/stat-changes", limit=1)
        self.assertEqual(again.status, 200, again.text)
        again = again.json()
        self.assertEqual(first["total"], sum(page["total"] for page in mine))
        self.assertGreater(first["total"], 0)
        self.assertEqual((again["total"], len(again["items"])), (first["total"], 1))
        self.assertEqual(calls, {"reasons": 1, "totals": [False, False]})

        # the member picker finds them by name among the group's players, never by SteamID typed by hand
        picked = (await self.web.get("/api/servers/test1/players", search="ali", group_type="country", group="FR",
                                     limit=8)).json()
        self.assertEqual([row["target_name"] for row in picked["items"]], [A])
        # one member of the group (#500): still a group's log, of their changes only
        alice = (await self.web.get("/api/servers/test1/entities/country/FR/stat-changes", player=A)).json()
        self.assertEqual(alice["total"], mine[0]["total"])
        self.assertTrue(all(item["player"]["target_name"] == A for item in alice["items"]))
        nobody = (await self.web.get("/api/servers/test1/entities/country/FR/stat-changes", player="nobody")).json()
        self.assertEqual((nobody["total"], nobody["items"]), (0, []))
        calls.update(reasons=0, totals=[])

        reason = first["reasons"][0]["reason"]
        narrowed = (await self.web.get("/api/servers/test1/entities/country/FR/stat-changes", reason=reason)).json()
        self.assertEqual(narrowed["total"], first["reasons"][0]["changes"])
        self.assertEqual(len(narrowed["items"]), min(narrowed["total"], narrowed["limit"]))


# only the new test runs from this module
for name in [name for name in vars(CountryCombinedStatsTests) if name.startswith("test_")]:
    setattr(GroupOverviewTests, name, None)
