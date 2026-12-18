"""
#737: humans Steam never validates, and the server's UnvalidatedPlayers.

The core asks the daemon about a human still without a validated SteamID 10 seconds after joining (an
`unvalidated` player push); the daemon answers with the id their events go by, from the server's setting:
  * 1 (default), IP match: the one player of the server whose last address is theirs, not hidden, seen in the
    last 30 days and not online - a session as that player, which never rewrites their profile;
  * 2, counted around: `ANON_<userid>`, no player, no session; the events count for the others they name, the
    rules reading a stand-in where that player would be;
  * 3, unvalidated id: a session as the SteamID64 their client gave;
  * 0: ignored, as before.
Steam validating them later is a `validated` push (the same account: the visit goes on) or, for another account,
a disconnect of the fallback id and the connect of the real one.

Addresses are documentation ranges (192.0.2.0/24, 198.51.100.0/24), the SteamIDs the test ones of the suite.
"""
import time
from datetime import timedelta

from pulsestats.core.Config import Config
from pulsestats.player.PlayerManager import IP_MATCH_MAX_AGE_DAYS
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, C, IntegrationBase, death
from tests.test_ranking_pause import marker, paused, server_push
from tests.test_web_api import WebBase


P = "76561198000000041"         # the player an address belongs to
Q = "76561198000000042"         # another account
HOME = "192.0.2.10"
SHARED = "198.51.100.20"


def player_push(action, **player):
    return {"method": "push", "push": {"type": "player", "action": action, "player": player}}


class UnvalidatedBase(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)

    def mode(self, value):
        self.repo.server_config.setdefault(1, {})["UnvalidatedPlayers"] = value     # what a reconnection reads
        self.server.config.set_overrides(dict(self.repo.server_config[1]))

    async def visit(self, unique_id, ip, userid, name="Pat"):
        """A Steam-validated visit that leaves `ip` as the player's last address, then the player leaves."""
        reply = await self.c.request(player_push("connect", unique_id=unique_id, name=name, ip=f"{ip}:27005", userid=userid))
        self.assertTrue(reply["success"], reply)
        await self.c.request(player_push("disconnect", unique_id=unique_id))

    async def ask(self, userid=31, name="Newcomer", ip=f"{HOME}:27005", **extra):
        info = {"userid": userid, "name": name, **extra}
        if ip is not None:
            info["ip"] = ip
        reply = await self.c.request(player_push("unvalidated", **info))
        self.assertTrue(reply["success"], reply)
        return reply["data"]

    def profile(self, unique_id):
        entity = self.server.entity_manager.player_entity_type.get_entity_by_targetname(unique_id)
        return self.repo.players[entity.id]

    def sessions_of(self, unique_id):
        entity = self.server.entity_manager.player_entity_type.get_entity_by_targetname(unique_id)
        return [row for row in self.repo.sessions.values() if row["player_id"] == entity.id]


