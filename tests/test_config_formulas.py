"""A config value that is an expression is worked out in the context of the rule that reads it (#294)."""
import unittest

from pulsestats.resolvers.Evaluator import (
    _CONFIG_BUDGET, MAX_CONFIG_DEPTH, MAX_CONFIG_FORMULAS, Evaluator, EvaluationError, check_config_branches,
    config_formula_names, config_value_names, ternary_to_branches,
)
from pulsestats.resolvers.ValueResolver import ValueResolver
from pulsestats.server.ServerConfig import ServerConfig


def context(**config):
    return {
        "server": {"current_map": {"infos": {"level": 2}}, "players": 10},
        "event": {"headshot": True},
        "config": config,
    }


class ConfigFormulaTests(unittest.TestCase):
    def test_the_example_of_the_issue(self):
        ctx = context(skill_config_for_boss="10 if server.current_map.infos.level > 1 else 5")
        self.assertEqual(Evaluator.evaluate("config.skill_config_for_boss", ctx), 10)
        ctx["server"]["current_map"]["infos"]["level"] = 1
        self.assertEqual(Evaluator.evaluate("config.skill_config_for_boss", ctx), 5)

    def test_it_is_a_value_like_any_other(self):
        ctx = context(points="2 if event.headshot else 1", section={"bonus": "server.players // 5"})
        self.assertEqual(Evaluator.evaluate("config.points * 3", ctx), 6)
        self.assertEqual(Evaluator.evaluate("config['points'] + config.section.bonus", ctx), 4)
        self.assertEqual(Evaluator.evaluate("config.section['bonus']", ctx), 2)

    def test_the_answer_kept_on_a_node_is_right_on_every_evaluation(self):
        """Which reads are config reads is worked out once per parsed node (the GunGame report, 28/11)."""
        ctx = context(points="2 if event.headshot else 1")
        ctx["event"]["label"] = "2 if event.headshot else 1"        # the same text, outside the config
        for _ in range(3):
            self.assertEqual(Evaluator.evaluate("config.points", ctx), 2)
            self.assertEqual(Evaluator.evaluate("event.label", ctx), "2 if event.headshot else 1")
            self.assertEqual(Evaluator.evaluate("config['points'] + 1", ctx), 3)

    def test_a_formula_may_read_another_one(self):
        ctx = context(a="config.b * 2", b="config.c + 1", c="server.players")
        self.assertEqual(Evaluator.evaluate("config.a", ctx), 22)

    def test_a_formula_that_reads_itself_is_an_error_not_a_hang(self):
        ctx = context(a="config.b + 1", b="config.a + 1")
        with self.assertRaisesRegex(EvaluationError, "config.a reads itself: config.a -> config.b -> config.a"):
            Evaluator.evaluate("config.a", ctx)

    def test_formulas_nest_only_so_deep(self):
        chain = {f"k{i}": f"config.k{i + 1} + 1" for i in range(MAX_CONFIG_DEPTH + 1)}
        chain[f"k{MAX_CONFIG_DEPTH + 1}"] = 0
        with self.assertRaisesRegex(EvaluationError, "at most"):
            Evaluator.evaluate("config.k0", context(**chain))
        short = {f"k{i}": f"config.k{i + 1} + 1" for i in range(MAX_CONFIG_DEPTH)}
        short[f"k{MAX_CONFIG_DEPTH}"] = 0
        self.assertEqual(Evaluator.evaluate("config.k0", context(**short)), MAX_CONFIG_DEPTH)

    def test_formulas_that_fan_out_are_cut_short(self):
        # used to run: each level read the next one 10 times, 1,110 evaluations for one read here, and 56 ** 8 with
        # the longest expressions - the event loop never got it back
        fan = {f"k{i}": " + ".join([f"config.k{i + 1}"] * 10) for i in range(3)}
        fan["k3"] = 1
        with self.assertRaisesRegex(EvaluationError, f"at most {MAX_CONFIG_FORMULAS} config formulas"):
            Evaluator.evaluate("config.k0", context(**fan))
        self.assertIsNone(_CONFIG_BUDGET.get())                           # the budget ends with its evaluation
        # the budget is per evaluation: what fits in it works, as often as it is evaluated
        small = {"k0": "config.k1 + config.k1", "k1": "config.k2 * 2", "k2": "server.players"}
        for _ in range(MAX_CONFIG_FORMULAS):
            self.assertEqual(Evaluator.evaluate("config.k0 + config.k0", context(**small)), 80)

    def test_text_stays_text(self):
        ctx = context(ChatTag="{green}[PulseStats]{default}", MainPlayerStat="skill", title="Top-Killer",
                      greeting="Welcome to the server!", number="5", empty="", quoted="'x'")
        for key, value in ctx["config"].items():
            self.assertEqual(Evaluator.evaluate(f"config.{key}", ctx), value, key)
        # and a notification still shows the tag as it is written
        self.assertEqual(Evaluator.evaluate("concat(config.ChatTag, ' hi')", ctx), "{green}[PulseStats]{default} hi")

    def test_a_string_outside_config_is_never_evaluated(self):
        ctx = {**context(), "event": {"text": "server.players + 1"}, "variables": {"v": "1 + 1"}}
        self.assertEqual(Evaluator.evaluate("event.text", ctx), "server.players + 1")
        self.assertEqual(Evaluator.evaluate("variables.v", ctx), "1 + 1")

    def test_a_failing_formula_names_its_key(self):
        ctx = context(bad="server.missing + 1")
        with self.assertRaisesRegex(EvaluationError, r"config\.bad \('server.missing \+ 1'\)"):
            Evaluator.evaluate("config.bad", ctx)

    def test_a_formula_cannot_reach_what_its_context_cannot(self):
        # a formula's context (stats / infos / this / config) has no entity_manager: the call is refused there,
        # as it is for any expression read outside an event rule
        ctx = {"config": {"side": "1 if entity_manager.entity_exists('player', 'x') else 0"}, "stats": {}}
        self.assertEqual(Evaluator.evaluate("config.side", ctx), ctx["config"]["side"])
        with self.assertRaises(EvaluationError):
            Evaluator.evaluate("config.side", {**ctx, "entity_manager": {}})

    def test_what_counts_as_a_formula(self):
        self.assertEqual(config_formula_names("10 if server.current_map.infos.level > 1 else 5"), {"server"})
        self.assertEqual(config_formula_names("max(this.stats.kills, 3)"), {"this"})
        self.assertEqual(config_formula_names("1 + 2"), frozenset())
        for text in ("skill", "5", "'x'", "{green}[Tag]{default}", "hello world", "", "__import__('os')"):
            self.assertIsNone(config_formula_names(text), text)


