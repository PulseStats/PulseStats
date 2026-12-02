"""Tests for resolvers/Evaluator.py (safe expression evaluation)."""
import unittest
from unittest import mock

from pulsestats.resolvers.Evaluator import (
    MAX_EXPRESSION_DEPTH, MAX_EXPRESSION_LENGTH, MAX_POW_EXPONENT, MAX_ROUND_DIGITS, MAX_SEQUENCE_LENGTH, Evaluator,
    EvaluationError,
)
from pulsestats.resolvers.ValueResolver import ValueResolver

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
        for bad in ("nope + 1", "a.stats.missing", "event.damage + 'x'", "None > 5"):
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


class SemanticsTests(unittest.TestCase):
    """What a rule can rely on, beyond the basics above."""

    def ev(self, expression, context=CTX):
        return Evaluator.evaluate(expression, context)

    def test_and_or_return_the_deciding_value_and_stop_there(self):
        self.assertEqual(self.ev("0 or 5"), 5)
        self.assertEqual(self.ev("3 and 4"), 4)
        self.assertEqual(self.ev("0 and 4"), 0)
        self.assertEqual(self.ev("'' or 0"), 0)           # no true value: the last one
        # once the result is known the rest is not evaluated, so an unknown name there is no error
        self.assertIs(self.ev("false and nope"), False)
        self.assertIs(self.ev("true or nope"), True)

    def test_a_ternary_evaluates_only_the_chosen_branch(self):
        self.assertEqual(self.ev("1 if true else nope"), 1)
        self.assertEqual(self.ev("nope if false else 2"), 2)

    def test_a_chained_comparison_stops_at_the_first_false(self):
        self.assertIs(self.ev("1 < 5 < 3"), False)
        self.assertIs(self.ev("3 < 2 < nope"), False)

    def test_membership_in_mappings_lists_and_strings(self):
        self.assertTrue(self.ev("'kills' in a.stats"))
        self.assertTrue(self.ev("'deaths' not in a.stats"))
        self.assertTrue(self.ev("3 in [1, 2, 3]"))
        self.assertTrue(self.ev("'k4' in event.weapon"))
        self.assertTrue(self.ev("a.stats is not None"))

    def test_subscripts(self):
        ctx = {"event": {"weapons": ["ak47", "deagle"], "name": "abc"}, "config": {"x.y": 2}}
        self.assertEqual(self.ev("event.weapons[0]", ctx), "ak47")
        self.assertEqual(self.ev("event.weapons[-1]", ctx), "deagle")
        self.assertEqual(self.ev("event.name[1]", ctx), "b")
        self.assertEqual(self.ev("config['x.y']", ctx), 2)            # a key that is not an identifier
        self.assertEqual(self.ev("(1, 2, 3)[1]", ctx), 2)
        for bad in ("event.weapons[5]", "event.weapons[true]", "event.weapons['0']", "config['nope']", "event.name[0:2]", "(5)[0]"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad, ctx)

    def test_python_attributes_are_never_read(self):
        # only mapping keys are attributes: not int.real, str.upper, dict.keys...
        for bad in ("event.damage.real", "event.weapon.upper", "a.stats.keys", "a.target_name.__len__"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)

    def test_functions(self):
        self.assertEqual(self.ev("max(1, 7, 3)"), 7)
        self.assertEqual(self.ev("min([4, 2])"), 2)
        self.assertEqual(self.ev("abs(-3)"), 3)
        self.assertEqual(self.ev("int('12')"), 12)
        self.assertEqual(self.ev("float(1)"), 1.0)
        self.assertEqual(self.ev("str(5)"), "5")
        self.assertIs(self.ev("bool(0)"), False)
        self.assertEqual(self.ev("len(event.weapon)"), 4)
        self.assertEqual(self.ev("round(2.567, 2)"), 2.57)
        self.assertEqual(self.ev("round(2.5)"), 2)                    # half to even, like python
        self.assertEqual(self.ev("ceil(7 / 2)"), 4)
        self.assertEqual(self.ev("floor(-0.5)"), -1)

    def test_a_failing_function_is_an_evaluation_error(self):
        for bad in ("int('abc')", "len(5)", "max([])", "min()", "float('x')", "floor('a')"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)

    def test_arithmetic(self):
        self.assertEqual(self.ev("-7 // 2"), -4)
        self.assertEqual(self.ev("-7 % 3"), 2)
        self.assertEqual(self.ev("2 ** -1"), 0.5)
        self.assertEqual(self.ev("6 & 3"), 2)
        self.assertEqual(self.ev("6 | 3"), 7)
        self.assertEqual(self.ev("+event.damage"), 25)
        self.assertEqual(self.ev("'a' + 'b'"), "ab")
        self.assertEqual(self.ev("[1] + [2]"), [1, 2])
        for bad in ("0 ** -1", "'a' + 1", "-'a'", "(10.0 ** 60) ** 60"):
            with self.assertRaises(EvaluationError, msg=bad):
                self.ev(bad)

    def test_a_zero_divisor_is_zero_rather_than_an_error(self):
        """A ratio of a player who has not played yet, see Evaluator._divide()."""
        for expression in ("1 / 0", "1.0 / 0", "1 // 0", "1 % 0", "0 / 0", "a.stats.kills / 0"):
            self.assertEqual(self.ev(expression), 0, msg=expression)
        self.assertIsInstance(self.ev("1.0 / 0"), float)
        self.assertIsInstance(self.ev("1 // 0"), int)
        # a divisor that is not zero still divides, and the guard does not swallow a bad operand
        self.assertEqual(self.ev("7 // 2"), 3)
        with self.assertRaises(EvaluationError):
            self.ev("'a' / 0")

    def test_evaluate_condition_is_the_truth_of_the_value(self):
        self.assertIs(Evaluator.evaluate_condition("event.damage > 20", CTX), True)
        self.assertIs(Evaluator.evaluate_condition("''"), False)
        self.assertIs(Evaluator.evaluate_condition(0), False)
        self.assertIs(Evaluator.evaluate_condition("[0]"), True)

    def test_only_strings_and_numbers_are_expressions(self):
        for bad in (None, [1], {"a": 1}):
            with self.assertRaises(EvaluationError, msg=repr(bad)):
                Evaluator.evaluate(bad)
            with self.assertRaises(EvaluationError, msg=repr(bad)):
                Evaluator.check_syntax(bad)
        Evaluator.check_syntax(5)
        Evaluator.check_syntax(True)


