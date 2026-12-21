"""
Milestone announcements: a stat's own `notification` and the `milestone()` function.

"Alice just reached 1,000 kills!" is about a value going over a line, whichever rule moved it. A rule's
`notification` belongs to one rule of one event, and `skill` alone is changed by a dozen rules that the packs built
on css_default / source_default each redefine; so the stat itself carries the announcement
(`value_config.notification`, sent after any event that changed it) and `milestone(old, new, steps)` says which line
was crossed. Every shipped pack announces its kills (zombie kills and infections on the zombie packs) behind
MilestoneAnnounce and MilestoneKills. Points are announced as the badges they earn (#779): the player's `badge` info
carries a notification of its own, sent when an event's changes earn a higher one.
"""
import unittest
from unittest import mock

from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.event.Event import StatChange
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator
from tests.packs import ALL_PACKS, load_pack
from tests.test_defaults_import import imp, mini
from tests.test_event_reports import ReportBase
from tests.test_integration import A, B, death


class MilestoneFunctionTests(unittest.TestCase):
    def ev(self, expression, **context):
        return Evaluator.evaluate(expression, context)

    def test_the_line_crossed_upwards_and_only_then(self):
        cases = {
            "milestone(99, 100, (100, 500))": 100,       # reaching the line is crossing it
            "milestone(100, 101, (100, 500))": 0,        # the next one starts above it: said once
            "milestone(98, 99, (100, 500))": 0,
            "milestone(99, 600, (100, 500))": 500,       # several at once: the highest
            "milestone(600, 99, (100, 500))": 0,         # going down crosses nothing
            "milestone(5, 5, (5,))": 0,
        }
        for expression, expected in cases.items():
            with self.subTest(expression):
                self.assertEqual(self.ev(expression), expected)

    def test_a_number_is_every_multiple_of_it(self):
        self.assertEqual(self.ev("milestone(1999, 2003, 1000)"), 2000)
        self.assertEqual(self.ev("milestone(2000, 2999, 1000)"), 0)
        self.assertEqual(self.ev("milestone(-5, 3, 1000)"), 0)      # 0 is not a milestone
        self.assertEqual(self.ev("milestone(0, 5, 0)"), 0)          # nor is "every 0"

    def test_steps_as_a_server_owner_writes_them_in_the_config(self):
        """"100, 500" read through config. is a config formula, so a tuple; a text works as well."""
        config = {"MilestoneKills": "100, 500", "Every": "1000", "Spaces": "100 500", "Off": ""}
        for key, old, new, expected in (("MilestoneKills", 499, 500, 500), ("Every", 2999, 3000, 3000),
                                        ("Spaces", 99, 100, 100), ("Off", 0, 10 ** 6, 0)):
            with self.subTest(key):
                self.assertEqual(self.ev(f"milestone({old}, {new}, config.{key})", config=config), expected)
        self.assertEqual(self.ev("format_num(milestone(999, 1000, '1000'))"), "1,000")

    def test_what_is_not_a_number_is_no_milestone_or_an_error(self):
        self.assertEqual(self.ev("milestone(null, 3, 1)"), 0)       # a stat never stored
        self.assertEqual(self.ev("milestone('a', 'b', 1)"), 0)
        with self.assertRaises(EvaluationError):
            self.ev("milestone(1, 2, 'one, two')")                  # a config typo is logged, not silent
        self.assertIn("milestone", Evaluator.callable_names())


class StatNotificationDefinitionTests(unittest.TestCase):
    def definition(self, value_config):
        return EntityStatDefinition(0, "kills", "Kills", None, value_config)

    def test_it_is_parsed_with_this_and_broadcast(self):
        definition = self.definition({"type": "int", "initial": 0, "notification": {
            "enabled": "config.MilestoneAnnounce", "broadcast": "b", "this": {"message": "t", "enabled": "1"}}})
        resolver = definition.value_resolver
        self.assertEqual(resolver.notification, {"broadcast": "b", "this": "t"})
        self.assertEqual(resolver.notification_enabled, "config.MilestoneAnnounce")
        self.assertEqual(resolver.recipient_enabled["this"], "1")

    def test_a_role_is_refused_no_event_says_who_it_is(self):
        with self.assertRaisesRegex(ValueError, "'this' and 'broadcast', not 'attacker'"):
            self.definition({"type": "int", "initial": 0, "notification": {"attacker": "x"}})

    def test_a_derived_stat_has_no_moment_to_send_it(self):
        with self.assertRaisesRegex(ValueError, "derived stat"):
            self.definition({"type": "float", "initial": 0.0, "formula": "1", "notification": {"broadcast": "x"}})

    def test_without_one_nothing_changes(self):
        self.assertEqual(self.definition({"type": "int", "initial": 0}).value_resolver.notification, {})


