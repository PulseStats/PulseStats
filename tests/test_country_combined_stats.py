"""
A country is ranked by what its players did together (#162).

A country has no stat of its own; its players do. The listing of countries carries the players' main stats
added up per country and can be ranked by one of them, and a country's page carries every player stat combined
the way a profile carries one player's. Each value type combines the way its meaning allows: counters and
durations add up, a point in time is the latest one, a derived stat is its formula over the totals, and a bool
or a string is left out.
"""
import unittest
from decimal import Decimal

from pulsestats.api.web import serializers as ser
from pulsestats.entity.EntityType import EntityType
from tests import test_country_players
from tests.test_integration import A, B, C, death
from tests.test_web_api import WebBase

COUNTRIES = "/api/servers/test1/entity-types/country/entities"


class CountryCombinedBase(WebBase):
    """The CountryPlayerTests fixture - Alice and Bob from FR, Carol from DE - with Carol out-killing France."""

    # borrowed rather than inherited, so the tests of #152 do not run a second time from this module
    place = test_country_players.CountryPlayerTests.place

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
        # the pack ranks countries by their players: these tests are about ranking them by what those did
        country = self.server.entity_manager.get_entity_type_by_code("country")
        self.assertEqual(country.data.pop("pack_group_ranking"), {"stat": "@players"})
        await self.game_client.push_events(death(3, C, B), death(4, C, A), death(5, C, A), death(6, C, A))
        await self.server.flush()

    def player_value(self, target, key):
        return self.stat("player", target, key)

    def together(self, key, *players):
        return sum(self.player_value(player, key) for player in players)

    def made(self, key, *players):
        """What they made of a stat together above its initial: what an average is of (a skill's 1000 is nobody's)."""
        initial = self.server.entity_manager.player_entity_type.stats[key].initial_value or 0
        return self.together(key, *players) - initial * len(players)

    @staticmethod
    def combined(rows, key):
        return {stat["stat_key"]: stat for stat in rows}[key]


