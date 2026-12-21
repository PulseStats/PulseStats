"""
Every pack in games/ runs its own tests (#146).

A pack's `tests.scenarios` says what its rules do with a game: players connect, events are pushed, and the stats and
infos end where the scenario expects them. This file runs every scenario of every pack, each on a fresh daemon
running that pack (tests/packs.py), so a pack added to games/ brings its tests with it instead of somebody writing a
test class that names it. The format is in docs/guides/game-packs.md ("A pack's own tests") and is checked by validate_pack.
"""
from __future__ import annotations

import re
import unittest
from typing import Any

from pulsestats.resolvers.ValueResolver import is_color_token
from tests.packs import ALL_PACKS, load_pack, pack_tests, start_pack_server
from tests.test_integration import FakeGameServer

# what an alias in a scenario stands for: player N is SteamID64 7656119800000000N
STEAM_BASE = 76561198000000000

COMPARISONS = {
    "equals": lambda value, expected: value == expected,
    "at_least": lambda value, expected: value >= expected,
    "at_most": lambda value, expected: value <= expected,
    "greater_than": lambda value, expected: value > expected,
    "less_than": lambda value, expected: value < expected,
}


def aliases(scenario: dict[str, Any]) -> dict[str, str]:
    """`{"A": "Alice", "B": "Bob"}` -> {"$A": "76561198000000001", "$B": "76561198000000002"}, in that order."""
    return {f"${alias}": str(STEAM_BASE + index) for index, alias in enumerate(scenario.get("players") or {}, start=1)}


def plain(message: str) -> str:
    """A chat line without its color tags, which is what a `notified` expectation is matched against."""
    return re.sub(r"\{([^{}]*)\}", lambda match: "" if is_color_token(match.group(1)) else match.group(0), message)


def substitute(value: Any, names: dict[str, str]) -> Any:
    """Every string that is exactly an alias (`"$A"`) becomes that player's SteamID, anywhere in the structure."""
    if isinstance(value, str):
        return names.get(value, value)
    if isinstance(value, list):
        return [substitute(item, names) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, names) for key, item in value.items()}
    return value


class PackScenarioTests(unittest.IsolatedAsyncioTestCase):
    def test_every_pack_has_tests(self):
        """A pack without a scenario is a pack nothing checks: the shipped ones all have some."""
        self.assertTrue(ALL_PACKS)
        for path in ALL_PACKS:
            with self.subTest(pack=path.name):
                self.assertTrue(pack_tests(load_pack(path)).get("scenarios"), f"{path.name} has no tests.scenarios")

    async def test_a_wrong_expectation_fails(self):
        """The runner itself: a scenario whose expectation is false must fail, or every pack passes by default."""
        pack = load_pack(ALL_PACKS[0])
        scenario = next(iter(pack_tests(pack).get("scenarios") or []), None)
        self.assertIsNotNone(scenario)
        wrong = {**scenario, "expect": [{**scenario["expect"][0], "equals": "certainly not this"}]}
        wrong["expect"][0].pop("at_least", None)
        for comparison in ("at_most", "greater_than", "less_than"):
            wrong["expect"][0].pop(comparison, None)
        with self.assertRaises(AssertionError):
            await self.run_scenario(pack, pack_tests(pack), wrong)

    async def test_every_scenario_of_every_pack(self):
        for path in ALL_PACKS:
            pack = load_pack(path)
            tests = pack_tests(pack)
            for scenario in tests.get("scenarios") or []:
                with self.subTest(pack=path.name, scenario=scenario["name"]):
                    await self.run_scenario(pack, tests, scenario)

    async def run_scenario(self, pack: dict[str, Any], tests: dict[str, Any], scenario: dict[str, Any]) -> None:
        names = aliases(scenario)
        # a scenario plays its rounds in no time: MinRoundSeconds would rightly count none of them, so it is off
        # unless the pack or the scenario turns it on (tests/test_min_round_seconds.py is about it)
        config = {"MinRoundSeconds": 0, **(tests.get("config") or {}), **(scenario.get("config") or {})}
        handler, _repo = await start_pack_server(pack, config)
        client = None
        try:
            server = handler.server_manager.get_server_by_id(1)
            client = await FakeGameServer.connect(handler.server.bound_port)
            for userid, (alias, name) in enumerate((scenario.get("players") or {}).items(), start=11):
                reply = await client.connect_player(names[f"${alias}"], name, userid=userid)
                self.assertTrue(reply["success"], reply)

            seq = 0
            # every chat message the scenario caused: those of the push replies (a rule's notification) and those
            # the daemon sent on its own (a stat's own notification, send_notification, a built-in event)
            messages: list[str] = []
            for step in substitute(scenario.get("steps") or [], names):
                if "push" in step:
                    reply = await client.request({"method": "push", "push": step["push"]})
                    self.assertTrue(reply["success"], f"{step}: {reply}")
                    continue
                seq += 1
                reply = await client.push_events({"name": step["event"], "seq": seq, "data": step.get("data") or {}})
                self.assertTrue(reply["success"], f"{step}: {reply}")
                self.assertEqual(reply["data"]["errors"], [], step)
                for report in reply["data"].get("reports") or []:
                    messages += [item["message"] for item in report.get("notifications") or []]
            await server.flush()
            messages += [item["message"] for notify in client.notified for item in notify.get("notifications") or []]
            messages = [plain(message) for message in messages]

            for expectation in substitute(scenario.get("expect") or [], names):
                if "notified" in expectation:
                    count = sum(expectation["notified"] in message for message in messages)
                    for comparison, check in COMPARISONS.items():
                        if comparison in expectation:
                            self.assertTrue(
                                check(count, expectation[comparison]),
                                f"{count} message(s) say {expectation['notified']!r}, expected {comparison} "
                                f"{expectation[comparison]!r}; the messages were {messages}")
                    continue
                entity_type = server.entity_manager.get_entity_type(code=expectation["entity_type"])
                self.assertIsNotNone(entity_type, expectation)
                entity = entity_type.get_entity_by_targetname(expectation["target_name"])
                self.assertIsNotNone(entity, f"no {expectation['entity_type']} '{expectation['target_name']}'")
                if "stat" in expectation:
                    value = server.entity_manager.stat_manager.read_value(
                        entity, expectation["stat"], server.config.to_context())
                    what = f"stats.{expectation['stat']}"
                else:
                    value = entity.get_info_value(expectation["info"])
                    what = f"infos.{expectation['info']}"
                for comparison, check in COMPARISONS.items():
                    if comparison in expectation:
                        self.assertTrue(
                            check(value, expectation[comparison]),
                            f"{expectation['entity_type']} {expectation['target_name']} {what} is {value!r}, "
                            f"expected {comparison} {expectation[comparison]!r}")
        finally:
            if client is not None:
                await client.close()
            await handler.shutdown()


