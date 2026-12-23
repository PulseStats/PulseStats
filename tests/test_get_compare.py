"""
`get compare`: !compare, the website's Compare page in game - two to four players side by side, who leads each row,
and what they did to each other.
"""
from tests.test_integration import A, B, C
from tests.test_periods_awards import PeriodBase


class CompareTests(PeriodBase):
    async def compare(self, *targets, ok=True, **fields):
        reply = await self.c.request({"method": "get", "get": {"type": "compare", "targets": list(targets), **fields}})
        self.assertEqual(reply["success"], ok, reply)
        return reply["data"] if ok else reply["error"]["message"]

    async def test_two_players_side_by_side_with_the_leader_of_each_row(self):
        await self.play_a_map()                 # Alice kills Carl twice, Bob kills Carl once
        await self.server.flush()
        data = await self.compare(A, B)
        self.assertEqual([player["name"] for player in data["players"]], ["Alice", "Bob"])
        kills = next(stat for stat in data["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["values"], [2, 1])
        self.assertEqual(kills["texts"], ["2", "1"])
        self.assertEqual(kills["best"], [0])                     # Alice leads it
        self.assertEqual(data["rows_led"][0], sum(1 for stat in data["stats"] if 0 in stat["best"]))
        facts = {fact["key"]: fact for fact in data["facts"]}
        self.assertIn("playtime", facts)
        self.assertEqual(facts["awards"]["texts"], ["0 (0 won)", "0 (0 won)"])
        self.assertEqual(facts["last_seen"]["texts"], ["now", "now"])
        self.assertTrue(all(player["online"] for player in data["players"]))

    async def test_a_tie_leads_nobody(self):
        data = await self.compare(A, B)
        self.assertTrue(all(stat["best"] == [] for stat in data["stats"] if stat["values"] == [stat["values"][0]] * 2))

    async def test_only_the_leading_stats_unless_every_stat_is_asked_for(self):
        data = await self.compare(A, B)
        self.assertTrue(all(stat["leading"] for stat in data["stats"]))
        everything = await self.compare(A, B, all_stats=True)
        self.assertEqual(len(everything["stats"]), everything["stat_count"])
        self.assertGreaterEqual(everything["stat_count"], len(data["stats"]))
        self.assertTrue(everything["all_stats"])

    async def test_head_to_head_counts_what_they_did_to_each_other(self):
        await self.play_a_map()
        await self.server.flush()
        data = await self.compare(A, C)
        duels = data["head_to_head"]["events"]
        self.assertEqual(len(duels), 1)
        self.assertEqual(duels[0]["event_name"], "player_death")
        self.assertEqual(duels[0]["counts"], [{"attacker": 0, "victim": 1, "times": 2}])
        # three of them: every pair, by their indexes in the comparison
        three = await self.compare(A, B, C)
        counts = {(c["attacker"], c["victim"]): c["times"] for c in three["head_to_head"]["events"][0]["counts"]}
        self.assertEqual(counts, {(0, 2): 2, (1, 2): 1})

    async def test_the_targets_are_checked(self):
        self.assertIn("2 to 4", await self.compare(A, ok=False))
        self.assertIn("twice", await self.compare(A, A, ok=False))
        self.assertIn("76561198999999999", await self.compare(A, "76561198999999999", ok=False))
        # one comma separated string works too: what a plugin builds most easily
        reply = await self.c.request({"method": "get", "get": {"type": "compare", "targets": f"{A},{B}"}})
        self.assertTrue(reply["success"], reply)

    async def test_a_hidden_profile_refuses_the_comparison_and_a_hidden_rank_shows_no_place(self):
        await self.play_a_map()
        await self.server.flush()
        await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
            "unique_id": B, "hide_rank": True, "hide_profile": False}}})
        data = await self.compare(A, B)
        rank = next(fact for fact in data["facts"] if fact["key"] == "rank")
        self.assertEqual(rank["texts"][1], "hidden")
        self.assertEqual(rank["texts"][0], "#1")
        self.assertIsNotNone(data["ranked_by"])
        await self.c.request({"method": "push", "push": {"type": "player", "action": "privacy", "player": {
            "unique_id": B, "hide_rank": False, "hide_profile": True}}})
        self.assertIn("hidden", await self.compare(A, B, ok=False))
        self.assertTrue((await self.c.request({"method": "get", "get": {
            "type": "compare", "targets": [A, B], "viewer_id": B}}))["success"])

    async def test_awards_count_and_those_won_outright(self):
        await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})
        await self.server.flush()
        data = await self.compare(A, B)
        players = data["players"]
        self.assertGreaterEqual(players[0]["awards_total"], players[0]["awards_first"])
        self.assertGreaterEqual(players[0]["awards_first"], 1)              # Alice was the best killer
