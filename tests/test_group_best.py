"""
The best of a group in every stat (`GET .../entities/{type}/{name}/best`): who of a country's players has the most of
each, the two behind, and who is first in the most of them.
"""
from tests.test_country_combined_stats import CountryCombinedBase
from tests.test_integration import A, B, C
from tests.WebClient import WebClient


class GroupBestTests(CountryCombinedBase):
    async def best(self, target="FR", client=None):
        self.context._cache.clear()                          # it is kept a minute
        response = await (client or self.web).get(f"/api/servers/test1/entities/country/{target}/best")
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    @staticmethod
    def holders(payload, key):
        return next(([(one["name"], one["value"]) for one in stat["holders"]] for stat in payload["items"]
                     if stat["stat_key"] == key), None)

    async def test_every_stat_names_its_best_members(self):
        payload = await self.best()
        self.assertEqual(self.holders(payload, "kills"), [("Alice", 2)])          # Carol killed more, but is not from here
        deaths = self.holders(payload, "deaths")
        self.assertEqual(deaths, sorted(((name, self.player_value(one, "deaths")) for name, one in (("Alice", A), ("Bob", B))),
                                        key=lambda row: -row[1]))
        self.assertEqual(self.holders(await self.best("DE"), "kills"), [("Carol", 4)])
        self.assertEqual((payload["members_type"]["code"], payload["members_type"]["is_player"]), ("player", True))
        player_type = self.server.entity_manager.player_entity_type
        self.assertEqual(payload["main_stat"], self.server.main_stat(player_type).stat_key)
        self.assertLessEqual({stat["section"] for stat in payload["items"]}, {one["key"] for one in payload["sections"]})
        # nothing anybody has not done, and nothing hidden
        self.assertTrue(all(one["value"] > 0 for stat in payload["items"] for one in stat["holders"]))
        self.assertFalse({stat["stat_key"] for stat in payload["items"]}
                         & {key for key, one in player_type.stats.items() if one.is_hidden})

    async def test_a_formula_has_a_best_too(self):
        payload = await self.best()
        name, value = self.holders(payload, "kpd")[0]
        self.assertEqual((name, value), ("Alice", round(self.player_value(A, "kills") / self.player_value(A, "deaths"), 2)))

    async def test_the_leaders_count_their_first_places(self):
        payload = await self.best()
        counts = {one["target_name"]: one["count"] for one in payload["leaders"]}
        self.assertEqual(sum(counts.values()), len(payload["items"]))
        self.assertEqual([one["count"] for one in payload["leaders"]], sorted(counts.values(), reverse=True))
        self.assertEqual(counts[A], sum(stat["holders"][0]["target_name"] == A for stat in payload["items"]))

    async def test_a_hidden_player_holds_nothing(self):
        admin = await self.as_admin()
        for hide_rank, hide_profile in ((True, False), (False, True)):
            with self.subTest(hide_rank=hide_rank, hide_profile=hide_profile):
                await self.game_client.set_player_privacy(A, hide_rank, hide_profile)
                public = await self.best(client=WebClient(self.app))
                self.assertNotIn("Alice", str(public))
                self.assertIsNone(self.holders(public, "kills"))
                self.assertEqual(self.holders(await self.best(client=admin), "kills"), [("Alice", 2)])

    async def test_only_a_group_has_one(self):
        for path, status in ((f"player/{C}", 404), ("country/ZZ", 404)):
            response = await self.web.get(f"/api/servers/test1/entities/{path}/best")
            self.assertEqual(response.status, status, response.text)
