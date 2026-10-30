"""
server/Server.py

The Server object = the INFRASTRUCTURE side of a game server (token, connection, config, who is online,
unsaved events) and the owner of ITS OWN entity manager and event manager, as in your original design:
    server.entity_manager   entity types, stat/info definitions and entities of THIS server
    server.event_manager    event types and event processing of THIS server
    server.player_manager   who is online on this server right now
Servers never share definitions or entities, even when they run the same game.

Its STATS side is a separate Entity of type "server" (`self.entity`). So: is a server an entity? Yes -
through composition, not inheritance. If Server extended Entity it would also own the EntityManager that
owns entities, a cycle.

Fixed from the original:
  [FIX] The managers ran database queries INSIDE __init__ (and EventManager depended on a flag that is only
        set after the servers are constructed). Construction is now side-effect free; ServerManager calls
        `server.load()` once the server exists.
  [FIX] It stored a raw socket and disconnect() closed it (reconnect race, see Connection).
  [REMOVED] `max_clients` hardcoded to 10 for PlayerManager.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Mapping, TYPE_CHECKING

from pulsestats.core.Batch import BufferedEvent, FlushBatch
from pulsestats.entity.EntityManager import EntityManager
from pulsestats.event.EventManager import EventManager
from pulsestats.period.PeriodManager import PeriodManager
from pulsestats.player.PlayerManager import PlayerManager
from pulsestats.server.Connection import Connection
from pulsestats.server.ServerConfig import ServerConfig

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.entity.Entity import Entity
    from pulsestats.game.Game import Game

# [NEW] Safety valve: if the database is down for a long time, raw events pile up in memory.
MAX_BUFFERED_EVENTS = 50_000


class Server:
    def __init__(
        self,
        pulsestats_handler: PulseStatsHandler,
        game: Game,
        id: int,
        token_hash: str,
        name: str,
        short_name: str,
        ip: str,
        port: int,
        hidden: bool = False,
        disabled: bool = False,
        last_event_seq: int = 0,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.game = game
        self.id = id
        self.token_hash = token_hash
        self.name = name
        self.short_name = short_name
        self.ip = ip
        self.port = port
        self.hidden = hidden
        self.disabled = disabled

        self.repository = pulsestats_handler.repository
        self.config = ServerConfig(pulsestats_handler.config["ServerConfig_Default"])

        # [CHANGED] per-server managers (they were per game in my first rewrite, which you did not want)
        self.entity_manager = EntityManager(self, self.repository)
        self.event_manager = EventManager(self, self.repository)
        self.player_manager = PlayerManager(self)
        self.period_manager = PeriodManager(self, self.repository)      # [NEW] periods + awards

        # only one flush at a time (periodic loop, disconnect and shutdown can all ask for one)
        self._flush_lock = asyncio.Lock()
        self.connection: Connection | None = None
        self.entity: Entity | None = None   # the "server" entity, created by ServerManager.prepare_servers()

        self.last_request_id: int = 0      # your original auto-id counter for requests that send no id

        # ---- event sequence / dedupe ---------------------------------------------------------
        self.last_seq: int = int(last_event_seq or 0)        # highest seq accepted
        self.flushed_seq: int = self.last_seq                # highest seq written to the database
        self.event_buffer: deque[BufferedEvent] = deque()

        # ---- runtime info reported by the plugin -------------------------------------------------
        self.max_players_count: int = 0
        self.current_map: str = ""
        # -inf, not 0: time.monotonic() can be < 30s on a freshly booted machine, which would skip the first write
        self._runtime_written_at: float = float("-inf")

    # ----------------------------------------------------------------------------------
    # Schema
    # ----------------------------------------------------------------------------------
    def load(self) -> None:
        """Startup: read this server's schema (types, definitions, events) from the database."""
        self.entity_manager.load()
        self.event_manager.fetch_event_types()
        # [NEW] after a crash: sessions that were open are closed at their last heartbeat, open periods are resumed
        closed = self.repository.close_stale_sessions(self.id)
        if closed:
            self.logger.info("[%s] closed %d stale player session(s)", self.short_name, closed)
        self.period_manager.load()

    async def apply_schema_bundle(self, bundle: Mapping[str, Any]) -> tuple[dict[str, int], list[str]]:
        """
        Register a whole schema at once (a game pack file, or a plugin's "register bundle" request):
            {"entity_types": [...], "infos": [...], "stats": [...], "events": [...]}
        Order matters (types before what references them) and one bad item does not stop the rest.
        Returns ({"entity_types": n, ...}, ["error message", ...]).
        """
        em = self.entity_manager
        plan = (
            ("entity_types", em.manage_entity_type_registry),
            ("infos", em.info_manager.manage_info_registry),
            ("stats", em.stat_manager.manage_stat_registry),
            ("events", self.event_manager.manage_event_registry),
        )
        counts: dict[str, int] = {}
        errors: list[str] = []
        for key, handler in plan:
            items = bundle.get(key) or []
            if not isinstance(items, list):
                errors.append(f"'{key}' must be a list")
                continue
            counts[key] = 0
            for item in items:
                try:
                    await handler(item)
                    counts[key] += 1
                except ValueError as e:
                    label = (item.get("code") or item.get("stat_key") or item.get("info_key")
                             or item.get("event_name")) if isinstance(item, dict) else "?"
                    errors.append(f"{key}[{label}]: {e}")
        return counts, errors

    # ----------------------------------------------------------------------------------
    # Persistence
    # ----------------------------------------------------------------------------------
    async def flush(self) -> int:
        """
        Write everything that changed since the last flush in ONE transaction (stat values, info values,
        raw events, last acknowledged seq). Returns the number of rows written.

        If the write fails, the snapshot is put back (dirty flags + buffered events) so the next flush retries
        it; nothing is lost and nothing is written twice.
        """
        async with self._flush_lock:
            batch = FlushBatch()
            restore = self.entity_manager.collect_dirty(batch)
            period_restore = self.period_manager.collect_dirty(batch)      # [NEW] counters of the open periods
            events = self.take_buffered_events()
            batch.events.extend(events)
            if self.last_seq > self.flushed_seq:
                batch.server_seqs[self.id] = self.last_seq

            if batch.is_empty:
                return 0
            try:
                await asyncio.to_thread(self.repository.write_batch, batch)
            except Exception:
                self.entity_manager.restore_dirty(restore)
                self.period_manager.restore_dirty(period_restore)
                self.requeue_events(events)
                raise

            if self.id in batch.server_seqs:
                self.flushed_seq = batch.server_seqs[self.id]
            return len(batch.stat_values) + len(batch.info_values) + len(batch.events) + len(batch.period_stats)

    # ----------------------------------------------------------------------------------
    @property
    def is_online(self) -> bool:
        return self.connection is not None and not self.connection.closed

    @property
    def current_players_count(self) -> int:
        return self.player_manager.human_count

    def accept_seq(self, seq: Any) -> bool:
        """
        True if this event is new. The plugin numbers events 1,2,3,... per server and resends everything
        after `last_seq` (given in the handshake) after a reconnect; anything <= last_seq was already
        processed, so it is a duplicate and must not count twice.
        """
        if seq is None:
            return True
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise ValueError("seq must be a non-negative integer")
        if seq <= self.last_seq:
            return False
        self.last_seq = seq
        return True

    def buffer_event(self, event: BufferedEvent) -> None:
        if len(self.event_buffer) >= MAX_BUFFERED_EVENTS:
            self.event_buffer.popleft()
            self.logger.warning("[%s] event buffer is full, dropping the oldest event (is the database down?)", self.short_name)
        self.event_buffer.append(event)

    def take_buffered_events(self) -> list[BufferedEvent]:
        events = list(self.event_buffer)
        self.event_buffer.clear()
        return events

    def requeue_events(self, events: list[BufferedEvent]) -> None:
        """A flush failed: put the events back in FRONT of anything buffered meanwhile."""
        self.event_buffer.extendleft(reversed(events))

    def runtime_write_due(self, min_interval: float = 10.0) -> bool:
        """Throttle for `update_server_runtime` writes (map/players change often)."""
        now = time.monotonic()
        if now - self._runtime_written_at >= min_interval:
            self._runtime_written_at = now
            return True
        return False

    # ----------------------------------------------------------------------------------
    def to_context(self) -> dict[str, Any]:
        """`server.map`, `server.players`, `server.stats.rounds` ... in expressions."""
        context: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "short_name": self.short_name,
            "players": self.player_manager.human_count,
            "max_players": self.max_players_count,
            "map": self.current_map,
        }
        if self.entity is not None:
            entity_context = self.entity.to_context()
            context["stats"] = entity_context["stats"]
            context["infos"] = entity_context["infos"]
        else:
            context["stats"], context["infos"] = {}, {}
        return context

    def __str__(self) -> str:
        return f"{self.name} ({self.ip}:{self.port})"
