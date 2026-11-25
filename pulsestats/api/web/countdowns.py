"""
api/web/countdowns.py

What a countdown is counting down TO (issue #232).

Nothing in the daemon fires when a countdown reaches zero, and nothing stores the moment it is waiting for: a
countdown is a READING of something that already has a deadline, resolved every time it is asked for. A stored
deadline would be a copy of somebody else's state - the schedule's `last_run_at`, the open period's
`started_at` - and it would be wrong the moment that schedule ran.

The three sources are the three things that have a deadline:

  * schedule: `last_run_at + interval_hours` of a `pulsestats_schedules` row. A schedule that never ran is due
    at the next check, so it reads as due now rather than as "unknown".
  * period:   the end of the open period of a kind. A kind with `interval_days` ends with the clock, so its end
    is computable (the same window arithmetic PeriodManager uses to roll one over); a kind that ends on a game
    event - a map, a round - has no predictable end, so a countdown on one counts UP from its start instead of
    inventing a number.
  * manual:   a date somebody typed. `repeat_hours` rolls it forward in whole steps until it is in the future,
    which is what "every Friday at 20:00" is: an event that keeps coming back rather than one that expires.

The state is the difference between the four things a reader needs to be told apart:

  counting - there is a future moment, show a clock.
  due      - the moment has passed and the thing still happens (a schedule waiting for the next check, a period
             whose window is over but whose rollover has not run yet).
  ended    - a one-off date that has passed. It stays on the page until an operator takes it down.
  open     - no deadline to show, but it started: count up from `started_at`.
  unknown  - there is nothing to read. The schedule was deleted, the kind has no open period, or the row names a
             source it has no target for. Saying so beats drawing a clock at zero.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

from pulsestats.period.PeriodManager import window_start
from pulsestats.utils.common import utcnow

# What a `source` needs to point at. The API validates a body against this, and a row that lost its target
# (a deleted schedule, a kind a pack no longer declares) resolves to "unknown" rather than raising.
SOURCES = ("manual", "schedule", "period")

STATE_COUNTING = "counting"
STATE_DUE = "due"
STATE_ENDED = "ended"
STATE_OPEN = "open"
STATE_UNKNOWN = "unknown"


def _rolled_forward(moment: datetime, repeat_hours: int | None, now: datetime) -> datetime:
    """
    `moment`, stepped forward by whole `repeat_hours` until it is in the future.

    Whole steps and not "now + repeat_hours": a weekly event at 20:00 that nobody touched for a month is still
    at 20:00, and the arithmetic has to say so. Computed rather than looped, so a date from 1970 costs the same
    as yesterday's.
    """
    if not repeat_hours or repeat_hours <= 0 or moment > now:
        return moment
    step = timedelta(hours=repeat_hours)
    missed = (now - moment) // step + 1
    return moment + missed * step


def _from_schedule(schedule: Mapping[str, Any] | None) -> tuple[datetime | None, datetime | None]:
    """A schedule's next run: its last one plus its interval. Never run = due at the next check."""
    if schedule is None or not schedule.get("is_active"):
        return None, None
    last_run_at = schedule.get("last_run_at")
    if last_run_at is None:
        return None, None            # due now; the caller turns a missing deadline with a target into "due"
    return last_run_at + timedelta(hours=int(schedule.get("interval_hours") or 24)), last_run_at


def _from_period(period: Any, interval_days: int | None) -> tuple[datetime | None, datetime | None]:
    """
    The end of an open period. A fixed window ends where PeriodManager will roll it over; anything else ends on
    a game event nobody can time.
    """
    if period is None:
        return None, None
    started_at = getattr(period, "started_at", None)
    if not interval_days or started_at is None:
        return None, started_at
    return window_start(started_at, int(interval_days)) + timedelta(days=int(interval_days)), started_at


def resolve(row: Mapping[str, Any], schedule: Mapping[str, Any] | None = None, period: Any = None,
            interval_days: int | None = None, now: datetime | None = None) -> dict[str, Any]:
    """
    `{"ends_at", "started_at", "seconds_left", "state"}` for one countdown row.

    The caller has already looked up whatever the row's source points at - this is arithmetic and no queries,
    so a page of countdowns is one pass over what the overview already loaded.
    """
    now = now or utcnow()
    source = str(row.get("source") or "manual")
    has_target = True
    if source == "schedule":
        ends_at, started_at = _from_schedule(schedule)
        has_target = schedule is not None and bool(schedule.get("is_active"))
        recurring = True
    elif source == "period":
        ends_at, started_at = _from_period(period, interval_days)
        has_target = period is not None
        recurring = True
    else:
        ends_at = row.get("ends_at")
        started_at = row.get("created_at")
        has_target = ends_at is not None
        repeat_hours = row.get("repeat_hours")
        if ends_at is not None:
            ends_at = _rolled_forward(ends_at, repeat_hours, now)
        recurring = bool(repeat_hours)

    if not has_target:
        state = STATE_UNKNOWN
    elif ends_at is None:
        # a target with no deadline: a period that ends on an event counts up, a schedule with no last run is due
        state = STATE_OPEN if source == "period" else STATE_DUE
    elif ends_at > now:
        state = STATE_COUNTING
    else:
        state = STATE_DUE if recurring else STATE_ENDED

    return {
        "ends_at": ends_at,
        "started_at": started_at,
        "seconds_left": (ends_at - now).total_seconds() if ends_at is not None else None,
        "state": state,
    }
