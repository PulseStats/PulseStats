"""Tests for: settings in the database (no config.json), player sessions with AFK/spec time, periods and awards."""
import asyncio
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta
from pathlib import Path

from pulsestats.core.Config import Config, ConfigError
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from pulsestats.period.PeriodManager import window_start
from pulsestats.utils.common import utcnow
from tests.MemoryRepository import MemoryRepository
from tests.test_integration import IntegrationBase, death, A, B, C, PACK, SERVER_CONFIG, ZE_RULES

ROOT = Path(__file__).resolve().parent.parent


class ConfigTests(unittest.TestCase):
    def test_environment_is_the_bootstrap_and_overrides_settings(self):
        env = {"PULSESTATS_DB_HOST": "db", "PULSESTATS_DB_PORT": "3307", "PULSESTATS_DB_PASSWORD": "pw",
               "PULSESTATS__PulseStats__port": "27999", "PULSESTATS__PulseStats__host": "0.0.0.0",
               "PULSESTATS__CleanupTimeDays": "7"}
        config = Config.from_env(env)
        self.assertEqual((config["Database"]["host"], config["Database"]["port"], config["Database"]["password"]), ("db", 3307, "pw"))
        repo = MemoryRepository()
        repo.settings["PulseStats.port"] = 1111                      # the database says 1111 ...
        config.load_settings(repo)
        self.assertEqual(config.get("PulseStats.port"), 27999)       # ... the environment wins
        self.assertEqual(config.get("PulseStats.host"), "0.0.0.0")
        self.assertEqual(config.get("CleanupTimeDays"), 7)

    def test_missing_defaults_are_seeded_and_edits_are_kept(self):
        repo = MemoryRepository()
        repo.settings["PulseStats.FlushIntervalSeconds"] = 9          # an operator edit in the database
        config = Config.from_env({})
        config.load_settings(repo)
        self.assertEqual(config.get("PulseStats.FlushIntervalSeconds"), 9)         # edit kept, not overwritten by the default
        self.assertEqual(repo.settings["PulseStats.port"], 27132)                  # missing default inserted for the panel
        self.assertEqual(repo.settings["ServerConfig_Default.MinPlayers"], 0)
        self.assertIn("PulseStats.WhitelistedIPs", repo.settings)
        self.assertEqual(config.get("ServerConfig_Default.IncludeBotsPlayers"), False)
        self.assertEqual(config.get("ServerConfig_Default.IncludeBotsInvoled"), False)

    def test_legacy_include_bots_setting_migrates_to_both_bot_options(self):
        repo = MemoryRepository()
        repo.settings["ServerConfig_Default.IncludeBots"] = True
        Config.from_env({}).load_settings(repo)
        self.assertIs(repo.settings["ServerConfig_Default.IncludeBotsPlayers"], True)
        self.assertIs(repo.settings["ServerConfig_Default.IncludeBotsInvoled"], True)

    def test_invalid_settings_are_reported(self):
        for key, value in (("PulseStats.port", "abc"), ("PulseStats.WhitelistedIPs", "1.2.3.4"), ("Logging.level", "LOUD"),
                           ("PulseStats.FlushIntervalSeconds", 0), ("CleanupTimeDays", -1)):
            repo = MemoryRepository(); repo.settings[key] = value
            with self.assertRaises(ConfigError, msg=key):
                Config.from_env({}).load_settings(repo)

    def test_bad_environment_number(self):
        with self.assertRaises(ConfigError):
            Config.from_env({"PULSESTATS_DB_PORT": "abc"})

    def test_the_daemon_reads_its_settings_from_the_database(self):
        repo = MemoryRepository()
        repo.settings["PulseStats.FlushIntervalSeconds"] = 42
        handler = PulseStatsHandler(Config.from_env({}), repository=repo)
        self.assertEqual(handler._flush_interval_seconds, 42)


class SessionTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)

    def row(self):
        return next(iter(self.repo.sessions.values()))

    async def test_connect_opens_a_session_row(self):
        row = self.row()
        self.assertIsNone(row["disconnected_at"])
        self.assertEqual((row["server_id"], row["state"]), (1, "active"))

    async def test_the_time_on_each_team_is_counted_and_announced(self):
        """
        Issue #131: a session counted active/afk/spec and could not say how long somebody was a human and how
        long a zombie. The daemon times every span on a team - the plugin reports the change, the clock is
        here - and each span leaves as a `player_team_time` event, so a pack keeps one stat per side.
        """
        pm = self.server.player_manager
        session = pm.sessions[A]
        # the events the daemon fires itself, in order: nothing stores a built-in unless a pack asks it to
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, **kwargs):
            fired.append((name, dict(data)))
            return await original(name, data, **kwargs)

        self.server.event_manager.fire_builtin = spy

        async def team(value):
            reply = await self.c.request({"method": "push", "push": {
                "type": "info", "entity_type": "player", "target_name": A,
                "info_key": "current_team", "value": value}})
            self.assertTrue(reply["success"], reply)

        await team("ct")
        session.team_since -= 120                                       # two minutes as a CT
        await team("t")
        session.team_since -= 30                                        # then thirty seconds as a T
        await team("ct")
        session.team_since -= 10

        # the closed spans are final; the open one is counted as it runs, which is the point while they play
        self.assertEqual({team: int(value) for team, value in session.team_seconds.items()},
                         {"ct": 120, "t": 30})
        self.assertEqual(session.team_totals(time.monotonic()), {"ct": 130, "t": 30})

        spans = [data for name, data in fired if name == "player_team_time"]
        self.assertEqual([(s["team"], s["seconds"]) for s in spans], [("ct", 120), ("t", 30)])

        # leaving ends the span they are on: every team they were on is answered for, not all but the last
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                         "player": {"unique_id": A}}})
        spans = [data for name, data in fired if name == "player_team_time"]
        self.assertEqual([(s["team"], s["seconds"]) for s in spans], [("ct", 120), ("t", 30), ("ct", 10)])
        # and the disconnect says which side they finished on, for a message that wants it in one line
        left = next(data for name, data in fired if name == "player_disconnect")
        self.assertEqual((left["team"], left["team_time"]), ("ct", 130))

    async def test_afk_and_spec_time_are_added_up_and_stored_on_disconnect(self):
        pm = self.server.player_manager
        session = pm.sessions[A]
        session.connected_at -= 600; session.state_since = session.connected_at           # a 10 minute session
        session.state_since -= 0
        r = await self.c.request({"method": "push", "push": {"type": "player", "action": "state", "player": {"unique_id": A, "state": "afk"}}})
        self.assertEqual(r["data"]["accepted"], 1)
        session.state_since -= 100                                                          # afk for 100s
        await self.c.request({"method": "push", "push": {"type": "player", "action": "state", "player": {"userid": 11, "state": "spec"}}})
        self.assertEqual(self.row()["state"], "spec")
        session.state_since -= 50                                                           # spec for 50s
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect", "player": {"unique_id": A}}})
        seconds = self.row()["session_seconds"]
        self.assertGreaterEqual(seconds["total"], 600)
        self.assertEqual((seconds["afk"], seconds["spec"]), (100, 50))
        self.assertEqual(seconds["active"], seconds["total"] - 150)
        self.assertIsNotNone(self.row()["disconnected_at"])
        # the built-in event carries them: playtime is the whole session, active_playtime only the time playing
        self.assertEqual(self.stat("player", A, "playtime"), seconds["total"])
        self.assertEqual(self.stat("player", A, "active_playtime"), seconds["active"])

    async def test_every_state_span_leaves_as_a_player_state_event(self):
        """
        Issue #148: the AFK tracking ended at the disconnect, so nothing could count time away until a player
        left. Each span is announced as it CLOSES, the way `player_team_time` announces a side of the game, so
        a pack keeps an `afk_time` / `spec_time` of its own (both packs do).
        """
        session = self.server.player_manager.sessions[A]
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, **kwargs):
            fired.append((name, dict(data)))
            return await original(name, data, **kwargs)

        self.server.event_manager.fire_builtin = spy

        async def state(value):
            reply = await self.c.request({"method": "push", "push": {
                "type": "player", "action": "state", "player": {"unique_id": A, "state": value}}})
            self.assertTrue(reply["success"], reply)

        await state("afk")                                   # closes the active span they arrived on
        session.state_since -= 100
        await state("spec")                                  # closes 100 seconds of afk
        session.state_since -= 50
        await state("active")                                # closes 50 seconds of spec

        spans = [data for name, data in fired if name == "player_state"]
        self.assertEqual([(s["previous"], s["state"], s["seconds"]) for s in spans][1:],
                         [("afk", "spec", 100), ("spec", "active", 50)])
        self.assertEqual(spans[0]["previous"], "active")     # the first one closes the state they connected on
        self.assertEqual(spans[0]["state"], "afk")

        # and the pack's own stats were fed by them, without waiting for the disconnect
        self.assertEqual(self.stat("player", A, "afk_time"), 100)
        self.assertEqual(self.stat("player", A, "spec_time"), 50)

    async def test_a_state_that_does_not_change_announces_nothing(self):
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, **kwargs):
            fired.append(name)
            return await original(name, data, **kwargs)

        self.server.event_manager.fire_builtin = spy
        for _ in range(3):
            await self.c.request({"method": "push", "push": {
                "type": "player", "action": "state", "player": {"unique_id": A, "state": "active"}}})
        self.assertNotIn("player_state", fired)

    async def test_invalid_state_is_rejected(self):
        r = await self.c.request({"method": "push", "push": {"type": "player", "action": "state", "player": {"unique_id": A, "state": "sleeping"}}})
        self.assertEqual(r["data"]["accepted"], 0)

    async def test_heartbeat_and_crash_recovery(self):
        old = utcnow() - timedelta(minutes=5)
        self.row()["last_seen"] = old
        await self.server.player_manager.heartbeat()
        self.assertGreater(self.row()["last_seen"], old)
        # a "crash": the session stays open; the next start closes it at its last heartbeat
        await self.make_handler(self.repo)
        row = self.row()
        self.assertEqual(row["disconnected_at"], row["last_seen"])
        self.assertTrue(row["session_seconds"]["aborted"])

    async def test_a_crash_before_the_first_heartbeat_keeps_the_length(self):
        self.row()["last_seen"] = self.row()["connected_at"] + timedelta(seconds=90)
        await self.make_handler(self.repo)
        self.assertEqual(self.row()["session_seconds"], {"total": 90, "aborted": True})

    async def test_a_crash_keeps_the_active_time_of_the_last_heartbeat(self):
        session = self.server.player_manager.sessions[A]
        session.connected_at -= 90                                                          # a 90s session...
        session.seconds["afk"] = 30.0                                                       # ...of which 30 afk
        await self.server.player_manager.heartbeat()
        await self.make_handler(self.repo)
        seconds = self.row()["session_seconds"]
        self.assertEqual((seconds["afk"], seconds["spec"], seconds["aborted"]), (30, 0, True))
        self.assertEqual(seconds["active"], seconds["total"] - 30)
        self.assertGreaterEqual(seconds["active"], 60)

    async def test_a_crash_right_after_a_state_change_keeps_what_came_before_it(self):
        session = self.server.player_manager.sessions[A]
        session.connected_at -= 60
        session.state_since = session.connected_at
        await self.server.player_manager.set_state(unique_id=A, state="afk")
        await self.make_handler(self.repo)
        seconds = self.row()["session_seconds"]
        self.assertGreaterEqual(seconds["active"], 60)
        self.assertEqual(seconds["afk"], 0)

    async def test_a_state_the_database_could_not_write_still_ends_its_span(self):
        manager = self.server.player_manager
        await manager.set_state(unique_id=A, state="afk")
        manager.sessions[A].state_since -= 600
        with mock.patch.object(self.repo, "update_session_state", side_effect=RuntimeError("Lost connection")), \
                self.assertLogs("PlayerManager", level="ERROR"):
            self.assertTrue(await manager.set_state(unique_id=A, state="active"))
        self.assertEqual(self.stat("player", A, "afk_time"), 600)

    async def test_bots_get_no_session_row(self):
        await self.c.connect_player("BOT", "Bot", userid=99, bot=True)
        self.assertEqual(len(self.repo.sessions), 1)


