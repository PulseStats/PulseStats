"""
`player_manager.send_notification(recipient, message)` (#214): a rule sends a chat message itself.

A rule's `notification` is sent when the rule changes its stat, to the event's roles. This is the way to reach a
player the event does not name (the item of a loop over `server.online_players`) or to say something that does
not wait for a stat to move. Nothing is sent while the rule runs: the messages of an event are queued and go to the
game server in one `notify` frame once its rules are done, with limits so a rule cannot flood the chat.
"""
import asyncio
import unittest
from unittest import mock

from pulsestats.event import EventManager as event_manager_module
from pulsestats.event.Event import RESERVED_NAMES
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator
from pulsestats.server.Connection import RateLimiter
from tests.test_event_reports import ReportBase
from tests.test_integration import A, B, C, death


class SyntaxTests(unittest.TestCase):
    def test_it_passes_the_syntax_check(self):
        Evaluator.check_syntax("player_manager.send_notification('broadcast', '{green}Hello')")
        Evaluator.check_syntax("1 if player_manager.send_notification(victim, concat('Hi ', victim.current_name)) else 0")
        self.assertIn("player_manager.send_notification", Evaluator.callable_names())

    def test_a_context_without_the_namespace_cannot_call_it(self):
        """A formula, a min/max and a notification template are read, not run: they cannot send anything."""
        with self.assertRaisesRegex(EvaluationError, "only a stat or info rule"):
            Evaluator.evaluate("player_manager.send_notification('broadcast', 'x')", {})

    def test_player_manager_stays_reserved(self):
        self.assertIn("player_manager", RESERVED_NAMES)


