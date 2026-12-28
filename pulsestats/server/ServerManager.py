"""
server/ServerManager.py

Loads the servers, authenticates connections (tokens are stored hashed and looked up in a dict) and owns the
connect / disconnect lifecycle. Every server also gets its "server" entity.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any, TYPE_CHECKING

from pulsestats.server.Connection import Connection
from pulsestats.server.Server import Server
from pulsestats.utils.common import hash_token, utcnow, validate_data

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler


class ServerManager:
    CONFIG_FIELDS = {
        "key": {
            "essential": True,
            "validator": lambda x: isinstance(x, str) and 0 < len(x) <= 128,
            "error_msg": "config key must be a dotted identifier like 'section.key'",
        },
        "default": {
            "essential": True,
            "validator": lambda x: isinstance(x, (str, int, float, bool)),
            "error_msg": "config default must be a string, number or boolean",
        },
        "description": {
            "essential": False,
            "validator": lambda x: x is None or isinstance(x, str),
            "error_msg": "description must be a string",
        },
    }

    def __init__(self, pulsestats_handler: PulseStatsHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.servers: dict[int, Server] = {}
        self._by_token_hash: dict[str, Server] = {}

    # ----------------------------------------------------------------------------------
    # Loading
    # ----------------------------------------------------------------------------------
    def fetch_servers(self) -> None:
        """Synchronous startup load: each server loads ITS OWN schema from the database."""
        for server in self.load_new_servers():
            self.add_server(server)
        self.logger.info("%d server(s) loaded", len(self.servers))

    def load_new_servers(self) -> list[Server]:
        """
        Build and load (schema, open periods) the servers of the table that are not loaded yet, WITHOUT registering
        them. On a running daemon the web API calls this in a worker thread after adding a server, then registers
        the result with add_server() on the event loop: the loops that iterate `servers` (flush, ticks, schedules)
        only ever see fully loaded servers, and no dict is changed from another thread.
        """
        servers: list[Server] = []
        for row in self.pulsestats_handler.repository.load_servers():
            if row["id"] in self.servers:
                continue
            game = self.pulsestats_handler.game_manager.get_game_by_id(row["game_id"])
            if game is None:
                self.logger.warning("Server '%s' belongs to unknown game id %s", row["short_name"], row["game_id"])
                continue
            server = Server(
                self.pulsestats_handler, game, id=row["id"], token_hash=row["token_hash"], name=row["name"],
                short_name=row["short_name"], ip=row["ip"], port=row["port"], hidden=bool(row["hidden"]),
                disabled=bool(row["disabled"]), last_event_seq=row["last_event_seq"],
                main_player_stat=row.get("main_player_stat"), image=row.get("image"),
                thumbnail=row.get("thumbnail"), name_from_hostname=bool(row.get("name_from_hostname")),
            )
            server.load()   # after construction: building a Server has no side effect
            servers.append(server)
        return servers

    def add_server(self, server: Server) -> None:
        self.servers[server.id] = server
        self._by_token_hash[server.token_hash] = server
        server.game.add_server(server)

    def remove_server(self, server: Server) -> None:
        """The web API deleted `server`: forget it everywhere add_server() put it."""
        self.servers.pop(server.id, None)
        if self._by_token_hash.get(server.token_hash) is server:
            del self._by_token_hash[server.token_hash]
        server.game.remove_server(server)

    def set_token_hash(self, server: Server, token_hash: str) -> None:
        """
        A new token was generated for `server` (the panel rotates it). The lookup table authenticate() uses is
        keyed by the hash, so it has to be re-keyed here; the old token stops working immediately.
        """
        self._by_token_hash.pop(server.token_hash, None)
        server.token_hash = token_hash
        self._by_token_hash[token_hash] = server

    async def drop_connection(self, server: Server, reason: str) -> None:
        """
        Close the live connection of `server`: its token was replaced or the server was disabled. Without this, a
        connection made with a leaked token kept every right until it dropped by itself (a ping every 40 s is
        enough). The connection's own cleanup (StatsServer -> disconnect) ends the sessions; the plugin reconnects
        and gets in again only with the token it has now, and not at all while the server is disabled.
        """
        connection = server.connection
        if connection is None or connection.closed:
            return
        self.logger.warning("Closing the connection of server %s: %s", server, reason)
        await connection.close()

    async def prepare_servers(self) -> None:
        """
        Create the 'server' entity of every server (needs the event loop because entities load lazily).
        """
        for server in list(self.servers.values()):     # a snapshot: the web API may add a server meanwhile
            await self.ensure_server_entity(server)
            await self.load_server_config(server)

    async def ensure_server_entity(self, server: Server) -> None:
        if server.entity is not None:
            return
        em = server.entity_manager
        entity = await em.get_or_create_entity(em.server_entity_type, server.short_name)
        if entity is not None:
            server.entity = entity

    async def load_server_config(self, server: Server) -> None:
        """The server's overrides and its game's defaults (a pack's server_config), from the database."""
        repo = self.pulsestats_handler.repository
        overrides = await asyncio.to_thread(repo.load_server_config, server.id)
        own = getattr(repo, "load_server_config_descriptions", None)
        own_formulas = getattr(repo, "load_server_config_formulas", None)
        server.config.set_overrides(overrides, await asyncio.to_thread(own, server.id) if own is not None else {},
                                    await asyncio.to_thread(own_formulas, server.id) if own_formulas is not None else {})
        game_id = getattr(getattr(server, "game", None), "id", None)
        loader = getattr(repo, "load_game_config_defaults", None)
        if game_id is not None and loader is not None:
            describe = getattr(repo, "load_game_config_descriptions", None)
            descriptions = await asyncio.to_thread(describe, game_id) if describe is not None else {}
            formulas_of = getattr(repo, "load_game_config_formulas", None)
            formulas = await asyncio.to_thread(formulas_of, game_id) if formulas_of is not None else {}
            server.config.set_game_defaults(await asyncio.to_thread(loader, game_id), descriptions, formulas)
        # the config groups that are on right now go on top (a Christmas event that started while we were down)
        await server.config_groups.reload()

    # ----------------------------------------------------------------------------------
    # Authentication / connection lifecycle
    # ----------------------------------------------------------------------------------
    def authenticate(self, token: Any) -> Server | None:
        """Return the server owning `token`, or None (also for a disabled server). Only the hash is compared."""
        server = self.token_owner(token)
        if server is None or server.disabled:
            return None
        return server

    def token_owner(self, token: Any) -> Server | None:
        """The server `token` belongs to, disabled or not (a dict lookup of its hash)."""
        if not isinstance(token, str) or not 0 < len(token) <= 256:
            return None
        return self._by_token_hash.get(hash_token(token))

    def get_server_by_id(self, server_id: int) -> Server | None:
        return self.servers.get(server_id)

    async def connect(self, server: Server, connection: Connection) -> None:
        """
        Make `connection` THE connection of `server`, closing a previous one (reconnect).

        `server.connection` is set before anything is awaited, so a token rotation or a disabled server finds this
        connection to close. The rest waits for the cleanup of a connection that dropped just before (disconnect):
        the plugin announces the players after the handshake, and that cleanup would end the sessions it opened.
        """
        previous = server.connection
        server.connection = connection
        # #254: nothing may send a counting frame until this connection's handshake has gone out - the plugin
        # reads the first frame it gets as its handshake reply. The sessions of the old connection end a few
        # lines below, and each of those would otherwise be a change worth telling the new socket about.
        server.forget_counting()
        server.new_connection()                                # #753: its first `push server` says if it is paused
        # Its uptime (#236). A reconnect inside the grace keeps the moment it already had, for the same reason the
        # event periods below survive one: the plugin comes back in seconds, the map is still the same map, and the
        # game server never restarted. Past the grace it IS a new session of that server, so the clock starts over.
        if server.connected_since is None or self._offline_longer_than_the_grace(server):
            server.connected_since = utcnow()
        server.offline_since = None                            # back within the grace: its event periods go on
        async with server.lifecycle_lock:
            if previous is not None and previous is not connection:
                self.logger.warning("Server %s reconnected, closing its previous connection", server)
                await previous.close()
                # The old connection's own cleanup sees it was replaced and does nothing, and the plugin announces
                # every player again after the handshake. So the sessions of the old connection end here: a player who
                # left while the connection was down would otherwise stay online (and keep adding playtime) until the
                # server disconnects for good.
                await server.player_manager.clear()

            repo = self.pulsestats_handler.repository
            try:
                await self.load_server_config(server)
                await asyncio.to_thread(repo.update_server_runtime, server.id, is_online=1, last_connected=utcnow())
            except Exception:
                self.logger.exception("Could not refresh server %s from the database", server)
            await self.ensure_server_entity(server)

    async def disconnect(self, server: Server, connection: Connection) -> None:
        """
        Only tears down state when `connection` is still the server's CURRENT connection. If the
        server already reconnected, this is the old loop cleaning up and must not touch the new one.
        """
        await connection.close()
        if server.connection is not connection:
            return
        server.connection = None
        went_offline = utcnow()
        server.connected_since = None                          # it has no uptime while it is not up
        server.forget_counting()                               # #254: the next handshake carries the state again
        async with server.lifecycle_lock:                      # a new connection waits for this (connect)
            await server.player_manager.clear()
            try:
                await server.flush()
                await server.save_runtime(is_online=0)         # nobody is online any more: the count is 0 too
            except Exception:
                self.logger.exception("Error while cleaning up server %s", server)
        # Set once the players' disconnects are counted, so a period closed for it has them. A daemon that stops
        # closes every connection too, but the game servers are still running their maps: that is not them going
        # offline, and their periods are resumed by the next start (PeriodManager.load). Nor is a server that
        # reconnected while this cleanup ran.
        if not self.pulsestats_handler.stopping and server.connection is None:
            server.offline_since = went_offline

    def _offline_longer_than_the_grace(self, server: Server) -> bool:
        """
        Whether this server was away long enough for the reconnect to be a new session of it.

        The same threshold `PeriodManager.close_offline_periods` uses, read the same way: inside it, a drop is a
        drop in the link and nothing happened to the game server; past it, the daemon has already closed that
        server's event periods, so pretending its uptime continued would contradict its own history.
        """
        since = server.offline_since
        if since is None:
            return False
        grace = float(self.pulsestats_handler.config.get("PulseStats.OfflineGraceSeconds", 120) or 0)
        return (utcnow() - since).total_seconds() >= grace

    # ----------------------------------------------------------------------------------
    # Server config
    # ----------------------------------------------------------------------------------
    async def manage_server_config_registry(self, data: Mapping[str, Any] | list, server: Server) -> int:
        """
        A plugin registers config keys with their defaults:
            {"key": "css_zescape.human_damage_points", "default": 1, "description": "..."}
        (one object or a list). Returns how many were registered. Persisting happens only for admin
        overrides (pulsestats_servers_config); definitions are re-sent on every connect.
        """
        items = data if isinstance(data, list) else [data]
        count = 0
        for item in items:
            if not isinstance(item, Mapping):
                raise ValueError("config entry must be an object")
            validate_data(self.CONFIG_FIELDS, item)
            server.config.add_definition(item["key"], item["default"], item.get("description"))
            count += 1
        return count