class CountedVisitRowTests(IntegrationBase):
    """A visit player_disconnect counted leaves no open row: the next start would add its seconds again."""

    async def an_hour_on(self):
        """Alice has been on for an hour, and the heartbeat has written it."""
        client = await self.client()
        await client.connect_player(A, "Alice", userid=11)
        session = self.server.player_manager.sessions[A]
        session.connected_at -= 3600
        session.state_since -= 3600
        await self.server.player_manager.heartbeat()

    def open_rows(self):
        return [row for row in self.repo.sessions.values() if row["disconnected_at"] is None]

    async def playtime_after_a_restart(self):
        await self.handler.shutdown()
        await self.make_handler(self.repo)
        player_type = self.server.entity_manager.player_entity_type
        row = self.repo.stat_values[(self.repo.entities[(player_type.id, A)], player_type.stats["playtime"].id)]
        return row["value_int"]

    async def test_a_close_the_database_refused_is_written_by_the_next_flush(self):
        await self.an_hour_on()
        with mock.patch.object(self.repo, "close_player_session", side_effect=RuntimeError("Lost connection")), \
                self.assertLogs("PlayerManager", level="ERROR"):
            await self.server.player_manager.remove_player(A)
        self.assertEqual(len(self.open_rows()), 1)
        await self.server.flush()
        self.assertEqual(self.open_rows(), [])
        self.assertAlmostEqual(await self.playtime_after_a_restart(), 3600, delta=5)

    async def test_a_row_the_database_keeps_refusing_does_not_hold_the_others_back(self):
        client = await self.client()
        for i, uid in enumerate((A, B, C)):
            await client.connect_player(uid, uid, userid=i + 1)
        real, refused = self.repo.close_player_session, min(self.repo.sessions)
        with mock.patch.object(self.repo, "close_player_session", side_effect=RuntimeError("Lost connection")), \
                self.assertLogs("PlayerManager", level="ERROR"):
            await self.server.player_manager.clear()

        def close(session_id, *args):
            if session_id == refused:
                raise RuntimeError("Data too long")
            real(session_id, *args)
        with mock.patch.object(self.repo, "close_player_session", side_effect=close):
            await self.server.flush()
            await self.server.flush()
        self.assertEqual([row["id"] for row in self.open_rows()], [refused])

    async def test_a_visit_replaced_while_it_ends_is_closed(self):
        await self.an_hour_on()
        pm = self.server.player_manager
        old = pm.sessions[A]
        original, replaced = pm._fire_disconnect, asyncio.Event()

        async def slow(session):
            totals = await original(session)
            await replaced.wait()                       # the event takes a while: they are announced again meanwhile
            return totals
        with mock.patch.object(pm, "_fire_disconnect", side_effect=slow):
            ending = asyncio.create_task(pm.remove_player(A))
            await asyncio.sleep(0)
            await pm.add_player(A, "Alice", "1.2.3.4", 11, resumed=True)
            replaced.set()
            await ending
        self.assertIsNot(pm.sessions[A], old)
        self.assertEqual([row["id"] for row in self.open_rows()], [pm.sessions[A].db_id])
        self.assertAlmostEqual(await self.playtime_after_a_restart(), 3600, delta=5)


