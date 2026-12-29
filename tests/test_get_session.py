"""
`get session`: what a player has done since they connected (#209).

`!session` used to answer with the open map period, which is a different question. A period is a map, a day or
a week; a visit is none of those - somebody who joined halfway through a map and stayed for three has no period
that covers their visit - and the period reply carried the awards it would give and the other open periods,
which is what `!periods` is for.

So this answers the visit and only the visit: how long and how it was spent, every stat that moved with what it
moved from and by, and the places gained or lost in the server's own ranking.
"""
from tests.test_integration import A, B, death
from tests.test_periods_awards import PeriodBase


class SessionBase(PeriodBase):
    async def session(self, target=A, **fields):
        reply = await self.c.request({"method": "get", "get": {"type": "session", "target_name": target, **fields}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    def changed(self, data):
        return {change["stat_key"]: change for change in data["changes"]}


class SessionTests(SessionBase):
    async def test_a_fresh_session_has_moved_nothing_they_played_for(self):
        """
        Connecting is itself part of the visit, so a `connections` counter legitimately moves; nothing they
        played for has.
        """
        data = await self.session()
        self.assertEqual([change["stat_key"] for change in data["changes"]], ["connections"])
        self.assertEqual(data["target_name"], A)
        self.assertEqual(data["name"], "Alice")
        self.assertEqual(data["counted_from"], "connect")
        self.assertIn("total", data["seconds"])

    async def test_every_stat_that_moved_is_listed_with_where_it_moved_from(self):
        await self.c.push_events(death(1, A, B, headshot=True), death(2, A, B))
        changes = self.changed(await self.session())
        self.assertEqual((changes["kills"]["old"], changes["kills"]["new"], changes["kills"]["gain"]), (0, 2, 2))
        self.assertEqual(changes["headshots"]["gain"], 1)
        self.assertNotIn("deaths", changes)                   # Alice died for nothing: it did not move
        # the victim's side of the same two events
        victim = self.changed(await self.session(B))
        self.assertEqual(victim["deaths"]["gain"], 2)

    async def test_the_biggest_movement_is_first(self):
        await self.c.push_events(*[death(seq, A, B, headshot=(seq % 2 == 0)) for seq in range(1, 6)])
        gains = [change["gain"] for change in (await self.session())["changes"]]
        self.assertEqual(gains, sorted(gains, key=abs, reverse=True), gains)

    async def test_a_duration_carries_what_to_print(self):
        """A plugin only sees numbers: "Play time | 7" was seven seconds read as seven (#203)."""
        definition = next((d for d in self.server.entity_manager.player_entity_type.stats.values()
                           if d.stat_type.value == "duration" and not d.is_derived and not d.is_hidden), None)
        self.assertIsNotNone(definition, "the pack has no duration stat to check with")
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        player.set_stat_value(definition.stat_key, 114)
        change = self.changed(await self.session())[definition.stat_key]
        self.assertEqual(change["gain"], 114)
        self.assertEqual(change["display_gain"], "1m 54s")
        self.assertIsNotNone(data_display := (await self.session())["display_seconds"])
        self.assertTrue(data_display)

    async def test_the_rank_says_where_they_were_and_where_they_are(self):
        """Positive is places GAINED: a rank improves as its number falls, and +3 reads as an improvement."""
        await self.play_a_map()
        await self.server.flush()
        rank = (await self.session())["rank"]
        self.assertEqual(rank["stat_key"],
                         self.server.main_stat(self.server.entity_manager.player_entity_type).stat_key)
        self.assertEqual(rank["position"], 1)                 # Alice took the kills
        self.assertGreaterEqual(rank["total"], 1)
        self.assertIn("moved", rank)

    async def test_somebody_who_moved_up_has_a_positive_move(self):
        session = self.server.player_manager.find(A)
        session.start_rank = 4                                # where they were when they sat down
        await self.play_a_map()
        await self.server.flush()
        rank = (await self.session())["rank"]
        self.assertEqual(rank["start"], 4)
        self.assertEqual(rank["moved"], 4 - rank["position"])
        self.assertGreater(rank["moved"], 0)

    async def test_the_main_stat_says_what_the_visit_did_to_it(self):
        """The main stat is in no category: its change is on the rank line, or nowhere."""
        main = self.server.main_stat(self.server.entity_manager.player_entity_type).stat_key
        self.assertEqual((await self.session())["rank"]["gain"], 0)
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        before = player.get_stat_value(main)
        player.set_stat_value(main, before + 35)
        self.assertEqual((await self.session())["rank"]["gain"], 35)
        player.set_stat_value(main, before - 5)
        self.assertEqual((await self.session())["rank"]["gain"], -5)
        # a hidden rank hides the place, not the stat (which !stats shows too)
        player.hide_rank = True
        rank = (await self.session(viewer_id=B))["rank"]
        self.assertEqual((rank["gain"], rank["position"], rank["hidden"]), (-5, None, True))

    async def test_a_resume_counts_from_the_resume_and_says_so(self):
        """
        A session announced again mid-visit (a daemon restart, a dropped connection) has nothing to carry over:
        no snapshot of the real start was stored anywhere. It counts from there and the reply says which, rather
        than counting from zero and calling it the visit.
        """
        await self.c.push_events(death(1, A, B))
        await self.c.request({"method": "push", "push": {"type": "player", "action": "connect", "player": {
            "unique_id": A, "name": "Alice", "ip": "1.2.3.4:27005", "userid": 1, "resumed": True}}})
        data = await self.session()
        self.assertEqual(data["counted_from"], "resume")
        self.assertEqual(self.server.player_manager.find(A).start_stats["kills"], 1)
        self.assertEqual(data["changes"], [])                 # the kill is before the resume, not after it
        await self.c.push_events(death(2, A, B))
        self.assertEqual(self.changed(await self.session())["kills"]["gain"], 1)

    async def test_a_player_who_is_not_here_has_no_session(self):
        """"Nothing happened" and "they are not here" are different things to be told in chat."""
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": B}}})
        reply = await self.c.request({"method": "get", "get": {"type": "session", "target_name": B}})
        self.assertFalse(reply["success"], reply)
        self.assertIn("not connected", str(reply.get("error", "")))

    async def test_a_hidden_profile_is_unknown_the_way_the_others_say_it_is(self):
        await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
            "unique_id": A, "hide_rank": False, "hide_profile": True}}})
        reply = await self.c.request({"method": "get", "get": {"type": "session", "target_name": A}})
        self.assertFalse(reply["success"], reply)
        self.assertIsNotNone((await self.session(A, viewer_id=A))["changes"] is not None)

    async def test_it_carries_no_period_and_no_award(self):
        """The whole point: !session is the visit, !periods is the period and what it would give."""
        await self.play_a_map()
        data = await self.session()
        for absent in ("awards", "gained", "open_kinds", "kind", "scope_target", "players"):
            self.assertNotIn(absent, data, absent)


