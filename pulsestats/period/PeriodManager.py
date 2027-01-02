"""
period/PeriodManager.py

one per SERVER: server.period_manager

Periods and awards, driven by DATA so the daemon never needs to know what a "map" is.

  * pulsestats_period_types   say which events open/close a period of a kind ("map": map_start .. map_end, the entity of
                              role `scope_role` is the period's scope) or that it is a fixed window ("week": interval_days 7).
  * Periods NEST: a type with a `level` is a sub-period of the open period of the nearest higher level when it opens
    (map 10 < event 20 < day 30 < week 40). The super period is the period's `parent_id`; it is chosen once, when the
    period opens, so a map that started before midnight stays a sub-period of the day it started in.
  * A type can be STACKED on another kind (`requires_kind`, #255): it opens periods only while a period of that kind
    is open, and closing that one closes them. A `round` stacked on `event` costs nothing on an ordinary night and
    counts every round of the three maps of an event, which is where "who was alive at round_end" is a question.
    Independent of `level`: nesting is which period a period is INSIDE, this is whether it runs at all.
  * While a period is open, the changes of the stats it TRACKS are added to it: COUNTERS (the sum of the changes, numeric
    stats) and the value before the first change and after the last one (any stat type). A stat is tracked when its
    value_config says `period_tracked: true`, when it says nothing and is a main or ranked stat, and always when an
    award reads it (tracks()). Every info change is kept, and so are the players who played (online when it opened,
    connected later, or changed by an event) and the entities that changed any stat, tracked or not.
  * When the period closes, each applicable award definition is evaluated on those counters: its value_config is an
    expression over stat keys ("infections * 2 + damage_total // 1000") or an if/elif/else list with variables, like a
    stat rule. The candidates are the entities that changed a stat the award reads, minus those no branch applies to.
    The top N are written to pulsestats_awards, and the period row gets its end time and a small `data` summary. A map can have its own awards: a definition with scope_target = the
    map's target_name REPLACES the global one with the same award_key for that map.

Safety:
  * Counters, values and players are written with the normal flush (same transaction as the stats). Closing a period
    takes the server's flush lock so no older flush can overwrite the final counters.
  * Open periods are RESUMED after a restart (their counters, values and players are reloaded), so a weekly period
    survives a daemon restart.
  * A new `open_event` while a period of that kind is still open closes the old one first (the map_end was missed).
  * A close that cannot be written is kept and retried on the next tick. If the daemon stops first, the restart finds
    several open periods of that kind: the older ones are closed (each ended when the next one started), the newest resumes.
  * Periods whose kind no longer exists are aborted at startup.
  * A server that goes OFFLINE (its connection ends and no new one comes within PulseStats.OfflineGraceSeconds) gets
    the periods its events opened (map, round, event...) closed, ended when it went offline: nothing would ever send
    their close event. The calendar windows (interval_days) go on, they end with the clock. A quick reconnection (a
    network drop, a daemon restart) is not offline, so a map keeps its period.

Events: opening a period fires the built-in `period_start`, closing it `period_end` and then one `award_given` per award
rank (event/builtin.py), once the close is written. They carry the period as flat `period_*` fields. The stale periods
that load() closes at startup fire nothing (the daemon is not serving yet).
  * A close that gave awards is also posted, once, to the server's webhooks that announce its kind (a Discord
    channel, utils/webhooks.py). In a task of its own after the events: a slow or dead webhook never holds a close.
  * Award definitions are resolved again whenever stat definitions change, so an award may use a stat that the plugin
    registers after the daemon started.

Stat pauses (pulsestats_stat_pauses, the panel's "Stat pauses" page): a rule names a period kind, optionally the entity
its periods are about (the map 'ze_mako_reactor') and optionally the dates its periods start in (a day, a week). While a
period it matches is open, nothing counts - every event is processed like one of the ranking pause (#753): state only.
Unlike that pause, the periods go on: the paused map still opens and closes (with no counters, so no awards), and the
rounds inside it open and close too. active_pause() says which rule holds the server now; Server.sync_stats_hold()
follows it (the sessions stop adding seconds while it holds).
"""
from __future__ import annotations

import ast
import asyncio
import calendar
import json
import keyword
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from itertools import pairwise
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import HIDDEN_PLAYER_NAME, PLAYER_ENTITY_TYPE
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.resolvers.ValueResolver import LoopContext, ValueResolver
from pulsestats.utils import webhooks
from pulsestats.utils.common import is_identifier, utcnow

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.Entity import Entity
    from pulsestats.server.Server import Server

# Windows are counted from this Monday, so a 7-day window is an ISO week (Monday 00:00 UTC) and a 1-day window a calendar day.
_WINDOW_ANCHOR = date(1970, 1, 5)
MAX_AWARD_RANKS = 255        # pulsestats_awards.rank_position is a TINYINT UNSIGNED
MAX_AWARD_CONFIG_LENGTH = 4096
_RESOLVER = ValueResolver({})   # parses and evaluates award values; it keeps no state between calls


@dataclass
class PeriodType:
    kind: str
    display_name: str
    open_event: str | None
    close_event: str | None
    scope_role: str | None
    interval_days: int | None
    is_active: bool = True
    level: int | None = None                      # nesting: a period is a sub-period of the nearest higher level (None: not nested)
    requires_kind: str | None = None              # #255: it only opens while a period of THAT kind is open


@dataclass
class PauseRule:
    """A stat pause of the panel: no stat counts while a period it matches is open."""
    id: int
    name: str
    period_kind: str
    scope_target: str | None = None               # only the periods about this entity (a map's name); None: any
    from_date: date | None = None                 # only the periods that start (a window: that overlap) from that day...
    to_date: date | None = None                   # ...until that day, included. None: no bound
    is_active: bool = True
    condition: str | None = None                  # an expression on the event (as a stat rule reads it): when set, only
                                                  # the events it is true for are held, and the sessions' seconds count


