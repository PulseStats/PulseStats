"""
#737: humans Steam never validates, and the server's UnvalidatedPlayers.

The core asks the daemon about a human still without a validated SteamID 10 seconds after joining (an
`unvalidated` player push); the daemon answers with the id their events go by, from the server's setting:
  * 1 (default), IP match: the one player of the server whose last address is theirs, not hidden, validated in
    the last 30 days, online nowhere, and not contradicted by the id the client announced - offered, then a
    session as that player once the core takes it (a `connect` with the identity), which never rewrites their
    profile nor their last_seen;
  * 2, counted around: `ANON_<userid>`, no player, no session; the events count for the others they name, the
    rules reading a stand-in where that player would be;
  * 3, unvalidated id: offered, then a session as the SteamID64 their client gave, never a hidden player's;
  * 0: ignored, as before.
Steam validating them later is a `validated` push (the same account: the visit goes on) or, for another account,
a disconnect of the fallback id and the connect of the real one.

Addresses are documentation ranges (192.0.2.0/24, 198.51.100.0/24), the SteamIDs the test ones of the suite.
"""
import time
from datetime import timedelta

import logging

from pulsestats.core.Config import Config
from pulsestats.player.PlayerManager import IP_MATCH_MAX_AGE_DAYS, OFFER_SECONDS
from pulsestats.utils.common import hash_token, utcnow
from tests.MemoryRepository import MemoryRepository
from tests.packs import load_pack, pack_tests, start_pack_server
from tests.test_integration import A, B, C, FakeGameServer, IntegrationBase, death
from tests.test_pack_scenarios import aliases, substitute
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

    async def ask(self, userid=31, name="Newcomer", ip=f"{HOME}:27005", take=True, **extra):
        """
        The core's question about a client Steam has not validated, then - `take` - what it does with an offered id:
        a `connect` with that identity (self.taken is the daemon's reply to it).
        """
        info = {"userid": userid, "name": name, **extra}
        if ip is not None:
            info["ip"] = ip
        reply = await self.c.request(player_push("unvalidated", **info))
        self.assertTrue(reply["success"], reply)
        data = reply["data"]
        self.taken = None
        if take and data.get("identity") in ("ip_match", "unvalidated"):
            self.taken = await self.take(data, userid, name, ip)
        return data

    async def take(self, data, userid, name="Newcomer", ip=f"{HOME}:27005"):
        connect = {"unique_id": data["unique_id"], "name": name, "userid": userid, "identity": data["identity"]}
        if ip is not None:
            connect["ip"] = ip
        reply = await self.c.request(player_push("connect", **connect))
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
        # an offer: nothing is open until the core takes it
        self.assertEqual(data, {"accepted": 1, "mode": 1, "identity": "ip_match", "unique_id": P, "online": 2})
        self.assertEqual((self.taken["accepted"], self.taken["online"]), (1, 3))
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


H = "76561198000000043"         # a player who hid their profile


