"""
`{"for": "player in server.online_players", "do": <value>}` (#171): a rule value that goes through a list.

A loop is a value like an `if` list is: `do` is worked out once per item, with the loop variable bound to it, and
the loop gives the sum of what the turns gave (nothing at all when no turn gave anything). `server.online_players`
is the list a rule usually wants: who is on the server, each read like a role.
"""
import unittest

from pulsestats.period.PeriodManager import parse_award_config
from pulsestats.resolvers.ContextResolver import LazyView
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.resolvers.ValueResolver import MAX_LOOP_ITEMS, ValueResolver
from tests.test_event_reports import ReportBase
from tests.test_integration import A, B, C


def resolver(rule, event_name="round_end"):
    r = ValueResolver({"events": {event_name: rule}})
    r.resolve()
    return r


def players(*entries):
    """Item contexts shaped like an entity's to_context(), the way server.online_players gives them."""
    return [{"type": "player", "target_name": name, "stats": {"skill": skill}, "infos": {"team": team}}
            for name, skill, team in entries]


class LoopValueTests(unittest.TestCase):
    CONTEXT = {"event": {"winner": "ct"},
               "server": {"online_players": players((A, 1000, "ct"), (B, 900, "t"), (C, 800, "ct"))}}

    def evaluate(self, rule, context=None):
        return resolver(rule).evaluate(context or self.CONTEXT, "round_end")

    def test_the_loop_gives_the_sum_of_its_turns(self):
        rule = {"increment": {"for": "player in server.online_players", "do": [
            {"if": "player.infos.team == event.winner", "then": 1}]}}
        self.assertEqual([v for _, v in self.evaluate(rule)], [2])

    def test_a_turn_can_give_a_value_read_from_its_item(self):
        rule = {"absolute": {"for": "player in server.online_players", "do": "player.stats.skill"}}
        self.assertEqual([v for _, v in self.evaluate(rule)], [2700])

    def test_no_turn_that_gives_anything_is_no_change(self):
        """Like an `if` with no branch that applies: the stat is left alone, it is not set to 0."""
        rule = {"absolute": {"for": "player in server.online_players", "do": [
            {"if": "player.infos.team == 'spectator'", "then": 1}]}}
        self.assertEqual(self.evaluate(rule), [])
        rule["absolute"]["do"].append({"else": 0})       # ...and an `else` says what nobody counts as
        self.assertEqual([v for _, v in self.evaluate(rule)], [0])

    def test_an_empty_list_is_no_change(self):
        rule = {"increment": {"for": "player in server.online_players", "do": 1}}
        self.assertEqual(self.evaluate(rule, {"server": {"online_players": []}}), [])

    def test_a_loop_works_where_any_value_does(self):
        loop = {"for": "player in server.online_players", "do": 1}
        for rule in (
            {"increment": [{"if": "event.winner == 'ct'", "then": loop}]},                 # in a `then`
            {"variables": {"n": loop}, "increment": "variables.n"},                       # as a variable
            {"increment": {"variable": "n", "value": loop}},                              # captured by an operation
        ):
            with self.subTest(rule=rule):
                self.assertEqual([v for _, v in self.evaluate(rule)], [3])

    def test_a_literal_list_and_a_payload_value_go_through_too(self):
        rule = {"increment": {"for": "n in [1, 2, 3]", "do": "n * 2"}}
        self.assertEqual([v for _, v in self.evaluate(rule)], [12])

    def test_loops_nest(self):
        """Every pair of players on the same side (each pair counted both ways, a player with themselves too)."""
        rule = {"increment": {"for": "a in server.online_players", "do": {
            "for": "b in server.online_players", "do": [{"if": "a.infos.team == b.infos.team", "then": 1}]}}}
        self.assertEqual([v for _, v in self.evaluate(rule)], [5])    # ct: A, C -> 4 pairs; t: B -> 1

    def test_the_loop_variable_does_not_leak(self):
        context = {"server": {"online_players": players((A, 1, "ct"))}, "variables": {}}
        r = resolver({"variables": {"n": {"for": "player in server.online_players", "do": 1}},
                      "increment": "variables.n"})
        r.evaluate_rule(r.event_rules["round_end"][0], context)
        self.assertNotIn("player", context)
        self.assertNotIn("player", context["variables"])
        self.assertEqual(context["variables"], {"n": 1})
        # and after the loop, the name means nothing again
        rule = {"variables": {"n": {"for": "player in server.online_players", "do": 1}},
                "increment": "player.stats.skill"}
        with self.assertRaisesRegex(EvaluationError, "Undefined variable key: player"):
            self.evaluate(rule)

    def test_a_loop_variable_that_is_already_in_the_context_fails_on_the_event(self):
        """A role the registration could not check, because the event was not known yet."""
        rule = {"increment": {"for": "attacker in server.online_players", "do": 1}}
        with self.assertRaisesRegex(EvaluationError, "already in this rule's context"):
            self.evaluate(rule, {**self.CONTEXT, "attacker": None})

    def test_what_is_not_a_list_cannot_be_gone_through(self):
        for iterable in ("server.players", "event.winner", "event"):
            with self.subTest(iterable=iterable), self.assertRaisesRegex(EvaluationError, "needs a list"):
                self.evaluate({"increment": {"for": f"x in {iterable}", "do": 1}},
                              {**self.CONTEXT, "server": {"players": 3}})

    def test_a_list_too_long_is_refused_rather_than_cut(self):
        """Cutting it would reward some players and not the others."""
        rule = {"increment": {"for": "n in event.items", "do": 1}}
        self.assertEqual(self.evaluate(rule, {"event": {"items": list(range(MAX_LOOP_ITEMS))}})[0][1], MAX_LOOP_ITEMS)
        with self.assertRaisesRegex(EvaluationError, "at most"):
            self.evaluate(rule, {"event": {"items": list(range(MAX_LOOP_ITEMS + 1))}})

    def test_a_turn_must_give_a_number(self):
        rule = {"increment": {"for": "player in server.online_players", "do": "player.target_name"}}
        with self.assertRaisesRegex(EvaluationError, "adds up"):
            self.evaluate(rule)

    def test_a_side_effect_that_worked_counts_one(self):
        """`entity_manager.set_entity_stat` is true when it changed something: the loop counts who it reached."""
        reached = []

        def set_entity_stat(entity_type, target, stat, operation, value):
            reached.append(target["target_name"])
            return target["target_name"] != C
        context = {**self.CONTEXT, "entity_manager": {"set_entity_stat": set_entity_stat}}
        rule = {"increment": {"for": "player in server.online_players", "do": [
            {"if": "player.infos.team == event.winner",
             "then": "entity_manager.set_entity_stat('player', player, 'skill', 'increment', 2)"}]}}
        self.assertEqual([v for _, v in self.evaluate(rule, context)], [1])
        self.assertEqual(reached, [A, C])


