"""
MAX_BUFFERED_EVENTS bounds what waits in memory for the database - the raw events and the main stat's change rows -
even while every flush fails slowly: a failed flush puts its batch back, and the events that arrived while it
waited were piling up behind it, so a database that times out grew both buffers by a flush's worth each time.
"""
import asyncio
import threading
import unittest
from unittest import mock

import pulsestats.server.Server as server_module
from tests.test_integration import A, B, IntegrationBase, death

CAP = 10


class EventBufferCapTests(IntegrationBase):
    async def test_the_cap_holds_while_the_database_times_out(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        await self.server.flush()
        good_write = self.repo.write_batch
        started, release = threading.Event(), threading.Event()

        def times_out(batch):
            started.set()
            release.wait(5)
            raise RuntimeError("database timed out")

        self.repo.write_batch = times_out
        seq = 0
        with mock.patch.object(server_module, "MAX_BUFFERED_EVENTS", CAP), \
                self.assertLogs(self.server.logger, "WARNING") as logs:
            for _attempt in range(4):
                started.clear()
                release.clear()
                seq += 1
                await c.push_events(death(seq, A, B))       # something for the flush to write
                flush = asyncio.create_task(self.server.flush())
                for _ in range(500):                        # the flush has taken the buffers and waits
                    if started.is_set():
                        break
                    await asyncio.sleep(0.01)
                self.assertTrue(started.is_set())
                for _ in range(8):                          # events keep coming meanwhile
                    seq += 1
                    await c.push_events(death(seq, A, B))
                release.set()
                with self.assertRaises(RuntimeError):
                    await flush
                self.assertLessEqual(len(self.server.event_buffer), CAP)
                self.assertLessEqual(len(self.server.stat_change_buffer), CAP)

            # the oldest went first, as when an event arrives at a full buffer: the newest ten are kept, in order
            self.assertEqual([event.seq for event in self.server.event_buffer], list(range(seq - CAP + 1, seq + 1)))
            self.repo.write_batch = good_write                  # the database is back
            await self.server.flush()

        # one warning when the dropping started and one with the rest of the count once a flush got through,
        # not one per dropped row
        dropped = [line for line in logs.output if "dropped the oldest" in line]
        self.assertEqual(len(dropped), 2, logs.output)
        self.assertEqual(self.server.flushed_seq, seq)          # the plugin is not asked to send them again
        self.assertEqual(len(self.server.event_buffer), 0)
        self.assertEqual(len(self.server.stat_change_buffer), 0)
        self.assertEqual(sorted(event["server_seq"] for event in self.logged(self.repo.events)),
                         list(range(seq - CAP + 1, seq + 1)))


if __name__ == "__main__":
    unittest.main()
