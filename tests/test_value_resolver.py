"""Tests for resolvers/ValueResolver.py: YOUR if / elif / else format."""
import unittest

from pulsestats.Constants import Operation
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.resolvers.ValueResolver import ValueResolver


def resolver(events):
    r = ValueResolver({"type": "int", "initial": 0, "events": events})
    r.resolve()
    return r


class VariableChainTests(unittest.TestCase):
    """The variables of a rule feed one expression into the next: the size guards hold for the chain too."""

    def chain(self, first, step, levels):
        # few enough levels to stay small if a guard breaks: the test must fail, not freeze
        variables = {"v0": first}
        for level in range(1, levels + 1):
            variables[f"v{level}"] = step(f"variables.v{level - 1}")
        return resolver({"e": {"variables": variables, "absolute": "1"}}).evaluate({"event": {}}, "e")

    def test_products_of_products(self):
        with self.assertRaisesRegex(EvaluationError, "too large"):
            self.chain("2 ** 64 * 2 ** 64", lambda v: " * ".join([v] * 22), levels=3)

    def test_lists_of_lists(self):
        for opening, closing in ("[]", "()"):
            with self.subTest(opening), self.assertRaisesRegex(EvaluationError, "too large"):
                self.chain("[1, 1, 1, 1, 1, 1, 1, 1, 1, 1]", lambda v: opening + ", ".join([v] * 30) + closing, levels=3)  # noqa: B023

    def test_what_a_rule_needs_still_works(self):
        self.assertEqual(self.chain("2 ** 64 * 2 ** 64", lambda v: f"{v} * 3", levels=5), [(Operation.ABSOLUTE, 1)])
        self.assertEqual(self.chain("[[1, 2], [3]]", lambda v: f"[{v}, {v}]", levels=5), [(Operation.ABSOLUTE, 1)])
        self.assertEqual(self.chain(str(tuple(range(100))), lambda v: f"({v}, 'x')", levels=1), [(Operation.ABSOLUTE, 1)])


