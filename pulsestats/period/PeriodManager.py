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
  * A close that cannot be written is kept and retried on the next tick. If the daemon stops first, the restart finds
    several open periods of that kind: the older ones are closed (each ended when the next one started), the newest resumes.
  * Periods whose kind no longer exists are aborted at startup.
  * Award definitions are resolved again whenever stat definitions change, so an award may use a stat that the plugin
    registers after the daemon started.
"""
from __future__ import annotations

import ast
import asyncio
import logging
import math
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from itertools import pairwise
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.Entity import Entity
    from pulsestats.server.Server import Server

# Windows are counted from this Monday, so a 7-day window is an ISO week (Monday 00:00 UTC) and a 1-day window a calendar day.
_WINDOW_ANCHOR = date(1970, 1, 5)
MAX_AWARD_RANKS = 255        # pulsestats_awards.rank_position is a TINYINT UNSIGNED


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
    """Start of the fixed window of `days` days that contains `now` (UTC, counted from Monday 1970-01-05)."""
    day = (now.date() - _WINDOW_ANCHOR).days // days * days
    return datetime.combine(_WINDOW_ANCHOR + timedelta(days=day), dtime.min)


class PeriodManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        self.types: dict[str, PeriodType] = {}
        self.awards: dict[str, list[AwardDef]] = {}                # period kind -> definitions
        self.open: dict[str, Period] = {}
        self._tracked: dict[int, set[str]] = {}                    # stat definition id -> kinds that count it
        self._award_rows: list[dict[str, Any]] = []                # as stored; resolved by refresh_awards()
        self._award_errors: dict[str, str] = {}                    # "kind.award_key" -> the problem last logged
        self._closing: list[tuple[Period, datetime, bool]] = []    # closes that could not be written, retried by tick()

    # ----------------------------------------------------------------------------------------------
    # Loading (startup, synchronous)
    # ----------------------------------------------------------------------------------------------
    def load(self) -> None:
        self.types = {r["kind"]: PeriodType(**r) for r in self.repository.load_period_types(self.server.id)}
        self._award_rows = self.repository.load_award_definitions(self.server.id)
        self.refresh_awards()

        # resume what was open when the daemon stopped
        now = utcnow()
        open_rows: dict[str, list[dict[str, Any]]] = {}
        for row in self.repository.load_open_periods(self.server.id):
            ptype = self.types.get(row["kind"])
            if ptype is None or not ptype.is_active:
                self.repository.abort_period(row["id"], now)
                continue
            open_rows.setdefault(row["kind"], []).append(row)
        for kind, rows in open_rows.items():
            periods = [self._load_period(row) for row in sorted(rows, key=lambda r: r["id"])]
            # several open periods of one kind: a close failed before the daemon stopped. Each older one
            # ended when the next one started; the newest is the one still running.
            for older, newer in pairwise(periods):
                try:
                    self.repository.close_period(older.id, newer.started_at, *self._close_rows(older, newer.started_at, True))
                except Exception:
                    self.logger.exception("[%s] could not close the stale period #%d", self.server.short_name, older.id)
            self.open[kind] = periods[-1]
        self.logger.info("[%s] %d period type(s), %d award definition(s), %d period(s) resumed", self.server.short_name,
                         len(self.types), sum(len(v) for v in self.awards.values()), len(self.open))

    def _load_period(self, row: dict[str, Any]) -> Period:
        period = Period(row["id"], row["kind"], row["started_at"], row["scope_entity_id"], row["scope_target"])
        for c in self.repository.load_period_counters(row["id"]):
            period.counters[(c["entity_id"], c["stat_id"])] = float(c["value"])
            period.meta[c["entity_id"]] = (c["type_code"], c["target_name"])
        return period

    def refresh_awards(self) -> None:
        """
        Resolve the award definitions against the CURRENT stat definitions. Runs at startup and every time a stat is
        registered or changed: the plugin usually registers its stats after the daemon started.
        """
        em = self.server.entity_manager
        awards: dict[str, list[AwardDef]] = {}
        tracked: dict[int, set[str]] = {}
        for row in self._award_rows:
            if not row["is_active"] or row["period_kind"] not in self.types:
                continue
            label = f"{row['period_kind']}.{row['award_key']}"
            try:
                definition = self._resolve_award(row, em)
            except (ValueError, EvaluationError, SyntaxError) as e:
                if self._award_errors.get(label) != str(e):          # log each problem once, not on every registration
                    self._award_errors[label] = str(e)
                    self.logger.warning("[%s] award %s is not usable yet: %s (checked again when stats change)",
                                        self.server.short_name, label, e)
                continue
            if self._award_errors.pop(label, None) is not None:
                self.logger.info("[%s] award %s is valid now", self.server.short_name, label)
            awards.setdefault(definition.period_kind, []).append(definition)
            for stat_id in definition.stat_ids.values():
                tracked.setdefault(stat_id, set()).add(definition.period_kind)
        self.awards, self._tracked = awards, tracked

    @staticmethod
    def _resolve_award(row: dict[str, Any], em: Any) -> AwardDef:
        entity_type = em.get_entity_type(code=row["entity_type_code"])
        if entity_type is None:
            raise ValueError(f"unknown entity type '{row['entity_type_code']}'")
        Evaluator.check_syntax(row["value_expression"])
        names = {n.id for n in ast.walk(ast.parse(row["value_expression"].strip(), mode="eval")) if isinstance(n, ast.Name)}
        names -= set(Evaluator.FUNCTIONS) | {"true", "false", "null"}
        stat_ids = {}
        for name in names:
            stat = entity_type.stats.get(name)
            if stat is None or stat.is_derived or stat.stat_type not in (ValueType.INT, ValueType.FLOAT):
                raise ValueError(f"'{name}' is not a numeric stored stat of '{entity_type.code}'")
            stat_ids[name] = stat.id
        if row["sort_order"] not in ("asc", "desc"):
            raise ValueError("sort_order must be asc or desc")
        if not 1 <= int(row["top_n"]) <= MAX_AWARD_RANKS:
            raise ValueError(f"top_n must be between 1 and {MAX_AWARD_RANKS}")
        return AwardDef(row["period_kind"], row["award_key"], row["display_name"], entity_type.code, row["value_expression"],
                        row["sort_order"], float(row["min_value"]), int(row["top_n"]), row["scope_target"] or "", stat_ids)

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
        for period in [*self.open.values(), *(p for p, _end, _replaced in self._closing)]:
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
            try:
                if ptype.close_event == event_name:
                    await self.close_period(ptype.kind, occurred_at)
                if ptype.open_event == event_name:
                    scope = participants.get(ptype.scope_role) if ptype.scope_role else None
                    await self.open_period(ptype, occurred_at, scope)
            except Exception:
                # the event itself is processed; a period that could not be opened starts with the next open event
                self.logger.exception("[%s] '%s' could not open/close the '%s' period", self.server.short_name, event_name, ptype.kind)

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
            skipped, problem = 0, ""
            for entity_id, (type_code, target_name) in period.meta.items():
                if type_code != d.entity_type_code:
                    continue
                values = {key: period.counters.get((entity_id, stat_id), 0.0) for key, stat_id in d.stat_ids.items()}
                try:
                    value = float(Evaluator.evaluate(d.expression, values))
                except (EvaluationError, TypeError, ValueError, ArithmeticError) as e:
                    skipped, problem = skipped + 1, str(e)        # e.g. kills / deaths for someone with 0 deaths
                    continue
                if not math.isfinite(value):                      # DOUBLE cannot store inf / nan
                    skipped, problem = skipped + 1, f"{value} is not a finite number"
                    continue
                if value >= d.min_value:
                    candidates.append((value, target_name, entity_id))
            if skipped:
                self.logger.warning("[%s] award %s.%s: %d entity(ies) skipped (%s)", self.server.short_name,
                                    d.period_kind, d.award_key, skipped, problem)
            candidates.sort(key=lambda c: ((-c[0] if d.sort_order == "desc" else c[0]), c[1]))
            for rank, (value, _name, entity_id) in enumerate(candidates[:d.top_n], start=1):
                out.append((d.award_key, entity_id, rank, value))
        return out

    async def close_period(self, kind: str, ended_at: datetime, replaced: bool = False) -> Period | None:
        """Stop counting into the open period of `kind` and write its end and awards (retried by tick() if the write fails)."""
        period = self.open.pop(kind, None)
        if period is None:
            return None
        await self._write_close(period, ended_at, replaced)
        return period

    def _close_rows(self, period: Period, ended_at: datetime, replaced: bool) -> tuple[dict, list[tuple], list[tuple]]:
        """(data, counters, awards), the arguments of Repository.close_period after the period id and end time."""
        awards = self.compute_awards(period)
        counters = [(period.id, e, s, v) for (e, s), v in period.counters.items()]
        data = {"duration_seconds": max(0, int((ended_at - period.started_at).total_seconds())),
                "participants": len(period.meta), "scope": period.scope_target, "replaced": replaced}
        return data, counters, awards

    async def _write_close(self, period: Period, ended_at: datetime, replaced: bool) -> bool:
        async with self.server._flush_lock:        # no older flush may overwrite the final counters
            rows = self._close_rows(period, ended_at, replaced)
            try:
                await asyncio.to_thread(self.repository.close_period, period.id, ended_at, *rows)
            except Exception:
                # its counters stay dirty, so the normal flush still saves them until the close works
                self.logger.exception("[%s] could not close period #%d (%s), retrying on the next tick",
                                      self.server.short_name, period.id, period.kind)
                self._closing.append((period, ended_at, replaced))
                return False
            period.dirty.clear()                   # the close wrote every counter
        return True

    async def retry_closes(self) -> None:
        pending, self._closing = self._closing, []
        for period, ended_at, replaced in pending:
            await self._write_close(period, ended_at, replaced)      # queued again if it fails again

    async def tick(self, now: datetime | None = None) -> None:
        """Fixed-window periods (interval_days): close the finished window and open the current one."""
        now = now or utcnow()
        await self.retry_closes()
        for ptype in self.types.values():
            if not ptype.is_active or not ptype.interval_days:
                continue
            days = ptype.interval_days
            start = window_start(now, days)
            current = self.open.get(ptype.kind)
            if current is not None and current.started_at >= start:
                continue
            if current is not None:
                # the end of the window the period belongs to: after a long downtime it is before the current window
                await self.close_period(ptype.kind, window_start(current.started_at, days) + timedelta(days=days))
            await self.open_period(ptype, start)
