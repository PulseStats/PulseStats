"""
End-to-end tests: the real StatsServer on a real TCP socket, a fake game server speaking the protocol,
the real managers/rule engine/game pack, and an in-memory database (tests/MemoryRepository.py).
"""
import asyncio
import json
import unittest
from pathlib import Path

from pulsestats.core.Config import Config
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from tests.MemoryRepository import MemoryRepository

ROOT = Path(__file__).resolve().parent.parent
PACK = json.loads((ROOT / "games" / "css_default.json").read_text(encoding="utf-8"))
ZE_CONFIG = {"css_zescape.zombie_infect_points_normal": 2, "css_zescape.zombie_infect_points_max_normal": 25,
             "css_zescape.zombie_infect_points_nemesis": 2, "css_zescape.zombie_infect_points_max_nemesis": 25,
             "css_zescape.human_damage_required": 1000, "css_zescape.human_damage_points": 1,
             "SkillMinChange": 2, "SkillMaxChange": 25, "SkillRatioCap": 0.0, "SkillMode": 4}
# what a clone of the defaults gives a server: the pack's server_config (ChatTag, the skill settings...) as its
# config rows, with the test values above on top
SERVER_CONFIG = {**PACK.get("server_config", {}), **ZE_CONFIG}
A, B, C = "76561198000000001", "76561198000000002", "76561198000000003"
# The Zombie Escape rules a few tests are about: a derived stat read from the config, a stat capped by the config and
# a skill rule on an infection. They came from games/css.json, the test pack #144 removed; the shipped packs have no
# capped stat and their own messages, so the tests that need these rules register them (StatsTests.add_ze_rules).
ZE_RULES = {
    "events": [{"event_name": "player_infect", "event_displayname": "Zombie infected a human",
                "roles": {"attacker": "player", "victim": "player"},
                "event_data": {"mother": {"type": "bool", "default": False}}}],
    "stats": [
        {"entity_type": "player", "stat_key": "damage_total", "display_name": "Damage dealt", "value_config": {
            "type": "int", "initial": 0, "events": {"player_hurt": {
                "role": "attacker", "increment": [{"if": "attacker.target_name != victim.target_name",
                                                   "then": "event.damage"}]}}}},
        {"entity_type": "player", "stat_key": "damage_points", "display_name": "Damage points", "value_config": {
            "type": "int", "initial": 0, "formula": "stats.damage_total // config.css_zescape.human_damage_required"
                                                    " * config.css_zescape.human_damage_points"}},
        {"entity_type": "player", "stat_key": "infect_points", "display_name": "Infection points", "value_config": {
            "type": "int", "initial": 0, "max": "config.css_zescape.zombie_infect_points_max_normal",
            "events": {"player_infect": {"role": "attacker",
                                         "increment": "config.css_zescape.zombie_infect_points_normal"}}}},
    ],
}
SKILL_ON_INFECTION = {
    "role": "attacker",
    "increment": {"variable": "attacker_skill_change", "value": [
        {"if": "attacker.target_name != victim.target_name", "then": "config.css_zescape.zombie_infect_points_normal"}]},
    "notification": {"attacker": "{green}[PulseStats]{default} You infected {lightgreen}{victim.current_name}{default}. "
                                 "Your skill: {olive}{attacker.stats.skill} ({variables.attacker_skill_change})."},
}