class CountryCombinedStatsTests(CountryCombinedBase):
    # ---------------------------------------------------------------- the listing of countries
    async def test_the_listing_carries_the_players_main_stats_added_up(self):
        payload = (await self.web.get(COUNTRIES)).json()
        everybody = (await self.web.get("/api/servers/test1/players")).json()
        # the same columns the players page leads with, so the two pages read the same way
        self.assertEqual([column["stat_key"] for column in payload["players_stats"]],
                         [column["stat_key"] for column in everybody["stats"]])

        rows = {row["target_name"]: row for row in payload["items"]}
        for key in [column["stat_key"] for column in payload["players_stats"]]:
            if self.combined(rows["FR"]["players_stats"], key)["aggregate"] != "sum":
                continue        # a ratio (css_default's KPD) is its formula over the totals, not a sum of ratios
            self.assertEqual(self.combined(rows["FR"]["players_stats"], key)["value"], self.together(key, A, B), key)
            self.assertEqual(self.combined(rows["DE"]["players_stats"], key)["value"], self.together(key, C), key)
        kills = self.combined(rows["FR"]["players_stats"], "kills")
        self.assertEqual(kills["aggregate"], "sum")
        self.assertEqual(kills["average"], self.together("kills", A, B) / 2)

    async def test_a_country_nobody_is_from_adds_up_to_nothing(self):
        admin = await self.as_admin()
        created = await admin.post(f"{COUNTRIES}", {"target_name": "JP"})
        self.assertEqual(created.status, 201, created.text)
        payload = (await self.web.get(COUNTRIES)).json()
        japan = next(row for row in payload["items"] if row["target_name"] == "JP")
        self.assertEqual(japan["players_count"], 0)
        self.assertTrue(all(stat["value"] == 0 and stat["average"] is None for stat in japan["players_stats"]))

    async def test_countries_are_ranked_by_what_their_players_did_together(self):
        """
        With nothing chosen, by the stat the server ranks players by - all of a country's players together (#208).

        It used to be by head count, and a server where most countries have one or two players ranks by the
        tie-breaker instead: the entity id, so the order countries were first seen in. France has the people
        (two against one) and Germany has the kills (Carol's four against Alice's two), so the two orders differ
        and the default is visible.
        """
        default = (await self.web.get(COUNTRIES)).json()
        self.assertEqual(default["players_sorted_by"], "skill")       # the pack's MainPlayerStat (#207)
        self.assertEqual(default["players_sorted_how"], "average")
        # By their average skill, the default: Germany's one player at 1018 against France's two at 1009 and
        # 1000 - 18 points above the initial 1000 against 4.5. Forty newcomers must not out-rank three regulars
        # just by being forty.
        self.assertEqual([row["target_name"] for row in default["items"]][:2], ["DE", "FR"])
        rows = {row["target_name"]: row for row in default["items"]}
        self.assertEqual(self.combined(rows["FR"]["players_stats"], "skill")["value"],
                         self.together("skill", A, B))
        # ...the average leaves the initial out: France's two made 9 points above their 1000s, 4.5 each
        self.assertEqual(self.combined(rows["FR"]["players_stats"], "skill")["average"], self.made("skill", A, B) / 2)
        # ...and all of it added up, the initial included: France, two players' worth of 1000s
        total = (await self.web.get(COUNTRIES, players_how="total")).json()
        self.assertEqual(total["players_sorted_how"], "total")
        self.assertEqual([row["target_name"] for row in total["items"]][:2], ["FR", "DE"])

        payload = (await self.web.get(COUNTRIES, players_stat="kills", players_how="total")).json()
        self.assertEqual(payload["players_sorted_by"], "kills")
        self.assertEqual([row["target_name"] for row in payload["items"]][:2], ["DE", "FR"])
        payload = (await self.web.get(COUNTRIES, players_stat="kills", order="asc")).json()
        ranked = [row["target_name"] for row in payload["items"] if row["target_name"] in ("FR", "DE")]
        self.assertEqual(ranked, ["FR", "DE"])

    async def test_an_admin_chooses_how_the_type_is_ranked(self):
        """data.group_ranking: another stat of the members, and their total instead of their average."""
        admin = await self.as_admin()
        saved = await admin.patch("/api/servers/test1/entity-types/country",
                                {"group_ranking": {"stat": "kills", "how": "total"}})
        self.assertEqual(saved.status, 200, saved.text)
        payload = (await self.web.get(COUNTRIES)).json()
        self.assertEqual((payload["players_sorted_by"], payload["players_sorted_how"]), ("kills", "total"))
        self.assertEqual([row["target_name"] for row in payload["items"]][:2], ["DE", "FR"])
        summary = next(row for row in (await self.web.get("/api/servers/test1/entity-types")).json()["items"]
                       if row["code"] == "country")
        self.assertEqual((summary["players_main_stat"], summary["players_ranking_how"]), ("kills", "total"))
        # a shape the daemon could not read is refused, and {} goes back to the default
        bad = await admin.patch("/api/servers/test1/entity-types/country", {"group_ranking": {"how": "median"}})
        self.assertEqual(bad.status, 400, bad.text)
        await admin.patch("/api/servers/test1/entity-types/country", {"group_ranking": {}})
        payload = (await self.web.get(COUNTRIES)).json()
        self.assertEqual((payload["players_sorted_by"], payload["players_sorted_how"]), ("skill", "average"))

    async def test_a_group_is_ranked_by_its_players_or_by_a_number_of_its_own(self):
        country = self.server.entity_manager.get_entity_type_by_code("country")
        country.data["pack_group_ranking"] = {"stat": "@players"}                      # the packs' default
        payload = (await self.web.get(COUNTRIES)).json()
        self.assertEqual((payload["sorted_by_players_count"], payload["players_sorted_by"]), (True, None))
        self.assertEqual([(row["target_name"], row["players_count"]) for row in payload["items"]][:2], [("FR", 2), ("DE", 1)])
        self.assertTrue(payload["entity_type"]["ranked_by_players"])
        best = next(tile for tile in (await self.web.get("/api/servers/test1/best")).json()["items"]
                    if tile["target_name"] == "FR")
        self.assertEqual((best["value"], best["unit"]), (2, "players"))
        ranked = (await self.web.get(COUNTRIES, players_stat="kills")).json()          # a column clicked still ranks
        self.assertEqual((ranked["players_sorted_by"], ranked["items"][0]["target_name"]), ("kills", "DE"))
        # the admin's choice wins over the pack's, "the average of the main stat" included; {} goes back to the pack's
        admin = await self.as_admin()
        await admin.patch("/api/servers/test1/entity-types/country", {"group_ranking": {"how": "average"}})
        self.assertEqual((await self.web.get(COUNTRIES)).json()["players_sorted_by"], "skill")
        await admin.patch("/api/servers/test1/entity-types/country", {"group_ranking": {}})
        self.assertTrue((await self.web.get(COUNTRIES)).json()["sorted_by_players_count"])

        manager = self.server.entity_manager
        badge = manager.get_entity_type_by_code("badge")
        badge.data["pack_group_ranking"] = {"stat": "info:needed"}
        for name, needed in (("small", 100), ("tall", 30000), ("middle", 2000)):
            await manager.declare_entity(badge, name)
            badge.get_entity_by_targetname(name).set_info_value("needed", needed)
        await self.server.flush()
        for order, expected in (("desc", ["tall", "middle", "small"]), ("asc", ["small", "middle", "tall"])):
            payload = (await self.web.get("/api/servers/test1/entity-types/badge/entities", order=order)).json()
            self.assertEqual(payload["sorted_by_info"], "needed")
            names = [row["target_name"] for row in payload["items"] if row["target_name"] in expected]
            self.assertEqual(names, expected)
        bad = await admin.patch("/api/servers/test1/entity-types/badge", {"group_ranking": {"stat": "info:"}})
        self.assertEqual(bad.status, 400, bad.text)

    async def test_an_admin_chooses_the_columns_of_the_countries_table(self):
        """data.ranking_columns of a group: its head count and its members' stats ("member:<key>"), like any column."""
        default = (await self.web.get(COUNTRIES)).json()
        self.assertIn({"kind": "builtin", "key": "players"}, default["columns"])
        # the members' main stats, per member: the type ranks its groups by their average (the default)
        self.assertIn({"kind": "member_avg", "key": "skill"}, default["columns"])
        admin = await self.as_admin()
        saved = await admin.patch("/api/servers/test1/entity-types/country",
                                  {"ranking_columns": ["@image", "@name", "member:kills", "member_avg:skill",
                                                       "@players"]})
        self.assertEqual(saved.status, 200, saved.text)
        payload = (await self.web.get(COUNTRIES)).json()
        # each column is the figure it names (kills added up, skill per member), whatever the page is ranked by
        self.assertEqual(payload["columns"], [{"kind": "builtin", "key": "image"}, {"kind": "builtin", "key": "name"},
                                              {"kind": "member", "key": "kills"}, {"kind": "member_avg", "key": "skill"},
                                              {"kind": "builtin", "key": "players"}])
        self.assertEqual([stat["stat_key"] for stat in payload["players_stats"]], ["kills", "skill"])
        # a type ranked by the total shows its default columns as totals
        await admin.patch("/api/servers/test1/entity-types/country", {"ranking_columns": [], "group_ranking": {"how": "total"}})
        totals = (await self.web.get(COUNTRIES)).json()
        self.assertIn({"kind": "member", "key": "skill"}, totals["columns"])
        self.assertFalse(any(column["kind"] == "member_avg" for column in totals["columns"]))
        bad = await admin.patch("/api/servers/test1/entity-types/country", {"ranking_columns": ["member:"]})
        self.assertEqual(bad.status, 400, bad.text)

    async def test_the_default_follows_the_servers_choice_of_player_stat(self):
        """Not hard-coded: it is whatever Server.main_stat answers for players (#207, #208)."""
        self.server.main_player_stat = "deaths"
        payload = (await self.web.get(COUNTRIES)).json()
        self.assertEqual(payload["players_sorted_by"], "deaths")
        rows = {row["target_name"]: row for row in payload["items"]}
        self.assertEqual(self.combined(rows["FR"]["players_stats"], "deaths")["value"],
                         self.together("deaths", A, B))

    async def test_the_type_says_what_its_number_one_is_ranked_by(self):
        """The overview's "best of" card (#318): a country's #1 is by the players' main stat added up."""
        types = (await self.web.get("/api/servers/test1/entity-types")).json()["items"]
        by_code = {row["code"]: row for row in types}
        main = self.server.main_stat(self.server.entity_manager.player_entity_type)
        self.assertEqual(by_code["country"]["players_main_stat"], main.stat_key)
        self.assertIsNone(by_code["player"]["players_main_stat"])
        payload = (await self.web.get(COUNTRIES, limit=1)).json()
        self.assertEqual(payload["players_sorted_by"], main.stat_key)

    async def test_the_best_of_card_is_the_first_row_of_each_ranking(self):
        """GET .../best (#305) answers the server page's card in one request, from the rankings it links to."""
        best = {tile["code"]: tile for tile in (await self.web.get("/api/servers/test1/best")).json()["items"]}
        top_player = (await self.web.get("/api/servers/test1/entity-types/player/leaderboard", limit=1,
                                         bots="without")).json()["items"][0]
        self.assertTrue(best["player"]["is_player"])
        self.assertEqual((best["player"]["target_name"], best["player"]["value"]),
                         (top_player["target_name"], top_player["value"]))
        countries = (await self.web.get(COUNTRIES, limit=1)).json()
        top_country = countries["items"][0]
        self.assertEqual(best["country"]["target_name"], top_country["target_name"])
        # ranked by their average (the default), the card says that figure: what a member made above the initial
        combined = self.combined(top_country["players_stats"], countries["players_sorted_by"])
        self.assertEqual(best["country"]["value"],
                         combined["average"] if countries["players_sorted_how"] == "average" else combined["value"])
        self.assertNotIn("server", best)                    # the server itself is not one of its own bests

    async def test_the_best_of_card_is_kept_for_a_minute(self):
        calls = []
        leaderboard = self.web_repo.leaderboard
        self.web_repo.leaderboard = lambda *args, **kwargs: calls.append(args) or leaderboard(*args, **kwargs)
        first = (await self.web.get("/api/servers/test1/best")).json()
        asked = len(calls)
        self.assertGreater(asked, 0)
        self.assertEqual((await self.web.get("/api/servers/test1/best")).json(), first)
        self.assertEqual(len(calls), asked)
        # what the viewer may see is part of the key: an administrator's card is not a visitor's
        admin = await self.as_admin()
        self.assertEqual((await admin.get("/api/servers/test1/best")).status, 200)
        self.assertGreater(len(calls), asked)

    async def test_a_head_count_is_still_the_order_when_asked_for(self):
        """The old default is a column and a sort like any other - the page did not lose it, it stopped being it."""
        payload = (await self.web.get(COUNTRIES, players_stat="kills")).json()
        rows = {row["target_name"]: row for row in payload["items"]}
        self.assertEqual((rows["FR"]["players_count"], rows["DE"]["players_count"]), (2, 1))

    async def test_countries_can_be_ranked_by_how_many_players_are_from_each(self):
        """#269: the Players column sorts like any stat. France has two players and Germany one, but more kills."""
        payload = (await self.web.get(COUNTRIES, by_players_count="true")).json()
        self.assertTrue(payload["sorted_by_players_count"])
        self.assertIsNone(payload["players_sorted_by"])                # not the main stat's default any more
        ranked = [row["target_name"] for row in payload["items"] if row["target_name"] in ("FR", "DE")]
        self.assertEqual(ranked, ["FR", "DE"])
        payload = (await self.web.get(COUNTRIES, by_players_count="true", order="asc")).json()
        ranked = [row["target_name"] for row in payload["items"] if row["target_name"] in ("FR", "DE")]
        self.assertEqual(ranked, ["DE", "FR"])
        counts = [row["players_count"] for row in payload["items"]]
        self.assertEqual(counts, sorted(counts))                       # ascending all the way down

    async def test_a_head_count_and_a_stat_at_once_is_a_400(self):
        response = await self.web.get(COUNTRIES, by_players_count="true", players_stat="kills")
        self.assertEqual(response.status, 400, response.text)

    async def test_a_head_count_ranks_nothing_but_countries(self):
        response = await self.web.get("/api/servers/test1/entity-types/weapon/entities", by_players_count="true")
        self.assertEqual(response.status, 400, response.text)

    async def test_ranked_by_a_stat_of_its_own_a_country_still_counts_its_people(self):
        """The head count is what the players with no row are counted from, even when the page did not rank by it."""
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/country/stats", {
            "stat_key": "visits", "display_name": "Visits", "value_config": {"type": "int", "initial": 0, "section": "general"}})
        self.assertEqual(created.status, 201, created.text)
        payload = (await self.web.get(COUNTRIES, stat="visits")).json()
        rows = {row["target_name"]: row for row in payload["items"]}
        self.assertEqual((rows["FR"]["players_count"], rows["DE"]["players_count"]), (2, 1))
        self.assertEqual(self.combined(rows["FR"]["players_stats"], "kills")["value"], self.together("kills", A, B))

    async def test_the_stat_ranked_by_is_a_column_even_when_it_is_not_a_main_one(self):
        payload = (await self.web.get(COUNTRIES, players_stat="headshots")).json()
        self.assertIn("headshots", [column["stat_key"] for column in payload["players_stats"]])

    async def test_what_cannot_be_ranked_is_refused(self):
        admin = await self.as_admin()
        derived = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "kdr", "display_name": "K/D", "value_config": {
                "type": "float", "initial": 0.0, "formula": "stats.kills / stats.deaths", "section": "combat"}})
        self.assertEqual(derived.status, 201, derived.text)
        for params in ({"players_stat": "nope"}, {"players_stat": "kdr"},
                       {"players_stat": "kills", "stat": "kills"}):
            response = await self.web.get(COUNTRIES, **params)
            self.assertEqual(response.status, 400, f"{params}: {response.text}")
        # only a country has players
        response = await self.web.get("/api/servers/test1/entity-types/weapon/entities", players_stat="kills")
        self.assertEqual(response.status, 400, response.text)

    async def test_another_type_carries_no_players_stats(self):
        payload = (await self.web.get("/api/servers/test1/entity-types/weapon/entities")).json()
        self.assertNotIn("players_stats", payload)
        self.assertTrue(all("players_stats" not in row for row in payload["items"]))
        payload = (await self.web.get("/api/servers/test1/entities/weapon/ak47")).json()
        self.assertNotIn("players_stats", payload)

    # ---------------------------------------------------------------- a country's own page
    async def test_a_country_page_carries_every_player_stat_combined(self):
        payload = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        combined = {stat["stat_key"]: stat for stat in payload["players_stats"]}
        player_type = self.server.entity_manager.player_entity_type
        numeric = {definition.stat_key for definition in player_type.stats.values()
                   if not definition.is_hidden and ser.combined_aggregate(definition) is not None}
        self.assertEqual(set(combined), numeric)
        for key in ("kills", "deaths", "playtime"):
            self.assertEqual(combined[key]["value"], self.together(key, A, B), key)
        self.assertEqual(combined["playtime"]["type"], "duration")       # formatted like a player's
        # ...and in the categories of a player's page
        self.assertEqual(payload["players_sections"], player_type.sections)
        self.assertEqual({key: stat["section"] for key, stat in combined.items()},
                         {key: player_type.section_of(player_type.stats[key]) for key in combined})
        self.assertEqual(payload["players_main_stat"], self.server.main_stat(player_type).stat_key)

    async def test_a_derived_stat_is_its_formula_over_the_totals(self):
        """K/D of France is France's kills over France's deaths, not Alice's ratio plus Bob's."""
        admin = await self.as_admin()
        derived = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "kdr", "display_name": "K/D", "value_config": {
                "type": "float", "initial": 0.0, "formula": "stats.kills / stats.deaths", "section": "combat"}})
        self.assertEqual(derived.status, 201, derived.text)

        payload = (await self.web.get("/api/servers/test1/entities/country/FR")).json()
        kdr = {stat["stat_key"]: stat for stat in payload["players_stats"]}["kdr"]
        kills, deaths = self.together("kills", A, B), self.together("deaths", A, B)
        self.assertAlmostEqual(kdr["value"], kills / deaths)
        # and not the ratios added up, which is what summing it would have said
        ratios = sum(self.player_value(p, "kills") / max(self.player_value(p, "deaths"), 1) for p in (A, B))
        self.assertNotAlmostEqual(kdr["value"], ratios)
        self.assertEqual((kdr["aggregate"], kdr["average"]), ("formula", None))


