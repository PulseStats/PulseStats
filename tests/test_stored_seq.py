"""
The reply of an event push tells the plugin which events are in the database (`stored_seq`), so it can forget them
instead of keeping every event of the connection until the next reconnection.
"""
import asyncio
import time
import unittest

from tests.test_integration import IntegrationBase, death, A, B


class StoredSeqTests(IntegrationBase):
    async def test_stored_seq_follows_the_flushes(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        reply = await c.push_events(death(1, A, B), death(2, A, B))
        self.assertEqual(reply["data"]["stored_seq"], 0, reply)            # processed, not written yet
        await self.server.flush()
        reply = await c.push_events(death(3, A, B))
        self.assertEqual(reply["data"]["stored_seq"], 2, reply)
        await self.server.flush()
        reply = await c.push_events(death(3, A, B))                        # a duplicate still gets the value
        self.assertEqual(
            reply["data"],
            {
                "processed": 0,
                "duplicates": 1,
                "errors": [],
                "stored_seq": 3,
                "reports": [{"seq": 3, "status": "duplicate", "changes": []}],
            },
        )

    async def test_a_failed_flush_does_not_move_stored_seq(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        original = self.repo.write_batch

        def failing(batch):
            raise RuntimeError("database down")
        self.repo.write_batch = failing
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = original
        reply = await c.push_events(death(2, A, B))
        self.assertEqual(reply["data"]["stored_seq"], 0, reply)            # seq 1 is not in the database


class FailedPushTests(IntegrationBase):
    """A push that fails in the middle must not lose the events of the batch (the plugin never sends it again)."""

    async def test_an_internal_error_fails_one_event_and_not_the_rest_of_the_push(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        manager = self.server.event_manager
        original = manager.process_event

        async def flaky(name, data, seq=None, **kwargs):
            if seq == 2:
                raise RuntimeError("database down")       # not a ValueError: it used to abort the whole push
            return await original(name, data, seq=seq, **kwargs)
        manager.process_event = flaky
        with self.assertLogs("Server", level="ERROR"):
            reply = await c.push_events(death(1, A, B), death(2, A, B), death(3, A, B))
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["processed"], 2, reply)
        self.assertEqual(reply["data"]["errors"], [{"seq": 2, "error": "Internal server error"}])
        self.assertEqual(self.stat("player", A, "kills"), 2)                # seqs 1 and 3
        self.assertEqual(self.server.processed_seq, 3)

    async def test_a_time_that_is_not_a_number_is_the_time_of_arrival(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        reply = await c.push_events({**death(1, A, B), "time": []}, {**death(2, A, B), "time": {}})
        self.assertEqual((reply["data"]["processed"], reply["data"]["errors"]), (2, []), reply)

    async def test_a_rate_limited_event_push_waits_instead_of_being_refused(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        limiter = self.server.connection.limiter
        limiter.limit, limiter._count, limiter._window_start = 1, 1, time.monotonic()     # this second is used up
        reply = await c.push_events(death(1, A, B))
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["processed"], 1)
        ping = await c.request({"method": "ping"})                          # other requests are still refused
        self.assertFalse(ping["success"], ping)

    async def test_a_flush_during_an_event_does_not_write_its_seq(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        manager = self.server.event_manager
        original = manager.process_event
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(name, data, seq=None, **kwargs):
            if seq == 2:                              # like a new player or map loading from the database
                started.set()
                await release.wait()
            return await original(name, data, seq=seq, **kwargs)
        manager.process_event = slow
        push = asyncio.create_task(c.push_events(death(2, A, B)))
        await started.wait()
        await self.server.flush()
        self.assertEqual(self.server.last_seq, 2)                           # accepted
        self.assertEqual(self.server.flushed_seq, 1)                        # but not written: not processed yet
        self.assertEqual(self.repo.servers[0]["last_event_seq"], 1)
        release.set()
        reply = await push
        self.assertEqual(reply["data"]["stored_seq"], 1, reply)
        await self.server.flush()
        self.assertEqual(self.repo.servers[0]["last_event_seq"], 2)


if __name__ == "__main__":
    unittest.main()