class RefusedSyntaxTests(unittest.TestCase):
    # outside the language: refused when the stat is registered (check_syntax) and when it is evaluated
    REFUSED = (
        "6 ^ 3", "1 << 3", "8 >> 1", "~1", "1 @ 2",                                   # operators
        "{'a': 1}", "{1}", "f'{event.damage}'", "(x := 1)", "...", "b'x'", "1j",      # literals and syntax
        "min(*[1, 2])", "min(1, key=abs)", "event.weapon.upper()", "(lambda: 1)()",   # calls
        "_x", "a._b", "[x for x in [1]]", "event.weapon[0:2]",
    )

    def test_check_syntax_refuses_them(self):
        for bad in self.REFUSED:
            with self.assertRaises(EvaluationError, msg=bad):
                Evaluator.check_syntax(bad)

    def test_evaluate_refuses_them_too(self):
        context = {**CTX, "x": 1, "_x": 1, "a": {"_b": 1}}
        for bad in self.REFUSED:
            with self.assertRaises(EvaluationError, msg=bad):
                Evaluator.evaluate(bad, context)


class SizeGuardTests(unittest.TestCase):
    def ev(self, expression):
        return Evaluator.evaluate(expression, CTX)

    def refused(self, *expressions):
        for expression in expressions:
            with self.assertRaises(EvaluationError, msg=expression):
                self.ev(expression)

    def test_the_longest_expression(self):
        self.assertEqual(self.ev("1" + " " * (MAX_EXPRESSION_LENGTH - 1)), 1)
        self.refused("1" + " " * MAX_EXPRESSION_LENGTH)

    def test_powers(self):
        self.assertEqual(self.ev(f"2 ** {MAX_POW_EXPONENT}"), 2 ** MAX_POW_EXPONENT)
        self.assertEqual(self.ev("(2 ** 63) ** 64").bit_length(), 4033)      # 64 bits * 64 = MAX_INT_BITS: allowed
        self.refused(f"2 ** {MAX_POW_EXPONENT + 1}", f"2 ** -{MAX_POW_EXPONENT + 1}", "2.0 ** 64.5", "(2 ** 64) ** 64")

    def test_sequence_products(self):
        self.assertEqual(len(self.ev(f"'a' * {MAX_SEQUENCE_LENGTH}")), MAX_SEQUENCE_LENGTH)
        self.assertEqual(len(self.ev(f"[0] * {MAX_SEQUENCE_LENGTH}")), MAX_SEQUENCE_LENGTH)
        self.assertEqual(self.ev("'ab' * -5"), "")
        self.refused(f"'a' * {MAX_SEQUENCE_LENGTH + 1}", f"{MAX_SEQUENCE_LENGTH + 1} * 'a'", f"(1, 2) * {MAX_SEQUENCE_LENGTH}")

    def test_a_product_counts_what_the_items_hold(self):
        # used to pass: the guard counted len() only, 1 * 10000, and str() of the result is 300 MB
        # (sizes that stay small if the guard breaks: the test must fail, not fill the memory)
        self.refused("[[0] * 10000] * 10000", "[[0] * 10000] * 2", "('a' * 10000,) * 2", "[''] * 10001", "[[]] * 10001")
        self.assertEqual(len(self.ev("[[0] * 100] * 100")), 100)                       # 100 * 100 = MAX_SEQUENCE_LENGTH
        self.assertEqual(len(self.ev("['ab'] * 5000")), 5000)
        self.refused("['ab'] * 5001")

    def test_percent_is_the_modulo_of_numbers_only(self):
        # used to pass: '%0*d' % (10**9, 1) builds a 1 GB string
        self.refused("'%0*d' % (1000000, 1)", "'%d' % 5", "'%s' % event.weapon")
        self.assertEqual(self.ev("7 % 3"), 1)
        self.assertEqual(self.ev("7.5 % 2"), 1.5)

    def test_round_digits_are_limited(self):
        # used to pass: round(1, -10**9) computes 10 ** 10**9 first (10**5 here, quick even without the guard)
        self.refused(f"round(1, -{MAX_ROUND_DIGITS + 1})", "round(1, -10**5)", f"round(1.5, {MAX_ROUND_DIGITS + 1})")
        self.assertEqual(self.ev(f"round(123, -{MAX_ROUND_DIGITS})"), 0)
        self.assertEqual(self.ev("round(1234, -2)"), 1200)
        self.assertEqual(self.ev("round(2.675, 1)"), 2.7)

    def test_replace_is_size_limited_before_it_builds(self):
        # used to pass: an empty target goes between every character, so each level multiplied the length by 11 and
        # eight of them asked for gigabytes (three here: 14,640 characters, small even if the guard breaks)
        nested = "replace(replace(replace('aaaaaaaaaa', '', 'aaaaaaaaaa'), '', 'aaaaaaaaaa'), '', 'aaaaaaaaaa')"
        self.refused(nested, "replace('a' * 100, '', 'b' * 100)", "replace('a' * 10000, 'a', 'aa')")
        self.assertEqual(self.ev("replace('ab', '', '-')"), "-a-b-")                # an empty target is still Python's
        self.assertEqual(self.ev("replace('ak47', 'ak', 'AK')"), "AK47")
        self.assertEqual(len(self.ev("replace('a' * 5000, 'a', 'bb')")), MAX_SEQUENCE_LENGTH)
        self.assertEqual(len(self.ev("replace('a' * 10000, 'a', '')")), 0)
        self.assertEqual(self.ev("replace(null, 'a', 'b')"), "")

    def test_text_built_with_plus_and_the_functions_is_size_limited(self):
        self.refused(
            f"'a' * {MAX_SEQUENCE_LENGTH} + 'b'", "[0] * 10000 + [1]", "concat('a' * 6000, 'a' * 6000)",
            "str([0] * 5000)", "to_upper(concat('a' * 6000, 'b' * 6000))",
        )
        self.assertEqual(len(self.ev("'a' * 5000 + 'b' * 5000")), MAX_SEQUENCE_LENGTH)
        self.assertEqual(len(self.ev("concat('a' * 5000, 'b' * 5000)")), MAX_SEQUENCE_LENGTH)
        self.assertEqual(self.ev("concat(event.weapon, ' ', str(event.damage)) + '!'"), "ak47 25!")
        self.assertEqual(self.ev("1 + 2"), 3)


