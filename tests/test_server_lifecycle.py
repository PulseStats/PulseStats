"""
The life of a game server's connection: a shutdown waits for the players to be disconnected and written, a
reconnection ends the sessions of the old connection, and pulsestats_servers.current_players_count follows the players.
"""
import asyncio
import functools
import time
import unittest

from pulsestats.core.Config import Config
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from tests.MemoryRepository import MemoryRepository
from tests.test_integration import IntegrationBase, PACK, ZE_CONFIG, A, B, C


class SlowRepository(MemoryRepository):
    """Every call takes a few milliseconds, like a round trip to MySQL."""

    def __getattribute__(self, name):
        attr = super().__getattribute__(name)
        if callable(attr) and not name.startswith("_"):
            @functools.wraps(attr)
            def slow(*args, **kwargs):
                time.sleep(0.003)
                return attr(*args, **kwargs)
            return slow
        return attr


class ShutdownTests(IntegrationBase):
    async def asyncSetUp(self):
        self.repo = SlowRepository()
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.clients = []

    async def test_shutdown_disconnects_and_writes_every_online_player(self):
        c = await self.client()
        players = [str(76561198000000100 + i) for i in range(20)]
        for i, uid in enumerate(players):
            await c.connect_player(uid, f"p{i}", i + 1)
        playtime = self.server.entity_manager.player_entity_type.stats["playtime"].id

        await self.handler.shutdown()
        # what is in the database when shutdown() returns: asyncio.run() cancels every other task right after
        closed = [s for s in self.repo.sessions.values() if s.get("disconnected_at") is not None]
        self.assertEqual(len(closed), len(players))
        written = [entity_id for (entity_id, stat_id) in self.repo.stat_values if stat_id == playtime]
        self.assertEqual(len(written), len(players))
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)


class ReconnectTests(IntegrationBase):
    async def test_a_new_connection_ends_the_sessions_of_the_old_one(self):
        first = await self.client()
        await first.connect_player(A, "Alice", 1)
        await first.connect_player(B, "Bob", 2)
        second = await self.client()                  # the old socket was never closed (half-open)
        await second.connect_player(A, "Alice", 1)    # the plugin announces who is still there: Bob left meanwhile
        self.assertEqual(sorted(self.server.player_manager.sessions), [A])
        bob = [s for s in self.repo.sessions.values() if s["player_id"] == self.repo.entities[(self.server.entity_manager.player_entity_type.id, B)]]
        self.assertTrue(all(s.get("disconnected_at") is not None for s in bob), bob)
        self.assertTrue(self.server.is_online)


class QuickReconnectTests(IntegrationBase):
    """The plugin closes its socket and connects again at once (a reload, sm_pulsestats_reconnect)."""

    async def asyncSetUp(self):
        self.repo = SlowRepository()
        self.handler = await self.make_handler(self.repo)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.clients = []
        self.players = [str(76561198000000100 + i) for i in range(12)]

    async def drop_with_players(self):
        """A connection with every player on, closed; returns once the daemon has begun its cleanup."""
        first = await self.client()
        for i, uid in enumerate(self.players):
            await first.connect_player(uid, f"p{i}", i + 1)
        first.writer.close()
        await self.wait_until(lambda: self.server.connection is None)

    async def wait_until(self, condition):
        for _ in range(5000):
            if condition():
                return
            await asyncio.sleep(0.001)
        self.fail("timed out")

    async def connect_during_the_cleanup(self):
        """A connection that has said its token and waits for its handshake's reply."""
        waiting = await self.client(handshake=False)
        await waiting.send({"token": "secret-token"})
        await self.wait_until(lambda: self.server.connection is not None)
        self.assertTrue(self.server.lifecycle_lock.locked())
        return waiting

    async def test_the_cleanup_of_the_old_connection_leaves_the_new_sessions(self):
        await self.drop_with_players()
        second = await self.client()
        for i, uid in reversed(list(enumerate(self.players))):          # by client index, not in the order they joined
            await second.connect_player(uid, f"p{i}", i + 1)
        await asyncio.sleep(0.3)
        self.assertEqual(sorted(self.server.player_manager.sessions), self.players)
        still_open = [s for s in self.repo.sessions.values() if s["disconnected_at"] is None]
        self.assertEqual(len(still_open), len(self.players))

    async def test_the_server_is_online_in_the_database(self):
        await self.drop_with_players()
        await self.client()
        await asyncio.sleep(0.3)
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 1)

    async def test_a_connection_that_waits_for_the_cleanup_can_be_dropped(self):
        await self.drop_with_players()
        waiting = await self.connect_during_the_cleanup()
        await self.handler.server_manager.drop_connection(self.server, "its token was replaced")
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await waiting.recv()
        await self.wait_until(lambda: self.server.connection is None and not self.server.lifecycle_lock.locked())
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)

    async def test_two_reconnections_in_a_row_during_the_cleanup(self):
        await self.drop_with_players()
        await self.connect_during_the_cleanup()
        last = await self.client()
        self.assertTrue(last.hello["success"], last.hello)
        await last.connect_player(A, "Alice", 1)
        await asyncio.sleep(0.2)
        self.assertEqual(list(self.server.player_manager.sessions), [A])
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 1)

    async def test_a_shutdown_while_a_connection_waits_for_the_cleanup(self):
        await self.drop_with_players()
        await self.connect_during_the_cleanup()
        async with asyncio.timeout(10):
            await self.handler.shutdown()
        self.assertEqual([s for s in self.repo.sessions.values() if s["disconnected_at"] is None], [])
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)


