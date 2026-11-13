"""
`"role": "this"` on an event that has no player role (round_end, map_start...): the rule runs once for every connected
player, `this` being that player, and the `this` notification recipient is the player whose stat changed.
"""
from tests.test_event_reports import ReportBase, reported
from tests.test_integration import A, B, C, death


def round_end(seq):
    return {"name": "round_end", "seq": seq, "data": {"winner": "ct", "team": "ct"}}


class ThisRoleTests(ReportBase):
    async def register_stat(self, stat_key, rule, event_name="round_end"):
        return await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": stat_key, "display_name": stat_key,
            "value_config": {"type": "int", "initial": 0, "events": {event_name: rule}},
        }}})

    async def test_a_this_rule_runs_for_every_connected_player(self):
        r = await self.register_stat("rounds_seen", {"role": "this", "increment": 1})
        self.assertTrue(r["success"], r)
        await self.c.push_events(round_end(1))
        await self.c.push_events(round_end(2))
        self.assertEqual(self.stat("player", A, "rounds_seen"), 2)
        self.assertEqual(self.stat("player", B, "rounds_seen"), 2)

    async def test_each_player_has_its_own_variables(self):
        # one variables scope per player, otherwise the 2nd player fails with "Duplicate variable"
        r = await self.register_stat("rounds_seen", {"role": "this", "variables": {"step": "this.stats.kills + 1"},
                                                     "increment": "variables.step"})
        self.assertTrue(r["success"], r)
        await self.c.push_events(death(1, A, B))
        await self.c.push_events(round_end(2))
        self.assertEqual(self.stat("player", A, "rounds_seen"), 2)      # A has 1 kill
        self.assertEqual(self.stat("player", B, "rounds_seen"), 1)

    async def test_the_this_recipient_gets_its_own_message(self):
        r = await self.register_stat("rounds_seen", {"role": "this", "increment": 1, "notification": {
            "this": "{this.name}: {variables.this_rounds_seen_old} -> {variables.this_rounds_seen_new}"}})
        self.assertTrue(r["success"], r)
        notifications = reported(await self.c.push_events(round_end(1)))[1]["notifications"]
        self.assertEqual(
            sorted((n["recipient"], n["target_name"], n["message"]) for n in notifications),
            [("this", A, "Alice: 0 -> 1"), ("this", B, "Bob: 0 -> 1")],
        )

    async def test_the_this_recipient_also_works_on_a_rule_with_a_role(self):
        r = await self.register_stat("kills_seen", {"role": "attacker", "increment": 1, "notification": {
            "this": "{this.name} has {variables.this_kills_seen_new}"}}, event_name="player_death")
        self.assertTrue(r["success"], r)
        notifications = reported(await self.c.push_events(death(1, A, B)))[1]["notifications"]
        self.assertIn({"recipient": "this", "target_name": A, "message": "Alice has 1"}, notifications)

    async def test_a_player_that_connects_later_is_a_target_from_then_on(self):
        await self.register_stat("rounds_seen", {"role": "this", "increment": 1})
        await self.c.push_events(round_end(1))
        await self.c.connect_player(C, "Carol", userid=13)
        await self.c.push_events(round_end(2))
        self.assertEqual(self.stat("player", A, "rounds_seen"), 2)
        self.assertEqual(self.stat("player", C, "rounds_seen"), 1)

    async def test_a_this_rule_on_an_event_with_a_player_role_does_nothing(self):
        r = await self.register_stat("deaths_seen", {"role": "this", "increment": 1}, event_name="player_death")
        self.assertTrue(r["success"], r)
        with self.assertLogs("EventManager", level="WARNING") as logs:
            await self.c.push_events(death(1, A, B))
        self.assertIn("cannot be used on event 'player_death'", "\n".join(logs.output))
        self.assertEqual(self.stat("player", A, "deaths_seen"), 0)
        self.assertEqual(self.stat("player", B, "deaths_seen"), 0)

    async def test_a_broadcast_in_a_this_rule_is_refused(self):
        # a 'this' rule runs once per player: a broadcast would be sent once per player
        r = await self.register_stat("rounds_seen", {"role": "this", "increment": 1, "notification": {"broadcast": "x"}})
        self.assertFalse(r["success"], r)
        self.assertIn("instead of 'broadcast'", r["error"]["message"])

    async def test_a_this_info_rule_sets_the_info_of_every_player(self):
        r = await self.c.request({"method": "register", "register": {"type": "info", "info": {
            "entity_type": "player", "info_key": "saw_round_end", "display_name": "Saw a round end",
            "value_config": {"type": "bool", "initial": False, "events": {"round_end": {"role": "this", "absolute": True}}},
        }}})
        self.assertTrue(r["success"], r)
        await self.c.push_events(round_end(1))
        players = self.server.entity_manager.get_entity_type(code="player")
        for target in (A, B):
            with self.subTest(target=target):
                self.assertIs(players.get_entity_by_targetname(target).get_info_value("saw_round_end"), True)
