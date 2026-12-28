"""
Badges: a ladder of what a player has reached - their skill by default, any stat a badge names (games/css_default.json, games/source_default.json) - a group type, "badge",
whose members are the players whose `badge` info names it. The info is worked out from their skill by
`value_config.from_stats` when an event involves them and their stats changed since (and at every connect), so a
player has one from their first connect.
"""
from unittest import mock

from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, ROOT, death
from tests.test_round_wins import PackBase

LADDER = ["recruit", "soldier", "veteran", "elite", "vanguard", "master", "grandmaster", "champion", "warlord", "mythic",
          "immortal", "legend"]


class BadgeTests(PackBase):
    PACK_FILE = "css_default.json"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # PackBase declares the pack's entities by name alone: their infos (each badge's Stat and Needed) as a pack
        # load writes them
        for item in self.pack["entities"]:
            if item["entity_type"] in ("badge", "playtime_badge"):
                entity = self.server.entity_manager.get_entity_type(code=item["entity_type"]) \
                    .get_entity_by_targetname(item["target_name"])
                for key, value in item["infos"].items():
                    entity.set_info_value(key, value)

    def badge(self, target):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).get_info_value("badge")

    async def test_the_pack_declares_the_ladder_with_a_picture_each(self):
        badge_type = self.server.entity_manager.get_entity_type(code="badge")
        self.assertIsNotNone(badge_type)
        self.assertEqual(badge_type.subtype.of, "player")
        declared = {item["target_name"]: item for item in self.pack["entities"] if item["entity_type"] == "badge"}
        self.assertEqual(list(declared), LADDER)
        for order, key in enumerate(LADDER, start=1):
            self.assertIsNotNone(badge_type.get_entity_by_targetname(key), key)
            self.assertEqual(declared[key]["data"]["image"], f"/api/images/badges/{key}.svg")
            self.assertEqual(declared[key]["infos"]["order"], order)
            self.assertTrue((ROOT / "pulsestats_images" / "badges" / f"{key}.svg").is_file(), key)

    async def test_a_player_wears_a_badge_from_their_first_connect(self):
        await self.join(A, "ct")
        self.assertEqual(self.badge(A), "recruit")

    async def test_the_badge_follows_the_skill(self):
        await self.join(A, "ct")
        await self.join(B, "t")
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        for skill, expected in ((1600, "soldier"), (6000, "master"), (31000, "legend"), (1000, "recruit")):
            with self.subTest(skill=skill):
                player.set_stat_value("skill", skill)
                await self.push("player_death", **death(self.seq + 1, B, A)["data"])
                self.assertEqual(self.badge(A), expected)

    async def test_an_admin_moves_a_badge_by_editing_what_it_needs(self):
        await self.join(A, "ct")
        await self.join(B, "t")
        badge_type = self.server.entity_manager.get_entity_type(code="badge")
        for key, needed in (("recruit", 0), ("soldier", 1100), ("veteran", 1250)):
            badge_type.get_entity_by_targetname(key).set_info_value("needed", needed)
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value("skill", 1120)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual(self.badge(A), "soldier")
        badge_type.get_entity_by_targetname("soldier").set_info_value("needed", 1200)    # harder to reach now
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual(self.badge(A), "recruit")

    async def test_a_badge_can_be_about_another_stat_and_its_order_decides(self):
        """A "Regular" badge for ten hours played, above Soldier on the ladder: a player who has both wears it."""
        await self.join(A, "ct")
        await self.join(B, "t")
        manager = self.server.entity_manager
        badge_type = manager.get_entity_type(code="badge")
        regular, _ = await manager.declare_entity(badge_type, "regular", {"display_name": "Regular"})
        for key, value in (("name", "Regular"), ("stat", "playtime"), ("needed", 36000), ("order", 3)):
            regular.set_info_value(key, value)
        for key in LADDER[2:]:                       # veteran and up stay out of reach
            badge_type.get_entity_by_targetname(key).set_info_value("needed", 10 ** 9)
        player = manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value("skill", 1600)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual(self.badge(A), "soldier")              # skill reached Soldier, not ten hours yet
        player.set_stat_value("playtime", 40000)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual(self.badge(A), "regular")              # both reached: Regular is higher on the ladder

    def evaluations(self):
        """Counts how many times the badge is worked out."""
        resolver = self.server.entity_manager.player_entity_type.infos["badge"].value_resolver
        return mock.patch.object(resolver, "evaluate_operand", wraps=resolver.evaluate_operand)

    async def test_an_event_that_moves_none_of_their_stats_leaves_the_badge_alone(self):
        """player_score changes the scoreboard's infos and no stat: nothing new for a badge worked out from stats."""
        await self.join(A, "ct")
        await self.join(B, "t")
        with self.evaluations() as evaluated:
            await self.push("player_score", player=A, score=7, deaths=1)
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(player.get_info_value("current_score"), 7)
        self.assertEqual(evaluated.call_count, 0)
        with self.evaluations() as evaluated:
            await self.push("player_death", **death(self.seq + 1, B, A)["data"])     # theirs move
        self.assertEqual(evaluated.call_count, 2)                                   # the killer's and hers

    async def test_a_change_made_outside_an_event_counts_at_the_next_one(self):
        """A plugin's `push stat`, a reset, an admin's edit: the next event that involves them, stats moved or not."""
        await self.join(A, "ct")
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).set_stat_value("skill", 6000)
        await self.push("player_score", player=A, score=1, deaths=0)
        self.assertEqual(self.badge(A), "master")

    async def test_a_from_stats_that_reads_infos_follows_them(self):
        """from_stats may read `infos.*` too: an info that moves is reason enough, with no stat moving."""
        _counts, errors = await self.server.apply_schema_bundle({"infos": [{
            "entity_type": "player", "info_key": "score_twice", "display_name": "Score twice",
            "value_config": {"type": "int", "initial": 0, "from_stats": "infos.current_score * 2"}}]})
        self.assertEqual(errors, [])
        await self.join(A, "ct")
        await self.push("player_score", player=A, score=7, deaths=1)
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(player.get_info_value("score_twice"), 14)

    async def test_a_player_who_connects_again_reads_the_ladder_as_it_is_now(self):
        """An admin's edit of what a badge needs reaches a player who did not play since at their next connect."""
        await self.join(A, "ct")
        self.assertEqual(self.badge(A), "recruit")
        reply = await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                                 "player": {"unique_id": A}}})
        self.assertTrue(reply["success"], reply)
        badge_type = self.server.entity_manager.get_entity_type(code="badge")
        badge_type.get_entity_by_targetname("soldier").set_info_value("needed", 0)
        await self.join(A, "ct")                                     # still in the daemon's cache
        self.assertEqual(self.badge(A), "soldier")

    async def get(self, get_type, target=A):
        reply = await self.c.request({"method": "get", "get": {"type": get_type, "target_name": target}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    async def test_in_game_a_player_reads_their_badge_and_what_the_next_one_takes(self):
        """!badge: the badge worn, its place on the ladder, and the next one with its stat and how far they are."""
        await self.join(A, "ct")
        await self.join(B, "t")
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value("skill", 1600)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        data = await self.get("badge")
        self.assertEqual(data["badges"], len(LADDER))
        self.assertEqual((data["badge"]["target_name"], data["badge"]["place"]), ("soldier", 2))
        self.assertEqual((data["next"]["target_name"], data["next"]["stat_key"]), ("veteran", "skill"))
        self.assertEqual(data["next"]["needed"], 2000)
        self.assertEqual(data["next"]["value_text"], "1600")
        # !rank says the badge too
        soldier = self.server.entity_manager.get_entity_type(code="badge").get_entity_by_targetname("soldier")
        self.assertEqual((await self.get("rank"))["badge"], soldier.display_name)

    async def test_the_top_badge_has_no_next_one(self):
        await self.join(A, "ct")
        await self.join(B, "t")
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).set_stat_value("skill", 10 ** 6)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        data = await self.get("badge")
        self.assertEqual(data["badge"]["target_name"], "legend")
        self.assertIsNone(data["next"])

    async def test_in_game_every_badge_says_how_many_wear_it(self):
        """!badges: every ladder, its badges lowest first; the wearers of one are the leaderboard of its group."""
        await self.join(A, "ct")
        await self.join(B, "t")
        manager = self.server.entity_manager
        manager.player_entity_type.get_entity_by_targetname(A).set_stat_value("skill", 1600)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        ladders = (await self.get("badges"))["ladders"]
        self.assertEqual([ladder["entity_type"] for ladder in ladders], ["badge", "playtime_badge"])
        skill, playtime = ladders
        self.assertEqual([badge["target_name"] for badge in skill["badges"]], LADDER)
        self.assertEqual({badge["target_name"]: badge["players"] for badge in skill["badges"] if badge["players"]},
                         {"recruit": 1, "soldier": 1})
        self.assertEqual(skill["players"], 2)
        # who wears one is ranked by the stat its ladder is about
        self.assertEqual({badge["rank_stat"] for badge in playtime["badges"]}, {"active_playtime"})
        for target, wearer in (("soldier", A), ("recruit", B)):
            reply = await self.c.request({"method": "get", "get": {
                "type": "leaderboard", "stat_key": "skill", "group": {"entity_type": "badge", "target_name": target}}})
            self.assertEqual([row["target_name"] for row in reply["data"]["rows"]], [wearer], reply)

    async def test_a_server_without_badges_says_so(self):
        await self.join(A, "ct")
        for code in ("badge", "playtime_badge"):
            self.server.entity_manager.get_entity_type(code=code).entities.clear()
        reply = await self.c.request({"method": "get", "get": {"type": "badge", "target_name": A}})
        self.assertFalse(reply["success"], reply)
        self.assertIn("no badges", reply["error"]["message"])
        self.assertIsNone((await self.get("rank"))["badge"])
        reply = await self.c.request({"method": "get", "get": {"type": "badges"}})
        self.assertIn("no badges", reply["error"]["message"])

    async def test_without_badges_a_player_wears_none(self):
        await self.join(A, "ct")
        badge_type = self.server.entity_manager.get_entity_type(code="badge")
        for key in LADDER:
            badge_type.get_entity_by_targetname(key).set_info_value("needed", 10 ** 9)
        await self.join(B, "t")
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual(self.badge(A), "")


PLAYTIME_LADDER = ["visitor", "regular", "frequent", "dedicated", "devoted", "resident", "stalwart", "lifer", "eternal"]



class PlaytimeLadderTests(PackBase):
    PACK_FILE = "css_default.json"

    async def asyncSetUp(self):
        await PackBase.asyncSetUp(self)
        manager = self.server.entity_manager
        for item in self.pack["entities"]:
            if item["entity_type"] in ("badge", "playtime_badge"):
                entity = manager.get_entity_type(code=item["entity_type"]).get_entity_by_targetname(item["target_name"])
                for key, value in item["infos"].items():
                    entity.set_info_value(key, value)

    badge = BadgeTests.badge
    get = BadgeTests.get

    def playtime_badge(self, target):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target) \
            .get_info_value("playtime_badge")

    async def test_the_pack_declares_a_second_ladder_with_a_picture_each(self):
        ladder = self.server.entity_manager.get_entity_type(code="playtime_badge")
        self.assertEqual(ladder.subtype.of, "player")
        declared = [item for item in self.pack["entities"] if item["entity_type"] == "playtime_badge"]
        self.assertEqual([item["target_name"] for item in declared], PLAYTIME_LADDER)
        for order, item in enumerate(declared, start=1):
            self.assertEqual(item["infos"]["stat"], "active_playtime")
            self.assertEqual(item["infos"]["order"], order)
            self.assertTrue((ROOT / "pulsestats_images" / "badges" / f"playtime_{item['target_name']}.svg").is_file())
        needs = [item["infos"]["needed"] for item in declared]
        self.assertEqual(needs, sorted(needs))
        ladders = [(info.info_key, ladder.code) for info, ladder in self.server.entity_manager.badge_ladders()]
        self.assertEqual(ladders, [("badge", "badge"), ("playtime_badge", "playtime_badge")])

    async def test_a_player_wears_a_badge_of_each_ladder(self):
        await self.join(A, "ct")
        await self.join(B, "t")
        self.assertEqual((self.badge(A), self.playtime_badge(A)), ("recruit", ""))     # no hour played yet
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value("active_playtime", 40000)                                     # 11 hours
        player.set_stat_value("skill", 1600)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        self.assertEqual((self.badge(A), self.playtime_badge(A)), ("soldier", "regular"))

    async def offline(self, target, **stats):
        """A player only the database knows, wearing nothing."""
        manager = self.server.entity_manager
        player_type = manager.player_entity_type
        entity_id = manager.repository.get_or_create_entity(self.server.id, player_type.id, target)
        for key, value in stats.items():
            manager.repository.stat_values[(entity_id, player_type.stats[key].id)] = {"value_int": value, "updated_at": None}
        return lambda key: manager.repository.info_values.get((entity_id, player_type.infos[key].id))

    async def test_an_offline_player_gets_the_badge_they_have_earned(self):
        worn = await self.offline("76561198000000077", active_playtime=40000, skill=1600)
        nobody = await self.offline("76561198000000078")
        info_manager = self.server.entity_manager.info_manager
        await info_manager.refresh_ladders()
        self.assertEqual((worn("badge"), worn("playtime_badge")), ("soldier", "regular"))
        self.assertEqual((nobody("badge"), nobody("playtime_badge")), ("recruit", None))
        self.assertEqual(await info_manager.refresh_ladders(), 0)                  # nothing changed: nothing read

    async def test_moving_a_badge_moves_the_offline_players(self):
        worn = await self.offline("76561198000000077", active_playtime=40000)
        manager = self.server.entity_manager
        await manager.info_manager.refresh_ladders()
        await manager.edit_values("playtime_badge", "regular", {}, {"needed": 50000}, {})
        self.assertEqual(await manager.info_manager.refresh_ladders(), 1)
        self.assertEqual(worn("playtime_badge"), "visitor")

    async def test_the_time_of_a_visit_that_ends_below_min_players_counts(self):
        self.server.config.set_overrides({"MinPlayers": 5})
        await self.join(A, "ct")
        session = self.server.player_manager.sessions[A]
        session.connected_at -= 40000
        await self.server.player_manager.remove_player(A)
        self.assertGreaterEqual(self.stat("player", A, "active_playtime"), 40000)
        self.assertEqual(self.playtime_badge(A), "regular")

    async def test_the_time_of_a_visit_a_crash_cut_short_counts(self):
        repository, player_type = self.server.repository, self.server.entity_manager.player_entity_type
        await self.offline("76561198000000077", active_playtime=1000)
        player_id = repository.find_entity(player_type.id, "76561198000000077")
        now = utcnow()
        visit = repository.open_player_session(self.server.id, player_id, now)
        repository.touch_sessions(now, {visit: {"total": 9000, "active": 7000, "afk": 2000, "spec": 0}})
        repository.close_stale_sessions(self.server.id, self.server._session_time_stats())
        held = {key: repository.stat_values[(player_id, player_type.stats[key].id)]["value_int"]
                for key in ("active_playtime", "playtime")}
        self.assertEqual(held, {"active_playtime": 8000, "playtime": 9000})

    async def test_badge_reads_every_ladder(self):
        await self.join(A, "ct")
        await self.join(B, "t")
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value("active_playtime", 40000)
        await self.push("player_death", **death(self.seq + 1, B, A)["data"])
        data = await self.get("badge")
        self.assertEqual(data["badge"]["target_name"], "recruit")         # the first ladder, as before
        self.assertEqual([ladder["info_key"] for ladder in data["ladders"]], ["badge", "playtime_badge"])
        playtime = data["ladders"][1]
        self.assertEqual((playtime["badge"]["target_name"], playtime["badge"]["place"]), ("regular", 2))
        self.assertEqual((playtime["next"]["target_name"], playtime["next"]["stat_key"]), ("frequent", "active_playtime"))
        self.assertEqual(playtime["badges"], len(PLAYTIME_LADDER))
        # the Player info category of !stats names both
        entity = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "player",
                                                                "target_name": A}})
        keys = [line["key"] for line in entity["data"]["player_info"]]
        self.assertIn("badge", keys)
        self.assertIn("playtime_badge", keys)

    async def test_the_overview_has_a_section_per_ladder(self):
        from pulsestats.api.web.serializers import badges_summary
        summary = badges_summary(self.server)
        self.assertEqual([ladder["entity_type"] for ladder in summary["ladders"]], ["badge", "playtime_badge"])
        self.assertIn("active_playtime", summary["stats"])
