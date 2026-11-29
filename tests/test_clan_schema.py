"""
Clans are tracked on a schema that never defined them (a pack made out of a server from before #304): the
daemon adds the infos they need, and a clan carries everything its Steam group says - its tag too.
"""
from pulsestats.Constants import CLAN_ENTITY_TYPE
from tests.test_clans import GID, GROUP, FakeGroups
from tests.test_integration import A
from tests.test_web_api import WebBase


class TaggedGroups(FakeGroups):
    async def details(self, gid):
        found = await super().details(gid)
        return {**found, "tag": "PS", "headline": "We play"}


class ClanSchemaTests(WebBase):
    async def test_the_start_looks_every_clan_up_again(self):
        """A clan from before its tag was kept gets it at the daemon's start, nobody having to connect."""
        await self.test_a_schema_without_the_clan_infos_still_tracks_clans()
        em = self.server.entity_manager
        clan = em.get_entity_type(code=CLAN_ENTITY_TYPE).get_entity_by_targetname(GID)
        clan.set_info_value("tag", "")
        self.assertEqual(self.server.player_manager.refresh_clans(), 1)
        import asyncio
        await asyncio.gather(*list(self.server.player_manager._avatar_tasks), return_exceptions=True)
        self.assertEqual(clan.get_info_value("tag"), "PS")

    async def test_a_schema_without_the_clan_infos_still_tracks_clans(self):
        em = self.server.entity_manager
        em.player_entity_type.infos.pop("clan", None)
        clan_type = em.get_entity_type(code=CLAN_ENTITY_TYPE)
        for key in ("name", "url", "tag", "headline", "members"):
            clan_type.infos.pop(key, None)
        self.handler.steam_groups = TaggedGroups()
        client = await self.client()
        reply = await client.request({"method": "push", "push": {"type": "player", "action": "connect", "player": {
            "unique_id": A, "name": "Alice", "userid": 1, "ip": "1.2.3.4", "clan_id": str(GROUP)}}})
        self.assertTrue(reply["success"], reply)
        import asyncio
        for _ in range(5):
            tasks = list(self.server.player_manager._avatar_tasks)
            if not tasks:
                break
            await asyncio.gather(*tasks, return_exceptions=True)
        player = em.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(player.get_info_value("clan"), GID)
        clan = clan_type.get_entity_by_targetname(GID)
        self.assertEqual((clan.get_info_value("tag"), clan.get_info_value("headline"), clan.get_info_value("members")),
                         ("PS", "We play", 3))