def as_date(value: Any) -> date | None:
    """A DATE column, an ISO string or nothing."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


@dataclass
class AwardDef:
    period_kind: str
    award_key: str
    display_name: str
    entity_type_code: str
    value: Any                                    # parsed value_config.value: a number, an expression or an if/elif/else list
    variables: dict[str, Any]                     # parsed value_config.variables, evaluated in order before the value
    sort_order: str
    min_value: float
    top_n: int
    scope_target: str
    stat_ids: dict[str, int]                      # stat key -> definition id (every stat key the expressions read)
    description: str | None = None
    image: str | None = None                      # a path or a URL the website draws; the daemon stores no files
    value_type: str | None = None                 # the type of the stat it ranks by (a duration), None when it is worked out


@dataclass
class Period:
    id: int
    kind: str
    started_at: datetime
    scope_entity_id: int | None = None
    scope_target: str | None = None
    parent_id: int | None = None                                              # the super period
    parent_kind: str | None = None
    scope_type: str | None = None                                             # entity type code of the scope entity
    counters: dict[tuple[int, int], float] = field(default_factory=dict)      # (entity_id, stat_id) -> sum of the changes (numeric)
    values: dict[tuple[int, int], list] = field(default_factory=dict)        # (entity_id, stat_id) -> [before first change, after last]
    infos: dict[tuple[int, int], list] = field(default_factory=dict)         # (entity_id, info_id) -> [before first change, after last]
    players: set[int] = field(default_factory=set)                           # player entity ids that played in this period
    # the seconds each of them was PLAYING in it (count_active): not in it, one whose seconds are not known (a period
    # opened before they were kept)
    active: dict[int, float] = field(default_factory=dict)
    meta: dict[int, tuple[str, str]] = field(default_factory=dict)            # entity_id -> (entity type code, target_name)
    dirty: set[tuple[int, int]] = field(default_factory=set)                 # (entity_id, stat_id) not written yet
    dirty_infos: set[tuple[int, int]] = field(default_factory=set)           # (entity_id, info_id) not written yet
    dirty_players: set[int] = field(default_factory=set)
    offline: bool = False                                                    # closed because its server went offline (data.offline)
    paused: bool = False                                                     # closed because the ranking was paused (data.paused, #753)
    interrupted: bool = False                                                # a pause held it, all of it or a part: no awards
    # it opened below MinPlayers and the minimum was not reached since: the payload of the event that opened it, whose
    # stats wait (count_waiting). None: it counts as played
    uncounted: dict[str, Any] | None = None
    data_saved: dict[str, Any] | None = field(default_factory=dict)          # what its row's data says; None: not known

    def open_data(self) -> dict[str, Any]:
        """What the row of an open period says, for a restart and the live breakdowns: a pause cut it, it is uncounted."""
        data: dict[str, Any] = {"interrupted": True} if self.interrupted else {}
        if self.uncounted is not None:
            data["uncounted"] = self.uncounted
        return data


def window_start(now: datetime, days: int) -> datetime:
    """Start of the fixed window of `days` days that contains `now` (UTC, counted from Monday 1970-01-05)."""
    day = (now.date() - _WINDOW_ANCHOR).days // days * days
    return datetime.combine(_WINDOW_ANCHOR + timedelta(days=day), dtime.min)


def award_config(row: dict[str, Any]) -> Any:
    """The value_config of an award row; a row with only the legacy value_expression is {"value": value_expression}."""
    config = row.get("value_config")
    if config is None and row.get("value_expression") is not None:
        config = {"value": row["value_expression"]}
    return config


def parse_award_config(config: Any) -> tuple[Any, dict[str, Any], set[str]]:
    """
    Check an award's value_config: {"value": <operand>, "variables": {"name": <operand>, ...}}. An operand is what a stat
    rule takes: a number, an expression or an if/elif/else list (nested lists too). The expressions read the period
    counters by stat key (`kills`) and the variables declared before (`variables.kd`).
    Returns (value, variables, the names the expressions read); raises ValueError (or EvaluationError).
    """
    if not isinstance(config, dict) or "value" not in config or not set(config) <= {"value", "variables"}:
        raise ValueError("value_config must be an object with 'value' and optional 'variables'")
    if len(json.dumps(config)) > MAX_AWARD_CONFIG_LENGTH:
        raise ValueError(f"value_config is longer than {MAX_AWARD_CONFIG_LENGTH} characters")
    raw_variables = config.get("variables") or {}
    if not isinstance(raw_variables, dict):
        raise ValueError("value_config.variables must be an object")
    variables: dict[str, Any] = {}
    for name, operand in raw_variables.items():
        if not is_identifier(name) or keyword.iskeyword(name):
            raise ValueError(f"variable '{name}' must be an identifier")
        variables[name] = _RESOLVER.resolve_this_value(operand)
    value = _RESOLVER.resolve_this_value(config["value"])

    names: set[str] = set()
    declared: set[str] = set()
    for scope, operand in [*variables.items(), (None, value)]:
        for expression in _operand_expressions(operand):
            for node in ast.walk(ast.parse(expression.strip(), mode="eval")):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "variables":
                    if node.attr not in declared:
                        raise ValueError(f"'variables.{node.attr}' is not a variable declared before it")
        if scope is not None:
            declared.add(scope)
    names -= set(Evaluator.FUNCTIONS) | set(Evaluator.NAME_CONSTANTS) | {"variables"}
    if not names:
        raise ValueError("value_config reads no stat")
    return value, variables, names


def _operand_expressions(operand: Any) -> list[str]:
    """Every expression string of a parsed operand (the conditions and values of an if/elif/else list too)."""
    if isinstance(operand, str):
        return [operand]
    if isinstance(operand, LoopContext):
        # an award reads the period counters of ONE entity, which has nothing to go through
        raise ValueError("an award's value cannot loop: 'for' is for the rules of an event")
    if not isinstance(operand, list):
        return []
    out = []
    for condition in operand:
        if isinstance(condition.expression, str):
            out.append(condition.expression)
        out += _operand_expressions(condition.then_expression)
    return out


def evaluate_award(definition: AwardDef, counters: dict[str, float]) -> tuple[bool, Any]:
    """(True, value) for one entity, or (False, None) when no branch of its if/elif list applies (not a candidate)."""
    variables: dict[str, Any] = {}
    context = {**counters, "variables": variables}
    for name, operand in definition.variables.items():
        matched, result = _RESOLVER.evaluate_operand(operand, context)
        if matched:
            variables[name] = result
    return _RESOLVER.evaluate_operand(definition.value, context)


def unix(moment: datetime) -> int:
    """A naive UTC datetime as unix seconds."""
    return calendar.timegm(moment.utctimetuple())


def widest_first(types) -> list[PeriodType]:
    """Highest level first (types without a level last, longest window first): a super period opens before its subs."""
    return sorted(types, key=lambda t: (t.level is None, -(t.level or 0), -(t.interval_days or 0)))


def is_part(ptype: PeriodType, types) -> bool:
    """
    Whether `ptype`'s periods are parts of a wider kind's about the same thing: a round (level 5, scope `map`)
    is a part of the map (level 10, scope `map`), #535.

    A part does not tile the timeline: what happens between a round's `round_end` and the next `round_start`
    is in the map and in no round. So "the finest period" - the one a player notices, the one a trend is
    counted over - is the map, not its rounds.
    """
    if ptype.level is None or not ptype.open_event or not ptype.scope_role:
        return False
    return any(other is not ptype and other.level is not None and other.level > ptype.level
               and other.open_event and other.scope_role == ptype.scope_role for other in types)


def wholes(types) -> list[PeriodType]:
    """`types` without the ones that are parts of another (`is_part`); all of them when that would leave none."""
    types = list(types)
    kept = [ptype for ptype in types if not is_part(ptype, types)]
    return kept or types


class PeriodManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        self.types: dict[str, PeriodType] = {}
        self.awards: dict[str, list[AwardDef]] = {}                # period kind -> definitions
        self.open: dict[str, Period] = {}
        self._award_rows: list[dict[str, Any]] = []                # as stored; resolved by refresh_awards()
        self._award_errors: dict[str, str] = {}                    # "kind.award_key" -> the problem last logged
        self._award_stats: set[int] = set()                        # stat ids an award reads: always tracked (tracks())
        self._untracked_warned: set[int] = set()                   # period_tracked: false overruled, logged once
        self._closing: list[tuple[Period, datetime, bool]] = []    # closes that could not be written, retried by tick()
        self._writing: dict[int, Period] = {}                      # closes being written, or waiting for the flush lock
        self._webhook_tasks: set[asyncio.Task] = set()             # announcements being posted (kept: asyncio holds weakly)
        self.pause_rules: list[PauseRule] = []                     # the stat pauses of the panel (pulsestats_stat_pauses)
        # kind -> what scope_pause (PauseStatsWhen) last worked out for it: (what it was about, whether it holds)
        self._scope_pause_seen: dict[str, tuple[tuple[Any, ...], bool]] = {}
        self._scope_pause_warned: set[str] = set()
        # kind -> scope of what is being played while the ranking is paused (#753): reopened at the resume
        self._under_pause: dict[str, Entity | None] = {}
        # the kinds a pause closed before this daemon started: what is played is the server's current map
        # (reopen_event_periods), until an event of the pause says otherwise
        self._pause_restored: set[str] = set()

    # ----------------------------------------------------------------------------------------------
    # Loading (startup, synchronous)
    # ----------------------------------------------------------------------------------------------
    def load(self) -> None:
        self.types = {r["kind"]: PeriodType(**r) for r in self.repository.load_period_types(self.server.id)}
        self.set_pause_rules(self.repository.load_stat_pauses(self.server.id), sync=False)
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
                    self.repository.close_period(older.id, newer.started_at, *self._close_rows(older, newer.started_at, True),
                                                 self.breakdown_type_id(older))
                except Exception:
                    self.logger.exception("[%s] could not close the stale period #%d", self.server.short_name, older.id)
            self.open[kind] = periods[-1]
        kinds = {period.id: period.kind for period in self.open.values()}
        for period in self.open.values():
            period.parent_kind = kinds.get(period.parent_id)
        self.logger.info("[%s] %d period type(s), %d award definition(s), %d period(s) resumed", self.server.short_name,
                         len(self.types), sum(len(v) for v in self.awards.values()), len(self.open))
        self._sync_hold()

    def _load_period(self, row: dict[str, Any]) -> Period:
        period = Period(row["id"], row["kind"], row["started_at"], row["scope_entity_id"], row["scope_target"], row.get("parent_id"))
        if period.scope_entity_id is not None:
            period.scope_type = self._scope_type(self.types[row["kind"]])
        for c in self.repository.load_period_counters(row["id"]):
            key = (c["entity_id"], c["stat_id"])
            period.counters[key] = float(c["value"])
            if c["start_value"] is not None or c["end_value"] is not None:      # NULL: a row written before values were kept
                period.values[key] = [c["start_value"], c["end_value"]]
            period.meta[c["entity_id"]] = (c["type_code"], c["target_name"])
        for i in self.repository.load_period_infos(row["id"]):
            period.infos[(i["entity_id"], i["info_id"])] = [i["start_value"], i["end_value"]]
        played = self.repository.load_period_players(row["id"])
        period.players.update(played)
        period.active.update({player_id: seconds for player_id, seconds in played.items() if seconds is not None})
        data = row.get("data") or {}
        period.interrupted = bool(data.get("interrupted"))
        period.uncounted = data["uncounted"] if isinstance(data.get("uncounted"), dict) else None
        period.data_saved = period.open_data()
        return period

    def _scope_type(self, ptype: PeriodType) -> str | None:
        """The entity type of a type's scope role, read from its open event (for a period resumed after a restart)."""
        event = self.server.event_manager.get_event_by_name(ptype.open_event) if ptype.open_event else None
        role = event.roles.get(ptype.scope_role) if event is not None and ptype.scope_role else None
        return role.entity_type.code if role is not None else None

    def refresh_awards(self) -> None:
        """
        Resolve the award definitions against the CURRENT stat definitions. Runs at startup and every time a stat is
        registered or changed: the plugin usually registers its stats after the daemon started.
        """
        em = self.server.entity_manager
        awards: dict[str, list[AwardDef]] = {}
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
        self.awards = awards
        self._award_stats = {stat_id for definitions in awards.values() for d in definitions for stat_id in d.stat_ids.values()}
        self._warn_untracked_award_stats(em)

    def _warn_untracked_award_stats(self, em: Any) -> None:
        """An award reads a stat whose value_config says `period_tracked: false`: the award wins, say so once."""
        for definitions in self.awards.values():
            for d in definitions:
                entity_type = em.get_entity_type(code=d.entity_type_code)
                for key, stat_id in d.stat_ids.items():
                    stat = entity_type.stats.get(key) if entity_type is not None else None
                    if stat is not None and stat.period_tracked is False and stat_id not in self._untracked_warned:
                        self._untracked_warned.add(stat_id)
                        self.logger.warning("[%s] %s.%s says period_tracked: false, but the award %s.%s reads it: "
                                            "the periods keep it", self.server.short_name, d.entity_type_code, key,
                                            d.period_kind, d.award_key)

    def tracks(self, definition: Any) -> bool:
        """
        Whether the open periods keep the changes of this stat: what the stat says (tracked_in_periods: its own
        `period_tracked`, else main or ranked), or an award reads it. The award wins over `period_tracked: false`:
        a period that closes ranks its counters, and an award with no counter would rank nobody - silently.

        `PeriodTrackAllStats` keeps every stat that can be counted, whatever it says - what every server did
        before the flag existed. It is the one answer a deployment cannot write stat by stat: a server that
        wants its whole history per period would otherwise need `period_tracked: true` on each of fifty stats,
        and a new stat would quietly not be kept. `period_tracked: false` is still obeyed under it, because
        that one IS written stat by stat and says what somebody decided about that stat.
        """
        if definition.is_derived:
            return False
        if definition.id in self._award_stats or definition.tracked_in_periods:
            return True
        return definition.period_tracked is None and bool(self.server.config.get("PeriodTrackAllStats", False))

    def forget_entity_stats(self, entity_ids: set[int]) -> None:
        """
        Drop what the periods still open have COUNTED for these entities, in memory, keeping the fact that they
        were there (#182). `forget_entity` below is the other case: the entity is gone and nothing about it stays.

        A reset of a player's stats or of their breakdown totals is undone by the next close otherwise: the open
        map still holds its counters, the flush writes them, and the close adds them to the totals that were
        just cleared. Forgetting them here is the in-memory half of that; the rows already written are deleted by
        Repository.reset_open_period_stats.

        The entity stays a participant (`meta`) and a player who played (`players`): they really were there, and
        a reset is about the numbers, not about rewriting who was on the server.
        """
        if not entity_ids:
            return
        for period in self._held_periods():
            for store in (period.counters, period.values):
                for key in [key for key in store if key[0] in entity_ids]:
                    del store[key]
            period.dirty -= {key for key in period.dirty if key[0] in entity_ids}

    @staticmethod
    def _resolve_award(row: dict[str, Any], em: Any) -> AwardDef:
        entity_type = em.get_entity_type(code=row["entity_type_code"])
        if entity_type is None:
            raise ValueError(f"unknown entity type '{row['entity_type_code']}'")
        value, variables, names = parse_award_config(award_config(row))
        stat_ids = {}
        for name in names:
            stat = entity_type.stats.get(name)
            # a point in time is a clock, not something anybody gained over the period: ValueType.is_cumulative
            if stat is None or stat.is_derived or not stat.stat_type.is_cumulative:
                raise ValueError(f"'{name}' is not a stat of '{entity_type.code}' that adds up over a period")
            stat_ids[name] = stat.id
        if row["sort_order"] not in ("asc", "desc"):
            raise ValueError("sort_order must be asc or desc")
        if not 1 <= int(row["top_n"]) <= MAX_AWARD_RANKS:
            raise ValueError(f"top_n must be between 1 and {MAX_AWARD_RANKS}")
        return AwardDef(row["period_kind"], row["award_key"], row["display_name"], entity_type.code, value, variables,
                        row["sort_order"], float(row["min_value"]), int(row["top_n"]), row["scope_target"] or "",
                        stat_ids, row.get("description") or None, row.get("image") or None,
                        entity_type.stats[value].stat_type.value if isinstance(value, str) and value in stat_ids else None)

    # ----------------------------------------------------------------------------------------------
    # Definitions changed while the daemon runs (the panel's period and award editor)
    # ----------------------------------------------------------------------------------------------
    # load() is a startup path: it also resumes the periods that were open, closes the stale ones and aborts
    # the ones whose type is gone. Calling it to pick up one edited row would re-run all of that against
    # periods that are open RIGHT NOW. These four replace a single definition instead, which is why an edit
    # from the panel is live without a restart and without touching what is running.
    def apply_period_type(self, row: dict[str, Any]) -> None:
        """A type was added or replaced: the live copy becomes the new row, and the awards of its kind resolve."""
        self.types[row["kind"]] = PeriodType(**row)
        self.refresh_awards()

    def remove_period_type(self, kind: str) -> None:
        """
        A type was deleted: it is gone from memory, and so are the award definitions that ranked its periods.

        Their rows go with it in the database (the route deletes them), and keeping them here would leave
        refresh_awards resolving awards of a kind that no longer exists - it skips them, but the panel would
        still list them.
        """
        self.types.pop(kind, None)
        self._award_rows = [row for row in self._award_rows if row["period_kind"] != kind]
        self.refresh_awards()

    def apply_award_definition(self, row: dict[str, Any]) -> None:
        """An award was added or replaced. Returns nothing: whether it is usable is refresh_awards' answer."""
        self._award_rows = [candidate for candidate in self._award_rows
                            if not self._same_award(candidate, row["period_kind"], row["award_key"],
                                                    row.get("scope_target") or "")]
        self._award_rows.append(row)
        self.refresh_awards()

    def remove_award_definition(self, period_kind: str, award_key: str, scope_target: str = "") -> None:
        self._award_rows = [candidate for candidate in self._award_rows
                            if not self._same_award(candidate, period_kind, award_key, scope_target)]
        self._award_errors.pop(f"{period_kind}.{award_key}", None)
        self.refresh_awards()

    def award_row(self, period_kind: str, award_key: str, scope_target: str = "") -> dict[str, Any] | None:
        """The stored row of one award definition, which is the identity its UNIQUE key gives it."""
        return next((row for row in self._award_rows
                     if self._same_award(row, period_kind, award_key, scope_target)), None)

    @staticmethod
    def _same_award(row: dict[str, Any], period_kind: str, award_key: str, scope_target: str) -> bool:
        return (row["period_kind"] == period_kind and row["award_key"] == award_key
                and (row.get("scope_target") or "") == scope_target)

    def award_problem(self, period_kind: str, award_key: str) -> str | None:
        """Why an award is not usable yet, in the words refresh_awards logged, or None when it resolved."""
        return self._award_errors.get(f"{period_kind}.{award_key}")

    # ----------------------------------------------------------------------------------------------
    # Counting
    # ----------------------------------------------------------------------------------------------
    def finest_open(self) -> Period | None:
        """
        The finest period open right now - the map rather than the day it is in: the lowest `level` (a type with no
        level after those with one), then the shortest window (a period bound to an event has none), then the one
        that opened last. What a stat change is said to have happened in (#363).
        """
        def fineness(period: Period) -> tuple[Any, ...]:
            ptype = self.types.get(period.kind)
            level = ptype.level if ptype is not None else None
            interval = getattr(ptype, "interval_days", None) or 0
            return (level is None, level or 0, interval, -period.started_at.timestamp())

        return min(self.open.values(), key=fineness, default=None)

    def count_change(self, entity: Entity, stat_key: str, old: Any, new: Any) -> None:
        """
        Called for every gameplay stat change (event rules and plugin pushes; not admin edits). Every open period gets it:
        for a stat the periods track (tracks()), the DELTA of a numeric stat is added to its counter, and the value
        before the first change and after the last one are kept for any stat type. Any change, tracked or not, makes
        the entity a participant of the period (and a player one who played in it).
        """
        definition = entity.type.stats.get(stat_key)
        if definition is None or definition.is_derived or not self.open:
            return
        if old is None:
            old = definition.initial_value
        if new == old:
            return
        tracked = self.tracks(definition)
        numeric = tracked and definition.stat_type.is_cumulative
        delta = 0.0
        if numeric:
            try:
                delta = float(new) - float(old)
            except (TypeError, ValueError):
                numeric = False
        key = (entity.id, definition.id)
        for period in self.open.values():
            if tracked:
                if numeric:
                    period.counters[key] = period.counters.get(key, 0.0) + delta
                self._keep_change(period.values, key, old, new)
                period.dirty.add(key)
            period.meta[entity.id] = (entity.type.code, entity.target_name)
            if entity.is_player():
                self._add_player(period, entity.id)

    def count_info_change(self, entity: Entity, info_key: str, old: Any, new: Any) -> None:
        """Called for every info change outside admin edits: every open period keeps its value before and after."""
        definition = entity.type.infos.get(info_key)
        if definition is None or new == old or not self.open:
            return
        key = (entity.id, definition.id)
        for period in self.open.values():
            self._keep_change(period.infos, key, old, new)
            period.dirty_infos.add(key)
            if entity.is_player():
                self._add_player(period, entity.id)

    def add_player(self, player: Entity) -> None:
        """A player connected: it plays in every open period."""
        for period in self.open.values():
            self._add_player(period, player.id)

    @staticmethod
    def _keep_change(values: dict[tuple[int, int], list], key: tuple[int, int], old: Any, new: Any) -> None:
        entry = values.get(key)
        if entry is None:
            values[key] = [old, new]
        else:
            entry[1] = new

    @staticmethod
    def _add_player(period: Period, player_id: int) -> None:
        if player_id not in period.players:
            period.players.add(player_id)
            period.active[player_id] = 0
            period.dirty_players.add(player_id)

    def count_active(self, sessions: Any = None) -> None:
        """
        Give the open periods a breakdown is kept of (the map) the seconds each player was playing since the last time:
        not AFK, not spectating, the "time played" of a map. Before anything that changes who or what the seconds are
        of - a period opens or closes, a player leaves - and with every heartbeat, so a crash loses a minute at most.
        """
        now = time.monotonic()
        periods = [period for period in self.open.values() if self.breakdown_type_id(period) is not None]
        for session in list(self.server.player_manager.sessions.values()) if sessions is None else sessions:
            if session.player is None:
                continue
            active = session.totals(now)["active"]
            gained = active - session.active_counted
            if gained <= 0:
                continue
            session.active_counted = active
            for period in periods:
                if session.player.id in period.active:
                    period.active[session.player.id] += gained
                    period.dirty_players.add(session.player.id)

    def active_seconds(self, period: Period) -> int | None:
        """The seconds its players were playing in it, all of them together; None for a kind they are not counted in."""
        return int(sum(period.active.values())) if self.breakdown_type_id(period) is not None else None

    def is_closing(self, period: Period) -> bool:
        """True while the close of `period` failed to be written and waits for tick() to retry it."""
        return any(waiting is period for waiting, _end, _replaced in self._closing)

    def _held_periods(self) -> list[Period]:
        """
        The periods whose rows a flush or a close may still write: open, being closed, or waiting for a retry. One
        that waited for the flush lock was in none of the lists: what was deleted before its turn stayed in it, and
        its close was refused forever.
        """
        return [*self.open.values(), *self._writing.values(), *(p for p, _end, _replaced in self._closing)]

    def scopes_entity(self, entity_id: int) -> Period | None:
        """The open (or closing) period scoped to this entity, if any."""
        for period in self._held_periods():
            if period.scope_entity_id == entity_id:
                return period
        return None

    def forget_stat(self, stat_id: int) -> None:
        """
        A stat definition was deleted (web API): drop what the open and closing periods counted for it, for the
        same reason as forget_entity - its period rows went with the definition (ON DELETE CASCADE), and a flush
        that still held them would write rows for a stat id that no longer exists.
        """
        for period in self._held_periods():
            for store in (period.counters, period.values):
                for key in [key for key in store if key[1] == stat_id]:
                    del store[key]
            period.dirty = {key for key in period.dirty if key[1] != stat_id}

    def forget_info(self, info_id: int) -> None:
        """forget_stat() for an info definition."""
        for period in self._held_periods():
            for key in [key for key in period.infos if key[1] == info_id]:
                del period.infos[key]
            period.dirty_infos = {key for key in period.dirty_infos if key[1] != info_id}

    def held_entity_ids(self) -> set[int]:
        """
        Every entity the open and closing periods hold something for: a scope, a counter, a value, an info, a
        player who played or a participant. A delete_entities schedule leaves these for a later run: the close
        would write their rows again otherwise (forget_entity is the other way, for a delete asked by hand).
        """
        held: set[int] = set()
        for period in self._held_periods():
            if period.scope_entity_id is not None:
                held.add(period.scope_entity_id)
            for store in (period.counters, period.values, period.infos):
                held.update(key[0] for key in store)
            held.update(period.players)
            held.update(period.meta)
        held.update(scope.id for scope in self._under_pause.values() if scope is not None)
        return held

    def forget_entity(self, entity_id: int) -> None:
        """
        The entity was deleted (web API): drop everything the open and closing periods hold for it. Its period rows
        are already gone (ON DELETE CASCADE); keeping its counters, values or player id would make the next flush,
        and the period close, write rows that reference a missing entity, which the database refuses forever.
        """
        for period in self._held_periods():
            for store in (period.counters, period.values, period.infos):
                for key in [key for key in store if key[0] == entity_id]:
                    del store[key]
            period.dirty = {key for key in period.dirty if key[0] != entity_id}
            period.dirty_infos = {key for key in period.dirty_infos if key[0] != entity_id}
            period.players.discard(entity_id)
            period.active.pop(entity_id, None)
            period.dirty_players.discard(entity_id)
            period.meta.pop(entity_id, None)
        self._under_pause = {kind: scope for kind, scope in self._under_pause.items()
                             if scope is None or scope.id != entity_id}

    def collect_dirty(self, batch) -> list[tuple[Period, set, set, set]]:
        """Move what changed into the flush batch. Returns what is needed to undo it if the write fails."""
        restore = []
        for period in self._held_periods():
            if not (period.dirty or period.dirty_infos or period.dirty_players):
                continue
            stats, infos, players = period.dirty, period.dirty_infos, period.dirty_players
            period.dirty, period.dirty_infos, period.dirty_players = set(), set(), set()
            batch.period_stats.extend(self._stat_row(period, key) for key in stats)
            batch.period_infos.extend((period.id, e, i, *period.infos[(e, i)]) for e, i in infos)
            batch.period_players.extend((period.id, player_id, period.active.get(player_id)) for player_id in players)
            restore.append((period, stats, infos, players))
        for period in self.open.values():
            data = period.open_data()
            if data != period.data_saved:
                batch.period_data.append((period.id, data))
                period.data_saved = data
                restore.append((period, set(), set(), set()))
        return restore

    def restore_dirty(self, restore: list[tuple[Period, set, set, set]]) -> None:
        for period, stats, infos, players in restore:
            period.dirty |= stats
            period.dirty_infos |= infos
            period.dirty_players |= players
            period.data_saved = None                      # written again: it may have been in this batch

    @staticmethod
    def _stat_row(period: Period, key: tuple[int, int]) -> tuple:
        """(period_id, entity_id, stat_id, counter, value before, value after) for pulsestats_period_stats."""
        start, end = period.values.get(key) or (None, None)
        return (period.id, *key, period.counters.get(key, 0.0), start, end)

    # ----------------------------------------------------------------------------------------------
    # Opening / closing
    # ----------------------------------------------------------------------------------------------
    async def handle_event(self, event_name: str, participants: dict[str, Entity], occurred_at: datetime,
                           uncounted: dict[str, Any] | None = None) -> None:
        """
        Called after every processed event: close the periods bound to it, then open the ones it starts, the highest
        level first so that a super period exists before its sub-periods look for it.

        `uncounted`: the event's payload when MinPlayers held its stats. The period it opens keeps it, and counts
        once the minimum is reached (count_waiting). Not a part of another period (a round, is_part): what a round's
        start does to the stats is about that moment, not about the round having been played.
        """
        active = [ptype for ptype in self.types.values() if ptype.is_active]
        for ptype in active:
            if ptype.close_event == event_name:
                try:
                    await self.close_period(ptype.kind, occurred_at)
                except Exception:
                    self.logger.exception("[%s] '%s' could not close the '%s' period", self.server.short_name, event_name, ptype.kind)
        for ptype in widest_first(active):
            if ptype.open_event == event_name:
                problem = self.requirement_problem(ptype)
                if problem is not None:
                    # a type stacked on another kind: its open event is simply not an opening right now
                    self.logger.debug("[%s] '%s' does not open the '%s' period: %s", self.server.short_name,
                                      event_name, ptype.kind, problem)
                    continue
                try:
                    scope = participants.get(ptype.scope_role) if ptype.scope_role else None
                    await self.open_period(ptype, occurred_at, scope,
                                           None if is_part(ptype, self.types.values()) else uncounted)
                except Exception:
                    # the event itself is processed; a period that could not be opened starts with the next open event
                    self.logger.exception("[%s] '%s' could not open the '%s' period", self.server.short_name, event_name, ptype.kind)

    async def count_waiting(self) -> None:
        """
        MinPlayers was reached while a period that opened below it is still open: it is played after all. The stats of
        the event that opened it (a map's "times played") are counted now, once, and its players' breakdown counts it.
        A period that closes before that never counts. Called whenever the counting state may have changed
        (Server.notify_counting); a pause keeps them waiting.
        """
        waiting = [period for period in self.open.values() if period.uncounted is not None]
        if not waiting or self.server.stats_paused() or not self.server.min_players_state()[0]:
            return
        events: dict[str, dict[str, Any]] = {}            # two kinds one event opened: its stats count once
        for period in waiting:
            ptype = self.types.get(period.kind)
            if ptype is not None and ptype.open_event:
                events[ptype.open_event] = period.uncounted or {}
            period.uncounted = None                       # before the first await: nobody counts it a second time
        for event_name, payload in events.items():
            await self.server.event_manager.count_late(event_name, payload)

    async def open_period(self, ptype: PeriodType, started_at: datetime, scope: Entity | None = None,
                          uncounted: dict[str, Any] | None = None) -> Period:
        if ptype.kind in self.open:
            await self.close_period(ptype.kind, started_at, replaced=True)       # the close event was missed
        self.count_active()                           # what they played until now is not this period's
        parent = self.super_period(ptype)
        parent_id = parent.id if parent else None
        period_id = await asyncio.to_thread(self.repository.insert_period, self.server.id, ptype.kind,
                                            scope.id if scope else None, started_at, parent_id)
        period = Period(period_id, ptype.kind, started_at, scope.id if scope else None, scope.target_name if scope else None, parent_id,
                        parent.kind if parent else None, scope.type.code if scope else None, uncounted=uncounted)
        for session in self.server.player_manager.sessions.values():           # who is online plays in it from the start
            if session.player is not None:
                self._add_player(period, session.player.id)
        self.open[ptype.kind] = period
        self._sync_hold()           # a stat pause on this period holds from its start (its period_start included)
        await self.server.event_manager.fire_builtin("period_start", self.period_fields(period), started_at)
        return period

    def super_period(self, ptype: PeriodType) -> Period | None:
        """
        The open period a new period of `ptype` is a sub-period of: the one with the nearest HIGHER level (the newest if
        two types share that level). None when `ptype` has no level or nothing above it is open.
        """
        if ptype.level is None:
            return None
        candidates = []
        for period in self.open.values():
            other = self.types.get(period.kind)
            if other is not None and other.level is not None and other.level > ptype.level:
                candidates.append((other.level, period))
        if not candidates:
            return None
        nearest = min(level for level, _period in candidates)
        return max((period for level, period in candidates if level == nearest), key=lambda p: (p.started_at, p.id))

    # ----------------------------------------------------------------------------------------------
    # Stat pauses (pulsestats_stat_pauses, the panel's "Stat pauses" page)
    # ----------------------------------------------------------------------------------------------
    def set_pause_rules(self, rows: list[dict[str, Any]], sync: bool = True) -> None:
        """Replace the stat pauses (at load, and after every edit in the panel), and hold or release at once."""
        rules = []
        for row in rows:
            try:
                rules.append(PauseRule(int(row["id"]), str(row.get("name") or ""), str(row["period_kind"]),
                                       (row.get("scope_target") or None), as_date(row.get("from_date")),
                                       as_date(row.get("to_date")), bool(row.get("is_active", True)),
                                       (str(row.get("condition_expr") or "").strip() or None)))
            except (KeyError, TypeError, ValueError):
                self.logger.warning("[%s] stat pause %r is not usable, skipped", self.server.short_name, row.get("id"))
        self.pause_rules = rules
        if sync:
            self._sync_hold()

    def pause_matches(self, rule: PauseRule, kind: str, scope_target: str | None, started_at: datetime) -> bool:
        """
        Whether a period of `kind`, about `scope_target`, that started at `started_at` is one `rule` pauses. A fixed
        window (a day, a week) is in the dates when it overlaps them, so "the week of the 23rd" is the week the 23rd is
        in; a period an event opens (a map, a round) when it STARTED in them.
        """
        if not rule.is_active or rule.period_kind != kind:
            return False
        if rule.scope_target is not None and (scope_target or "").casefold() != rule.scope_target.casefold():
            return False
        if rule.from_date is None and rule.to_date is None:
            return True
        first = last = started_at.date()
        ptype = self.types.get(kind)
        if ptype is not None and ptype.interval_days:
            first = window_start(started_at, ptype.interval_days).date()
            last = first + timedelta(days=ptype.interval_days - 1)
        if rule.from_date is not None and last < rule.from_date:
            return False
        return rule.to_date is None or first <= rule.to_date

    def pause_rule_for(self, kind: str, scope_target: str | None, started_at: datetime,
                       check: Callable[[PauseRule], bool] | None = None) -> PauseRule | None:
        """
        The first stat pause a period of that kind, scope and start is paused by. A pause with a condition only
        counts when `check` says its condition is true for the event at hand (without one: never).
        """
        for rule in self.pause_rules:
            if rule.condition is not None and (check is None or not check(rule)):
                continue
            if self.pause_matches(rule, kind, scope_target, started_at):
                return rule
        return None

    def scope_pause(self, kind: str, scope: Entity | None) -> PauseRule | None:
        """
        The pause a pack ships (or a server's config): `PauseStatsWhen`, an expression on what a period is about, holds
        every period it is true for - `scope.type == 'map' and scope.infos.category == 'MG'` is every MG map. It reads
        `scope` (the entity: its type, target_name, name and infos) and `kind`, and an empty one holds nothing.
        `PauseStatsName` is what it is called. One that fails holds nothing and is logged once.
        """
        expression = self.server.config.get("PauseStatsWhen", "")
        if scope is None or not isinstance(expression, str) or not expression.strip():
            return None
        key = (expression, scope.id, scope.infos_version)
        seen, holds = self._scope_pause_seen.get(kind, (None, False))
        if seen != key:                                      # asked on every event: worked out when something changed
            context = scope.to_context()
            holds = False
            try:
                holds = Evaluator.evaluate_condition(expression, {"kind": kind, "scope": {
                    name: context.get(name) for name in ("type", "target_name", "name", "infos")}})
            except Exception as e:  # noqa: BLE001 - a broken expression holds nothing, and the stats go on
                if expression not in self._scope_pause_warned:
                    self._scope_pause_warned.add(expression)
                    self.logger.warning("[%s] PauseStatsWhen could not be evaluated on %s '%s': %s",
                                        self.server.short_name, scope.type.code, scope.target_name, e)
            self._scope_pause_seen[kind] = key, holds
        if not holds:
            return None
        name = self.server.config.get("PauseStatsName", "")
        return PauseRule(0, name if isinstance(name, str) and name.strip() else "PauseStatsWhen", kind)

    def _scope_of(self, period: Period) -> Entity | None:
        if period.scope_type is None or period.scope_entity_id is None:
            return None
        entity_type = self.server.entity_manager.get_entity_type(code=period.scope_type)
        return entity_type.get_entity_by_id(period.scope_entity_id) if entity_type is not None else None

    def active_pause(self) -> tuple[PauseRule, Period] | None:
        """
        The stat pause holding this server now and the open period it holds it for, or None. Only a pause without a
        condition holds the server itself (the sessions' seconds): one with a condition is decided event by event.
        """
        for period in self.open.values():
            rule = (self.pause_rule_for(period.kind, period.scope_target, period.started_at)
                    or self.scope_pause(period.kind, self._scope_of(period)))
            if rule is not None:
                return rule, period
        return None

    def mark_interrupted(self, holding: Period) -> None:
        """
        A stat pause holds the server for `holding`: the periods an event opened and that are played under it (the
        map, its round) give no awards when they close, also when the pause ends before they do - half a map says
        nothing about who was the best on it. Not the calendar windows, which are more than what is paused, nor a
        period wider than `holding`: an event of three maps keeps its awards when one of them is paused.
        """
        held = self.types.get(holding.kind)
        for period in self.open.values():
            ptype = self.types.get(period.kind)
            if ptype is not None and ptype.interval_days:
                continue
            if (period is not holding and held is not None and ptype is not None and held.level is not None
                    and ptype.level is not None and ptype.level > held.level):
                continue
            period.interrupted = True

    def holds_event(self, event_name: str, participants: dict[str, Entity], occurred_at: datetime,
                    check: Callable[[PauseRule], bool] | None = None) -> PauseRule | None:
        """
        The stat pause an event is played under: one holding a period that is open, or one that holds the period
        this very event opens - the map_start of the paused map counts no more than its kills. `check` decides the
        pauses with a condition (true: it holds this event).
        """
        held = self.active_pause()
        if held is not None:
            return held[0]
        if check is not None and any(rule.condition is not None for rule in self.pause_rules):
            for period in self.open.values():
                rule = self.pause_rule_for(period.kind, period.scope_target, period.started_at, check)
                if rule is not None:
                    return rule
        for ptype in self.types.values():
            if not ptype.is_active or ptype.open_event != event_name or self.requirement_problem(ptype) is not None:
                continue
            scope = participants.get(ptype.scope_role) if ptype.scope_role else None
            started = window_start(occurred_at, ptype.interval_days) if ptype.interval_days else occurred_at
            rule = (self.pause_rule_for(ptype.kind, scope.target_name if scope is not None else None, started, check)
                    or self.scope_pause(ptype.kind, scope))
            if rule is not None:
                return rule
        return None

    def _sync_hold(self) -> None:
        sync = getattr(self.server, "sync_stats_hold", None)
        if sync is not None:
            try:
                sync()
            except Exception:
                self.logger.exception("[%s] could not follow the stat pauses", self.server.short_name)

    # ----------------------------------------------------------------------------------------------
    # Stacking (requires_kind, #255)
    # ----------------------------------------------------------------------------------------------
    def requirement_problem(self, ptype: PeriodType) -> str | None:
        """
        Why a type stacked on another kind cannot open right now, or None when it can.

        A string rather than a bool because all three answers are worth logging and worth showing in the panel:
        the kind does not exist on this server (a pack half-applied, a type somebody deleted), the kind exists
        and nothing of it is open (the normal "not during an event" state), or there is no requirement at all.
        """
        required = ptype.requires_kind
        if not required:
            return None
        if required == ptype.kind:
            return f"'{ptype.kind}' requires itself"
        if required not in self.types:
            return f"requires the '{required}' period, which this server does not have"
        if required not in self.open:
            return f"no '{required}' period is open"
        return None

    def stacked_on(self, kind: str) -> list[PeriodType]:
        """The active types that only run while `kind` does, narrowest first (the order they close in)."""
        stacked = [ptype for ptype in self.types.values()
                   if ptype.is_active and ptype.requires_kind == kind and ptype.kind != kind]
        return list(reversed(widest_first(stacked)))

    async def close_stacked_on(self, kind: str, ended_at: datetime, _seen: set[str] | None = None) -> None:
        """
        Close the open periods of every type stacked on `kind`, narrowest first, before `kind` itself closes.

        Their close event is not coming: what wanted them to be counted is over, and a round period left open
        would run until the next `round_start`, days later, counting the week in between as one round. The same
        instant is used for all of them, so an event's last round ends when the event does.

        `_seen` guards a chain (a type stacked on a type stacked on another) against a cycle somebody wrote
        straight into the database; the API refuses one.
        """
        seen = _seen if _seen is not None else set()
        if kind in seen:
            return
        seen.add(kind)
        for ptype in self.stacked_on(kind):
            if ptype.kind not in self.open:
                continue
            self.logger.info("[%s] the '%s' period is over: closing the '%s' period stacked on it",
                             self.server.short_name, kind, ptype.kind)
            await self.close_period(ptype.kind, ended_at, _seen=seen)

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
        """(award key, entity id, rank, value) of every award. None for a period a pause cut: half a map has no best player."""
        out: list[tuple[str, int, int, float]] = []
        if period.paused or period.interrupted:
            return out
        for d in self.applicable_awards(period):
            candidates = []
            skipped, problem = 0, ""
            for entity_id, (type_code, target_name) in period.meta.items():
                if type_code != d.entity_type_code:
                    continue
                keys = {key: (entity_id, stat_id) for key, stat_id in d.stat_ids.items()}
                if not any(k in period.counters for k in keys.values()):
                    continue                                      # changed none of the stats this award reads
                try:
                    matched, value = evaluate_award(d, {key: period.counters.get(k, 0.0) for key, k in keys.items()})
                    if not matched:
                        continue                                  # no branch of the if/elif list applies to it
                    value = float(value)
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

    async def close_period(self, kind: str, ended_at: datetime, replaced: bool = False,
                           _seen: set[str] | None = None) -> Period | None:
        """
        Stop counting into the open period of `kind` and write its end and awards (retried by tick() if the write fails).

        The periods STACKED on this kind (`requires_kind`, #255) close first, narrowest first, at the same
        instant: an event's last round ends with the event, not at the next `round_start`.
        """
        if kind not in self.open:
            return None
        self.count_active()
        await self.close_stacked_on(kind, ended_at, _seen)
        period = self.open.pop(kind, None)
        if period is None:
            return None                       # a stacked close took it (a cycle written by hand)
        try:
            await self._write_close(period, ended_at, replaced)
        finally:
            self._sync_hold()                 # a stat pause on it ends with it
        return period

    def _close_rows(self, period: Period, ended_at: datetime, replaced: bool) -> tuple[dict, list[tuple], list[tuple], list[tuple], list[tuple]]:
        """(data, stats, infos, players, awards), the arguments of Repository.close_period after the period id and end time."""
        awards = self.compute_awards(period)
        # Only what no flush has written yet. Every other row is in the table already with the same value: a flush
        # takes the dirty keys and puts them back if its write fails, and the close holds the flush lock. Rewriting
        # them all made a week's close re-upsert players x tracked stats rows while that server's flushes waited.
        stats = [self._stat_row(period, key) for key in period.dirty if key in period.counters or key in period.values]
        infos = [(period.id, *key, *period.infos[key]) for key in period.dirty_infos if key in period.infos]
        players = [(period.id, player_id, period.active.get(player_id)) for player_id in period.dirty_players
                   if player_id in period.players]
        data = {"duration_seconds": max(0, int((ended_at - period.started_at).total_seconds())),
                "participants": len(period.meta), "players": len(period.players), "scope": period.scope_target,
                "replaced": replaced, "offline": period.offline}
        active = self.active_seconds(period)
        if active is not None:
            data["active_seconds"] = active
        if period.paused:
            data["paused"] = True                 # only when it was: the rows of every other period stay as they were
        if period.uncounted is not None:
            data["uncounted"] = True              # MinPlayers was never reached: no "times played" for its players
        return data, stats, infos, players, awards

    def breakdown_type_id(self, period: Period) -> int | None:
        """
        The player type's id when closing this period adds it to its scope entity's breakdown, None otherwise: the
        scope type names this period's kind in `{"breakdown": {"period": ...}}` (EntityType.breakdown_period).
        Read at the close, not at the open, so a breakdown turned on in the panel counts the map being played.
        """
        if period.scope_entity_id is None or period.scope_type is None:
            return None
        em = self.server.entity_manager
        scope_type = em.get_entity_type(code=period.scope_type)
        if scope_type is None or scope_type.breakdown_period != period.kind:
            return None
        return em.player_entity_type.id

    async def _write_close(self, period: Period, ended_at: datetime, replaced: bool) -> bool:
        self._writing[period.id] = period          # it still holds its entities while it waits for the lock
        try:
            async with self.server._flush_lock:        # no older flush may overwrite the final counters
                rows = self._close_rows(period, ended_at, replaced)
                try:
                    await asyncio.to_thread(self.repository.close_period, period.id, ended_at, *rows,
                                            self.breakdown_type_id(period))
                except Exception:
                    # its counters stay dirty, so the normal flush still saves them until the close works
                    self.logger.exception("[%s] could not close period #%d (%s), retrying on the next tick",
                                          self.server.short_name, period.id, period.kind)
                    self._closing.append((period, ended_at, replaced))
                    return False
                period.dirty.clear()                   # the close wrote the last unflushed counters, values and players
                period.dirty_infos.clear()
                period.dirty_players.clear()
        finally:
            self._writing.pop(period.id, None)
        await self._announce_close(period, ended_at, rows[0], rows[4])     # outside the lock: the events change stats
        return True

    # ----------------------------------------------------------------------------------------------
    # Events (period_start, period_end, award_given)
    # ----------------------------------------------------------------------------------------------
    def period_fields(self, period: Period, ended_at: datetime | None = None) -> dict[str, Any]:
        """The `period_*` fields of the period events (event/builtin.py)."""
        ptype = self.types.get(period.kind)
        fields = {
            "period_id": period.id, "period_kind": period.kind,
            "period_name": ptype.display_name if ptype else period.kind,
            "period_level": ptype.level if ptype and ptype.level is not None else 0,
            "period_parent_id": period.parent_id or 0, "period_parent_kind": period.parent_kind or "",
            "period_scope": period.scope_target or "", "period_scope_type": period.scope_type or "",
            "period_started_at": unix(period.started_at),
        }
        if ended_at is not None:
            fields["period_ended_at"] = unix(ended_at)
            # From the two rounded timestamps, so ended_at - started_at == duration: truncating the timedelta
            # instead was one second short whenever the period spanned a second boundary (flaky test, CI 3.13).
            fields["period_duration"] = max(0, fields["period_ended_at"] - fields["period_started_at"])
        return fields

    async def _announce_close(self, period: Period, ended_at: datetime, data: dict[str, Any],
                              awards: list[tuple[str, int, int, float]]) -> None:
        events = self.server.event_manager
        fields = self.period_fields(period, ended_at)
        await events.fire_builtin("period_end", {
            **fields, "period_participants": data["participants"], "period_players": data["players"],
            "period_awards": len(awards), "period_replaced": data["replaced"], "period_offline": data["offline"],
            "period_active_seconds": data.get("active_seconds", 0),
        }, ended_at)
        definitions = {d.award_key: d for d in self.applicable_awards(period)}
        for award_key, entity_id, rank, value in awards:
            definition = definitions.get(award_key)
            type_code, target_name = period.meta.get(entity_id, ("", ""))
            await events.fire_builtin("award_given", {
                **fields, "player": target_name if type_code == PLAYER_ENTITY_TYPE else None,
                "award_key": award_key, "award_name": definition.display_name if definition else award_key,
                "award_entity_type": type_code, "award_target": target_name, "award_rank": rank, "award_value": value,
            }, ended_at)
        if awards:
            self._post_to_webhooks(period, ended_at, fields, data, awards, definitions,
                                   await self._hidden_winners(period, awards))

    # ----------------------------------------------------------------------------------------------
    # Webhooks (a closed period's awards in a community's Discord)
    # ----------------------------------------------------------------------------------------------
    def _entity_name(self, type_code: str | None, target_name: str | None) -> str:
        """What to call an entity in a message: its display name when it is cached (a player's last name), else its key."""
        entity_type = self.server.entity_manager.get_entity_type(code=type_code) if type_code else None
        entity = entity_type.get_entity_by_targetname(target_name) if entity_type and target_name else None
        return entity.display_name if entity is not None else str(target_name or "")

    async def _hidden_winners(self, period: Period, awards: list[tuple[str, int, int, float]]) -> set[int]:
        """
        The winners an announcement does not name: the players who hid their rank or their profile. Every player when
        the database cannot say: a message in a channel stays there.
        """
        players = {entity_id for _key, entity_id, _rank, _value in awards
                   if period.meta.get(entity_id, ("", ""))[0] == PLAYER_ENTITY_TYPE}
        try:
            return await asyncio.to_thread(self.repository.hidden_players, players) if players else set()
        except Exception:
            self.logger.warning("[%s] could not read who hid their profile: period #%d is announced without names",
                                self.server.short_name, period.id, exc_info=True)
            return players

    def webhook_announcement(self, period: Period, ended_at: datetime, fields: dict[str, Any], data: dict[str, Any],
                             awards: list[tuple[str, int, int, float]], definitions: dict[str, AwardDef],
                             hidden: set[int]) -> dict[str, Any]:
        """
        The closed period as utils/webhooks.py words it. Built here, at the close, because the names are: a player
        who has left by the time a slow webhook answers is still called by the name they won under. The `hidden`
        winners keep their placing and have no name and no SteamID.
        """
        server = self.server
        return {
            "server": {"id": server.id, "name": server.name, "short_name": server.short_name},
            "period": {
                "id": period.id, "kind": period.kind, "name": fields["period_name"], "level": fields["period_level"],
                "scope": period.scope_target, "scope_type": period.scope_type,
                "scope_name": self._entity_name(period.scope_type, period.scope_target) if period.scope_target else None,
                "started_at": period.started_at, "ended_at": ended_at, "duration": fields["period_duration"],
                "players": data["players"], "offline": data["offline"],
            },
            "awards": [
                {"award_key": award_key,
                 "award_name": definitions[award_key].display_name if award_key in definitions else award_key,
                 "rank": rank, "entity_type": period.meta.get(entity_id, ("", ""))[0],
                 "target_name": None if entity_id in hidden else period.meta.get(entity_id, ("", ""))[1],
                 "winner": (HIDDEN_PLAYER_NAME if entity_id in hidden
                            else self._entity_name(*period.meta.get(entity_id, ("", "")))), "value": value}
                for award_key, entity_id, rank, value in awards
            ],
        }

    def _post_to_webhooks(self, period: Period, ended_at: datetime, fields: dict[str, Any], data: dict[str, Any],
                          awards: list[tuple[str, int, int, float]], definitions: dict[str, AwardDef],
                          hidden: set[int]) -> None:
        """Started and forgotten: the post is a courtesy to a Discord channel, the close is already written."""
        try:
            announcement = self.webhook_announcement(period, ended_at, fields, data, awards, definitions, hidden)
        except Exception:                          # a message that cannot be worded is not worth a failed close
            self.logger.warning("[%s] could not word the webhook announcement of period #%d", self.server.short_name,
                                period.id, exc_info=True)
            return
        task = asyncio.create_task(self._deliver(period, awards, announcement),
                                   name=f"webhooks-{self.server.short_name}-{period.id}")
        self._webhook_tasks.add(task)
        task.add_done_callback(self._webhook_tasks.discard)

    async def _deliver(self, period: Period, awards: list[tuple[str, int, int, float]],
                       announcement: dict[str, Any]) -> None:
        await self._name_uncached_winners(period, awards, announcement)
        await webhooks.deliver(self.repository, self.server.id, period.kind, announcement, self.server.short_name,
                               self.logger)

    async def _name_uncached_winners(self, period: Period, awards: list[tuple[str, int, int, float]],
                                     announcement: dict[str, Any]) -> None:
        """
        A winner who left long before the close is not in memory, so the announcement has their key for a name (a
        SteamID64): the stored name instead.
        """
        ids = {period.meta[entity_id]: entity_id for _key, entity_id, _rank, _value in awards if entity_id in period.meta}
        unnamed = [(award, ids[award["entity_type"], award["target_name"]]) for award in announcement["awards"]
                   if award["winner"] == award["target_name"] and (award["entity_type"], award["target_name"]) in ids]
        if not unnamed:
            return
        try:
            names = await asyncio.to_thread(self.repository.entity_names, {entity_id for _award, entity_id in unnamed})
        except Exception as error:
            self.logger.warning("[%s] could not read the winners' names of period #%d: %s", self.server.short_name,
                                period.id, error)
            return
        for award, entity_id in unnamed:
            award["winner"] = names.get(entity_id) or award["winner"]

    async def wait_for_webhooks(self, timeout: float | None = None) -> None:
        """Every announcement being posted, posted. A shutdown gives them `timeout` seconds and drops the others."""
        if not self._webhook_tasks:
            return
        _posted, late = await asyncio.wait(list(self._webhook_tasks), timeout=timeout)
        if late:
            self.logger.warning("[%s] %d webhook announcement(s) not finished after %s s, dropped",
                                self.server.short_name, len(late), timeout)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)

    async def retry_closes(self) -> None:
        for _ in range(len(self._closing)):                          # one at a time: the others stay in _held_periods()
            if self._closing:
                await self._write_close(*self._closing.pop(0))       # queued again if it fails again

    async def close_offline_periods(self, now: datetime) -> list[Period]:
        """
        The server went offline: close every period an EVENT opened (map, round, event... any type without
        interval_days), ended when it went offline. Its close event will never come - the game server that would send
        it is gone - and a period left open would run until the next map, hours or days later, its duration and
        awards counting the downtime. The calendar windows stay open: a day ends at midnight whether anybody plays.

        "Offline" is server.offline_since, set when its connection ends for good and cleared by a new handshake, once
        PulseStats.OfflineGraceSeconds have passed. The grace is what keeps a map period through a network drop or a
        daemon restart: the plugin reconnects within seconds and the map is still the same one. A daemon that stops
        does not set offline_since at all (ServerManager.disconnect): its periods are resumed by the next start.

        Narrowest first, so a map's period_end comes before the end of the event it is part of.
        """
        since = self.server.offline_since
        if since is None or self.server.is_online:
            return []
        grace = float(self.server.pulsestats_handler.config.get("PulseStats.OfflineGraceSeconds", 120) or 0)
        if (now - since).total_seconds() < grace:
            return []
        self._under_pause.clear()               # nor is what was played during a ranking pause still played
        self._pause_restored.clear()
        order = {ptype.kind: rank for rank, ptype in enumerate(reversed(widest_first(self.types.values())))}
        kinds = [kind for kind in self.open if not getattr(self.types.get(kind), "interval_days", None)]
        closed = []
        for kind in sorted(kinds, key=lambda k: order.get(k, -1)):     # a type deleted meanwhile is an event period too
            period = self.open.get(kind)
            if period is None:
                continue        # already closed by the one it is stacked on (#255), earlier in this loop
            period.offline = True
            self.logger.info("[%s] the server is offline: closing the '%s' period #%d", self.server.short_name, kind, period.id)
            closed.append(await self.close_period(kind, max(since, period.started_at)))
        closed = [period for period in closed if period is not None]
        return closed

    async def close_event_periods(self, ended_at: datetime, restored: bool = False) -> list[Period]:
        """
        The ranking was paused (#753): close every period an EVENT opened (map, round...), ended at `ended_at`,
        narrowest first, the way close_offline_periods does. What they counted until then is kept, but they give no
        awards (compute_awards): the map was not played to its end. What is played during the pause is no period's.
        The calendar windows stay open (tick). What is still being played when the ranking resumes opens again then
        (reopen_event_periods). `restored`: the pause is not news, the plugin says on a new connection that it is on. A
        daemon that started during it has no open period to learn from what is being played.
        """
        order = {ptype.kind: rank for rank, ptype in enumerate(reversed(widest_first(self.types.values())))}
        kinds = [kind for kind in self.open if not getattr(self.types.get(kind), "interval_days", None)]
        self._under_pause = {kind: self._scope_of(self.open[kind]) for kind in kinds}
        self._pause_restored = {ptype.kind for ptype in self.types.values() if restored and ptype.open_event
                                and ptype.scope_role and ptype.kind not in self.open}
        closed = []
        for kind in sorted(kinds, key=lambda k: order.get(k, -1)):
            period = self.open.get(kind)
            if period is None:
                continue        # already closed by the one it is stacked on (#255), earlier in this loop
            period.paused = True
            self.logger.info("[%s] the ranking is paused: closing the '%s' period #%d", self.server.short_name, kind,
                             period.id)
            try:
                closed.append(await self.close_period(kind, max(ended_at, period.started_at)))
            except Exception:       # as handle_event: one period that cannot close does not keep the others open
                self.logger.exception("[%s] the ranking pause could not close the '%s' period", self.server.short_name,
                                      kind)
        return [period for period in closed if period is not None]

    def note_paused_event(self, event_name: str, participants: dict[str, Entity]) -> None:
        """An event of the ranking pause opens and closes no period: remember what it starts and ends (handle_event)."""
        self._pause_restored -= {ptype.kind for ptype in self.types.values()
                                 if event_name in (ptype.open_event, ptype.close_event)}
        active = [ptype for ptype in self.types.values() if ptype.is_active]
        for ptype in active:
            if ptype.close_event == event_name:
                self._under_pause.pop(ptype.kind, None)
        for ptype in widest_first(active):
            if ptype.open_event == event_name and (not ptype.requires_kind or ptype.requires_kind in self._under_pause):
                self._under_pause[ptype.kind] = participants.get(ptype.scope_role) if ptype.scope_role else None

    async def _current_scope(self, kind: str) -> Entity | None:
        """What a period of that kind is about now, from the server's `current_map` info. None: not a kind of map."""
        server, ptype = self.server.entity, self.types.get(kind)
        info = server.type.infos.get("current_map") if server is not None else None
        entity_type = info.value_entity_type if info is not None else None
        if ptype is None or entity_type is None or entity_type.code != self._scope_type(ptype):
            return None
        name = server.get_info_value("current_map")
        return await self.server.entity_manager.get_or_create_entity(entity_type, str(name)) if name else None

    async def reopen_event_periods(self, started_at: datetime) -> list[Period]:
        """
        The ranking resumed (#753): the map and the round being played had their open event during the pause, or before
        it, so no other one is coming for them. Open a period for each, from `started_at` on, widest first. They give no
        awards, as any map a pause cut (compute_awards).
        """
        playing, self._under_pause = self._under_pause, {}
        restored, self._pause_restored = self._pause_restored, set()
        for kind in restored:
            scope = await self._current_scope(kind)
            if scope is not None:
                playing[kind] = scope
        opened = []
        for ptype in widest_first(self.types.values()):
            if (ptype.kind not in playing or ptype.kind in self.open or not ptype.is_active or ptype.interval_days
                    or self.requirement_problem(ptype) is not None):
                continue
            try:
                period = await self.open_period(ptype, started_at, playing[ptype.kind])
            except Exception:       # as handle_event: the next open event starts one
                self.logger.exception("[%s] the '%s' period could not open again after the ranking pause",
                                      self.server.short_name, ptype.kind)
                continue
            period.interrupted = True
            opened.append(period)
        return opened

    async def tick(self, now: datetime | None = None, even_paused: bool = False) -> None:
        """
        Fixed-window periods (interval_days): close the finished window and open the current one. The periods of a
        server that went offline are closed first (close_offline_periods).

        Not while the ranking is paused (#753): a window that ends during the pause closes when it is over, at
        the end of its window and with the awards of what was counted before the pause - given at midnight, they
        would be points won in the middle of the event. `even_paused`: the plugin has resumed already, the daemon
        has not got to it yet (Server.catch_up_resume).
        """
        now = now or utcnow()
        self._sync_hold()                     # PauseStatsWhen, or what it reads, may have changed since
        await self.retry_closes()
        await self.close_offline_periods(now)
        if self.server.ranking_paused and not even_paused:
            return
        for ptype in widest_first(self.types.values()):          # the week opens before the day that nests in it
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
            # a fixed window stacked on another kind (#255): the window that ended still closes - its counters
            # are real - and the next one waits for the kind it needs instead of reopening itself at midnight.
            if self.requirement_problem(ptype) is not None:
                continue
            await self.open_period(ptype, start)