class HandshakeFailureTests(IntegrationBase):
    async def test_a_handshake_that_fails_after_connect_runs_the_disconnect_cleanup(self):
        manager = self.handler.server_manager
        original = manager.ensure_server_entity

        async def broken(server):
            raise RuntimeError("database down")       # connect() has already made the connection the server's
        manager.ensure_server_entity = broken
        with self.assertLogs("StatsServer", level="ERROR"):
            c = await self.client(handshake=False)
            await c.send({"token": "secret-token"})
            with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
                await c.recv()
            await asyncio.sleep(0.1)
        manager.ensure_server_entity = original
        self.assertIsNone(self.server.connection)
        self.assertIsNotNone(self.server.offline_since)      # its event periods can close
        self.assertIsNone(self.server.connected_since)
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)


class ReconnectOrderTests(IntegrationBase):
    async def test_the_handshake_reply_is_the_first_frame_of_a_reconnection(self):
        first = await self.client()
        await first.connect_player(A, "Alice", 1)
        events = self.server.event_manager
        original = events.process_event

        async def with_a_change(event_name, data, **kwargs):
            changes = await original(event_name, data, **kwargs)
            return changes or ([object()] if event_name == "player_disconnect" else changes)

        async def render(event_name, data, changes):
            return [{"recipient": "player", "target_name": A, "message": "bye"}]
        # a pack with a notification on player_disconnect
        events.process_event = with_a_change
        events.render_notifications = render
        self.server.entity_manager.stat_manager.has_notifications_for_event = lambda name: True

        second = await self.client()         # its connect() ends Alice's session of the first connection
        self.assertNotIn("method", second.hello)
        self.assertTrue(second.hello["success"], second.hello)
        self.assertEqual(second.hello["id"], 1)