class StatNotificationTests(ReportBase):
    """games/css_default.json, A (Alice) and B (Bob) online."""

    def player(self, steamid):
        return self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(steamid)

    def sent(self, event_name="player_death"):
        return [notification for notify in self.c.notified if notify["event"] == event_name
                for notification in notify["notifications"]]

    def milestones(self, event_name="player_death"):
        return [n["message"] for n in self.sent(event_name) if "just reached" in n["message"]]

    async def test_the_pack_announces_a_kill_milestone_once(self):
        await self.c.push_events(death(1, A, B))                    # Alice exists now
        self.player(A).set_stat_value("kills", 99)
        await self.c.push_events(death(2, A, B))
        self.assertEqual(self.sent(), [{"recipient": "broadcast", "target_name": "",
                                        "message": "{green}[PulseStats]{default} {lightgreen}Alice{default} just "
                                                   "reached {olive}100{default} kills!"}])
        await self.c.push_events(death(3, A, B))                    # 101: nothing more to say
        self.assertEqual(len(self.milestones()), 1)

    async def test_the_switches(self):
        await self.c.push_events(death(1, A, B))
        self.player(A).set_stat_value("kills", 249)
        await self.c.push_events(death(2, A, B))
        self.assertEqual(self.milestones(), ["{green}[PulseStats]{default} {lightgreen}Alice{default} just reached "
                                             "{olive}250{default} kills!"])
        # MilestoneAnnounce false: nothing; an empty list of lines: nothing
        self.server.config.set_override("MilestoneAnnounce", False)
        self.player(A).set_stat_value("kills", 99)
        await self.c.push_events(death(3, A, B))
        self.server.config.set_override("MilestoneAnnounce", True)
        self.server.config.set_override("MilestoneKills", "")
        self.player(A).set_stat_value("kills", 999)
        await self.c.push_events(death(4, A, B))
        self.assertEqual(len(self.milestones()), 1)

    async def test_the_points_have_no_milestone_of_their_own(self):
        """#779: skill is announced as the badges it earns (tests/test_badge_announcements.py), not at 1,500."""
        await self.c.request({"method": "push", "push": {"type": "info", "entity_type": "player", "target_name": A,
                                                         "info_key": "current_team", "value": "CT"}})
        self.player(A).set_stat_value("skill", 1499)
        reply = await self.c.push_events({"name": "cts_win", "seq": 1, "data": {"team": "CT"}})
        self.assertEqual(self.player(A).get_stat_value("skill"), 1501, reply)
        self.assertEqual(self.milestones("cts_win"), [])

    async def test_a_rule_and_a_set_entity_stat_moving_it_in_one_event_say_it_once(self):
        give = "entity_manager.set_entity_stat('player', attacker, 'frags', 'increment', 1) and 1"
        await self.register("giver", {"type": "int", "initial": 0, "events": {
            "player_death": {"role": "attacker", "increment": give}}})
        await self.register("frags", {"type": "int", "initial": 0, "events": {
            "player_death": {"role": "attacker", "increment": 1}},
            "notification": {"enabled": "milestone(variables.this_frags_old, variables.this_frags_new, 2)",
                             "this": "{variables.this_frags_old} -> {variables.this_frags_new}"}})
        await self.c.push_events(death(1, A, B))
        self.assertEqual([n["message"] for n in self.sent()], ["0 -> 2"])

    async def test_a_kill_that_crosses_no_line_computes_nothing_for_the_messages(self):
        """The computed stats and the roles are only worked out for a message that is sent."""
        await self.c.push_events(death(1, A, B))
        event = self.server.event_manager.get_event_by_name("player_death")
        participants = {"attacker": self.player(A), "victim": self.player(B)}
        changes = [StatChange(self.player(A), "kills", 1, 2), StatChange(self.player(A), "skill", 1005, 1010)]
        stat_manager = self.server.entity_manager.stat_manager
        built = []
        original = type(self.player(A)).to_context
        with mock.patch.object(type(self.player(A)), "to_context",
                               lambda entity: built.append(entity.target_name) or original(entity)), \
                mock.patch.object(stat_manager, "read_value") as computed:
            self.server.event_manager._queue_stat_notifications(event, {}, participants, changes)
        self.assertEqual(built, [])
        computed.assert_not_called()

    async def register(self, stat_key, value_config):
        reply = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": stat_key, "display_name": stat_key, "value_config": value_config}}})
        self.assertTrue(reply["success"], reply)

    async def test_two_rules_moving_the_stat_in_one_event_say_it_once(self):
        """From the first old value to the last new one, whichever rules moved it."""
        await self.register("frags", {"type": "int", "initial": 0, "events": {"player_death": [
            {"role": "attacker", "increment": 1}, {"role": "victim", "increment": 1}]},
            "notification": {"enabled": "milestone(variables.this_frags_old, variables.this_frags_new, 2)",
                             "this": "{this.current_name}: {variables.this_frags_old} -> {variables.this_frags_new}"}})
        await self.c.push_events(death(1, A, B), death(2, B, A))
        # Alice: 1 then 2 (her death); Bob: 1 then 2 - each told once, by name, the moment they reach 2
        self.assertEqual([(n["recipient"], n["target_name"], n["message"]) for n in self.sent()],
                         [("player", B, "Bob: 1 -> 2"), ("player", A, "Alice: 1 -> 2")])

    async def test_it_does_not_reach_the_plugin_as_a_report(self):
        """It goes in the event's notify frame: notify_events, and so the game plugins, do not change."""
        before = self.server.entity_manager.stat_manager.notification_events()
        await self.register("frags", {"type": "int", "initial": 0, "events": {"round_end": {"increment": 0}},
                                      "notification": {"broadcast": "x"}})
        self.assertEqual(self.server.entity_manager.stat_manager.notification_events(), before)