class ConfigFormulaInRulesTests(unittest.TestCase):
    def test_an_increment_reads_a_config_formula(self):
        resolver = ValueResolver({"events": {"boss_killed": {"increment": "config.skill_config_for_boss"}}})
        resolver.resolve()
        config = ServerConfig()
        config.set_game_default("skill_config_for_boss", "10 if server.current_map.infos.level > 1 else 5")
        ctx = {**context(), "config": config.to_context()}
        self.assertEqual([value for _, value in resolver.evaluate(ctx, "boss_killed")], [10])
        # a server's own override is a plain number again
        config.set_override("skill_config_for_boss", 7)
        ctx["config"] = config.to_context()
        self.assertEqual([value for _, value in resolver.evaluate(ctx, "boss_killed")], [7])


if __name__ == "__main__":
    unittest.main()


class ConfigBranchesTests(unittest.TestCase):
    """A config formula written as if / elif / else branches, like a rule's `increment`."""

    BRANCHES = [
        {"if": "event.headshot", "then": "config.base * 2", "label": "Headshot"},
        {"elif": "server.players > 5", "then": 3},
        {"else": "config.base"},
    ]

    def test_the_first_true_branch_gives_the_value(self):
        ctx = context(points=self.BRANCHES, base=4)
        self.assertEqual(Evaluator.evaluate("config.points", ctx), 8)
        ctx["event"]["headshot"] = False
        self.assertEqual(Evaluator.evaluate("config.points + 0", ctx), 3)
        ctx["server"]["players"] = 2
        self.assertEqual(Evaluator.evaluate("config['points']", ctx), 4)

    def test_another_list_stays_a_list(self):
        ctx = context(maps=["de_dust2", "cs_office"], rows=[{"a": 1}])
        self.assertEqual(Evaluator.evaluate("config.maps", ctx), ["de_dust2", "cs_office"])
        self.assertEqual(Evaluator.evaluate("config.rows", ctx), [{"a": 1}])

    def test_no_branch_applies_is_an_error_naming_the_key(self):
        ctx = context(points=[{"if": "event.headshot", "then": 1}])
        ctx["event"]["headshot"] = False
        with self.assertRaisesRegex(EvaluationError, "config.points: no branch applies"):
            Evaluator.evaluate("config.points", ctx)

    def test_a_failing_branch_names_its_key_and_its_condition(self):
        ctx = context(points=[{"if": "server.missing > 1", "then": 1}, {"else": 0}])
        with self.assertRaisesRegex(EvaluationError, r"config.points \(the branch 'server.missing > 1'\)"):
            Evaluator.evaluate("config.points", ctx)

    def test_branches_that_read_themselves_are_an_error(self):
        ctx = context(a=[{"if": "True", "then": "config.a + 1"}, {"else": 0}])
        with self.assertRaisesRegex(EvaluationError, "reads itself"):
            Evaluator.evaluate("config.a", ctx)

    def test_what_makes_branches_right(self):
        check_config_branches(self.BRANCHES)
        for bad, why in (
            ([], "a list"),
            ([{"if": "event.headshot", "then": 1}], "the last branch is an else"),
            ([{"elif": "event.headshot", "then": 1}, {"else": 0}], "the first branch is an if"),
            ([{"if": "a", "then": 1}, {"if": "b", "then": 2}, {"else": 0}], "only the first"),
            ([{"if": "a"}, {"else": 0}], "no 'then'"),
            ([{"else": 0}, {"if": "a", "then": 1}], "the else is the last"),
            ([{"if": "a +", "then": 1}, {"else": 0}], "branch 1"),
            ([{"if": "a", "then": 1, "colour": "red"}, {"else": 0}], "unknown key"),
            ([{"if": "a", "then": ""}, {"else": 0}], "a number"),
        ):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                check_config_branches(bad)

    def test_a_one_line_conditional_is_the_branches_it_is(self):
        text = "12 if event.headshot else (-2 if server.players > 5 else config.base)"
        branches = ternary_to_branches(text)
        self.assertEqual(branches, [{"if": "event.headshot", "then": 12}, {"elif": "server.players > 5", "then": -2},
                                    {"else": "config.base"}])
        for headshot, players in ((True, 10), (False, 10), (False, 2)):
            ctx = context(text=text, branches=branches, base=4)
            ctx["event"]["headshot"], ctx["server"]["players"] = headshot, players
            self.assertEqual(Evaluator.evaluate("config.branches", ctx), Evaluator.evaluate("config.text", ctx))
        # only the top level: a conditional inside a call stays where it is
        self.assertEqual(ternary_to_branches("max(0, 2 if event.headshot else 1) if event.weapon else 0"),
                         [{"if": "event.weapon", "then": "max(0, 2 if event.headshot else 1)"}, {"else": 0}])
        for not_one in ("max(0, 2 if event.headshot else 1)", "event.x + 1", "skill", 5, ["a"], "1 if"):
            self.assertIsNone(ternary_to_branches(not_one), not_one)

    def test_the_names_branches_read(self):
        self.assertEqual(config_value_names(self.BRANCHES), {"event", "config", "server"})
        self.assertEqual(config_value_names("2 if event.headshot else 1"), {"event"})
        self.assertIsNone(config_value_names(["de_dust2"]))
        self.assertIsNone(config_value_names(5))
