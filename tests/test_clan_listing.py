"""
The clans' listing does not repeat a clan's name (#352): its Steam group name is the row's own name and its link
is on its page, so neither is a column; its tag is.
"""
from tests.test_clan_schema import ClanSchemaTests


class ClanListingTests(ClanSchemaTests):
    async def test_the_listing_shows_the_tag_not_the_name_or_link(self):
        await self.test_a_schema_without_the_clan_infos_still_tracks_clans()
        admin = await self.as_admin()
        for path in ("entities", "leaderboard"):
            reply = await admin.get(f"/api/servers/test1/entity-types/clan/{path}")
            if reply.status != 200:
                continue
            keys = [column["info_key"] for column in reply.json().get("infos") or []]
            self.assertNotIn("name", keys, path)
            self.assertNotIn("url", keys, path)
            self.assertIn("tag", keys, path)
