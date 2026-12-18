"""
core/StatsServer.py

The TCP server game servers connect to.

- What actually happens?
* Game server connects to this TCP server
* The TCP server waits for the game server to send it the token (Server manager can provide it)
* Once authenticated, the server will be marked as online and will be ready to send requests and get data!

- Security:
* By default, the daemon accepts connections from localhost only!
* If using docker for the daemon, then the ip of the server has to be whitelisted in `PulseStats.WhitelistedIPs` setting.
"""
from __future__ import annotations

import asyncio
import logging
import ssl
import time
from typing import TYPE_CHECKING

from pulsestats.Constants import HANDSHAKE_TIMEOUT_SECONDS, MAX_HELLO_SIZE, PROTOCOL_VERSION
from pulsestats.server.Connection import Connection, ProtocolError
from pulsestats.utils.common import is_ip_whitelisted

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.server.Server import Server

_MAX_AUTH_FAILURES = 5
_AUTH_FAILURE_WINDOW = 60.0
# A token is still checked while its IP is throttled, so the game servers sharing that IP (several on one host, all
# behind one Docker gateway) are not locked out by somebody else's wrong tokens. Only a token at least this long,
# though: the website's are 43 characters (secrets.token_urlsafe(32)), far beyond any guessing, while a short one
# written by hand in pulsestats_servers is what the throttle is there to protect.
_TOKEN_LENGTH_PAST_THROTTLE = 32
# Connections that have not authenticated yet (the TLS handshake and the hello), from one IP and in all. Each holds a
# socket and a task for up to HANDSHAKE_TIMEOUT_SECONDS; a real game server spends milliseconds there.
_MAX_PENDING_PER_IP = 16
_MAX_PENDING = 256

# On shutdown, how long the connections may take to disconnect their players and write their last changes.
_CLEANUP_TIMEOUT_SECONDS = 15.0


def _is_event_push(data: dict) -> bool:
    push = data.get("push")
    return data.get("method") == "push" and isinstance(push, dict) and push.get("type") == "event"


