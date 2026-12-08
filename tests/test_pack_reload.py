"""
What an admin chose about a type's ranking survives its pack.

A plugin registers the pack's types and stats on every connect, and "Load a pack" does it again: the columns of the
ranking tables and the stat a type is ranked by are the admin's when there is a choice, the pack's otherwise.
"""
from tests.packs import load_pack
from tests.test_web_api import WebBase

TYPES = "/api/servers/test1/entity-types"
PACK = "css_default.json"


class PackReloadTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.server.main_player_stat = None
        self.admin = await self.as_admin()

    def type(self, code):
        return self.server.entity_manager.get_entity_type(code=code)

    def main_of(self, code):
        return [stat.stat_key for stat in self.type(code).stats.values() if stat.is_main]

    def ranked_by(self, code):
        return self.server.main_stat(self.type(code)).stat_key

    async def change(self, code, **fields):
        response = await self.admin.patch(f"{TYPES}/{code}", fields)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def reload(self, **type_data):
        """The pack again, `type_data` ({code: {...}}) over the data of its types."""
        pack = load_pack(PACK)
        for item in pack["entity_types"]:
            item["data"] = {**(item.get("data") or {}), **type_data.get(item["code"], {})}
        _counts, errors = await self.server.apply_schema_bundle(
            {key: pack[key] for key in ("entity_types", "infos", "stats", "events")})
        self.assertEqual(errors, [])

    async def test_the_columns_an_admin_chose_survive(self):
        await self.reload()
        packs = self.type("player").ranking_columns
        self.assertIn(("stat", "kpd"), packs)
        await self.change("player", ranking_columns=["kills", "@name"])
        await self.reload()
        self.assertEqual(self.type("player").ranking_columns, [("stat", "kills"), ("builtin", "name")])
        # back to the defaults is back to the pack's
        await self.change("player", ranking_columns=[])
        self.assertEqual(self.type("player").ranking_columns, packs)

    async def test_the_packs_new_columns_arrive_when_nobody_chose(self):
        await self.reload()
        await self.reload(player={"ranking_columns": ["deaths"]})
        self.assertEqual(self.type("player").ranking_columns, [("stat", "deaths")])
        await self.reload(player={"ranking_columns": None})
        self.assertIsNone(self.type("player").ranking_columns)

    async def test_columns_stored_before_they_were_kept_apart_are_the_packs(self):
        players = self.type("player")
        pack = next(item for item in load_pack(PACK)["entity_types"] if item["code"] == "player")
        data = {key: value for key, value in players.data.items() if not key.startswith("pack_")}
        await self.server.entity_manager.register_entity_type(
            "player", players.display_name, {**data, "ranking_columns": pack["data"]["ranking_columns"]})
        await self.reload()
        self.assertNotIn("ranking_columns", self.type("player").data)

    async def test_the_stat_a_type_is_ranked_by_survives(self):
        self.assertEqual(self.ranked_by("map"), "played")
        await self.change("map", main_stat="kills")
        await self.reload()
        self.assertEqual(self.type("map").data["main_stat"], "kills")
        self.assertEqual(self.main_of("map"), ["kills"])
        self.assertEqual(self.ranked_by("map"), "kills")
        # cleared, the next load puts the pack's back
        await self.change("map", main_stat=None)
        await self.reload()
        self.assertEqual(self.main_of("map"), ["played"])
        self.assertEqual(self.ranked_by("map"), "played")

    async def test_a_plugin_registering_its_stat_does_not_take_the_ranking(self):
        await self.change("map", main_stat="kills")
        game = await self.client()
        played = next(stat for stat in load_pack(PACK)["stats"]
                      if stat["entity_type"] == "map" and stat["stat_key"] == "played")
        reply = await game.request({"method": "register", "register": {"type": "stat", "stat": played}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.main_of("map"), ["kills"])

    async def test_a_packs_main_stat_is_not_an_admins_choice(self):
        await self.reload(map={"main_stat": "rounds"})
        self.assertEqual(self.ranked_by("map"), "rounds")
        self.assertEqual(self.main_of("map"), ["rounds"])
        summary = (await self.admin.get(f"{TYPES}/map")).json()
        self.assertEqual((summary["main_stat"], summary["main_stat_choice"]), ("rounds", None))
        self.assertEqual((await self.change("map", main_stat="kills"))["main_stat_choice"], "kills")
        await self.reload(map={"main_stat": "rounds"})
        self.assertEqual(self.ranked_by("map"), "kills")
        await self.change("map", main_stat=None)
        self.assertEqual(self.ranked_by("map"), "rounds")
        self.assertEqual(self.main_of("map"), ["rounds"])

    async def test_ranked_by_works_for_players_too(self):
        """Every shipped pack sets config.MainPlayerStat: the type editor's choice was stored and never used."""
        self.assertEqual(self.ranked_by("player"), "skill")
        changed = await self.change("player", main_stat="kills")
        self.assertEqual(changed["main_stat"], "kills")
        await self.reload()
        self.assertEqual((self.ranked_by("player"), self.main_of("player")), ("kills", ["kills"]))
        await self.change("player", main_stat=None)
        self.assertEqual((self.ranked_by("player"), self.main_of("player")), ("skill", ["skill"]))

    async def test_it_is_refused_while_the_servers_own_setting_would_win(self):
        self.server.main_player_stat = "deaths"
        response = await self.admin.patch(f"{TYPES}/player", {"main_stat": "kills"})
        self.assertEqual(response.status, 409, response.text)
        self.assertIn("deaths", response.json()["detail"])
        await self.change("player", display_name="Players")
        await self.change("player", main_stat="deaths")

    async def test_a_filter_subtype_is_only_ranked_by_a_leaderboard_stat(self):
        """It was accepted, and the sub-type stayed ranked like its super type."""
        rounds = self.type("map").stats["rounds"]
        rounds.is_leaderboard = False
        await self.server.entity_manager.register_entity_type("played_maps", "Played maps", {
            "subtype": {"of": "map", "rule": "stats.played >= 5"}})
        response = await self.admin.patch(f"{TYPES}/played_maps", {"main_stat": "rounds"})
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("leaderboard", response.json()["detail"])
        rounds.is_leaderboard = True
        self.assertEqual((await self.change("played_maps", main_stat="rounds"))["main_stat"], "rounds")

    async def test_a_generated_pack_names_them_once(self):
        await self.reload()
        await self.change("map", main_stat="kills")
        content = (await self.admin.post("/api/servers/test1/packs/generate", {})).json()["content"]
        types = {item["code"]: item["data"] for item in content["entity_types"]}
        self.assertEqual(types["map"]["main_stat"], "kills")
        self.assertIn("kpd", types["player"]["ranking_columns"])
        self.assertFalse([key for data in types.values() for key in data if key.startswith("pack_")])