class SettingTests(UnvalidatedBase):
    async def test_the_default_is_the_ip_match_and_the_core_is_told_in_counting(self):
        self.assertEqual(Config.flat_defaults()["ServerConfig_Default.UnvalidatedPlayers"], 1)
        self.assertEqual(self.server.player_manager.unvalidated_mode(), 1)
        self.assertEqual(self.c.hello["counting"]["unvalidated_players"], 1)
        self.mode(3)
        again = await self.client()
        self.assertEqual(again.hello["counting"]["unvalidated_players"], 3)

    async def test_a_value_out_of_range_reads_as_ignored_and_is_logged_once(self):
        self.mode(7)
        with self.assertLogs("PlayerManager", level="WARNING") as logs:
            self.assertEqual(self.server.player_manager.unvalidated_mode(), 0)
            self.assertEqual(self.server.player_manager.unvalidated_mode(), 0)
        self.assertEqual(len(logs.records), 1)
        self.mode(True)
        self.assertEqual(self.server.player_manager.unvalidated_mode(), 0)
        self.assertEqual((await self.ask())["reason"], "off")

    async def test_off_is_the_behaviour_before_the_setting(self):
        await self.visit(P, HOME, 21)
        self.mode(0)
        data = await self.ask()
        self.assertEqual((data["accepted"], data["reason"]), (0, "off"))
        self.assertNotIn(P, self.server.player_manager.sessions)

    async def test_an_unvalidated_push_names_one_player_and_never_a_bot(self):
        reply = await self.c.request({"method": "push", "push": {"type": "player", "action": "unvalidated",
                                                                  "players": [{"userid": 31}, {"userid": 32}]}})
        self.assertFalse(reply["success"])
        self.assertEqual((await self.ask(bot=True))["reason"], "bot")
        self.assertEqual((await self.ask(userid=0))["reason"], "invalid")
        self.assertEqual((await self.ask(userid=11))["reason"], "online")      # Alice's client has a session

    async def test_the_reply_never_carries_the_address_and_the_log_neither(self):
        await self.visit(P, HOME, 21)
        with self.assertLogs("PlayerManager", level="INFO") as logs:
            data = await self.ask()
        self.assertNotIn(HOME, repr(data))
        self.assertFalse([line for line in logs.output if HOME in line], logs.output)


class IpMatchTests(UnvalidatedBase):
    async def test_the_one_player_of_that_address_is_who_they_are(self):
        await self.visit(P, HOME, 21, name="Pat")
        data = await self.ask(name="Someone else")
        self.assertEqual(data, {"accepted": 1, "mode": 1, "identity": "ip_match", "unique_id": P, "online": 3})
        session = self.server.player_manager.sessions[P]
        self.assertEqual((session.identity, session.userid), ("ip_match", 31))
        self.assertEqual([row["identified_by"] for row in self.sessions_of(P)], [None, "ip_match"])
        # a guess: their profile keeps the name and the address their own visits left
        self.assertEqual((self.profile(P)["current_name"], self.profile(P)["current_ip"]), ("Pat", HOME))
        # their events are theirs, by id and by userid
        await self.c.push_events(death(1, P, A), {"name": "player_death", "seq": 2,
                                                  "data": {"attacker": 31, "victim": B, "weapon": "ak47"}})
        self.assertEqual(self.stat("player", P, "kills"), 2)

    async def test_a_shared_address_is_nobody(self):
        await self.visit(P, SHARED, 21)
        await self.visit(Q, SHARED, 22)
        data = await self.ask(ip=SHARED)
        self.assertEqual((data["accepted"], data["reason"]), (0, "ambiguous"))
        self.assertNotIn(P, self.server.player_manager.sessions)
        self.assertNotIn(Q, self.server.player_manager.sessions)

    async def test_the_player_of_that_address_online_already_means_somebody_else(self):
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        self.assertEqual((await self.ask(userid=31))["reason"], "online")
        self.assertEqual(self.server.player_manager.sessions[P].userid, 21)

    async def test_a_hidden_player_is_never_guessed(self):
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        await self.c.set_player_privacy(P, True, False)
        await self.c.request(player_push("disconnect", unique_id=P))
        self.assertEqual((await self.ask())["reason"], "hidden")

    async def test_an_old_address_is_somebody_else_now(self):
        await self.visit(P, HOME, 21)
        self.profile(P)["last_seen"] = utcnow() - timedelta(days=IP_MATCH_MAX_AGE_DAYS + 1)
        self.assertEqual((await self.ask())["reason"], "stale")
        self.profile(P)["last_seen"] = utcnow() - timedelta(days=IP_MATCH_MAX_AGE_DAYS - 1)
        self.assertEqual((await self.ask(userid=32))["identity"], "ip_match")

    async def test_no_address_or_an_unknown_one(self):
        await self.visit(P, HOME, 21)
        self.assertEqual((await self.ask(ip=None))["reason"], "no_address")
        self.assertEqual((await self.ask(ip="not an address"))["reason"], "no_address")
        self.assertEqual((await self.ask(ip="192.0.2.99"))["reason"], "no_match")

    async def test_a_guess_never_writes_the_address_the_next_guess_goes_by(self):
        await self.visit(P, HOME, 21)
        await self.ask(userid=31, ip=f"{HOME}:27005")
        await self.c.request(player_push("disconnect", unique_id=P))
        # an unvalidated id seen first from another address does not give that address to anybody
        self.mode(3)
        await self.ask(userid=32, ip="192.0.2.77", steamid=Q)
        self.assertEqual(self.profile(Q)["current_ip"], "")
        self.mode(1)
        self.assertEqual((await self.ask(userid=33, ip="192.0.2.77"))["reason"], "no_match")


