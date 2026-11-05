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