class ConcurrentRemoveTests(IntegrationBase):
    async def test_two_removals_of_one_player_fire_one_disconnect(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        events = self.server.event_manager
        original = events.fire_builtin
        fired = []

        async def counting(event_name, data, **kwargs):
            if event_name == "player_disconnect":
                fired.append(data["player"])
                await asyncio.sleep(0.05)            # the event takes a while: the second call comes in meanwhile
            return await original(event_name, data, **kwargs)
        events.fire_builtin = counting
        pm = self.server.player_manager
        first, second = await asyncio.gather(pm.remove_player(A), pm.remove_player(A))
        self.assertIs(first, second)
        self.assertEqual(fired, [A])
        self.assertNotIn(A, pm.sessions)


class HostnameTests(IntegrationBase):
    async def push(self, client, **server):
        reply = await client.request({"method": "push", "push": {"type": "server", "server": {"max_players": 64, **server}}})
        self.assertTrue(reply["success"], reply)

    async def test_the_name_follows_the_hostname_only_when_the_admin_asked(self):
        c = await self.client()
        fixed = self.server.name
        await self.push(c, hostname="GFLClan | ZE #1")
        self.assertEqual((self.server.name, self.server.hostname), (fixed, "GFLClan | ZE #1"))
        self.assertNotIn("name", self.repo.server_runtime.get(1, {}))
        self.server.name_from_hostname = True
        await self.push(c, hostname="  \x01\x02GFLClan |   ZE é #2\n")
        self.assertEqual(self.server.name, "GFLClan | ZE é #2")
        self.assertEqual(self.repo.server_runtime[1]["name"], "GFLClan | ZE é #2")
        for unusable in ("", "  \x01 ", None, 7):                                      # never emptied
            await self.push(c, hostname=unusable)
        await self.push(c)                                                             # an older plugin says none
        self.assertEqual(self.server.name, "GFLClan | ZE é #2")
        await self.push(c, hostname="x" * 300)
        self.assertEqual(len(self.server.name), 128)


class PlayerCountTests(IntegrationBase):
    def saved_count(self):
        return self.repo.server_runtime.get(1, {}).get("current_players_count")

    async def test_the_count_is_saved_when_it_changes(self):
        c = await self.client()
        await c.request({"method": "push", "push": {"type": "server", "server": {"max_players": 64}}})
        self.assertEqual(self.repo.server_runtime[1]["max_players_count"], 64)
        for uid, userid in ((A, 1), (B, 2), (C, 3)):
            await c.connect_player(uid, "p", userid)
        await self.server.save_runtime()                       # what the flush loop does
        self.assertEqual(self.saved_count(), 3)
        await c.request({"method": "push", "push": {"type": "player", "action": "disconnect", "player": {"unique_id": C}}})
        await self.server.save_runtime()
        self.assertEqual(self.saved_count(), 2)
        await c.close()
        for _ in range(50):                                    # the daemon notices the closed socket
            if not self.server.is_online and self.repo.server_runtime[1]["is_online"] == 0:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.repo.server_runtime[1]["is_online"], 0)
        self.assertEqual(self.saved_count(), 0)

    async def test_nothing_is_written_when_nothing_changed(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await self.server.save_runtime()
        calls = []
        original = self.repo.update_server_runtime
        self.repo.update_server_runtime = lambda *args, **kwargs: (calls.append(kwargs), original(*args, **kwargs))
        await self.server.save_runtime()
        self.assertEqual(calls, [])

    async def test_the_flush_loop_saves_the_count(self):
        repo = MemoryRepository()
        repo.server_config[1] = dict(ZE_CONFIG)
        handler = PulseStatsHandler(Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 0.05}}), repository=repo)
        await handler.start()
        self.addAsyncCleanup(handler.shutdown)
        await handler.server_manager.get_server_by_id(1).apply_schema_bundle(PACK)
        from tests.test_integration import FakeGameServer
        c = await FakeGameServer.connect(handler.server.bound_port)
        self.addAsyncCleanup(c.close)
        await c.connect_player(A, "Alice", 1)
        for _ in range(50):
            if repo.server_runtime.get(1, {}).get("current_players_count") == 1:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(repo.server_runtime[1]["current_players_count"], 1)

    async def test_a_restart_resets_the_count_of_the_crashed_run(self):
        self.repo.server_runtime[1] = {"is_online": 1, "current_players_count": 12}
        await self.make_handler(self.repo)
        self.assertEqual(self.repo.server_runtime[1]["current_players_count"], 0)


if __name__ == "__main__":
    unittest.main()


class LostAnswerTests(IntegrationBase):
    """A game server that goes away before reading its answer (a restart) is a disconnect, not an error."""

    async def lose_the_next_answer(self, error):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        connection = self.server.connection

        async def send(_data, timeout=10.0):
            raise error

        connection.send = send
        exceptions = []
        self.handler.server.logger.exception = lambda *args, **kwargs: exceptions.append(args)
        await c.send({"request_id": 99, "method": "get", "get": {"type": "entity", "entity_type": "player",
                                                                 "target_name": A}})
        for _ in range(200):
            if not self.server.is_online:
                break
            await asyncio.sleep(0.01)
        self.assertFalse(self.server.is_online)
        self.assertEqual(exceptions, [])

    async def test_a_reset_while_answering(self):
        await self.lose_the_next_answer(ConnectionResetError("Connection lost"))

    async def test_an_answer_nobody_reads(self):
        await self.lose_the_next_answer(asyncio.TimeoutError())