class GuessedVisitTests(UnvalidatedBase):
    """What an IP match does to the player it names, after review: nothing that keeps them "seen" or lets it be them."""

    async def test_the_guess_never_renews_the_window_it_is_judged_by(self):
        await self.visit(P, HOME, 21)
        validated = utcnow() - timedelta(days=IP_MATCH_MAX_AGE_DAYS - 1)
        self.profile(P)["last_seen"] = validated
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(P).last_seen = validated
        self.assertEqual((await self.ask(userid=31))["identity"], "ip_match")
        await self.c.push_events(death(1, P, A))
        await self.c.request(player_push("disconnect", unique_id=P))
        # their last validated visit, 29 days ago, is still what last_seen says, in the database and in memory
        self.assertEqual(self.profile(P)["last_seen"], validated)
        self.assertEqual(self.server.entity_manager.player_entity_type.get_entity_by_targetname(P).last_seen, validated)
        # so two days later the address is somebody else's
        self.profile(P)["last_seen"] = utcnow() - timedelta(days=IP_MATCH_MAX_AGE_DAYS + 1)
        self.assertEqual((await self.ask(userid=32))["reason"], "stale")

    async def test_a_guessed_visit_keeps_nobody_ranked_or_active(self):
        await self.visit(P, HOME, 21)
        self.server.config.set_override("RankingInactiveDays", 20)
        away = utcnow() - timedelta(days=25)
        self.profile(P)["last_seen"] = away
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(P).last_seen = away
        await self.ask(userid=31)
        manager = self.server.player_manager
        self.assertTrue(manager.is_online(P))
        self.assertTrue(manager.is_guessed(P))            # what the panel's activity reads instead of "online"
        entity = self.server.entity_manager.player_entity_type.get_entity_by_targetname(P)
        self.assertFalse(self.server.ranking_rules().keeps(P, entity.last_seen))
        await self.c.request(player_push("disconnect", unique_id=P))
        self.assertFalse(self.server.ranking_rules().keeps(P, entity.last_seen))
        self.assertFalse(manager.is_guessed(A))

    async def test_an_announced_id_of_another_account_is_never_attached(self):
        await self.visit(P, HOME, 21)
        # a sibling on the owner's network whose own SteamID the engine has, unchecked: not the owner
        self.assertEqual((await self.ask(userid=31, steamid=Q))["reason"], "other_account")
        self.assertNotIn(P, self.server.player_manager.sessions)
        # the owner's own id, or none at all (or not a SteamID64): the address decides, as before
        self.assertEqual((await self.ask(userid=32, steamid=P))["unique_id"], P)
        await self.c.request(player_push("disconnect", unique_id=P))
        self.assertEqual((await self.ask(userid=33))["unique_id"], P)
        await self.c.request(player_push("disconnect", unique_id=P))
        for pending in ("STEAM_ID_PENDING", "STEAM_ID_LAN", "BOT", "0"):
            self.assertEqual((await self.ask(userid=34, steamid=pending))["unique_id"], P, pending)
            await self.c.request(player_push("disconnect", unique_id=P))
        # never the identity: the announced id of an address with no owner is still nobody
        self.assertEqual((await self.ask(userid=35, ip="192.0.2.99", steamid=Q))["reason"], "no_match")
        self.assertIsNone(self.server.entity_manager.player_entity_type.get_entity_by_targetname(Q))

    async def test_the_owner_online_on_another_server_means_somebody_else(self):
        await self.visit(P, HOME, 21)
        servers = self.handler.server_manager.servers
        other = type("Other", (), {})()
        other.player_manager = type("Manager", (), {"sessions": {P: object()}})()
        servers[99] = other
        try:
            self.assertEqual((await self.ask(userid=31))["reason"], "online")
            # nor can an offer made before they joined there be taken after
            del other.player_manager.sessions[P]
            data = await self.ask(userid=32, take=False)
            other.player_manager.sessions[P] = object()
            self.assertEqual((await self.take(data, 32))["accepted"], 0)
        finally:
            del servers[99]
        self.assertNotIn(P, self.server.player_manager.sessions)

    async def test_the_bots_of_an_address_are_left_out_before_the_limit(self):
        await self.visit(P, HOME, 21)
        em = self.server.entity_manager
        for name in ("BOT_Ann", "BOT_Ben"):
            bot = await em.get_or_create_entity(em.player_entity_type, name, create=True)
            self.repo.upsert_player_profile(bot.id, name, HOME)
        self.assertEqual([row["target_name"] for row in self.repo.players_with_ip(em.player_entity_type.id, HOME, 2)],
                         [P])
        self.assertEqual((await self.ask(userid=31))["unique_id"], P)

    async def test_a_validation_during_the_question_counts_one_connection(self):
        await self.visit(P, HOME, 21)
        before = self.stat("player", P, "connections")
        data = await self.ask(userid=31, take=False)
        self.assertEqual(data["identity"], "ip_match")
        self.assertNotIn(P, self.server.player_manager.sessions)       # an offer opens nothing
        # Steam validates them before the reply reaches the core: it announces them as who they are, and never
        # takes the offer (and a late take is refused: the offer went with the validated connect)
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=31))
        self.assertEqual((await self.take(data, 31))["accepted"], 0)
        self.assertEqual(self.stat("player", P, "connections") - before, 1)
        self.assertEqual([row["identified_by"] for row in self.sessions_of(P)], [None, None])
        self.assertEqual(self.server.player_manager.sessions[P].identity, "steam")

    async def test_an_offer_is_taken_once_by_its_own_client_in_time(self):
        await self.visit(P, HOME, 21)
        manager = self.server.player_manager
        # no question asked: a connect that claims an identity opens nothing
        refused = await self.c.request(player_push("connect", unique_id=P, name="x", userid=31, identity="ip_match"))
        self.assertEqual(refused["data"]["accepted"], 0)
        data = await self.ask(userid=31, take=False)
        self.assertEqual((await self.take(data, 32))["accepted"], 0)                       # another client
        self.assertEqual((await self.take({**data, "identity": "unvalidated"}, 31))["accepted"], 0)
        data = await self.ask(userid=31, take=False)
        self.assertEqual((await self.take({**data, "unique_id": Q}, 31))["accepted"], 0)   # another id
        data = await self.ask(userid=31, take=False)
        manager._offers[31] = (*manager._offers[31][:3], time.monotonic() - OFFER_SECONDS - 1)
        self.assertEqual((await self.take(data, 31))["accepted"], 0)                       # too late
        data = await self.ask(userid=31, take=False)
        self.mode(3)
        self.assertEqual((await self.take(data, 31))["accepted"], 0)                       # the setting changed
        self.mode(1)
        data = await self.ask(userid=31, take=False)
        self.assertEqual((await self.take(data, 31))["accepted"], 1)
        self.assertEqual((await self.take(data, 31))["accepted"], 0)                       # once
        self.assertEqual(manager.sessions[P].identity, "ip_match")

    async def test_two_clients_of_one_address_only_the_first_is_the_owner(self):
        await self.visit(P, HOME, 21)
        self.assertEqual((await self.ask(userid=31))["identity"], "ip_match")
        self.assertEqual((await self.ask(userid=32))["reason"], "online")
        # the owner joins: the guess is replaced, and its userid no longer finds the owner
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        self.assertIsNone(self.server.player_manager.find(31))
        self.assertEqual(self.server.player_manager.find(21).identity, "steam")

    async def test_documented_a_guess_plays_as_the_owner(self):
        # what the docs say plainly: the owner's skill moves (SkillMode 1) and the chat lines name the owner
        await self.visit(P, HOME, 21, name="Pat")
        self.server.config.set_override("SkillMode", 1)
        before = self.stat("player", P, "skill")
        await self.ask(userid=31, name="Stranger")
        reply = await self.c.push_events(*[death(i, A, 31) for i in range(1, 6)])
        self.assertEqual(self.stat("player", P, "deaths"), 5)
        self.assertLess(self.stat("player", P, "skill"), before)
        messages = [n["message"] for r in reply["data"]["reports"] for n in r.get("notifications") or []]
        self.assertTrue(any("Pat" in m for m in messages), messages)
        self.assertFalse([m for m in messages if "Stranger" in m], messages)


