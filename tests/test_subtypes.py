"""
Sub-types (#319): a type that is a part of another one, by a rule over the other one's infos.

The country and the clan were known to the daemon by name. Now a type says what it is a part of in its
`data.subtype`, and the members, their stats together, the ranking and `get groups` read that rule - so a pack
can make a type of its own the same way, and a constant rule makes one filter of a type (the Nemesis maps).
"""
import unittest

from pulsestats.entity.subtype import parse_subtype
from tests import test_country_players
from tests.test_integration import A, B, C, death
from tests.test_web_api import WebBase

SAME_COUNTRY = {"of": "player", "rule": "infos.country.target_name == entity.target_name"}


class ParseTests(unittest.TestCase):
    def test_a_grouping_rule(self):
        rule = parse_subtype(SAME_COUNTRY)
        self.assertEqual((rule.of, rule.info_key, rule.value, rule.groups), ("player", "country", None, True))

    def test_a_filter_rule_either_way_round(self):
        for text in ("infos.type == 'Nemesis'", '"Nemesis" == infos.type', "infos.type.target_name=='Nemesis'"):
            rule = parse_subtype({"of": "map", "rule": text})
            self.assertEqual((rule.info_key, rule.value, rule.groups), ("type", "Nemesis", False), text)

    def test_what_the_database_cannot_answer_is_refused(self):
        for bad in ({"of": "map", "rule": "infos.rounds > 3"}, {"of": "map", "rule": "infos.type == ''"},
                    {"of": "", "rule": "infos.type == 'A'"}, {"rule": "infos.type == 'A'"}, "player"):
            with self.assertRaises(ValueError, msg=bad):
                parse_subtype(bad)


