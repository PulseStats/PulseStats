"""
Each favourite has its own page, and the pack decides what makes a favourite (#172).

`data.favourites` on the type whose favourites they are (EntityType.favourite_specs) names each favourite, where
it comes from - a category group of its stats, or the breakdown a type keeps of them (a player's maps) - and how
it is scored: a weight per stat. `GET .../players/{id}/favourites/{group}` is the page behind one tile: the
whole ranking, each entry with the stats its score was made of.
"""
import copy
import unittest

from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from pulsestats.entity.EntityType import EntityType, parse_favourites
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.test_breakdowns import BreakdownBase
from tests.test_integration import A, B, C
from tests.test_pack_files import ROOT, imp as tool
from tests import test_stat_categories
from tests.test_web_api import ADMIN_PASSWORD


class SpecTests(unittest.TestCase):
    """EntityType.favourites with a pack's `data.favourites`: which groups, in which order, scored how."""

    setUp = test_stat_categories.FavouriteTests.setUp       # the same player type, without running its tests twice

    def favourites(self, **values):
        return {row["group"]: row for row in self.type.favourites(lambda d: values.get(d.stat_key, 0))}

    def test_without_a_config_every_group_is_a_favourite(self):
        self.assertEqual(set(self.favourites()), {"playtime", "deeds", "weapon"})

    def test_the_config_names_them_orders_them_and_titles_them(self):
        self.type.data["favourites"] = {"team": {"group": "playtime", "display_name": "Favourite team"},
                                        "weapon": {"group": "weapon"}}
        rows = self.type.favourites(lambda d: {"humans_time": 50, "zombies_time": 10}.get(d.stat_key, 0))
        self.assertEqual([row["group"] for row in rows], ["team", "weapon"])    # no `deeds`: the pack left it out
        self.assertEqual((rows[0]["display_name"], rows[0]["target_name"]), ("Favourite team", "humans"))
        self.assertEqual(rows[0]["source"], {"group": "playtime"})

    def test_a_score_chooses_the_stats_and_their_weights(self):
        # the deeds group adds infections and defending; the pack decides only infections count, three times
        self.type.data["favourites"] = {"team": {"group": "deeds", "score": {"infections": 3}}}
        row = self.favourites(infections=4, defending=100)["team"]
        self.assertEqual((row["target_name"], row["value"]), ("zombies", 12.0))
        self.assertEqual([entry["target_name"] for entry in row["ranking"]], ["zombies"])   # defending is out
        self.assertEqual(row["ranking"][0]["stats"],
                         [{"stat_key": "infections", "display_name": "Infections", "type": "int", "value": 4,
                           "weight": 3.0}])
        self.assertEqual(row["score"], {"infections": 3.0})

    def test_a_group_with_no_stat_yet_is_left_out(self):
        self.type.data["favourites"] = {"team": {"group": "nothing_here"}, "weapon": {"group": "weapon"}}
        self.assertEqual(list(self.favourites()), ["weapon"])

    def test_the_shape_is_checked(self):
        parse_favourites({"map": {"breakdown": "map", "score": {"periods": 1, "infections": 0.5}}})
        for bad in ([], {}, {"a b": {"group": "x"}}, {"x": {"group": "a", "breakdown": "b"}}, {"x": {}},
                    {"x": {"group": "a", "score": {}}}, {"x": {"group": "a", "score": {"k": "heavy"}}},
                    {"x": {"group": "a", "score": {"k": True}}}, {"x": {"group": "a", "nope": 1}},
                    {"x": {"group": "a", "display_name": ""}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                EntityType.check_data({"favourites": bad})


class PackTests(unittest.TestCase):
    """The packs ship what #172 asks for, and the import refuses a favourite that could never name anybody."""

    def player_favourites(self, pack):
        bundle = tool.load_pack(ROOT / "games" / pack)
        return next(t for t in bundle["entity_types"] if t["code"] == "player")["data"]["favourites"]

    def test_zombie_escape(self):
        favourites = self.player_favourites("css_ze.json")
        self.assertEqual(list(favourites), ["team", "weapon", "hitgroup", "map"])
        self.assertEqual(favourites["team"]["group"], "playtime")                 # team: time played on it
        self.assertEqual(favourites["weapon"]["group"], "weapon")                 # weapon: defending damage
        self.assertEqual(favourites["hitgroup"]["group"], "hitgroup")             # hit group: most hits
        self.assertEqual(favourites["map"]["breakdown"], "map")                   # map: time played, and nominations
        self.assertEqual((favourites["map"]["score"], favourites["map"]["multiply"]), ({"seconds": 1}, {"nominations": 1}))

    def test_every_packs_favourite_map_is_the_one_played_the_longest(self):
        for path in sorted((ROOT / "games").glob("*.json")):
            with self.subTest(pack=path.name):
                self.assertEqual(self.player_favourites(path.name)["map"]["score"], {"seconds": 1})

    def test_default(self):
        favourites = self.player_favourites("css_default.json")
        self.assertEqual(list(favourites), ["team", "weapon", "hitgroup", "map"])
        self.assertEqual(favourites["map"], {"breakdown": "map", "display_name": "Favourite map",
                                             "score": {"seconds": 1}})          # map: time played
        self.assertEqual(favourites["team"]["group"], "playtime")
        # weapon: kills + headshots (#183). No score, so every stat of the group counts with its category weight
        self.assertEqual(favourites["weapon"], {"group": "weapon", "display_name": "Favourite weapon"})
        self.assertNotIn("score", favourites["weapon"])

    def test_the_default_packs_weapon_group_is_kills_and_headshots(self):
        """#183: a weapon's kills and its headshots, one stat each per weapon, all weight 1."""
        bundle = tool.load_pack(ROOT / "games" / "css_default.json")
        weapons = {e["target_name"] for e in bundle["entities"] if e["entity_type"] == "weapon"}
        group = {}
        for stat in bundle["stats"]:
            if stat.get("entity_type") != "player":
                continue
            category = (stat.get("value_config") or {}).get("category")
            if isinstance(category, str):        # the pack's other groups use the object form
                group.setdefault(category, []).append(stat["stat_key"])
        for weapon in weapons:
            # the category is the short form, so the group defaults to the entity type and the weight to 1
            self.assertEqual(sorted(group.get(f"weapon:{weapon}", [])),
                             [f"headshots_{weapon}", f"kills_{weapon}"], weapon)
        self.assertEqual(sum(len(keys) for key, keys in group.items() if key.startswith("weapon:")),
                         2 * len(weapons))

    def test_a_default_pack_headshot_stat_counts_only_headshots_with_that_weapon(self):
        bundle = tool.load_pack(ROOT / "games" / "css_default.json")
        stats = {s["stat_key"]: s for s in bundle["stats"] if s.get("entity_type") == "player"}
        rule = stats["headshots_ak47"]["value_config"]["events"]["player_death"]
        condition = rule["increment"][0]["if"]
        self.assertIn("event.headshot", condition)
        self.assertIn("weapon.target_name == 'ak47'", condition)
        self.assertIn("attacker.target_name != victim.target_name", condition)   # no suicide, like kills_*
        # not ranked: it feeds the favourite from the whole history, and a ranked stat would also be kept in
        # every period (value_config.period_tracked), which is a row per weapon per player per map
        self.assertNotIn("is_leaderboard", stats["headshots_ak47"])
        self.assertNotIn("period_tracked", stats["headshots_ak47"]["value_config"])

    def errors(self, favourites):
        bundle = copy.deepcopy(tool.load_pack(ROOT / "games" / "css_ze.json"))
        next(t for t in bundle["entity_types"] if t["code"] == "player")["data"]["favourites"] = favourites
        return [error for error in tool.validate_pack(bundle) if "favourites" in error]

    def test_the_import_checks_every_name(self):
        self.assertEqual(self.errors({"map": {"breakdown": "map", "score": {"infections": 1}}}), [])
        self.assertTrue(self.errors({"team": {"group": "no_such_group"}}))
        self.assertTrue(self.errors({"team": {"group": "playtime", "score": {"infections": 1}}}))   # not in it
        self.assertTrue(self.errors({"map": {"breakdown": "weapon"}}))                             # keeps none
        self.assertTrue(self.errors({"map": {"breakdown": "map", "score": {"last_played": 1}}}))   # not a column


class FavouritePageTests(BreakdownBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.settings.update(Config.flat_defaults())
        self.app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        self.app.state.context = WebContext(self.handler, MemoryWebRepository(self.repo))
        self.web = WebClient(self.app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        # ze_a played twice without a kill, ze_b once with three: times played and kills disagree
        for name, kills in (("ze_a", ()), ("ze_b", ((A, C), (A, C), (A, B))), ("ze_a", ())):
            await self.play_a_map(name, kills=kills)
            await self.end_map(name)

        # five minutes each time on ze_a, a quarter of an hour on ze_b: the times played and the time disagree too
        maps = self.server.entity_manager.get_entity_type(code="map")
        for name, seconds in (("ze_a", 600), ("ze_b", 900)):
            scope = maps.get_entity_by_targetname(name).id
            for (scope_id, _player), row in self.repo.breakdown_player_rows.items():
                if scope_id == scope:
                    row["seconds"] = seconds

    async def configure(self, favourites):
        player_type = self.server.entity_manager.player_entity_type
        await self.server.entity_manager.register_entity_type(
            "player", "Players", {**player_type.data, "favourites": favourites})

    async def test_the_page_of_a_map_favourite_has_the_whole_ranking_and_its_stats(self):
        response = await self.web.get(f"/api/servers/test1/players/{A}/favourites/map")
        self.assertEqual(response.status, 200, response.text)
        page = response.json()
        self.assertEqual((page["display_name"], page["target_name"]), ("Favourite map", "ze_b"))   # pack: time played
        self.assertEqual([(entry["target_name"], entry["value"]) for entry in page["ranking"]],
                         [("ze_b", 900.0), ("ze_a", 600.0)])
        self.assertEqual(page["ranking"][0]["stats"][0]["display_name"], "Time played")
        self.assertEqual(page["score_columns"], [{"stat_key": "seconds", "weight": 1.0,
                                                  "display_name": "Time played", "type": "duration"}])
        self.assertEqual(page["player"]["name"], "Alice")
        self.assertIn("team", [other["group"] for other in page["others"]])

    async def test_a_score_that_counts_kills_makes_another_map_the_favourite(self):
        await self.configure({"map": {"breakdown": "map", "score": {"kills": 1, "periods": 1}}})
        page = (await self.web.get(f"/api/servers/test1/players/{A}/favourites/map")).json()
        self.assertEqual((page["target_name"], page["value"]), ("ze_b", 4.0))       # 3 kills + 1 time played
        stats = {stat["stat_key"]: stat["value"] for stat in page["ranking"][0]["stats"]}
        self.assertEqual(stats, {"kills": 3, "periods": 1})
        reply = await self.c.get_entity("player", A)                                # the game server agrees
        self.assertEqual(reply["data"]["favourites"]["map"]["target_name"], "ze_b")

    async def test_the_profile_lists_them_in_the_packs_order_without_the_detail(self):
        await self.configure({"map": {"breakdown": "map"}, "team": {"group": "playtime"}})
        payload = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual([row["group"] for row in payload["favourites"]], ["map", "team"])
        self.assertTrue(all("stats" not in entry for row in payload["favourites"] for entry in row["ranking"]))
        reply = await self.c.get_entity("player", A)
        self.assertEqual(list(reply["data"]["favourites"]), ["map", "team"])

    async def holders(self, **params):
        response = await self.web.get("/api/servers/test1/players/favourites", **params)
        self.assertEqual(response.status, 200, response.text)
        return {item["group"]: item for item in response.json()["items"]}

    async def players(self, favourite, **params):
        return await self.web.get("/api/servers/test1/players", favourite=favourite, **params)

    async def test_how_many_players_prefer_each_one_and_who_they_are(self):
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).set_stat_value("ct_time", 50)
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(B).set_stat_value("t_time", 70)
        await self.server.flush()
        found = await self.holders()
        self.assertEqual(list(found)[0], "team")                              # the pack's order
        self.assertEqual({one["target_name"]: one["players"] for one in found["team"]["entities"]},
                         {"ct": 1, "t": 1})
        self.assertEqual([(one["target_name"], one["players"]) for one in found["map"]["entities"]], [("ze_b", 3)])
        self.assertEqual(found["map"]["players"], 3)
        self.assertEqual(list(await self.holders(entity_type="map")), ["map"])
        # the count and each profile say the same
        for player in (A, B, C):
            payload = (await self.web.get(f"/api/servers/test1/players/{player}")).json()
            theirs = {row["group"]: row["target_name"] for row in payload["favourites"]}
            for group in found:
                listed = (await self.players(f"{group}:{theirs.get(group)}")).json() if theirs.get(group) else {"items": []}
                self.assertEqual(player in [row["target_name"] for row in listed["items"]], bool(theirs.get(group)), group)
        page = (await self.players("team:ct", sort="stat")).json()
        self.assertEqual(([row["target_name"] for row in page["items"]], page["total"]), ([A], 1))
        self.assertEqual((await self.players("map:ze_a")).json()["total"], 0)
        for bad in ("map", "nope:x", "map:"):
            self.assertEqual((await self.players(bad)).status, 400, bad)

    async def test_who_is_out_of_the_rankings_is_nobodys_count(self):
        await self.c.set_player_privacy(B, hide_rank=False, hide_profile=True)
        self.assertEqual((await self.holders())["map"]["players"], 2)

    async def test_a_multiplied_score_counts_as_the_profile_does(self):
        # ze_a: 600 s; ze_b: 900 s, times 1 + 1 x log2(1 + kills) for whoever killed there
        await self.configure({"map": {"breakdown": "map", "score": {"periods": 1}, "multiply": {"kills": 1}}})
        self.assertEqual({one["target_name"]: one["players"] for one in (await self.holders())["map"]["entities"]},
                         {"ze_a": 2, "ze_b": 1})                                # Alice's three kills beat two plays

    async def test_an_unknown_favourite_or_a_hidden_profile_is_a_404(self):
        response = await self.web.get(f"/api/servers/test1/players/{A}/favourites/nope")
        self.assertEqual(response.status, 404)
        await self.c.set_player_privacy(B, hide_rank=False, hide_profile=True)
        response = await self.web.get(f"/api/servers/test1/players/{B}/favourites/map")
        self.assertEqual(response.status, 404)