class LateValidationTests(UnvalidatedBase):
    async def test_validated_as_the_same_account_the_visit_goes_on(self):
        await self.visit(P, HOME, 21, name="Pat")
        await self.ask(name="Pat (2)")
        session = self.server.player_manager.sessions[P]
        reply = await self.c.request(player_push("validated", unique_id=P))
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        self.assertIs(self.server.player_manager.sessions[P], session)       # the same session, no reconnection
        self.assertEqual(session.identity, "steam")
        self.assertEqual([row["identified_by"] for row in self.sessions_of(P)], [None, None])
        self.assertEqual(self.profile(P)["current_name"], "Pat (2)")         # Steam vouches for it now
        # twice, or for a Steam session, changes nothing
        again = await self.c.request(player_push("validated", unique_id=P))
        self.assertEqual(again["data"]["accepted"], 0)

    async def test_validated_as_another_account_the_guess_ends_and_theirs_begins(self):
        await self.visit(P, HOME, 21)
        await self.ask(userid=31)
        await self.c.push_events(death(1, P, A))
        # what the core does: the fallback session ends, then the real one is announced as a connection
        await self.c.request(player_push("disconnect", unique_id=P))
        await self.c.request(player_push("connect", unique_id=Q, name="Quinn", ip=HOME, userid=31))
        await self.c.push_events(death(2, 31, A))
        self.assertNotIn(P, self.server.player_manager.sessions)
        self.assertEqual(self.server.player_manager.sessions[Q].identity, "steam")
        self.assertEqual((self.stat("player", P, "kills"), self.stat("player", Q, "kills")), (1, 1))
        self.assertTrue(all(row["disconnected_at"] is not None for row in self.sessions_of(P)))
        self.assertEqual([row["identified_by"] for row in self.sessions_of(Q)], [None])

    async def test_the_real_player_joining_takes_their_id_back(self):
        await self.visit(P, HOME, 21)
        await self.ask(userid=31)
        # the core ends the guess first; a daemon that sees the connect anyway replaces the session
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        session = self.server.player_manager.sessions[P]
        self.assertEqual((session.identity, session.userid), ("steam", 21))