class SubtypeTests(WebBase):
    """Alice and Bob from FR, Carol from DE (the CountryPlayerTests fixture)."""

    place = test_country_players.CountryPlayerTests.place

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        for steamid, name, userid, country in ((A, "Alice", 1, "FR"), (B, "Bob", 2, "FR"), (C, "Carol", 3, "DE")):
            await self.game_client.connect_player(steamid, name, userid)
            await self.place(steamid, country)
        await self.server.flush()

    async def test_the_built_in_groups_say_so(self):
        em = self.server.entity_manager
        self.assertEqual(em.get_entity_type_by_code("country").subtype.info_key, "country")
        self.assertEqual({t.code for t in em.group_types(em.player_entity_type)} & {"country", "clan"},
                         {"country", "clan"})

    async def test_a_pack_keeps_the_subtype_when_it_names_none(self):
        em = self.server.entity_manager
        await em.manage_entity_type_registry({"code": "country", "display_name": "Countries",
                                              "data": {"auto_create": True}})
        self.assertIsNotNone(em.get_entity_type_by_code("country").subtype)

    async def test_a_bad_rule_is_refused(self):
        with self.assertRaises(ValueError):
            await self.server.entity_manager.register_entity_type(
                "mode", "Modes", {"subtype": {"of": "map", "rule": "infos.type != 'Normal'"}})

    async def test_a_type_of_its_own_groups_players_the_same_way(self):
        await self.server.entity_manager.register_entity_type("region", "Regions", {"subtype": SAME_COUNTRY})
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/region/entities", {"target_name": "FR"})
        self.assertEqual(created.status, 201, created.text)

        members = (await self.web.get("/api/servers/test1/players", group_type="region", group="FR")).json()
        self.assertEqual({row["target_name"] for row in members["items"]}, {A, B})
        region = (await self.web.get("/api/servers/test1/entities/region/FR")).json()
        self.assertEqual((region["group_of"], region["players_count"]), ("player", 2))
        listing = (await self.web.get("/api/servers/test1/entity-types/region/entities")).json()
        self.assertEqual(listing["items"][0]["players_count"], 2)

        reply = await self.game_client.request({"method": "get", "get": {"type": "groups", "entity_type": "region"}})
        self.assertTrue(reply["success"], reply)

    async def test_a_filter_subtype_is_its_super_type_narrowed(self):
        await self.server.entity_manager.register_entity_type(
            "french", "The French", {"subtype": {"of": "player", "rule": "infos.country == 'FR'"}})
        admin = await self.as_admin()
        payload = (await admin.get("/api/servers/test1/entity-types/player/entities", subtype="french")).json()
        self.assertEqual({row["target_name"] for row in payload["items"]}, {A, B})
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(C)
        self.assertEqual(self.server.entity_manager.subtypes_of(player), [])
        summary = (await self.web.get("/api/servers/test1/entity-types")).json()["items"]
        french = next(row for row in summary if row["code"] == "french")
        self.assertEqual((french["subtype"]["groups"], french["subtype"]["value"]), (False, "FR"))

    async def test_a_filter_subtype_is_counted_by_what_its_rule_holds(self):
        """The server's counts per type: the Nemesis maps are how many of the maps, not a type with no rows, 0."""
        for code, rule in (("french", "infos.country == 'FR'"), ("killers", "stats.kills >= 1")):
            await self.server.entity_manager.register_entity_type(code, code, {"subtype": {"of": "player", "rule": rule}})
        await self.game_client.push_events(death(1, C, A))
        await self.server.flush()
        counted = {row["code"]: row["entities_count"]
                   for row in (await self.web.get("/api/servers/test1/entity-types")).json()["items"]}
        self.assertEqual((counted["french"], counted["killers"], counted["player"]), (2, 1, 3))
        page = (await self.web.get("/api/servers/test1")).json()
        self.assertEqual({row["code"]: row["entities_count"] for row in page["entity_types"]}["french"], 2)
        one = (await self.web.get("/api/servers/test1/entity-types/french")).json()
        self.assertEqual(one["entities_count"], 2)

    async def test_the_entities_are_filtered_by_any_info(self):
        em = self.server.entity_manager
        for key, initial in (("nominate_only", {"type": "string", "initial": ""}), ("min_players", {"type": "int", "initial": 0})):
            await em.info_manager.manage_info_registry({"entity_type": "map", "info_key": key, "display_name": key,
                                                        "value_config": initial})
        for name, only, players in (("ze_a", "", 0), ("ze_b", "Leader", 20), ("ze_c", "VIP, Leader", 40), ("ze_d", "Admin", 0)):
            entity = await em.get_or_create_entity("map", name)
            entity.set_info_value("nominate_only", only)
            entity.set_info_value("min_players", players)
        await em.get_or_create_entity("map", "ze_e")                                # nothing was ever said about it
        await self.server.flush()

        async def found(filters):
            response = await self.web.get("/api/servers/test1/entity-types/map/entities", info_filter=filters)
            self.assertEqual(response.status, 200, response.text)
            return "".join(sorted(row["target_name"][-1] for row in response.json()["items"]))

        for filters, expected in (
            (["nominate_only:empty"], "ae"), (["nominate_only:filled"], "bcd"), (["nominate_only:has:leader"], "bc"),
            (["nominate_only:is:Leader"], "b"), (["nominate_only:lacks:Leader"], "ade"), (["nominate_only:not:admin"], "abce"),
            (["min_players:min:20"], "bc"), (["min_players:max:20"], "abde"), (["min_players:is:20.0"], "b"),
            (["nominate_only:has:leader", "min_players:max:30"], "b"), (["min_players:empty"], "ade"),
            (["nominate_only:has:"], "abcde"),                                       # still being typed
        ):
            with self.subTest(filters=filters):
                self.assertEqual(await found(filters), expected)
        for bad in ("nope:is:1", "nominate_only:min:3", "min_players:is:many", "min_players", "min_players:max:nan"):
            response = await self.web.get("/api/servers/test1/entity-types/map/entities", info_filter=bad)
            self.assertEqual(response.status, 400, bad)
        offered = (await self.web.get("/api/servers/test1/entity-types/map/infos/nominate_only/choices")).json()["items"]
        self.assertEqual({row["value"] for row in offered}, {"Leader", "VIP, Leader", "Admin"})

    async def test_a_ranking_is_searched_and_its_rows_keep_their_place(self):
        await self.game_client.push_events(death(1, A, C), death(2, A, C), death(3, B, C), death(4, A, B), death(5, B, A), death(6, C, A))
        await self.server.flush()

        async def ranked(code="player", **asked):
            response = await self.web.get(f"/api/servers/test1/entity-types/{code}/leaderboard", **{"stat": "kills", **asked})
            self.assertEqual(response.status, 200, response.text)
            page = response.json()
            self.assertEqual(page["total"], len(page["items"]))
            return [(row["rank"], row["target_name"]) for row in page["items"]]

        self.assertEqual(await ranked(), [(1, A), (2, B), (3, C)])
        self.assertEqual(await ranked(search="Carol"), [(3, C)])                     # third of all, not the first found
        self.assertEqual(await ranked(search="bo"), [(2, B)])
        self.assertEqual(await ranked(info_filter=["country:is:DE"]), [(3, C)])
        self.assertEqual(await ranked(max_value=2), [(2, B), (3, C)])
        self.assertEqual(await ranked(search="Carol", order="asc"), [(1, C)])
        self.assertEqual(await ranked(created_before="2020-01-01T00:00:00Z"), [])
        self.assertEqual(await ranked(stat="kpd", search="Alice"), [(2, A)])         # a computed stat too: Bob is first
        self.assertEqual(await ranked("weapon", search="ak47"), [(1, "ak47")])
        self.assertEqual(await ranked("weapon", search="nothing like it"), [])
        refused = await self.web.get("/api/servers/test1/entity-types/player/leaderboard", stat="kpd", min_value=1)
        self.assertEqual(refused.status, 400)

    async def test_an_info_that_names_an_entity_is_filtered_by_its_name(self):
        for asked, total in (("country:is:FR", 2), ("country:not:FR", 1), ("country:is:nowhere", 0)):
            page = await self.web.get("/api/servers/test1/entity-types/player/entities", info_filter=asked)
            self.assertEqual(page.json()["total"], total, asked)
        players = (await self.web.get("/api/servers/test1/entity-types/player/infos/country/choices")).json()
        self.assertEqual(players, {"items": []})

    async def test_a_filter_subtype_is_ranked_in_game(self):
        """#381: `!getstats french` is the players' ranking, narrowed to the French, whose rows open as players."""
        await self.server.entity_manager.register_entity_type(
            "french", "The French", {"subtype": {"of": "player", "rule": "infos.country == 'FR'"}})
        await self.game_client.push_events(death(1, A, C), death(2, B, C), death(3, C, A))
        await self.server.flush()
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "leaderboard", "entity_type": "french", "limit": 10, "admin": True}})
        self.assertTrue(reply["success"], reply)
        data = reply["data"]
        self.assertEqual((data["entity_type"], data["subtype"], data["type_name"]), ("player", "french", "The French"))
        self.assertTrue({row["target_name"] for row in data["rows"]} <= {A, B})
        self.assertTrue(data["rows"])
        one = await self.game_client.request({"method": "get", "get": {
            "type": "entity", "entity_type": "french", "target_name": A, "admin": True}})
        self.assertTrue(one["success"], one)
        self.assertEqual(one["data"]["entity_type"], "player")

    async def test_a_country_in_game_is_its_people(self):
        """#381: `!countries` and a country's own menu: its players, together and on average."""
        reply = await self.game_client.request({"method": "get", "get": {"type": "groups", "entity_type": "country"}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual([row["target_name"] for row in reply["data"]["rows"]][:1], ["FR"])
        one = await self.game_client.request({"method": "get", "get": {
            "type": "entity", "entity_type": "country", "target_name": "FR"}})
        self.assertTrue(one["success"], one)
        self.assertEqual((one["data"]["members"], one["data"]["position"]), (2, 1))
        self.assertTrue(one["data"]["stats"])

    async def test_a_filter_subtype_is_ranked_by_its_own_choice(self):
        """#347: the French ranked by their deaths, while every player is ranked by the server's main stat."""
        em = self.server.entity_manager
        player_type = em.player_entity_type
        rankable = [d for d in player_type.stats.values() if d.is_leaderboard and not d.is_derived and not d.is_hidden]
        main = self.server.main_stat(player_type)
        other = next(d for d in rankable if d is not main)
        await em.register_entity_type("french", "The French", {
            "subtype": {"of": "player", "rule": "infos.country == 'FR'"}, "main_stat": other.stat_key})
        french = em.get_entity_type_by_code("french")
        self.assertIs(self.server.main_stat(french), other)
        admin = await self.as_admin()
        ranked = (await admin.get("/api/servers/test1/entity-types/player/leaderboard", subtype="french")).json()
        self.assertEqual(ranked["stat"]["stat_key"], other.stat_key)
        everyone = (await admin.get("/api/servers/test1/entity-types/player/leaderboard")).json()
        self.assertEqual(everyone["stat"]["stat_key"], main.stat_key)
        own = (await admin.get("/api/servers/test1/entity-types/french/leaderboard")).json()
        self.assertEqual(own["stat"]["stat_key"], other.stat_key)
        self.assertTrue({row["target_name"] for row in own["items"]} <= {A, B})
        summary = (await admin.get("/api/servers/test1/entity-types/french")).json()
        self.assertEqual(summary["main_stat"], other.stat_key)
        bad = await admin.patch("/api/servers/test1/entity-types/french", {"main_stat": "nothing_at_all"})
        self.assertEqual(bad.status, 400, bad.text)

    def test_a_stat_rule_either_way_round(self):
        from pulsestats.entity.subtype import parse_subtype
        rule = parse_subtype({"of": "map", "rule": "stats.rounds >= 50"})
        self.assertEqual((rule.source, rule.info_key, rule.op, rule.value, rule.groups), ("stat", "rounds", ">=", "50", False))
        flipped = parse_subtype({"of": "map", "rule": "50 < stats.rounds"})
        self.assertEqual((flipped.op, flipped.value), (">", "50"))
        self.assertTrue(rule.compare(50) and not rule.compare(49))
        with self.assertRaises(ValueError):
            parse_subtype({"of": "map", "rule": "stats.rounds > 'x'"})

    async def test_a_filter_subtype_by_a_stat(self):
        await self.server.entity_manager.register_entity_type(
            "killers", "Killers", {"subtype": {"of": "player", "rule": "stats.kills >= 1"}})
        admin = await self.as_admin()
        listing = await admin.get("/api/servers/test1/entity-types/player/entities", subtype="killers")
        self.assertEqual(listing.status, 200, listing.text)
        em = self.server.entity_manager
        expected = {p.target_name for p in em.player_entity_type.entities.values()
                    if (p.get_stat_value("kills") or 0) >= 1} if hasattr(em.player_entity_type, "entities") else None
        if expected is not None:
            self.assertTrue({row["target_name"] for row in listing.json()["items"]} <= expected)
        ranked = await admin.get("/api/servers/test1/entity-types/player/leaderboard", subtype="killers")
        self.assertEqual(ranked.status, 200, ranked.text)

    async def test_a_filter_subtype_is_ranked_as_its_super_type_narrowed(self):
        await self.server.entity_manager.register_entity_type(
            "french", "The French", {"subtype": {"of": "player", "rule": "infos.country == 'FR'"}})
        admin = await self.as_admin()
        everyone = (await admin.get("/api/servers/test1/entity-types/player/leaderboard")).json()
        ranked = (await admin.get("/api/servers/test1/entity-types/player/leaderboard", subtype="french")).json()
        self.assertTrue({row["target_name"] for row in ranked["items"]} <= {A, B}, ranked)
        self.assertEqual({row["target_name"] for row in ranked["items"]},
                         {row["target_name"] for row in everyone["items"]} - {C})
        wrong = await admin.get("/api/servers/test1/entity-types/map/leaderboard", subtype="french")
        self.assertEqual(wrong.status, 400, wrong.text)

    async def test_the_panel_sets_and_clears_it_with_a_named_field(self):
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types",
                                   {"code": "region", "display_name": "Regions", "subtype": SAME_COUNTRY})
        self.assertEqual(created.status, 201, created.text)
        self.assertTrue(created.json()["subtype"]["groups"])
        bad = await admin.patch("/api/servers/test1/entity-types/region",
                                {"subtype": {"of": "player", "rule": "infos.country > 3"}})
        self.assertEqual(bad.status, 400, bad.text)
        cleared = await admin.patch("/api/servers/test1/entity-types/region", {"subtype": None})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertIsNone(cleared.json()["subtype"])

    async def test_a_group_type_that_is_no_group_of_players_is_a_400(self):
        reply = await self.web.get("/api/servers/test1/players", group_type="weapon", group="ak47")
        self.assertEqual(reply.status, 400)
