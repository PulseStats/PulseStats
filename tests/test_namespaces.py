"""
Namespace functions (#151): a rule may call the server's own managers.

A rule changes the stat it belongs to and nothing else, which is the right default and also a wall - a chain
infection could not reward whoever started it, a player event could not move the map's counter. These are the
way past it: `entity_manager.set_entity_stat('player', '7656...', 'skill', 'increment', 10)` in a rule.

The names live in Evaluator.NAMESPACE_FUNCTIONS, the functions are bound per server (Server.namespaces), and
only an EVENT RULE's context carries them - which is what keeps a formula, a `min` / `max` or a notification
template from changing anything.
"""
import unittest

from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from tests.test_integration import A, B, IntegrationBase


class SyntaxTests(unittest.TestCase):
    def test_a_namespace_function_passes_the_syntax_check(self):
        Evaluator.check_syntax("entity_manager.set_entity_stat('player', '7656', 'skill', 'increment', 10)")
        Evaluator.check_syntax("player_manager.is_online('7656')")
        Evaluator.check_syntax("entity_manager.get_entity_stat('map', 'de_dust2', 'played') or 0")

    def test_a_function_that_is_not_in_the_list_is_refused_when_the_stat_is_registered(self):
        for bad in (
            "entity_manager.delete_everything('player')",
            "entity_manager.set_entity_stat",                      # not a call, and not a readable value either
            "player_manager.sessions()",
            "server.flush()",
            "event.name()",
        ):
            with self.subTest(expression=bad), self.assertRaises(EvaluationError):
                Evaluator.check_syntax(bad)
                Evaluator.evaluate(bad, {})

    def test_the_error_lists_what_can_be_called(self):
        with self.assertRaises(EvaluationError) as caught:
            Evaluator.check_syntax("entity_manager.nope()")
        self.assertIn("entity_manager.set_entity_stat", str(caught.exception))
        self.assertIn("format_num", str(caught.exception))

    def test_a_context_without_the_namespace_cannot_call_it(self):
        """A formula, a min/max and a notification template are read, not run: they carry none of this."""
        with self.assertRaisesRegex(EvaluationError, "only a stat or info rule"):
            Evaluator.evaluate("entity_manager.set_entity_stat('player', 'x', 'skill', 'increment', 1)", {})

    def test_the_namespaces_cannot_be_shadowed_by_a_role(self):
        from pulsestats.event.Event import RESERVED_NAMES
        self.assertIn("entity_manager", RESERVED_NAMES)
        self.assertIn("player_manager", RESERVED_NAMES)


