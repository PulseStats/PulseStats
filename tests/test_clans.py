"""
Clans (#304): a country for one group of players.

A player's clan is the Steam group they wear the tag of - their `cl_clanid`, which the plugin sends on a connect
and again when it changes. The daemon names the clan by the group's SteamID64, points the player's `clan` info
at it and asks Steam for its name, link and picture. On the website a clan is what a country is: its people.
In game, `get group` / `get groups` are what `!clan` and `!clans` print.
"""
import asyncio
import time
from unittest import mock

from pulsestats.Constants import CLAN_ENTITY_TYPE, STEAM_GROUP_ID64_BASE
from pulsestats.utils.steam import clan_gid
from tests.test_integration import A, B, C, death
from tests.test_web_api import WebBase

GROUP = 4242                                      # what cl_clanid holds: the group's 32-bit account id
GID = str(STEAM_GROUP_ID64_BASE + GROUP)
OTHER = 77
OTHER_GID = str(STEAM_GROUP_ID64_BASE + OTHER)


class FakeGroups:
    """SteamGroups without the network."""

    def __init__(self):
        self.asked = []

    async def details(self, gid):
        self.asked.append(gid)
        return {"name": f"Group {gid[-4:]}", "url": f"https://steamcommunity.com/groups/g{gid[-4:]}",
                "avatar": "https://avatars.example/g.jpg", "members": "3"}


class ClanIdTests(WebBase):
    def test_cl_clanid_is_the_groups_account_id(self):
        self.assertEqual(clan_gid(GROUP), GID)
        self.assertEqual(clan_gid(str(GROUP)), GID)
        self.assertEqual(clan_gid(GID), GID)               # already a SteamID64
        for nothing in (0, "0", "", None, "abc", -5):
            self.assertIsNone(clan_gid(nothing))


class ClanTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.groups = self.handler.steam_groups = FakeGroups()
        self.game_client = await self.client()
        await self.connect(A, "Alice", 1, GROUP)
        await self.connect(B, "Bob", 2, GROUP)
        await self.connect(C, "Carol", 3, OTHER)
        await self.game_client.push_events(death(1, A, C), death(2, A, C), death(3, B, C))
        await self.settle()
        await self.server.flush()

    async def connect(self, unique_id, name, userid, clan_id):
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "connect", "player": {
                "unique_id": unique_id, "name": name, "userid": userid, "ip": "1.2.3.4",
                "clan_id": str(clan_id)}}})
        self.assertTrue(reply["success"], reply)

    async def settle(self):
        import asyncio
        for _ in range(5):
            tasks = list(self.server.player_manager._avatar_tasks)
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    def clan(self, gid=GID):
        return self.server.entity_manager.get_entity_type(code=CLAN_ENTITY_TYPE).get_entity_by_targetname(gid)

    # ---------------------------------------------------------------- the daemon
    async def test_a_connect_puts_the_player_in_their_clan(self):
        player = self.server.player_manager.get_player(A)
        self.assertEqual(player.get_info_value("clan"), GID)
        self.assertIsNotNone(self.clan())

    async def test_steam_names_the_clan(self):
        clan = self.clan()
        self.assertEqual(clan.get_info_value("name"), f"Group {GID[-4:]}")
        self.assertTrue(clan.get_info_value("url").startswith("https://steamcommunity.com/groups/"))
        self.assertEqual(clan.display_name, f"Group {GID[-4:]}")
        self.assertIn(GID, self.groups.asked)

    async def test_the_picture_needs_a_web_api_key(self):
        self.assertNotEqual((self.clan().data or {}).get("image"), "https://avatars.example/g.jpg")
        self.handler.steam_avatars.configure(api_key="key")
        await self.server.player_manager.apply_clan_details(self.clan())
        self.assertEqual(self.clan().data["image"], "https://avatars.example/g.jpg")

    async def push_clan(self, unique_id, clan_id):
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "clan", "player": {"unique_id": unique_id, "clan_id": str(clan_id)}}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]["accepted"]

    @mock.patch("pulsestats.player.PlayerManager.CLAN_CHANGE_SECONDS", 0.0)
    async def test_changing_the_tag_changes_the_clan(self):
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "clan", "player": {"unique_id": A, "clan_id": str(OTHER)}}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["accepted"], 1)
        self.assertEqual(self.server.player_manager.get_player(A).get_info_value("clan"), OTHER_GID)
        await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "clan", "player": {"unique_id": A, "clan_id": "0"}}})
        self.assertEqual(self.server.player_manager.get_player(A).get_info_value("clan"), "")

    async def test_a_player_cycling_cl_clanid_changes_clan_once_per_window(self):
        """
        Every value a client puts in cl_clanid was a clan row, a clan kept in memory and Steam lookups. A player's
        clan changes once per CLAN_CHANGE_SECONDS; what comes sooner waits for its turn, and only the latest lands.
        """
        pm = self.server.player_manager
        clans = self.server.entity_manager.get_entity_type(code=CLAN_ENTITY_TYPE)
        flood = [1000 + n for n in range(20)]
        with mock.patch("pulsestats.player.PlayerManager.CLAN_CHANGE_SECONDS", 0.3):
            await asyncio.sleep(0.3)                          # the connect's own change is past its window
            self.assertEqual(await self.push_clan(A, OTHER), 1)
            for clan_id in flood:
                self.assertEqual(await self.push_clan(A, clan_id), 0)
            self.assertEqual(pm.get_player(A).get_info_value("clan"), OTHER_GID)
            self.assertEqual(len(pm._clan_tasks), 1)          # one waiting change per player, not one per value
            await asyncio.gather(*list(pm._clan_tasks))
        self.assertEqual(pm.get_player(A).get_info_value("clan"), clan_gid(flood[-1]))
        await self.settle()
        created = [clan_id for clan_id in flood if clans.get_entity_by_targetname(clan_gid(clan_id)) is not None]
        self.assertEqual(created, [flood[-1]])
        self.assertEqual([gid for gid in self.groups.asked if gid in {clan_gid(c) for c in flood}],
                         [clan_gid(flood[-1])])

    async def test_a_reconnect_does_not_open_the_window_again(self):
        pm = self.server.player_manager
        await self.game_client.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                                    "player": {"unique_id": A}}})
        await self.connect(A, "Alice", 1, 555)
        self.assertEqual(pm.get_player(A).get_info_value("clan"), GID)     # its turn has not come yet
        self.assertIsNone(self.clan(clan_gid(555)))
        self.assertEqual(await self.push_clan(A, 0), 1)              # leaving a clan is never held back
        self.assertEqual(pm.get_player(A).get_info_value("clan"), "")
        self.assertNotIn(A, pm._clan_pending)                         # and what waited is dropped
        await self.connect(B, "Bob", 2, GROUP)                            # the clan they have is no change
        self.assertEqual(pm.get_player(B).get_info_value("clan"), GID)

    async def test_coming_back_to_the_clan_they_just_left_is_never_held_back(self):
        """A game client can say it has no clan while it loads a map, then its clan again: that is no change."""
        pm = self.server.player_manager
        for _ in range(2):
            await self.push_clan(A, 0)
            self.assertEqual(pm.get_player(A).get_info_value("clan"), "")
            self.assertEqual(await self.push_clan(A, GROUP), 1)
            self.assertEqual(pm.get_player(A).get_info_value("clan"), GID)
        await self.push_clan(A, 0)
        self.assertEqual(await self.push_clan(A, OTHER), 0)          # another clan still waits for its turn
        self.assertEqual(pm.get_player(A).get_info_value("clan"), "")
        self.assertEqual(await self.push_clan(A, GROUP), 1)          # and is dropped by the way back
        self.assertNotIn(A, pm._clan_pending)

    async def test_a_clan_steam_does_not_know_and_nobody_wears_leaves_the_cache(self):
        em = self.server.entity_manager
        junk = clan_gid(9999)
        await em.get_or_create_entity(CLAN_ENTITY_TYPE, junk)
        await self.server.flush()
        later = time.monotonic() + 3600
        self.assertEqual(self.server.player_manager.evict_unused_clans(now=later), 1)
        self.assertIsNone(self.clan(junk))
        self.assertIsNotNone(self.clan(GID))                  # named by Steam, worn: both kept
        self.assertIsNotNone(self.clan(OTHER_GID))
        # still in the database: asking for it again finds the same row
        self.assertIsNotNone(await em.get_or_create_entity(CLAN_ENTITY_TYPE, junk, create=False))

    async def test_a_plugin_that_says_nothing_leaves_the_clan_alone(self):
        await self.game_client.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                                    "player": {"unique_id": A}}})
        await self.game_client.connect_player(A, "Alice", 1)
        self.assertEqual(self.server.player_manager.get_player(A).get_info_value("clan"), GID)

    # ---------------------------------------------------------------- in game
    async def test_get_group_is_a_players_clan_and_its_place(self):
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": A}})
        self.assertTrue(reply["success"], reply)
        data = reply["data"]
        self.assertEqual((data["target_name"], data["members"], data["position"], data["total"]), (GID, 2, 1, 2))
        self.assertEqual(data["name"], f"Group {GID[-4:]}")
        self.assertTrue(data["url"].startswith("https://"))

    async def test_get_group_has_everything_the_website_shows(self):
        """
        The members by their main stat (named after their type, "Players"), the stats in their categories, the
        favourites of the members together and the group's own infos: what !clan shows in its sections.
        """
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": A}})
        self.assertTrue(reply["success"], reply)
        data = reply["data"]
        player_type = self.server.entity_manager.player_entity_type
        self.assertEqual(data["members_type"], {"code": "player", "display_name": player_type.display_name})
        main = self.server.main_stat(player_type)
        self.assertEqual(data["members_stat"]["stat_key"], main.stat_key)
        listed = [row["target_name"] for row in data["members_list"]]
        self.assertEqual(sorted(listed), sorted([A, B]))              # Carol is in the other clan
        self.assertEqual(listed[0], A)                                # Alice killed twice: the best of the two
        self.assertEqual(data["members_list"][0]["name"], "Alice")
        self.assertTrue(all("category" in row for row in data["stats"]))
        self.assertTrue(any(row["category"] for row in data["stats"]))   # the pack tags its stats (Weapon, Team...)
        weapon = next(row for row in data["favourites"] if row["entity_type"] == "weapon")
        self.assertTrue(weapon["target_name"] and weapon["label"])
        infos = {row["info_key"]: row["text"] for row in data["infos"]}
        self.assertEqual(infos.get("name"), f"Group {GID[-4:]}")

        few = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": A, "members_limit": 1}})
        self.assertEqual(len(few["data"]["members_list"]), 1)

    async def test_the_top_of_every_stat_of_a_clan(self):
        """`get leaderboard` with a `group`: its members only, by any stored stat its page shows."""
        async def top(**get):
            return await self.game_client.request({"method": "get", "get": {
                "type": "leaderboard", "group": {"entity_type": "clan", "target_name": GID}, **get}})

        stats = (await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "target_name": GID}}))["data"]["stats"]
        rankable = {row["stat_key"]: row["rankable"] for row in stats}
        self.assertTrue(rankable["kills"])
        definitions = self.server.entity_manager.player_entity_type.stats
        for key, can in rankable.items():
            with self.subTest(stat=key):
                self.assertEqual(can, not definitions[key].is_derived)
                self.assertEqual((await top(stat_key=key))["success"], can)
        data = (await top(stat_key="kills"))["data"]
        self.assertEqual([row["target_name"] for row in data["rows"]][0], A)
        self.assertLessEqual({row["target_name"] for row in data["rows"]}, {A, B})      # never Carol, of the other clan
        self.assertEqual((data["entity_type"], data["rows"][0]["name"], data["rows"][0]["text"]), ("player", "Alice", "2"))
        self.assertEqual(data["members_of"], {"entity_type": "clan", "target_name": GID, "name": f"Group {GID[-4:]}"})
        self.assertEqual(len((await top(stat_key="kills", limit=1))["data"]["rows"]), 1)
        self.assertTrue((await top())["success"])                     # their main stat
        for wrong in ({"stat_key": "nothing"}, {"limit": 1000}, {"group": "x"}, {"group": {"entity_type": "map", "target_name": "x"}},
                      {"group": {"entity_type": "clan"}}):
            with self.subTest(wrong=wrong):
                self.assertFalse((await top(**wrong))["success"])

    async def test_a_reason_leaderboard_of_a_clan_names_the_clan(self):
        """Its Steam group's name, not its SteamID64."""
        payload = (await self.web.get("/api/servers/test1/entity-types/player/stat-change-ranking",
                                      reason="player_death", group_type="clan", group=GID)).json()
        self.assertEqual(payload["group"]["target_name"], GID)
        self.assertEqual(payload["group"]["name"], f"Group {GID[-4:]}")

    async def test_a_profile_names_the_clan_rather_than_its_id(self):
        """The `clan` info stores the Steam group's SteamID64: the profile says its name and which type it is."""
        for path in (f"/api/servers/test1/players/{A}", f"/api/servers/test1/entities/player/{A}"):
            payload = (await self.web.get(path)).json()
            clan = next(info for info in payload["infos"] if info["info_key"] == "clan")
            self.assertEqual(clan["value"], GID)
            self.assertEqual((clan["entity_type"], clan["display"]), ("clan", f"Group {GID[-4:]}"))

    async def test_the_game_ranks_clans_the_way_the_website_does(self):
        """data.group_ranking (#680): the pack's (their members), the members' average without one, or their total."""
        clan = self.server.entity_manager.get_entity_type_by_code("clan")
        reply = await self.game_client.request({"method": "get", "get": {"type": "groups", "entity_type": "clan"}})
        self.assertEqual((reply["data"]["display_name"], [row["value"] for row in reply["data"]["rows"]][:1]), ("Members", [2]))
        self.assertEqual(clan.data.pop("pack_group_ranking"), {"stat": "@players"})
        main = self.server.main_stat(self.server.entity_manager.player_entity_type)
        members = [self.server.entity_manager.player_entity_type.get_entity_by_targetname(one) for one in (A, B)]
        values = [member.get_stat_value(main.stat_key) for member in members]
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": A}})
        self.assertEqual(reply["data"]["ranking"], "average")
        # the average is of what each made of it above the initial: a skill's starting 1000 is nobody's points
        made = [value - (main.initial_value or 0) for value in values]
        self.assertAlmostEqual(reply["data"]["value"], round(sum(made) / 2, 2))
        clan = self.server.entity_manager.get_entity_type_by_code("clan")
        clan.data["group_ranking"] = {"how": "total"}
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "groups", "entity_type": "clan", "limit": 10}})
        self.assertEqual(reply["data"]["ranking"], "total")
        mine = next(row for row in reply["data"]["rows"] if row["target_name"] == GID)
        self.assertEqual(mine["value"], sum(values))

    async def test_get_groups_is_a_leaderboard_of_clans(self):
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "groups", "entity_type": "clan", "limit": 10}})
        self.assertTrue(reply["success"], reply)
        rows = reply["data"]["rows"]
        self.assertEqual([row["target_name"] for row in rows], [GID, OTHER_GID])
        self.assertEqual(rows[0]["members"], 2)

    async def test_get_group_says_what_the_members_did_together_and_per_member(self):
        """#381: `!clan` shows the clan page's "Their stats", with each stat's total and its average."""
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": A}})
        self.assertTrue(reply["success"], reply)
        data = reply["data"]
        self.assertTrue(data["group"])
        stats = {row["stat_key"]: row for row in data["stats"]}
        self.assertTrue(stats)
        main = self.server.main_stat(self.server.entity_manager.player_entity_type)
        self.assertEqual(data["stats"][0]["stat_key"], main.stat_key)
        for row in data["stats"]:
            self.assertIsInstance(row["text"], str)
            if row["average"] is not None:
                # the total counts every member's initial, the average leaves it out
                initial = self.server.entity_manager.player_entity_type.stats[row["stat_key"]].initial_value or 0
                self.assertAlmostEqual(row["average"], (row["value"] - 2 * initial) / 2)
                self.assertIsInstance(row["average_text"], str)

    async def test_get_entity_of_a_clan_is_the_clan(self):
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "entity", "entity_type": "clan", "target_name": GID}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual((reply["data"]["group"], reply["data"]["members"]), (True, 2))
        self.assertIn("stats", reply["data"])

    async def test_a_leaderboard_of_clans_is_get_groups(self):
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "leaderboard", "entity_type": "clan", "limit": 10}})
        self.assertTrue(reply["success"], reply)
        self.assertTrue(reply["data"]["group"])
        self.assertEqual([row["target_name"] for row in reply["data"]["rows"]], [GID, OTHER_GID])

    async def test_somebody_in_no_clan_is_told_so(self):
        await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "clan", "player": {"unique_id": C, "clan_id": "0"}}})
        reply = await self.game_client.request({"method": "get", "get": {
            "type": "group", "entity_type": "clan", "player": C}})
        self.assertFalse(reply["success"], reply)

    # ---------------------------------------------------------------- the website
    async def test_the_players_page_narrows_to_one_clan(self):
        payload = (await self.web.get("/api/servers/test1/players", clan=GID)).json()
        self.assertEqual(payload["clan"], GID)
        self.assertEqual({row["target_name"] for row in payload["items"]}, {A, B})

    async def test_a_clan_says_how_many_members_it_has(self):
        payload = (await self.web.get(f"/api/servers/test1/entities/clan/{GID}")).json()
        self.assertEqual(payload["players_count"], 2)
        listing = (await self.web.get("/api/servers/test1/entity-types/clan/entities")).json()
        counts = {row["target_name"]: row["players_count"] for row in listing["items"]}
        self.assertEqual(counts, {GID: 2, OTHER_GID: 1})

    async def test_country_and_clan_together_is_refused(self):
        response = await self.web.get("/api/servers/test1/players", clan=GID, country="FR")
        self.assertEqual(response.status, 400, response.text)

    async def test_the_online_list_says_who_is_in_which_clan(self):
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        clans = {row["target_name"]: (row.get("clan") or {}).get("target_name") for row in payload["items"]}
        self.assertEqual(clans[A], GID)
        self.assertEqual(clans[C], OTHER_GID)


