"""
server/ServerManager.py

Loads the servers, authenticates connections (tokens are stored hashed and looked up in a dict) and owns the
connect / disconnect lifecycle. Every server also gets its "server" entity.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping, TYPE_CHECKING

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
        """
        Synchronous load: each server loads ITS OWN schema from the database.

        A server that is already loaded is skipped, so this can be called again on a running daemon (the web API
        does it after adding a server) without throwing away the in-memory state of the servers that are connected.
        """
        known = len(self.servers)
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
                main_player_stat=row.get("main_player_stat"),
            )
            self.add_server(server)
            server.load()   # after construction: building a Server has no side effect
        if known:
            self.logger.info("%d new server(s) loaded (%d total)", len(self.servers) - known, len(self.servers))
        else:
            self.logger.info("%d server(s) loaded", len(self.servers))

    def add_server(self, server: Server) -> None:
        self.servers[server.id] = server
        self._by_token_hash[server.token_hash] = server
        server.game.add_server(server)

    def set_token_hash(self, server: Server, token_hash: str) -> None:
        """
        A new token was generated for `server` (the panel rotates it). The lookup table authenticate() uses is
        keyed by the hash, so it has to be re-keyed here; the old token stops working immediately.
        """
        self._by_token_hash.pop(server.token_hash, None)
        server.token_hash = token_hash
        self._by_token_hash[token_hash] = server

    async def prepare_servers(self) -> None:
        """
        Create the 'server' entity of every server (needs the event loop because entities load lazily).
        """
        for server in self.servers.values():
            await self.ensure_server_entity(server)
            overrides = await asyncio.to_thread(self.pulsestats_handler.repository.load_server_config, server.id)
            server.config.set_overrides(overrides)

    async def ensure_server_entity(self, server: Server) -> None:
        if server.entity is not None:
            return
        em = server.entity_manager
        entity = await em.get_or_create_entity(em.server_entity_type, server.short_name)
        if entity is not None:
            server.entity = entity

    # ----------------------------------------------------------------------------------
    # Authentication / connection lifecycle
    # ----------------------------------------------------------------------------------
    def authenticate(self, token: Any) -> Server | None:
        """Return the server owning `token`, or None. Only the hash is compared (dict lookup)."""
        if not isinstance(token, str) or not 0 < len(token) <= 256:
            return None
        server = self._by_token_hash.get(hash_token(token))
        if server is None or server.disabled:
            return None
        return server

    def get_server_by_id(self, server_id: int) -> Server | None:
        return self.servers.get(server_id)

    async def connect(self, server: Server, connection: Connection) -> None:
        """Make `connection` THE connection of `server`, closing a previous one (reconnect)."""
        previous = server.connection
        server.connection = connection
        if previous is not None and previous is not connection:
            self.logger.warning("Server %s reconnected, closing its previous connection", server)
            await previous.close()
            # The old connection's own cleanup sees it was replaced and does nothing, and the plugin announces every
            # player again after the handshake. So the sessions of the old connection end here: a player who left
            # while the connection was down would otherwise stay online (and keep adding playtime) until the server
            # disconnects for good.
            await server.player_manager.clear()

        repo = self.pulsestats_handler.repository
        try:
            overrides = await asyncio.to_thread(repo.load_server_config, server.id)
            server.config.set_overrides(overrides)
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
        await server.player_manager.clear()
        try:
            await server.flush()
            await server.save_runtime(is_online=0)             # nobody is online any more: the count is 0 too
        except Exception:
            self.logger.exception("Error while cleaning up server %s", server)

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
