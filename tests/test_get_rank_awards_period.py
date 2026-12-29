"""
The three `get` types the player commands needed: `rank`, `awards` and `period`.

`!top` says who the best ten are, which answers nothing for the nine hundredth player; the daemon announces an
award once and then never mentions it again; and an open period's counters are the only place "what have I done
this map" is written at all. None of the three could be asked for over the protocol, so `pulsestats_commands`
could not show them.

`period` is answered entirely from memory, which is the point of it: a period that is still running has nothing
in the database yet.
"""
from tests.test_integration import A, B, C
from tests.test_periods_awards import PeriodBase


class RankTests(PeriodBase):
    async def rank(self, target=A, **fields):
        reply = await self.c.request({"method": "get", "get": {"type": "rank", "target_name": target, **fields}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    async def test_a_rank_is_a_position_and_the_size_of_the_board(self):
        """"#42" is not an answer on its own: 42nd of 48 and 42nd of 4,000 are opposite facts."""
        await self.play_a_map()
        await self.server.flush()
        data = await self.rank()
        self.assertEqual(data["stat_key"], self.server.main_stat(self.server.entity_manager.player_entity_type).stat_key)
        self.assertEqual(data["position"], 1)                 # Alice killed the most
        # the board is whoever has a value for the stat at all, which is not everybody who connected
        self.assertGreaterEqual(data["total"], 2)
        self.assertEqual(data["target_name"], A)
        self.assertEqual(data["name"], "Alice")
        self.assertFalse(data["hidden"])

    async def test_another_stat_can_be_ranked_and_an_unrankable_one_is_refused(self):
        await self.play_a_map()
        await self.server.flush()
        self.assertEqual((await self.rank(stat_key="kills"))["stat_key"], "kills")
        reply = await self.c.request({"method": "get", "get": {
            "type": "rank", "target_name": A, "stat_key": "no_such_stat"}})
        self.assertFalse(reply["success"], reply)

    async def test_a_hidden_rank_has_no_position_but_still_has_a_value(self):
        await self.play_a_map()
        await self.server.flush()
        await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
            "unique_id": A, "hide_rank": True, "hide_profile": False}}})

        data = await self.rank()
        self.assertTrue(data["hidden"])
        self.assertIsNone(data["position"])
        self.assertIsNotNone(data["value"])
        # themselves and an admin see it: a player asking !rank is asking about themselves
        self.assertIsNotNone((await self.rank(viewer_id=A))["position"])
        self.assertIsNotNone((await self.rank(admin=True))["position"])

    async def test_a_hidden_profile_is_unknown_the_way_get_entity_says_it_is(self):
        await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
            "unique_id": A, "hide_rank": False, "hide_profile": True}}})
        reply = await self.c.request({"method": "get", "get": {"type": "rank", "target_name": A}})
        self.assertFalse(reply["success"], reply)
        self.assertTrue((await self.c.request({"method": "get", "get": {
            "type": "rank", "target_name": A, "viewer_id": A}}))["success"])


class EntityAwardsTests(PeriodBase):
    async def awards_of(self, target=A, **fields):
        reply = await self.c.request({"method": "get", "get": {"type": "awards", "target_name": target, **fields}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    async def test_the_awards_somebody_won_with_the_period_they_won_them_in(self):
        await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})
        await self.server.flush()

        data = await self.awards_of()
        self.assertGreaterEqual(data["total"], 1)
        won = {row["award_key"]: row for row in data["rows"]}
        self.assertIn("best_killer", won)
        self.assertEqual(won["best_killer"]["rank_position"], 1)
        self.assertEqual(won["best_killer"]["value"], 2.0)
        self.assertEqual(won["best_killer"]["period_kind"], "map")
        # which map it was won on: "best killer" means something different on every one of them
        self.assertEqual(won["best_killer"]["scope_target"], "ze_mako")
        self.assertIsNotNone(won["best_killer"]["won_at"])
        self.assertFalse(won["best_killer"]["is_open"])

    async def test_an_award_whose_definition_is_gone_keeps_its_key_as_its_name(self):
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()
        self.pm._award_rows = []
        self.pm.refresh_awards()

        won = {row["award_key"]: row for row in (await self.awards_of())["rows"]}
        self.assertEqual(won["best_killer"]["display_name"], "best_killer")

    async def test_nobody_has_won_anything_yet(self):
        data = await self.awards_of(B)
        self.assertEqual((data["total"], data["rows"]), (0, []))

    async def test_the_limit_is_checked(self):
        for limit in (0, 51, "ten"):
            with self.subTest(limit=limit):
                reply = await self.c.request({"method": "get", "get": {
                    "type": "awards", "target_name": A, "limit": limit}})
                self.assertFalse(reply["success"], reply)