class SessionCategoriesAndPlayerInfoTests(SessionBase):
    """
    `!session` opens in the categories `!stats` has (the type's sections), and `!stats`, `!rank`, `!points` and
    `!session` all carry a "Player info" category - their rank, their badge, their clan and country - which keeps
    their privacy: `!getsession` on somebody who hides their rank shows no place, and a hidden profile is refused.
    """

    async def test_the_changes_are_in_the_types_categories_the_main_stat_in_none(self):
        await self.c.push_events(death(1, A, B, headshot=True), death(2, A, B))
        data = await self.session()
        player_type = self.server.entity_manager.player_entity_type
        main = self.server.main_stat(player_type).stat_key
        moved = [change["stat_key"] for change in data["changes"]]
        listed = [key for section in data["sections"] for key in section["stats"]]
        self.assertEqual(sorted(listed), sorted(key for key in moved if key != main))
        self.assertNotIn(main, listed)
        kills = next(section for section in data["sections"] if "kills" in section["stats"])
        self.assertEqual(kills["key"], player_type.section_of(player_type.stats["kills"]))
        self.assertTrue(kills["name"])

    async def test_the_session_and_the_stats_carry_the_player_info(self):
        await self.play_a_map()
        await self.server.flush()
        info = {line["key"]: line for line in (await self.session())["player_info"]}
        self.assertEqual(info["rank"]["value"].split(" of ")[0], "#1")       # Alice took the kills
        self.assertIn(self.server.main_stat(self.server.entity_manager.player_entity_type).display_name,
                      info["rank"]["name"])
        reply = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "player",
                                                               "target_name": A}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual({line["key"] for line in reply["data"]["player_info"]}, set(info))

    async def test_a_hidden_rank_is_hidden_from_somebody_else(self):
        await self.play_a_map()
        await self.server.flush()
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).hide_rank = True
        theirs = await self.session(viewer_id=B)
        self.assertIsNone(theirs["rank"]["position"])
        self.assertIsNone(theirs["rank"]["moved"])
        self.assertEqual(next(line for line in theirs["player_info"] if line["key"] == "rank")["value"], "hidden")
        own = await self.session(viewer_id=A)
        self.assertEqual(own["rank"]["position"], 1)
        admin = await self.session(viewer_id=B, admin=True)
        self.assertEqual(admin["rank"]["position"], 1)

    async def test_a_hidden_profile_has_no_session_for_anybody_else(self):
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).hide_profile = True
        reply = await self.c.request({"method": "get", "get": {"type": "session", "target_name": A,
                                                               "viewer_id": B}})
        self.assertFalse(reply["success"])
        self.assertIn("hidden", str(reply).lower())
        self.assertEqual((await self.session(viewer_id=A))["target_name"], A)