class LoopRegistrationTests(unittest.TestCase):
    """A malformed loop is refused when the stat is registered, like every other rule mistake."""

    def refused(self, loop, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            resolver({"increment": loop})

    def test_the_shape(self):
        self.refused({"for": "p in server.online_players"}, "exactly")
        self.refused({"for": "p in server.online_players", "do": 1, "else": 0}, "exactly")
        self.refused({"do": 1}, "must be a loop")
        self.refused({"if": "true", "then": 1}, "must be a loop")
        self.refused({"for": "p in server.online_players", "do": None}, "cannot be null")
        self.refused({"for": "p in server.online_players", "do": []}, "cannot be empty")

    def test_the_header(self):
        for header in ("server.online_players", "p server.online_players", "p in ", "in server.online_players",
                       "p, q in server.online_players", 3, None):
            with self.subTest(header=header):
                self.refused({"for": header, "do": 1}, "'for' must read")

    def test_the_list_expression_and_the_body_are_checked(self):
        self.refused({"for": "p in server.online_players[", "do": 1}, "Syntax error")
        self.refused({"for": "p in server.__class__", "do": 1}, "not allowed")
        self.refused({"for": "p in server.online_players", "do": "p.stats.skill +"}, "Syntax error")
        self.refused({"for": "p in server.online_players", "do": [{"if": "p.x", "then": "nope("}]}, "Syntax error")

    def test_a_loop_variable_cannot_hide_a_name_of_the_context(self):
        for name in ("this", "event", "server", "config", "now", "variables", "stats", "infos",
                     "entity_manager", "player_manager", "true", "null", "len", "min"):
            with self.subTest(name=name):
                self.refused({"for": f"{name} in server.online_players", "do": 1}, "already a name")
        for name in ("_p", "for", "in", "None"):
            with self.subTest(name=name):
                self.refused({"for": f"{name} in server.online_players", "do": 1}, "identifier|'for' must read")

    def test_nested_loops_cannot_share_a_name_or_go_too_deep(self):
        inner = {"for": "p in server.online_players", "do": 1}
        self.refused({"for": "p in server.online_players", "do": inner}, "called 'p' as well")
        self.refused({"for": "a in server.online_players", "do": {"for": "b in server.online_players", "do": inner}},
                     "at most 2 deep")
        # a loop inside a branch counts the same
        self.refused({"for": "a in server.online_players", "do": [
            {"if": "true", "then": {"for": "b in server.online_players", "do": inner}}]}, "at most 2 deep")

    def test_what_the_rule_tells_the_engine(self):
        rule = resolver({"variables": {"n": {"for": "p in server.online_players", "do": [
            {"if": "p.infos.team == 'ct'", "then": 1}]}}, "increment": "variables.n"}).event_rules["round_end"][0]
        self.assertTrue(rule.reads_online_players)
        self.assertEqual(rule.loop_variables(), {"p"})
        plain = resolver({"increment": 1}).event_rules["round_end"][0]
        self.assertFalse(plain.reads_online_players)
        self.assertEqual(plain.loop_variables(), set())

    def test_an_award_cannot_loop(self):
        """It reads the period counters of one entity: there is nothing to go through."""
        with self.assertRaisesRegex(ValueError, "cannot loop"):
            parse_award_config({"value": {"for": "k in [1]", "do": "kills"}})


class LazyViewTests(unittest.TestCase):
    def test_it_is_built_once_and_only_when_read(self):
        built = []

        def build():
            built.append(1)
            return {"target_name": A, "stats": {"skill": 5}}
        view = LazyView(build)
        self.assertEqual(built, [])
        self.assertEqual(view["target_name"], A)
        self.assertIn("stats", view)
        self.assertEqual(dict(view), {"target_name": A, "stats": {"skill": 5}})
        self.assertEqual(built, [1])


class OnlinePlayersTests(ReportBase):
    """The engine: `server.online_players` in a real rule of a real event."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ns = self.server.namespaces["entity_manager"]
        team_type = self.server.entity_manager.get_entity_type(code="team")
        for team in ("ct", "t"):
            await self.server.entity_manager.get_or_create_entity(team_type, team, create=True)
        self.ns["set_entity_info"]("player", A, "current_team", "absolute", "ct")
        self.ns["set_entity_info"]("player", B, "current_team", "absolute", "t")

    async def register(self, entity_type, stat_key, events):
        return await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": entity_type, "stat_key": stat_key, "display_name": stat_key,
            "value_config": {"type": "int", "initial": 0, "events": events}}}})

    @staticmethod
    def round_end(seq, winner="ct"):
        return {"name": "round_end", "seq": seq, "data": {"winner": winner, "team": winner}}

    def test_the_server_context_has_who_is_online(self):
        context = self.server.to_context()
        self.assertEqual(context["players"], 2)                          # still the number packs compare
        online = context["online_players"]
        self.assertEqual([p["target_name"] for p in online], [A, B])
        self.assertEqual(online[0]["infos"]["current_team"]["target_name"], "ct")
        self.assertEqual(online[1]["stats"]["skill"], self.stat("player", B, "skill"))
        self.assertTrue(all(isinstance(p, LazyView) for p in online))

    async def test_round_end_rewards_the_winning_teams_online_players(self):
        """What the issue asks for: a round_end that gives the winners' online players skill, from a server stat."""
        before = {p: self.stat("player", p, "skill") for p in (A, B)}
        reply = await self.register("server", "rewarded_winners", {"round_end": {
            "increment": {"for": "player in server.online_players", "do": [
                {"if": "player.infos.current_team.target_name == event.winner",
                 "then": "entity_manager.set_entity_stat('player', player, 'skill', 'increment', 2)"}]}}})
        self.assertTrue(reply["success"], reply)
        await self.c.push_events(self.round_end(1, "ct"))
        self.assertEqual(self.stat("player", A, "skill"), before[A] + 2)
        self.assertEqual(self.stat("player", B, "skill"), before[B])
        self.assertEqual(self.stat("server", self.server.short_name, "rewarded_winners"), 1)
        await self.c.push_events(self.round_end(2, "t"))
        self.assertEqual(self.stat("player", B, "skill"), before[B] + 2)
        self.assertEqual(self.stat("server", self.server.short_name, "rewarded_winners"), 2)

    async def test_a_player_who_connects_later_is_in_the_next_loop(self):
        await self.register("server", "seen", {"round_end": {
            "absolute": {"for": "player in server.online_players", "do": 1}}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual(self.stat("server", self.server.short_name, "seen"), 2)
        await self.c.connect_player(C, "Carol", userid=13)
        await self.c.push_events(self.round_end(2))
        self.assertEqual(self.stat("server", self.server.short_name, "seen"), 3)

    async def test_a_loop_reads_the_values_from_before_the_event(self):
        """
        One rule gives every player 5 through the manager, another adds their skill up: the sum is the one
        from before the event, as for every other value a rule reads, whichever rule runs first.
        """
        before = self.stat("player", A, "skill") + self.stat("player", B, "skill")
        self.assertTrue((await self.register("server", "a_giver", {"round_end": {
            "increment": {"for": "player in server.online_players",
                          "do": "entity_manager.set_entity_stat('player', player.target_name, 'skill', 'increment', 5)"}}}))["success"])
        self.assertTrue((await self.register("server", "z_total", {"round_end": {
            "absolute": {"for": "player in server.online_players", "do": "player.stats.skill"}}}))["success"])
        await self.c.push_events(self.round_end(1))
        self.assertEqual(self.stat("server", self.server.short_name, "z_total"), before)
        self.assertEqual(self.stat("player", A, "skill") + self.stat("player", B, "skill"), before + 10)

    async def test_a_loop_variable_named_like_a_role_is_refused_at_registration(self):
        reply = await self.register("player", "bad", {"player_death": {"role": "attacker", "increment": {
            "for": "victim in server.online_players", "do": 1}}})
        self.assertFalse(reply["success"])
        self.assertIn("hide the role 'victim'", str(reply))

    async def test_an_event_whose_role_would_hide_a_loop_variable_is_refused(self):
        self.assertTrue((await self.register("server", "counted", {"custom_round": {
            "increment": {"for": "who in server.online_players", "do": 1}}}))["success"])
        reply = await self.c.request({"method": "register", "register": {"type": "event", "event": {
            "event_name": "custom_round", "event_displayname": "Custom", "roles": {"who": "player"}}}})
        self.assertFalse(reply["success"])
        self.assertIn("would hide the loop variable", str(reply))

    async def test_a_manager_function_takes_an_entity_context_or_its_name(self):
        self.assertTrue(self.ns["set_entity_stat"]("player", {"type": "player", "target_name": A}, "skill", "absolute", 7))
        self.assertEqual(self.stat("player", A, "skill"), 7)
        with self.assertRaisesRegex(ValueError, "a 'team' was given"):
            self.ns["set_entity_stat"]("player", {"type": "team", "target_name": "ct"}, "skill", "absolute", 7)


if __name__ == "__main__":
    unittest.main()
