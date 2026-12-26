"""
The tiles at the top of one entity's page, chosen by an admin (data.overview_tiles, #545).

Without a choice a page leads with what it always did: a profile's main stats, playtime, activity and last seen; an
entity's main stats; a group's players, playtime and its members' main stats added up. With one, exactly those tiles in
that order: stats (derived ones too), infos and the page's own (@playtime), on players, groups and entities alike.
"""
from unittest import mock

from pulsestats.api.web import serializers as ser
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.WebClient import WebClient

TYPES = "/api/servers/test1/entity-types"
ALICE = f"/api/servers/test1/players/{A}"
FRANCE = "/api/servers/test1/entities/country/FR"


def tiles(payload):
    return [f"{tile['kind']}:{tile['key']}" for tile in payload["tiles"]]


class OverviewTilesTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B), death(2, A, B), death(3, B, A))
        self.players = self.server.entity_manager.player_entity_type
        for target in (A, B):
            self.players.get_entity_by_targetname(target).set_info_value("country", "FR")
        await self.server.entity_manager.get_or_create_entity("country", "FR")
        await self.server.flush()
        self.weapon = next(iter(self.server.entity_manager.get_entity_type(code="weapon").entities))

    async def choose(self, code, chosen):
        admin = await self.as_admin()
        response = await admin.patch(f"{TYPES}/{code}", {"overview_tiles": chosen})
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def page(self, path):
        """As a visitor sees it: self.web is the administrator once `choose` signed in."""
        response = await WebClient(self.app).get(path)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_without_a_choice_every_page_keeps_its_tiles(self):
        alice = await self.page(ALICE)
        leading = [stat for stat in alice["stats"] if stat["is_main"] or stat["is_leaderboard"]]
        leading.sort(key=lambda stat: not stat["is_main"])            # the main stat (the skill) first, always there
        main = [f"stat:{stat['stat_key']}" for stat in leading][:5]
        self.assertTrue(main)
        self.assertEqual(tiles(alice), [*main, "builtin:playtime", "builtin:active_playtime", "builtin:activity",
                                         "builtin:last_seen"])

        # an entity's page leads with where it stands
        weapon = await self.page(f"/api/servers/test1/entities/weapon/{self.weapon}")
        self.assertEqual(tiles(weapon), ["builtin:rank", *(f"stat:{stat['stat_key']}" for stat in weapon["stats"]
                                                           if stat["is_main"] or stat["is_leaderboard"])][:6])

        france = await self.page(FRANCE)
        self.assertEqual(tiles(france), ["builtin:players", "builtin:playtime",
                                         *(f"stat:{key}" for key in france["players_main"])])

    async def test_an_admin_chooses_a_profiles_tiles_and_their_order(self):
        await self.choose("player", ["kpd", "info:country", "@rank", "@awards", "kills"])
        self.assertEqual(tiles(await self.page(ALICE)),
                         ["stat:kpd", "info:country", "builtin:rank", "builtin:awards", "stat:kills"])
        # [] goes back to the defaults
        cleared = await self.choose("player", [])
        self.assertNotIn("overview_tiles", cleared["data"])
        self.assertIn("builtin:playtime", tiles(await self.page(ALICE)))

    async def test_a_groups_stats_are_its_members(self):
        await self.choose("country", ["deaths", "info:name", "@players", "@activity"])
        france = await self.page(FRANCE)
        # @activity is a profile's: a group's page leaves it out
        self.assertEqual(tiles(france), ["stat:deaths", "info:name", "builtin:players"])
        self.assertIn("deaths", [stat["stat_key"] for stat in france["players_stats"]])
        # the players' own choice is another page's
        self.assertIn("builtin:activity", tiles(await self.page(ALICE)))

    async def test_an_entitys_page(self):
        await self.choose("weapon", ["info:slot", "kills", "@rank", "@playtime"])
        weapon = await self.page(f"/api/servers/test1/entities/weapon/{self.weapon}")
        self.assertEqual(tiles(weapon), ["info:slot", "stat:kills", "builtin:rank"])

    async def test_what_is_gone_or_hidden_is_left_out(self):
        await self.choose("player", ["nothing_like_it", "info:gone", "deaths", "kills"])
        self.assertEqual(tiles(await self.page(ALICE)), ["stat:deaths", "stat:kills"])
        self.players.stats["deaths"].is_hidden = True
        self.assertEqual(tiles(await self.page(ALICE)), ["stat:kills"])
        self.assertEqual([tile["key"] for tile in ser.overview_tiles(self.players, "player", include_hidden=True)],
                         ["deaths", "kills"])

    async def test_a_wrong_tile_is_refused_and_so_is_a_visitor(self):
        admin = await self.as_admin()
        for wrong in (["@ip"], ["info:"], ["kills; drop"]):
            response = await admin.patch(f"{TYPES}/player", {"overview_tiles": wrong})
            self.assertEqual(response.status, 400, (wrong, response.text))
            self.assertIn("overview_tiles", response.text)
        self.assertEqual((await admin.patch(f"{TYPES}/player", {"overview_tiles": ["kills"] * 17})).status, 422)
        visitor = await WebClient(self.app).patch(f"{TYPES}/player", {"overview_tiles": ["kills"]})
        self.assertIn(visitor.status, (401, 403))

    async def test_a_pack_that_names_none_keeps_the_admins_choice(self):
        """A plugin registers its pack's types on every connect: that must not undo what an admin chose."""
        manager = self.server.entity_manager
        await self.choose("weapon", ["kills"])
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons", "data": {"auto_create": True}})
        weapon = manager.get_entity_type(code="weapon")
        self.assertEqual(weapon.overview_tiles, [("stat", "kills")])
        # nor does a pack that names its own order: that is the default under the admin's choice
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons",
                                                   "data": {"auto_create": True, "overview_tiles": ["@rank", "info:slot"]}})
        self.assertEqual(weapon.overview_tiles, [("stat", "kills")])

    async def test_the_pack_decides_the_order_until_an_admin_does(self):
        manager = self.server.entity_manager
        path = f"/api/servers/test1/entities/weapon/{self.weapon}"
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons",
                                                   "data": {"auto_create": True, "overview_tiles": ["kills", "@rank"]}})
        self.assertEqual(tiles(await self.page(path)), ["stat:kills", "builtin:rank"])
        await self.choose("weapon", ["@rank"])
        self.assertEqual(tiles(await self.page(path)), ["builtin:rank"])
        # back to the defaults is back to the pack's order
        await self.choose("weapon", [])
        self.assertEqual(tiles(await self.page(path)), ["stat:kills", "builtin:rank"])
        # a pack that drops it: the built-in defaults, rank first
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons",
                                                   "data": {"auto_create": True, "overview_tiles": None}})
        self.assertEqual(tiles(await self.page(path))[0], "builtin:rank")
        self.assertNotIn("pack_overview_tiles", manager.get_entity_type(code="weapon").data)

    async def test_the_charts_follow_the_chosen_stats(self):
        def charted(code="player"):
            entity_type = self.server.entity_manager.get_entity_type(code=code)
            return [stat.stat_key for stat in ser.overview_chart_definitions(entity_type, self.players, self.server)]

        main = [stat.stat_key for stat in ser.main_stat_definitions(self.players, self.server)]
        self.assertEqual(charted(), main)
        with mock.patch.object(self.server.period_manager, "tracks", lambda stat: stat.stat_key != "headshots"):
            # a computed stat and one the periods do not keep have no history to draw
            await self.choose("player", ["kpd", "deaths", "headshots", "info:country", "kills"])
            self.assertEqual(charted(), ["deaths", "kills"])
            # a group's are its own choice, of its members' stats
            self.assertEqual(charted("country"), main)
            await self.choose("country", ["kills"])
            self.assertEqual(charted("country"), ["kills"])
            # nothing chosen has a history: the main stats, not an error
            await self.choose("player", ["info:country", "kpd"])
            self.assertEqual(charted(), main)