class SelfViewerTests(UnvalidatedBase):
    """Whoever a client is counted as without Steam's word, the daemon never takes them for that player themself."""

    async def hide_while_guessed(self):
        # the owner hid their profile (from the website, say) while a guess plays under their id
        await self.visit(P, HOME, 21)
        await self.ask(userid=31)
        entity = self.server.entity_manager.player_entity_type.get_entity_by_targetname(P)
        entity.hide_profile = entity.hide_rank = True
        self.profile(P)["hide_profile"] = self.profile(P)["hide_rank"] = True

    async def test_a_guessed_session_never_reads_a_hidden_profile_as_its_own(self):
        await self.hide_while_guessed()
        self.assertFalse((await self.c.get_entity("player", P, viewer_id=P))["success"])
        rank = await self.c.request({"method": "get", "get": {"type": "rank", "entity_type": "player",
                                                              "target_name": P, "viewer_id": P}})
        self.assertFalse(rank["success"], rank)
        # an admin still can, and the owner validated can
        self.assertTrue((await self.c.get_entity("player", P, viewer_id=A, admin=True))["success"])
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        own = await self.c.get_entity("player", P, viewer_id=P)
        self.assertTrue(own["success"], own)
        self.assertIn("privacy", own["data"])

    async def test_a_guessed_session_gets_no_privacy_and_no_own_row(self):
        await self.visit(P, HOME, 21)
        await self.ask(userid=31)
        reply = await self.c.get_entity("player", P, viewer_id=P)
        self.assertTrue(reply["success"], reply)
        self.assertNotIn("privacy", reply["data"])
        # nor can it change the player's settings
        refused = await self.c.set_player_privacy(P, True, True)
        self.assertEqual(refused["data"]["accepted"], 0, refused)
        self.assertFalse(self.profile(P)["hide_rank"])

    async def test_an_anonymous_name_is_never_a_viewer(self):
        self.mode(2)
        anon = (await self.ask(userid=31, ip=None))["unique_id"]
        reply = await self.c.get_entity("player", A, viewer_id=anon)
        self.assertTrue(reply["success"], reply)
        self.assertNotIn("privacy", reply["data"])