class FakeGameServer:
    """What the SourceMod plugin does: length-prefixed JSON over TCP."""

    def __init__(self, reader, writer):
        self.reader, self.writer, self._rid = reader, writer, 0
        self.notified = []      # the "notify" messages of the daemon's own events, kept aside like the plugin does
        self.counting = []      # the "counting" messages (MinPlayers, #254), kept aside the same way

    @classmethod
    async def connect(cls, port, token="secret-token", handshake=True):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        client = cls(reader, writer)
        client.hello = None
        if handshake:
            await client.send({"token": token})
            client.hello = await client.recv()
        return client

    async def send(self, obj):
        payload = json.dumps(obj).encode()
        self.writer.write(len(payload).to_bytes(4, "big") + payload)
        await self.writer.drain()

    async def recv(self, timeout=5):
        header = await asyncio.wait_for(self.reader.readexactly(4), timeout)
        return json.loads(await asyncio.wait_for(self.reader.readexactly(int.from_bytes(header, "big")), timeout))

    async def request(self, obj):
        self._rid += 1
        await self.send({"request_id": self._rid, **obj})
        response = await self.recv()
        # anything with a `method` is the daemon talking on its own, not the reply: the core plugin's
        # HandleReply tells them apart the same way, by that key being there at all
        while "method" in response:
            if response["method"] == "notify":
                self.notified.append(response["notify"])
            elif response["method"] == "counting":
                self.counting.append(response["counting"])
            response = await self.recv()
        assert response["request_id"] == self._rid
        return response

    async def push_events(self, *events):
        return await self.request({"method": "push", "push": {"type": "event", "events": list(events)}})

    async def connect_player(self, unique_id, name="p", userid=None, bot=False):
        return await self.request({"method": "push", "push": {
            "type": "player", "action": "connect",
            "player": {"unique_id": unique_id, "name": name, "ip": "1.2.3.4:27005", "userid": userid, "bot": bot}}})

    async def change_player_name(self, unique_id, name):
        return await self.request({"method": "push", "push": {
            "type": "player", "action": "name", "player": {"unique_id": unique_id, "name": name}}})

    async def set_player_privacy(self, unique_id, hide_rank, hide_profile):
        return await self.request({"method": "push", "push": {
            "type": "player", "action": "privacy",
            "player": {"unique_id": unique_id, "hide_rank": hide_rank, "hide_profile": hide_profile}}})

    async def get_entity(self, entity_type, target, viewer_id=None, admin=False):
        get = {"type": "entity", "entity_type": entity_type, "target_name": target}
        if viewer_id is not None:
            get["viewer_id"] = viewer_id
        if admin:
            get["admin"] = True
        return await self.request({"method": "get", "get": get})

    async def close(self):
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except Exception:
            pass


def death(seq, attacker, victim, weapon="ak47", headshot=False):
    return {"name": "player_death", "seq": seq,
            "data": {"attacker": attacker, "victim": victim, "weapon": weapon, "headshot": headshot}}


class IntegrationBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.repo = MemoryRepository()
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.clients = []

    async def make_handler(self, repo):
        # built-in defaults + overrides; the per-server values live in the (memory) database
        config = Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}})   # free port; tests flush explicitly
        for server_id in {srv["id"] for srv in repo.servers}:
            repo.server_config.setdefault(server_id, dict(SERVER_CONFIG))
        handler = PulseStatsHandler(config, repository=repo)
        await handler.start()
        # the daemon does not load packs: the tests install the pack like a clone of the defaults would
        for server in handler.server_manager.servers.values():
            await server.apply_schema_bundle(PACK)
        self.addAsyncCleanup(handler.shutdown)
        return handler

    async def client(self, **kwargs):
        c = await FakeGameServer.connect(self.handler.server.bound_port, **kwargs)
        self.clients.append(c)
        self.addAsyncCleanup(c.close)
        return c

    def logged(self, events, name="player_death"):
        """Only the logged events of one type (connect events are logged too now)."""
        type_id = self.server.event_manager.get_event_by_name(name).id
        return [e for e in events if (e["event_type_id"] if isinstance(e, dict) else e.event_type_id) == type_id]

    def ranks(self, event_name):
        """{player id: rank} of the built-in connect/disconnect events the daemon has fired so far."""
        type_id = self.server.event_manager.get_event_by_name(event_name).id
        return {event.data["player"]: event.data["rank"]
                for event in self.server.event_buffer if event.event_type_id == type_id}

    def stat(self, entity_type, target, key):
        entity = self.server.entity_manager.get_entity_type(code=entity_type).get_entity_by_targetname(target)
        return entity.get_stat_value(key)


