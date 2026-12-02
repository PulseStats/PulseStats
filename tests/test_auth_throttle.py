"""
The game port before authentication: the throttle on wrong tokens, the limits on what a peer may hold before it
sends a valid token, and TLS started only once the IP is whitelisted.
"""
import asyncio
import shutil
import ssl
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pulsestats.core import StatsServer as stats_server
from pulsestats.utils.common import hash_token
from tests.test_integration import FakeGameServer, IntegrationBase

# what the website generates (secrets.token_urlsafe(32)): 43 characters
LONG_TOKEN = "k" * 43


class ThrottleTests(IntegrationBase):
    async def wrong_tokens(self, count):
        for _ in range(count):
            c = await self.client(token="wrong")
            self.assertFalse(c.hello["success"])
            await c.close()

    async def test_a_long_valid_token_gets_in_while_its_ip_is_throttled(self):
        manager = self.handler.server_manager
        manager.set_token_hash(self.server, hash_token(LONG_TOKEN))
        await self.wrong_tokens(stats_server._MAX_AUTH_FAILURES)
        self.assertTrue(self.handler.server._is_blocked("127.0.0.1"))
        c = await self.client(token=LONG_TOKEN)
        self.assertTrue(c.hello["success"], c.hello)

    async def test_a_short_token_is_not_even_checked_while_its_ip_is_throttled(self):
        await self.wrong_tokens(stats_server._MAX_AUTH_FAILURES)
        c = await self.client()                      # "secret-token": short, like one written by hand in SQL
        self.assertEqual(c.hello, {"success": False, "error": "Invalid token provided."})
        self.assertFalse(self.server.is_online)

    async def test_connections_without_a_token_are_not_failures(self):
        port = self.handler.server.bound_port
        for _ in range(stats_server._MAX_AUTH_FAILURES + 2):
            _reader, writer = await asyncio.open_connection("127.0.0.1", port)      # a port check
            writer.close()
            await writer.wait_closed()
            c = await self.client(handshake=False)
            c.writer.write((5).to_bytes(4, "big") + b"nope!")                      # garbage
            await c.writer.drain()
            with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
                await c.recv()
        await asyncio.sleep(0.1)
        self.assertFalse(self.handler.server._is_blocked("127.0.0.1"))
        c = await self.client()
        self.assertTrue(c.hello["success"], c.hello)

    async def test_the_token_of_a_disabled_server_is_not_a_failure(self):
        self.server.disabled = True
        for _ in range(stats_server._MAX_AUTH_FAILURES + 1):
            c = await self.client()
            self.assertEqual(c.hello, {"success": False, "error": "This server is disabled."})
            await c.close()
        self.assertFalse(self.handler.server._is_blocked("127.0.0.1"))

    async def test_a_big_hello_is_refused_before_it_is_read(self):
        c = await self.client(handshake=False)
        c.writer.write((100_000).to_bytes(4, "big"))  # would be buffered whole before authentication
        await c.writer.drain()
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await c.recv()


class PendingLimitTests(IntegrationBase):
    async def test_connections_waiting_for_their_handshake_are_capped_per_ip(self):
        with mock.patch.object(stats_server, "_MAX_PENDING_PER_IP", 2):
            waiting = [await self.client(handshake=False) for _ in range(2)]
            await asyncio.sleep(0.1)
            refused = await self.client(handshake=False)
            with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
                await refused.recv(timeout=2)
            await waiting[0].send({"token": "secret-token"})
            self.assertTrue((await waiting[0].recv())["success"])
            await asyncio.sleep(0.1)
            self.assertEqual(self.handler.server._pending, {"127.0.0.1": 1})     # the other one still waits
            late = await FakeGameServer.connect(self.handler.server.bound_port)  # a place was freed
            self.clients.append(late)
            self.addAsyncCleanup(late.close)
            self.assertTrue(late.hello["success"], late.hello)

    async def test_the_total_is_capped_too(self):
        with mock.patch.object(stats_server, "_MAX_PENDING", 1):
            await self.client(handshake=False)
            await asyncio.sleep(0.1)
            refused = await self.client(handshake=False)
            with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
                await refused.recv(timeout=2)


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command to make a certificate")
class TlsTests(IntegrationBase):
    @classmethod
    def setUpClass(cls):
        cls._certs = tempfile.TemporaryDirectory()
        cls.cert, cls.key = Path(cls._certs.name) / "cert.pem", Path(cls._certs.name) / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                        "-keyout", str(cls.key), "-out", str(cls.cert)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls._certs.cleanup()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        stats = self.handler.server
        stats.pulsestats_handler.config.set("PulseStats.TLS.certfile", str(self.cert))
        stats.pulsestats_handler.config.set("PulseStats.TLS.keyfile", str(self.key))
        stats._ssl = stats._ssl_context()          # what start() does when the certificate is configured

    async def tls_client(self):
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        reader, writer = await asyncio.open_connection("127.0.0.1", self.handler.server.bound_port, ssl=context)
        client = FakeGameServer(reader, writer)
        self.addAsyncCleanup(client.close)
        return client

    async def test_a_whitelisted_server_connects_over_tls(self):
        c = await self.tls_client()
        await c.send({"token": "secret-token"})
        self.assertTrue((await c.recv())["success"])
        self.assertTrue(self.server.is_online)

    async def test_a_peer_that_is_not_whitelisted_gets_no_tls_handshake(self):
        with (mock.patch.object(stats_server, "is_ip_whitelisted", return_value=False),
              mock.patch.object(stats_server.StatsServer, "_start_tls") as start_tls):
            with self.assertRaises((ssl.SSLError, ConnectionError, asyncio.IncompleteReadError)):
                await asyncio.wait_for(self.tls_client(), 5)
        start_tls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
