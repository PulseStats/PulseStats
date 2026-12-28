"""
core/Batch.py

Plain data objects describing "what has to be written to the database".
Instead of writing any action directly to the database, they are written to a batch.
When the server gets flushed, the batch successfully writes the data to the database.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pulsestats.Constants import ValueType
from pulsestats.utils.common import utcnow


@dataclass
class BufferedEvent:
    """One raw event waiting to be inserted into `pulsestats_events`."""
    server_id: int
    event_type_id: int
    seq: int | None
    data: dict[str, Any]
    occurred_at: datetime
    participants: dict[str, int] = field(default_factory=dict)
    # when the daemon took it in (the event was processed then: its stats are live from that moment). It used to
    # be the column's DEFAULT, i.e. when the flush INSERTed it - FlushIntervalSeconds later, so "occurred ->
    # received" read ~3 s on a server where an event is counted within the plugin's 0.25 s send timer.
    received_at: datetime = field(default_factory=utcnow)


# Why a stat is changing right now: the event whose rules are running (EventManager.process_event sets it), or what a
# plugin's direct push says it is for. Server.count_stat_change reads it for the main stat's log (#363).
STAT_CHANGE_REASON: ContextVar[str | None] = ContextVar("stat_change_reason", default=None)

# The event whose listeners are running was played while the ranking was paused (#753): a listener's
# `entity_manager.set_entity_stat` changes nothing then, the way the event's own stat rules do not run.
RANKING_PAUSED: ContextVar[bool] = ContextVar("ranking_paused", default=False)

# The ranking pause a direct request of the plugin was sent under (#753): its `paused_since`, 0 when the ranking
# was counting, None for a plugin that does not say. A player push or a stat push goes out at once, while the pause
# item travels in the event queue behind whatever is not sent yet, so the daemon may not have it yet.
PUSHED_PAUSE: ContextVar[int | None] = ContextVar("pushed_pause", default=None)

# How many seconds before it was sent the event whose rules are running was played, by the game server's own clock
# (#736): the `time` of the event against the `sent_at` of its push. 0 for an event pushed as it happened, for the
# daemon's own events and for a plugin that does not send `sent_at`. A queued event - the start hold, a reconnection,
# a backlog - is processed seconds after it was played, and a team change it makes is timed from then
# (PlayerManager.set_team), not from when the daemon got to it.
EVENT_LAG: ContextVar[float] = ContextVar("event_lag", default=0.0)


@dataclass
class StatChangeRow:
    """One change of a player's main stat, waiting to be inserted into `pulsestats_stat_changes` (#363)."""
    server_id: int
    entity_id: int
    stat_id: int
    reason: str
    delta: float
    value: float
    changed_at: datetime = field(default_factory=utcnow)
    period_id: int | None = None        # the finest period open when it happened: the map it was on


@dataclass
class FlushBatch:
    stat_values: list[tuple[int, int, ValueType, Any, datetime | None]] = field(default_factory=list)
    # entity_id, stat_id, type, value, last modification time
    info_values: list[tuple[int, int, Any]] = field(default_factory=list)             # entity_id, info_id, value
    events: list[BufferedEvent] = field(default_factory=list)
    server_seqs: dict[int, int] = field(default_factory=dict)                         # server_id -> last seq
    # period_id, entity_id, stat_id, counter, value before the first change, value after the last one
    period_stats: list[tuple[int, int, int, float, Any, Any]] = field(default_factory=list)
    period_infos: list[tuple[int, int, int, Any, Any]] = field(default_factory=list)  # period_id, entity_id, info_id, before, after
    # period_id, player entity id, the seconds they were playing in it (None: not known)
    period_players: list[tuple[int, int, int | None]] = field(default_factory=list)
    interrupted_periods: list[int] = field(default_factory=list)      # ids of open periods a pause cut: they give no awards
    stat_changes: list[StatChangeRow] = field(default_factory=list)                   # the main stat's log (#363)
    # what the events of an entity that keeps a breakdown by event moved (#776, EntityType.breakdown_events), added to
    # its totals: (scope entity id, player id, stat id, delta), and (scope entity id, player id, last change)
    breakdown_stats: list[tuple[int, int, int, float]] = field(default_factory=list)
    breakdown_players: list[tuple[int, int, datetime]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.stat_values or self.info_values or self.events or self.server_seqs or self.period_stats
                    or self.period_infos or self.period_players or self.stat_changes or self.breakdown_stats
                    or self.breakdown_players or self.interrupted_periods)