class SendNotificationTests(ReportBase):
    """A and B are online (userids 11 and 12), C is not."""

    async def register(self, entity_type, stat_key, events):
        reply = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": entity_type, "stat_key": stat_key, "display_name": stat_key,
            "value_config": {"type": "int", "initial": 0, "events": events}}}})
        self.assertTrue(reply["success"], reply)

    def sent(self, event_name):
        """What the rules of `event_name` sent, in the order the frames arrived."""
        return [notification for notify in self.c.notified if notify["event"] == event_name
                for notification in notify["notifications"]]

    def stat(self, entity_type, target, key):
        if entity_type == "server":
            target = self.server.short_name
        return super().stat(entity_type, target, key)

    @staticmethod
    def round_end(seq, winner="ct"):
        return {"name": "round_end", "seq": seq, "data": {"winner": winner, "team": winner}}

    async def test_a_rule_sends_a_player_a_message(self):
        await self.register("player", "told", {"player_death": {
            "role": "attacker",
            "increment": "1 if player_manager.send_notification(victim, '{green}[PulseStats]{default} Got you') else 0"}})
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.sent("player_death"),
                         [{"recipient": "player", "target_name": B, "message": "{green}[PulseStats]{default} Got you"}])
        self.assertEqual(self.stat("player", A, "told"), 1)            # true: the message is on its way

    async def test_a_player_is_named_by_steamid_userid_or_context(self):
        await self.register("server", "told", {"round_end": {"increment": (
            "player_manager.send_notification('" + A + "', 'by id') + player_manager.send_notification(12, 'by userid')"
            " + player_manager.send_notification(server.online_players[0], 'by context')")}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual([(n["target_name"], n["message"]) for n in self.sent("round_end")],
                         [(A, "by id"), (B, "by userid"), (A, "by context")])
        self.assertEqual(self.stat("server", None, "told"), 3)

    async def test_a_broadcast_is_sent_once_even_from_a_rule_that_runs_for_every_player(self):
        """`"role": "this"` runs the rule once per player: everybody reads the broadcast once, not once per player."""
        await self.register("player", "heard", {"round_end": {
            "role": "this", "increment": "player_manager.send_notification('broadcast', 'Round over')"}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual(self.sent("round_end"), [{"recipient": "broadcast", "target_name": "", "message": "Round over"}])
        self.assertEqual((self.stat("player", A, "heard"), self.stat("player", B, "heard")), (1, 1))

    async def test_a_loop_reaches_the_winners_only(self):
        """The docs' example (docs/guides/rules-actions.md): a message to each player of the team that won the round."""
        ns = self.server.namespaces["entity_manager"]
        team_type = self.server.entity_manager.get_entity_type(code="team")
        for team in ("ct", "t"):
            await self.server.entity_manager.get_or_create_entity(team_type, team, create=True)
        ns["set_entity_info"]("player", A, "current_team", "absolute", "ct")
        ns["set_entity_info"]("player", B, "current_team", "absolute", "t")
        await self.register("server", "round_win_messages", {"round_end": {
            "increment": {"for": "player in server.online_players", "do": [
                {"if": "player.infos.current_team.target_name == event.winner",
                 "then": "player_manager.send_notification(player, 'Your team won the round.')"}]}}})
        await self.c.push_events(self.round_end(1, "t"))
        self.assertEqual([n["target_name"] for n in self.sent("round_end")], [B])
        self.assertEqual(self.stat("server", None, "round_win_messages"), 1)

    async def test_nobody_to_send_it_to_is_false_not_an_error(self):
        """A player who left mid-round must not fail the rule for everybody else."""
        await self.register("server", "told", {"round_end": {"absolute": (
            "(player_manager.send_notification('" + C + "', 'gone') or 0)"
            " + (player_manager.send_notification(null, 'null role') or 0)"
            " + (player_manager.send_notification('" + A + "', '   ') or 0) + 10")}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual(self.sent("round_end"), [])
        self.assertEqual(self.stat("server", None, "told"), 10)

    async def test_a_bot_gets_nothing(self):
        self.server.config.set_override("IncludeBotsPlayers", True)
        await self.c.connect_player("BOT_Dave", "Dave", userid=13, bot=True)
        await self.register("server", "told", {"round_end": {"absolute": {
            "for": "player in server.online_players", "do": "player_manager.send_notification(player, 'hi')"}}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual([n["target_name"] for n in self.sent("round_end")], [A, B])
        self.assertEqual(self.stat("server", None, "told"), 2)

    async def test_a_mistake_fails_the_rule_and_not_the_event(self):
        """A message or a recipient of the wrong kind is a pack to fix: logged once, the other rules still apply."""
        await self.register("server", "bad_message", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 5)"}})
        await self.register("server", "bad_recipient", {"round_end": {
            "increment": "player_manager.send_notification(1.5, 'x')"}})
        await self.register("server", "bad_type", {"round_end": {
            "increment": "player_manager.send_notification(server.infos.current_map, 'x')"}})
        await self.register("server", "fine", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 'still here')"}})
        map_type = self.server.entity_manager.get_entity_type(code="map")
        await self.server.entity_manager.get_or_create_entity(map_type, "de_dust2", create=True)
        self.server.namespaces["entity_manager"]["set_entity_info"]("server", None, "current_map", "absolute", "de_dust2")
        with self.assertLogs("EventManager", "WARNING") as logs:
            reply = await self.c.push_events(self.round_end(1))
        self.assertTrue(reply["success"], reply)
        self.assertEqual([n["message"] for n in self.sent("round_end")], ["still here"])
        self.assertEqual(self.stat("server", None, "fine"), 1)
        text = "\n".join(logs.output)
        for stat_key in ("bad_message", "bad_recipient", "bad_type"):
            self.assertIn(f"Stat '{stat_key}'", text)
        self.assertIn("must be a string", text)
        self.assertIn("a 'map' was given", text)

    async def test_a_long_message_is_cut_like_a_template(self):
        await self.register("server", "told", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 'x' * 2000)"}})
        await self.c.push_events(self.round_end(1))
        self.assertEqual(len(self.sent("round_end")[0]["message"]), event_manager_module.MAX_RULE_NOTIFICATION_LENGTH)

    async def test_a_server_sends_at_most_so_many_a_second(self):
        self.server.event_manager._notification_limiter = RateLimiter(1)
        await self.register("server", "told", {"round_end": {"absolute": {
            "for": "player in server.online_players", "do": "player_manager.send_notification(player, 'hi')"}}})
        with self.assertLogs("EventManager", "WARNING") as logs:
            await self.c.push_events(self.round_end(1))
        self.assertEqual([n["target_name"] for n in self.sent("round_end")], [A])
        self.assertEqual(self.stat("server", None, "told"), 1)        # the second one was false
        self.assertIn("the others are dropped", "\n".join(logs.output))

    async def test_the_messages_of_one_event_fit_in_one_frame(self):
        """The core plugin drops the connection on a frame of 256 KiB: one event's messages stay well under it."""
        await self.register("server", "told", {"round_end": {"absolute": {
            "for": "n in [1, 2, 3]", "do": "player_manager.send_notification('broadcast', str(n) + 'x' * 900)"}}})
        with mock.patch.object(event_manager_module, "MAX_RULE_NOTIFICATION_BYTES", 2000):
            await self.c.push_events(self.round_end(1))
        self.assertEqual(len(self.sent("round_end")), 2)
        self.assertEqual(self.stat("server", None, "told"), 2)

    async def test_the_messages_of_an_event_go_in_one_frame_after_its_rules(self):
        await self.register("server", "told", {"round_end": {"absolute": {
            "for": "player in server.online_players", "do": "player_manager.send_notification(player, 'hi')"}}})
        with mock.patch.object(self.server.connection, "send", wraps=self.server.connection.send) as send:
            await self.c.push_events(self.round_end(1))
        frames = [call.args[0] for call in send.call_args_list if call.args[0].get("method") == "notify"]
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["notify"]["event"], "round_end")
        self.assertEqual(len(frames[0]["notify"]["notifications"]), 2)

    async def test_it_cannot_be_called_outside_an_event(self):
        """The queue is the event's: nothing is left behind once its rules are done."""
        send_notification = self.server.namespaces["player_manager"]["send_notification"]
        with self.assertRaisesRegex(ValueError, "only be called by a rule of an event"):
            send_notification("broadcast", "x")
        await self.register("server", "told", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 'x')"}})
        await self.c.push_events(self.round_end(1))
        with self.assertRaisesRegex(ValueError, "only be called by a rule of an event"):
            send_notification("broadcast", "x")

    async def test_events_processed_at_the_same_time_keep_their_own_messages(self):
        """Two tasks (a push and a schedule, say) each send what their own rules queued, and nothing else."""
        manager = self.server.event_manager
        original = self.server.entity_manager.info_manager.apply_event_rules

        async def slow_infos(*args, **kwargs):
            await asyncio.sleep(0.01)        # the other event runs its rules meanwhile
            return await original(*args, **kwargs)

        await self.register("server", "told", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 'winner ' + event.winner)"}})
        with mock.patch.object(self.server.entity_manager.info_manager, "apply_event_rules", slow_infos), \
                mock.patch.object(self.server.connection, "send", wraps=self.server.connection.send) as send:
            await asyncio.gather(manager.process_event("round_end", {"winner": "ct", "team": "ct"}),
                                 manager.process_event("round_end", {"winner": "t", "team": "t"}))
        frames = [call.args[0]["notify"]["notifications"] for call in send.call_args_list
                  if call.args[0].get("method") == "notify"]
        self.assertEqual(sorted(n[0]["message"] for n in frames), ["winner ct", "winner t"])
        self.assertTrue(all(len(n) == 1 for n in frames))

    async def test_an_offline_server_sends_nothing_and_does_not_fail(self):
        await self.register("server", "told", {"round_end": {
            "increment": "player_manager.send_notification('broadcast', 'x')"}})
        with mock.patch.object(type(self.server), "is_online", new_callable=mock.PropertyMock, return_value=False):
            changes = await self.server.event_manager.process_event("round_end", {"winner": "ct", "team": "ct"})
        self.assertTrue(any(change.stat_key == "told" for change in changes))


if __name__ == "__main__":
    unittest.main()