class StatNotificationValidationTests(unittest.TestCase):
    """tools/import_pack_to_defaults.py checks it the way it checks a rule's (CI runs it on every pack)."""

    def problems(self, notification, entity_type="player"):
        bundle = mini()
        bundle["server_config"] = {"MilestoneKills": "100, 500"}
        stat = next(s for s in bundle["stats"] if s["entity_type"] == entity_type and s["stat_key"] == "kills")
        stat["value_config"]["notification"] = notification
        return " | ".join(imp.validate_pack(bundle))

    def test_a_valid_one_is_accepted(self):
        expression = "milestone(variables.this_kills_old, variables.this_kills_new, config.MilestoneKills)"
        self.assertEqual(self.problems({"enabled": expression, "broadcast": "{this.current_name} {format_num("
                                        + expression + ")} kills {this.stats.deaths}"}), "")

    def test_its_mistakes_are_reported(self):
        cases = {
            "unknown config": ({"enabled": "config.MilestoneKils", "broadcast": "x"}, "MilestoneKils"),
            "a role": ({"broadcast": "{attacker.current_name}"}, "attacker"),
            "another entity's variables": ({"broadcast": "{variables.attacker_kills_new}"}, "attacker_kills_new"),
            "an unknown stat": ({"this": "{this.stats.nope}"}, "stat 'nope'"),
        }
        for label, (notification, expected) in cases.items():
            with self.subTest(label):
                self.assertIn(expected, self.problems(notification))
        self.assertIn("needs a player stat", self.problems({"this": "x"}, entity_type="weapon"))

    def test_a_notified_expectation_is_checked(self):
        bundle = mini()
        bundle["tests"] = {"scenarios": [{"name": "s", "players": {"A": "Alice"}, "steps": [], "expect": [
            {"notified": "reached 100 kills", "equals": 1}, {"notified": "", "equals": 0},
            {"notified": "x", "equals": 1, "stat": "kills"}, {"notified": "x"}]}]}
        problems = imp.validate_tests(bundle, {"player", "map", "weapon", "server"})
        self.assertEqual(len(problems), 3, problems)


class ShippedPacksTests(unittest.TestCase):
    """Every shipped pack announces its milestones, the packs built on another one included (they merge the stat)."""

    def test_every_pack_announces_kills_and_badges(self):
        for path in ALL_PACKS:
            pack = load_pack(path)
            stats = {s["stat_key"]: s for s in pack["stats"] if s["entity_type"] == "player"}
            infos = {i["info_key"]: i for i in pack["infos"] if i["entity_type"] == "player"}
            with self.subTest(pack=path.name):
                config = pack["server_config"]
                self.assertIs(config.get("MilestoneAnnounce"), True)
                for key in ("MilestoneAnnounce", "MilestoneKills"):
                    self.assertIn(key, pack["server_config_descriptions"])
                # #779: points are the badges' to announce, no milestone of their own
                for key in ("MilestoneSkill", "MilestonePoints"):
                    self.assertNotIn(key, config)
                self.assertFalse(stats["skill"]["value_config"].get("notification"))
                announced = [key for key in ("kills", "zombie_kills") if key in stats]
                self.assertTrue(announced, "a pack without a kills stat")
                notifications = [(key, stats[key]["value_config"].get("notification") or {}) for key in announced]
                notifications.append(("badge", infos["badge"]["value_config"].get("notification") or {}))
                for key, notification in notifications:
                    self.assertIn("config.MilestoneAnnounce", notification.get("enabled", ""), key)
                    self.assertIn("broadcast", notification, key)
