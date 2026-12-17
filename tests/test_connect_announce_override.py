"""
#754: the "connected from" line of the zombie packs is switched off per server by a `ConnectAnnounce` override.

A server that announces connections with another plugin sets `ConnectAnnounce` to false on its own Configuration
page. What has to hold, with the shipped pack itself rather than a rule written for the test:
  * the line goes, and only it: the `connections` stat still counts the join;
  * *Load a pack* again does not bring it back (a pack writes the game's defaults, and an override wins over them);
  * the other servers of the game keep the pack's default.
"""
from tests.test_integration import A, B
from tests.test_web_api import WebBase

PACK = "css_ze.json"


class ConnectAnnounceOverrideTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        await self.apply_pack()
        self.c = await self.client()

    async def apply_pack(self):
        response = await self.admin.post(f"/api/servers/{self.server.short_name}/apply-pack", {"pack": PACK})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["errors"], [])

    async def set_override(self, value):
        response = await self.admin.put(f"/api/servers/{self.server.short_name}/config",
                                        {"values": {"ConnectAnnounce": value}})
        self.assertEqual(response.status, 200, response.text)

    async def join(self, unique_id, name, userid):
        """Connect a player, and the chat lines the daemon sent for their player_connect."""
        self.c.notified.clear()
        await self.c.connect_player(unique_id, name, userid=userid)
        await self.c.request({"method": "ping"})                 # the notify frames sent before it have arrived
        return [message["message"] for notify in self.c.notified if notify["event"] == "player_connect"
                for message in notify["notifications"]]

    def connections(self, unique_id):
        return self.server.player_manager.get_player(unique_id).get_stat_value("connections")

    async def test_the_pack_announces_a_join_by_default(self):
        self.assertIs(self.server.config.get("ConnectAnnounce"), True)
        lines = await self.join(A, "Alice", 11)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("connected from", lines[0])
        self.assertEqual(self.connections(A), 1)

    async def test_the_override_silences_only_the_line_and_survives_a_pack_reload(self):
        await self.set_override(False)
        self.assertEqual(await self.join(A, "Alice", 11), [])
        self.assertEqual(self.connections(A), 1)                    # the join still counts

        await self.apply_pack()                                     # Load a pack, again
        self.assertIs(self.server.config.get("ConnectAnnounce"), False)
        self.assertEqual(self.repo.server_config[self.server.id]["ConnectAnnounce"], False)
        self.assertIs(self.repo.game_config_defaults[self.server.game.id]["ConnectAnnounce"], True)
        self.assertEqual(await self.join(B, "Bob", 12), [])
        self.assertEqual(self.connections(B), 1)

        # Remove override: the game's default, and the line, come back
        await self.set_override(None)
        self.assertIs(self.server.config.get("ConnectAnnounce"), True)
        await self.server.player_manager.remove_player(B)          # Bob leaves, and joins again
        self.assertEqual(len(await self.join(B, "Bob", 12)), 1)