class StatsServer:
    def __init__(self, pulsestats_handler: PulseStatsHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler

        config = pulsestats_handler.config
        self.host: str = config.get("PulseStats.host", "127.0.0.1")
        self.port: int = int(config.get("PulseStats.port", 27132))
        self.whitelist: list[str] = list(config.get("PulseStats.WhitelistedIPs", []))
        self.idle_timeout: float = float(config.get("PulseStats.IdleTimeoutSeconds", 120))
        self.max_per_second: int = int(config.get("PulseStats.MaxMessagesPerSecond", 500))

        self._server: asyncio.AbstractServer | None = None
        self._connections: set[Connection] = set()
        self._client_tasks: set[asyncio.Task] = set()     # one per connection, until its cleanup is done
        self._auth_failures: dict[str, list[float]] = {}
        self._pending: dict[str, int] = {}                 # connections not authenticated yet, per IP
        self._pending_warned: dict[str, float] = {}
        self._ssl: ssl.SSLContext | None = None

    # ----------------------------------------------------------------------------------
    # Lifecycle
    # ----------------------------------------------------------------------------------
    def _ssl_context(self) -> ssl.SSLContext | None:
        certfile = self.pulsestats_handler.config.get("PulseStats.TLS.certfile", "")
        keyfile = self.pulsestats_handler.config.get("PulseStats.TLS.keyfile", "")
        if not certfile:
            return None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile, keyfile or None)
        return context

    async def start(self) -> None:
        self._ssl = self._ssl_context()          # loads the certificate: once
        # Plain TCP even with TLS: the connection is upgraded in _on_client once its IP is whitelisted. With ssl= here
        # asyncio ran the TLS handshake (60 s timeout) for any peer before the whitelist was checked.
        self._server = await asyncio.start_server(self._on_client, self.host, self.port)
        self.logger.info("Listening on %s:%d%s", self.host, self.bound_port, " (TLS)" if self._ssl else "")

    @property
    def bound_port(self) -> int:
        """The real port (useful when the configured port is 0 = pick a free one, as the tests do)."""
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
        for connection in list(self._connections):
            await connection.close()
        # Closing a socket only starts the cleanup of its server: the client task still disconnects the players (the
        # player_disconnect event, the session rows) and flushes. Wait for it, otherwise the final flush runs before it
        # and asyncio.run() cancels it halfway when the daemon exits.
        tasks = [task for task in self._client_tasks if not task.done()]
        if tasks:
            _done, pending = await asyncio.wait(tasks, timeout=_CLEANUP_TIMEOUT_SECONDS)
            if pending:
                self.logger.warning("%d connection(s) did not finish their cleanup within %ss", len(pending),
                                    _CLEANUP_TIMEOUT_SECONDS)
        if self._server is not None:
            try:
                await asyncio.wait_for(self._server.wait_closed(), 5.0)
            except Exception:
                pass
            self._server = None

    # ----------------------------------------------------------------------------------
    # Auth throttle (a few wrong tokens from one IP and its short tokens are not even checked for a minute)
    # ----------------------------------------------------------------------------------
    def _is_blocked(self, ip: str) -> bool:
        now = time.monotonic()
        recent = [t for t in self._auth_failures.get(ip, []) if now - t < _AUTH_FAILURE_WINDOW]
        if recent:
            self._auth_failures[ip] = recent
        else:
            self._auth_failures.pop(ip, None)
        return len(recent) >= _MAX_AUTH_FAILURES

    def _note_failure(self, ip: str) -> None:
        self._auth_failures.setdefault(ip, []).append(time.monotonic())

    def _claim_pending(self, ip: str) -> bool:
        if self._pending.get(ip, 0) >= _MAX_PENDING_PER_IP or sum(self._pending.values()) >= _MAX_PENDING:
            return False
        self._pending[ip] = self._pending.get(ip, 0) + 1
        return True

    def _release_pending(self, ip: str) -> None:
        left = self._pending.get(ip, 0) - 1
        if left > 0:
            self._pending[ip] = left
        else:
            self._pending.pop(ip, None)

    # ----------------------------------------------------------------------------------
    # One client
    # ----------------------------------------------------------------------------------
    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._client_tasks.add(task)
            task.add_done_callback(self._client_tasks.discard)
        peername = writer.get_extra_info("peername")
        peer_ip = str(peername[0]) if peername else ""
        connection = Connection(reader, writer, peer_ip, self.max_per_second)

        if not is_ip_whitelisted(peer_ip, self.whitelist):
            self.logger.info("Blocked %s (not whitelisted)", peer_ip)
            await connection.close()
            return
        if not self._claim_pending(peer_ip):
            now = time.monotonic()
            if now - self._pending_warned.get(peer_ip, -_AUTH_FAILURE_WINDOW) >= _AUTH_FAILURE_WINDOW:
                if len(self._pending_warned) > 1024:
                    self._pending_warned.clear()
                self._pending_warned[peer_ip] = now          # one line a minute, not one per socket of a flood
                self.logger.warning("Refused %s: too many connections waiting for their handshake", peer_ip)
            await connection.close()
            return

        self._connections.add(connection)
        server: Server | None = None
        try:
            try:
                if self._ssl is None or await self._start_tls(writer, peer_ip):
                    server = await self._handshake(connection)
            finally:
                self._release_pending(peer_ip)
            if server is None:
                return
            await self._server_loop(server, connection)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception("Unexpected error with peer %s", peer_ip)
        finally:
            self._connections.discard(connection)
            if server is not None:
                await self.pulsestats_handler.server_manager.disconnect(server, connection)
            else:
                await connection.close()

    async def _start_tls(self, writer: asyncio.StreamWriter, peer_ip: str) -> bool:
        assert self._ssl is not None
        try:
            await writer.start_tls(self._ssl, ssl_handshake_timeout=HANDSHAKE_TIMEOUT_SECONDS)
        except (asyncio.TimeoutError, ConnectionError, OSError) as e:       # ssl.SSLError is an OSError
            self.logger.info("TLS handshake with %s failed: %s", peer_ip, e)
            return False
        return True

    async def _handshake(self, connection: Connection) -> Server | None:
        """The first packet must be {"token": "...", "version": 1}."""
        peer_ip = connection.peer_ip
        try:
            # a token and a version: anything bigger is not a hello, and must not cost a megabyte of buffer per socket
            hello = await asyncio.wait_for(connection.read_message(MAX_HELLO_SIZE), HANDSHAKE_TIMEOUT_SECONDS)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ProtocolError):
            # Not a wrong token: a port check, a scanner, a peer that closed or sent garbage. Counting these locked
            # every game server of a shared IP out (the Docker gateway of a whole host) for no guess at all.
            return None

        server_manager = self.pulsestats_handler.server_manager
        token = hello.get("token")
        throttled = self._is_blocked(peer_ip)
        owner = None
        if not throttled or (isinstance(token, str) and len(token) >= _TOKEN_LENGTH_PAST_THROTTLE):
            owner = server_manager.token_owner(token)
        if owner is None:
            if not throttled:           # while it is, no log line per attempt and no new failure
                self._note_failure(peer_ip)
                self.logger.warning("Authentication failed from %s: invalid token provided.", peer_ip)
            # the reply is what makes the core plugin wait PS_AUTH_RETRY_DELAY before it tries again
            await self._send_quietly(connection, {"success": False, "error": "Invalid token provided."})
            return None
        server = server_manager.authenticate(token)
        if server is None:              # the right token of a disabled server: not a guess, not a failure
            self.logger.info("Refused %s from %s: the server is disabled.", owner, peer_ip)
            await self._send_quietly(connection, {"success": False, "error": "This server is disabled."})
            return None

        version = hello.get("version", PROTOCOL_VERSION)
        if version != PROTOCOL_VERSION:
            await self._send_quietly(connection, {"success": False, "error": f"Unsupported protocol version {version}"})
            return None

        try:
            await server_manager.connect(server, connection)
            await connection.send({
                "success": True,
                "id": server.id,
                "version": PROTOCOL_VERSION,
                "last_seq": server.last_seq,                       # resend events with seq > last_seq
                "heartbeat": max(1.0, self.idle_timeout / 3),      # send {"method":"ping"} at least this often (seconds)
                "config_count": server.config.count(),
                "config": server.config.to_flat(),
                "main_player_stat": server.main_player_stat or "",
                # #254: MinPlayers and who counts as a player, so the plugin stops sending what would be dropped.
                # Sent again as {"method": "counting"} whenever it changes (Server.notify_counting).
                "counting": server.counting_state(),
                # #753: this daemon knows the ranking pause of an event (the `paused` flag of an event and the
                # `ranking_pause` item). A plugin talking to one that does not drops what it would count instead.
                "ranking_pause": True,
            })
        except BaseException:
            # connect() has already made this connection the server's (online, offline_since cleared, is_online=1
            # written). A reply that cannot be sent (the peer reset right after its hello) or a server entity that
            # cannot be loaded must still run the disconnect cleanup: _on_client only does it for a server this
            # method returned, and without it the server stayed half-connected, its event periods never closed.
            await server_manager.disconnect(server, connection)
            raise
        # from now on the plugin reads a frame as a reply or a notice, no longer as its handshake reply
        connection.handshake_sent = True
        self.logger.info("Server %s authenticated successfully.", server)
        # the handshake IS the state the plugin now has: remember it so the first change is what gets sent
        server.remember_counting()
        return server

    async def _server_loop(self, server: Server, connection: Connection) -> None:
        api = self.pulsestats_handler.api
        while not connection.closed:
            try:
                data = await asyncio.wait_for(connection.read_message(), self.idle_timeout)
            except asyncio.TimeoutError:
                self.logger.info("Server %s was idle for %ss, disconnecting.", server, self.idle_timeout)
                return
            except (asyncio.IncompleteReadError, ConnectionError):
                return  # normal disconnect
            except ProtocolError as e:
                self.logger.warning("Server %s sent a bad packet: %s", server, e)
                await self._send_quietly(connection, {"success": False, "error": {"message": str(e)}})
                return

            if not connection.limiter.allow():
                if _is_event_push(data):
                    # An event push refused here was lost: the plugin numbered its events and never sends a push
                    # twice on one connection, so the next push moved last_seq past them. It waits for the next
                    # second instead, which slows this connection down just the same (the loop reads nothing
                    # meanwhile) without dropping anything.
                    await connection.limiter.wait()
                else:
                    await self._send_quietly(
                        connection, {"request_id": data.get("request_id", -1), "success": False,
                                     "error": {"message": "Rate limit exceeded"}},
                    )
                    continue

            response = await api.handle_server_request(server, data)
            if response is None:
                continue
            try:
                await connection.send(response)
            except ConnectionError:
                return  # gone before its answer: the game server restarted or changed map, a normal disconnect
            except asyncio.TimeoutError:
                self.logger.info("Server %s did not read its answer in time, disconnecting.", server)
                return

    @staticmethod
    async def _send_quietly(connection: Connection, data: dict) -> None:
        try:
            await connection.send(data, timeout=3.0)
        except Exception:
            pass