class FailingGroups:
    """Steam unreachable: every lookup fails, and a retry does not wait."""

    FAILURE_CACHE_SECONDS = -5.0

    def __init__(self):
        self.asked = []

    async def details(self, gid):
        self.asked.append(gid)
        return None


class GameNamedClanTests(WebBase):
    """
    A clan Steam does not answer about is named with what the game says (ClanTagChanged: its tag and its group's
    name), and Steam replaces that as soon as a member's connect finds it.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.groups = self.handler.steam_groups = FailingGroups()
        self.game_client = await self.client()

    async def connect(self, unique_id, name, userid, clan_id, **game):
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "connect", "player": {
                "unique_id": unique_id, "name": name, "userid": userid, "ip": "1.2.3.4",
                "clan_id": str(clan_id), **game}}})
        self.assertTrue(reply["success"], reply)

    async def settle(self):
        for _ in range(5):
            tasks = list(self.server.player_manager._avatar_tasks)
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    def clan(self, gid=GID):
        return self.server.entity_manager.get_entity_type(code=CLAN_ENTITY_TYPE).get_entity_by_targetname(gid)

    async def test_steam_failing_names_the_clan_from_the_game(self):
        await self.connect(A, "Alice", 1, GROUP, clan_tag="EOD |", clan_name="Elite Of Dust")
        await self.settle()
        clan = self.clan()
        self.assertEqual(clan.display_name, "Elite Of Dust")
        self.assertEqual(clan.get_info_value("name"), "Elite Of Dust")
        self.assertEqual(clan.get_info_value("tag"), "EOD |")
        self.assertIn(GID, self.groups.asked)              # Steam was asked all the same
        self.assertFalse(clan.get_info_value("url"))       # and nothing links to a group it never saw

    async def test_only_a_tag_is_still_a_name(self):
        await self.connect(A, "Alice", 1, GROUP, clan_tag="EOD |")
        await self.settle()
        self.assertEqual(self.clan().display_name, "EOD |")

    async def test_the_clan_push_carries_them_too(self):
        await self.connect(A, "Alice", 1, GROUP)
        await self.settle()
        self.assertEqual(self.clan().display_name, GID)    # nobody said anything yet: its id
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "clan", "player": {
                "unique_id": A, "clan_id": str(GROUP), "clan_tag": "EOD |", "clan_name": "Elite Of Dust"}}})
        self.assertTrue(reply["success"], reply)
        await self.settle()
        self.assertEqual(self.clan().display_name, "Elite Of Dust")

    async def test_steam_answering_later_takes_over(self):
        await self.connect(A, "Alice", 1, GROUP, clan_tag="EOD |", clan_name="Old Name")
        await self.settle()
        self.handler.steam_groups = FakeGroups()           # Steam is back: the next member's connect asks again
        await self.connect(B, "Bob", 2, GROUP, clan_tag="EOD |", clan_name="Old Name")
        await self.settle()
        clan = self.clan()
        self.assertEqual(clan.display_name, f"Group {GID[-4:]}")
        self.assertEqual(clan.get_info_value("name"), f"Group {GID[-4:]}")
        self.assertTrue(clan.get_info_value("url").startswith("https://steamcommunity.com/groups/"))
        # ...and what the game says afterwards does not undo it
        self.handler.steam_groups = FailingGroups()
        await self.connect(C, "Carol", 3, GROUP, clan_tag="X", clan_name="Something Else")
        await self.settle()
        self.assertEqual(self.clan().display_name, f"Group {GID[-4:]}")

    async def test_a_name_given_by_hand_stays(self):
        await self.connect(A, "Alice", 1, GROUP, clan_tag="EOD |", clan_name="Elite Of Dust")
        await self.settle()
        clan = self.clan()
        await self.server.player_manager._store_entity_data(clan, {**clan.data, "display_name": "Our friends"})
        await self.connect(B, "Bob", 2, GROUP, clan_tag="EOD |", clan_name="Renamed")
        await self.settle()
        self.assertEqual(self.clan().display_name, "Our friends")
        self.assertEqual(self.clan().get_info_value("name"), "Renamed")   # the game's own value follows the game

    async def test_control_characters_and_length(self):
        await self.connect(A, "Alice", 1, GROUP, clan_tag="\x01T\x02" + "x" * 60, clan_name="  N\nme  ")
        await self.settle()
        self.assertEqual(self.clan().display_name, "Nme")
        self.assertEqual(self.clan().get_info_value("tag"), ("T" + "x" * 60)[:32])
