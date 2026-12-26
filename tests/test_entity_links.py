"""
The rankings an entity's page shows (entity/links.py): "Most FN P90 kills" on the P90, who plays each team the most,
who did the most on a map. A link is declared on one entity (`data.links`, a pack entity's `links`) or on a whole
type (`data.links`), by a stat key that may name the entity it is shown on, by the category the pack already tagged
its stats with, or - on a type that keeps a breakdown - by a column of that breakdown.
"""
import copy
import unittest

from pulsestats.api.web import packs
from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from pulsestats.entity import links
from pulsestats.entity.EntityType import EntityType
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.test_breakdowns import BreakdownBase
from tests.test_integration import A, B, C, PACK
from tests.test_pack_files import ROOT, imp as tool
from tests.test_web_api import ADMIN_PASSWORD


class ParseTests(unittest.TestCase):
    def test_the_three_ways_of_naming_what_is_ranked(self):
        specs = links.parse_links([
            {"entity_type": "player", "stat_key": "kills_p90", "display_name": "Most P90 kills"},
            {"stat_key": "kills_{target_name}"},
            {"category": "weapon", "limit": 10, "order": "asc"},
            {"category": True},
            {"source": "breakdown", "stat_key": "periods"},
        ])
        self.assertEqual(specs[0], links.LinkSpec("player", "kills_p90", None, "Most P90 kills"))
        self.assertEqual(specs[1].entity_type, "player")                  # players when it does not say
        self.assertEqual((specs[2].category, specs[2].limit, specs[2].order), ("weapon", 10, "asc"))
        self.assertIs(specs[3].category, True)
        self.assertEqual(specs[4].source, "breakdown")

    def test_a_wrong_shape_says_what_is_wrong(self):
        for bad in ("kills", [{"stat_key": "kills", "category": "weapon"}], [{}], [{"stat_key": "kills x"}],
                    [{"stat_key": "kills_{name}"}], [{"stat_key": "kills", "colour": "red"}],
                    [{"stat_key": "kills", "source": "map"}], [{"stat_key": "kills", "limit": 0}],
                    [{"stat_key": "kills", "limit": True}], [{"stat_key": "kills", "order": "up"}],
                    [{"stat_key": "kills", "display_name": ""}], [{"category": "weapon", "source": "breakdown"}],
                    [{"entity_type": "weapon", "source": "breakdown", "stat_key": "kills"}],
                    [{"stat_key": "kills"}] * (links.MAX_LINKS + 1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                links.parse_links(bad)

    def test_a_type_refuses_links_it_could_not_draw(self):
        EntityType.check_data({"links": [{"category": "weapon"}]})
        with self.assertRaises(ValueError):
            EntityType.check_data({"links": [{"category": 3}]})

    def test_the_names_are_put_in(self):
        self.assertEqual(links.fill_stat_key("kills_{target_name}", "P90"), "kills_P90")
        self.assertEqual(links.fill_stat_key("kills_{target_name_lower}", "P90"), "kills_p90")
        spec = links.parse_link({"stat_key": "kills", "display_name": "{stat} with the {name} ({target_name})"}, "x")
        self.assertEqual(links.title(spec, "Kills", "FN P90", "p90"), "Kills with the FN P90 (p90)")
        self.assertEqual(links.title(links.parse_link({"stat_key": "kills"}, "x"), "FN P90 kills", "", ""),
                         "Most FN P90 kills")
        self.assertEqual(links.title(links.parse_link({"stat_key": "kills", "order": "asc"}, "x"), "Deaths", "", ""),
                         "Least Deaths")


class LinkWebTests(BreakdownBase):
    """games/css_default.json links its weapons, teams, hit groups and maps: the pages of a server running it."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.settings.update(Config.flat_defaults())
        self.web_repo = MemoryWebRepository(self.repo)
        self.app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        self.app.state.context = WebContext(self.handler, self.web_repo)
        self.web = WebClient(self.app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        # every kill is with the AK-47 (tests.test_integration.death): Bob 3, Alice 2, Carl none
        for name, kills in (("ze_a", ((A, C), (A, C), (B, C))), ("ze_b", ((B, C),)), ("ze_a", ((B, A),))):
            await self.play_a_map(name, kills=kills)
            await self.end_map(name)
        await self.server.flush()

    async def as_admin(self) -> WebClient:
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)
        return self.web

    async def links(self, code, target, client=None):
        response = await (client or self.web).get(f"/api/servers/test1/entities/{code}/{target}/links")
        self.assertEqual(response.status, 200, response.text)
        return {item["display_name"]: item for item in response.json()["items"]}

    @staticmethod
    def rows(link):
        return [(row["target_name"], row["value"]) for row in link["items"]]

    async def test_a_weapon_ranks_its_players_by_every_stat_about_it(self):
        blocks = await self.links("weapon", "ak47")
        kills = blocks["Most Kalashnikov AK-47 kills"]
        self.assertEqual(self.rows(kills), [(B, 3), (A, 2)])          # Carl has none: not "the most" of anything
        self.assertEqual((kills["stat_key"], kills["source"], kills["entity_type"]), ("kills_ak47", "stat", "player"))
        self.assertEqual(kills["items"][0]["position"], 1)
        self.assertFalse(kills["more"])
        self.assertEqual(blocks["Most Kalashnikov AK-47 headshots"]["items"], [])   # a ranking nobody is in yet
        self.assertNotIn("Most FN P90 kills", blocks)                    # another weapon's stats are its own

    async def test_a_team_ranks_its_players_by_the_time_and_the_kills_on_it(self):
        for player, team in ((A, "ct"), (B, "t"), (C, "ct")):
            await self.c.push_events({"name": "player_team", "data": {"player": player, "team": team}})
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_c"}})
        await self.c.push_events({"name": "player_death", "data": {"attacker": A, "victim": B, "weapon": "ak47"}},
                                 {"name": "player_death", "data": {"attacker": B, "victim": C, "weapon": "ak47"}},
                                 {"name": "player_death", "data": {"attacker": A, "victim": B, "weapon": "ak47"}})
        await self.server.flush()
        ct = await self.links("team", "ct")
        self.assertEqual(self.rows(ct["Most Kills as a CT"]), [(A, 2)])
        self.assertIn("Most Time as a CT", ct)
        self.assertEqual(self.rows((await self.links("team", "t"))["Most Kills as a T"]), [(B, 1)])

    async def test_a_team_ranks_the_maps_it_won_and_a_map_names_who_wins_on_it(self):
        for name, winners in (("ze_a", ("ct", "ct", "t")), ("ze_b", ("ct",))):
            for winner in winners:
                await self.c.push_events({"name": "round_end", "data": {"winner": winner, "team": winner, "map": name, "duration": 300}})
        await self.server.flush()
        won = (await self.links("team", "ct"))["Maps it won the most"]
        self.assertEqual((won["entity_type"], self.rows(won)), ("map", [("ze_a", 2), ("ze_b", 1)]))
        self.assertEqual(self.rows((await self.links("team", "t"))["Maps it won the most"]), [("ze_a", 1)])
        page = (await self.web.get("/api/servers/test1/entities/map/ze_a")).json()
        wins = page["favourites"][0]
        self.assertEqual((wins["display_name"], wins["entity_type"], wins["target_name"], wins["value"]),
                         ("Most team wins", "team", "ct", 2))
        self.assertEqual([(row["target_name"], row["value"], row["type"]) for row in wins["ranking"]],
                         [("ct", 2, "int"), ("t", 1, "int")])                       # every team, for the map's own page
        # ...and the page behind it, as a player's favourite has
        whole = await self.web.get("/api/servers/test1/entities/map/ze_a/favourites/wins")
        self.assertEqual(whole.status, 200, whole.text)
        whole = whole.json()
        self.assertEqual((whole["owner"]["type"], whole["owner"]["target_name"], whole["display_name"]),
                         ("map", "ze_a", "Most team wins"))
        self.assertEqual([(row["target_name"], [stat["value"] for stat in row["stats"]]) for row in whole["ranking"]],
                         [("ct", [2]), ("t", [1])])
        self.assertEqual(len(whole["score_columns"]), 2)
        for gone in ("map/ze_a/favourites/nope", "map/nowhere/favourites/wins"):
            self.assertEqual((await self.web.get(f"/api/servers/test1/entities/{gone}")).status, 404, gone)

    async def test_a_map_ranks_its_own_players_by_what_they_did_on_it(self):
        blocks = await self.links("map", "ze_a")
        self.assertEqual(list(blocks), ["Played it the most", "Most time", "Most kills"])
        kills = blocks["Most kills"]
        self.assertEqual((kills["source"], kills["stat_key"]), ("breakdown", "kills"))
        self.assertEqual(self.rows(kills), [(A, 2), (B, 2)])
        self.assertEqual([value for _, value in self.rows(blocks["Played it the most"])], [2, 2, 2])
        self.assertEqual(self.rows((await self.links("map", "ze_b"))["Most kills"]), [(B, 1)])

    async def test_an_entitys_own_links_come_first_and_the_same_ranking_is_shown_once(self):
        weapon_type = self.server.entity_manager.get_entity_type(code="weapon")
        await self.server.entity_manager.declare_entity(weapon_type, "ak47", {"display_name": "AK-47", "links": [
            {"entity_type": "player", "stat_key": "kills_ak47", "display_name": "Who owns the {name}", "limit": 1},
            {"entity_type": "player", "stat_key": "deaths", "order": "asc"}]}, overwrite=True)
        blocks = list((await self.links("weapon", "ak47")).values())
        self.assertEqual(blocks[0]["display_name"], "Who owns the AK-47")
        self.assertEqual((self.rows(blocks[0]), blocks[0]["more"], blocks[0]["owned"]), ([(B, 3)], True, True))
        self.assertEqual(blocks[1]["display_name"], "Least Deaths")
        self.assertEqual([block["stat_key"] for block in blocks].count("kills_ak47"), 1)   # not again from the type
        self.assertFalse(blocks[-1]["owned"])

    async def test_a_link_to_a_stat_this_entity_has_no_version_of_is_not_shown(self):
        await self.server.entity_manager.register_entity_type("weapon", "Weapons", {
            **self.server.entity_manager.get_entity_type(code="weapon").data,
            "links": [{"stat_key": "kills_{target_name}"}, {"stat_key": "nope_{target_name}"},
                      {"entity_type": "nobody", "stat_key": "kills"}]})
        self.assertEqual(list(await self.links("weapon", "ak47")), ["Most Kalashnikov AK-47 kills"])

    async def test_a_hidden_profile_is_not_in_the_rankings(self):
        await self.c.set_player_privacy(B, hide_rank=False, hide_profile=True)
        self.assertEqual(self.rows((await self.links("weapon", "ak47"))["Most Kalashnikov AK-47 kills"]), [(A, 2)])
        self.assertNotIn(B, [row[0] for row in self.rows((await self.links("map", "ze_a"))["Most kills"])])
        admin = await self.as_admin()
        self.assertEqual(self.rows((await self.links("weapon", "ak47", admin))["Most Kalashnikov AK-47 kills"]),
                         [(B, 3), (A, 2)])

    async def test_each_ranking_is_a_tab_of_the_page_whole_and_paged(self):
        entity = (await self.web.get("/api/servers/test1/entities/weapon/ak47")).json()
        tabs = {link["display_name"]: link["key"] for link in entity["links"]}
        self.assertEqual(list(tabs), ["Most Kalashnikov AK-47 kills", "Most Kalashnikov AK-47 headshots"])
        path = f"/api/servers/test1/entities/weapon/ak47/links/{tabs['Most Kalashnikov AK-47 kills']}"
        first = (await self.web.get(path, limit=1)).json()
        self.assertEqual((self.rows(first), first["total"], first["stat_key"]), ([(B, 3)], 2, "kills_ak47"))
        second = (await self.web.get(path, limit=1, offset=1)).json()
        self.assertEqual((self.rows(second), second["items"][0]["position"]), ([(A, 2)], 2))
        empty = (await self.web.get(f"/api/servers/test1/entities/weapon/ak47/links/"
                                    f"{tabs['Most Kalashnikov AK-47 headshots']}")).json()
        self.assertEqual((empty["items"], empty["total"]), ([], 0))      # nobody has any: nobody is ranked
        on_map = {link["display_name"]: link["key"]
                  for link in (await self.web.get("/api/servers/test1/entities/map/ze_a")).json()["links"]}
        ranked = (await self.web.get(f"/api/servers/test1/entities/map/ze_a/links/{on_map['Most kills']}"))
        self.assertEqual(self.rows(ranked.json()), [(A, 2), (B, 2)])
        response = await self.web.get("/api/servers/test1/entities/weapon/ak47/links/stat:player:nope:desc")
        self.assertEqual(response.status, 404)

    async def test_an_admin_chooses_a_types_links_and_a_pack_loaded_again_keeps_the_choice(self):
        admin = await self.as_admin()
        mine = [{"entity_type": "player", "stat_key": "kills_{target_name}", "display_name": "Top {name} users"}]
        response = await admin.request("PATCH", "/api/servers/test1/entity-types/weapon", json_body={"links": mine})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(list(await self.links("weapon", "ak47")), ["Top ak47 users"])
        pack_weapon = next(item for item in PACK["entity_types"] if item["code"] == "weapon")
        await self.server.entity_manager.manage_entity_type_registry(pack_weapon)       # a plugin's reconnect
        weapon_type = self.server.entity_manager.get_entity_type(code="weapon")
        self.assertEqual(weapon_type.data["links"], mine)
        self.assertEqual(weapon_type.data["pack_links"], pack_weapon["data"]["links"])
        self.assertEqual(list(await self.links("weapon", "ak47")), ["Top ak47 users"])
        await admin.request("PATCH", "/api/servers/test1/entity-types/weapon", json_body={"links": []})
        self.assertEqual(await self.links("weapon", "ak47"), {})                      # none, not the pack's
        await admin.request("PATCH", "/api/servers/test1/entity-types/weapon", json_body={"links": None})
        self.assertIn("Most Kalashnikov AK-47 kills", await self.links("weapon", "ak47"))   # the pack's again
        response = await admin.request("PATCH", "/api/servers/test1/entity-types/weapon",
                                       json_body={"links": [{"stat_key": "a b"}]})
        self.assertEqual(response.status, 400, response.text)

    async def test_an_admin_gives_one_entity_its_own_links_and_a_pack_leaves_them(self):
        admin = await self.as_admin()
        mine = [{"entity_type": "player", "stat_key": "deaths", "display_name": "Fed the {name}", "order": "asc"}]
        response = await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47", json_body={"links": mine})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(list(await self.links("weapon", "ak47"))[0], "Fed the ak47")
        entity = self.server.entity_manager.get_entity_type(code="weapon").get_entity_by_targetname("ak47")
        self.assertEqual((entity.data["links"], entity.data["links_source"]), (mine, "manual"))
        await packs._apply_entity(self.server, {"entity_type": "weapon", "target_name": "ak47",
                                                "links": [{"entity_type": "player", "stat_key": "kills"}]})
        self.assertEqual(entity.data["links"], mine)                                  # the panel's stays
        response = await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47", json_body={"links": None})
        self.assertEqual(response.status, 200, response.text)
        self.assertNotIn("links", entity.data)
        self.assertNotIn("Fed the ak47", await self.links("weapon", "ak47"))
        response = await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47",
                                       json_body={"links": [{"category": 3}]})
        self.assertEqual(response.status, 400, response.text)

    async def test_one_entity_hides_a_ranking_its_type_gives_every_entity(self):
        admin = await self.as_admin()
        entity = (await admin.get("/api/servers/test1/entities/weapon/ak47")).json()
        inherited = {link["display_name"]: link for link in entity["type_links"]}
        self.assertFalse(inherited["Most Kalashnikov AK-47 headshots"]["hidden"])
        key = inherited["Most Kalashnikov AK-47 headshots"]["key"]
        response = await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47",
                                       json_body={"hidden_links": [key]})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(list(await self.links("weapon", "ak47")), ["Most Kalashnikov AK-47 kills"])
        entity = (await admin.get("/api/servers/test1/entities/weapon/ak47")).json()
        self.assertEqual([link["display_name"] for link in entity["links"]], ["Most Kalashnikov AK-47 kills"])
        self.assertTrue(next(link for link in entity["type_links"] if link["key"] == key)["hidden"])
        self.assertEqual((await admin.get(f"/api/servers/test1/entities/weapon/ak47/links/{key}")).status, 404)
        await self.c.push_events({"name": "player_death", "data": {"attacker": A, "victim": B, "weapon": "p90"}})
        self.assertIn("Most FN P90 headshots", await self.links("weapon", "p90"))   # only the AK-47 hides it
        await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47", json_body={"hidden_links": []})
        self.assertEqual(len(await self.links("weapon", "ak47")), 2)
        response = await admin.request("PATCH", "/api/servers/test1/entities/weapon/ak47",
                                       json_body={"hidden_links": "all"})
        self.assertIn(response.status, (400, 422), response.text)                       # not a list of keys

    async def test_an_unknown_entity_is_a_404(self):
        response = await self.web.get("/api/servers/test1/entities/weapon/nothing_like_it/links")
        self.assertEqual(response.status, 404)

    async def test_the_panel_refuses_broken_links(self):
        admin = await self.as_admin()
        response = await admin.request("PATCH", "/api/servers/test1/entity-types/weapon",
                                       json_body={"data": {"auto_create": True, "links": [{"stat_key": 3}]}})
        self.assertEqual(response.status, 400, response.text)
        response = await admin.request("POST", "/api/servers/test1/entity-types/team/entities",
                                       json_body={"target_name": "vip", "data": {"links": "kills"}})
        self.assertEqual(response.status, 400, response.text)

    async def test_a_packs_entity_carries_its_links_and_a_pack_loaded_again_updates_them(self):
        first = [{"entity_type": "player", "stat_key": "kills_as_ct", "display_name": "Best CT"}]
        await packs._apply_entity(self.server, {"entity_type": "team", "target_name": "ct", "links": first})
        team = self.server.entity_manager.get_entity_type(code="team").get_entity_by_targetname("ct")
        self.assertEqual(team.data["links"], first)
        second = [{"entity_type": "player", "stat_key": "ct_time", "display_name": "Most loyal CT"}]
        await packs._apply_entity(self.server, {"entity_type": "team", "target_name": "ct", "links": second})
        self.assertEqual(team.data["links"], second)
        with self.assertRaises(ValueError):
            await packs._apply_entity(self.server, {"entity_type": "team", "target_name": "ct", "links": [{}]})


class PackTests(unittest.TestCase):
    """tools/import_pack_to_defaults.py refuses a link that would never show."""

    def errors(self, change):
        bundle = copy.deepcopy(tool.load_pack(ROOT / "games" / "css_default.json"))
        change(bundle)
        return [error for error in tool.validate_pack(bundle) if "links" in error]

    @staticmethod
    def type_data(bundle, code):
        return next(item for item in bundle["entity_types"] if item["code"] == code)["data"]

    def test_the_shipped_packs_link_their_weapons_teams_hit_groups_and_maps(self):
        self.assertEqual(self.errors(lambda bundle: None), [])
        for name in ("source_default.json", "css_zombie.json", "css_ze.json", "tf2.json"):
            bundle = tool.load_pack(ROOT / "games" / name)
            self.assertEqual([error for error in tool.validate_pack(bundle) if "links" in error], [], name)

    def test_a_stat_that_does_not_exist_is_refused(self):
        def change(bundle):
            self.type_data(bundle, "weapon")["links"] = [{"stat_key": "kils_{target_name}"}]
            self.type_data(bundle, "team")["links"] = [{"stat_key": "nope"}]
            self.type_data(bundle, "hitgroup")["links"] = [{"stat_key": "kills", "source": "breakdown"}]
            self.type_data(bundle, "map")["links"] = [{"stat_key": "kpd", "source": "breakdown"}]
        errors = self.errors(change)
        self.assertEqual(len(errors), 4, errors)
        self.assertTrue(any("keeps no breakdown" in error for error in errors))

    def test_an_entitys_links_are_checked_against_that_entity(self):
        def change(bundle):
            team = next(item for item in bundle["entities"] if item["target_name"] == "ct")
            team["links"] = [{"stat_key": "ct_time", "display_name": "Most loyal"}, {"category": "playtime"}]
            weapon = next(item for item in bundle["entities"] if item["target_name"] == "p90")
            weapon["links"] = [{"stat_key": "kills_{target_name}"}, {"stat_key": "kills_ak47_typo"}]
            hitgroup = next(item for item in bundle["entities"] if item["entity_type"] == "hitgroup")
            hitgroup["links"] = [{"category": "weapon"}]
        errors = self.errors(change)
        self.assertEqual(len(errors), 2, errors)
        self.assertTrue(any("p90" in error and "kills_ak47_typo" in error for error in errors))
        self.assertEqual(tool.entity_data({"target_name": "ct", "links": [{"stat_key": "ct_time"}]}),
                         {"links": [{"stat_key": "ct_time"}]})
