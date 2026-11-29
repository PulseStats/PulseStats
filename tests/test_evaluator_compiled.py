"""
An expression is compiled once into closures (Evaluator._eval_node): the answers and the errors must be the ones
the node-by-node walk gave, the second time as the first.
"""
import unittest

from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError


CONTEXT = {"event": {"weapon": "usp", "headshot": True, "list": [1, 2, 3]},
           "attacker": {"target_name": "A", "stats": {"kills": 4}},
           "victim": {"target_name": "B"},
           "config": {"bonus": "2 if event.headshot else 1", "word": "skill", "n": 3}}


class CompiledTests(unittest.TestCase):
    def twice(self, expression, context=CONTEXT):
        first = Evaluator.evaluate(expression, context)
        self.assertEqual(Evaluator.evaluate(expression, context), first, expression)
        return first

    def test_the_answers(self):
        for expression, expected in (
            ("attacker.target_name != victim.target_name and weapon.target_name == 'usp'"
             .replace("weapon.target_name", "event.weapon"), True),
            ("event.headshot and attacker.stats.kills > 3", True),
            ("1 < attacker.stats.kills <= 4", True),
            ("1 < attacker.stats.kills < 4", False),
            ("config.bonus * config.n", 6),
            ("config['word']", "skill"),
            ("event.list[1] + -1", 1),
            ("max(1, attacker.stats.kills) if event.weapon in ('usp', 'glock') else 0", 4),
            ("not event.headshot or 0", 0),
            ("[event.weapon, true]", ["usp", True]),
        ):
            self.assertEqual(self.twice(expression), expected, expression)

    def test_the_errors_are_the_same_and_only_when_reached(self):
        for expression, message in (
            ("nobody.name", "Undefined variable key: nobody"),
            ("attacker.nothing", "Key 'nothing' not found"),
            ("attacker.target_name.x", "Cannot read '.x' of a str"),
            ("event.list['a']", "Unsupported subscript"),
            ("open('x')", "Only these functions can be called"),
            ("2 ** 100000", "Exponent is too large"),
        ):
            for _ in range(2):
                with self.assertRaises(EvaluationError, msg=expression) as caught:
                    Evaluator.evaluate(expression, CONTEXT)
                self.assertIn(message, str(caught.exception), expression)
        # a branch that is never taken never fails
        self.assertEqual(Evaluator.evaluate("1 if true else nobody.name", CONTEXT), 1)

    def test_a_context_that_is_not_a_dict_still_reads(self):
        from types import MappingProxyType
        context = {"event": MappingProxyType({"weapon": "usp"})}
        self.assertEqual(self.twice("event.weapon", context), "usp")