class AliveAndSessionContextTests(IntegrationBase):
    """#181: the plugin pushes whether a player is alive, and a rule reads the whole session off the role."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)

    async def push_alive(self, alive, unique_id=A, userid=None):
        player = {"alive": alive}
        player["userid" if userid is not None else "unique_id"] = userid if userid is not None else unique_id
        return await self.c.request({"method": "push", "push": {
            "type": "player", "action": "alive", "player": player}})

    def context(self, unique_id=A):
        session = self.server.player_manager.sessions[unique_id]
        return session.player.to_context()

    # ---- the push ------------------------------------------------------------------------------
    async def test_a_push_sets_it_and_a_userid_works_too(self):
        self.assertIs(self.server.player_manager.sessions[A].is_alive, False)   # in no round yet
        r = await self.push_alive(True)
        self.assertEqual(r["data"]["accepted"], 1)
        self.assertIs(self.server.player_manager.sessions[A].is_alive, True)
        await self.push_alive(False, userid=11)
        self.assertIs(self.server.player_manager.sessions[A].is_alive, False)

    async def test_a_repeat_is_accepted_and_a_bad_value_is_not(self):
        await self.push_alive(True)
        r = await self.push_alive(True)                   # a plugin re-sending after a reload
        self.assertEqual(r["data"]["accepted"], 1)
        for bad in ("yes", 1, None):
            r = await self.push_alive(bad)
            self.assertEqual(r["data"]["accepted"], 0, bad)
        self.assertIs(self.server.player_manager.sessions[A].is_alive, True)

    async def test_an_unknown_action_is_still_refused(self):
        r = await self.c.request({"method": "push", "push": {
            "type": "player", "action": "sleeping", "player": {"unique_id": A}}})
        self.assertIn("alive", str(r))                     # the message lists what is allowed, 'alive' included
        self.assertNotIn("accepted", r.get("data") or {})  # nothing was done

    async def test_it_fires_player_alive_only_when_it_changes(self):
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, **kwargs):
            fired.append((name, dict(data)))
            return await original(name, data, **kwargs)

        self.server.event_manager.fire_builtin = spy
        await self.push_alive(True)
        await self.push_alive(True)                        # no second event
        await self.push_alive(False)
        self.assertEqual([(d["alive"], d["previous"]) for n, d in fired if n == "player_alive"],
                         [(True, False), (False, True)])

    async def test_a_connect_says_how_the_session_starts(self):
        fired = []
        original = self.server.event_manager.fire_builtin

        async def spy(name, data, **kwargs):
            fired.append(name)
            return await original(name, data, **kwargs)

        self.server.event_manager.fire_builtin = spy
        for alive, expected in ((True, True), (False, False), (None, False), ("yes", False), (1, False)):
            with self.subTest(alive=alive):
                await self.c.request({"method": "push", "push": {"type": "player", "action": "connect", "player": {
                    "unique_id": B, "name": "Bob", "userid": 12, "resumed": True, "alive": alive}}})
                self.assertIs(self.server.player_manager.sessions[B].is_alive, expected)
        self.assertNotIn("player_alive", fired)            # how it starts is not a change

    # ---- the context ---------------------------------------------------------------------------
    async def test_a_player_role_carries_the_whole_session(self):
        await self.push_alive(True)
        context = self.context()
        self.assertIs(context["is_alive"], True)           # player.is_alive, as the issue asks
        self.assertIs(context["is_online"], True)
        session = context["session"]
        self.assertEqual(session["unique_id"], A)
        self.assertEqual(session["name"], "Alice")
        self.assertEqual(session["userid"], 11)
        self.assertIs(session["is_bot"], False)
        self.assertIs(session["is_alive"], True)           # the same value, one place
        self.assertEqual(session["state"], "active")
        self.assertIs(session["is_active"], True)
        self.assertIs(session["is_afk"], False)
        self.assertEqual(set(session["seconds"]), {"total", "active", "afk", "spec"})

    async def test_the_session_follows_the_state_and_the_team(self):
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "state", "player": {"unique_id": A, "state": "afk"}}})
        session = self.context()["session"]
        self.assertEqual(session["state"], "afk")
        self.assertIs(session["is_afk"], True)
        self.assertIs(session["is_active"], False)

    async def test_what_the_visit_has_done_and_how_long_each_part_took(self):
        session_row = self.server.player_manager.sessions[A]
        player = session_row.player
        session_row.connected_at -= 600
        session_row.state_since = session_row.connected_at + 500              # active for the last 100 s
        before = player.get_stat_value("kills")
        player.set_stat_value("kills", before + 3)
        session = self.context()["session"]
        self.assertEqual(session["stats"]["kills"], 3)                     # gained this visit
        self.assertEqual(session["start"]["stats"]["kills"], before)       # what they had when they joined
        self.assertIs(session["start"]["resumed"], False)
        self.assertEqual(session["state_seconds"], 100)
        self.assertEqual(session["seconds"]["total"], 600)
        self.assertAlmostEqual(session["joined_at"], time.time() - 600, delta=2)
        self.assertEqual(session["current_team_seconds"], 0)               # on no team

    async def test_a_rule_reads_the_gains_of_the_visit(self):
        from pulsestats.resolvers.Evaluator import Evaluator
        player = self.server.player_manager.sessions[A].player
        player.set_stat_value("kills", player.get_stat_value("kills") + 5)
        context = {"player": self.context(), "now": time.time()}
        self.assertTrue(Evaluator.evaluate_condition("player.session.stats.kills >= 5", context))
        self.assertTrue(Evaluator.evaluate_condition("now - player.session.joined_at < 60", context))

    async def test_it_never_carries_the_address_or_the_clocks(self):
        """A rule's context is what a notification interpolates: a chat line must not be able to print an IP."""
        session = self.context()["session"]
        for key in ("ip", "db_id", "connected_at", "state_since", "team_since"):
            self.assertNotIn(key, session)

    async def test_a_stat_of_the_pack_is_never_shadowed(self):
        """`stats` and `infos` are the pack's namespaces: nothing the session adds may hide them."""
        context = self.context()
        self.assertIn("stats", context)
        self.assertIn("kills", context["stats"])
        self.assertEqual(context["target_name"], A)

    async def test_an_offline_player_can_be_asked_the_same_questions(self):
        player = self.server.player_manager.sessions[A].player
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": A}}})
        context = player.to_context()
        self.assertIsNone(context["session"])
        self.assertIs(context["is_alive"], False)          # a rule can ask without checking first
        self.assertIs(context["is_online"], False)

    async def test_a_rule_can_read_it(self):
        """The point of all of it: `attacker.is_alive` and `attacker.session.state` in a real rule."""
        counts, errors = await self.server.apply_schema_bundle({"stats": [
            {"entity_type": "player", "stat_key": "living_kills", "display_name": "Kills while alive",
             "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                 "role": "attacker",
                 "increment": [{"if": "attacker.is_alive and attacker.session.state == 'active'", "then": 1}]}}}},
        ]})
        self.assertEqual(errors, [])
        await self.c.connect_player(B, "Bob", userid=12)
        await self.c.push_events(death(None, A, B))
        self.assertEqual(self.stat("player", A, "living_kills"), 0)      # dead by default: no reward
        await self.push_alive(True)
        await self.c.push_events(death(None, A, B))
        self.assertEqual(self.stat("player", A, "living_kills"), 1)


