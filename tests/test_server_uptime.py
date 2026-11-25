"""
A server's uptime: how long its link to the daemon has been up (#236).

It is in memory (`Server.connected_since`) rather than read back from `pulsestats_servers.last_connected`,
which is a different fact - when the link was last established, overwritten by every reconnect - and would make
a listing of servers one query per row.

The rule worth testing is the grace. A reconnect inside `PulseStats.OfflineGraceSeconds` KEEPS the moment the
server already had, for the same reason `PeriodManager.close_offline_periods` keeps its map period: the plugin
comes back in seconds, the map is still the same map, and the game server never restarted. An uptime that
resets on a network blink is not an uptime. Past the grace the daemon has already closed that server's event
periods, so continuing its uptime would contradict its own history.
"""
import asyncio
from datetime import timedelta

from pulsestats.api.web import serializers as ser
from pulsestats.utils.common import utcnow
from tests.test_integration import A, IntegrationBase


class ServerUptimeTests(IntegrationBase):
    # ---------------------------------------------------------------- the plain cases
    async def test_a_server_that_just_connected_is_counting_from_then(self):
        before = utcnow()
        await self.client()
        self.assertIsNotNone(self.server.connected_since)
        self.assertGreaterEqual(self.server.connected_since, before)
        self.assertIsNotNone(ser.server_uptime(self.server))
        self.assertLess(ser.server_uptime(self.server), 5)

    async def test_an_offline_server_has_no_uptime(self):
        """None and not 0: there is nothing to count, and zero would read as "it just came up"."""
        self.assertFalse(self.server.is_online)
        self.assertIsNone(self.server.connected_since)
        self.assertIsNone(ser.server_uptime(self.server))

    async def test_a_disconnect_ends_it(self):
        client = await self.client()
        self.assertIsNotNone(self.server.connected_since)
        await client.close()
        for _ in range(100):                                 # the daemon notices the closed socket
            if not self.server.is_online and self.server.connected_since is None:
                break
            await asyncio.sleep(0.02)
        self.assertIsNone(self.server.connected_since)
        self.assertIsNone(ser.server_uptime(self.server))

    async def test_the_uptime_grows(self):
        await self.client()
        self.server.connected_since = utcnow() - timedelta(hours=3)
        self.assertAlmostEqual(ser.server_uptime(self.server), 3 * 3600, delta=5)

    # ---------------------------------------------------------------- the grace
    async def test_a_reconnect_inside_the_grace_keeps_the_uptime(self):
        """A network drop is not a restart: the clock must not go back to zero because the socket blinked."""
        await self.client()
        started = utcnow() - timedelta(hours=5)
        self.server.connected_since = started
        # what a drop leaves behind, without waiting out a real one
        self.server.connection = None
        self.server.offline_since = utcnow() - timedelta(seconds=10)      # well inside the 120s default

        await self.client()
        self.assertEqual(self.server.connected_since, started)
        self.assertAlmostEqual(ser.server_uptime(self.server), 5 * 3600, delta=5)

    async def test_a_reconnect_past_the_grace_starts_over(self):
        """Past it the daemon has already closed this server's event periods: it is a new session of it."""
        await self.client()
        self.server.connected_since = utcnow() - timedelta(hours=5)
        self.server.connection = None
        self.server.offline_since = utcnow() - timedelta(minutes=30)

        await self.client()
        self.assertLess(ser.server_uptime(self.server), 5)

    async def test_the_grace_follows_the_setting(self):
        self.server.pulsestats_handler.config.set("PulseStats.OfflineGraceSeconds", 3600)
        await self.client()
        started = utcnow() - timedelta(hours=5)
        self.server.connected_since = started
        self.server.connection = None
        self.server.offline_since = utcnow() - timedelta(minutes=30)      # inside an hour now

        await self.client()
        self.assertEqual(self.server.connected_since, started)

    # ---------------------------------------------------------------- what the panel is given
    async def test_it_travels_with_every_server_the_api_answers_with(self):
        client = await self.client()
        await client.connect_player(A, "Alice", 1)
        payload = ser.server_summary(self.server)
        self.assertIsNotNone(payload["connected_since"])
        self.assertIsNotNone(payload["uptime_seconds"])
        self.assertLess(payload["uptime_seconds"], 5)

    async def test_an_offline_server_says_so_in_the_payload(self):
        payload = ser.server_summary(self.server)
        self.assertEqual((payload["connected_since"], payload["uptime_seconds"]), (None, None))