class CombinedStatsUnitTests(unittest.TestCase):
    """ser.combined_stats on its own: the initial of the players with no row, and the types."""

    def setUp(self):
        self.player = EntityType(1, "player", "Players", {})
        self.definitions = {}
        for stat_id, (key, config) in enumerate({
            "skill": {"type": "int", "initial": 1000},
            "damage": {"type": "float", "initial": 0.0},
            "last_seen_at": {"type": "time", "initial": 0},
            "nickname_hits": {"type": "string", "initial": ""},
            "per_round": {"type": "float", "initial": 0.0, "formula": "stats.damage / stats.skill"},
        }.items(), start=1):
            self.definitions[key] = self.player.add_or_modify_entity_stat(
                id=stat_id, stat_key=key, display_name=key.title(), description=None, value_config=config)

    def test_each_type_combines_the_way_its_meaning_allows(self):
        self.assertEqual(ser.combined_aggregate(self.definitions["skill"]), "sum")
        self.assertEqual(ser.combined_aggregate(self.definitions["last_seen_at"]), "max")
        self.assertEqual(ser.combined_aggregate(self.definitions["per_round"]), "formula")
        self.assertIsNone(ser.combined_aggregate(self.definitions["nickname_hits"]))

    def test_the_total_counts_the_initial_and_the_average_does_not(self):
        """A skill that starts at 1000 gives every player 1000 they did nothing for: the average leaves it out."""
        skill = self.definitions["skill"]
        # three players, two with a row (900 and 1400): SUM() of a BIGINT is a Decimal to the driver
        totals = {skill.id: {"valued": 2, "sum_int": Decimal(2300), "max_int": 1400}}
        combined = ser.combined_stats(self.player, [skill], 3, totals)
        self.assertEqual(combined[0]["value"], 3300)          # the one with no row counts its 1000
        self.assertIsInstance(combined[0]["value"], int)
        self.assertEqual(combined[0]["average"], 100)         # -100, +400 and 0, per member

    def test_a_point_in_time_is_the_latest_one(self):
        seen = self.definitions["last_seen_at"]
        combined = ser.combined_stats(self.player, [seen], 2, {seen.id: {"valued": 2, "max_int": 1700000000}})
        self.assertEqual((combined[0]["value"], combined[0]["average"]), (1700000000, None))

    def test_a_derived_stat_reads_the_totals(self):
        skill, damage, per = self.definitions["skill"], self.definitions["damage"], self.definitions["per_round"]
        inputs = ser.combined_inputs(self.player, [per])
        self.assertEqual({one.stat_key for one in inputs}, {"skill", "damage"})
        totals = {skill.id: {"valued": 2, "sum_int": 4000}, damage.id: {"valued": 2, "sum_real": 1000.0}}
        combined = ser.combined_stats(self.player, [per], 2, totals, inputs)
        self.assertAlmostEqual(combined[0]["value"], 0.25)

    def test_a_string_is_left_out(self):
        self.assertEqual(ser.combined_stats(self.player, [self.definitions["nickname_hits"]], 3, {}), [])