class AnonymousTests(UnvalidatedBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.mode(2)
        self.anon = (await self.ask(userid=31, name="Guest", ip=None))["unique_id"]

    async def test_no_player_no_session_but_a_name_for_their_events(self):
        self.assertEqual(self.anon, "ANON_31")
        manager = self.server.player_manager
        self.assertNotIn(self.anon, manager.sessions)
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(self.anon))
        self.assertEqual(manager.counted_count, 2)

    async def test_the_events_count_for_the_other_side(self):
        reply = await self.c.push_events(death(1, A, self.anon), death(2, self.anon, B))
        self.assertEqual(reply["data"]["errors"], [])
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertEqual(self.stat("player", B, "deaths"), 1)
        # the skill formula read a victim (a newcomer's values), exactly as for a real one
        self.assertEqual(self.stat("player", A, "skill"), 1005)
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(self.anon))
        # nothing of theirs in the event log: only the real participants
        await self.server.flush()
        ids = {entity_id for _, _, entity_id in self.repo.participants}
        names = {eid: name for (_, name), eid in self.repo.entities.items()}
        self.assertFalse([eid for eid in ids if names.get(eid, "").startswith("ANON_")])

    async def test_killed_by_them_costs_what_a_kill_by_a_newcomer_costs(self):
        self.server.config.set_override("SkillMode", 1)                   # the victim loses 3/4 of the gain
        await self.c.connect_player(C, "Carol", userid=13)
        await self.c.push_events(death(1, self.anon, A), death(2, B, C))
        # the attacker's rule ran on the stand-in for its variables only: Alice loses what Carol loses to Bob
        self.assertEqual(self.stat("player", A, "deaths"), 1)
        self.assertEqual(self.stat("player", A, "skill"), self.stat("player", C, "skill"))
        self.assertLess(self.stat("player", A, "skill"), 1000)

    async def test_the_victim_of_their_kill_is_told_what_it_cost(self):
        self.server.config.set_override("SkillMode", 1)
        with self.assertNoLogs("EventManager", level="WARNING"):
            reply = await self.c.push_events(death(1, self.anon, A))
        report = reply["data"]["reports"][0]
        # nothing of the stand-in is reported, stored or in a period: only Alice's changes
        self.assertEqual({change["target_name"] for change in report["changes"] if change["entity_type"] == "player"}, {A})
        lost = 1000 - self.stat("player", A, "skill")
        messages = {n["recipient"]: n["message"] for n in report["notifications"]}
        self.assertEqual(list(messages), ["victim"], messages)
        self.assertIn("Guest", messages["victim"])
        self.assertIn(str(lost), messages["victim"])
        # what the rules moved on the stand-in left no trace in the type's cache (nothing to flush)
        player_type = self.server.entity_manager.player_entity_type
        self.assertNotIn(self.anon, player_type.entities)
        self.assertNotIn(None, player_type.entities_by_id)

    async def test_the_messages_name_them(self):
        reply = await self.c.push_events(death(1, A, self.anon))
        messages = [n["message"] for n in reply["data"]["reports"][0]["notifications"]]
        self.assertTrue(messages and all("Guest" in message for message in messages), messages)
        self.assertEqual([n["recipient"] for n in reply["data"]["reports"][0]["notifications"]], ["attacker"])

    async def test_an_anonymous_id_is_never_a_player(self):
        refused = await self.c.request(player_push("connect", unique_id=self.anon, name="Guest", userid=31))
        self.assertEqual(refused["data"].get("accepted", 0), 0, refused)
        await self.c.request({"method": "push", "push": {"type": "entity_stat", "entity_type": "player",
                                                          "target_name": self.anon, "stat_key": "kills",
                                                          "operation": "increment", "value": 1}})
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(self.anon))

    async def test_their_last_events_still_count_after_they_left(self):
        # the core sends events and player pushes on their own: a kill can come after its victim's disconnect
        await self.c.request(player_push("disconnect", unique_id=self.anon))
        with self.assertNoLogs("EventManager", level="WARNING"):
            reply = await self.c.push_events(death(1, A, self.anon))
        self.assertEqual(reply["data"]["errors"], [])
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(self.anon))
        self.assertEqual(self.server.player_manager.anonymous_standin(self.anon).current_name, "Guest")

    async def test_another_mode_does_not_lose_the_events_played_under_this_one(self):
        self.mode(1)
        await self.c.push_events(death(1, A, self.anon))
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_only_an_anonymous_name_is_read_as_one(self):
        manager = self.server.player_manager
        self.assertIsNone(manager.anonymous_standin(A))
        self.assertIsNone(manager.anonymous_standin("ANON_x"))
        self.assertIsNone(manager.anonymous_standin(31))
        self.assertEqual(manager.anonymous_standin("ANON_99").current_name, "ANON_99")

    async def test_the_ranking_pause_counts_nothing_for_anybody(self):
        await self.c.request(server_push(ranking_paused=False))
        await self.c.push_events(death(1, A, self.anon), marker(2), paused(death(3, A, self.anon)))
        self.assertEqual(self.stat("player", A, "kills"), 1)


