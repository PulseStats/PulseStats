"""Tests for resolvers/Evaluator.py (safe expression evaluation)."""
import unittest

from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError

CTX = {
    "event": {"headshot": True, "damage": 25, "weapon": "ak47"},
    "a": {"stats": {"kills": 12}, "target_name": "A"},
    "b": {"stats": {"kills": 3}, "target_name": "B"},
    "config": {"x": 3},
}


class EvaluatorTests(unittest.TestCase):
    def ev(self, expression):
        return Evaluator.evaluate(expression, CTX)

    def test_literals_are_returned_unchanged(self):
        # original bug: ast.parse(5) -> TypeError ("then": 1 in JSON is an int)
        self.assertEqual(self.ev(5), 5)
        self.assertEqual(self.ev(0), 0)
        self.assertIs(self.ev(False), False)

    def test_arithmetic_and_comparisons(self):
        self.assertEqual(self.ev("1 + 2 * 3"), 7)
        self.assertEqual(self.ev("10 // 3"), 3)
        self.assertTrue(self.ev("1 < 2 <= 2"))
        self.assertTrue(self.ev("a.stats.kills > b.stats.kills"))
        self.assertTrue(self.ev("a.target_name != b.target_name"))

    def test_nested_attribute_access(self):
        self.assertEqual(self.ev("a.stats.kills"), 12)

    def test_boolean_logic_and_json_constants(self):
        self.assertTrue(self.ev("event.headshot == true"))
        self.assertTrue(self.ev("a.stats.kills > 5 and not false"))
        self.assertTrue(self.ev("null is None"))

    def test_ternary_functions_and_lists(self):
        self.assertEqual(self.ev("2 if event.headshot else 1"), 2)
        self.assertEqual(self.ev("min(event.damage, config.x)"), 3)
        self.assertEqual(self.ev("floor(7 / 2)"), 3)
        self.assertTrue(self.ev("event.weapon in ('ak47', 'm4a1')"))

    def test_undefined_names_and_keys_raise_evaluation_error(self):
        for bad in ("nope + 1", "a.stats.missing", "event.damage / 0", "None > 5"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)

    def test_sandbox_escapes_are_blocked(self):
        for bad in ("__import__('os')", "().__class__", "a.__dict__", "open('x')", "[x for x in (1,2)]",
                    "lambda: 1", "event.weapon.upper()", "a.stats['kills']['x']"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)

    def test_resource_guards(self):
        for bad in ("9**9**9**9", "2**100", "'ab' * 10**9", "(10**60)**60"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)
        with self.assertRaises(EvaluationError):
            self.ev("1+" * 400 + "1")   # longer than MAX_EXPRESSION_LENGTH

    def test_check_syntax_does_not_need_a_context(self):
        Evaluator.check_syntax("attacker.stats.kills > 10")        # unknown variables are fine here
        for bad in ("1 +", "foo(1)", "a.__class__", "x if"):
            with self.assertRaises(EvaluationError, msg=bad):
                Evaluator.check_syntax(bad)


if __name__ == "__main__":
    unittest.main()
