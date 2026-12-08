"""
server/ConfigGroups.py

one per SERVER: server.config_groups

A **config group** is a named set of config values that is only in force some of the time: a Christmas event
that doubles the points from 20 December to 2 January every year, a weekend happy hour on Friday and Saturday
nights, a one-off tournament next Saturday. Without it an operator had to remember to change the values by hand
on the day and to change them back afterwards - and the "afterwards" was the part that got forgotten.

A group is rows of `pulsestats_config_groups` (the panel's Configuration page, *Groups* tab):

  * `config_values`  {"SkillMode": 2, "css_zescape.human_damage_points": 2}: the values it sets while it is on.
    Any key a server's own config can hold, including a setting the daemon reads itself (`MinPlayers`) and a
    key nothing else has (`XmasMessage`), which a pack's rules or notifications can then read as `config.*`.
  * `mode`           `schedule` (on while its schedule says so), `on` (on until somebody turns it off) or
    `off` (kept, never on).
  * the schedule, every part optional and every part that IS given has to hold (all UTC, like the periods):
      - `starts_at` / `ends_at`  a window. With `yearly` only the month, day and time count, so the same row is
        on every year, and a window that crosses the new year (20 Dec -> 2 Jan) works.
      - `weekdays`  [4, 5]: only on those days (Monday = 0).
      - `daily_from` / `daily_until`  "20:00" / "02:00": only between those times of the day. A range that
        crosses midnight belongs to the day it STARTED on, so "Friday 20:00-02:00" is on at 01:00 on Saturday.
  * `priority`       when two groups that are on set the same key, the higher priority wins (then the name).

**Where it sits.** An active group is the strongest layer of a server's config, above the server's own
overrides: a Christmas group that doubles the points has to double them on a server whose owner already tuned
them, or it would do nothing exactly where somebody cares. It is never written into the overrides, so when it
ends the server is back to what it was, without anybody restoring anything.

`refresh()` works out which groups are on now and hands their values to `ServerConfig.set_group_layer`.
`PulseStatsHandler._config_group_loop` reads the table and calls it every `CONFIG_GROUP_CHECK_SECONDS`, the panel
after every write, and the daemon at startup, so a group is on within half a minute of its start, and so is a row
written in SQL. A change is logged, and the
plugin hears about it when it changed whether stats are counted (`MinPlayers`...), like any config edit.
`server.config_groups` in an expression is the list of the groups that are on: `"christmas" in
server.config_groups`.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from pulsestats.utils.common import json_loads_maybe, utcnow

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.server.Server import Server

CONFIG_GROUP_CHECK_SECONDS = 30
MODES = ("schedule", "on", "off")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(text: Any) -> int | None:
    """"20:30" -> minutes since midnight (1230); None for None. A malformed time raises ValueError."""
    if text is None or text == "":
        return None
    match = _HHMM.match(str(text))
    if match is None:
        raise ValueError(f"{text!r} is not a time of day (HH:MM, 00:00-23:59)")
    return int(match.group(1)) * 60 + int(match.group(2))


def _year_key(moment: datetime) -> tuple[int, int, int, int, int]:
    return moment.month, moment.day, moment.hour, moment.minute, moment.second


def _as_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
    return _as_datetime(datetime.fromisoformat(str(value).replace("Z", "+00:00")))


def has_schedule(group: Mapping[str, Any]) -> bool:
    """Whether a `schedule` group says anything about WHEN: one with no condition at all would just be `on`."""
    return any(group.get(key) not in (None, "", []) for key in
               ("starts_at", "ends_at", "weekdays", "daily_from", "daily_until"))


def check_group(group: Mapping[str, Any]) -> None:
    """
    What a row must be, for the panel's POST/PATCH and for a row somebody wrote by hand (which is skipped, with
    a warning, rather than guessed at). Raises ValueError with the reason.
    """
    mode = group.get("mode") or "schedule"
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    starts_at, ends_at = _as_datetime(group.get("starts_at")), _as_datetime(group.get("ends_at"))
    if group.get("yearly"):
        if starts_at is None or ends_at is None:
            raise ValueError("a yearly group needs both starts_at and ends_at (only their month, day and time count)")
        if _year_key(starts_at) == _year_key(ends_at):
            raise ValueError("a yearly window cannot start and end at the same moment of the year")
    elif starts_at is not None and ends_at is not None and ends_at <= starts_at:
        raise ValueError("ends_at must be after starts_at")
    weekdays = group.get("weekdays")
    if weekdays is not None:
        if not isinstance(weekdays, list) or not weekdays or \
                any(not isinstance(day, int) or isinstance(day, bool) or not 0 <= day <= 6 for day in weekdays):
            raise ValueError("weekdays is a non-empty list of days, Monday = 0 to Sunday = 6")
    daily_from, daily_until = parse_hhmm(group.get("daily_from")), parse_hhmm(group.get("daily_until"))
    if (daily_from is None) != (daily_until is None):
        raise ValueError("daily_from and daily_until go together: give both or neither")
    if daily_from is not None and daily_from == daily_until:
        raise ValueError("daily_from and daily_until cannot be the same time")
    if mode == "schedule" and not has_schedule(group):
        raise ValueError("a 'schedule' group needs a window, weekdays or daily times (or use mode 'on')")


def is_on(group: Mapping[str, Any], now: datetime | None = None) -> bool:
    """Whether `group` is in force at `now` (naive UTC). See the module docstring for what each field means."""
    mode = group.get("mode") or "schedule"
    if mode != "schedule":
        return mode == "on"
    now = now or utcnow()
    starts_at, ends_at = _as_datetime(group.get("starts_at")), _as_datetime(group.get("ends_at"))
    if group.get("yearly"):
        if starts_at is None or ends_at is None:
            return False
        start, end, key = _year_key(starts_at), _year_key(ends_at), _year_key(now)
        inside = start <= key < end if start < end else (key >= start or key < end)
        if not inside:
            return False
    else:
        if starts_at is not None and now < starts_at:
            return False
        if ends_at is not None and now >= ends_at:
            return False

    day = now
    daily_from, daily_until = parse_hhmm(group.get("daily_from")), parse_hhmm(group.get("daily_until"))
    if daily_from is not None and daily_until is not None:
        minute = now.hour * 60 + now.minute
        if daily_from < daily_until:
            if not daily_from <= minute < daily_until:
                return False
        elif minute >= daily_from:
            pass                                   # the evening part of a range that crosses midnight
        elif minute < daily_until:
            day = now - timedelta(days=1)          # the small hours belong to the day the range started on
        else:
            return False
    weekdays = group.get("weekdays")
    if weekdays and day.weekday() not in weekdays:
        return False
    return True


def layer(groups: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    """
    The values of `groups` (the ones that are on) as one layer: key -> value, and key -> the group it came from.
    Lower priority first, so the higher one is applied last and wins; the same priority goes by name.
    """
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for group in sorted(groups, key=lambda g: (int(g.get("priority") or 0), str(g.get("name")))):
        for key, value in (group.get("config_values") or {}).items():
            values[key] = value
            sources[key] = group["name"]
    return values, sources


class ConfigGroupManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        self.groups: list[dict[str, Any]] = []
        self.active: list[str] = []               # names of the groups that are on, as of the last refresh()
        self._ignored: dict[Any, str] = {}        # group id -> why it is skipped, logged once and not every check
        self._loading = asyncio.Lock()            # one read at a time: a slow one must not undo what the panel changed

    def names(self) -> list[str]:
        """The groups that are on now, for `server.config_groups` in an expression."""
        return list(self.active)

    async def load(self) -> None:
        """Read this server's groups from the database; a row that is not valid is skipped with a warning."""
        loader = getattr(self.repository, "load_config_groups", None)
        async with self._loading:                 # nothing below awaits: the rows are adopted in the order they are read
            rows = await asyncio.to_thread(loader, self.server.id) if loader is not None else []
        groups = []
        ignored: dict[Any, str] = {}
        for row in rows:
            row = dict(row)
            row["config_values"] = json_loads_maybe(row.get("config_values")) or {}
            row["weekdays"] = json_loads_maybe(row.get("weekdays"))
            try:
                check_group(row)
                if not isinstance(row["config_values"], dict):
                    raise ValueError("config_values must be an object of config keys")
            except ValueError as error:
                ignored[row.get("id")] = str(error)
                if self._ignored.get(row.get("id")) != str(error):
                    self.logger.warning("[%s] config group '%s' is ignored: %s", self.server.short_name,
                                        row.get("name"), error)
                continue
            groups.append(row)
        self.groups, self._ignored = groups, ignored

    async def reload(self, now: datetime | None = None) -> bool:
        """load() then refresh(): after the panel changed a group."""
        await self.load()
        return await self.refresh(now)

    async def check(self, now: datetime | None = None) -> bool:
        """The periodic reload(): a group already loaded still comes on and goes off while the database is away."""
        try:
            await self.load()
        except Exception as error:
            self.logger.warning("[%s] could not read the config groups, the ones already loaded are kept: %s",
                                self.server.short_name, error)
        return await self.refresh(now)

    async def refresh(self, now: datetime | None = None) -> bool:
        """
        Put the values of the groups that are on now into the server's config. True when that changed anything
        (a group came on or went off, or the values of one that is on were edited).
        """
        now = now or utcnow()
        on = [group for group in self.groups if is_on(group, now)]
        values, sources = layer(on)
        names = sorted(group["name"] for group in on)
        config = self.server.config
        if names == self.active and values == config.group_values():
            return False
        for name in sorted(set(names) - set(self.active)):
            self.logger.info("[%s] config group '%s' is on", self.server.short_name, name)
        for name in sorted(set(self.active) - set(names)):
            self.logger.info("[%s] config group '%s' is off", self.server.short_name, name)
        self.active = names
        config.set_group_layer(values, sources)
        notify = getattr(self.server, "notify_counting", None)
        if notify is not None:
            try:
                await notify()                    # MinPlayers in a group decides what the plugin sends (#254)
            except Exception:
                self.logger.exception("[%s] could not tell the plugin about the config groups", self.server.short_name)
        return True
