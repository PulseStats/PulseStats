"""
Event listeners (#497): what an event type does on its own, without a stat or an info to hang it on - a broadcast on
round_start, a rule to run. See pulsestats/event/listeners.py.
"""
import unittest

from pulsestats.event.listeners import parse_listeners
from tests.test_event_reports import ReportBase
from tests.test_integration import A, B, death


class ParseTests(unittest.TestCase):
    def test_a_listener_needs_something_to_do(self):
        with self.assertRaisesRegex(ValueError, "does nothing"):
            parse_listeners([{"enabled": True}], "round_start")

    def test_refused_shapes(self):
        cases = {
            "not a list": ({"notification": {}}, "must be a list"),
            "unknown key": ([{"run": "1", "increment": 1}], "unknown key"),
            "bad expression": ([{"run": "1 +"}], "run"),
            "this": ([{"notification": {"this": "hi"}}], "no 'this'"),
            "bad variable name": ([{"variables": {"_x": 1}, "run": "1"}], "variable"),
            "too many": ([{"run": "1"}] * 17, "at most 16"),
        }
        for label, (raw, message) in cases.items():
            with self.subTest(label), self.assertRaisesRegex(ValueError, message):
                parse_listeners(raw, "round_start")

    def test_a_single_run_value_is_a_list_of_one(self):
        self.assertEqual(parse_listeners([{"run": "1 + 1"}], "e")[0].run, ["1 + 1"])


class ListenerTests(ReportBase):
    """A and B are online."""

    def sent(self, event_name):
        return [notification for notify in self.c.notified if notify["event"] == event_name
                for notification in notify["notifications"]]

    async def listen(self, event_name, listeners):
        await self.server.event_manager.edit_event(event_name, {"listeners": listeners})

    @staticmethod
    def round_end(seq, winner="ct"):
        return {"name": "round_end", "seq": seq, "data": {"winner": winner, "team": winner}}

    async def test_a_broadcast_without_any_stat(self):
        await self.listen("round_end", [{
            "variables": {"online": "len(server.online_players)"},
            "notification": {"broadcast": "{green}Round over:{default} {event.winner} won, {variables.online} online"}}])
        await self.c.push_events(self.round_end(1))
        self.assertEqual(self.sent("round_end"), [
            {"recipient": "broadcast", "target_name": "", "message": "{green}Round over:{default} ct won, 2 online"}])

    async def test_enabled_holds_it_back(self):
        await self.listen("round_end", [{"enabled": "event.winner == 't'", "notification": {"broadcast": "T won"}}])
        await self.c.push_events(self.round_end(1, "ct"), self.round_end(2, "t"))
        self.assertEqual([n["message"] for n in self.sent("round_end")], ["T won"])

    async def test_run_changes_a_stat_and_a_role_is_told(self):
        reply = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "bonus", "display_name": "Bonus",
            "value_config": {"type": "int", "initial": 0}}}})
        self.assertTrue(reply["success"], reply)
        await self.listen("player_death", [{
            "enabled": "attacker and victim",
            "run": ["entity_manager.set_entity_stat('player', attacker, 'bonus', 'increment', 5)"],
            "notification": {"victim": "{attacker.current_name} got you"}}])
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.stat("player", A, "bonus"), 5)
        told = [n for n in self.sent("player_death") if n["recipient"] == "player"]
        self.assertEqual([n["target_name"] for n in told], [B])
        self.assertTrue(told[0]["message"].endswith("got you"))

    async def test_a_built_in_event_takes_listeners_and_they_read_the_session(self):
        """player_state is the daemon's, but what it DOES is the pack's: tell somebody they went AFK."""
        counts, errors = await self.server.apply_schema_bundle({"events": [{
            "event_name": "player_state", "_comment": "a comment is fine",
            "listeners": [{
                "enabled": "event.state == 'afk' and player.session.is_afk",
                "notification": {"player": "AFK after {event.seconds}s {event.previous}, "
                                           "{player.session.seconds.total}s here"}}]}]})
        self.assertEqual(errors, [])
        self.assertEqual(counts["events"], 1)
        event = self.server.event_manager.get_event_by_name("player_state")
        self.assertTrue(event.builtin)
        self.assertEqual(len(event.parsed_listeners), 1)
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "state", "player": {"unique_id": A, "state": "afk"}}})
        told = self.sent("player_state")
        self.assertEqual([n["target_name"] for n in told], [A])
        self.assertTrue(told[0]["message"].startswith("AFK after "), told[0])
        self.assertIn("active", told[0]["message"])

    async def test_a_built_in_event_keeps_everything_else(self):
        _counts, errors = await self.server.apply_schema_bundle({"events": [{
            "event_name": "player_connect", "event_displayname": "Mine", "listeners": []}]})
        self.assertEqual(len(errors), 1)
        self.assertIn("only its 'listeners'", errors[0])
        with self.assertRaisesRegex(ValueError, "only its 'listeners'"):
            await self.server.event_manager.edit_event("player_connect", {"description": "x"})
        await self.listen("player_connect", [{"notification": {"player": "hi {event.name}"}}])
        event = self.server.event_manager.get_event_by_name("player_connect")
        self.assertEqual(event.event_displayname, "Player connected")
        self.assertEqual(len(event.parsed_listeners), 1)
        with self.assertRaisesRegex(ValueError, "recipient"):
            await self.listen("player_connect", [{"notification": {"victim": "x"}}])

    async def test_a_failing_listener_does_not_stop_the_next_one(self):
        await self.listen("round_end", [{"run": "1 / 0"}, {"notification": {"broadcast": "still here"}}])
        await self.c.push_events(self.round_end(1))
        self.assertEqual([n["message"] for n in self.sent("round_end")], ["still here"])

    async def test_a_recipient_must_be_a_player_role(self):
        with self.assertRaisesRegex(ValueError, "player role"):
            await self.listen("round_end", [{"notification": {"winner": "hi"}}])

    async def test_they_are_stored_and_read_back(self):
        listeners = [{"description": "hello", "notification": {"broadcast": "Round over"}}]
        await self.listen("round_end", listeners)
        event = self.server.event_manager.get_event_by_name("round_end")
        self.assertEqual(event.persisted_fields()["listeners"], listeners)
        rows = {row["event_name"]: row for row in self.repo.load_event_types(self.server.id)}
        self.assertEqual(rows["round_end"]["listeners"], listeners)