class UnvalidatedIdTests(UnvalidatedBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.mode(3)

    async def test_a_session_as_the_id_their_client_gave(self):
        data = await self.ask(userid=31, name="Quinn", steamid=Q)
        self.assertEqual((data["accepted"], data["identity"], data["unique_id"]), (1, "unvalidated", Q))
        self.assertEqual(self.server.player_manager.sessions[Q].identity, "unvalidated")
        self.assertEqual([row["identified_by"] for row in self.sessions_of(Q)], ["unvalidated"])
        # a first visit: a name, and no address (an unchecked id must not lend an address to an IP match)
        self.assertEqual((self.profile(Q)["current_name"], self.profile(Q)["current_ip"]), ("Quinn", ""))

    async def test_only_a_steamid64_and_never_one_already_online(self):
        self.assertEqual((await self.ask(userid=31))["reason"], "no_id")
        self.assertEqual((await self.ask(userid=31, steamid="STEAM_0:1:20"))["reason"], "no_id")
        self.assertEqual((await self.ask(userid=31, steamid="BOT_Bob"))["reason"], "no_id")
        self.assertEqual((await self.ask(userid=31, steamid=A))["reason"], "online")
        self.assertEqual(self.server.player_manager.sessions[A].userid, 11)

    async def test_an_unvalidated_id_cannot_change_a_players_profile(self):
        await self.visit(C, HOME, 23, name="Carol")
        await self.ask(userid=31, name="Impostor", steamid=C)
        await self.c.change_player_name(C, "Impostor 2")
        await self.c.set_player_privacy(C, True, True)
        self.assertEqual((self.profile(C)["current_name"], self.profile(C)["current_ip"]), ("Carol", HOME))
        self.assertFalse(self.profile(C)["hide_rank"])

    async def test_the_session_rule_context_says_how_they_were_counted(self):
        await self.ask(userid=31, steamid=Q)
        self.assertEqual(self.server.player_manager.sessions[Q].to_context(time.monotonic())["identity"], "unvalidated")
        self.assertEqual(self.server.player_manager.sessions[A].to_context(time.monotonic())["identity"], "steam")


class WebTests(WebBase):
    async def test_a_session_says_how_the_player_was_counted(self):
        game = await self.client()
        self.repo.server_config.setdefault(1, {})["UnvalidatedPlayers"] = 3
        self.server.config.set_overrides(dict(self.repo.server_config[1]))
        reply = await game.request(player_push("unvalidated", userid=31, name="Quinn", steamid=Q))
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        admin = await self.as_admin()
        response = await admin.get(f"/api/servers/test1/players/{Q}/sessions")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual([item["identity"] for item in response.json()["items"]], ["unvalidated"])

    async def test_the_panel_only_takes_a_known_mode(self):
        admin = await self.as_admin()
        game = await self.client()
        for bad in (4, -1, "1", 1.5, True):
            response = await admin.put("/api/servers/test1/config", {"values": {"UnvalidatedPlayers": bad}})
            self.assertEqual(response.status, 400, (bad, response.text))
        response = await admin.put("/api/servers/test1/config", {"values": {"UnvalidatedPlayers": 2}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.player_manager.unvalidated_mode(), 2)
        # the core is told at once, so it asks again about whoever this concerns
        await game.request({"method": "ping"})
        self.assertEqual(game.counting[-1]["unvalidated_players"], 2)
        listing = (await admin.get("/api/servers/test1/config")).json()
        self.assertIn("UnvalidatedPlayers", str(listing))
