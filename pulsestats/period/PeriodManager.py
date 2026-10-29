"""
period/PeriodManager.py

one per SERVER: server.period_manager

Periods and awards, driven by DATA so the daemon never needs to know what a "map" is.

  * pulsestats_period_types   say which events open/close a period of a kind ("map": map_start .. map_end, the entity of
                              role `scope_role` is the period's scope) or that it is a fixed window ("week": interval_days 7).
  * While a period is open, every change of a stat that an award uses is also added to the period's COUNTERS.
  * When the period closes, each applicable award definition is evaluated on those counters (an expression over stat
    keys, e.g. "infections * 2 + damage_total // 1000"), the top N are written to pulsestats_awards, and the period row
    gets its end time and a small `data` summary. A map can have its own awards: a definition with scope_target = the
    map's target_name REPLACES the global one with the same award_key for that map.

Safety:
  * Counters are written with the normal flush (same transaction as the stats). Closing a period takes the server's flush lock
    so no older flush can overwrite the final counters.
  * Open periods are RESUMED after a restart (their counters are reloaded), so a weekly period survives a daemon restart.
  * A new `open_event` while a period of that kind is still open closes the old one first (the map_end was missed).
  * Periods whose kind no longer exists are aborted at startup.
"""
from __future__ import annotations

import ast
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.Entity import Entity
    from pulsestats.server.Server import Server

_EPOCH = date(1970, 1, 1)


@dataclass
class PeriodType:
    kind: str
    display_name: str
    open_event: str | None
    close_event: str | None
    scope_role: str | None
    interval_days: int | None
    is_active: bool = True


@dataclass
class AwardDef:
    period_kind: str
    award_key: str
    display_name: str
    entity_type_code: str
    expression: str
    sort_order: str
    min_value: float
    top_n: int
    scope_target: str
    stat_ids: dict[str, int]                      # stat key -> definition id (the keys the expression reads)


@dataclass
class Period:
    id: int
    kind: str
    started_at: datetime
    scope_entity_id: int | None = None
    scope_target: str | None = None
    counters: dict[tuple[int, int], float] = field(default_factory=dict)      # (entity_id, stat_id) -> value in this period
    meta: dict[int, tuple[str, str]] = field(default_factory=dict)            # entity_id -> (entity type code, target_name)
    dirty: set[tuple[int, int]] = field(default_factory=set)


def window_start(now: datetime, days: int) -> datetime:
    """Start of the fixed window of `days` days that contains `now` (windows are aligned to 1970-01-01, UTC)."""
    day = (now.date() - _EPOCH).days // days * days
    return datetime.combine(_EPOCH + timedelta(days=day), dtime.min)


class PeriodManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        self.types: dict[str, PeriodType] = {}
        self.awards: dict[str, list[AwardDef]] = {}                # period kind -> definitions
        self.open: dict[str, Period] = {}
        self._tracked: dict[int, set[str]] = {}                    # stat definition id -> kinds that count it

    # ----------------------------------------------------------------------------------------------
    # Loading (startup, synchronous)
    # ----------------------------------------------------------------------------------------------
    def load(self) -> None:
        em = self.server.entity_manager
        self.types = {r["kind"]: PeriodType(**r) for r in self.repository.load_period_types(self.server.id)}

        self.awards, self._tracked = {}, {}
        for row in self.repository.load_award_definitions(self.server.id):
            if not row["is_active"] or row["period_kind"] not in self.types:
                continue
            entity_type = em.get_entity_type(code=row["entity_type_code"])
            label = f"{row['period_kind']}.{row['award_key']}"
            if entity_type is None:
                self.logger.error("[%s] award %s uses unknown entity type '%s'", self.server.short_name, label, row["entity_type_code"])
                continue
            try:
                Evaluator.check_syntax(row["value_expression"])
                names = {n.id for n in ast.walk(ast.parse(row["value_expression"].strip(), mode="eval")) if isinstance(n, ast.Name)}
                names -= set(Evaluator.FUNCTIONS) | {"true", "false", "null"}
                stat_ids = {}
                for name in names:
                    stat = entity_type.stats.get(name)
                    if stat is None or stat.is_derived or stat.stat_type not in (ValueType.INT, ValueType.FLOAT):
                        raise ValueError(f"'{name}' is not a numeric stored stat of '{entity_type.code}'")
                    stat_ids[name] = stat.id
                if row["sort_order"] not in ("asc", "desc") or int(row["top_n"]) < 1:
                    raise ValueError("sort_order must be asc/desc and top_n >= 1")
            except (ValueError, EvaluationError, SyntaxError) as e:
                self.logger.error("[%s] award %s ignored: %s", self.server.short_name, label, e)
                continue
            definition = AwardDef(row["period_kind"], row["award_key"], row["display_name"], entity_type.code,
                                  row["value_expression"], row["sort_order"], float(row["min_value"]), int(row["top_n"]),
                                  row["scope_target"] or "", stat_ids)
            self.awards.setdefault(definition.period_kind, []).append(definition)
            for stat_id in stat_ids.values():
                self._tracked.setdefault(stat_id, set()).add(definition.period_kind)

        # resume what was open when the daemon stopped
        now = utcnow()
        for row in self.repository.load_open_periods(self.server.id):
            ptype = self.types.get(row["kind"])
            if ptype is None or not ptype.is_active or row["kind"] in self.open:
                self.repository.abort_period(row["id"], now)
                continue
            period = Period(row["id"], row["kind"], row["started_at"], row["scope_entity_id"], row["scope_target"])
            for c in self.repository.load_period_counters(row["id"]):
                period.counters[(c["entity_id"], c["stat_id"])] = float(c["value"])
                period.meta[c["entity_id"]] = (c["type_code"], c["target_name"])
            self.open[row["kind"]] = period
        self.logger.info("[%s] %d period type(s), %d award definition(s), %d period(s) resumed", self.server.short_name,
                         len(self.types), sum(len(v) for v in self.awards.values()), len(self.open))

    # ----------------------------------------------------------------------------------------------
    # Counting
    # ----------------------------------------------------------------------------------------------
    def count_change(self, entity: Entity, stat_key: str, old: Any, new: Any) -> None:
        """Called for every stat change. Adds the DELTA to the counters of the open periods that use this stat."""
        definition = entity.type.stats.get(stat_key)
        if definition is None:
            return
        kinds = self._tracked.get(definition.id)
        if not kinds or definition.stat_type not in (ValueType.INT, ValueType.FLOAT):
            return
        try:
            delta = float(new) - float(old if old is not None else definition.initial_value)
        except (TypeError, ValueError):
            return
        if delta == 0:
            return
        key = (entity.id, definition.id)
        for kind in kinds:
            period = self.open.get(kind)
            if period is not None:
                period.counters[key] = period.counters.get(key, 0.0) + delta
                period.meta[entity.id] = (entity.type.code, entity.target_name)
                period.dirty.add(key)

    def collect_dirty(self, batch) -> list[tuple[Period, set]]:
        """Move changed counters into the flush batch. Returns what is needed to undo it if the write fails."""
        restore = []
        for period in self.open.values():
            if period.dirty:
                keys, period.dirty = period.dirty, set()
                batch.period_stats.extend((period.id, e, s, period.counters[(e, s)]) for e, s in keys)
                restore.append((period, keys))
        return restore

    def restore_dirty(self, restore: list[tuple[Period, set]]) -> None:
        for period, keys in restore:
            period.dirty |= keys

    # ----------------------------------------------------------------------------------------------
    # Opening / closing
    # ----------------------------------------------------------------------------------------------
    async def handle_event(self, event_name: str, participants: dict[str, Entity], occurred_at: datetime) -> None:
        """Called after every processed event: open/close the periods that are bound to it."""
        for ptype in list(self.types.values()):
            if not ptype.is_active:
                continue
            if ptype.close_event == event_name:
                await self.close_period(ptype.kind, occurred_at)
            if ptype.open_event == event_name:
                scope = participants.get(ptype.scope_role) if ptype.scope_role else None
                await self.open_period(ptype, occurred_at, scope)

    async def open_period(self, ptype: PeriodType, started_at: datetime, scope: Entity | None = None) -> Period:
        if ptype.kind in self.open:
            await self.close_period(ptype.kind, started_at, replaced=True)       # the close event was missed
        period_id = await asyncio.to_thread(self.repository.insert_period, self.server.id, ptype.kind,
                                            scope.id if scope else None, started_at)
        period = Period(period_id, ptype.kind, started_at, scope.id if scope else None, scope.target_name if scope else None)
        self.open[ptype.kind] = period
        return period

    def applicable_awards(self, period: Period) -> list[AwardDef]:
        """Global awards, each replaced by the one scoped to this period's entity when there is one."""
        chosen: dict[str, AwardDef] = {}
        for d in self.awards.get(period.kind, []):
            if d.scope_target == "":
                chosen.setdefault(d.award_key, d)
        for d in self.awards.get(period.kind, []):
            if d.scope_target != "" and d.scope_target == (period.scope_target or None):
                chosen[d.award_key] = d
        return list(chosen.values())

    def compute_awards(self, period: Period) -> list[tuple[str, int, int, float]]:
        out: list[tuple[str, int, int, float]] = []
        for d in self.applicable_awards(period):
            candidates = []
            for entity_id, (type_code, target_name) in period.meta.items():
                if type_code != d.entity_type_code:
                    continue
                values = {key: period.counters.get((entity_id, stat_id), 0.0) for key, stat_id in d.stat_ids.items()}
                try:
                    value = float(Evaluator.evaluate(d.expression, values))
                except (EvaluationError, TypeError, ValueError) as e:
                    self.logger.warning("[%s] award %s.%s: %s", self.server.short_name, d.period_kind, d.award_key, e)
                    break
                if value >= d.min_value:
                    candidates.append((value, target_name, entity_id))
            candidates.sort(key=lambda c: ((-c[0] if d.sort_order == "desc" else c[0]), c[1]))
            for rank, (value, _name, entity_id) in enumerate(candidates[:d.top_n], start=1):
                out.append((d.award_key, entity_id, rank, value))
        return out

    async def close_period(self, kind: str, ended_at: datetime, replaced: bool = False) -> Period | None:
        period = self.open.pop(kind, None)
        if period is None:
            return None
        async with self.server._flush_lock:        # no older flush may overwrite the final counters
            awards = self.compute_awards(period)
            counters = [(period.id, e, s, v) for (e, s), v in period.counters.items()]
            data = {"duration_seconds": max(0, int((ended_at - period.started_at).total_seconds())),
                    "participants": len(period.meta), "scope": period.scope_target, "replaced": replaced}
            period.dirty.clear()
            await asyncio.to_thread(self.repository.close_period, period.id, ended_at, data, counters, awards)
        return period

    async def tick(self, now: datetime | None = None) -> None:
        """Fixed-window periods (interval_days): close the finished window and open the current one."""
        now = now or utcnow()
        for ptype in self.types.values():
            if not ptype.is_active or not ptype.interval_days:
                continue
            start = window_start(now, ptype.interval_days)
            current = self.open.get(ptype.kind)
            if current is not None and current.started_at >= start:
                continue
            if current is not None:
                await self.close_period(ptype.kind, start)
            await self.open_period(ptype, start)