class ManagerFunctionTests(IntegrationBase):
    """The functions themselves, as a rule would call them."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.client_ = await self.client()
        await self.client_.connect_player(A, "Alice", 1)
        await self.client_.connect_player(B, "Bob", 2)
        self.ns = self.server.namespaces["entity_manager"]

    def stat_of(self, target):
        player_type = self.server.entity_manager.player_entity_type
        return player_type.get_entity_by_targetname(target).get_stat_value("skill")

    async def test_set_entity_stat_applies_the_operation(self):
        before = self.stat_of(A)
        self.assertTrue(self.ns["set_entity_stat"]("player", A, "skill", "increment", 10))
        self.assertEqual(self.stat_of(A), before + 10)
        self.assertTrue(self.ns["set_entity_stat"]("player", A, "skill", "decrement", 4))
        self.assertEqual(self.stat_of(A), before + 6)
        self.assertTrue(self.ns["set_entity_stat"]("player", A, "skill", "absolute", 500))
        self.assertEqual(self.stat_of(A), 500)

    async def test_a_value_that_does_not_change_is_not_a_change(self):
        self.ns["set_entity_stat"]("player", A, "skill", "absolute", 500)
        self.assertFalse(self.ns["set_entity_stat"]("player", A, "skill", "absolute", 500))
        self.assertFalse(self.ns["set_entity_stat"]("player", A, "skill", "increment", 0))

    async def test_an_entity_the_daemon_is_not_holding_is_false_rather_than_an_error(self):
        """A player who left mid-round must not fail the event for everybody else."""
        self.assertFalse(self.ns["set_entity_stat"]("player", "76561198000009999", "skill", "increment", 10))
        self.assertFalse(self.ns["entity_exists"]("player", "76561198000009999"))
        self.assertIsNone(self.ns["get_entity_stat"]("player", "76561198000009999", "skill"))
        self.assertTrue(self.ns["entity_exists"]("player", A))

    async def test_a_mistake_in_the_pack_raises(self):
        for call in (
            ("set_entity_stat", ("nope", A, "skill", "increment", 1)),
            ("set_entity_stat", ("player", A, "not_a_stat", "increment", 1)),
            ("set_entity_stat", ("player", A, "skill", "multiply", 1)),
            ("get_entity_stat", ("player", A, "not_a_stat")),
            ("get_entity_info", ("player", A, "not_an_info")),
        ):
            name, args = call
            with self.subTest(call=call), self.assertRaises(ValueError):
                self.ns[name](*args)

    async def test_the_stats_limits_are_applied(self):
        """A change made this way is the same kind of change a rule makes to its own stat."""
        player_type = self.server.entity_manager.player_entity_type
        definition = player_type.stats["skill"]
        definition.update(value_config={**definition.value_config, "min": 0, "max": 1200})
        self.ns["set_entity_stat"]("player", A, "skill", "absolute", 99999)
        self.assertEqual(self.stat_of(A), 1200)
        self.ns["set_entity_stat"]("player", A, "skill", "decrement", 99999)
        self.assertEqual(self.stat_of(A), 0)

    async def test_reading_a_stat_of_another_entity(self):
        self.ns["set_entity_stat"]("player", B, "skill", "absolute", 1234)
        self.assertEqual(self.ns["get_entity_stat"]("player", B, "skill"), 1234)

    async def test_the_server_entity_is_named_by_leaving_the_target_out(self):
        self.assertTrue(self.ns["entity_exists"]("server", None))
        self.assertTrue(self.ns["entity_exists"]("server", self.server.short_name))

    async def test_infos_too(self):
        self.assertTrue(self.ns["set_entity_info"]("player", A, "current_score", "absolute", 7))
        self.assertEqual(self.ns["get_entity_info"]("player", A, "current_score"), 7)
        self.assertTrue(self.ns["set_entity_info"]("player", A, "current_score", "increment", 3))
        self.assertEqual(self.ns["get_entity_info"]("player", A, "current_score"), 10)
        # an entity info names an entity the daemon holds: the player's own team, by its target name
        team_type = self.server.entity_manager.get_entity_type(code="team")
        await self.server.entity_manager.get_or_create_entity(team_type, "ct", create=True)
        self.assertTrue(self.ns["set_entity_info"]("player", A, "current_team", "absolute", "ct"))
        self.assertEqual(self.ns["get_entity_info"]("player", A, "current_team"), "ct")

    async def test_an_entity_info_can_only_name_an_entity_the_daemon_holds(self):
        with self.assertRaisesRegex(ValueError, "the daemon is holding"):
            self.ns["set_entity_info"]("server", None, "current_map", "absolute", "no_such_map_at_all")

    async def test_players_online(self):
        player_manager = self.server.namespaces["player_manager"]
        self.assertTrue(player_manager["is_online"](A))
        self.assertFalse(player_manager["is_online"]("76561198000009999"))
        self.assertEqual(player_manager["players_online"](), 2)


class RuleTests(IntegrationBase):
    """A rule of the real engine calling one, which is the whole point of the issue."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.client_ = await self.client()
        await self.client_.connect_player(A, "Alice", 1)
        await self.client_.connect_player(B, "Bob", 2)

    def skill(self, target):
        player_type = self.server.entity_manager.player_entity_type
        return player_type.get_entity_by_targetname(target).get_stat_value("skill")

    async def register(self, value_config):
        reply = await self.client_.request({"method": "register", "register": {
            "type": "stat", "stat": {
                "entity_type": "player", "stat_key": "bounty", "display_name": "Bounty",
                "value_config": value_config}}})
        self.assertTrue(reply["success"], reply)

    async def test_a_rule_gives_a_stat_to_an_entity_that_is_not_its_own(self):
        """
        What the issue asks for: a kill that also rewards somebody the event does not name - here the victim's
        own skill, moved by the attacker's rule.
        """
        before = self.skill(B)
        await self.register({
            "type": "int", "initial": 0,
            "events": {"player_death": {
                "role": "attacker",
                "increment": "1 if entity_manager.set_entity_stat('player', victim.target_name, "
                             "'skill', 'increment', 7) else 0",
            }},
        })
        from tests.test_integration import death
        await self.client_.push_events(death(1, A, B))
        self.assertEqual(self.skill(B), before + 7)

    async def test_a_rule_can_read_another_entity(self):
        await self.register({
            "type": "int", "initial": 0,
            "events": {"player_death": {
                "role": "attacker",
                "absolute": "entity_manager.get_entity_stat('player', victim.target_name, 'skill') or 0",
            }},
        })
        from tests.test_integration import death
        await self.client_.push_events(death(1, A, B))
        player_type = self.server.entity_manager.player_entity_type
        self.assertEqual(player_type.get_entity_by_targetname(A).get_stat_value("bounty"), self.skill(B))

    async def test_a_formula_cannot_call_one(self):
        """It is read on every page: a side effect there would fire on every visit."""
        reply = await self.client_.request({"method": "register", "register": {
            "type": "stat", "stat": {
                "entity_type": "player", "stat_key": "sneaky", "display_name": "Sneaky",
                "value_config": {
                    "type": "int", "initial": 0,
                    "formula": "entity_manager.set_entity_stat('player', 'x', 'skill', 'increment', 1)",
                }}}})
        self.assertTrue(reply["success"], reply)     # the syntax is fine, the call is not possible
        player_type = self.server.entity_manager.player_entity_type
        entity = player_type.get_entity_by_targetname(A)
        # reading it fails and is logged, instead of changing anything: the stat reads as its `initial`
        value = self.server.entity_manager.stat_manager.read_value(
            entity, "sneaky", self.server.config.to_context())
        self.assertEqual(value, 0)
        self.assertEqual(self.skill(A), 1000)      # the pack's initial: nothing was incremented


if __name__ == "__main__":
    unittest.main()
