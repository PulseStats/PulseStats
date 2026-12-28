"""
Issue #254: the game plugins are told about MinPlayers, so they stop sending what would be dropped.

Two halves:

  * `counting` in the handshake and a `{"method": "counting"}` frame whenever the answer changes - whether
    stats are being counted, how many players the daemon counts, `MinPlayers`, the two bot settings, and the
    events it counts anyway. Sent only when it CHANGED: a server with MinPlayers at 0 - every server until
    somebody sets it - costs no traffic at all.
  * `ignore_min_players` on an event type: its stats count however empty the server is. A boss fight is the
    case the issue names, and it is what a plugin holding back its point events must keep sending.

The same state carries `notify_events`, the events a rule of which has a notification: the game plugins attach
their display callback to those only, and hear about a rule edit in a counting frame sent with the next push.
"""
import asyncio
import json
import unittest
from pathlib import Path

from tests.packs import ALL_PACKS, load_pack
from tests.test_integration import A, B, IntegrationBase, death

ROOT = Path(__file__).resolve().parent.parent

BOSS = {
    "entity_types": [{"code": "boss", "display_name": "Bosses", "data": {"auto_create": True}}],
    "events": [{"event_name": "boss_start", "event_displayname": "Boss fight started",
                "roles": {"boss": "boss"}, "ignore_min_players": True},
               {"event_name": "boss_damage", "event_displayname": "Boss damaged",
                "roles": {"attacker": "player", "boss": "boss"},
                "event_data": {"damage": {"type": "int", "default": 0}}}],
    "stats": [{"entity_type": "boss", "stat_key": "fights", "display_name": "Fights", "value_config": {
                   "type": "int", "initial": 0, "events": {"boss_start": {"role": "boss", "increment": 1}}}},
              {"entity_type": "boss", "stat_key": "damage_taken", "display_name": "Damage taken", "value_config": {
                   "type": "int", "initial": 0,
                   "events": {"boss_damage": {"role": "boss", "increment": "event.damage"}}}}],
}


class CountingNoticeTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()

    def set_config(self, **values):
        """A config override that survives a reconnection: ServerManager.connect reloads them (#254 tests)."""
        self.repo.server_config.setdefault(1, {}).update(values)
        self.server.config.set_overrides(self.repo.server_config[1])

    async def counting_frame(self, timeout=2):
        """
        The next {"method": "counting"} the daemon sent on its own, or None.

        Either already set aside by a request made meanwhile (FakeGameServer keeps them like the core plugin
        does) or still on the socket.
        """
        if self.c.counting:
            return self.c.counting.pop(0)
        try:
            while True:
                message = await self.c.recv(timeout)
                if message.get("method") == "counting":
                    return message["counting"]
        except asyncio.TimeoutError:
            return None

    # ------------------------------------------------------------------------------------------
    async def test_the_handshake_carries_the_counting_state(self):
        state = self.c.hello["counting"]
        self.assertEqual(state["counted"], True)                 # MinPlayers is 0 by default
        self.assertEqual((state["players"], state["min_players"]), (0, 0))
        self.assertEqual((state["include_bots_players"], state["include_bots_involed"]), (False, False))
        # the map's own events (css_default): a map is played whoever is on the server
        self.assertEqual(state["ignore_min_players"], ["map_end", "map_start"])

    async def test_nothing_is_sent_while_the_answer_does_not_change(self):
        """MinPlayers 0: every join and leave is the same answer, so the plugin hears nothing."""
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        self.assertIsNone(await self.counting_frame(0.3))

    async def test_crossing_the_minimum_is_announced_in_both_directions(self):
        self.set_config(MinPlayers=2)
        await self.c.connect_player(A, "Alice", userid=11)
        state = await self.counting_frame()
        self.assertEqual((state["counted"], state["players"], state["min_players"]), (False, 1, 2))

        await self.c.connect_player(B, "Bob", userid=12)
        state = await self.counting_frame()
        self.assertEqual((state["counted"], state["players"]), (True, 2))

        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": B}}})
        state = await self.counting_frame()
        self.assertEqual((state["counted"], state["players"]), (False, 1))

    async def test_a_config_change_reaches_the_plugin(self):
        await self.c.connect_player(A, "Alice", userid=11)
        self.set_config(MinPlayers=4, IncludeBotsPlayers=True)
        self.assertTrue(await self.server.notify_counting())
        state = await self.counting_frame()
        self.assertEqual((state["counted"], state["min_players"], state["include_bots_players"]),
                         (False, 4, True))
        # and again only when it changed
        self.assertFalse(await self.server.notify_counting())

    async def test_the_state_is_sent_again_after_a_reconnection(self):
        self.set_config(MinPlayers=3)
        second = await self.client()
        self.assertEqual(second.hello["counting"]["min_players"], 3)
        self.assertFalse(second.hello["counting"]["counted"])

    async def test_a_reconnection_gets_its_handshake_first(self):
        """
        The old connection's sessions end while the new socket is already the server's, and the plugin reads
        the first frame it gets as its handshake reply: a counting frame there would be read as a refusal.
        """
        self.set_config(MinPlayers=2)
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

        second = await self.client()                     # a reconnect: the two sessions end during it
        self.assertTrue(second.hello["success"])          # ...and the handshake is still the first frame
        self.assertEqual(second.hello["id"], 1)
        # it says what is true after the sessions of the old connection ended, and says it once
        self.assertEqual(second.hello["counting"]["players"], 0)
        self.assertEqual(second.hello["counting"]["counted"], False)
        self.c = second
        self.assertIsNone(await self.counting_frame(0.3))

    async def test_the_exempt_events_are_named(self):
        _, errors = await self.server.apply_schema_bundle(BOSS)
        self.assertEqual(errors, [])
        third = await self.client()
        self.assertEqual(third.hello["counting"]["ignore_min_players"], ["boss_start", "map_end", "map_start"])

    async def test_the_events_with_a_notification_are_named(self):
        named = self.c.hello["counting"]["notify_events"]
        self.assertEqual(named, self.server.entity_manager.stat_manager.notification_events())
        self.assertEqual(named, sorted(named))
        self.assertIn("player_death", named)              # the skill rule of css_default has a notification
        self.assertNotIn("chat_message", named)

    async def test_a_new_notification_reaches_the_plugin_with_the_next_push(self):
        notifying = json.loads(json.dumps(BOSS))
        notifying["stats"][0]["value_config"]["events"]["boss_start"]["notification"] = {"broadcast": "A boss!"}
        _, errors = await self.server.apply_schema_bundle(notifying)
        self.assertEqual(errors, [])
        self.assertNotIn("boss_start", self.c.hello["counting"]["notify_events"])

        await self.c.push_events({"name": "boss_start", "seq": 1, "data": {"boss": "mako"}})
        state = await self.counting_frame()
        self.assertIsNotNone(state)
        self.assertIn("boss_start", state["notify_events"])
        # ...once: the next push changes nothing the plugin was told
        await self.c.push_events({"name": "boss_start", "seq": 2, "data": {"boss": "mako"}})
        self.assertIsNone(await self.counting_frame(0.3))

    async def test_an_inactive_exempt_event_is_not_named(self):
        await self.server.apply_schema_bundle(BOSS)
        await self.c.request({"method": "edit", "edit": {
            "type": "event", "event_name": "boss_start", "fields": {"is_active": False}}})
        fourth = await self.client()
        self.assertEqual(fourth.hello["counting"]["ignore_min_players"], ["map_end", "map_start"])


class IgnoreMinPlayersTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        _, errors = await self.server.apply_schema_bundle(BOSS)
        self.assertEqual(errors, [])
        self.repo.server_config.setdefault(1, {})["MinPlayers"] = 5     # one player: nothing is counted
        self.server.config.set_overrides(self.repo.server_config[1])

    async def test_an_exempt_event_counts_below_the_minimum(self):
        await self.c.push_events({"name": "boss_start", "seq": 1, "data": {"boss": "ze_a_boss"}})
        self.assertEqual(self.stat("boss", "ze_a_boss", "fights"), 1)

    async def test_an_ordinary_event_still_does_not(self):
        await self.c.push_events({"name": "boss_damage", "seq": 1,
                                  "data": {"attacker": A, "boss": "ze_a_boss", "damage": 500}})
        self.assertEqual(self.stat("boss", "ze_a_boss", "damage_taken"), 0)
        await self.c.push_events(death(2, A, B))
        self.assertEqual(self.stat("player", A, "kills"), 0)

    async def test_it_is_part_of_the_definition_and_survives_a_restart(self):
        self.assertTrue(self.server.event_manager.get_event_by_name("boss_start").ignore_min_players)
        handler = await self.make_handler(self.repo)
        restarted = handler.server_manager.get_server_by_id(1)
        self.assertTrue(restarted.event_manager.get_event_by_name("boss_start").ignore_min_players)
        self.assertFalse(restarted.event_manager.get_event_by_name("boss_damage").ignore_min_players)

    async def test_it_can_be_turned_off_again(self):
        await self.c.request({"method": "edit", "edit": {
            "type": "event", "event_name": "boss_start", "fields": {"ignore_min_players": False}}})
        await self.c.push_events({"name": "boss_start", "seq": 1, "data": {"boss": "ze_a_boss"}})
        self.assertEqual(self.stat("boss", "ze_a_boss", "fights"), 0)

    async def test_a_non_boolean_is_refused(self):
        reply = await self.c.request({"method": "register", "register": {"type": "event", "event": {
            "event_name": "ze_boss_poke", "event_displayname": "Poke", "ignore_min_players": "always"}}})
        self.assertFalse(reply["success"])
        self.assertIn("ignore_min_players", reply["error"]["message"])

    async def test_the_infos_of_an_ordinary_event_still_run_below_the_minimum(self):
        """Unchanged by this: MinPlayers was never about the state of the game, only its stats."""
        await self.c.push_events({"name": "map_start", "seq": 3, "data": {"map": "ze_b"}})
        self.assertEqual(self.server.entity.get_info_value("current_map"), "ze_b")


class PackTests(unittest.TestCase):
    def test_the_ze_pack_exempts_the_fight_and_the_map_choice_and_nothing_else(self):
        bundle = load_pack("css_ze.json")
        exempt = {event["event_name"] for event in bundle["events"] if event.get("ignore_min_players")}
        # the next map and a nomination, made or taken back (#829), are about the map, whoever is on the server
        # boss_win, the fight's other outcome, is counted like boss_dead since #370
        self.assertEqual(exempt, {"boss_start", "boss_dead", "boss_win", "map_start", "map_end",
                                  "next_map", "map_nominated", "map_unnominated"})

    def test_the_other_packs_exempt_only_the_map_events(self):
        """
        Every pack of games/ but the ZE one (#146), so a pack added later is checked too. A map is played whoever is
        on the server: its period counts every player who joins, so its 'played' counts it too.
        """
        for name in (path.name for path in ALL_PACKS if path.name != "css_ze.json"):
            bundle = load_pack(name)
            self.assertEqual(sorted(event["event_name"] for event in bundle["events"]
                                    if event.get("ignore_min_players")), ["map_end", "map_start"], name)
