"""
The reply of an event push tells the plugin which events are in the database (`stored_seq`), so it can forget them
instead of keeping every event of the connection until the next reconnection.
"""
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


if __name__ == "__main__":
    unittest.main()