class OpenPeriodTests(PeriodBase):
    async def period(self, **fields):
        reply = await self.c.request({"method": "get", "get": {"type": "period", **fields}})
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    async def test_the_finest_open_period_is_the_default(self):
        """A map is the period a player notices; a week is the one they hear about."""
        for row in self.repo.period_types:
            row["level"] = {"map": 10, "round": 5, "day": 30}.get(row["kind"])
            if row["kind"] == "round":
                row["scope_role"] = "map"                     # like the packs: a round of the map (#535)
        self.pm.load()
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.c.push_events({"name": "round_start", "data": {"map": "ze_a"}})

        self.assertEqual(self.pm.open["round"].parent_id, self.pm.open["map"].id)   # the round is inside the map
        data = await self.period()
        # 10, not the day at 30, and not the round at 5 either: a round is a part of the map (#535)
        self.assertEqual(data["kind"], "map")
        self.assertEqual(data["scope_target"], "ze_a")
        self.assertLessEqual({"map", "round"}, {entry["kind"] for entry in data["open_kinds"]})

    async def test_what_one_player_has_gained_since_it_opened(self):
        """The counters of an open period are in memory and nowhere else: this is the only way to read them."""
        await self.play_a_map()
        data = await self.period(kind="map", target_name=A)
        gained = {entry["stat_key"]: entry["value"] for entry in data["gained"]}
        self.assertEqual(gained["kills"], 2.0)
        self.assertEqual(data["players"], 3)
        self.assertGreaterEqual(data["seconds"], 0)
        self.assertIsNotNone(data["started_at"])

    async def test_a_player_who_has_done_nothing_has_gained_nothing(self):
        await self.play_a_map(kills=((A, C),))
        self.assertEqual((await self.period(kind="map", target_name=B))["gained"], [])

    async def test_the_awards_it_would_give_if_it_ended_now(self):
        """compute_awards is what really gives them when it closes, so this cannot drift from what happens."""
        await self.play_a_map()
        data = await self.period(kind="map")
        best = next(entry for entry in data["awards"] if entry["award_key"] == "best_killer")
        self.assertEqual(best["display_name"], "best_killer")
        self.assertEqual([(row["rank"], row["target_name"], row["value"]) for row in best["rows"]],
                         [(1, A, 2.0), (2, B, 1.0)])
        self.assertEqual(best["rows"][0]["name"], "Alice")

    async def test_a_hidden_player_keeps_the_place_without_the_name(self):
        await self.play_a_map()
        for privacy in ({"hide_rank": True, "hide_profile": False}, {"hide_rank": False, "hide_profile": True}):
            with self.subTest(**privacy):
                await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
                    "unique_id": A, **privacy}}})
                data = await self.period(kind="map", viewer_id=A)
                best = next(entry for entry in data["awards"] if entry["award_key"] == "best_killer")
                self.assertEqual([(row["rank"], row["target_name"], row["name"], row["value"]) for row in best["rows"]],
                                 [(1, None, "Hidden player", 2.0), (2, B, "Bob", 1.0)])

    async def test_a_kind_that_is_not_open_and_one_that_does_not_exist(self):
        for kind, in (("map",), ("fortnight",)):
            with self.subTest(kind=kind):
                reply = await self.c.request({"method": "get", "get": {"type": "period", "kind": kind}})
                self.assertFalse(reply["success"], reply)

    async def test_no_period_at_all_is_an_answer_and_not_a_crash(self):
        self.pm.open.clear()            # the fixture's daily window is open from the start
        reply = await self.c.request({"method": "get", "get": {"type": "period"}})
        self.assertFalse(reply["success"], reply)
        self.assertIn("No period", reply["error"]["message"])

    async def test_an_unknown_get_type_names_all_of_them(self):
        reply = await self.c.request({"method": "get", "get": {"type": "nonsense"}})
        self.assertFalse(reply["success"], reply)
        for name in ("entity", "leaderboard", "server", "rank", "awards", "period"):
            self.assertIn(name, reply["error"]["message"])


class PeriodGainsOfAnyEntityTests(PeriodBase):
    async def test_a_map_has_gained_something_too(self):
        """A period is about an entity and also counts it: `!session` for a map is the same request."""
        await self.play_a_map("ze_a")
        reply = await self.c.request({"method": "get", "get": {
            "type": "period", "kind": "map", "entity_type": "map", "target_name": "ze_a"}})
        self.assertTrue(reply["success"], reply)
        self.assertIsInstance(reply["data"]["gained"], list)

    async def test_a_death_counts_for_the_victim_as_well(self):
        await self.play_a_map(kills=((A, C), (A, C)))
        gained = {entry["stat_key"]: entry["value"]
                  for entry in (await self.c.request({"method": "get", "get": {
                      "type": "period", "kind": "map", "target_name": C}}))["data"]["gained"]}
        self.assertEqual(gained.get("deaths"), 2.0)