class ReviewedUnvalidatedIdTests(UnvalidatedBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.c.request(player_push("connect", unique_id=H, name="Hidden", ip="192.0.2.50", userid=25))
        await self.c.set_player_privacy(H, True, True)
        await self.c.request(player_push("disconnect", unique_id=H))
        self.mode(3)

    async def test_a_hidden_player_is_never_claimed(self):
        data = await self.ask(userid=31, name="Claimer", steamid=H, ip=None)
        self.assertEqual((data["accepted"], data["reason"]), (0, "hidden"))
        self.assertNotIn(H, self.server.player_manager.sessions)
        # a connect that claims it without the question opens nothing either
        refused = await self.c.request(player_push("connect", unique_id=H, name="x", userid=31, identity="unvalidated"))
        self.assertEqual(refused["data"]["accepted"], 0)

    async def test_an_unvalidated_session_is_never_the_player_themself(self):
        await self.visit(C, HOME, 23, name="Carol")
        await self.ask(userid=31, name="Claimer", steamid=C, ip=None)
        self.assertEqual(self.server.player_manager.sessions[C].identity, "unvalidated")
        reply = await self.c.get_entity("player", C, viewer_id=C)
        self.assertNotIn("privacy", reply["data"])

    async def test_documented_every_invented_id_is_a_profile(self):
        # the mode 3 warning in the docs: each id a client invents is a player of the server
        before = len(self.repo.players)
        for i in range(3):
            await self.ask(userid=40 + i, name=f"farm{i}", steamid=f"7656119800000{1000 + i}", ip=None)
        self.assertEqual(len(self.repo.players), before + 3)


class SecondReviewTests(UnvalidatedBase):
    """The second review of #763: an offer's setting, the identity of a connect, a known id with no profile."""

    async def test_an_offer_is_not_taken_after_the_setting_changed_and_came_back(self):
        await self.visit(P, HOME, 21)
        data = await self.ask(userid=31, take=False)
        self.mode(3)
        self.mode(1)                            # the same value as the offer's, but not the same setting
        self.assertEqual((await self.take(data, 31))["accepted"], 0)
        self.assertNotIn(P, self.server.player_manager.sessions)
        # asked again under the value it has now: taken
        data = await self.ask(userid=31, take=False)
        self.assertEqual((await self.take(data, 31))["accepted"], 1)

    async def test_an_unknown_identity_never_opens_a_validated_session(self):
        await self.visit(P, HOME, 21)
        for identity in ("IP_MATCH", "anonymous", "Steam", "", 5, True, ["ip_match"]):
            reply = await self.c.request(player_push("connect", unique_id=P, name="Pat", userid=31, identity=identity))
            self.assertEqual(reply["data"]["accepted"], 0, (identity, reply))
            self.assertNotIn(P, self.server.player_manager.sessions, identity)
        # no identity, null or "steam": a validated connect, as before
        for identity in (None, "steam"):
            reply = await self.c.request(player_push("connect", unique_id=P, name="Pat", userid=21, identity=identity))
            self.assertEqual(reply["data"]["accepted"], 1, (identity, reply))
            self.assertEqual(self.server.player_manager.sessions[P].identity, "steam")
            await self.c.request(player_push("disconnect", unique_id=P))

    async def test_an_unvalidated_id_never_names_a_known_player_without_a_profile(self):
        # a late event made Q an entity of this server, with no profile row: a real player who has not played here
        await self.c.push_events(death(1, A, Q))
        entity = self.server.entity_manager.player_entity_type.get_entity_by_targetname(Q)
        self.assertNotIn(entity.id, self.repo.players)
        self.mode(3)
        self.assertEqual((await self.ask(userid=31, name="Claimer", steamid=Q, ip=None))["identity"], "unvalidated")
        self.assertEqual(self.server.player_manager.sessions[Q].identity, "unvalidated")
        self.assertNotIn(entity.id, self.repo.players)              # no row, so no client-chosen name on it
        self.assertNotEqual(entity.current_name, "Claimer")
        # Steam validating them as Q writes the row, with the name Steam vouches for
        await self.c.request(player_push("validated", unique_id=Q))
        self.assertEqual(self.repo.players[entity.id]["current_name"], "Claimer")


class CrossServerTests(UnvalidatedBase):
    """A guess on this server, and the player it named connecting validated on another server of the daemon."""

    async def asyncSetUp(self):
        self.repo = MemoryRepository()
        self.repo.servers.append({**self.repo.servers[0], "id": 2, "token_hash": hash_token("second-token"),
                                  "name": "Second server", "short_name": "test2", "port": 27016})
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.clients = []
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        self.second = await self.client(token="second-token")

    async def test_the_owner_validated_elsewhere_ends_the_guess_here(self):
        await self.visit(P, HOME, 21)
        self.assertEqual((await self.ask(userid=31))["identity"], "ip_match")
        await self.c.push_events(death(1, 31, A))
        self.assertEqual(self.stat("player", P, "kills"), 1)
        reply = await self.second.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        self.assertNotIn(P, self.server.player_manager.sessions)
        self.assertEqual(self.handler.server_manager.get_server_by_id(2).player_manager.sessions[P].identity, "steam")
        self.assertTrue(all(row["disconnected_at"] is not None for row in self.sessions_of(P)
                            if row["server_id"] == 1))
        # the client here still uses that id until it leaves: by id or by userid, nothing is credited to the owner
        await self.c.push_events(death(2, P, A), death(3, 31, B))
        self.assertEqual(self.stat("player", P, "kills"), 1)
        # the owner playing here validated later is them again
        await self.second.request(player_push("disconnect", unique_id=P))
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=22))
        await self.c.push_events(death(4, P, A))
        self.assertEqual(self.stat("player", P, "kills"), 2)

    async def test_a_validated_session_elsewhere_is_left_alone(self):
        await self.c.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        await self.second.request(player_push("connect", unique_id=P, name="Pat", ip=HOME, userid=21))
        self.assertEqual(self.server.player_manager.sessions[P].identity, "steam")
        self.assertFalse(self.server.player_manager.is_released(P))