class IfElseFormatTests(unittest.TestCase):
    RULES = [
        {"if": "x < 10", "then": 1},
        {"elif": "x < 20", "then": 2},
        {"else": 3},
    ]

    def evaluate(self, x, rules=None):
        r = resolver({"e": {"increment": rules or self.RULES}})
        return r.evaluate({"x": x}, "e")

    def test_first_matching_branch_wins(self):
        self.assertEqual(self.evaluate(5), [(Operation.INCREMENT, 1)])
        self.assertEqual(self.evaluate(15), [(Operation.INCREMENT, 2)])
        self.assertEqual(self.evaluate(99), [(Operation.INCREMENT, 3)])

    def test_no_match_and_no_else_means_no_change(self):
        self.assertEqual(self.evaluate(50, [{"if": "x < 10", "then": 1}]), [])

    def test_zero_and_false_are_valid_values(self):
        # original bug: `if not then_expression: raise` rejected 0
        self.assertEqual(self.evaluate(50, [{"if": "x < 10", "then": 1}, {"else": 0}]), [(Operation.INCREMENT, 0)])
        r = resolver({"e": {"absolute": 0}})
        self.assertEqual(r.evaluate({}, "e"), [(Operation.ABSOLUTE, 0)])

    def test_then_can_be_an_expression(self):
        self.assertEqual(self.evaluate(4, [{"if": "true", "then": "x * 2"}]), [(Operation.INCREMENT, 8)])

    def test_operation_variable_is_available_to_later_role_rules(self):
        r = resolver({"e": [
            {"role": "attacker", "increment": {"variable": "attacker_skill_change", "value": "x + 2"}},
            {"role": "victim", "decrement": "variables.attacker_skill_change"},
        ]})
        self.assertEqual(
            r.evaluate({"x": 4}, "e"),
            [(Operation.INCREMENT, 6), (Operation.DECREMENT, 6)],
        )

    def test_rule_variable_is_available_inside_conditions_and_later_rules(self):
        r = resolver({"e": [
            {
                "role": "attacker",
                "variables": {"skill_ratio": "victim_skill / attacker_skill"},
                "increment": {
                    "variable": "attacker_skill_change",
                    "value": [
                        {"if": "variables.skill_ratio > 1", "then": "int(variables.skill_ratio * 5)"},
                        {"else": 2},
                    ],
                },
            },
            {
                "role": "victim",
                "decrement": [
                    {"if": "config.skill_mode >= 1 and config.skill_mode <= 4", "then": "variables.attacker_skill_change"}
                ],
            },
        ]})
        self.assertEqual(
            r.evaluate({
                "victim_skill": 1400,
                "attacker_skill": 1000,
                "config": {"skill_mode": 4},
            }, "e"),
            [(Operation.INCREMENT, 7), (Operation.DECREMENT, 7)],
        )
        self.assertEqual(
            r.evaluate({
                "victim_skill": 1400,
                "attacker_skill": 1000,
                "config": {"skill_mode": 5},
            }, "e"),
            [(Operation.INCREMENT, 7)],
        )

    def test_duplicate_operation_variables_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate variable 'change'"):
            resolver({"e": [
                {"increment": {"variable": "change", "value": 1}},
                {"decrement": {"variable": "change", "value": 1}},
            ]})

        with self.assertRaisesRegex(ValueError, "Duplicate variable 'change'"):
            resolver({"e": [{
                "variables": {"change": 1},
                "increment": {"variable": "change", "value": 1},
            }]})

    def test_plain_value_and_expression_without_a_list(self):
        self.assertEqual(resolver({"e": {"increment": 5}}).evaluate({}, "e"), [(Operation.INCREMENT, 5)])
        self.assertEqual(resolver({"e": {"decrement": "x + 1"}}).evaluate({"x": 1}, "e"), [(Operation.DECREMENT, 2)])

    def test_invalid_structures_are_rejected_at_registration(self):
        bad_cases = {
            "else without if": [{"else": 1}],
            "elif without if": [{"elif": "true", "then": 1}],
            "nothing after else": [{"if": "true", "then": 1}, {"else": 2}, {"elif": "true", "then": 3}],
            "if without then": [{"if": "true"}],
            "second if": [{"if": "true", "then": 1}, {"if": "false", "then": 2}],
            "empty list": [],
            "item is not an object": [5],
            "two keywords": [{"if": "true", "else": 1, "then": 1}],
            "syntax error": [{"if": "1 +", "then": 1}],
            "null then": [{"if": "true", "then": None}],
        }
        for name, rules in bad_cases.items():
            with self.assertRaises(ValueError, msg=name):
                resolver({"e": {"increment": rules}})

    def test_dict_instead_of_list_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "conditions are a list"):
            resolver({"e": {"increment": {"if": "true", "then": 1}}})

    def test_unknown_operation_and_empty_event(self):
        with self.assertRaisesRegex(ValueError, "Unknown operation"):
            resolver({"e": {"multiply": 2}})
        with self.assertRaises(ValueError):
            resolver({"e": {"role": "attacker"}})

    def test_role_and_per_role_blocks(self):
        r = resolver({"e": [{"role": "attacker", "increment": 1}, {"role": "victim", "decrement": 2}]})
        rules = r.get_event_rules("e")
        self.assertEqual([x.role for x in rules], ["attacker", "victim"])
        self.assertEqual(r.evaluate_rule(rules[1], {}), [(Operation.DECREMENT, 2)])

    def test_notification_is_attached_to_a_stat_event_rule(self):
        r = resolver({"e": {
            "role": "attacker",
            "increment": 1,
            "notification": {"attacker": "Gained a point", "broadcast": "A point was gained"},
        }})
        self.assertEqual(
            r.get_event_rules("e")[0].notification,
            {"attacker": "Gained a point", "broadcast": "A point was gained"},
        )

    def test_invalid_stat_rule_notifications_are_rejected(self):
        for notification in (None, [], {"victim": 5}, {"attacker": "x" * 1025}):
            with self.subTest(notification=notification):
                with self.assertRaisesRegex(ValueError, "notification"):
                    resolver({"e": {"increment": 1, "notification": notification}})


if __name__ == "__main__":
    unittest.main()