class TestsSectionValidationTests(unittest.TestCase):
    """validate_pack checks the section's shape and names (the --dry-run CI runs on every pack)."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        from tests.packs import ROOT
        spec = importlib.util.spec_from_file_location("import_pack", ROOT / "tools" / "import_pack_to_defaults.py")
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)
        cls.pack = load_pack("css_default.json")

    def errors(self, tests):
        bundle = {**self.pack, "tests": tests}
        return [error for error in self.tool.validate_pack(bundle) if error.startswith("tests")]

    def scenario(self, **changes):
        good = {"name": "s", "players": {"A": "Alice"},
                "steps": [{"event": "player_death", "data": {"attacker": "$A"}}],
                "expect": [{"entity_type": "player", "target_name": "$A", "stat": "kills", "equals": 1}]}
        return {"scenarios": [{**good, **changes}]}

    def test_the_shipped_sections_are_valid(self):
        for path in ALL_PACKS:
            with self.subTest(pack=path.name):
                self.assertEqual([e for e in self.tool.validate_pack(load_pack(path)) if e.startswith("tests")], [])

    def test_a_good_scenario_is_valid(self):
        self.assertEqual(self.errors(self.scenario()), [])

    def test_what_is_refused(self):
        expect = {"entity_type": "player", "target_name": "$A", "stat": "kills", "equals": 1}
        cases = {
            "not an object": ([1], "tests must be an object"),
            "a plugin that is not a file": ({"plugins": ["pulsestats_css"]}, "tests.plugins"),
            "an unknown event": (self.scenario(steps=[{"event": "no_such_event"}]), "not an event of this pack"),
            "a step that is both": (self.scenario(steps=[{"event": "player_death", "push": {}}]), "a step is"),
            "an unknown stat": (self.scenario(expect=[{**expect, "stat": "nope"}]), "'nope' is not a stat of 'player'"),
            "an unknown info": (self.scenario(expect=[{"entity_type": "player", "target_name": "$A",
                                                       "info": "nope", "equals": 1}]), "not an info"),
            "an unknown type": (self.scenario(expect=[{**expect, "entity_type": "spaceship"}]), "unknown entity type"),
            "two comparisons": (self.scenario(expect=[{**expect, "at_least": 0}]), "exactly one of"),
            "no comparison": (self.scenario(expect=[{k: v for k, v in expect.items() if k != "equals"}]),
                              "exactly one of"),
            "nothing expected": (self.scenario(expect=[]), "checks nothing"),
            "a bad alias": (self.scenario(players={"not an alias": "x"}), "players must be"),
            "a duplicate name": ({"scenarios": [self.scenario()["scenarios"][0]] * 2}, "duplicate name"),
        }
        for label, (tests, message) in cases.items():
            with self.subTest(label):
                errors = self.errors(tests)
                self.assertTrue(any(message in error for error in errors), errors)

    def test_a_duration_stat_ranks_in_an_award(self):
        """The validator refused every pack's playtime awards: a duration is a number (#146)."""
        self.assertEqual([e for e in self.tool.validate_pack(self.pack) if "playtime" in e], [])


if __name__ == "__main__":
    unittest.main()
