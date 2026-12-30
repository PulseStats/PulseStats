"""
The global player search (GET /api/players/search): one search box for every server and game a community runs.

Three servers: test1 (the css pack, the WebBase one), test2 (a second CS:S server) and tf1 (another game). The
same SteamID on two of them is ONE person with two servers; a SteamID typed in any spelling finds them; a hidden
server, and a player who hid their profile, are only found by whoever may see them; and the search is bounded:
fewer than two characters of a name is refused before anything is read.
"""
from __future__ import annotations

from datetime import timedelta

from pulsestats.utils.common import parse_steam_id, utcnow
from tests.WebClient import WebClient
from tests.test_web_api import WebBase

DOLLY = "76561198261281541"          # STEAM_1:1:150507906, [U:1:301015813]
DOLLY_STEAM2 = "STEAM_1:1:150507906"
DOLLY_STEAM3 = "[U:1:301015813]"
OTHER = "76561198000000042"


class ParseSteamIdTests(WebBase):
    async def test_every_spelling_is_the_same_steam64(self):
        for spelling in (DOLLY, DOLLY_STEAM2, "STEAM_0:1:150507906", DOLLY_STEAM3, "U:1:301015813",
                         f"https://steamcommunity.com/profiles/{DOLLY}", f"steamcommunity.com/profiles/{DOLLY}/"):
            self.assertEqual(parse_steam_id(spelling), DOLLY, spelling)

    async def test_a_search_also_reads_a_bare_account_id(self):
        from pulsestats.utils.common import search_steam64
        for spelling in (DOLLY, DOLLY_STEAM2, DOLLY_STEAM3, "301015813", " 301015813 "):
            self.assertEqual(search_steam64(spelling), DOLLY, spelling)
        for text in ("Dolly", "0", "99999999999", "", "STEAM_1:2:5"):
            self.assertIsNone(search_steam64(text), text)

    async def test_names_and_bare_numbers_are_not_steam_ids(self):
        for text in ("Dolly", "1337", "301015813", "STEAM_1:2:5", "[U:1:0]", "BOT_Jerry", "",
                     "https://steamcommunity.com/id/dolly"):
            self.assertIsNone(parse_steam_id(text), text)


class GlobalPlayerSearchTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        self.visitor = WebClient(self.app)      # signed in as nobody: the public site
        created = await self.admin.post("/api/servers", {"game": "css", "name": "CS:S #2", "short_name": "test2",
                                                         "ip": "203.0.113.20", "port": 27016,
                                                         "pack": "css_default.json"})
        self.assertEqual(created.status, 201, created.text)
        self.test2 = self.handler.server_manager.servers[created.json()["id"]]
        game = await self.admin.post("/api/games", {"name": "Team Fortress 2", "short_name": "tf2"})
        self.assertEqual(game.status, 201, game.text)
        created = await self.admin.post("/api/servers", {"game": "tf2", "name": "TF2 #1", "short_name": "tf1",
                                                         "ip": "203.0.113.30", "port": 27015})
        self.assertEqual(created.status, 201, created.text)
        self.tf1 = self.handler.server_manager.servers[created.json()["id"]]

    async def player(self, server, target, name, days_ago=0, hide_profile=False):
        player_type = server.entity_manager.player_entity_type
        entity = await server.entity_manager.get_or_create_entity(player_type, target)
        self.repo.upsert_player_profile(entity.id, name, "198.51.100.7")
        self.repo.players[entity.id]["last_seen"] = utcnow() - timedelta(days=days_ago)
        if hide_profile:
            self.repo.update_player_privacy(entity.id, False, True)
        return entity

    async def search(self, client=None, **params):
        response = await (client or self.visitor).get("/api/players/search", **params)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_the_same_steam_id_on_several_servers_is_one_person(self):
        await self.player(self.server, DOLLY, "Dolly", days_ago=3)
        await self.player(self.test2, DOLLY, "Dolly", days_ago=1)
        await self.player(self.tf1, DOLLY, "Dolly the Spy", days_ago=5)
        await self.player(self.server, OTHER, "Dollar Bill")

        body = await self.search(q="doll")
        self.assertEqual([item["target_name"] for item in body["items"]].count(DOLLY), 1)
        dolly = next(item for item in body["items"] if item["target_name"] == DOLLY)
        # where they were seen most recently first, each with its game
        self.assertEqual([entry["server"] for entry in dolly["servers"]], ["test2", "test1", "tf1"])
        self.assertEqual({entry["game"] for entry in dolly["servers"]}, {"css", "tf2"})
        self.assertEqual(dolly["name"], "Dolly")                 # the name of where they were last seen
        self.assertEqual(dolly["steam_ids"]["steam32"], "STEAM_0:1:150507906")     # as CS:S writes it
        self.assertEqual(dolly["match"], "prefix")
        self.assertEqual(body["servers_searched"], 3)
        # the css servers rank by a main stat, and every server entry says which and how much
        self.assertIsNotNone(next(entry for entry in dolly["servers"] if entry["server"] == "test1")["main_stat"])

    async def test_an_exact_name_comes_before_a_prefix_and_a_prefix_before_a_contains(self):
        await self.player(self.server, "76561198000000001", "xDollyx", days_ago=0)
        await self.player(self.server, "76561198000000002", "Dollymix", days_ago=0)
        await self.player(self.server, "76561198000000003", "dolly", days_ago=9)
        body = await self.search(q="Dolly")
        self.assertEqual([item["name"] for item in body["items"]], ["dolly", "Dollymix", "xDollyx"])
        self.assertEqual([item["match"] for item in body["items"]], ["exact", "prefix", "contains"])

    async def test_a_steam_id_in_any_spelling_finds_them_exactly(self):
        await self.player(self.server, DOLLY, "Dolly")
        await self.player(self.tf1, DOLLY, "Dolly")
        await self.player(self.server, OTHER, "Somebody")
        for spelling in (DOLLY, DOLLY_STEAM2, DOLLY_STEAM3, f"https://steamcommunity.com/profiles/{DOLLY}"):
            body = await self.search(q=spelling)
            self.assertEqual(body["matched_by"], "steam_id", spelling)
            self.assertEqual(body["steam64"], DOLLY)
            self.assertEqual([item["target_name"] for item in body["items"]], [DOLLY], spelling)
            self.assertEqual(len(body["items"][0]["servers"]), 2)
            self.assertEqual(body["items"][0]["match"], "exact")

    async def test_game_and_server_narrow_the_search(self):
        await self.player(self.server, DOLLY, "Dolly")
        await self.player(self.tf1, DOLLY, "Dolly")
        only_tf2 = await self.search(q="dolly", game="tf2")
        self.assertEqual([entry["server"] for entry in only_tf2["items"][0]["servers"]], ["tf1"])
        only_test1 = await self.search(q="dolly", server="test1")
        self.assertEqual([entry["server"] for entry in only_test1["items"][0]["servers"]], ["test1"])
        self.assertEqual((await self.visitor.get("/api/players/search", q="dolly", game="nope")).status, 404)
        self.assertEqual((await self.visitor.get("/api/players/search", q="dolly", server="nope")).status, 404)

    async def test_a_hidden_server_is_only_searched_with_hidden_view(self):
        await self.player(self.server, DOLLY, "Dolly")
        await self.player(self.test2, DOLLY, "Dolly")
        self.test2.hidden = True
        visitor = await self.search(q="dolly")
        self.assertEqual([entry["server"] for entry in visitor["items"][0]["servers"]], ["test1"])
        self.assertEqual(visitor["servers_searched"], 2)
        # naming it is a 404, as its own pages are: a visitor cannot tell whether it exists
        self.assertEqual((await self.visitor.get("/api/players/search", q="dolly", server="test2")).status, 404)
        admin = await self.search(self.admin, q="dolly")
        self.assertEqual({entry["server"] for entry in admin["items"][0]["servers"]}, {"test1", "test2"})

    async def test_a_hidden_profile_is_not_found_by_a_visitor(self):
        await self.player(self.server, DOLLY, "Dolly", hide_profile=True)
        await self.player(self.tf1, DOLLY, "Dolly")
        visitor = await self.search(q="dolly")
        # found where they did not hide, and nowhere else - not even by their SteamID
        self.assertEqual([entry["server"] for entry in visitor["items"][0]["servers"]], ["tf1"])
        by_id = await self.search(q=DOLLY_STEAM2)
        self.assertEqual([entry["server"] for entry in by_id["items"][0]["servers"]], ["tf1"])
        self.assertNotIn("hide_profile", by_id["items"][0]["servers"][0])
        admin = await self.search(self.admin, q="dolly")
        servers = {entry["server"]: entry for entry in admin["items"][0]["servers"]}
        self.assertEqual(set(servers), {"test1", "tf1"})
        self.assertTrue(servers["test1"]["hide_profile"])

    async def test_fewer_than_two_characters_of_a_name_is_refused(self):
        await self.player(self.server, DOLLY, "D")
        for text in ("", " ", "D", " D "):
            response = await self.visitor.get("/api/players/search", q=text)
            self.assertIn(response.status, (400, 422), text)
        self.assertEqual(len((await self.search(q="Do")).get("items")), 0)

    async def test_the_answer_is_capped_at_limit_people(self):
        for number in range(6):
            await self.player(self.server, f"7656119800000010{number}", f"Clone {number}")
        body = await self.search(q="clone", limit=4)
        self.assertEqual(len(body["items"]), 4)
        self.assertTrue(body["more"])
        self.assertEqual((await self.visitor.get("/api/players/search", q="clone", limit=500)).status, 422)

    async def test_a_name_they_used_before_finds_them_after_the_current_names(self):
        dolly = await self.player(self.server, DOLLY, "Somebody else now", days_ago=0)
        self.repo.record_player_change(dolly.id, "name", "OldDolly")
        await self.player(self.server, OTHER, "xdollyx", days_ago=5)
        body = await self.search(q="olddol")
        self.assertEqual([(item["target_name"], item["matched_on"], item["matched_value"]) for item in body["items"]],
                         [(DOLLY, "old_name", "OldDolly")])
        self.assertEqual(body["items"][0]["name"], "Somebody else now")
        # a current name, even only containing the text, comes before an old one
        body = await self.search(q="dolly")
        self.assertEqual([item["target_name"] for item in body["items"]], [OTHER, DOLLY])
        self.assertEqual([item["matched_on"] for item in body["items"]], ["name", "old_name"])

    async def test_an_address_is_searched_only_by_who_may_see_addresses(self):
        dolly = await self.player(self.server, DOLLY, "Dolly")          # current address 198.51.100.7
        self.repo.record_player_change(dolly.id, "ip", "203.0.113.99")
        await self.player(self.test2, OTHER, "Other")
        visitor = await self.search(q="203.0.113")
        self.assertEqual(visitor["items"], [])
        self.assertFalse(visitor["searched_ips"])
        admin = await self.search(self.admin, q="203.0.113")
        self.assertTrue(admin["searched_ips"])
        self.assertEqual([(item["target_name"], item["matched_on"], item["matched_value"], item["match"])
                          for item in admin["items"]], [(DOLLY, "ip", "203.0.113.99", "prefix")])
        # the whole of an address they have is an exact match; every player of it is found (OTHER has it too)
        exact = await self.search(self.admin, q="198.51.100.7")
        self.assertEqual({item["target_name"] for item in exact["items"]}, {DOLLY, OTHER})
        self.assertEqual({item["match"] for item in exact["items"]}, {"exact"})

    async def test_a_bare_account_id_finds_them_and_still_the_names_that_hold_it(self):
        await self.player(self.server, DOLLY, "Dolly")
        await self.player(self.server, OTHER, "fan of 301015813")
        body = await self.search(q="301015813")
        found = {item["target_name"]: item["matched_on"] for item in body["items"]}
        self.assertEqual(found, {DOLLY: "steam_id", OTHER: "name"})
        self.assertEqual(body["items"][0]["target_name"], DOLLY)          # the account first: an exact match

    async def test_a_servers_own_searches_take_any_spelling(self):
        """The Players page, the daily ranking and an award's winner, not only the header's search."""
        await self.player(self.server, DOLLY, "Dolly")
        await self.player(self.server, OTHER, "Other")
        spellings = (DOLLY, DOLLY_STEAM2, "STEAM_0:1:150507906", DOLLY_STEAM3, "U:1:301015813", "301015813",
                     f"https://steamcommunity.com/profiles/{DOLLY}")
        for spelling in spellings:
            response = await self.visitor.get("/api/servers/test1/players", search=spelling)
            self.assertEqual(response.status, 200, response.text)
            self.assertEqual([item["target_name"] for item in response.json()["items"]], [DOLLY], spelling)

    def test_the_sql_matches_the_steam_id_exactly_and_names_as_before(self):
        from pulsestats.api.web.repository import _steam_match
        self.assertEqual(_steam_match(DOLLY_STEAM3), (" OR e.target_name = %s", [DOLLY]))
        self.assertEqual(_steam_match("301015813"), (" OR e.target_name = %s", [DOLLY]))
        self.assertEqual(_steam_match("Dolly"), ("", []))

    async def test_a_servers_players_page_finds_old_names_and_for_admins_addresses(self):
        dolly = await self.player(self.server, DOLLY, "Dolly")
        self.repo.record_player_change(dolly.id, "name", "OldDolly")
        self.repo.record_player_change(dolly.id, "ip", "203.0.113.99")
        await self.player(self.server, OTHER, "Other")
        found = lambda body: [item["target_name"] for item in body["items"]]
        response = await self.visitor.get("/api/servers/test1/players", search="olddolly")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(found(response.json()), [DOLLY])
        response = await self.visitor.get("/api/servers/test1/players", search="203.0.113")
        self.assertEqual(found(response.json()), [])
        response = await self.admin.get("/api/servers/test1/players", search="203.0.113")
        self.assertEqual(found(response.json()), [DOLLY])

    async def test_a_like_wildcard_is_taken_literally(self):
        await self.player(self.server, DOLLY, "x_x")
        await self.player(self.server, OTHER, "xax")
        body = await self.search(q="x_x")
        self.assertEqual([item["name"] for item in body["items"]], ["x_x"])