class DepthAndFailureTests(unittest.TestCase):
    def test_check_syntax_refuses_an_expression_nested_too_deep(self):
        # used to pass: '-' * 450 + 'event.x' registered, then every evaluation ran out of stack
        with self.assertRaisesRegex(EvaluationError, "nested more than"):
            Evaluator.check_syntax("-" * 450 + "event.x")
        with self.assertRaisesRegex(ValueError, "nested more than"):        # refused when the stat registers
            ValueResolver({"events": {"player_death": {"increment": "-" * 450 + "event.x"}}}).resolve()
        Evaluator.check_syntax("-" * (MAX_EXPRESSION_DEPTH // 2) + "event.x")
        Evaluator.check_syntax("+".join(["config.x"] * 56))                  # as long as a sum gets
        self.assertEqual(Evaluator.evaluate("-" * (MAX_EXPRESSION_DEPTH - 3) + "1", {}), -1)

    def test_running_out_of_stack_or_memory_is_an_evaluation_error(self):
        # evaluate() does not run check_syntax: a RecursionError there went past every caller (they catch
        # EvaluationError / ValueError) and aborted the push batch the event was in
        with self.assertRaises(EvaluationError):
            Evaluator.evaluate("-" * 500 + "1", {})

        def out_of_memory(*_args):
            raise MemoryError
        with mock.patch.dict(Evaluator.FUNCTIONS, {"len": out_of_memory}):
            with self.assertRaisesRegex(EvaluationError, "MemoryError"):
                Evaluator.evaluate("len('x')", {})


if __name__ == "__main__":
    unittest.main()
