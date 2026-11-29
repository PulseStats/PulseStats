"""
`received_at` is when the daemon took the event in, not when the flush wrote it (the GunGame report, 28/11).

The column's DEFAULT used to fill it at INSERT time, FlushIntervalSeconds after the event was counted, so the
"occurred -> received" delay of the event log read ~3 s on a server that counts an event within the plugin's
0.25 s send timer.
"""
from datetime import timedelta

from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, IntegrationBase, death


class ReceivedAtTests(IntegrationBase):
    async def test_it_is_the_moment_the_event_was_processed(self):
        client = await self.client()
        await client.connect_player(A, "Alice", 1)
        await client.connect_player(B, "Bob", 2)
        before = utcnow()
        await client.push_events(death(1, A, B))
        after = utcnow()
        # a flush much later must not move it
        await self.server.flush()
        row = next(event for event in self.repo.events if event["server_seq"] == 1)
        self.assertLessEqual(before - timedelta(milliseconds=5), row["received_at"])
        self.assertLessEqual(row["received_at"], after)