class HandshakeTests(IntegrationBase):
    async def test_good_token(self):
        c = await self.client()
        self.assertTrue(c.hello["success"])
        self.assertEqual(c.hello["id"], 1)               # the field your plugin already reads
        self.assertEqual(c.hello["last_seq"], 0)
        self.assertTrue(self.server.is_online)

    async def test_bad_token_is_refused(self):
        c = await self.client(token="wrong", handshake=True)
        self.assertFalse(c.hello["success"])
        self.assertFalse(self.server.is_online)

    async def test_non_json_packet_gets_an_error_and_a_clean_close(self):
        c = await self.client(handshake=False)
        await c.send({"token": "secret-token"})
        await c.recv()
        c.writer.write((5).to_bytes(4, "big") + b"nope!")
        await c.writer.drain()
        reply = await c.recv()
        self.assertFalse(reply["success"])
        with self.assertRaises(asyncio.IncompleteReadError):
            await c.recv()

    async def test_reconnect_does_not_tear_down_the_new_connection(self):
        # original bug: the OLD connection's cleanup closed the NEW socket and set is_online False
        first = await self.client()
        second = await self.client()
        await asyncio.sleep(0.2)                         # let the old loop run its cleanup
        self.assertTrue(self.server.is_online)
        reply = await second.request({"method": "ping"})
        self.assertTrue(reply["success"])
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await first.recv()


class SchemaTests(IntegrationBase):
    async def test_game_pack_is_loaded_and_persisted(self):
        em = self.server.entity_manager
        self.assertIsNotNone(em.get_entity_type(code="weapon"))
        self.assertIn("skill", em.player_entity_type.stats)
        self.assertIn("rounds_played", em.server_entity_type.stats)
        self.assertEqual(len(self.repo.stat_defs), len(PACK["stats"]))
        self.assertEqual(self.server.event_manager.get_event_by_name("player_death").roles["weapon"].entity_type.code, "weapon")
        self.assertEqual(self.server.entity.target_name, "test1")      # the server IS an entity too

    async def test_schema_survives_a_restart_and_register_is_idempotent(self):
        before = dict(self.repo.next if hasattr(self.repo, "next") else self.repo._next)
        handler2 = await self.make_handler(self.repo)    # a "restart" on the same database
        server2 = handler2.server_manager.get_server_by_id(1)
        self.assertEqual(len(server2.entity_manager.player_entity_type.stats), len(self.server.entity_manager.player_entity_type.stats))
        self.assertEqual(
            server2.entity_manager.player_entity_type.stats["skill"].value_config,
            self.server.entity_manager.player_entity_type.stats["skill"].value_config,
        )
        self.assertEqual(before, self.repo._next)         # same definitions again -> no new rows

    async def test_register_over_the_wire(self):
        c = await self.client()
        r = await c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "assists", "display_name": "Assists",
            "value_config": {"type": "int", "initial": 0, "events": {"player_assist": {"increment": 1}}}}}})
        self.assertTrue(r["success"], r)
        r = await c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "bad", "display_name": "Bad",
            "value_config": {"type": "int", "initial": 0, "events": {"e": {"increment": [{"else": 1}]}}}}}})
        self.assertFalse(r["success"])
        self.assertIn("else", r["error"]["message"])
        r = await c.request({"method": "register", "register": {"type": "config", "config": {"key": "my.setting", "default": 4}}})
        self.assertTrue(r["success"])
        self.assertEqual(self.server.config.get("my.setting"), 4)

    async def test_unknown_request_and_missing_data_get_error_replies(self):
        c = await self.client()
        self.assertFalse((await c.request({"method": "nope"}))["success"])
        self.assertFalse((await c.request({"method": "push"}))["success"])
        self.assertFalse((await c.request({"method": "get", "get": {"type": "x"}}))["success"])


class StatsTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

    async def add_ze_rules(self):
        _, errors = await self.server.apply_schema_bundle(ZE_RULES)
        self.assertEqual(errors, [])
        reply = await self.c.request({"method": "edit", "edit": {
            "type": "stat", "entity_type": "player", "stat_key": "skill",
            "fields": {"value_config": {"events": {"player_infect": SKILL_ON_INFECTION}}}}})
        self.assertTrue(reply["success"], reply)

    async def test_kill_updates_every_stat_of_every_role(self):
        r = await self.c.push_events(death(1, A, B, headshot=True))
        self.assertEqual((r["data"]["processed"], r["data"]["duplicates"], r["data"]["errors"]), (1, 0, []))
        self.assertEqual(r["data"]["reports"][0]["seq"], 1)
        changes = {(c["target_name"], c["stat_key"]) for c in r["data"]["reports"][0]["changes"]}
        self.assertTrue({(A, "kills"), (B, "deaths"), ("ak47", "kills")} <= changes, changes)
        self.assertEqual(
            [notification["recipient"] for notification in r["data"]["reports"][0]["notifications"]],
            ["attacker", "victim"],
        )
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertEqual(self.stat("player", A, "headshots"), 1)
        self.assertEqual(self.stat("player", B, "deaths"), 1)
        self.assertEqual(self.stat("player", B, "kills"), 0)
        self.assertEqual(self.stat("weapon", "ak47", "kills"), 1)       # role inferred (only one weapon role)
        self.assertEqual(self.stat("player", A, "skill"), 1005)         # attacker delta is reused for victim loss
        self.assertEqual(self.stat("player", B, "skill"), 1000)

    async def test_world_death_does_not_warn_about_missing_attacker_skill_change(self):
        with self.assertNoLogs("EventManager", level="WARNING"):
            await self.c.push_events({
                "name": "player_death", "seq": 1,
                "data": {"victim": B, "weapon": "ak47", "headshot": False},
            })
        self.assertEqual(self.stat("player", B, "deaths"), 1)
        self.assertEqual(self.stat("player", B, "skill"), 1000)

    async def test_infection_updates_skill_and_infection_points(self):
        await self.add_ze_rules()
        reply = await self.c.push_events({
            "name": "player_infect", "seq": 1,
            "data": {"attacker": A, "victim": B, "mother": False},
        })
        changes = {(c["target_name"], c["stat_key"]): (c["old"], c["new"])
                   for c in reply["data"]["reports"][0]["changes"]}
        self.assertEqual(changes[(A, "skill")], (1000, 1002))
        self.assertEqual(changes[(A, "infect_points")], (0, 2))
        self.assertEqual(
            reply["data"]["reports"][0]["notifications"][0]["message"],
            "{green}[PulseStats]{default} You infected {lightgreen}Bob{default}. "
            "Your skill: {olive}1002 (2).",
        )
        self.assertEqual(self.stat("player", A, "skill"), 1002)
        self.assertEqual(self.stat("player", A, "infect_points"), 2)

    async def test_both_sides_use_the_value_before_the_event(self):
        await self.c.push_events(death(1, A, B))                        # A 1005, B 995
        await self.c.push_events(death(2, B, A))                        # both changes use pre-event skill values
        self.assertEqual(self.stat("player", B, "skill"), 1005)
        self.assertEqual(self.stat("player", A, "skill"), 1005)

    async def test_skill_mode_one_applies_three_quarters_of_attacker_change(self):
        self.server.config.set_override("SkillMode", 1)
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.stat("player", A, "skill"), 1005)
        self.assertEqual(self.stat("player", B, "skill"), 997)

    async def test_duplicate_event_variables_are_rejected_before_registration(self):
        first = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "captured_one", "display_name": "Captured one",
            "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                "role": "attacker", "variables": {"test_capture": 1}, "increment": 1}}}}}})
        self.assertTrue(first["success"], first)
        duplicate = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "captured_two", "display_name": "Captured two",
            "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                "role": "victim", "variables": {"test_capture": 1}, "decrement": 1}}}}}})
        self.assertFalse(duplicate["success"])
        self.assertIn("Duplicate variable 'test_capture'", duplicate["error"]["message"])

    async def test_suicide_counts_a_death_but_no_kill(self):
        await self.c.push_events(death(1, A, A))
        self.assertEqual(self.stat("player", A, "kills"), 0)
        self.assertEqual(self.stat("player", A, "deaths"), 1)
        self.assertEqual(self.stat("player", A, "skill"), 1000)

    async def test_players_can_be_referenced_by_userid(self):
        await self.c.push_events({"name": "player_death", "data": {"attacker": 11, "victim": 12, "weapon": "awp"}})
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_duplicate_seq_is_ignored(self):
        await self.c.push_events(death(5, A, B))
        r = await self.c.push_events(death(5, A, B), death(4, A, B), death(6, A, B))
        self.assertEqual(r["data"]["duplicates"], 2)                    # replay of seq 5 and an older 4
        self.assertEqual(r["data"]["processed"], 1)
        self.assertEqual(self.stat("player", A, "kills"), 2)

    async def test_connect_and_disconnect_carry_the_player_rank(self):
        """Issue #97: a join and a leave say where the player stands, so a greeting can print it."""
        # skill is what this pack ranks players by (server_config.MainPlayerStat, initial 1000). Two kills put
        # Alice at 1009; Bob stays at 1000, because SkillMode 4 takes nothing from the victim. A rank is counted
        # from what the database holds, so the values are flushed before anybody joins.
        await self.c.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()
        self.assertEqual((self.stat("player", A, "skill"), self.stat("player", B, "skill")), (1009, 1000))

        await self.c.connect_player(C, "Carl", userid=13)
        # Carl arrives on the initial 1000, which ties him with Bob - and a tie goes to whoever was there
        # first (stat_rank breaks ties by entity id, the way the listing does), so he is third of three
        self.assertEqual(self.ranks("player_connect")[C], 3)

        await self.c.push_events(death(3, C, B), death(4, C, B), death(5, C, B))
        await self.server.flush()
        await self.server.player_manager.remove_player(C)
        leaves = self.ranks("player_disconnect")
        self.assertEqual(list(leaves), [C])
        self.assertEqual(leaves[C], 1)                         # three kills later he leaves as the best of them

    async def test_rank_is_zero_when_the_players_have_nothing_to_be_ranked_by(self):
        """0 is "no rank", which is what a notification tests before printing one."""
        for definition in self.server.entity_manager.player_entity_type.stats.values():
            definition.is_leaderboard = definition.is_main = False      # a main stat is always rankable
        await self.c.connect_player(C, "Carl", userid=13)
        self.assertEqual(self.ranks("player_connect")[C], 0)

    async def test_bad_events_are_reported_but_do_not_stop_the_batch(self):
        r = await self.c.push_events(
            {"name": "nope", "seq": 1, "data": {}},
            {"name": "player_hurt", "seq": 2, "data": {"attacker": A, "victim": B, "hitgroup": "1"}},     # missing required 'damage'
            death(3, A, B),
        )
        self.assertEqual(r["data"]["processed"], 1)
        self.assertEqual([e["seq"] for e in r["data"]["errors"]], [1, 2])

    async def test_derived_stat_and_config_in_expressions(self):
        await self.add_ze_rules()
        await self.c.push_events({"name": "player_hurt", "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 600}},
                                 {"name": "player_hurt", "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 600}})
        reply = await self.c.get_entity("player", A)
        self.assertEqual(reply["data"]["stats"]["damage_total"], 1200)
        self.assertEqual(reply["data"]["stats"]["damage_points"], 1)     # 1200 // 1000 * 1
        # a per-server config override changes the derived value without touching the stat
        self.server.config.set_override("css_zescape.human_damage_required", 400)
        reply = await self.c.get_entity("player", A)
        self.assertEqual(reply["data"]["stats"]["damage_points"], 3)

    async def test_max_clamp_from_config(self):
        await self.add_ze_rules()
        events = [{"name": "player_infect", "data": {"attacker": A, "victim": B}} for _ in range(20)]
        await self.c.push_events(*events)                                # 20 * 2 = 40, capped at 25
        self.assertEqual(self.stat("player", A, "infect_points"), 25)

    async def test_a_config_formula_is_worked_out_on_each_event(self):
        """#294: a config value that is an expression gives what it works out to in the rule that reads it."""
        await self.add_ze_rules()
        self.server.config.set_override("css_zescape.zombie_infect_points_normal", "5 if event.mother else 1")
        await self.c.push_events({"name": "player_infect", "data": {"attacker": A, "victim": B, "mother": True}},
                                 {"name": "player_infect", "data": {"attacker": A, "victim": B}})
        self.assertEqual(self.stat("player", A, "infect_points"), 6)

    async def test_server_is_an_entity_with_its_own_stats(self):
        await self.c.push_events({"name": "round_end", "data": {"winner": "humans"}}, {"name": "round_end", "data": {}})
        self.assertEqual(self.server.entity.get_stat_value("rounds_played"), 2)

    async def test_bot_events_and_bot_player_entities_are_independent(self):
        await self.c.connect_player("BOT", "Bot", userid=99, bot=True)
        await self.c.push_events({"name": "player_death", "data": {"attacker": 99, "victim": A, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", A, "deaths"), 0)

        self.server.config.set_overrides({"IncludeBotsInvoled": True})
        await self.c.push_events({"name": "player_death", "data": {"attacker": 99, "victim": A, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", A, "deaths"), 1)
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname("BOT"))

        self.server.config.set_overrides({"IncludeBotsPlayers": True, "IncludeBotsInvoled": False})
        await self.server.player_manager.remove_player("BOT")
        await self.c.connect_player("BOT", "Bot", userid=99, bot=True)
        self.assertIsNotNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname("BOT"))
        await self.c.push_events({"name": "player_death", "data": {"attacker": 99, "victim": A, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", A, "deaths"), 1)

        self.server.config.set_overrides({"IncludeBotsPlayers": True, "IncludeBotsInvoled": True})
        await self.c.push_events({"name": "player_death", "data": {"attacker": 99, "victim": A, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", A, "deaths"), 2)

    async def test_bots_already_connected_are_adopted_when_include_bots_is_turned_on(self):
        """Issue #95: the setting may change mid-map, and the bots on it must not need a daemon restart."""
        await self.c.connect_player("BOT", "Bot", userid=99, bot=True)
        players = self.server.entity_manager.player_entity_type
        self.assertIsNone(players.get_entity_by_targetname("BOT"))          # nothing is counting it yet

        self.server.config.set_overrides({"IncludeBotsPlayers": True, "IncludeBotsInvoled": True})
        await self.c.push_events({"name": "player_death", "data": {"attacker": A, "victim": 99, "weapon": "ak47"}})

        bot = players.get_entity_by_targetname("BOT")
        self.assertIsNotNone(bot)                                            # the entity exists now, no restart
        self.assertIs(self.server.player_manager.find("BOT").player, bot)    # and the session points at it
        self.assertEqual(bot.get_stat_value("deaths"), 1)                    # so the kill resolved its victim
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_an_event_does_not_call_adopt_bots_when_no_bot_waits_for_an_entity(self):
        """#264: the event path checks a flag first, so a server with nothing to adopt never awaits adopt_bots."""
        manager = self.server.player_manager
        calls = []
        original = manager.adopt_bots

        async def counting():
            calls.append(1)
            return await original()

        manager.adopt_bots = counting
        try:
            self.assertFalse(manager.has_bots_to_adopt)
            await self.c.push_events(death(1, A, B))
            self.assertEqual(calls, [])

            await self.c.connect_player("BOT", "Bot", userid=99, bot=True)   # IncludeBotsPlayers is off
            self.assertTrue(manager.has_bots_to_adopt)
            before = len(calls)
            await self.c.push_events(death(2, A, B))
            self.assertEqual(len(calls), before + 1)                         # waiting for the setting

            self.server.config.set_overrides({"IncludeBotsPlayers": True, "IncludeBotsInvoled": True})
            await self.c.push_events(death(3, A, B))
            self.assertFalse(manager.has_bots_to_adopt)                      # adopted: the flag is down again
            before = len(calls)
            await self.c.push_events(death(4, A, B))
            self.assertEqual(len(calls), before)
        finally:
            manager.adopt_bots = original

    async def test_legacy_include_bots_override_enables_both_options(self):
        self.server.config.set_overrides({"IncludeBots": True})
        await self.c.connect_player("BOT", "Bot", userid=99, bot=True)
        await self.c.push_events({"name": "player_death", "data": {"attacker": 99, "victim": A, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", A, "deaths"), 1)
        self.assertIsNotNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname("BOT"))

    async def test_disable_and_min_players(self):
        self.server.config.set_overrides({"Disable": True})
        await self.c.push_events(death(1, A, B))
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).stats.get("kills"))
        self.server.config.set_overrides({"MinPlayers": 5})              # only 2 humans online
        await self.c.push_events(death(2, A, B))
        self.assertEqual(self.stat("player", A, "kills"), 0)
        self.assertEqual(len(self.logged(self.server.event_buffer)), 1)  # still logged, just no stats
        self.server.config.set_overrides({})
        await self.c.push_events(death(3, A, B))
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_trigger_returns_the_changes(self):
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B, "weapon": "m4a1"}}})
        changes = {(c["target_name"], c["stat_key"]): c["new"] for c in r["data"]["changes"]}
        self.assertEqual(changes[(A, "kills")], 1)
        self.assertEqual(changes[(B, "deaths")], 1)

    async def test_push_entity_stat_and_server_info(self):
        r = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "points", "display_name": "Points",
            "value_config": {"type": "int", "initial": 0, "max": 10}}}})
        self.assertTrue(r["success"], r)
        r = await self.c.request({"method": "push", "push": {"type": "entity_stat", "entity_type": "player",
                                  "target_name": A, "stat_key": "points", "operation": "increment", "value": 7}})
        self.assertEqual(r["data"], {"old": 0, "new": 7})
        r = await self.c.request({"method": "push", "push": {"type": "entity_stat", "entity_type": "player",
                                  "target_name": A, "stat_key": "points", "operation": "increment", "value": 7}})
        self.assertEqual(r["data"]["new"], 10)                           # clamped by "max": 10
        r = await self.c.request({"method": "push", "push": {"type": "entity_stat", "entity_type": "player",
                                  "target_name": A, "stat_key": "points", "operation": "multiply", "value": 1}})
        self.assertFalse(r["success"])
        r = await self.c.request({"method": "push", "push": {"type": "server", "server": {"map": "ze_test", "max_players": 64}}})
        self.assertTrue(r["success"])
        self.assertEqual(self.server.max_players_count, 64)
        info = await self.c.request({"method": "get", "get": {"type": "server"}})
        self.assertEqual(info["data"]["players"], 2)

    async def test_no_ack_means_no_reply(self):
        await self.c.send({"method": "push", "ack": False, "push": {"type": "event", "events": [death(1, A, B)]}})
        pong = await self.c.request({"method": "ping"})                 # the next reply belongs to the ping
        self.assertTrue(pong["success"])
        self.assertEqual(self.stat("player", A, "kills"), 1)


class PersistenceTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

    async def test_flush_writes_stats_events_participants_and_seq(self):
        await self.c.push_events(death(1, A, B), death(2, A, B))
        written = await self.server.flush()
        self.assertGreater(written, 0)
        death_events = self.logged(self.repo.events)
        self.assertEqual(len(death_events), 2)
        self.assertEqual(len(self.repo.events), 4)                      # + the two built-in player_connect events
        death_ids = {e["id"] for e in death_events}
        # the pack's player_death also names the map, which is unset: no map participant. It names the server
        # (srv) too, which is the event row's own server_id and is not written again (#265)
        self.assertEqual({role for eid, role, _ in self.repo.participants if eid in death_ids},
                         {"attacker", "victim", "weapon"})
        self.assertEqual(self.repo.servers[0]["last_event_seq"], 2)
        self.assertEqual(await self.server.flush(), 0)                    # nothing dirty any more -> nothing written

    async def test_stats_are_reloaded_after_a_restart(self):
        await self.c.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()
        handler2 = await self.make_handler(self.repo)
        server2 = handler2.server_manager.get_server_by_id(1)
        entity = await server2.entity_manager.get_or_create_entity("player", A)   # lazy load from the "database"
        self.assertEqual(entity.get_stat_value("kills"), 2)
        self.assertEqual(entity.get_stat_value("skill"), 1009)
        self.assertEqual(server2.last_seq, 2)

    async def test_a_failed_flush_loses_nothing(self):
        await self.c.push_events(death(1, A, B))
        good_write = self.repo.write_batch
        self.repo.write_batch = lambda batch: (_ for _ in ()).throw(RuntimeError("database is down"))
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = good_write                              # database is back
        written = await self.server.flush()
        self.assertGreater(written, 0)
        self.assertEqual(len(self.logged(self.repo.events)), 1)         # written once, not zero, not twice
        self.assertEqual(len(self.repo.events), 3)                      # (+ the two player_connect events)
        self.assertEqual(self.repo.stat_values and any(v.get("value_int") == 1 for v in self.repo.stat_values.values()), True)

    async def test_disconnect_flushes_and_aliases_are_recorded(self):
        await self.c.push_events(death(1, A, B))
        await self.c.close()
        for _ in range(50):                                             # wait for the server side cleanup
            if not self.server.is_online:
                break
            await asyncio.sleep(0.05)
        self.assertFalse(self.server.is_online)
        self.assertEqual(self.server.player_manager.sessions, {})
        self.assertGreater(len(self.repo.events), 0)                    # flushed by disconnect()
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)
        names = {k[2] for k in self.repo.changes if k[1] == "name"}
        ips = {k[2] for k in self.repo.changes if k[1] == "ip"}
        self.assertEqual(names, {"Alice", "Bob"})
        self.assertEqual(ips, {"1.2.3.4"})                              # "1.2.3.4:27005" -> port stripped

    async def test_leaderboard_orders_numerically(self):
        await self.c.connect_player(C, "Carl", userid=13)
        for seq in range(1, 11):                                        # A gets 10 kills, B only 9: '9' > '10' as text!
            await self.c.push_events(death(seq, A, C))
        for seq in range(11, 20):
            await self.c.push_events(death(seq, B, C))
        r = await self.c.request({"method": "get", "get": {"type": "leaderboard", "entity_type": "player",
                                                           "stat_key": "kills", "limit": 5}})
        rows = r["data"]["rows"]
        self.assertEqual([(x["target_name"], x["value"]) for x in rows[:2]], [(A, 10), (B, 9)])


class SecurityTests(IntegrationBase):
    async def test_untrackable_ids_are_rejected(self):
        c = await self.client()
        r = await c.connect_player("STEAM_ID_PENDING", "x")
        self.assertEqual(r["data"]["accepted"], 0)

    async def test_rate_limit(self):
        self.handler.server.max_per_second = 3
        c = await self.client()
        replies = [await c.request({"method": "ping"}) for _ in range(6)]
        self.assertTrue(any(not r["success"] for r in replies))


if __name__ == "__main__":
    unittest.main()
