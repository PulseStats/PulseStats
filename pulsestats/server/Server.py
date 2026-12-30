"""
server/Server.py

The Server object = the INFRASTRUCTURE side of a game server (token, connection, config, who is online,
unsaved events) and the owner of ITS OWN managers:
    server.entity_manager   entity types, stat/info definitions and entities of THIS server
    server.event_manager    event types and event processing of THIS server
    server.player_manager   who is online on this server right now
    server.period_manager   periods, period counters and awards of this server
Servers never share definitions or entities, even when they run the same game.

Its STATS side is a separate Entity of type "server" (`self.entity`): composition, not inheritance. If Server
extended Entity it would also own the EntityManager that owns entities, a cycle.

Building a Server has no side effect: ServerManager calls `server.load()` once the server exists.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Any, Mapping, TYPE_CHECKING

from pulsestats.entity.sections import unsectioned
from pulsestats.Constants import INT64_MAX
from pulsestats.core.Batch import PUSHED_PAUSE, STAT_CHANGE_REASON, BufferedEvent, FlushBatch, StatChangeRow
from pulsestats.core.Repository import RankingRules
from pulsestats.entity.EntityManager import EntityManager
from pulsestats.event.EventManager import EventManager
from pulsestats.event.builtin import RANKING_PAUSE_EVENT
from pulsestats.period.PeriodManager import PeriodManager
from pulsestats.player.PlayerManager import PlayerManager
from pulsestats.resolvers.ContextResolver import LazyView
from pulsestats.schedule.ScheduleManager import ScheduleManager
from pulsestats.server.ConfigGroups import ConfigGroupManager
from pulsestats.server.Connection import Connection
from pulsestats.server.ServerConfig import ServerConfig
from pulsestats.utils.common import from_unix, utcnow

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityType import EntityType
    from pulsestats.entity.stat.stat import EntityStatDefinition
    from pulsestats.game.Game import Game

# Safety valve: if the database is down for a long time, raw events pile up in memory. The cap holds for the raw
# events and for the main stat's change rows alike, the oldest going first, a failed flush's batch included.
MAX_BUFFERED_EVENTS = 50_000
# A full buffer drops on every event: it says so when it starts, then at most once per this many seconds, with counts.
BUFFER_DROP_LOG_SECONDS = 60.0
# The ranking pause (#753) starts when the game server says it did, at most this many seconds before the daemon heard
MAX_PAUSE_LAG_SECONDS = 600.0


# the rules of player_disconnect that add a visit's seconds up as they are -> the key of session_seconds they read
SESSION_SECONDS_FIELDS = {"event.playtime": "active", "event.session_time": "total", "event.afk_time": "afk",
                          "event.spec_time": "spec"}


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
        main_player_stat: str | None = None,
        image: str | None = None,
        thumbnail: str | None = None,
        name_from_hostname: bool = False,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.game = game
        self.id = id
        self.token_hash = token_hash
        self.name = name
        # the name follows the game server's own `hostname`; what that is now, once its core plugin said it
        self.name_from_hostname = name_from_hostname
        self.hostname: str | None = None
        self.short_name = short_name
        self.ip = ip
        self.port = port
        self.hidden = hidden
        self.disabled = disabled
        # pulsestats_servers.main_player_stat: the stat players are ranked by by default (see main_stat)
        self.main_player_stat = main_player_stat or None
        # one warning per source that names a stat players cannot be ranked by, not one per leaderboard request
        self._main_stat_warned: set[str] = set()
        # one warning per type.main_stat that cannot be ranked, not one per leaderboard request
        self._type_main_stat_warned: set[str] = set()
        # paths/URLs the website renders: `image` is the banner, `thumbnail` the small icon
        self.image = image
        self.thumbnail = thumbnail

        self.repository = pulsestats_handler.repository
        self.config = ServerConfig(pulsestats_handler.config["ServerConfig_Default"])

        # every server has its own managers: servers never share definitions or entities
        self.entity_manager = EntityManager(self, self.repository)
        self.event_manager = EventManager(self, self.repository)
        self.player_manager = PlayerManager(self)
        self.period_manager = PeriodManager(self, self.repository)      # periods + awards
        self.schedule_manager = ScheduleManager(self, self.repository)  # operator-configured maintenance
        self.config_groups = ConfigGroupManager(self, self.repository)  # seasonal config values (Christmas...)

        # only one flush at a time (periodic loop, disconnect and shutdown can all ask for one)
        self._flush_lock = asyncio.Lock()
        # held while the sessions of a connection that ended are closed: the next one's handshake waits for it
        self.lifecycle_lock = asyncio.Lock()
        self.connection: Connection | None = None
        # When the server went offline, None while it is connected. It starts offline: after a daemon restart it is
        # offline until the plugin reconnects, and the period manager closes its event periods if that never happens.
        self.offline_since: datetime | None = utcnow()
        # Since when it has been online - its uptime (#236). None while it is offline. A reconnect inside
        # PulseStats.OfflineGraceSeconds KEEPS it, the same rule that keeps a map period through a network drop:
        # the game server did not restart, the link blinked, and an uptime that resets on a blink is not uptime.
        # In memory and not read back from pulsestats_servers.last_connected, which is a different fact (when the
        # link was last established) and would make a listing of servers a query per row.
        self.connected_since: datetime | None = None
        self.entity: Entity | None = None   # the "server" entity, created by ServerManager.prepare_servers()

        self.last_request_id: int = 0      # auto-id for requests that send no request_id

        # ---- event sequence / dedupe ---------------------------------------------------------
        self.last_seq: int = int(last_event_seq or 0)        # highest seq accepted
        # Highest seq whose event is completely processed: what a flush writes. An event is accepted (last_seq) before
        # it is processed, and processing it can wait for the database (a new player, map or weapon to load); a
        # flush that ran meanwhile wrote last_seq without the event's changes, the plugin was told it was stored
        # and forgot it, and a crash before the next flush lost it.
        self.processed_seq: int = self.last_seq
        self.flushed_seq: int = self.last_seq                # highest seq written to the database
        self.event_buffer: deque[BufferedEvent] = deque()
        # the main player stat's changes since the last flush, with why each happened (#363)
        self.stat_change_buffer: deque[StatChangeRow] = deque()
        # the breakdowns kept by event (#776, EntityType.breakdown_events) not written yet: (scope entity id, player
        # id, stat id) -> what the events added, and (scope entity id, player id) -> when the last of them did
        self.event_breakdown_stats: dict[tuple[int, int, int], float] = {}
        self.event_breakdown_players: dict[tuple[int, int], datetime] = {}
        # a failed flush that may be stored after all (_settle_failed_flush): the seq it wrote, its rows, which are
        # back in the buffers, and what it adds to the breakdowns, which waits here
        self._failed_flush: tuple[int, list[BufferedEvent], list[StatChangeRow],
                                  dict[tuple[int, int, int], float]] | None = None
        # what MAX_BUFFERED_EVENTS dropped since the last warning about it, and when that warning was (monotonic)
        self._dropped: dict[str, int] = {"events": 0, "stat changes": 0}
        self._dropped_logged_at: float | None = None

        # ---- runtime info reported by the plugin -------------------------------------------------
        self.max_players_count: int = 0
        self._runtime_saved: dict[str, int] = {}             # the player counts as last written to pulsestats_servers
        # the counting state as the plugin last heard it (#254): the notice is only sent when it changed
        self._counting_sent: dict[str, Any] | None = None

        # ---- the ranking pause of an event (#753) ------------------------------------------------------
        # The game server decides it (sm_pulsestats_paused) and says so in its event stream, so a pause and
        # the events around it are processed in the order they were played. In memory only: the plugin tells
        # a new connection in its first `push server`, and an older plugin that does not know it ends it.
        self.ranking_paused: bool = False
        self.ranking_paused_since: datetime | None = None
        self._pause_confirmed: bool = False           # this connection's plugin has said whether it is paused
        # a stat pause of the panel holds the server (PeriodManager.active_pause, sync_stats_hold): nothing counts
        self.stats_held: bool = False
        # the last event was played during the game server's warmup (#384), which holds the point events back there: the
        # daemon counts nothing differently, it can only say so (`server.counting.warmup`)
        self.warmup: bool = False

    # ----------------------------------------------------------------------------------
    # Namespaces: this server's managers, callable from a rule
    # ----------------------------------------------------------------------------------
    @property
    def namespaces(self) -> dict[str, dict[str, Any]]:
        """
        The functions a rule of THIS server may call, bound to it:
        `entity_manager.set_entity_stat('player', '7656...', 'skill', 'increment', 10)`.

        Which names exist is fixed in Evaluator.NAMESPACE_FUNCTIONS; this is where they get something to do.
        Only an event rule's context is given them (EventManager._apply_rules and the info manager's), so a
        formula, a `min` / `max` or a notification template cannot call one - they are read on every page, on
        every change and after the fact, and none of those is a place to change the server from.

        Every one of them is synchronous and works on an entity the daemon already holds; see
        EntityManager.set_entity_stat for why that is the right limit rather than a missing feature.
        """
        entity_manager = self.entity_manager
        return {
            "entity_manager": {
                "set_entity_stat": entity_manager.set_entity_stat,
                "set_entity_info": entity_manager.set_entity_info,
                "get_entity_stat": entity_manager.get_entity_stat,
                "get_entity_info": entity_manager.get_entity_info,
                "entity_exists": entity_manager.entity_exists,
                "highest_reached": entity_manager.highest_reached,
                "highest_earned": entity_manager.highest_earned,
                "entity_rank": entity_manager.entity_rank,
            },
            "player_manager": {
                "is_online": self.player_manager.is_online,
                "players_online": lambda: self.player_manager.counted_count,
                # a chat message, queued and sent once the event's rules are done: see EventManager.send_notification
                "send_notification": self.event_manager.send_notification,
            },
        }

    # ----------------------------------------------------------------------------------
    # Schema
    # ----------------------------------------------------------------------------------
    def load(self) -> None:
        """Startup: read this server's schema (types, definitions, events) from the database."""
        self.entity_manager.load()
        self.event_manager.fetch_event_types()
        # after a crash: sessions that were open are closed at their last heartbeat, open periods are resumed
        # ...and their seconds are counted: nobody fired the player_disconnect that adds them to the play time
        closed = self.repository.close_stale_sessions(self.id, self._session_time_stats())
        if closed:
            self.logger.info("[%s] closed %d stale player session(s)", self.short_name, closed)
        self.period_manager.load()

    def _session_time_stats(self) -> dict[int, str]:
        """stat id -> the session seconds ("active", "total"...) a player stat adds up as it is when a visit ends."""
        try:
            player_type = self.entity_manager.player_entity_type
        except KeyError:
            return {}
        found: dict[int, str] = {}
        for definition in player_type.stats.values():
            rule = (definition.value_config.get("events") or {}).get("player_disconnect")
            seconds = SESSION_SECONDS_FIELDS.get(str(rule.get("increment"))) \
                if isinstance(rule, Mapping) and len(rule) == 1 else None
            if seconds is not None and definition.stat_type.column == "value_int":
                found[definition.id] = seconds
        return found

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
            ("stats", functools.partial(em.stat_manager.manage_stat_registry, from_pack=True)),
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
            # the stats' event index and the awards are rebuilt once for all the stats (EntityStatManager.deferred),
            # and before the events: registering one checks its roles against that index
            with em.stat_manager.deferred() if key == "stats" else contextlib.nullcontext():
                for index, item in enumerate(items):
                    if not isinstance(item, Mapping):
                        errors.append(f"{key}[{index}]: must be an object")
                        continue
                    try:
                        await handler(item)
                        counts[key] += 1
                    except ValueError as e:
                        label = (item.get("code") or item.get("stat_key") or item.get("info_key")
                                 or item.get("event_name"))
                        errors.append(f"{key}[{label}]: {e}")
        # what clans need, when this pack did not define it (Constants.BUILTIN_INFOS)
        await em.ensure_builtin_infos()
        await em.info_manager.refresh_worked_out()
        em.info_manager.ladders_stale = True         # ...and the players' badges, with the next flush
        loose = unsectioned(em.entity_types.values(), self.main_stat)
        if loose:
            self.logger.warning("%d stat(s) / info(s) name no category (section) of their type and are shown in "
                                "General: %s", len(loose), ", ".join(loose[:20]))
        return counts, errors

    # ----------------------------------------------------------------------------------
    # Persistence
    # ----------------------------------------------------------------------------------
    async def flush(self) -> int:
        """
        Write everything that changed since the last flush in ONE transaction (stat values, info values,
        raw events, last acknowledged seq). Returns the number of rows written.

        If the write fails, the snapshot is put back (dirty flags + buffered events) so the next flush retries
        it; nothing is lost and nothing is written twice. After a successful write, offline players leave the cache.
        """
        async with self._flush_lock:
            await self._settle_failed_flush()
            batch = FlushBatch()
            restore = self.entity_manager.collect_dirty(batch)
            period_restore = self.period_manager.collect_dirty(batch)      # counters, values and players of the open periods
            events = self.take_buffered_events()
            batch.events.extend(events)
            stat_changes = list(self.stat_change_buffer)
            self.stat_change_buffer.clear()
            batch.stat_changes.extend(stat_changes)
            breakdown_stats, breakdown_players = self.event_breakdown_stats, self.event_breakdown_players
            self.event_breakdown_stats, self.event_breakdown_players = {}, {}
            batch.breakdown_stats.extend((*key, delta) for key, delta in breakdown_stats.items())
            batch.breakdown_players.extend((*key, at) for key, at in breakdown_players.items())
            if self.processed_seq > self.flushed_seq:
                batch.server_seqs[self.id] = self.processed_seq

            if batch.is_empty:
                await self.player_manager.retry_closes()
                self._evict_after_flush()
                return 0
            try:
                await asyncio.to_thread(self.repository.write_batch, batch)
            except Exception:
                self.entity_manager.restore_dirty(restore)
                self.period_manager.restore_dirty(period_restore)
                self.requeue_events(events)
                self._requeue(self.stat_change_buffer, stat_changes, "stat changes")
                if self.id in batch.server_seqs:
                    self._failed_flush = (batch.server_seqs[self.id], events, stat_changes, breakdown_stats)
                    breakdown_stats = {}
                self._restore_event_breakdowns(breakdown_stats, breakdown_players)
                raise

            if self.id in batch.server_seqs:
                self.flushed_seq = batch.server_seqs[self.id]
            if self._dropped_logged_at is not None:
                self._log_dropped()                 # the rest of the count, and the next outage warns at once
                self._dropped_logged_at = None
            await self.player_manager.retry_closes()    # after the write: the visits' seconds are stored by now
            self._evict_after_flush()
            return (len(batch.stat_values) + len(batch.info_values) + len(batch.events) + len(batch.period_stats)
                    + len(batch.period_infos) + len(batch.period_players) + len(batch.stat_changes)
                    + len(batch.breakdown_stats) + len(batch.breakdown_players))

    async def _settle_failed_flush(self) -> None:
        """
        Was the flush that failed stored all the same? The connection can be lost after the database committed and
        before it said so. The seq written in that transaction tells: when it is there, so is the rest, and the rows
        that add up (the stat log, the breakdowns) must not be written again. Everything else a flush writes is the
        same written twice. A flush without a new seq cannot be told apart, and is written again.

        While the database cannot be asked this raises, like the flush it comes before: nothing was taken yet.
        """
        if self._failed_flush is None:
            return
        seq, events, stat_changes, breakdown_stats = self._failed_flush
        stored = await asyncio.to_thread(self.repository.stored_seq, self.id)
        self._failed_flush = None
        if stored < seq:
            self._restore_event_breakdowns(breakdown_stats, {})
            return
        self.logger.info("[%s] The last flush was stored although the database did not confirm it", self.short_name)
        self.flushed_seq = max(self.flushed_seq, seq)
        written = {id(row) for row in (*events, *stat_changes)}
        for buffer in (self.event_buffer, self.stat_change_buffer):
            kept = [row for row in buffer if id(row) not in written]
            buffer.clear()
            buffer.extend(kept)

    def _restore_event_breakdowns(self, stats: dict[tuple[int, int, int], float],
                                  players: dict[tuple[int, int], datetime]) -> None:
        """A flush failed: what it took is added back to whatever the events counted meanwhile."""
        for key, delta in stats.items():
            self.event_breakdown_stats[key] = self.event_breakdown_stats.get(key, 0.0) + delta
        for key, at in players.items():
            current = self.event_breakdown_players.get(key)
            self.event_breakdown_players[key] = at if current is None or at > current else current

    def _evict_after_flush(self) -> None:
        """Players are only kept in memory while they are online; a keep_in_memory=false type never is."""
        evicted = self.entity_manager.evict_offline_players(self.player_manager.is_online)
        if evicted:
            self.logger.debug("[%s] %d offline player(s) left the cache", self.short_name, evicted)
        evicted = self.entity_manager.evict_transient_entities()
        if evicted:
            self.logger.debug("[%s] %d transient entity/entities left the cache", self.short_name, evicted)
        evicted = self.player_manager.evict_unused_clans()
        if evicted:
            self.logger.debug("[%s] %d unused clan(s) left the cache", self.short_name, evicted)

    # ----------------------------------------------------------------------------------
    @property
    def is_online(self) -> bool:
        return self.connection is not None and not self.connection.closed

    @property
    def current_players_count(self) -> int:
        return self.player_manager.counted_count

    # ----------------------------------------------------------------------------------
    # What the game plugins need to know about MinPlayers (#254)
    # ----------------------------------------------------------------------------------
    def counting_state(self) -> dict[str, Any]:
        """
        Whether the stats of this server are being counted right now, and the settings that decide it.

        A game plugin that knows this stops building and sending what the daemon would drop anyway: below
        `MinPlayers` the stat rules do not run, so a death, an infection or a batch of hits is a request, a
        frame and a round trip for nothing. It is the daemon's answer and not something a plugin works out
        from `GetClientCount`, because what counts as a player here is `IncludeBotsPlayers` and the sessions
        the daemon actually has - the two would disagree on a server full of bots, and the plugin's guess is
        the one that would silently lose real events.

        `counted` is the whole answer; the rest is there so a plugin can say *why* in its own status command.
        `ignore_min_players` lists the events that count anyway (`boss_start`, `boss_dead`): a plugin holding
        back its point events must keep sending those, and the list is what saves it a hard-coded one.
        """
        config = self.config
        minimum = int(config.get("MinPlayers", 0) or 0)
        players = self.player_manager.min_players_count
        return {
            "counted": players >= minimum,
            # who MinPlayers counts, not who is on the server: MinPlayersActive and MinPlayersBot decide it
            "players": players,
            "min_players": minimum,
            "min_players_active": bool(config.get("MinPlayersActive", True)),
            "min_players_bot": bool(config.get("MinPlayersBot", False)),
            "include_bots_players": bool(config.get("IncludeBotsPlayers", False)),
            "include_bots_involed": bool(config.get("IncludeBotsInvoled", False)),
            "ignore_min_players": sorted(event.event_name for event in self.event_manager.events.values()
                                         if event.ignore_min_players and event.is_active),
            # the events a rule of which has a notification: the only ones a push reply has a report for, so the
            # only ones a game plugin attaches its display callback to. Not about MinPlayers, but it changes as
            # rarely and has to reach the plugin the same way: in the handshake, then whenever it changes.
            "notify_events": self.entity_manager.stat_manager.notification_events(),
            # #737: what UnvalidatedPlayers does with a human Steam has not validated. Its being here at all tells
            # the core that this daemon answers an `unvalidated` push (an older one would take the id as a player);
            # a change is sent at once, and the core asks again for whoever it concerns.
            "unvalidated_players": self.player_manager.unvalidated_mode(),
        }

    def min_players_state(self) -> tuple[bool, int, int]:
        """(counted, players, MinPlayers): what EventManager decides by and `server.counting` shows a pack."""
        minimum = int(self.config.get("MinPlayers", 0) or 0)
        players = self.player_manager.min_players_count
        return players >= minimum, players, minimum

    def ranking_rules(self) -> RankingRules:
        """
        Who this server's players' ranking leaves out, and its rank numbers with it (core.Repository.RankingRules):
        the bots unless `RankingShowBots`, and the players not seen for `RankingInactiveDays` days (90; 0 keeps
        everybody). The website and the game read the same rules, so `!rank` and a profile say the same number.
        """
        try:
            days = int(self.config.get("RankingInactiveDays", 90) or 0)
        except (TypeError, ValueError):
            days = 90
        return RankingRules(hide_bots=not bool(self.config.get("RankingShowBots", False)),
                            active_since=utcnow() - timedelta(days=days) if days > 0 else None)

    def remember_counting(self) -> None:
        """The handshake carried the state: record it, so the next notice is sent for the first real change."""
        self._counting_sent = self.counting_state()

    async def notify_counting(self) -> bool:
        """
        Tell the connected plugin the counting state when it has changed (a join, a leave, a config edit).

        Sent as the daemon's own `{"method": "counting"}` frame, the way the notifications of its own events
        are: no request is waiting for it.

        What is worth a frame is a change to the **decision** - whether stats are counted, the minimum, the bot
        settings, the exempt events. A server with `MinPlayers` at 0, which is every server until somebody sets
        one, therefore costs one comparison per join and no traffic at all: the player count moving from 3 to 4
        changes nothing a plugin would do. Once a minimum IS set, the count goes too, so the plugin can say
        "3 of 5" in its status command without asking.

        Nothing is ever sent before a handshake has recorded what the plugin was told. That is not an
        optimisation: a reconnection ends the sessions of the old connection (`ServerManager.connect` ->
        `PlayerManager.clear`) while the new socket is already the server's, and a frame sent in the middle of
        that would reach the plugin BEFORE its handshake reply - which reads the first frame it gets as that
        reply, and would drop the connection as refused.
        """
        await self.period_manager.count_waiting()     # the minimum may just have been reached: the map counts as played
        state = self.counting_state()
        previous = self._counting_sent
        if previous is None:
            return False            # no handshake on this connection yet: the handshake itself carries it
        if state == previous:
            return False
        decisive = ({key: value for key, value in state.items() if key != "players"}
                    != {key: value for key, value in previous.items() if key != "players"})
        self._counting_sent = state
        if not decisive and state["min_players"] <= 0:
            return False
        if not self.is_online or self.connection is None:
            return False
        try:
            await self.connection.send({"method": "counting", "success": True, "counting": state})
        except Exception:
            # the plugin will get the state again with its next handshake; a send that fails is not an event
            self.logger.debug("[%s] could not send the counting state", self.short_name, exc_info=True)
            self._counting_sent = None
            return False
        return True

    def forget_counting(self) -> None:
        """The connection ended: the next one gets the state in its handshake, whatever it was before."""
        self._counting_sent = None

    # ----------------------------------------------------------------------------------
    # The ranking pause of an event (#753)
    # ----------------------------------------------------------------------------------
    async def set_ranking_paused(self, paused: bool, since: Any = None, announce: bool = True) -> bool:
        """
        Pause or resume the ranking of this server. True when the state changed.

        What a pause stops is everything a ranking is made of, and only that: the events played during it are
        processed as `paused` (EventManager._process_event), the sessions stop adding seconds
        (PlayerSession.pause), and the periods are handled so no award is ever worked out from the pause:
          * the periods an EVENT opened (the map, the round) close now, at the moment it started, with what was
            counted before and no awards. What is played during the pause is in no period, and the map and the
            round being played when it resumes open again from there, with no awards either;
          * the calendar windows (day, week) stay open and closing them waits for the resume (PeriodManager.tick):
            their counters do not move meanwhile, and an award given at midnight would be a stat change in the
            middle of the event.

        `since` is the unix time the game server paused it (the time of its marker): the seconds of a session
        stop from then, not from when the daemon got to it. `announce` fires the built-in `ranking_pause`, whose
        listeners say it in chat; the state a new connection restores is not news, so it does not.
        """
        paused = bool(paused)
        if paused == self.ranking_paused:
            return False
        now_wall, now = utcnow(), time.monotonic()
        # how far back the plugin's time is: a marker processed after a backlog still stops the seconds at its
        # time. Capped: the two clocks are two machines', and a game server set to the wrong day is not a reason
        # to take hours off everybody's session.
        stamp = None if isinstance(since, bool) or not isinstance(since, (int, float)) else from_unix(since)
        lag = min(MAX_PAUSE_LAG_SECONDS, max(0.0, (now_wall - stamp).total_seconds())) if stamp is not None else 0.0
        started = now_wall - timedelta(seconds=lag)
        if paused:
            # the state first: whatever fails below, nothing played from here on may count
            # what the API shows is when it really began (a daemon restarted hours into an event is told so)
            self.ranking_paused, self.ranking_paused_since = True, min(stamp, now_wall) if stamp is not None else started
            self.player_manager.pause_sessions(now - lag)
            self.logger.info("[%s] ranking paused%s", self.short_name, "" if announce else " (restored)")
            await self.period_manager.close_event_periods(started, restored=not announce)     # guards each close itself
            if announce:
                await self.event_manager.fire_builtin(RANKING_PAUSE_EVENT, {"paused": True, "seconds": 0})
            return True
        lasted = int(max(0.0, (started - self.ranking_paused_since).total_seconds())) \
            if self.ranking_paused_since is not None else 0
        if not self.stats_held:                     # a stat pause of the panel still holds the seconds
            self.player_manager.resume_sessions(now - lag)
        self.ranking_paused, self.ranking_paused_since = False, None
        # the calendar windows that ended during the pause close now, with what was counted before it - before
        # anybody is added to the open periods, or the day that ended would get the players of the event
        try:
            await self.period_manager.tick()
        except Exception:
            self.logger.exception("[%s] period tick after the ranking pause failed", self.short_name)
        await self.period_manager.reopen_event_periods(started)        # guards each opening itself
        # who is online plays in the open periods again (they were not added while it was paused)
        for session in list(self.player_manager.sessions.values()):
            if session.player is not None:
                self.period_manager.add_player(session.player)
        self.logger.info("[%s] ranking resumed after %ds%s", self.short_name, lasted, "" if announce else " (restored)")
        if announce:
            await self.event_manager.fire_builtin(RANKING_PAUSE_EVENT, {"paused": False, "seconds": lasted})
        return True

    async def confirm_ranking_pause(self, info: Mapping[str, Any]) -> None:
        """
        A `push server` of the plugin: its `ranking_paused` is the state of the events it has not sent yet.

        It comes first on every connection, before the players are announced again, so a daemon that was
        restarted in the middle of an event knows it before the first session opens. A plugin that never sends
        the key (an older one) is not pausing anything: a pause the daemon still holds from before ends,
        quietly, on the first push of the connection. The ones after it (a map change) do not touch it.
        """
        if "ranking_paused" in info:
            self._pause_confirmed = True
            await self.set_ranking_paused(info.get("ranking_paused") is True, info.get("paused_since"),
                                          announce=False)
        elif not self._pause_confirmed:
            self._pause_confirmed = True
            await self.set_ranking_paused(False, announce=False)

    def pause_in_effect(self) -> bool:
        """
        Whether what is being processed happened during a ranking pause. A direct request of the plugin says it
        itself (PUSHED_PAUSE): a join right after the pause, or a backlog after a reconnection, reaches the daemon
        before the pause item that is still in the event queue. Otherwise the daemon's own state.
        """
        pushed = PUSHED_PAUSE.get()
        return self.ranking_paused if pushed is None else pushed > 0

    def sync_stats_hold(self) -> None:
        """
        Follow the stat pauses of the panel (PeriodManager.active_pause): called whenever a period opens or closes
        and whenever a pause is edited. While one holds, the sessions add no seconds (like the ranking pause, whose
        own clock is left alone when both are on) and nobody is added to the open periods; when it ends, who is
        online plays in them again.
        """
        held = self.period_manager.active_pause()
        if held is not None:
            self.period_manager.mark_interrupted(held[1])
        if (held is not None) == self.stats_held:
            return
        self.stats_held = held is not None
        now = time.monotonic()
        if held is not None:
            rule, period = held
            self.logger.info("[%s] stats paused by '%s' (the '%s' period #%d%s)", self.short_name, rule.name,
                             period.kind, period.id, f" of {period.scope_target}" if period.scope_target else "")
            if not self.ranking_paused:
                self.player_manager.pause_sessions(now)
            return
        self.logger.info("[%s] stats counted again: no stat pause holds", self.short_name)
        if not self.ranking_paused:
            self.player_manager.resume_sessions(now)
            for session in list(self.player_manager.sessions.values()):
                if session.player is not None:
                    self.period_manager.add_player(session.player)

    def stats_paused(self) -> bool:
        """Nothing counts now: the ranking pause of an event (#753) or a stat pause of the panel."""
        return self.pause_in_effect() or self.stats_held

    def pause_reason(self) -> tuple[str, str]:
        """
        Why nothing counts right now, and the name of the pause when it has one: "event" (the ranking pause, #753),
        "stat_pause" (one of the panel's, by its name), "warmup" or "min_players"; "" while the stats are counted.
        """
        if self.pause_in_effect():
            return "event", ""
        held = self.period_manager.active_pause()
        if held is not None:
            return "stat_pause", held[0].name
        if self.warmup:
            return "warmup", ""
        return ("", "") if self.min_players_state()[0] else ("min_players", "")

    def counting_context(self) -> dict[str, Any]:
        """
        `server.counting` in expressions, and what `get counting` answers. MinPlayers: `counted` is false below it,
        `players` is who it counts (MinPlayersActive, MinPlayersBot) and `needed` how many more it takes. `paused` is
        an event's or a stat pause's, and `reason` which of them all it is (pause_reason).
        """
        counted, players, minimum = self.min_players_state()
        reason, name = self.pause_reason()
        return {
            "counted": counted, "players": players, "min_players": minimum, "needed": max(0, minimum - players),
            "active_only": bool(self.config.get("MinPlayersActive", True)),
            "bots": bool(self.config.get("MinPlayersBot", False)),
            "paused": self.stats_paused(), "warmup": self.warmup, "reason": reason, "pause_name": name,
        }

    def follow_pushed_pause(self, session: Any) -> None:
        """
        A player push (a state, a disconnect) under a pause the daemon has not got to yet, or after a resume it
        has not got to yet: the session's clock follows what the plugin says, so the seconds between the pause
        and its item never count. The item, when it comes, finds the session already on its side.
        """
        pushed = PUSHED_PAUSE.get()
        if pushed is None or session is None:
            return
        now = time.monotonic()
        if pushed > 0 and session.paused_since is None and not self.ranking_paused:
            session.pause(now - min(MAX_PAUSE_LAG_SECONDS, max(0.0, time.time() - pushed)))
        elif pushed == 0 and session.paused_since is not None and self.ranking_paused:
            session.resume(now)

    async def catch_up_resume(self) -> None:
        """
        A direct request says the plugin has resumed while the daemon has not got to the resume item yet (a backlog
        after a reconnection): what it counts goes to the open periods at once. A calendar window that ended
        during the event closes first, with what was counted before the pause, so it does not take that in.
        """
        if PUSHED_PAUSE.get() == 0 and self.ranking_paused:
            try:
                await self.period_manager.tick(even_paused=True)
            except Exception:
                self.logger.exception("[%s] closing the windows that ended during the pause failed", self.short_name)

    def new_connection(self) -> None:
        """A connection was made: its plugin has not said yet whether the ranking is paused (confirm_ranking_pause)."""
        self._pause_confirmed = False

    def accept_seq(self, seq: Any) -> bool:
        """
        True if this event is new. The plugin numbers events 1,2,3,... per server and resends everything
        after `last_seq` (given in the handshake) after a reconnect; anything <= last_seq was already
        processed, so it is a duplicate and must not count twice.
        """
        if seq is None:
            return True
        # last_event_seq and server_seq are BIGINT UNSIGNED: a larger seq would fail every later flush of the server
        if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= INT64_MAX:
            raise ValueError(f"seq must be an integer between 0 and {INT64_MAX}")
        if seq <= self.last_seq:
            return False
        self.last_seq = seq
        return True

    def seq_processed(self, seq: Any) -> None:
        """The event `seq` that accept_seq() accepted is done (its changes are in memory): a flush may now write it."""
        if isinstance(seq, int) and seq > self.processed_seq:
            self.processed_seq = seq

    def buffer_event(self, event: BufferedEvent) -> None:
        if len(self.event_buffer) >= MAX_BUFFERED_EVENTS:
            self.event_buffer.popleft()
            self._note_dropped("events", 1)
        self.event_buffer.append(event)

    def count_stat_change(self, entity: Entity, stat_key: str, old: Any, new: Any) -> None:
        """
        A gameplay stat change (an event's rules, a rule's `set_entity_stat`, a plugin's push; not an admin's edit):
        the open periods count it, and a change of an entity's MAIN stat is logged with its reason (#363), so a
        profile can say where the 1,100 skill points came from and not only that there are 1,100 of them. Every
        type's main stat (`main_stat`: a weapon's kills, a map's rounds), not only the players'.
        """
        self.period_manager.count_change(entity, stat_key, old, new)
        if entity.id is None:
            return
        main = self.main_stat(entity.type)
        if main is None or main.stat_key != stat_key or main.id is None:
            return
        try:
            before = float(main.initial_value if old is None else old)
            after = float(new)
        except (TypeError, ValueError):
            return                              # a text or a date main stat has no "how much" to log
        if after == before:
            return
        if len(self.stat_change_buffer) >= MAX_BUFFERED_EVENTS:
            self.stat_change_buffer.popleft()
            self._note_dropped("stat changes", 1)
        period = self.period_manager.finest_open()
        self.stat_change_buffer.append(StatChangeRow(
            server_id=self.id, entity_id=int(entity.id), stat_id=int(main.id),
            reason=STAT_CHANGE_REASON.get() or "unknown", delta=after - before, value=after,
            period_id=period.id if period is not None else None))

    def count_event_breakdowns(self, event_name: str, participants: Mapping[str, Entity], changes: list[Any],
                               occurred_at: datetime) -> None:
        """
        The breakdowns kept by event (#776, EntityType.breakdown_events): every change this event made to a player's
        stat that adds up is added to the totals of that player against each entity of the event whose type keeps
        one - the damage a `boss_damage` dealt, the points a `boss_fight_end` gave, to that boss. Written by the next
        flush, with the stats it adds up (Repository.write_batch).

        A derived stat is worked out from the others and a point in time is no amount, so neither is counted, like
        a period breakdown's columns (entity/breakdown.py stat_columns).

        A type that keeps one by period may name events counted here as well (EntityType.breakdown_event_names: the
        nominations of a map), for the stats its periods do not track.
        """
        # scope entity id -> whether only what the periods do not track is counted
        scopes = {entity.id: not entity.type.breakdown_events for entity in participants.values()
                  if entity.id is not None and not entity.type.is_player
                  and (entity.type.breakdown_events or event_name in entity.type.breakdown_event_names)}
        if not scopes or not changes:
            return
        for change in changes:
            player = change.entity
            if player.id is None or not player.type.is_player:
                continue
            definition = player.type.stats.get(change.stat_key)
            if definition is None or definition.id is None or definition.is_derived \
                    or not definition.stat_type.is_cumulative:
                continue
            try:
                delta = float(change.new_value) - float(
                    definition.initial_value if change.old_value is None else change.old_value)
            except (TypeError, ValueError):
                continue
            if delta == 0:
                continue
            tracked = self.period_manager.tracks(definition)
            for scope_id, untracked_only in scopes.items():
                if untracked_only and tracked:
                    continue
                key = (int(scope_id), int(player.id), int(definition.id))
                self.event_breakdown_stats[key] = self.event_breakdown_stats.get(key, 0.0) + delta
                self.event_breakdown_players[(int(scope_id), int(player.id))] = occurred_at

    def forget_event_breakdowns(self, entity_ids: set[int], as_scope: bool | None = None) -> None:
        """
        Drop what the events counted and no flush wrote yet for these entities (#776): a reset of their breakdown
        is not undone by the next flush, and a deleted entity leaves no row its foreign key refuses. `as_scope`
        says which side of the (scope, player) totals they are on; None, either.
        """
        waiting = self._failed_flush[3] if self._failed_flush is not None else {}
        if not entity_ids or not (self.event_breakdown_stats or self.event_breakdown_players or waiting):
            return
        def hit(scope: int, player: int) -> bool:
            if as_scope is None:
                return scope in entity_ids or player in entity_ids
            return (scope if as_scope else player) in entity_ids
        self.event_breakdown_stats = {key: delta for key, delta in self.event_breakdown_stats.items()
                                      if not hit(key[0], key[1])}
        self.event_breakdown_players = {key: at for key, at in self.event_breakdown_players.items()
                                        if not hit(*key)}
        for key in [key for key in waiting if hit(key[0], key[1])]:
            del waiting[key]

    def forget_deleted_entities(self, entity_ids: set[int]) -> None:
        """
        These entities were deleted: nothing that waits for the next flush may name them, or the database refuses
        the row (foreign key) and with it the whole flush, every time. An event stays, without that participant.
        """
        self.forget_event_breakdowns(entity_ids)
        for event in self.event_buffer:
            if not entity_ids.isdisjoint(event.participants.values()):
                event.participants = {role: entity_id for role, entity_id in event.participants.items()
                                      if entity_id not in entity_ids}
        if any(row.entity_id in entity_ids for row in self.stat_change_buffer):
            self.stat_change_buffer = deque(row for row in self.stat_change_buffer if row.entity_id not in entity_ids)

    def take_buffered_events(self) -> list[BufferedEvent]:
        events = list(self.event_buffer)
        self.event_buffer.clear()
        return events

    def requeue_events(self, events: list[BufferedEvent]) -> None:
        """A flush failed: put the events back in FRONT of anything buffered meanwhile."""
        self._requeue(self.event_buffer, events, "events")

    def _requeue(self, buffer: deque, items: list, kind: str) -> None:
        """
        Put a failed flush's `items` back in front of `buffer`, within MAX_BUFFERED_EVENTS.

        They are older than anything buffered while the flush waited on the database, so past the cap the oldest
        of them go, as `buffer_event` drops the oldest. Putting them all back let a database that times out (each
        flush taking long enough for events to pile up behind it) grow the buffers by a flush's worth every time.
        Only the raw rows go: what the events did to the stats is in memory, and the seq written with the next
        flush is still the last one processed, so the plugin is not asked to send them again.
        """
        excess = len(items) + len(buffer) - MAX_BUFFERED_EVENTS
        if excess > 0:
            self._note_dropped(kind, min(excess, len(items)))
            items = items[excess:]
        buffer.extendleft(reversed(items))

    def _note_dropped(self, kind: str, count: int) -> None:
        """Count rows the cap dropped; warn at once the first time, then at most every BUFFER_DROP_LOG_SECONDS."""
        self._dropped[kind] += count
        now = time.monotonic()
        if self._dropped_logged_at is not None and now - self._dropped_logged_at < BUFFER_DROP_LOG_SECONDS:
            return
        self._dropped_logged_at = now
        self._log_dropped()

    def _log_dropped(self) -> None:
        dropped = ", ".join(f"{count} {kind}" for kind, count in self._dropped.items() if count)
        if not dropped:
            return
        self.logger.warning("[%s] the in-memory buffers are full (%d each, is the database down?): dropped the oldest "
                            "%s since the last warning", self.short_name, MAX_BUFFERED_EVENTS, dropped)
        self._dropped = dict.fromkeys(self._dropped, 0)

    async def set_hostname(self, hostname: Any) -> None:
        """The game server's `hostname`, as its core plugin says it: the server's name too, when that follows it."""
        if not isinstance(hostname, str):
            return
        # what the column takes, without the control characters some servers put in it to be listed first
        text = " ".join("".join(c if c.isprintable() else " " for c in hostname).split())[:128].strip()
        if not text:
            return
        self.hostname = text
        if self.name_from_hostname and self.name != text:
            self.name = text
            await asyncio.to_thread(self.repository.update_server_runtime, self.id, name=text)

    async def save_runtime(self, **columns: Any) -> None:
        """
        Write the player counts to pulsestats_servers when they changed since the last write, with `columns` (is_online).
        The flush loop calls it, so the count follows the players within FlushIntervalSeconds without a write per join.
        """
        counts = {"current_players_count": self.current_players_count, "max_players_count": self.max_players_count}
        changed = {key: value for key, value in counts.items() if self._runtime_saved.get(key) != value}
        if not changed and not columns:
            return
        await asyncio.to_thread(self.repository.update_server_runtime, self.id, **changed, **columns)
        self._runtime_saved.update(changed)

    def main_stat(self, entity_type: EntityType) -> EntityStatDefinition | None:
        """
        The stat entities of a type are ranked by when nobody names one (`get leaderboard` without stat_key, the plugins'
        !top, the website's default leaderboard), in order:

        1. for players, the server's `main_player_stat` column - the per-server override `!top` has always used;
        2. for players, what an admin chose as "Ranked by" in the type's editor (`data.main_stat`);
        3. for players, `config.MainPlayerStat`, which is how a **game pack** names it (#207): the pack's
           `server_config` becomes the game's defaults, so one line in the pack ranks every server of that game
           by skill instead of by whichever stat happens to be flagged is_main - and an admin still overrides it
           per server, with one of the two above or with a config override;
        4. the type's own `data.main_stat`, which works for **every** type (maps by rounds, weapons by kills), then
           the one its pack names;
        5. the type's main stat (`is_main`, one per type), then the first leaderboard stat.

        The main stat is always rankable: it is the one the type is ranked by, so flagging it main is enough.

        None when the type has no rankable stat at all. A configured key that names nothing rankable is skipped
        rather than honoured: a pack is loaded before its stats exist, and a stat can be deleted after somebody
        chose it, neither of which should leave a type with no ranking. A hidden stat is one of them: the stat a
        type is ranked by is on every public page (the leaderboard, the online players, the stat changes).
        """
        rankable = [d for d in entity_type.stats.values() if not d.is_hidden and not d.is_derived
                    and (d.is_leaderboard or (d.is_main and d.can_be_ranked))]
        # A filter sub-type (the Nemesis maps, #347) has no entities of its own, so it is ranked by a stat of its
        # super type: its own `data.main_stat` when that names one (Nemesis kills), else the super type's ranking.
        subtype = entity_type.subtype
        if subtype is not None and not subtype.groups and not rankable:
            super_type = self.entity_manager.get_entity_type_by_code(subtype.of)
            if super_type is not None and super_type is not entity_type and super_type.subtype is None:
                chosen = super_type.stats.get(entity_type.main_stat_key or "")
                if (chosen is not None and (chosen.is_leaderboard or chosen.is_main) and not chosen.is_derived
                        and not chosen.is_hidden):
                    return chosen
                return self.main_stat(super_type)
        if entity_type.is_player:
            for key, source in ((self.main_player_stat, "main_player_stat"),
                                (entity_type.data.get("main_stat"), "player.main_stat"),
                                (self.config.get("MainPlayerStat"), "config.MainPlayerStat")):
                if not key or not isinstance(key, str):
                    continue
                configured = entity_type.stats.get(key.strip())
                if configured in rankable:
                    return configured
                if source not in self._main_stat_warned:
                    self._main_stat_warned.add(source)
                    self.logger.warning("[%s] %s '%s' is not a leaderboard stat of players, using the default",
                                        self.short_name, source, key)
        chosen_key = entity_type.main_stat_key
        if chosen_key:
            chosen = entity_type.stats.get(chosen_key)
            if chosen in rankable:
                return chosen
            if chosen_key not in self._type_main_stat_warned:
                self._type_main_stat_warned.add(chosen_key)
                self.logger.warning("[%s] %s.main_stat '%s' is not a stat that can be ranked, using the default",
                                    self.short_name, entity_type.code, chosen_key)
        return next((d for d in rankable if d.is_main), None) or next(iter(rankable), None)

    # ----------------------------------------------------------------------------------
    def to_context(self) -> dict[str, Any]:
        """`server.infos.current_map`, `server.players`, `server.stats.rounds` ... in expressions."""
        online = self.player_manager.counted_players()
        context: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "short_name": self.short_name,
            # how many: `server.players >= 10`, which packs already compare as a number
            "players": len(online),
            # who: `{"for": "player in server.online_players", ...}`, each one read like a role
            # (`player.infos.current_team.target_name`), and built only when something reads it (LazyView)
            "online_players": [LazyView(session.player.to_context) for session in online if session.player is not None],
            "max_players": self.max_players_count,
            # the config groups that are on now: `"christmas" in server.config_groups` (server/ConfigGroups.py)
            "config_groups": self.config_groups.names(),
        }
        # whether the stats are counted and why not: the round_start notices of the shipped packs
        context["counting"] = self.counting_context()
        if self.entity is not None:
            entity_context = self.entity.to_context()
            context["stats"] = entity_context["stats"]
            context["infos"] = entity_context["infos"]
        else:
            context["stats"], context["infos"] = {}, {}
        return context

    def __str__(self) -> str:
        return f"{self.name} ({self.ip}:{self.port})"