class _Warnings(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(f"{record.name}: {record.getMessage()}")


class AnonymousThroughThePacksTests(UnvalidatedBase):
    """Every scenario of the shipped packs, played with UnvalidatedPlayers 2 and anonymous players in it."""

    async def asyncSetUp(self):
        pass

    async def run_pack(self, pack_name, replace_all):
        pack = load_pack(pack_name)
        tests = pack_tests(pack)
        bad = []
        for scenario in tests.get("scenarios") or []:
            names = aliases(scenario)
            config = {**(tests.get("config") or {}), **(scenario.get("config") or {}), "UnvalidatedPlayers": 2}
            handler, repo = await start_pack_server(pack, config)
            client = await FakeGameServer.connect(handler.server.bound_port)
            grab = _Warnings()
            warnings = grab.lines
            logging.getLogger().addHandler(grab)
            try:
                logging.getLogger("EventManager").warning("self-check")      # the warnings do reach the handler
                self.assertEqual(warnings.pop(), "EventManager: self-check")
                server = handler.server_manager.get_server_by_id(1)
                for index, (alias, name) in enumerate((scenario.get("players") or {}).items()):
                    userid = 11 + index
                    if index == 0 or replace_all:
                        reply = await client.request(player_push("unvalidated", userid=userid, name=name))
                        self.assertEqual(reply["data"]["accepted"], 1, reply)
                        names[f"${alias}"] = reply["data"]["unique_id"]
                    else:
                        await client.connect_player(names[f"${alias}"], name, userid=userid)
                seq, errors = 0, []
                for step in substitute(scenario.get("steps") or [], names):
                    if "push" in step:
                        reply = await client.request({"method": "push", "push": step["push"]})
                        if not reply["success"]:
                            errors.append(reply)
                        continue
                    seq += 1
                    reply = await client.push_events({"name": step["event"], "seq": seq, "data": step.get("data") or {}})
                    if not reply["success"] or reply["data"]["errors"]:
                        errors.append(reply)
                await server.flush()
                cached = [t for et in server.entity_manager.entity_types.values() for t in list(et.entities)
                          if isinstance(t, str) and t.upper().startswith("ANON_")]
                rows = [key for key in repo.entities if isinstance(key[1], str) and key[1].upper().startswith("ANON_")]
                if errors or warnings or cached or rows:
                    bad.append({"scenario": scenario["name"], "errors": errors[:2], "warnings": warnings[:4],
                                "cached": cached, "rows": rows})
            finally:
                logging.getLogger().removeHandler(grab)
                await client.close()
                await handler.shutdown()
        self.assertEqual(bad, [])

    async def test_css_default(self):
        await self.run_pack("css_default.json", False)
        await self.run_pack("css_default.json", True)

    async def test_css_ze(self):
        await self.run_pack("css_ze.json", False)
        await self.run_pack("css_ze.json", True)

    async def test_css_zombie(self):
        await self.run_pack("css_zombie.json", False)
        await self.run_pack("css_zombie.json", True)


class WebTests(WebBase):
    async def test_a_session_says_how_the_player_was_counted(self):
        game = await self.client()
        self.repo.server_config.setdefault(1, {})["UnvalidatedPlayers"] = 3
        self.server.config.set_overrides(dict(self.repo.server_config[1]))
        reply = await game.request(player_push("unvalidated", userid=31, name="Quinn", steamid=Q))
        self.assertEqual(reply["data"]["accepted"], 1, reply)
        taken = await game.request(player_push("connect", unique_id=Q, name="Quinn", userid=31, identity="unvalidated"))
        self.assertEqual(taken["data"]["accepted"], 1, taken)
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
