"""
What an admin switched off or hid survives the next "Load a pack" (or a plugin registering the same definitions).

The pack's flags are only defaults: an event an admin turned off (the chat log), a stat or an info hidden in the panel
stay that way when the pack loaded again leaves the flag out. A pack that names the flag still wins, as a type's
`hidden` does (EntityManager.manage_entity_type_registry).
"""
from tests.packs import load_pack
from tests.test_web_api import WebBase

PACK = "css_default.json"


class PackKeepsAdminFlagsTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.server.main_player_stat = None
        self.pack = load_pack(PACK)
        await self.reload()

    async def reload(self, pack=None):
        pack = pack or self.pack
        _counts, errors = await self.server.apply_schema_bundle(
            {key: pack[key] for key in ("entity_types", "infos", "stats", "events")})
        self.assertEqual(errors, [])

    def item(self, key, **match):
        return next(dict(item) for item in self.pack[key]
                    if all(item.get(name) == value for name, value in match.items()))

    def event(self, name):
        return self.server.event_manager.get_event_by_name(name)

    def stat(self, code, key):
        return self.server.entity_manager.get_entity_type(code=code).stats[key]

    def info(self, code, key):
        return self.server.entity_manager.get_entity_type(code=code).infos[key]

    async def test_an_event_turned_off_stays_off(self):
        chat = self.item("events", event_name="chat_message")
        self.assertNotIn("is_active", chat)
        self.assertTrue(self.event("chat_message").is_active)
        await self.server.event_manager.manage_event_registry({**chat, "is_active": False})
        self.assertFalse(self.event("chat_message").is_active)

        await self.reload()
        self.assertFalse(self.event("chat_message").is_active)
        # a pack that names the flag still decides
        await self.server.event_manager.manage_event_registry({**chat, "is_active": True})
        self.assertTrue(self.event("chat_message").is_active)

    async def test_a_new_event_is_active_by_default(self):
        chat = self.item("events", event_name="chat_message")
        await self.server.event_manager.manage_event_registry(
            {**chat, "event_name": "chat_message_copy", "event_override_name": None})
        self.assertTrue(self.event("chat_message_copy").is_active)

    async def test_a_hidden_stat_stays_hidden(self):
        kills = self.item("stats", entity_type="player", stat_key="kills")
        self.assertFalse(kills.get("is_hidden", False))
        stats = self.server.entity_manager.stat_manager
        await stats.manage_stat_registry({**kills, "is_hidden": True})
        self.assertTrue(self.stat("player", "kills").is_hidden)

        await self.reload()
        self.assertTrue(self.stat("player", "kills").is_hidden)
        await stats.manage_stat_registry({**kills, "is_hidden": False}, from_pack=True)
        self.assertFalse(self.stat("player", "kills").is_hidden)

    async def test_a_hidden_info_stays_hidden(self):
        item = next(info for info in self.pack["infos"] if not info.get("is_hidden"))
        code, key = item["entity_type"], item["info_key"]
        infos = self.server.entity_manager.info_manager
        await infos.manage_info_registry({**item, "is_hidden": True})
        self.assertTrue(self.info(code, key).is_hidden)

        await self.reload()
        self.assertTrue(self.info(code, key).is_hidden)
        await infos.manage_info_registry({**item, "is_hidden": False})
        self.assertFalse(self.info(code, key).is_hidden)