class PeriodTests(IntegrationBase):
    """A 'map' period opened by map_start and closed by map_end, with per-map award overrides."""

    async def asyncSetUp(self):
        self.clients = []
        self.repo = MemoryRepository()
        self.setup_definitions(self.repo)
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.c = await self.client()
        for uid, name, userid in ((A, "Alice", 1), (B, "Bob", 2), (C, "Carl", 3)):
            await self.c.connect_player(uid, name, userid)

    def setup_definitions(self, repo):
        # entity types must exist for the award definitions: created by the daemon, so we register them in the pack step.
        repo.period_types.append({"server_id": 1, "kind": "map", "display_name": "Map session", "open_event": "map_start",
                                  "close_event": "map_end", "scope_role": "map", "interval_days": None, "is_active": True})
        repo.period_types.append({"server_id": 1, "kind": "week", "display_name": "Week", "open_event": None, "close_event": None,
                                  "scope_role": None, "interval_days": 7, "is_active": True})
        def award(key, expr, kind="map", scope="", top=1, minimum=1, order="desc"):
            repo.award_defs.append({"server_id": 1, "period_kind": kind, "award_key": key, "display_name": key, "description": None,
                                    "entity_type_code": "player", "value_expression": expr, "sort_order": order, "min_value": minimum,
                                    "top_n": top, "scope_target": scope, "is_active": True})
        award("best_killer", "kills", top=2)
        award("best_infector", "infect_points * 2", scope="")
        award("best_killer", "kills * 10", scope="ze_special", top=1)       # this map has its OWN version of the award
        award("weekly_killer", "kills", kind="week")

    async def make_handler(self, repo):
        # the award definitions reference stats, so the pack must be there BEFORE the period manager loads them:
        # emulate "cloned defaults": put the pack's types/stats into the memory database first
        from pulsestats.core.Config import Config
        config = Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}})
        pre = PulseStatsHandler(config, repository=repo)
        for server in pre.server_manager.servers.values():
            await server.apply_schema_bundle(PACK)
            await server.apply_schema_bundle(ZE_RULES)          # infect_points, which best_infector ranks by
            await server.apply_schema_bundle({"entity_types": [{"code": "map", "display_name": "Maps"}],
                "events": [{"event_name": "map_start", "event_displayname": "Map start", "roles": {"map": "map"}},
                           {"event_name": "map_end", "event_displayname": "Map end", "roles": {"map": "map"}}]})
        repo.server_config.setdefault(1, dict(SERVER_CONFIG))
        handler = PulseStatsHandler(Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}}), repository=repo)
        await handler.start()
        self.addAsyncCleanup(handler.shutdown)
        return handler

    def awards(self, period_id):
        names = {eid: t for (_, t), eid in self.repo.entities.items()}
        return sorted((key, names[e], rank, value) for p, key, e, rank, value in self.repo.awards if p == period_id)

    def kills(self, period_id):
        """Every stat is counted in a period: the sum of the players' kills counters only."""
        kills = self.server.entity_manager.player_entity_type.stats["kills"].id
        return sum(v for (p, e, s), v in self.repo.period_stats.items() if p == period_id and s == kills)

    async def test_map_session_awards(self):
        self.assertEqual(sorted(self.server.period_manager.types), ["map", "week"])
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_mako_reactor"}})
        pid = self.server.period_manager.open["map"].id
        self.assertEqual(self.repo.periods[pid]["scope_entity_id"], self.repo.entities[(self.server.entity_manager.get_entity_type(code="map").id, "ze_mako_reactor")])
        await self.c.push_events(*[death(i, A, C) for i in range(1, 4)], *[death(i, B, C) for i in range(4, 6)],
                                 {"name": "player_infect", "data": {"attacker": B, "victim": C}},
                                 {"name": "player_infect", "data": {"attacker": B, "victim": A}})
        # the map ends a minute after it started, like a real one does: the pack's map_end sets the map's last_played
        # to now, so the map changes a stat inside the period. In the same second as map_start it would not, and the
        # number of participants would depend on the clock.
        with mock.patch("pulsestats.event.EventManager.now_ts", return_value=time.time() + 60):
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako_reactor"}})
        self.assertNotIn("map", self.server.period_manager.open)
        period = self.repo.periods[pid]
        self.assertIsNotNone(period["ended_at"])
        # entities with a stat change: Alice, Bob, Carl (deaths), the ak47 and the map (last_played); players: the
        # three who are online
        self.assertEqual((period["data"]["participants"], period["data"]["players"], period["data"]["scope"]), (5, 3, "ze_mako_reactor"))
        got = self.awards(pid)
        self.assertEqual([g for g in got if g[0] == "best_killer"], [("best_killer", "76561198000000001", 1, 3.0), ("best_killer", "76561198000000002", 2, 2.0)])
        self.assertEqual([g for g in got if g[0] == "best_infector"], [("best_infector", "76561198000000002", 1, 8.0)])   # infect_points 4 * 2

    async def test_counters_only_count_inside_the_period_and_survive_a_restart(self):
        await self.c.push_events(death(1, A, C))                      # BEFORE the map starts: not counted
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}}, death(2, A, C), death(3, A, C))
        await self.server.flush()
        pid = self.server.period_manager.open["map"].id
        self.assertEqual(self.kills(pid), 2.0)
        # the daemon restarts in the middle of the map: the period is resumed with its counters
        handler2 = await self.make_handler(self.repo)
        server2 = handler2.server_manager.get_server_by_id(1)
        self.assertEqual(server2.period_manager.open["map"].id, pid)
        self.assertEqual(server2.period_manager.open["map"].counters, self.server.period_manager.open["map"].counters)

    async def test_a_map_can_override_a_global_award(self):
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_special"}}, death(1, A, C), death(2, A, C),
                                 {"name": "map_end", "data": {"map": "ze_special"}})
        pid = max(self.repo.periods)
        killer = [g for g in self.awards(pid) if g[0] == "best_killer"]
        self.assertEqual(killer, [("best_killer", "76561198000000001", 1, 20.0)])          # kills * 10, only 1 rank (scoped definition)

    async def test_a_new_map_start_closes_a_period_whose_end_was_missed(self):
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}}, death(1, A, C))
        first = self.server.period_manager.open["map"].id
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_b"}})
        self.assertIsNotNone(self.repo.periods[first]["ended_at"])
        self.assertTrue(self.repo.periods[first]["data"]["replaced"])
        self.assertNotEqual(self.server.period_manager.open["map"].id, first)
        self.assertEqual([g for g in self.awards(first) if g[0] == "best_killer"][0][1], "76561198000000001")

    async def test_minimum_value_and_no_participants(self):
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_empty"}}, {"name": "map_end", "data": {"map": "ze_empty"}})
        self.assertEqual(self.awards(max(self.repo.periods)), [])

    async def test_fixed_window_period(self):
        self.assertIn("week", self.server.period_manager.open)                              # opened by the startup tick
        week = self.server.period_manager.open["week"]
        self.assertEqual(week.started_at, window_start(utcnow(), 7))
        await self.c.push_events(death(1, A, C))
        await self.server.period_manager.tick(week.started_at + timedelta(days=7, hours=1))  # next window
        self.assertIsNotNone(self.repo.periods[week.id]["ended_at"])
        self.assertEqual([g for g in self.awards(week.id) if g[0] == "weekly_killer"], [("weekly_killer", A, 1, 1.0)])
        self.assertNotEqual(self.server.period_manager.open["week"].id, week.id)

    def test_window_start_is_aligned(self):
        self.assertEqual(window_start(datetime(2026, 10, 25, 13, 0), 1), datetime(2026, 10, 25))
        start = window_start(datetime(2026, 10, 25, 13, 0), 7)
        self.assertEqual(start.time().hour, 0)
        self.assertEqual((datetime(2026, 10, 25) - start).days < 7, True)
        self.assertEqual(window_start(start + timedelta(days=6, hours=23), 7), start)

    async def test_bad_award_definitions_are_ignored_with_a_log_not_a_crash(self):
        self.repo.award_defs.append({"server_id": 1, "period_kind": "map", "award_key": "bad", "display_name": "x", "description": None,
                                     "entity_type_code": "player", "value_expression": "no_such_stat + 1", "sort_order": "desc",
                                     "min_value": 1, "top_n": 1, "scope_target": "", "is_active": True})
        handler2 = await self.make_handler(self.repo)
        keys = {d.award_key for d in handler2.server_manager.get_server_by_id(1).period_manager.awards["map"]}
        self.assertNotIn("bad", keys)
        self.assertIn("best_killer", keys)

    async def test_a_failed_flush_keeps_the_counters_dirty(self):
        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}}, death(1, A, C))
        good = self.repo.write_batch
        self.repo.write_batch = lambda batch: (_ for _ in ()).throw(RuntimeError("db down"))
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = good
        await self.server.flush()
        pid = self.server.period_manager.open["map"].id
        self.assertEqual(self.kills(pid), 1.0)


if __name__ == "__main__":
    unittest.main()
