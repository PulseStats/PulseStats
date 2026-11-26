"""
Issue #253: `dont_save` on an event type - the event is processed, its row is never written.

What has to hold is that nothing but the row changes. The stats move, the periods count, the chat entity is
created, the notifications go out and the `seq` is acknowledged exactly as before; `pulsestats_events` simply
has nothing for that type. The flag is a field of the definition like any other, so it round-trips through a
register, an edit and a restart, and the packs ship it on their own noisy events.
"""
import json
import unittest
from pathlib import Path

from pulsestats.event.Event import Event
from tests.test_integration import A, B, PACK, IntegrationBase, death

ROOT = Path(__file__).resolve().parent.parent


class DontSaveTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

    async def make_handler(self, repo):
        """The pack's period types and its own entities too: a map period counts, and a hitgroup exists."""
        for row in PACK.get("period_types", []):
            if not any(existing["kind"] == row["kind"] for existing in repo.period_types):
                repo.period_types.append({"server_id": 1, "open_event": None, "close_event": None,
                                          "scope_role": None, "interval_days": None, "is_active": True,
                                          "level": None, **row})
        handler = await super().make_handler(repo)
        for server in handler.server_manager.servers.values():
            entity_manager = server.entity_manager
            for item in PACK.get("entities", []):      # the hitgroups are not auto_create
                await entity_manager.declare_entity(entity_manager.get_entity_type(code=item["entity_type"]),
                                                    item["target_name"])
        return handler

    def participants_of(self, name):
        """The logged participants of one event type (the connect events log theirs too)."""
        ids = {event["id"] for event in self.logged(self.repo.events, name)}
        return [row for row in self.repo.participants if row[0] in ids]

    async def set_dont_save(self, event_name, value=True):
        reply = await self.c.request({"method": "edit", "edit": {
            "type": "event", "event_name": event_name, "fields": {"dont_save": value}}})
        self.assertTrue(reply["success"], reply)
        return reply

    # ------------------------------------------------------------------------------------------
    async def test_the_pack_ships_it_on_its_noisy_events_and_not_on_the_others(self):
        manager = self.server.event_manager
        for name in ("chat_message", "player_hurt", "weapon_fire", "player_score", "team_score"):
            self.assertTrue(manager.get_event_by_name(name).dont_save, name)
        for name in ("player_death", "round_end", "map_start"):
            self.assertFalse(manager.get_event_by_name(name).dont_save, name)

    async def test_a_flagged_event_counts_everything_but_writes_no_row(self):
        await self.set_dont_save("player_death")
        reply = await self.c.push_events(death(1, A, B, headshot=True))
        self.assertEqual(reply["data"]["processed"], 1)
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertEqual(self.stat("player", B, "deaths"), 1)
        self.assertEqual(self.stat("weapon", "ak47", "kills"), 1)

        await self.server.flush()
        self.assertEqual(self.logged(self.repo.events), [])             # nothing in pulsestats_events
        self.assertEqual(self.participants_of("player_death"), [])
        # the seq is still ours: a reconnection must not send it again
        self.assertEqual(self.server.last_seq, 1)
        self.assertEqual(self.repo.servers[0]["last_event_seq"], 1)
        reconnected = await self.client()
        self.assertEqual(reconnected.hello["last_seq"], 1)

    async def test_an_unflagged_event_of_the_same_push_is_still_written(self):
        await self.set_dont_save("player_hurt")      # already flagged by the pack; explicit for the comparison
        await self.c.push_events(
            {"name": "player_hurt", "seq": 1,
             "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 30, "hits": 1}},
            death(2, A, B),
        )
        await self.server.flush()
        self.assertEqual(self.logged(self.repo.events, "player_hurt"), [])
        self.assertEqual(len(self.logged(self.repo.events, "player_death")), 1)
        self.assertEqual(self.stat("player", A, "head_hits"), 1)        # its rules ran all the same

    async def test_the_periods_still_count_a_flagged_event(self):
        await self.c.push_events({"name": "map_start", "seq": 1, "data": {"map": "de_dust2"}})
        await self.set_dont_save("player_death")
        await self.c.push_events(death(2, A, B))
        period = self.server.period_manager.open["map"]
        kills = self.server.entity_manager.player_entity_type.stats["kills"]
        attacker = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(period.counters.get((attacker.id, kills.id)), 1)
        self.assertIn(attacker.id, period.players)

    async def test_it_round_trips_through_a_register_and_survives_a_restart(self):
        reply = await self.c.request({"method": "register", "register": {"type": "event", "event": {
            "event_name": "ze_boss_poke", "event_displayname": "Boss poked",
            "roles": {"attacker": "player"}, "dont_save": True}}})
        self.assertTrue(reply["success"], reply)
        self.assertTrue(self.server.event_manager.get_event_by_name("ze_boss_poke").dont_save)

        handler = await self.make_handler(self.repo)                    # a restart on the same database
        restarted = handler.server_manager.get_server_by_id(1)
        self.assertTrue(restarted.event_manager.get_event_by_name("ze_boss_poke").dont_save)
        self.assertFalse(restarted.event_manager.get_event_by_name("player_death").dont_save)

    async def test_it_can_be_turned_back_off(self):
        await self.set_dont_save("player_death")
        await self.set_dont_save("player_death", False)
        await self.c.push_events(death(1, A, B))
        await self.server.flush()
        self.assertEqual(len(self.logged(self.repo.events)), 1)

    async def test_a_builtin_event_keeps_the_flag_an_admin_set(self):
        """Like `is_active`: the daemon owns a built-in event's shape, not an operator's decision about it."""
        self.repo.event_types[(1, "player_connect")]["dont_save"] = True
        handler = await self.make_handler(self.repo)
        restarted = handler.server_manager.get_server_by_id(1)
        self.assertTrue(restarted.event_manager.get_event_by_name("player_connect").dont_save)
        self.assertTrue(self.repo.event_types[(1, "player_connect")]["dont_save"])

    async def test_a_non_boolean_is_refused(self):
        reply = await self.c.request({"method": "register", "register": {"type": "event", "event": {
            "event_name": "ze_boss_prod", "event_displayname": "Boss prodded", "dont_save": "yes"}}})
        self.assertFalse(reply["success"])
        self.assertIn("dont_save", reply["error"]["message"])


class DefinitionTests(unittest.TestCase):
    def test_it_is_part_of_the_stored_definition(self):
        event = Event(1, "chat_message", "Chat message", dont_save=True)
        self.assertEqual(event.persisted_fields()["dont_save"], True)
        self.assertIn("dont_save", Event.FIELDS)

    def test_every_shipped_pack_flags_its_chat_and_its_hits(self):
        for name in ("css_default.json", "css_ze.json", "css_zombie.json"):
            bundle = json.loads((ROOT / "games" / name).read_text(encoding="utf-8"))
            flagged = {event["event_name"] for event in bundle["events"] if event.get("dont_save")}
            self.assertIn("chat_message", flagged, name)
            self.assertIn("player_hurt", flagged, name)
            self.assertNotIn("player_death", flagged, name)
