"""
A player who hid their profile (`hide_profile`), for a visitor without `players.view_sensitive`: where a row is about
somebody else too, it stays without saying who they are, and neither their name nor their SteamID finds them.
"""
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.WebClient import WebClient

S = "/api/servers/test1"
CHAT = f"{S}/entity-types/chat/entities"


class HiddenProfileTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bobby", 2)
        await self.game.push_events(
            death(1, A, B), death(2, A, B),
            {"name": "chat_message", "data": {"player": A, "chat": "m1", "text": "hello"}},
            {"name": "chat_message", "data": {"player": B, "chat": "m2", "text": "rush"}},
        )
        await self.server.flush()
        player_type = self.server.entity_manager.player_entity_type
        self.repo.players[self.repo.entities[(player_type.id, B)]]["hide_profile"] = True
        self.admin = await self.as_admin()
        self.visitor = WebClient(self.app)

    async def get(self, path, client=None, expected=200, **query):
        response = await (client or self.visitor).get(path, **query)
        self.assertEqual(response.status, expected, response.text)
        return response

    def assertUnnamed(self, response):
        self.assertNotIn("Bobby", response.text)
        self.assertNotIn(B, response.text)

    async def test_an_opponent_keeps_their_row_without_a_name(self):
        path = f"{S}/players/{A}/opponents"
        response = await self.get(path, stat="kills")
        self.assertUnnamed(response)
        section = response.json()["sections"][0]
        self.assertEqual((section["total"], section["opponents_count"]), (2, 1))
        row = section["opponents"][0]
        self.assertEqual((row["name"], row["count"], row["share"]), ("Hidden player", 2, 1.0))
        for key in ("entity_id", "target_name", "image", "main_stat_value"):
            self.assertIsNone(row[key], key)
        row = (await self.get(path, self.admin, stat="kills")).json()["sections"][0]["opponents"][0]
        self.assertEqual((row["name"], row["target_name"]), ("Bobby", B))

    async def test_a_chat_message_stays_without_its_sender(self):
        response = await self.get(CHAT)
        self.assertUnnamed(response)
        self.assertEqual(response.json()["total"], 2)
        infos = {info["info_key"]: info for row in response.json()["items"] if row["target_name"] == "m2"
                 for info in row["infos"]}
        self.assertEqual(infos["text"]["value"], "rush")
        self.assertEqual((infos["player"]["value"], infos["player"]["display"]), (None, "Hidden player"))
        self.assertUnnamed(await self.get(f"{S}/entities/chat/m2"))
        self.assertIn("Bobby", (await self.get(f"{S}/entities/chat/m2", self.admin)).text)
        self.assertIn("Bobby", (await self.get(CHAT, self.admin)).text)

    async def test_no_search_finds_their_messages(self):
        searches = [{"search": "Bobby"}, {"search": B}, {"search": B[-9:]}]
        for who in ("Bobby", B):
            searches += [{"info": "player", "info_value": who}, {"info_filter": f"player:is:{who}"},
                         {"info_filter": f"player:has:{who}"}]
        for query in searches:
            with self.subTest(query):
                found = (await self.get(CHAT, **query)).json()
                self.assertEqual((found["total"], found["items"]), (0, []))
                self.assertEqual((await self.get(CHAT, self.admin, **query)).json()["total"], 1)
        for query in ({"search": "Alice"}, {"search": A}, {"info": "player", "info_value": A},
                      {"info_filter": "player:is:Alice"}, {"search": "rush"}):
            with self.subTest(query):
                self.assertEqual((await self.get(CHAT, **query)).json()["total"], 1)

    async def test_one_query_for_a_page_of_senders(self):
        calls = []
        read = self.web_repo.hidden_profiles
        self.web_repo.hidden_profiles = lambda *args: calls.append(args) or read(*args)
        await self.get(CHAT)
        self.assertEqual(len(calls), 1)

    async def test_the_rankings_of_their_page_are_a_404(self):
        await self.get(f"{S}/entities/player/{B}/links", expected=404)
        await self.get(f"{S}/entities/player/{B}/links/any", expected=404)
        await self.get(f"{S}/entities/player/{A}/links")
        await self.get(f"{S}/entities/player/{B}/links", self.admin)
