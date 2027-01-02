"""
api/web/repository.py

ALL SQL of the website lives in this one class, the same way `core/Repository.py` holds all SQL of the daemon.
The split is on purpose: the daemon's repository is the hot path (one flush transaction, in-memory objects), the
panel's queries are paged listings, filters and the panel's own tables (users, roles, sessions, audit). They share
the DatabaseHandler and nothing else.

Every method here is SYNCHRONOUS and blocking, like the daemon's: the routes call them through
`await run_db(...)` (api/web/dependencies.py), which is `asyncio.to_thread` under the hood.

Anything the daemon already holds in memory is NOT read here: games, servers, entity types, stat/info definitions,
who is online and the open periods come from the manager objects (see api/web/serializers.py). This class reads
what memory does not have: history, paged listings and the panel's own tables.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Collection, Iterable, Mapping, Sequence

from pulsestats.core.DatabaseHandler import DatabaseHandler
from pulsestats.core.Repository import VALUE_COLUMNS, RankingRules, holders_stat_totals, stat_filter_clause
from pulsestats.utils.common import json_loads_maybe, search_steam64, utcnow

# Columns of a stat value, by ValueType.column; a caller may only ask to sort by one of these.
# shared with the daemon's own reads (core/Repository.py): a ranking narrowed by a sub-type's stat rule
_VALUE_COLUMNS = VALUE_COLUMNS
_stat_filter_clause = stat_filter_clause

# Columns of pulsestats_web_users a route may write (the password has its own method).
_USER_COLUMNS = {"username", "display_name", "email", "role_id", "steam_id", "is_active"}
# Columns of pulsestats_games / pulsestats_servers a route may write.
_GAME_COLUMNS = {"name", "short_name", "hidden", "image", "thumbnail"}
_SERVER_COLUMNS = {"game_id", "name", "name_from_hostname", "short_name", "ip", "port", "hidden", "disabled", "main_player_stat",
                   "image", "thumbnail"}
_SCHEDULE_COLUMNS = {"name", "entity_type", "action", "target_name", "stat_keys", "older_than_days",
                     "interval_hours", "is_active"}
_COUNTDOWN_COLUMNS = {"name", "title", "description", "source", "schedule_id", "period_kind", "ends_at",
                      "repeat_hours", "entity_type", "target_name", "show_on_overview", "is_active"}
_WEBHOOK_COLUMNS = {"name", "url", "format", "period_kinds", "is_active"}
_STAT_PAUSE_COLUMNS = {"name", "period_kind", "scope_target", "from_date", "to_date", "is_active", "condition_expr"}


_CONFIG_GROUP_COLUMNS = ("name", "description", "config_values", "mode", "starts_at", "ends_at", "yearly", "weekdays",
                         "daily_from", "daily_until", "priority")


def _config_group_data(fields: Mapping[str, Any]) -> dict[str, Any]:
    """A config group's fields as columns: the two JSON ones encoded, the booleans as 0/1."""
    data = _bools_to_int({k: v for k, v in fields.items() if k in _CONFIG_GROUP_COLUMNS})
    if "config_values" in data:
        data["config_values"] = json.dumps(data["config_values"] or {})
    if "weekdays" in data:
        data["weekdays"] = None if data["weekdays"] is None else json.dumps(list(data["weekdays"]))
    return data


def _config_group_row(row: dict[str, Any]) -> dict[str, Any]:
    row["config_values"] = json_loads_maybe(row["config_values"]) or {}
    row["weekdays"] = json_loads_maybe(row["weekdays"])
    return row


def _bools_to_int(fields: Mapping[str, Any]) -> dict[str, Any]:
    """MySQL stores the TINYINT(1) flags as 0/1; JSON gives us True/False."""
    return {key: int(value) if isinstance(value, bool) else value for key, value in fields.items()}


def _placeholders(values: Collection[Any]) -> str:
    return ", ".join(["%s"] * len(values))


# How a page of the stat changes log can be ordered (#500)
STAT_CHANGE_LOG_ORDERS = {
    "newest": "changed_at DESC, id DESC",
    "oldest": "changed_at ASC, id ASC",
    "gained": "delta DESC, changed_at DESC, id DESC",       # the biggest gains first
    "lost": "delta ASC, changed_at DESC, id DESC",          # the biggest losses first
}

# The players listing (list_players) reads its page in the order of the index of its sort column - by last seen,
# first joined, name, activity or a stat - and stops there, where MariaDB read and sorted every player of the server:
# 330-450 ms for 50 rows of a server of 139k players, 800 by activity (18/12/2026). The players' indexes hold every
# server's players, and a server newer or older than the others has all of its own at one end of them: the walk
# reads at most PLAYERS_WALK_SHARE of the server's players' worth of index entries, then the page is read as before.
# An entry costs 2.5-3.4 us to walk, the listing 1-2.4 us per player of the server read as before (MySQL 8.0, MariaDB
# 10.11): a walk that comes back short adds at most ~5 % (players_walk_bound()).
PLAYERS_WALK_SHARE = 0.02
_PLAYER_INDEXES = {"p.last_seen": "idx_players_last_seen", "p.first_joined": "idx_players_first_joined",
                   "p.current_name": "idx_players_name"}
# How long the sizes players_walk_bound() is given are kept: ~15 ms to count, and an estimate is enough
PLAYERS_TABLE_SECONDS = 600.0


def players_walk_bound(wanted: int, index_rows: int, total: int, server_players: int,
                       spanned: bool = False) -> int | None:
    """
    How many entries of its index list_players() may read to find the `wanted` (offset + limit) first players of a
    listing of `total` players, or None when it reads the page as it did. `index_rows` are the entries the index
    holds (every server's players; a stat's values), `server_players` the players of the listing's server.

    At the listing's density the walk meets the page after about `need = wanted * index_rows / total` entries: it is
    tried when that is half of PLAYERS_WALK_SHARE of the server's players or less, and reads at most four times
    `need` (the key of the entry after them is found with an OFFSET: ~0.2 us an entry).

    Not when the filters bound the key itself (`spanned`: a date range by the same date) to a range of about a tenth
    of the server's players or less: the listing's own plan reads that range from the index already (2-5 ms, where
    the walk and its page take 3-7, 25 ms against 36 by activity when its players share one last_seen; 18/12/2026).
    """
    most = int(server_players * PLAYERS_WALK_SHARE)
    if total <= 0 or most <= 0:
        return None
    need = -(-wanted * index_rows // total)
    if 2 * need > most or (spanned and 10 * total * index_rows <= server_players * server_players):
        return None
    return min(most, 4 * need)


# How a page of the award log can be ordered. `newest` is the log as it always read; `value` is "the biggest
# winning scores" - most useful narrowed to one award, where the values are one kind of number.
AWARD_LOG_ORDERS = {
    "newest": "pe.ended_at DESC, a.award_key, a.rank_position, a.id",
    "oldest": "pe.ended_at ASC, a.award_key, a.rank_position, a.id",
    "value": "a.value DESC, pe.ended_at DESC, a.award_key, a.rank_position, a.id",
}
# What an award search can read besides the award and its period, by alias: the winner, the player they are and the
# scope of the period. A search joins the ones its conditions name; the page it finds is given all of them.
_AWARD_JOINS = {
    "e": "JOIN pulsestats_entities e ON e.id = a.entity_id",
    "p": "LEFT JOIN pulsestats_players p ON p.entity_id = a.entity_id",
    "scope": "LEFT JOIN pulsestats_entities scope ON scope.id = pe.scope_entity_id",
}


def _stat_change_condition(server_id: int, ids: list[int], stat_id: int, reason: str | None,
                           since: datetime | None, until: datetime | None, direction: str | None,
                           period_ids: Collection[int] | None) -> tuple[str, list[Any]]:
    """The WHERE of the stat changes log and of its reasons: the same search for both (#500)."""
    condition = f"server_id = %s AND entity_id IN ({_placeholders(ids)}) AND stat_id = %s"
    params: list[Any] = [int(server_id), *ids, int(stat_id)]
    if reason:
        condition += " AND reason = %s"
        params.append(reason)
    if since is not None:
        condition += " AND changed_at >= %s"
        params.append(since)
    if until is not None:
        condition += " AND changed_at < %s"
        params.append(until)
    if period_ids is not None:
        condition += f" AND period_id IN ({_placeholders(period_ids)})"
        params += period_ids
    if direction == "gained":
        condition += " AND delta > 0"
    elif direction == "lost":
        condition += " AND delta < 0"
    elif direction:
        raise ValueError(f"Unknown direction {direction!r}")
    return condition, params


def _entity_ids(entity_id: int | Collection[int]) -> list[int]:
    """One entity id, or a group's members' (#385), as the list an `IN (...)` reads."""
    if isinstance(entity_id, int):
        return [entity_id]
    return [int(one) for one in entity_id]


# How a text search reads what was typed (#216): `contains` is the text as typed, anywhere in the value (a phrase,
# in order); `words` is every word of it, anywhere and in any order; `exact` is the whole value and nothing else.
TEXT_MATCHES = ("contains", "words", "exact")
# A `words` search is one LIKE per word on the same row: past this many it is a sentence, not a set of words.
TEXT_MAX_WORDS = 8
# The escape character of a text search's LIKE. Not the backslash, MySQL's default: whether a backslash in the
# statement is an escape at all depends on the server's sql_mode (NO_BACKSLASH_ESCAPES), and "!" means the same
# thing under every mode.
_LIKE_ESCAPE = "!"


def _like_anywhere(text: str) -> str:
    """
    A LIKE pattern matching `text` anywhere, with what was typed taken literally (#216).

    Somebody searching the chat for "100%" or "x_x" means those characters, not "anything" and "any one
    character" - and a lone "%" would otherwise match every message there is. The statement says
    `ESCAPE '!'`, so the escape character itself is doubled first.
    """
    escaped = (text.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
               .replace("%", f"{_LIKE_ESCAPE}%").replace("_", f"{_LIKE_ESCAPE}_"))
    return f"%{escaped}%"


def _steam_match(search: Any, column: str = "e.target_name") -> tuple[str, list[Any]]:
    """
    A player search's SteamID half: ` OR <column> = <SteamID64>` when what was typed is a SteamID in any spelling
    (STEAM_1:1:150507906, [U:1:301015813], a profile URL, the bare account id - utils.common.search_steam64), with
    its parameter; nothing otherwise. A LIKE over the target name only ever found the SteamID64 itself.
    """
    steam64 = search_steam64(search)
    return (f" OR {column} = %s", [steam64]) if steam64 is not None else ("", [])


def _like_prefix(text: str) -> str:
    """A LIKE pattern matching values that START with `text`, taken literally like _like_anywhere()'s."""
    return _like_anywhere(text)[1:]


def text_match_clause(column: str, text: str, match: str) -> tuple[str, list[Any]]:
    """
    The condition "`column` matches `text` the way `match` says", and its parameters (#216).

    Case-insensitive whatever the column's collation: JSON_UNQUOTE answers in utf8mb4_bin, which is exact about
    case, so both sides are lowered rather than relying on a collation the value does not have. Nothing of
    what was typed reaches the statement: it is a parameter, and its LIKE wildcards are escaped
    (`_like_anywhere`).
    """
    if match not in TEXT_MATCHES:
        raise ValueError(f"text_match is one of {', '.join(TEXT_MATCHES)}, not {match!r}")
    lowered = f"LOWER({column})"
    if match == "exact":
        return f"{lowered} = LOWER(%s)", [text]
    words = text.split() if match == "words" else [text]
    clauses = [f"{lowered} LIKE LOWER(%s) ESCAPE '{_LIKE_ESCAPE}'" for _ in words]
    return "(" + " AND ".join(clauses) + ")", [_like_anywhere(word) for word in words]


# How an info filter compares (?info_filter=key:op:value): the text ops, then the number ones, then with or without a value
INFO_TEXT_OPS = ("is", "not", "has", "lacks")
INFO_NUMBER_OPS = ("is", "not", "min", "max")
INFO_VALUE_OPS = ("empty", "filled")


@dataclass(frozen=True)
class InfoFilter:
    """One condition on an info: `values` are texts (any of them, in any case), or one number for a numeric info."""
    info_id: int
    op: str
    values: tuple[Any, ...]
    initial: Any                                  # what an entity without a row for the info holds
    numeric: bool = False


def info_filter_clause(wanted: InfoFilter) -> tuple[str, list[Any]]:
    """
    An InfoFilter as a condition on `e` and its parameters. An entity that has no row for the info holds its initial
    value, so "the maps anybody may nominate" finds the ones nothing was ever said about too.
    """
    initial = wanted.initial
    text = "" if initial is None else ("true" if initial else "false") if isinstance(initial, bool) else str(initial)
    held = ("COALESCE((SELECT NULLIF(JSON_UNQUOTE(fv.info_value), 'null') FROM pulsestats_info_values fv "
            "WHERE fv.entity_id = e.id AND fv.info_id = %s), %s)")
    params: list[Any] = [int(wanted.info_id), text]
    if wanted.op in INFO_VALUE_OPS:
        nothing = "('', '0', '0.0')" if wanted.numeric else "('')"
        return f"{held} {'IN' if wanted.op == 'empty' else 'NOT IN'} {nothing}", params
    if wanted.numeric:
        compare = {"is": "=", "not": "<>", "min": ">=", "max": "<="}[wanted.op]
        return f"({held} + 0) {compare} %s", [*params, wanted.values[0]]
    if not wanted.values:
        return "1 = 0" if wanted.op in ("is", "has") else "1 = 1", []
    if wanted.op in ("is", "not"):
        places = ", ".join(["LOWER(%s)"] * len(wanted.values))
        return f"LOWER({held}) {'IN' if wanted.op == 'is' else 'NOT IN'} ({places})", [*params, *wanted.values]
    # the value is read once per text looked for: nearly always one
    negated, joined = ("NOT ", " AND ") if wanted.op == "lacks" else ("", " OR ")
    clauses = [f"LOWER({held}) {negated}LIKE LOWER(%s) ESCAPE '{_LIKE_ESCAPE}'" for _ in wanted.values]
    return ("(" + joined.join(clauses) + ")",
            [one for value in wanted.values for one in (*params, _like_anywhere(str(value)))])


@dataclass(frozen=True)
class RankingSearch:
    """What a ranking is searched by (leaderboard): the same search and filters as a listing's (list_entities)."""
    search: str = ""
    search_info_ids: tuple[int, ...] = ()
    search_info_targets: tuple[tuple[int, tuple[str, ...]], ...] = ()
    info_filters: tuple[InfoFilter, ...] = ()
    min_value: float | None = None                 # of the ranked stat
    max_value: float | None = None
    created_since: datetime | None = None
    created_before: datetime | None = None

    @property
    def active(self) -> bool:
        return self != RankingSearch()

    def clauses(self, column: str) -> tuple[str, list[Any]]:
        """The conditions as " AND ..." on `e`, `p` and the ranked value `v`, with its parameters."""
        conditions, params = [], []
        if self.search:
            clause, clause_params = search_clause(self.search, self.search_info_ids, dict(self.search_info_targets))
            conditions.append(clause)
            params += clause_params
        for wanted in self.info_filters:
            clause, clause_params = info_filter_clause(wanted)
            conditions.append(clause)
            params += clause_params
        for condition, value in ((f"v.{column} >= %s", self.min_value), (f"v.{column} <= %s", self.max_value),
                                 ("e.created_at >= %s", self.created_since), ("e.created_at <= %s", self.created_before)):
            if value is not None:
                conditions.append(condition)
                params.append(value)
        return "".join(f" AND {condition} " for condition in conditions), params


def search_clause(search: str, search_info_ids: Collection[int] = (),
                  search_info_targets: Mapping[int, Sequence[str]] | None = None) -> tuple[str, list[Any]]:
    """
    "`e` (or its player `p`) is called this", and its parameters: the target name, a player's current name or SteamID,
    and the stored value of the infos in `search_info_ids`.
    """
    steam, steam_params = _steam_match(search)
    clauses = ["e.target_name LIKE %s" + steam, "p.current_name LIKE %s",
               "JSON_UNQUOTE(JSON_EXTRACT(e.data, '$.display_name')) LIKE %s"]
    params: list[Any] = [f"%{search}%", *steam_params, f"%{search}%", f"%{search}%"]
    if search_info_ids:
        # info_value is JSON, so a stored string is quoted in it; LIKE over the JSON text finds it either
        # way, and JSON_UNQUOTE keeps a value that is exactly the needle matching too
        clauses.append(
            f"EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
            f"AND iv.info_id IN ({_placeholders(search_info_ids)}) "
            f"AND JSON_UNQUOTE(iv.info_value) LIKE %s)"
        )
        params += [int(one) for one in search_info_ids]
        params.append(f"%{search}%")
    # "the chat of a player called Alice": a message row holds the sender's SteamID, never their name, so the matching
    # senders were resolved first (`entity_ids_named`) and this matches their target names exactly. Searching the
    # stored value alone could only ever match a typed SteamID.
    for info_id_key, targets in (search_info_targets or {}).items():
        if not targets:
            continue
        clauses.append(
            f"EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
            f"AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) IN ({_placeholders(targets)}))"
        )
        params.append(int(info_id_key))
        params += [str(one) for one in targets]
    return "(" + " OR ".join(clauses) + ")", params


# The head-to-head of a comparison of players (head_to_head) reads at most this many of each player's events, the
# newest: a bounded index range per player rather than an aggregate over the events table (#410)
HEAD_TO_HEAD_SCAN_MAX = 20_000
# Which players a point of the players-per-period chart counts (#774): everyone who played in the period, the ones on
# the server when it started, or the ones still on it when it ended
PERIOD_PLAYER_MODES = ("all", "start", "end")
# the roles an event has to have for it to be one player doing something to another: a kill, an infection
HEAD_TO_HEAD_ATTACKER = "attacker"
HEAD_TO_HEAD_VICTIM = "victim"

# list_events() counts at most this many rows (an exact COUNT(*) of a server's events is a full index scan per page)
EVENTS_COUNT_CAP = 10_000

# The players a public ranking leaves out: hide_rank, and hide_profile too (the daemon's Repository.get_leaderboard,
# i.e. `!top` in game, does the same, so the website and the game agree).
_RANK_VISIBILITY = "AND (p.entity_id IS NULL OR (p.hide_rank = 0 AND p.hide_profile = 0)) "


def _not_won_by(type_ids: Collection[int], award: str = "a") -> str:
    """
    The condition on an award row (`award`, its alias) that leaves out what entities of those types won: the types the viewer may
    not see (its parameters are the ids). It needs no join of the query's own, and is nothing when there are none.
    """
    if not type_ids:
        return ""
    return (f"AND NOT EXISTS (SELECT 1 FROM pulsestats_entities unseen WHERE unseen.id = {award}.entity_id "
            f"AND unseen.type_id IN ({_placeholders(type_ids)})) ")


def day_activity(sessions: Iterable[Mapping[str, Any]], start: datetime,
                 end: datetime) -> dict[int, dict[str, int]]:
    """
    player_id -> {"playtime", "active_playtime", "sessions"} of closed sessions inside [start, end): each session
    counts the share of its seconds that fell inside the window, by how much of its length did (a sitting that
    crossed midnight is split between the two days). The day ranking's playtime columns.
    """
    out: dict[int, dict[str, int]] = {}
    for session in sessions:
        connected, disconnected = session.get("connected_at"), session.get("disconnected_at")
        if connected is None or disconnected is None or connected >= end or disconnected < start:
            continue
        length = (disconnected - connected).total_seconds()
        if length <= 0:
            share = 1.0
        else:
            share = max(0.0, min(1.0, (min(disconnected, end) - max(connected, start)).total_seconds() / length))
        entry = out.setdefault(int(session["player_id"]), {"playtime": 0, "active_playtime": 0, "sessions": 0})
        entry["playtime"] += round(int(session.get("total") or 0) * share)
        entry["active_playtime"] += round(int(session.get("active") or 0) * share)
        entry["sessions"] += 1
    return out


class WebRepository:
    def __init__(self, db: DatabaseHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.db = db
        # players_sizes(): player type -> (when, rows of pulsestats_players, players of that type)
        self._players_sizes: dict[int, tuple[float, int, int]] = {}

    # ==================================================================================
    # Roles
    # ==================================================================================
    def seed_roles(self, roles: Iterable[tuple[str, str, Sequence[str]]]) -> int:
        """Insert the built-in roles that do not exist yet (first start, and after a new one is added)."""
        created = 0
        for name, description, permissions in roles:
            created += self.db.execute(
                "INSERT INTO pulsestats_web_roles (name, description, permissions, is_system) "
                "VALUES (%s, %s, %s, 1) ON DUPLICATE KEY UPDATE id = id",
                (name, description, json.dumps(list(permissions))),
            ) > 0
        return created

    def list_roles(self) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT r.id, r.name, r.description, r.permissions, r.is_system, r.created_at, r.updated_at, "
            "(SELECT COUNT(*) FROM pulsestats_web_users u WHERE u.role_id = r.id) AS users_count "
            "FROM pulsestats_web_roles r ORDER BY r.is_system DESC, r.name"
        )
        for row in rows:
            row["permissions"] = json_loads_maybe(row["permissions"], [])
        return rows

    def get_role(self, role_id: int) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT id, name, description, permissions, is_system FROM pulsestats_web_roles WHERE id = %s", (role_id,)
        )
        if row:
            row["permissions"] = json_loads_maybe(row["permissions"], [])
        return row

    def get_role_by_name(self, name: str) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT id, name, description, permissions, is_system FROM pulsestats_web_roles WHERE name = %s", (name,)
        )
        if row:
            row["permissions"] = json_loads_maybe(row["permissions"], [])
        return row

    def create_role(self, name: str, description: str | None, permissions: Sequence[str]) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_web_roles (name, description, permissions, is_system) VALUES (%s, %s, %s, 0)",
                (name, description, json.dumps(list(permissions))),
            )
            return int(cur.lastrowid)

    def update_role(self, role_id: int, **fields: Any) -> None:
        data: dict[str, Any] = {}
        for key in ("name", "description"):
            if key in fields:
                data[key] = fields[key]
        if "permissions" in fields:
            data["permissions"] = json.dumps(list(fields["permissions"]))
        if data:
            self.db.update_table("pulsestats_web_roles", data, "id = %s", (role_id,))

    def delete_role(self, role_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_web_roles WHERE id = %s AND is_system = 0", (role_id,))

    # ==================================================================================
    # Users
    # ==================================================================================
    def count_users(self) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS total FROM pulsestats_web_users")
        return int(row["total"]) if row else 0

    def list_users(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT u.id, u.username, u.display_name, u.email, u.steam_id, u.is_active, u.last_login_at, "
            "u.created_at, u.role_id, r.name AS role_name "
            "FROM pulsestats_web_users u JOIN pulsestats_web_roles r ON r.id = u.role_id ORDER BY u.username"
        )

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        return self._user_where("u.id = %s", (user_id,))

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        return self._user_where("u.username = %s", (username,))

    def _user_where(self, condition: str, params: Sequence[Any]) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT u.id, u.username, u.display_name, u.email, u.steam_id, u.is_active, u.last_login_at, "
            "u.created_at, u.password_hash, u.role_id, r.name AS role_name, r.permissions AS role_permissions "
            "FROM pulsestats_web_users u JOIN pulsestats_web_roles r ON r.id = u.role_id "
            f"WHERE {condition}",
            params,
        )
        if row:
            row["role_permissions"] = json_loads_maybe(row["role_permissions"], [])
        return row

    def create_user(self, username: str, password_hash: str, role_id: int, display_name: str = "",
                    email: str | None = None, steam_id: str | None = None, is_active: bool = True) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_web_users (username, display_name, email, password_hash, role_id, steam_id, "
                "is_active) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (username, display_name or username, email, password_hash, role_id, steam_id, int(is_active)),
            )
            return int(cur.lastrowid)

    def update_user(self, user_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _USER_COLUMNS})
        if data:
            self.db.update_table("pulsestats_web_users", data, "id = %s", (user_id,))

    def set_password(self, user_id: int, password_hash: str) -> None:
        self.db.update_table("pulsestats_web_users", {"password_hash": password_hash}, "id = %s", (user_id,))

    def delete_user(self, user_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_web_users WHERE id = %s", (user_id,))

    def count_users_with_role(self, role_id: int, only_active: bool = False) -> int:
        condition = "role_id = %s" + (" AND is_active = 1" if only_active else "")
        row = self.db.fetch_one(f"SELECT COUNT(*) AS total FROM pulsestats_web_users WHERE {condition}", (role_id,))
        return int(row["total"]) if row else 0

    def touch_login(self, user_id: int, when: datetime | None = None) -> None:
        self.db.update_table("pulsestats_web_users", {"last_login_at": when or utcnow()}, "id = %s", (user_id,))

    # ==================================================================================
    # Sessions
    # ==================================================================================
    def create_session(self, user_id: int, token_hash: str, expires_at: datetime, ip: str = "",
                       user_agent: str = "") -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_web_sessions (user_id, token_hash, ip, user_agent, expires_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (user_id, token_hash, ip[:45], user_agent[:255], expires_at),
            )
            return int(cur.lastrowid)

    def get_session_user(self, token_hash: str) -> dict[str, Any] | None:
        """The session's user and role in one query; expired sessions are not returned."""
        row = self.db.fetch_one(
            "SELECT s.id AS session_id, s.expires_at, s.created_at AS session_created_at, "
            "u.id, u.username, u.display_name, u.email, u.steam_id, u.is_active, u.role_id, "
            "r.name AS role_name, r.permissions AS role_permissions "
            "FROM pulsestats_web_sessions s "
            "JOIN pulsestats_web_users u ON u.id = s.user_id "
            "JOIN pulsestats_web_roles r ON r.id = u.role_id "
            "WHERE s.token_hash = %s AND s.expires_at > %s",
            (token_hash, utcnow()),
        )
        if row:
            row["role_permissions"] = json_loads_maybe(row["role_permissions"], [])
        return row

    def touch_session(self, session_id: int, when: datetime | None = None) -> None:
        self.db.update_table("pulsestats_web_sessions", {"last_seen": when or utcnow()}, "id = %s", (session_id,))

    def list_sessions(self, user_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT id, ip, user_agent, created_at, last_seen, expires_at FROM pulsestats_web_sessions "
            "WHERE user_id = %s AND expires_at > %s ORDER BY last_seen DESC",
            (user_id, utcnow()),
        )

    def delete_session(self, token_hash: str) -> int:
        return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE token_hash = %s", (token_hash,))

    def delete_session_by_id(self, session_id: int, user_id: int | None = None) -> int:
        if user_id is None:
            return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE id = %s", (session_id,))
        return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE id = %s AND user_id = %s",
                               (session_id, user_id))

    def delete_user_sessions(self, user_id: int, except_session_id: int | None = None) -> int:
        if except_session_id is None:
            return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE user_id = %s", (user_id,))
        return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE user_id = %s AND id <> %s",
                               (user_id, except_session_id))

    def delete_expired_sessions(self) -> int:
        return self.db.execute("DELETE FROM pulsestats_web_sessions WHERE expires_at <= %s", (utcnow(),))

    # ==================================================================================
    # Audit log
    # ==================================================================================
    def add_audit(self, user_id: int | None, username: str, action: str, target: str = "",
                  detail: Any = None, ip: str = "") -> None:
        self.db.execute(
            "INSERT INTO pulsestats_web_audit (user_id, username, action, target, detail, ip) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (user_id, username[:64], action[:64], str(target)[:190],
             None if detail is None else json.dumps(detail, default=str), ip[:45]),
        )

    def list_audit(self, limit: int = 50, offset: int = 0, action: str | None = None,
                   username: str | None = None, target: str | None = None, since: datetime | None = None,
                   until: datetime | None = None) -> tuple[list[dict[str, Any]], int]:
        """
        The panel's audit log. Everything but `limit`/`offset` is a filter of the advanced search: `action` is a
        prefix ("entity." is every entity action), `target` a substring ("server:css1"), `since`/`until` a range
        over `created_at`.
        """
        conditions, params = ["1 = 1"], []
        if action:
            conditions.append("action LIKE %s")
            params.append(f"{action}%")
        if username:
            conditions.append("username = %s")
            params.append(username)
        if target:
            conditions.append("target LIKE %s")
            params.append(f"%{target}%")
        if since is not None:
            conditions.append("created_at >= %s")
            params.append(since)
        if until is not None:
            conditions.append("created_at <= %s")
            params.append(until)
        where = " AND ".join(conditions)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total FROM pulsestats_web_audit WHERE {where}", params)
        rows = self.db.fetch_all(
            f"SELECT id, user_id, username, action, target, detail, ip, created_at FROM pulsestats_web_audit "
            f"WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )
        for row in rows:
            row["detail"] = json_loads_maybe(row["detail"])
        return rows, int(total["total"]) if total else 0

    # ==================================================================================
    # Entities (browsing a type: weapons, maps, teams, countries, players...)
    # ==================================================================================
    def entity_number(self, type_id: int, entity_id: int) -> int:
        """
        Which one of its type this entity is, by order of arrival: the 1,204th player to join (#302). Ids only
        grow, so the rows of the type with an id up to its own are the ones that came before it, and it.
        """
        row = self.db.fetch_one("SELECT COUNT(*) AS n FROM pulsestats_entities WHERE type_id = %s AND id <= %s",
                                (int(type_id), int(entity_id)))
        return int(row["n"]) if row else 0

    def count_entities_by_type(self, type_ids: Collection[int]) -> dict[int, int]:
        """type_id -> number of rows, for the entity-types listing. One query for every type of the server."""
        if not type_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT type_id, COUNT(*) AS total FROM pulsestats_entities "
            f"WHERE type_id IN ({_placeholders(type_ids)}) GROUP BY type_id",
            tuple(type_ids),
        )
        return {int(row["type_id"]): int(row["total"]) for row in rows}

    def list_entities(self, type_id: int, search: str | None = None, sort_stat_id: int | None = None,
                      sort_column: str | None = None, descending: bool = True, limit: int = 50,
                      offset: int = 0, exclude_hidden_profiles: bool = False, min_value: Any = None,
                      max_value: Any = None, created_since: datetime | None = None,
                      created_before: datetime | None = None, search_info_ids: Collection[int] = (),
                      info_id: int | None = None, info_value: str | Collection[str] | None = None,
                      created_windows: Sequence[tuple[datetime | None, datetime | None]] | None = None,
                      search_info_targets: Mapping[int, Sequence[str]] | None = None,
                      holders_info_id: int | None = None,
                      holders_sort: tuple[int, str, Any, str] | None = None,
                      text: str | None = None, text_info_ids: Collection[int] = (),
                      text_match: str = "contains",
                      stat_filter: tuple[int, str, str, Any] | None = None,
                      entity_ids: Collection[int] | None = None, ids_only: bool = False,
                      info_filters: Sequence[InfoFilter] = (), info_sort: tuple[int, Any] | None = None,
                      ) -> tuple[list[dict[str, Any]], int]:
        """
        One page of the entities of a type, newest first by default, or ordered by one stat when `sort_stat_id` is
        given (a LEFT JOIN so entities without a row for that stat still appear, after the ones that have it).
        `exclude_hidden_profiles` leaves out the players who hid their profile or their rank (what /players does for a viewer
        without players.view_sensitive).

        `search` matches the target_name and, for players, the current name - and the stored value of any info in
        `search_info_ids`. That last part is what makes a type whose content lives in its **infos** searchable at
        all: a chat message's target name is a synthetic id and its text is an info, so without it "search the
        chat" could only ever match ids nobody has seen.

        `info_id` + `info_value` is an exact match on one info, which is how "only the messages this player sent"
        is asked: the info is `entity_player` and its stored value is the player's target name. `info_value` may
        be several target names, any of which matches - the players a name resolved to (#270). `info_filters` are
        the conditions on any of its infos, all of which hold (InfoFilter): a lookup on the primary key per row each.

        The advanced search adds two more things: `min_value`/`max_value` narrow the sorted stat (the weapons with
        more than 100 kills), which only applies while one is being sorted by - the join is what holds the value -
        and `created_since`/`created_before` narrow when the entity first appeared. A value range turns the LEFT
        JOIN into a filter: an entity with no row for that stat has no value to compare, so it drops out.

        `text` is the search of a log's own words (#216): only the stored value of the infos in `text_info_ids`
        (a chat message's text), never a name or an id, matched as `text_match` says (`text_match_clause`) and
        case-insensitively, with what was typed taken literally. `?search=` answers "anything about Alice"; this
        answers "what did they say about the map". It is one EXISTS on the info values' primary key per row, so it
        costs a lookup per message the other filters let through, not a scan of every value of the server.

        `holders_info_id` orders the page by **how many other entities point at each row** through that info,
        and puts the number in `holders`. It is how the listing of countries is ranked: a country counts no
        stat of its own, so the only thing there is to rank it by is how many players are from it.

        `holders_sort` = `(stat_id, column, initial, "SUM" | "AVG" | "MAX")` ranks those rows by what their holders did
        together instead: the players of each country, one of their stats added up, what one of them holds on
        average (data.group_ranking), or the latest of a point in time, in `holders_total`. One GROUP BY over the player -> country link, joined to the page. A
        holder with no row counts its `initial` in a total and the latest point in time; an average counts each
        holder's value above the stat's `initial` (a skill that starts at 1000 gives nobody 1000 points).

        `info_sort` (info id, its initial) orders the listing by a number of the entities themselves: what a badge needs.

        A ranking by a formula sorts outside SQL (listings.page_by_formula): `ids_only` gives the `id` of every
        entity the filters keep, in no order and without paging, and `entity_ids` narrows the listing to a page of them.
        """
        conditions: list[str] = ["e.type_id = %s"]
        where_params: list[Any] = [type_id]
        if entity_ids is not None:
            conditions.append(f"e.id IN ({_placeholders(entity_ids)})" if entity_ids else "1 = 0")
            where_params += [int(one) for one in entity_ids]
        if exclude_hidden_profiles:
            conditions.append("(p.entity_id IS NULL OR (p.hide_profile = 0 AND p.hide_rank = 0))")
        if search:
            clause, clause_params = search_clause(search, search_info_ids, search_info_targets)
            conditions.append(clause)
            where_params += clause_params
        if info_id is not None and info_value is not None:
            # one value, or (#270) the target names a sender's name resolved to: any of them matches
            wanted = [info_value] if isinstance(info_value, str) else [str(one) for one in info_value]
            if not wanted:
                conditions.append("1 = 0")
            else:
                conditions.append(
                    "EXISTS (SELECT 1 FROM pulsestats_info_values iv2 WHERE iv2.entity_id = e.id "
                    f"AND iv2.info_id = %s AND JSON_UNQUOTE(iv2.info_value) IN ({_placeholders(wanted)}))"
                )
                where_params += [int(info_id), *wanted]
        if text:
            if not text_info_ids:
                # nothing of this type holds text, so nothing can contain it: an empty page, not every row
                conditions.append("1 = 0")
            else:
                matches, match_params = text_match_clause("JSON_UNQUOTE(tv.info_value)", text, text_match)
                conditions.append(
                    "EXISTS (SELECT 1 FROM pulsestats_info_values tv WHERE tv.entity_id = e.id "
                    f"AND tv.info_id IN ({_placeholders(text_info_ids)}) AND {matches})"
                )
                where_params += [int(one) for one in text_info_ids]
                where_params += match_params
        if created_since is not None:
            conditions.append("e.created_at >= %s")
            where_params.append(created_since)
        if created_before is not None:
            conditions.append("e.created_at <= %s")
            where_params.append(created_before)
        if created_windows is not None:
            # several stretches of time - each time a map was played: inside any of them
            spans = []
            for start, end in created_windows:
                parts = []
                if start is not None:
                    parts.append("e.created_at >= %s")
                    where_params.append(start)
                if end is not None:
                    parts.append("e.created_at <= %s")
                    where_params.append(end)
                spans.append("(" + (" AND ".join(parts) or "1 = 1") + ")")
            conditions.append("(" + (" OR ".join(spans) or "1 = 0") + ")")
        if stat_filter is not None:
            clause, clause_params = _stat_filter_clause(stat_filter)
            conditions.append(clause)
            where_params += clause_params
        for wanted_info in info_filters:
            clause, clause_params = info_filter_clause(wanted_info)
            conditions.append(clause)
            where_params += clause_params

        # the sort join's placeholder comes before the WHERE ones in the statement, so it comes first in the params.
        # Without a stat the order is the id, which is insertion order: `descending` then means newest first,
        # and honouring it here is what lets a listing of chat messages be read oldest-first as well.
        join, join_params = "", []
        order = f"e.id {'DESC' if descending else 'ASC'}"
        if sort_stat_id is not None and sort_column in _VALUE_COLUMNS:
            join = "LEFT JOIN pulsestats_stat_values sv ON sv.entity_id = e.id AND sv.stat_id = %s "
            join_params = [sort_stat_id]
            order = f"sv.{sort_column} IS NULL, sv.{sort_column} {'DESC' if descending else 'ASC'}, e.id"
            if min_value is not None:
                conditions.append(f"sv.{sort_column} >= %s")
                where_params.append(min_value)
            if max_value is not None:
                conditions.append(f"sv.{sort_column} <= %s")
                where_params.append(max_value)
        if info_sort is not None:
            join += "LEFT JOIN pulsestats_info_values si ON si.entity_id = e.id AND si.info_id = %s "
            join_params.append(int(info_sort[0]))
        where = " AND ".join(conditions)
        if ids_only:
            found = self._ids(f"{join}LEFT JOIN pulsestats_players p ON p.entity_id = e.id WHERE {where}",
                              (*join_params, *where_params))
            return found, len(found)

        # "how many players are from this country": the entities whose `holders_info_id` info holds this row's
        # target name. A derived table that groups every holder once, LEFT JOINed so a country nobody is from still
        # appears, at 0. It was a correlated COUNT(*) per row, and as the page is ordered by it, that ran for every
        # country, each time reading every player's row of the info: 31 s for 200 countries and 100k players on
        # MySQL 8.4, on a public page. Grouped once it reads them once.
        holders, holders_join, holders_join_params = "", "", []
        if holders_info_id is not None and sort_stat_id is None:
            holders = ", COALESCE(ht.n, 0) AS holders"
            total, total_join, total_params = "", "", []
            direction = "DESC" if descending else "ASC"
            order = f"holders {direction}, e.id"
            if holders_sort is not None and holders_sort[1] in _VALUE_COLUMNS and holders_sort[3] in ("SUM", "AVG", "MAX"):
                stat_id, column, initial, aggregate = holders_sort
                # what they did together, in the same derived table. A LEFT JOIN on the values, so a holder with no
                # row still counts as one (the key is (entity_id, stat_id)). A total or the latest point in time
                # counts its initial value; an average counts what each made of the stat above its initial (a
                # skill's 1000 is nobody's points), so one with no row adds 0.
                holders += ", COALESCE(ht.total, 0) AS holders_total"
                total = (f", AVG(COALESCE(hsv.{column} - %s, 0)) AS total" if aggregate == "AVG"
                         else f", {aggregate}(COALESCE(hsv.{column}, %s)) AS total")
                initial = initial if initial is not None else 0
                total_join = "LEFT JOIN pulsestats_stat_values hsv ON hsv.entity_id = hiv.entity_id AND hsv.stat_id = %s "
                total_params = [initial, int(stat_id)]
                order = f"holders_total {direction}, holders {direction}, e.id"
            holders_join = (f"LEFT JOIN (SELECT hiv.value_key AS holder, COUNT(*) AS n{total} "
                            f"FROM pulsestats_info_values hiv {total_join}"
                            "WHERE hiv.info_id = %s GROUP BY hiv.value_key) ht "
                            "ON ht.holder = e.target_name ")
            holders_join_params = [*total_params, int(holders_info_id)]
        if info_sort is not None:
            # a number of the entity itself: an info with no row is worth its initial
            initial = float(info_sort[1] or 0)
            order = (f"COALESCE(NULLIF(JSON_UNQUOTE(si.info_value), 'null') + 0, {initial}) "
                     f"{'DESC' if descending else 'ASC'}, e.id")

        total = self.db.fetch_one(
            "SELECT COUNT(*) AS total FROM pulsestats_entities e "
            f"{join}"
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE {where}",
            (*join_params, *where_params),
        )
        rows = self.db.fetch_all(
            "SELECT e.id, e.target_name, e.data, e.created_at, e.updated_at, p.current_name, p.last_seen"
            f"{holders} "
            "FROM pulsestats_entities e "
            f"{join}"
            f"{holders_join}"
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s",
            (*join_params, *holders_join_params, *where_params, int(limit), int(offset)),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows, int(total["total"]) if total else 0

    def _ids(self, joined_where: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        """
        The `id` of every entity `e` a listing keeps. Up to fifty in a row: the connector hands the GIL back at each
        row, so 50,000 rows take seconds as soon as two requests read them. Fifty ids always fit in the 1,024
        characters a GROUP_CONCAT is cut at by default.
        """
        rows = self.db.fetch_all(f"SELECT GROUP_CONCAT(e.id) AS ids FROM pulsestats_entities e {joined_where} "
                                 f"GROUP BY e.id DIV 50", params)
        return [{"id": int(one)} for row in rows for one in str(row["ids"]).split(",")]

    def entities_of_type(self, type_id: int) -> list[dict[str, Any]]:
        """Every entity of a type, with no more than computing a derived stat of each needs."""
        return self.db.fetch_all("SELECT id, target_name, data FROM pulsestats_entities WHERE type_id = %s", (type_id,))

    def entity_position(self, type_id: int, entity_id: int, descending: bool = True) -> int | None:
        """
        How many entities of the type come before `entity_id` in the default listing (by id, newest first when
        `descending`), or None when it is not one of them. The listing's "Go to message" (#272) turns it into the
        offset of the page that holds the row. Both are counts on the primary key.
        """
        row = self.db.fetch_one("SELECT id FROM pulsestats_entities WHERE id = %s AND type_id = %s",
                                (int(entity_id), int(type_id)))
        if not row:
            return None
        before = self.db.fetch_one(
            f"SELECT COUNT(*) AS before_it FROM pulsestats_entities "
            f"WHERE type_id = %s AND id {'>' if descending else '<'} %s",
            (int(type_id), int(entity_id)),
        )
        return int(before["before_it"]) if before else 0

    def get_entity_row(self, type_id: int, target_name: str) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT e.id, e.server_id, e.type_id, e.target_name, e.data, e.created_at, e.updated_at "
            "FROM pulsestats_entities e WHERE e.type_id = %s AND e.target_name = %s",
            (type_id, target_name),
        )
        if row:
            row["data"] = json_loads_maybe(row["data"], {})
        return row

    def stat_values(self, entity_id: int) -> dict[int, dict[str, Any]]:
        """stat_id -> the row, so the serializer can take the stored value and its timestamp."""
        rows = self.db.fetch_all(
            "SELECT stat_id, value_int, value_real, value_text, updated_at FROM pulsestats_stat_values "
            "WHERE entity_id = %s",
            (entity_id,),
        )
        return {int(row["stat_id"]): row for row in rows}

    def info_values_for(self, entity_ids: Collection[int],
                        info_ids: Collection[int]) -> dict[int, dict[int, Any]]:
        """
        entity_id -> info_id -> value, for a whole listing page in one query.

        The counterpart of `stat_values_for`. A listing of a type whose content is its infos - chat messages,
        most obviously - needs them per row, and reading them one entity at a time would be a query per line.
        """
        if not entity_ids or not info_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT entity_id, info_id, info_value FROM pulsestats_info_values "
            f"WHERE entity_id IN ({_placeholders(entity_ids)}) AND info_id IN ({_placeholders(info_ids)})",
            (*(int(one) for one in entity_ids), *(int(one) for one in info_ids)),
        )
        values: dict[int, dict[int, Any]] = {}
        for row in rows:
            values.setdefault(int(row["entity_id"]), {})[int(row["info_id"])] = json_loads_maybe(row["info_value"])
        return values

    def info_values_of(self, info_id: int) -> dict[int, Any]:
        """entity id -> the value of one info, of every entity that has one: a ranking by it (listings.info_order)."""
        return {int(row["entity_id"]): json_loads_maybe(row["info_value"]) for row in self.db.fetch_all(
            "SELECT entity_id, info_value FROM pulsestats_info_values WHERE info_id = %s", (int(info_id),))}

    def info_choices(self, info_id: int, limit: int = 50) -> list[dict[str, Any]]:
        """[{"value", "total"}]: the values the entities hold for one info, the most common first: what a filter offers."""
        rows = self.db.fetch_all(
            "SELECT JSON_UNQUOTE(info_value) AS value, COUNT(*) AS total FROM pulsestats_info_values "
            "WHERE info_id = %s GROUP BY JSON_UNQUOTE(info_value) ORDER BY total DESC, value LIMIT %s",
            (int(info_id), int(limit)))
        return [{"value": str(row["value"]), "total": int(row["total"])} for row in rows
                if row["value"] not in (None, "", "null")]

    def entity_data_for(self, wanted: Collection[tuple[int, str]]) -> dict[tuple[int, str], dict[str, Any]]:
        """(type_id, target_name) -> the entity's `data`, for a page's linked entities at once: their pictures (a
        player's badge, a country's flag) beside the names entity_names_for() gives."""
        if not wanted:
            return {}
        pairs = sorted({(int(type_id), str(target_name)) for type_id, target_name in wanted})
        clauses = " OR ".join(["(e.type_id = %s AND e.target_name = %s)"] * len(pairs))
        rows = self.db.fetch_all(
            f"SELECT e.type_id, e.target_name, e.data FROM pulsestats_entities e WHERE {clauses}",
            tuple(value for pair in pairs for value in pair),
        )
        return {(int(row["type_id"]), str(row["target_name"])): json_loads_maybe(row["data"], {}) or {}
                for row in rows}

    def entity_names_for(self, wanted: Collection[tuple[int, str]]) -> dict[tuple[int, str], str]:
        """
        (type_id, target_name) -> the name to print for that entity, for a whole listing page in one query.

        An `entity_<code>` info stores a target name, and for a player that is their SteamID. A chat log whose
        "Sent by" column reads `76561198261281541` is a chat log nobody can use, so the names are resolved here:
        a player's `current_name`, anything else's `data.display_name`, and the target name itself when neither
        exists (an entity that was deleted since is better shown as its raw name than as a blank).
        """
        if not wanted:
            return {}
        pairs = sorted({(int(type_id), str(target_name)) for type_id, target_name in wanted})
        clauses = " OR ".join(["(e.type_id = %s AND e.target_name = %s)"] * len(pairs))
        rows = self.db.fetch_all(
            f"SELECT e.type_id, e.target_name, e.data, p.current_name FROM pulsestats_entities e "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id WHERE {clauses}",
            tuple(value for pair in pairs for value in pair),
        )
        names: dict[tuple[int, str], str] = {}
        for row in rows:
            data = json_loads_maybe(row["data"], {}) or {}
            name = row.get("current_name") or data.get("display_name") or row["target_name"]
            names[(int(row["type_id"]), str(row["target_name"]))] = str(name)
        return names

    def entity_rows_by_ids(self, ids: Collection[int]) -> dict[int, dict[str, Any]]:
        """
        entity_id -> {target_name, data, current_name, hide_rank, hide_profile}, for a whole page of entity ids in
        one query.

        `entity_names_for` answers the same question from a (type_id, target_name) pair, which is what an
        `entity_<code>` info stores. A period's counters and awards hold the id instead, and a RUNNING period's
        hold nothing else at all: they are read out of the daemon's memory, where an offline player does not stay
        (EntityManager.evict_offline_players). Whoever left the server mid-map was a bare SteamID with no face on
        the page of the map still being played (#223), so what memory no longer has is read from here.
        """
        if not ids:
            return {}
        wanted = sorted({int(one) for one in ids})
        rows = self.db.fetch_all(
            f"SELECT e.id, e.type_id, e.target_name, e.data, p.current_name, p.hide_rank, p.hide_profile "
            f"FROM pulsestats_entities e LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE e.id IN ({_placeholders(wanted)})",
            tuple(wanted),
        )
        return {int(row["id"]): {**row, "data": json_loads_maybe(row["data"], {}) or {}} for row in rows}

    def hidden_profiles(self, type_id: int, target_names: Collection[str]) -> set[str]:
        """Which of these players hid their profile: one query for a whole page of names."""
        if not target_names:
            return set()
        names = sorted({str(one) for one in target_names})
        rows = self.db.fetch_all(
            f"SELECT e.target_name FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE e.type_id = %s AND e.target_name IN ({_placeholders(names)}) AND p.hide_profile = 1",
            (int(type_id), *names),
        )
        return {str(row["target_name"]) for row in rows}

    def entity_ids_named(self, type_id: int, search: str, hidden: bool = True) -> list[str]:
        """
        The target names of a type whose name matches `search` - a player's current name or an entity's
        `data.display_name`, as well as the target name itself.

        This is what makes "search the chat for a player" work. A chat message's own row holds the sender's
        SteamID, not their name, so a LIKE over the message rows can never match "Alice": the matching players
        have to be found first and their SteamIDs used as the filter. Capped, because it feeds an IN clause.
        Without `hidden`, a player who hid their profile is not found: the search would say who they are.
        """
        rows = self.db.fetch_all(
            "SELECT e.target_name FROM pulsestats_entities e "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            "WHERE e.type_id = %s AND (e.target_name LIKE %s OR p.current_name LIKE %s "
            "  OR JSON_UNQUOTE(JSON_EXTRACT(e.data, '$.display_name')) LIKE %s" + _steam_match(search)[0] + ") "
            + ("" if hidden else "AND COALESCE(p.hide_profile, 0) = 0 ") + "LIMIT 500",
            (int(type_id), f"%{search}%", f"%{search}%", f"%{search}%", *_steam_match(search)[1]),
        )
        return [str(row["target_name"]) for row in rows]

    def info_values(self, entity_id: int) -> dict[int, Any]:
        rows = self.db.fetch_all(
            "SELECT info_id, info_value FROM pulsestats_info_values WHERE entity_id = %s", (entity_id,)
        )
        return {int(row["info_id"]): json_loads_maybe(row["info_value"]) for row in rows}

    def stat_rank(self, stat_id: int, column: str, value: Any, entity_id: int | None = None,
                  exclude_hidden_players: bool = True, rules: RankingRules | None = None) -> int | None:
        """
        1-based position of `value` in the leaderboard of that stat, counted the way leaderboard() orders it: the
        entities strictly above, plus the ties with a smaller id; players hidden from the ranking do not count.
        """
        if column not in _VALUE_COLUMNS or value is None:
            return None
        visibility = _RANK_VISIBILITY if exclude_hidden_players else ""
        tie = f" OR (v.{column} = %s AND v.entity_id < %s)" if entity_id is not None else ""
        params: tuple = (stat_id, value, value, entity_id) if entity_id is not None else (stat_id, value)
        # the server's ranking rules (Server.ranking_rules): a bot or a player away too long is above nobody
        ruled, ruled_params = (rules or RankingRules()).clause()
        row = self.db.fetch_one(
            f"SELECT COUNT(*) AS above FROM pulsestats_stat_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = v.entity_id "
            f"WHERE v.stat_id = %s AND (v.{column} > %s{tie}) {visibility}{ruled}",
            (*params, *ruled_params),
        )
        return int(row["above"]) + 1 if row else None

    def _leaderboard_filter(self, stat_id: int, column: str, exclude_hidden_players: bool, info_id: int | None,
                            info_value: str | None, stat_filter: tuple[int, str, str, Any] | None, bots: bool | None,
                            rules: RankingRules | None, searched: RankingSearch | None = None) -> tuple[str, tuple[Any, ...]]:
        """The FROM and WHERE of leaderboard() and leaderboard_total(), with their parameters."""
        if column not in _VALUE_COLUMNS:
            raise ValueError(f"Cannot rank by {column!r}")
        visibility = _RANK_VISIBILITY if exclude_hidden_players else ""
        params: tuple[Any, ...] = (stat_id,)
        if info_id is not None:
            visibility += (" AND EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
                           "AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s) ")
            params = (stat_id, int(info_id), info_value)
        if stat_filter is not None:
            clause, clause_params = _stat_filter_clause(stat_filter)
            visibility += f" AND {clause} "
            params = (*params, *clause_params)
        if bots is not None:
            # a bot's target name is "BOT..." (utils.common.is_bot_id), as in list_players
            visibility += f" AND e.target_name {'' if bots else 'NOT '}LIKE %s "
            params = (*params, "BOT%")
        # the server's ranking rules (Server.ranking_rules): no bots unless shown, nobody away for too long
        ruled, ruled_params = (rules or RankingRules()).clause()
        visibility += ruled
        params = (*params, *ruled_params)
        if searched is not None and searched.active:
            clause, clause_params = searched.clauses(column)
            visibility += clause
            params = (*params, *clause_params)
        return (f"FROM pulsestats_stat_values v "
                f"JOIN pulsestats_entities e ON e.id = v.entity_id "
                f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
                f"WHERE v.stat_id = %s AND v.{column} IS NOT NULL {visibility}"), params

    def leaderboard_total(self, stat_id: int, column: str, exclude_hidden_players: bool = True,
                          info_id: int | None = None, info_value: str | None = None,
                          stat_filter: tuple[int, str, str, Any] | None = None, bots: bool | None = None,
                          rules: RankingRules | None = None, searched: RankingSearch | None = None) -> int:
        """
        How many entities leaderboard() ranks. It reads every ranked row (~130 ms for a stat of 139k players): the
        route keeps it a minute (LEADERBOARD_TOTAL_SECONDS).
        """
        sql, params = self._leaderboard_filter(stat_id, column, exclude_hidden_players, info_id, info_value,
                                               stat_filter, bots, rules, searched)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total {sql}", params)
        return int(total["total"]) if total else 0

    def leaderboard(self, stat_id: int, column: str, limit: int = 50, offset: int = 0,
                    exclude_hidden_players: bool = True, info_id: int | None = None,
                    info_value: str | None = None,
                    stat_filter: tuple[int, str, str, Any] | None = None,
                    bots: bool | None = None, descending: bool = True,
                    rules: RankingRules | None = None, total: int | None = None,
                    searched: RankingSearch | None = None) -> tuple[list[dict[str, Any]], int]:
        """
        The entities ranked by one stat. `info_id` + `info_value` keep only the ones whose info holds that value:
        the ranking of a filter sub-type (#331), the Nemesis maps among the maps. `stat_filter` keeps the ones
        whose stat compares to a value (#329): the maps played 50 times. `total` is leaderboard_total() when the
        caller has it already (a cached one): it is not counted again. `searched` keeps the ones a search and its
        filters find, each with its `place` in the whole ranking: the third map of all, not the first one found.

        The page is read in the order of idx_leaderboard_int/_real (stat, value DESC, entity), the ties by
        v.entity_id - the same number as e.id, but one the index has. STRAIGHT_JOIN makes MariaDB start from that
        index: left to itself it read every entity of the type, joined their values and sorted them all for 50
        rows (~160 ms against 2 for a stat of 139k players). Not with a filter that keeps few of them - the bots
        only, an info, a stat: from the index MariaDB would read the whole stat to find them (20 players of a
        country: 37 ms -> 336), where left to itself it starts from the filter (17/12/2026).
        """
        sql, params = self._leaderboard_filter(stat_id, column, exclude_hidden_players, info_id, info_value,
                                               stat_filter, bots, rules, searched)
        searching = searched is not None and searched.active
        if total is None:
            total = self.leaderboard_total(stat_id, column, exclude_hidden_players, info_id, info_value,
                                           stat_filter, bots, rules, searched)
        index_first = not bots and info_id is None and stat_filter is None and not searching
        rows = self.db.fetch_all(
            f"SELECT {'STRAIGHT_JOIN ' if index_first else ''}e.id, e.target_name, e.data, e.created_at, "
            f"e.updated_at AS entity_updated_at, p.current_name, p.last_seen, v.{column} AS value, v.updated_at "
            f"{sql}"
            f"ORDER BY v.{column} {'DESC' if descending else 'ASC'}, v.entity_id LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        if searching and rows:
            whole, whole_params = self._leaderboard_filter(stat_id, column, exclude_hidden_players, info_id, info_value,
                                                           stat_filter, bots, rules)
            places = {int(row["entity_id"]): int(row["place"]) for row in self.db.fetch_all(
                f"SELECT ranked.entity_id, ranked.place FROM (SELECT v.entity_id, ROW_NUMBER() OVER "
                f"(ORDER BY v.{column} {'DESC' if descending else 'ASC'}, v.entity_id) AS place {whole}) ranked "
                f"WHERE ranked.entity_id IN ({_placeholders(rows)})",
                (*whole_params, *(int(row["id"]) for row in rows)))}
            for row in rows:
                row["place"] = places.get(int(row["id"]))
        return rows, int(total)

    def delete_entity(self, entity_id: int) -> int:
        """Values, sessions, participants and period rows go with it (ON DELETE CASCADE)."""
        return self.db.execute("DELETE FROM pulsestats_entities WHERE id = %s", (entity_id,))

    # ==================================================================================
    # Players
    # ==================================================================================
    def _players_filter(self, server_id: int, player_type_id: int, search: str | None, include_hidden: bool,
                        seen_since: datetime | None, seen_before: datetime | None, online: bool | None,
                        min_sessions: int | None, info_id: int | None, info_value: str | None, bots: bool | None,
                        joined_since: datetime | None, joined_before: datetime | None, exclude_hidden_ranks: bool,
                        entity_ids: Collection[int] | None, rules: RankingRules | None,
                        probes: bool = False, search_ips: bool = False) -> tuple[str, list[Any]]:
        """
        The WHERE of list_players() and players_total() (`e` the entity, `p` its player row), with its parameters.

        `search` matches the current name, the SteamID and every name they used before (#778): one probe of
        uq_player_change (player_id, changed_key, ...) per player the rest of the filters keep. With `search_ips`
        (an admin who may see addresses, typing one) it also matches the start of their address now and of every
        address they had.

        `probes` writes an EXISTS as the COUNT(*) of the same rows, which means the same: a walk down an index
        (_page_from_index) asks it of a few players, where MariaDB turned the EXISTS into a table of every open
        session or every country first (70 ms for a page of 5 ms, 18/12/2026).
        """
        def exists(subquery: str, negated: bool = False) -> str:
            if probes:
                return f"(SELECT COUNT(*) {subquery}) {'=' if negated else '>'} 0"
            return f"{'NOT ' if negated else ''}EXISTS(SELECT 1 {subquery})"

        conditions = ["e.server_id = %s", "e.type_id = %s"]
        params: list[Any] = [server_id, player_type_id]
        if entity_ids is not None:
            conditions.append(f"e.id IN ({_placeholders(entity_ids)})" if entity_ids else "1 = 0")
            params += [int(one) for one in entity_ids]
        if exclude_hidden_ranks:
            conditions.append("p.hide_rank = 0")
        if search:
            # an old name is stored with a binary collation: LOWER() makes it as case-blind as current_name
            steam, steam_params = _steam_match(search)
            matched = ["p.current_name LIKE %s", "e.target_name LIKE %s" + steam,
                       exists("FROM pulsestats_player_changes pc WHERE pc.player_id = e.id "
                              "AND pc.changed_key = 'name' AND LOWER(pc.changed_value) LIKE LOWER(%s)")]
            params += [f"%{search}%", f"%{search}%", *steam_params, f"%{search}%"]
            if search_ips:
                matched += ["p.current_ip LIKE %s",
                            exists("FROM pulsestats_player_changes pc2 WHERE pc2.player_id = e.id "
                                   "AND pc2.changed_key = 'ip' AND pc2.changed_value LIKE %s")]
                params += [f"{search}%", f"{search}%"]
            conditions.append("(" + " OR ".join(matched) + ")")
        if not include_hidden:
            conditions.append("p.hide_profile = 0")
        if seen_since is not None:
            conditions.append("p.last_seen >= %s")
            params.append(seen_since)
        if seen_before is not None:
            conditions.append("p.last_seen <= %s")
            params.append(seen_before)
        # the new players of a window (#340): when they first played here
        if joined_since is not None:
            conditions.append("p.first_joined >= %s")
            params.append(joined_since)
        if joined_before is not None:
            conditions.append("p.first_joined <= %s")
            params.append(joined_before)
        if online is not None:
            conditions.append(exists("FROM pulsestats_player_sessions s3 WHERE s3.player_id = e.id "
                                     "AND s3.disconnected_at IS NULL", negated=not online))
        if bots is not None:
            # a bot's target name is "BOT..." (utils.common.is_bot_id), whatever its in-game name (#300)
            conditions.append("e.target_name LIKE %s" if bots else "e.target_name NOT LIKE %s")
            params.append("BOT%")
        if min_sessions:
            conditions.append("(SELECT COUNT(*) FROM pulsestats_player_sessions s4 WHERE s4.player_id = e.id) >= %s")
            params.append(int(min_sessions))
        if info_id is not None and info_value is not None:
            # info_value is a JSON column, so a stored string is quoted inside it
            conditions.append(exists("FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
                                     "AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s"))
            params += [int(info_id), str(info_value)]
        # the server's ranking rules (Server.ranking_rules), as the route applies them: the bots, the players away
        # for too long
        ruled, ruled_params = (rules or RankingRules()).clause()
        if ruled:
            conditions.append(ruled.removeprefix("AND ").strip())
            params += ruled_params
        return " AND ".join(conditions), params

    def players_total(self, server_id: int, player_type_id: int, search: str | None = None,
                      include_hidden: bool = False, seen_since: datetime | None = None,
                      seen_before: datetime | None = None, online: bool | None = None,
                      min_sessions: int | None = None, info_id: int | None = None, info_value: str | None = None,
                      bots: bool | None = None, joined_since: datetime | None = None,
                      joined_before: datetime | None = None, exclude_hidden_ranks: bool = False,
                      entity_ids: Collection[int] | None = None, rules: RankingRules | None = None,
                      search_ips: bool = False) -> int:
        """
        How many players list_players() lists with these filters. It reads every one of them (~200 ms for a server
        of 139k players): the players page keeps it a minute (routes/players.py, PLAYERS_TOTAL_SECONDS).
        """
        where, params = self._players_filter(server_id, player_type_id, search, include_hidden, seen_since,
                                             seen_before, online, min_sessions, info_id, info_value, bots,
                                             joined_since, joined_before, exclude_hidden_ranks, entity_ids, rules,
                                             search_ips=search_ips)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total FROM pulsestats_entities e "
                                  f"JOIN pulsestats_players p ON p.entity_id = e.id WHERE {where}", params)
        return int(total["total"]) if total else 0

    def players_sizes(self, player_type_id: int) -> tuple[int, int]:
        """
        The rows of pulsestats_players, every server's, and the players of one server (its player type, uq_entity):
        kept PLAYERS_TABLE_SECONDS, they are only estimates.
        """
        now = time.monotonic()
        kept = self._players_sizes.get(player_type_id)
        if kept is None or now - kept[0] >= PLAYERS_TABLE_SECONDS:
            row = self.db.fetch_one(
                "SELECT (SELECT COUNT(*) FROM pulsestats_players) AS players, "
                "(SELECT COUNT(*) FROM pulsestats_entities WHERE type_id = %s) AS listed", (player_type_id,))
            kept = (now, int(row["players"]) if row else 0, int(row["listed"]) if row else 0)
            self._players_sizes[player_type_id] = kept
        return kept[1], kept[2]

    def list_players(self, server_id: int, player_type_id: int, search: str | None = None,
                     sort: str = "last_seen", descending: bool = True, limit: int = 50, offset: int = 0,
                     include_hidden: bool = False, seen_since: datetime | None = None,
                     seen_before: datetime | None = None, online: bool | None = None,
                     min_sessions: int | None = None, sort_stat_id: int | None = None,
                     sort_column: str | None = None, info_id: int | None = None,
                     info_value: str | None = None, bots: bool | None = None,
                     joined_since: datetime | None = None,
                     joined_before: datetime | None = None, exclude_hidden_ranks: bool = False,
                     entity_ids: Collection[int] | None = None,
                     ids_only: bool = False, rules: RankingRules | None = None,
                     total: int | None = None, search_ips: bool = False) -> tuple[list[dict[str, Any]], int]:
        """
        One page of the players of a server. The advanced search adds a `last_seen` range (both ends indexed by
        idx_players_last_seen), "only the ones playing right now" (an open session, which idx_sessions_open
        covers) and a minimum number of sessions - "who actually plays here" rather than "who connected once".

        With `sort_stat_id` the page is ranked by that stat instead - the skill column of the players page - as a
        LEFT JOIN, so a player who has no row for it yet still appears, after the ones who do.

        `info_id` + `info_value` is an exact match on one of their infos, the same filter list_entities() has.
        It is how "the players of one country" is asked for: their country IS an info on them
        (`entity_country`), so the country's own page is this listing with that filter and nothing else new.

        `ids_only` and `entity_ids` are list_entities()'s, for a ranking by a formula. `total` is players_total()
        when the caller has it already (a cached one): it is not counted again.

        By last seen, first joined, name or a stat, the page is read in the order of that column's index when the
        filters keep enough of it (_page_from_index): the rows and their order are the same.

        `search` also finds a player by a name they used before, and with `search_ips` by an address (#778):
        see _players_filter().
        """
        where, params = self._players_filter(server_id, player_type_id, search, include_hidden, seen_since,
                                             seen_before, online, min_sessions, info_id, info_value, bots,
                                             joined_since, joined_before, exclude_hidden_ranks, entity_ids, rules,
                                             search_ips=search_ips)
        if ids_only:
            found = self._ids(f"JOIN pulsestats_players p ON p.entity_id = e.id WHERE {where}", params)
            return found, len(found)
        direction = "DESC" if descending else "ASC"

        # the join's placeholder comes before the WHERE ones in the statement, so it comes first in the params
        join, join_params = "", []
        key = None              # the column the page is ordered by, when an index has it in that order
        if sort_stat_id is not None and sort_column in _VALUE_COLUMNS:
            join = "LEFT JOIN pulsestats_stat_values sv ON sv.entity_id = e.id AND sv.stat_id = %s "
            join_params = [int(sort_stat_id)]
            order = f"sv.{sort_column} IS NULL, sv.{sort_column} {direction}"
            key = f"sv.{sort_column}"
        elif sort == "activity":
            # the activity bar (#339) only falls with the days since they were last here, and is full while they
            # play: so the ones online first, then by when they were last seen
            order = (f"EXISTS(SELECT 1 FROM pulsestats_player_sessions s6 WHERE s6.player_id = e.id "
                     f"AND s6.disconnected_at IS NULL) {direction}, p.last_seen IS NULL, p.last_seen {direction}")
            key = "p.last_seen"
        else:
            column = {"last_seen": "p.last_seen", "first_joined": "p.first_joined",
                      "name": "p.current_name"}.get(sort, "p.last_seen")
            order = f"{column} {direction}"
            if column in _PLAYER_INDEXES:
                key = column

        if total is None:
            total = self.players_total(server_id, player_type_id, search, include_hidden, seen_since, seen_before,
                                       online, min_sessions, info_id, info_value, bots, joined_since,
                                       joined_before, exclude_hidden_ranks, entity_ids, rules,
                                       search_ips=search_ips)
        # a filter that keeps the players of one end of the index would have it read through the other end before
        # they come: the ones online, a date range on another column than the key (the players who joined this
        # week are the last seen ones too), a search by name ordered by name, and the players seen lately from the
        # first who joined (the oldest players are the ones gone)
        correlated = (online or entity_ids is not None
                      or (key != "p.last_seen" and (seen_since is not None or seen_before is not None))
                      or (key != "p.first_joined" and (joined_since is not None or joined_before is not None))
                      or (key == "p.current_name" and bool(search))
                      or (key == "p.first_joined" and not descending and rules is not None
                          and rules.active_since is not None))
        page = None
        if key is not None and not correlated:
            probing, _ = self._players_filter(server_id, player_type_id, search, include_hidden, seen_since,
                                              seen_before, online, min_sessions, info_id, info_value, bots,
                                              joined_since, joined_before, exclude_hidden_ranks, entity_ids, rules,
                                              probes=True, search_ips=search_ips)
            # the range of the key the filters keep, where the walk starts
            span: list[tuple[str, Any]] = []
            if key == "p.last_seen":
                span += [(">=", since) for since in (seen_since, rules.active_since if rules else None) if since]
                span += [("<=", seen_before)] if seen_before is not None else []
            elif key == "p.first_joined":
                span += [(">=", joined_since)] if joined_since is not None else []
                span += [("<=", joined_before)] if joined_before is not None else []
            page = self._page_from_index(key, int(sort_stat_id or 0), descending, probing, params, order,
                                         int(limit), int(offset), int(total), int(player_type_id), span,
                                         int(server_id) if sort == "activity" and not join else None)
        old_page = (f"SELECT e.id FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id {join}"
                    f"WHERE {where} ORDER BY {order}, e.id LIMIT %s OFFSET %s",
                    (*join_params, *params, int(limit), int(offset)))
        rows = self._players_page(page or old_page, join, join_params, order)
        if page is not None and len(rows) < limit:
            # the walk saw a whole page on the near side of its edge: the players who made it moved since (a
            # value changed between the two statements), and the page is read again as it always was
            rows = self._players_page(old_page, join, join_params, order)
        for row in rows:
            # a JSON column is text to mysql.connector: a computed column (a KPD) builds an entity from it
            row["data"] = json_loads_maybe(row["data"], {})
        return rows, int(total)

    def _players_page(self, chosen: tuple[str, tuple], join: str, join_params: Sequence[Any],
                      order: str) -> list[dict[str, Any]]:
        """list_players()'s rows of the page `chosen` (the statement of their ids, and its params)."""
        # The page is chosen first, as ids: beside the LIMIT, the sessions of every player of the server were
        # counted to keep the counts of one page.
        return self.db.fetch_all(
            f"SELECT e.id, e.target_name, e.data, e.created_at, e.updated_at, p.current_name, p.first_joined, "
            f"p.last_seen, p.hide_rank, p.hide_profile, p.current_ip, "
            f"(SELECT COUNT(*) FROM pulsestats_player_sessions s WHERE s.player_id = e.id) AS sessions_count, "
            f"EXISTS(SELECT 1 FROM pulsestats_player_sessions s2 WHERE s2.player_id = e.id "
            f"       AND s2.disconnected_at IS NULL) AS is_online "
            f"FROM ({chosen[0]}) page "
            f"JOIN pulsestats_entities e ON e.id = page.id JOIN pulsestats_players p ON p.entity_id = e.id {join}"
            f"ORDER BY {order}, e.id",
            (*chosen[1], *join_params),
        )

    def _page_from_index(self, key: str, stat_id: int, descending: bool, where: str, params: Sequence[Any],
                         order: str, limit: int, offset: int, total: int, player_type_id: int,
                         span: Sequence[tuple[str, Any]] = (),
                         online_first_on: int | None = None) -> tuple[str, tuple] | None:
        """
        The ids of list_players()'s page read in the order of the index of its sort `key` (idx_players_last_seen,
        _first_joined, _name; idx_leaderboard_int/_real for a stat), or None when the listing reads them as it did.
        `where` is the listing's, written with `probes` (_players_filter); `span` the bounds the filters put on the
        key, as (operator, value).

        First the `offset + limit` first players in the key's order, from its index (STRAIGHT_JOIN, FORCE INDEX:
        MariaDB scans the table past 100 rows when nothing bounds the key), read from the top and stopped there: the
        key of the last of them is the edge of the page. Every player of the page is on the near side of it, and
        every player tied with the edge too: the page is those, ordered and cut as the listing does (ties by e.id).
        On MariaDB < 10.8, or by a stat from its lowest, the index is read in the other direction, which only
        reverses the ties - the edge is the same.

        The walk reads at most players_walk_bound() entries, and the ones tied with the last: their key, `bound` (a
        derived table of one row, a constant both engines turn into the range), ends the range; the far end of it
        when it holds fewer. Ties make it longer than the bound: 10,000 players of a server sharing one last_seen at
        the bound are all read before the walk comes back short (+19-22 ms on ~200, 18/12/2026). When the walk
        comes back short - the server's players are past the bound (a server newer or older than the others), or
        the listing ends before it, or by a stat the page reaches the players without a value (they come after, by
        id), or more of them than the bound come first from the lowest - the page is read as before. Whatever the
        bound, a walk that comes back whole has its edge right: every player on the near side of the edge is inside
        the range.

        By activity (`online_first_on`, the listing's server) the ones online come first - last from the lowest -
        wherever they are in the index: the walk is of the others, and the ones online are added to the near side
        of its edge, from the server's open sessions (idx_sessions_open). A session is always its player's server's
        (PlayerManager opens it for one of its own players).
        """
        wanted = offset + limit
        if total <= 0:
            return None
        players, listed = self.players_sizes(player_type_id)
        bound = players_walk_bound(wanted, listed if key.startswith("sv.") else players, total, listed, bool(span))
        if bound is None:
            return None
        direction = "DESC" if descending else "ASC"
        column = key.split(".", 1)[1]
        if key.startswith("sv."):
            index = "idx_leaderboard_int" if column == "value_int" else "idx_leaderboard_real"
            walked = (f"pulsestats_stat_values sv FORCE INDEX ({index}) JOIN pulsestats_entities e ON e.id = sv.entity_id "
                      f"JOIN pulsestats_players p ON p.entity_id = e.id WHERE sv.stat_id = %s AND {key} IS NOT NULL")
            walked_params: tuple = (stat_id,)
            # no IS NOT NULL, nor any range on the value: MySQL 8.0 sorts every value of the stat to read them from
            # their lowest with one (42 ms against 1, 18/12/2026). The ones without a value come first from the lowest
            bounded = f"pulsestats_stat_values FORCE INDEX ({index}) WHERE stat_id = %s"
            bounded_params: tuple = (stat_id,)
        else:
            index = _PLAYER_INDEXES[key]
            walked = f"pulsestats_players p FORCE INDEX ({index}) JOIN pulsestats_entities e ON e.id = p.entity_id WHERE 1 = 1"
            walked_params = ()
            bounded = f"pulsestats_players FORCE INDEX ({index}) WHERE 1 = 1" + "".join(
                f" AND {column} {operator} %s" for operator, _ in span)
            bounded_params = tuple(value for _, value in span)
        offline = (" AND (SELECT COUNT(*) FROM pulsestats_player_sessions s8 WHERE s8.player_id = e.id "
                   "AND s8.disconnected_at IS NULL) = 0") if online_first_on is not None else ""
        # the bound: the key `bound` entries in; the far end of the range when it holds fewer (MIN/MAX: a value).
        # An entry there without a value (a stat from its lowest, more players without it than the bound) is NULL:
        # the range is empty, and the page is read as before rather than walked to the far end
        near_side = ">=" if descending else "<="
        edge = self.db.fetch_one(
            f"SELECT COUNT(*) AS found, {'MIN' if descending else 'MAX'}(walk.k) AS edge FROM ("
            f"SELECT STRAIGHT_JOIN {key} AS k FROM (SELECT CASE WHEN (SELECT 1 FROM {bounded} "
            f"ORDER BY {column} {direction} LIMIT 1 OFFSET %s) IS NULL THEN (SELECT {'MIN' if descending else 'MAX'}"
            f"({column}) FROM {bounded}) ELSE (SELECT {column} FROM {bounded} ORDER BY {column} {direction} "
            f"LIMIT 1 OFFSET %s) END AS b) bound JOIN {walked} "
            f"AND {key} {near_side} bound.b AND {where}{offline} ORDER BY {key} {direction} LIMIT %s) walk",
            (*bounded_params, bound, *bounded_params, *bounded_params, bound, *walked_params, *params, wanted))
        if not edge or int(edge["found"]) < wanted:
            return None
        if online_first_on is not None:
            return (f"SELECT STRAIGHT_JOIN e.id FROM (SELECT STRAIGHT_JOIN e.id AS id FROM {walked} "
                    f"AND {key} {near_side} %s AND {where} UNION SELECT DISTINCT s.player_id AS id "
                    f"FROM pulsestats_player_sessions s WHERE s.server_id = %s AND s.disconnected_at IS NULL) near "
                    f"JOIN pulsestats_entities e ON e.id = near.id JOIN pulsestats_players p ON p.entity_id = e.id "
                    f"WHERE {where} ORDER BY {order}, e.id LIMIT %s OFFSET %s",
                    (*walked_params, edge["edge"], *params, online_first_on, *params, limit, offset))
        return (f"SELECT STRAIGHT_JOIN e.id FROM {walked} AND {key} {near_side} %s AND {where} "
                f"ORDER BY {order}, e.id LIMIT %s OFFSET %s",
                (*walked_params, edge["edge"], *params, limit, offset))

    def search_players(self, player_type_ids: Collection[int], name: str | None = None, steam64: str | None = None,
                       include_hidden: bool = False, limit: int = 80, ip: str | None = None) -> list[dict[str, Any]]:
        """
        The players of several servers at once whose name or SteamID matches: the global search (the panel's
        search box in the header, GET /api/players/search). One player type per server, so `player_type_ids` is
        "which servers". Each row carries `match_rank`: 0 an exact match (the SteamID, or the whole name), 1 a
        name that starts with the text, 2 one that only contains it. Newest `last_seen` first within a rank.

        It is a public page's query, so it is bounded however big the players table grows (#410):

        - a SteamID (`steam64`, already converted from whatever spelling was typed) is `e.target_name = ?` per
          type: one probe of uq_entity (type_id, target_name) each, never a scan;
        - a name is read **prefix first**: `current_name LIKE 'abc%'` is a range of idx_players_name, while
          `'%abc%'` cannot use any index. Only when the prefix matches leave room under `limit` is the
          contains-search run, for what is left - and with its ORDER BY last_seen DESC it can walk
          idx_players_last_seen and stop at the limit instead of sorting every match.

        - the names a player used before (pulsestats_player_changes, #778) only fill what the current names left
          under `limit`, as `match_rank` 3 with the old name that matched in `matched_value`. The value has no
          index a case-blind search could use, so it is one probe of uq_player_change per player read down
          idx_players_last_seen, stopping at the limit like the contains-search.
        - `ip` (the caller decides who may search addresses, and that the text is one) is the start of an address:
          the player's current one (idx_players_current_ip) or any they had (idx_player_change_value), both index
          ranges. It is read first, as `match_rank` 0 for the whole address and 1 for its start, with the address
          that matched in `matched_value` and `matched_on` "ip".

        Without `include_hidden` a `hide_profile` player is not found, exactly as list_players() leaves them
        out. What was typed is a parameter with its LIKE wildcards escaped: "x_x" is those three characters.
        """
        type_ids = [int(type_id) for type_id in player_type_ids]
        if not type_ids or (not name and not steam64 and not ip):
            return []
        columns = ("SELECT e.id, e.server_id, e.type_id, e.target_name, e.data, p.current_name, p.last_seen, "
                   "p.hide_rank, p.hide_profile")
        base = (f"FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id "
                f"WHERE e.type_id IN ({_placeholders(type_ids)})")
        privacy = "" if include_hidden else " AND p.hide_profile = 0"
        rows: list[dict[str, Any]] = []
        if ip:
            address = _like_prefix(str(ip))
            history = ("SELECT pc.changed_value FROM pulsestats_player_changes pc WHERE pc.player_id = e.id "
                       f"AND pc.changed_key = 'ip' AND pc.changed_value LIKE %s ESCAPE '{_LIKE_ESCAPE}'")
            rows += self.db.fetch_all(
                f"{columns}, CASE WHEN p.current_ip = %s OR EXISTS(SELECT 1 FROM pulsestats_player_changes pc3 "
                f"WHERE pc3.player_id = e.id AND pc3.changed_key = 'ip' AND pc3.changed_value = %s) "
                f"THEN 0 ELSE 1 END AS match_rank, 'ip' AS matched_on, "
                f"CASE WHEN p.current_ip LIKE %s ESCAPE '{_LIKE_ESCAPE}' THEN p.current_ip "
                f"ELSE ({history} ORDER BY pc.last_seen DESC LIMIT 1) END AS matched_value {base} "
                f"AND e.id IN (SELECT p2.entity_id FROM pulsestats_players p2 "
                f"WHERE p2.current_ip LIKE %s ESCAPE '{_LIKE_ESCAPE}' "
                f"UNION SELECT pc2.player_id FROM pulsestats_player_changes pc2 WHERE pc2.changed_key = 'ip' "
                f"AND pc2.changed_value LIKE %s ESCAPE '{_LIKE_ESCAPE}'){privacy} "
                f"ORDER BY match_rank, p.last_seen DESC, e.id LIMIT %s",
                (str(ip), str(ip), address, address, *type_ids, address, address, int(limit)))
        if steam64:
            rows += self.db.fetch_all(
                f"{columns}, 0 AS match_rank {base} AND e.target_name = %s{privacy} "
                f"ORDER BY p.last_seen DESC, e.id LIMIT %s",
                (*type_ids, str(steam64), int(limit)))
        # a bare account id (#: "301015813") is a SteamID and maybe a name too: both are read, the SteamID first
        if name and len(rows) < int(limit):
            text = str(name)
            prefix, anywhere = _like_prefix(text), _like_anywhere(text)
            rows += self.db.fetch_all(
                f"{columns}, CASE WHEN p.current_name = %s THEN 0 ELSE 1 END AS match_rank {base} "
                f"AND p.current_name LIKE %s ESCAPE '{_LIKE_ESCAPE}'{privacy} "
                f"ORDER BY match_rank, p.last_seen DESC, e.id LIMIT %s",
                (text, *type_ids, prefix, int(limit) - len(rows)))
            if len(rows) < int(limit):
                rows += self.db.fetch_all(
                    f"{columns}, 2 AS match_rank {base} "
                    f"AND p.current_name LIKE %s ESCAPE '{_LIKE_ESCAPE}' "
                    f"AND p.current_name NOT LIKE %s ESCAPE '{_LIKE_ESCAPE}'{privacy} "
                    f"ORDER BY p.last_seen DESC, e.id LIMIT %s",
                    (*type_ids, anywhere, prefix, int(limit) - len(rows)))
            if len(rows) < int(limit):
                # an old name (#778), with a binary collation: LOWER() makes it as case-blind as current_name
                alias = ("SELECT pc.changed_value FROM pulsestats_player_changes pc WHERE pc.player_id = e.id "
                         f"AND pc.changed_key = 'name' AND LOWER(pc.changed_value) LIKE LOWER(%s) "
                         f"ESCAPE '{_LIKE_ESCAPE}'")
                rows += self.db.fetch_all(
                    f"{columns}, 3 AS match_rank, 'old_name' AS matched_on, "
                    f"({alias} ORDER BY pc.last_seen DESC LIMIT 1) AS matched_value {base} "
                    f"AND p.current_name NOT LIKE %s ESCAPE '{_LIKE_ESCAPE}' AND EXISTS({alias}){privacy} "
                    f"ORDER BY p.last_seen DESC, e.id LIMIT %s",
                    (anywhere, *type_ids, anywhere, anywhere, int(limit) - len(rows)))
        # an address and a name can both find the same player: they are one row, the better match
        best: dict[Any, dict[str, Any]] = {}
        for row in rows:
            kept = best.get(row["id"])
            if kept is None or int(row.get("match_rank") or 0) < int(kept.get("match_rank") or 0):
                best[row["id"]] = row
        rows = list(best.values())
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows

    def player_position(self, server_id: int, player_type_id: int, entity_id: int, stat_id: int, column: str,
                        descending: bool = True, include_hidden: bool = False, info_id: int | None = None,
                        info_value: str | None = None, rules: RankingRules | None = None) -> int | None:
        """
        How many players come before `entity_id` in list_players() ranked by one stat, with no search - the
        order of that listing: a value first, best first, ties by id (#342). "Go to page" turns it into the offset
        of the page that holds them. None when they are not one of those players.
        """
        if column not in _VALUE_COLUMNS:
            raise ValueError(f"Cannot rank by {column!r}")
        conditions = ["e.server_id = %s", "e.type_id = %s"]
        params: list[Any] = [int(server_id), int(player_type_id)]
        if not include_hidden:
            conditions.append("p.hide_profile = 0 AND p.hide_rank = 0")
        if info_id is not None and info_value is not None:
            conditions.append("EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
                              "AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s)")
            params += [int(info_id), str(info_value)]
        # the listing's own rules (list_players): a player it leaves out has no place in it
        ruled, ruled_params = (rules or RankingRules()).clause()
        if ruled:
            conditions.append(ruled.removeprefix("AND ").strip())
            params += ruled_params
        where = " AND ".join(conditions)
        base = (f"FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id "
                f"LEFT JOIN pulsestats_stat_values sv ON sv.entity_id = e.id AND sv.stat_id = %s WHERE {where}")
        target = self.db.fetch_one(f"SELECT e.id, sv.{column} AS value {base} AND e.id = %s",
                                   (int(stat_id), *params, int(entity_id)))
        if not target:
            return None
        value = target["value"]
        if value is None:
            ahead, ahead_params = f"(sv.{column} IS NOT NULL OR e.id < %s)", [int(entity_id)]
        else:
            better = ">" if descending else "<"
            ahead = f"sv.{column} IS NOT NULL AND (sv.{column} {better} %s OR (sv.{column} = %s AND e.id < %s))"
            ahead_params = [value, value, int(entity_id)]
        row = self.db.fetch_one(f"SELECT COUNT(*) AS ahead {base} AND {ahead}",
                                (int(stat_id), *params, *ahead_params))
        return int(row["ahead"]) if row else 0

    def players_per_info_value(self, info_id: int, values: Collection[str] | None = None) -> dict[str, int]:
        """
        How many players hold each value of one info: `{"FR": 31, "DE": 12}` for their country info.

        This is what makes a country something to look at rather than an empty row. A country has no stat of
        its own - nothing in a game ever increments one - so its content is its people, and their number is
        what the listing of countries ranks by. `values` narrows it to the codes on the page being drawn.
        """
        conditions = ["iv.info_id = %s"]
        params: list[Any] = [int(info_id)]
        if values is not None:
            if not values:
                return {}
            conditions.append(f"iv.value_key IN ({_placeholders(values)})")
            params += [str(value) for value in values]
        # by value_key (migration 020): counted from its index, see core.Repository.holders_stat_totals
        rows = self.db.fetch_all(
            f"SELECT iv.value_key AS value, COUNT(*) AS players "
            f"FROM pulsestats_info_values iv WHERE {' AND '.join(conditions)} "
            f"GROUP BY iv.value_key", params)
        return {str(row["value"]): int(row["players"]) for row in rows if row["value"] is not None}

    def holders_stat_totals(self, info_id: int, stat_ids: Collection[int],
                            values: Collection[str] | None = None) -> dict[str, dict[int, dict[str, Any]]]:
        """What the players holding each value of one info did together (core.Repository.holders_stat_totals)."""
        return holders_stat_totals(self.db, info_id, stat_ids, values)

    def info_holder_ids(self, info_id: int, value: str) -> list[int]:
        """
        The ids of the entities holding `value` in one info: the members of a group (#385), a country's players.
        What a group's page reads its members' history, days and stat changes with, as one entity of them all.
        """
        rows = self.db.fetch_all(
            "SELECT iv.entity_id FROM pulsestats_info_values iv "
            "WHERE iv.info_id = %s AND iv.value_key = %s", (int(info_id), str(value)))      # idx_info_values_key
        return [int(row["entity_id"]) for row in rows]

    def get_player(self, entity_id: int) -> dict[str, Any] | None:
        return self.db.fetch_one(
            "SELECT e.id, e.target_name, e.server_id, e.created_at, e.updated_at, p.current_name, p.current_ip, "
            "p.first_joined, p.last_seen, p.hide_rank, p.hide_profile "
            "FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id WHERE e.id = %s",
            (entity_id,),
        )

    def player_sessions(self, player_id: int, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT id, server_id, connected_at, disconnected_at, last_seen, state, session_seconds, session_stats, "
            "identified_by "
            "FROM pulsestats_player_sessions WHERE player_id = %s ORDER BY connected_at DESC LIMIT %s OFFSET %s",
            (player_id, int(limit), int(offset)),
        )
        for row in rows:
            row["session_seconds"] = json_loads_maybe(row["session_seconds"], {})
            row["session_stats"] = json_loads_maybe(row["session_stats"], None)
        return rows

    def sessions_period_gains(self, session_ids: Collection[int], kind: str) -> dict[int, dict[int, float]]:
        """
        session id -> stat id -> what the player gained in the periods of `kind` that overlap it: what a visit did when
        its own row does not say (session_stats is NULL). A period two visits fell in counts in both.
        """
        if not session_ids:
            return {}
        rows = self.db.fetch_all(
            # the join order of session_stat_trends, for the reason given there
            f"SELECT STRAIGHT_JOIN s.id, ps.stat_id, SUM(ps.value) AS value FROM pulsestats_player_sessions s "
            f"JOIN pulsestats_periods p ON p.server_id = s.server_id AND p.kind = %s "
            f"  AND (p.ended_at IS NULL OR p.ended_at >= s.connected_at) "
            f"  AND p.started_at <= COALESCE(s.disconnected_at, UTC_TIMESTAMP()) "
            f"JOIN pulsestats_period_stats ps ON ps.period_id = p.id AND ps.entity_id = s.player_id "
            f"WHERE s.id IN ({_placeholders(session_ids)}) GROUP BY s.id, ps.stat_id",
            (kind, *(int(one) for one in session_ids)),
        )
        gains: dict[int, dict[int, float]] = {}
        for row in rows:
            gains.setdefault(int(row["id"]), {})[int(row["stat_id"])] = float(row["value"] or 0.0)
        return gains

    def sessions_scopes(self, session_ids: Collection[int], kind: str) -> dict[int, list[dict[str, Any]]]:
        """
        session id -> what the periods of `kind` the player played in during it were about, the first one first: the
        maps of a visit ({"target_name", "type_id"}). A map played twice in one visit is there once.
        """
        if not session_ids:
            return {}
        rows = self.db.fetch_all(
            # the join order of session_stat_trends, for the reason given there
            "SELECT STRAIGHT_JOIN s.id, e.target_name, e.type_id, MIN(p.started_at) AS started_at "
            "FROM pulsestats_player_sessions s JOIN pulsestats_periods p ON p.server_id = s.server_id AND p.kind = %s "
            "  AND (p.ended_at IS NULL OR p.ended_at > s.connected_at) "
            "  AND p.started_at <= COALESCE(s.disconnected_at, UTC_TIMESTAMP()) "
            "JOIN pulsestats_period_players pp ON pp.period_id = p.id AND pp.player_id = s.player_id "
            "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            f"WHERE s.id IN ({_placeholders(session_ids)}) GROUP BY s.id, e.target_name, e.type_id "
            "ORDER BY started_at, e.target_name",
            (kind, *(int(one) for one in session_ids)),
        )
        scopes: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            scopes.setdefault(int(row["id"]), []).append({"target_name": row["target_name"],
                                                          "type_id": int(row["type_id"])})
        return scopes

    def player_stat_changes(self, server_id: int, player_id: int, stat_id: int, limit: int = 50, offset: int = 0,
                            reason: str | None = None, with_total: bool = True, *, since: datetime | None = None,
                            until: datetime | None = None, direction: str | None = None,
                            period_ids: Collection[int] | None = None,
                            order: str = "newest") -> tuple[list[dict[str, Any]], int]:
        """
        The main stat's log of one player (#363), newest first, optionally of one reason. `player_id` may be a
        list of them: the members of a group (#385), every row then saying whose it is (`entity_id`).
        `with_total=False` skips the COUNT(*) (the total is then 0): a group's page takes it from its reasons.
        The search (#500): `since`/`until` a time range, `period_ids` the periods the changes are stored with
        (never empty), `direction` gained or lost, `order` one of STAT_CHANGE_LOG_ORDERS.
        """
        ids = _entity_ids(player_id)
        if not ids:
            return [], 0
        if order not in STAT_CHANGE_LOG_ORDERS:
            raise ValueError(f"Cannot order by {order!r}")
        condition, params = _stat_change_condition(server_id, ids, stat_id, reason, since, until, direction,
                                                   period_ids)
        rows = self.db.fetch_all(
            f"SELECT id, entity_id, reason, delta, value, changed_at, period_id FROM pulsestats_stat_changes "
            f"WHERE {condition} "
            f"ORDER BY {STAT_CHANGE_LOG_ORDERS[order]} LIMIT %s OFFSET %s", (*params, int(limit), int(offset)))
        if not with_total:
            return rows, 0
        row = self.db.fetch_one(f"SELECT COUNT(*) AS n FROM pulsestats_stat_changes WHERE {condition}", tuple(params))
        return rows, int(row["n"]) if row else 0

    def periods_by_ids(self, ids: Collection[int]) -> dict[int, dict[str, Any]]:
        """period id -> {id, kind, parent_id, started_at, ended_at, scope_target_name}: the periods of some stat changes."""
        wanted = sorted({int(one) for one in ids if one is not None})
        if not wanted:
            return {}
        rows = self.db.fetch_all(
            f"SELECT p.id, p.kind, p.parent_id, p.started_at, p.ended_at, e.target_name AS scope_target_name "
            f"FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            f"WHERE p.id IN ({_placeholders(wanted)})", tuple(wanted))
        return {int(row["id"]): row for row in rows}

    def period_family_ids(self, period_id: int | Collection[int]) -> list[int]:
        """A period (or several) and every period inside it, however deep: a map and its rounds."""
        found = [int(period_id)] if isinstance(period_id, int) else [int(one) for one in period_id]
        if not found:
            return []
        inside = found
        while inside:
            rows = self.db.fetch_all(
                f"SELECT id FROM pulsestats_periods WHERE parent_id IN ({_placeholders(inside)})", tuple(inside))
            inside = [int(row["id"]) for row in rows]
            found = found + inside
        return found

    def stat_change_ranking(self, server_id: int, stat_id: int, reason: str | None, type_id: int, order: str = "total",
                            limit: int = 50, offset: int = 0, entity_ids: Collection[int] | None = None,
                            exclude_hidden_players: bool = True, since: datetime | None = None,
                            until: datetime | None = None,
                            period_ids: Collection[int] | None = None) -> tuple[list[dict[str, Any]], int]:
        """
        The entities of one type ranked by what one reason did to their main stat (#363): who got the most skill
        from a kill, which weapon the most kills from a headshot. `order` is total, gained, lost or changes;
        `entity_ids` narrows it to a group's members, `period_ids` to the changes stored with those periods.
        `reason` None is every reason: the whole change, who gained the most on a map.
        """
        if order not in ("total", "gained", "lost", "changes"):
            raise ValueError(f"Cannot rank by {order!r}")
        if entity_ids is not None and not entity_ids:
            return [], 0
        conditions = "sc.server_id = %s AND sc.stat_id = %s"
        params: list[Any] = [int(server_id), int(stat_id)]
        if reason is not None:
            conditions += " AND sc.reason = %s"
            params.append(reason)
        if entity_ids is not None:
            ids = [int(one) for one in entity_ids]
            conditions += f" AND sc.entity_id IN ({_placeholders(ids)})"
            params += ids
        if since is not None:
            conditions += " AND sc.changed_at >= %s"
            params.append(since)
        if until is not None:
            conditions += " AND sc.changed_at < %s"
            params.append(until)
        if period_ids is not None:
            conditions += f" AND sc.period_id IN ({_placeholders(period_ids)})"
            params += period_ids
        visibility = _RANK_VISIBILITY if exclude_hidden_players else ""
        # nothing narrows it: the log is read from one end to the other. Left to itself, the database looks each change
        # up from an index, millions of them, for several times as long (MariaDB 10.11, 28/12/2026)
        whole = reason is None and entity_ids is None and since is None and until is None and period_ids is None
        table = "pulsestats_stat_changes sc" + (" FORCE INDEX (PRIMARY)" if whole else "")
        # added up first, then who they are: the joins are per entity, not per change. Counted in the same pass.
        ranked = (
            "SELECT g.entity_id, g.total, g.gained, g.lost, g.changes, COUNT(*) OVER () AS ranked FROM ("
            "  SELECT sc.entity_id, SUM(sc.delta) AS total, "
            "  SUM(CASE WHEN sc.delta > 0 THEN sc.delta ELSE 0 END) AS gained, "
            "  SUM(CASE WHEN sc.delta < 0 THEN -sc.delta ELSE 0 END) AS lost, COUNT(*) AS changes "
            f"  FROM {table} WHERE {conditions} GROUP BY sc.entity_id) g "
            "JOIN pulsestats_entities e ON e.id = g.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id WHERE e.type_id = %s {visibility}")
        params.append(int(type_id))
        rows = self.db.fetch_all(f"{ranked}ORDER BY g.{order} DESC, g.entity_id LIMIT %s OFFSET %s",
                                 (*params, int(limit), int(offset)))
        if not rows and offset:                  # a page past the end has no row to say how many there are
            return [], len(self.db.fetch_all(ranked, tuple(params)))
        total = int(rows[0]["ranked"]) if rows else 0
        for row in rows:
            del row["ranked"]
        return rows, total

    def player_stat_change_reasons(self, server_id: int, player_id: int, stat_id: int, *,
                                   since: datetime | None = None, until: datetime | None = None,
                                   direction: str | None = None,
                                   period_ids: Collection[int] | None = None) -> list[dict[str, Any]]:
        """
        What each reason added up to, for one player's main stat (#363) - or a group's members' (#385) - within
        the same search as the log (#500): a time range, a period, gains or losses only.
        """
        ids = _entity_ids(player_id)
        if not ids:
            return []
        condition, params = _stat_change_condition(server_id, ids, stat_id, None, since, until, direction, period_ids)
        return self.db.fetch_all(
            "SELECT reason, SUM(delta) AS total, COUNT(*) AS changes, "
            "SUM(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS gained, "
            "SUM(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS lost "
            f"FROM pulsestats_stat_changes WHERE {condition} GROUP BY reason ORDER BY SUM(delta) DESC", tuple(params))

    def count_player_sessions(self, player_id: int) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS n FROM pulsestats_player_sessions WHERE player_id = %s",
                                (int(player_id),))
        return int(row["n"]) if row else 0

    def player_changes(self, player_id: int, key: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        condition = "player_id = %s"
        params: list[Any] = [player_id]
        if key in ("ip", "name"):
            condition += " AND changed_key = %s"
            params.append(key)
        return self.db.fetch_all(
            f"SELECT changed_key, changed_value, first_seen, last_seen, times_used FROM pulsestats_player_changes "
            f"WHERE {condition} ORDER BY last_seen DESC LIMIT %s",
            (*params, int(limit)),
        )

    def player_playtime_seconds(self, player_id: int) -> dict[str, int]:
        """Sum of the session_seconds JSON of every closed session ({"total": .., "active": .., ...})."""
        rows = self.db.fetch_all(
            "SELECT session_seconds FROM pulsestats_player_sessions "
            "WHERE player_id = %s AND session_seconds IS NOT NULL",
            (player_id,),
        )
        totals: dict[str, int] = {}
        for row in rows:
            for key, value in (json_loads_maybe(row["session_seconds"], {}) or {}).items():
                if isinstance(value, (int, float)):
                    totals[key] = totals.get(key, 0) + int(value)
        return totals

    def holders_playtime(self, info_id: int, value: str) -> int:
        """The seconds of every closed session of the players whose `info_id` holds `value`: a country's (#330)."""
        row = self.db.fetch_one(
            "SELECT SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(s.session_seconds, '$.total')) AS UNSIGNED), 0)) "
            "AS playtime FROM pulsestats_player_sessions s "
            "JOIN pulsestats_info_values iv ON iv.entity_id = s.player_id "
            "WHERE iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s",
            (int(info_id), str(value)),
        )
        return int(row["playtime"] or 0) if row else 0

    def players_day_activity(self, player_ids: Collection[int], start: datetime,
                             end: datetime) -> dict[int, dict[str, int]]:
        """
        player_id -> {"playtime", "active_playtime", "sessions"} of the closed sessions inside [start, end): a
        day's own playtime, for a page of the day ranking in one query. A session that crossed either end counts
        the share of its seconds that fell inside, by how much of its length did.
        """
        if not player_ids:
            return {}
        rows = self.db.fetch_all(
            "SELECT player_id, connected_at, disconnected_at, "
            "COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.total')) AS UNSIGNED), 0) AS total, "
            "COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) AS UNSIGNED), 0) AS active "
            f"FROM pulsestats_player_sessions WHERE player_id IN ({_placeholders(player_ids)}) "
            "AND disconnected_at IS NOT NULL AND connected_at < %s AND disconnected_at >= %s",
            (*(int(one) for one in player_ids), end, start),
        )
        return day_activity(rows, start, end)

    def players_active_since(self, player_ids: Collection[int], since: datetime) -> dict[int, int]:
        """player_id -> the seconds they were PLAYING (not AFK, not spectating) in the closed sessions they began since
        then: a ranking table's "active playtime" bar (data.ranking_bars), for a page in one query."""
        if not player_ids:
            return {}
        rows = self.db.fetch_all(
            "SELECT player_id, SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) "
            "AS UNSIGNED), 0)) AS active FROM pulsestats_player_sessions "
            f"WHERE player_id IN ({_placeholders(player_ids)}) AND connected_at >= %s GROUP BY player_id",
            (*(int(one) for one in player_ids), since),
        )
        return {int(row["player_id"]): int(row["active"] or 0) for row in rows}

    def holders_active_since(self, info_id: int, values: Collection[str], since: datetime) -> dict[str, int]:
        """
        A group's value (a clan's, a country's) -> the seconds its members were PLAYING in the closed sessions they
        began since then: the members' "active playtime" bar of a group's table, for a page in one query.
        """
        if not values:
            return {}
        rows = self.db.fetch_all(
            "SELECT iv.value_key AS holder, SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(s.session_seconds, "
            "'$.active')) AS UNSIGNED), 0)) AS active FROM pulsestats_info_values iv "
            "JOIN pulsestats_player_sessions s ON s.player_id = iv.entity_id AND s.connected_at >= %s "
            f"WHERE iv.info_id = %s AND iv.value_key IN ({_placeholders(values)}) GROUP BY iv.value_key",
            (since, int(info_id), *(str(one) for one in values)),
        )
        return {str(row["holder"]): int(row["active"] or 0) for row in rows if row["holder"] is not None}

    def players_activity(self, player_ids: Collection[int], days: int = 14) -> dict[int, dict[str, int]]:
        """
        player_id -> {"playtime": seconds of every closed session, "active_days": the distinct days of the last
        `days` they connected on}, for a whole listing page in one query (#296). A day only a session opened without
        Steam's word (#737, `identified_by` set) was on is not one of theirs: that may have been somebody else.
        """
        if not player_ids:
            return {}
        since = utcnow() - timedelta(days=int(days))
        rows = self.db.fetch_all(
            "SELECT player_id, "
            "SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.total')) AS UNSIGNED), 0)) AS playtime, "
            "SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) AS UNSIGNED), 0)) "
            "AS active_playtime, "
            "COUNT(DISTINCT CASE WHEN connected_at >= %s AND identified_by IS NULL THEN DATE(connected_at) END) "
            "AS active_days "
            f"FROM pulsestats_player_sessions WHERE player_id IN ({_placeholders(player_ids)}) GROUP BY player_id",
            (since, *(int(one) for one in player_ids)),
        )
        return {int(row["player_id"]): {"playtime": int(row["playtime"] or 0),
                                        "active_playtime": int(row["active_playtime"] or 0),
                                        "active_days": int(row["active_days"] or 0)}
                for row in rows}

    def players_playtimes(self, player_type_id: int) -> list[dict[str, Any]]:
        """
        [{id, playtime, active_playtime}] of every player of a server: the seconds of their closed sessions (#315), as
        players_activity() counts them, 0 without one. It reads every session (listings.playtime_order keeps it).
        """
        return self.db.fetch_all(
            "SELECT e.id, COALESCE(t.playtime, 0) AS playtime, COALESCE(t.active_playtime, 0) AS active_playtime "
            "FROM pulsestats_entities e LEFT JOIN (SELECT player_id, "
            "SUM(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.total')) AS UNSIGNED)) AS playtime, "
            "SUM(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) AS UNSIGNED)) AS active_playtime "
            "FROM pulsestats_player_sessions GROUP BY player_id) t ON t.player_id = e.id WHERE e.type_id = %s",
            (int(player_type_id),))

    def online_players(self, server_id: int) -> list[dict[str, Any]]:
        """The open sessions of a server: the fallback for a daemon that is not connected to the server."""
        return self.db.fetch_all(
            "SELECT e.target_name, p.current_name, p.hide_rank, p.hide_profile, s.connected_at, s.state, s.last_seen "
            "FROM pulsestats_player_sessions s "
            "JOIN pulsestats_entities e ON e.id = s.player_id "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            "WHERE s.server_id = %s AND s.disconnected_at IS NULL ORDER BY s.connected_at",
            (server_id,),
        )

    def player_activity(self, player_id: int, days: int = 14) -> list[dict[str, Any]]:
        """
        One player's seconds played per day, oldest first, with the quiet days in it (#245).

        The days with nothing are part of the answer - "they stopped coming on Thursdays" is the shape of a
        chart with gaps in it - so the buckets are built here and the query only fills them.

        The sum is done in Python rather than in SQL because `session_seconds` is a JSON column and the
        daemon supports MySQL 8 *and* MariaDB, whose JSON functions are not the same; a player's sessions over
        a fortnight are a few dozen rows, which is not worth a portability problem. A session that is still
        open has no `session_seconds` yet (it is written on disconnect), so the sitting somebody is in right
        now is not here - the same thing their total playtime does, and for the same reason.

        A session is counted on the day it STARTED. Splitting one across midnight would be more accurate and
        less true: an evening that runs to half past one is one evening, and that is what the bar says.
        """
        days = max(1, int(days))
        today = utcnow().date()
        buckets: dict[Any, int] = {today - timedelta(days=offset): 0 for offset in range(days)}
        rows = self.db.fetch_all(
            "SELECT connected_at, session_seconds FROM pulsestats_player_sessions "
            "WHERE player_id = %s AND session_seconds IS NOT NULL AND connected_at >= %s",
            (player_id, today - timedelta(days=days - 1)),
        )
        for row in rows:
            started = row["connected_at"]
            key = started.date() if hasattr(started, "date") else started
            if key not in buckets:
                continue
            seconds = (json_loads_maybe(row["session_seconds"], {}) or {}).get("total")
            if isinstance(seconds, (int, float)):
                buckets[key] += int(seconds)
        return [{"day": day.isoformat(), "seconds": buckets[day]} for day in sorted(buckets)]

    def activity(self, server_id: int, days: int = 14) -> list[dict[str, Any]]:
        """Sessions and distinct players per day, for the dashboard chart."""
        return self.db.fetch_all(
            "SELECT DATE(connected_at) AS day, COUNT(*) AS sessions, COUNT(DISTINCT player_id) AS players "
            "FROM pulsestats_player_sessions "
            "WHERE server_id = %s AND connected_at >= (UTC_DATE() - INTERVAL %s DAY) "
            "GROUP BY DATE(connected_at) ORDER BY day",
            (server_id, int(days)),
        )

    # ==================================================================================
    # Periods and awards
    # ==================================================================================
    def list_periods(self, server_id: int, kind: str | None = None, only_closed: bool = False,
                     limit: int = 50, offset: int = 0, only_open: bool = False,
                     since: datetime | None = None, until: datetime | None = None,
                     parent_id: int | None = None, roots_only: bool = False,
                     scope: str | None = None) -> tuple[list[dict[str, Any]], int]:
        """
        One page of a server's periods, newest first.

        `parent_id` narrows it to the sub-periods of one period - the maps played during a day, the days of a
        week - which is how the panel walks the nesting one level at a time instead of fetching a whole tree
        nobody has expanded. `roots_only` is the other end of the same walk: the periods that are inside nothing
        else, which is where the tree starts (without it a week, its days and its maps would all be listed at
        the top level, and then again under each other).

        `scope` is what the periods were about, by name: every map period played on ze_mako.
        """
        conditions, params = ["p.server_id = %s"], [server_id]
        if kind:
            conditions.append("p.kind = %s")
            params.append(kind)
        if scope:
            conditions.append("p.scope_entity_id IN (SELECT id FROM pulsestats_entities WHERE target_name = %s)")
            params.append(scope)
        if parent_id is not None:
            conditions.append("p.parent_id = %s")
            params.append(int(parent_id))
        elif roots_only:
            conditions.append("p.parent_id IS NULL")
        if only_closed:
            conditions.append("p.ended_at IS NOT NULL")
        if only_open:
            conditions.append("p.ended_at IS NULL")
        if since is not None:
            conditions.append("p.started_at >= %s")
            params.append(since)
        if until is not None:
            conditions.append("p.started_at <= %s")
            params.append(until)
        where = " AND ".join(conditions)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total FROM pulsestats_periods p WHERE {where}", params)
        rows = self.db.fetch_all(
            f"SELECT p.id, p.kind, p.parent_id, p.scope_entity_id, p.started_at, p.ended_at, p.data, "
            f"e.target_name AS scope_target_name, "
            f"(SELECT COUNT(*) FROM pulsestats_period_players pp WHERE pp.period_id = p.id) AS players_count, "
            f"(SELECT COUNT(*) FROM pulsestats_awards a WHERE a.period_id = p.id) AS awards_count, "
            f"(SELECT COUNT(*) FROM pulsestats_periods c WHERE c.parent_id = p.id) AS children_count "
            f"FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            f"WHERE {where} ORDER BY p.started_at DESC, p.id DESC LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows, int(total["total"]) if total else 0

    def period_scopes(self, server_id: int, kind: str, search: str | None = None,
                      limit: int = 200) -> list[dict[str, Any]]:
        """
        What the periods of one kind were about - the maps a map period was played on - each with how many periods
        it had and when the last one started, the most recent first: what a "which map" search offers.
        """
        conditions, params = ["p.server_id = %s", "p.kind = %s"], [server_id, kind]
        if search:
            conditions.append("e.target_name LIKE %s")
            params.append(f"%{search}%")
        return self.db.fetch_all(
            "SELECT e.target_name, COUNT(*) AS periods, MAX(p.started_at) AS last_started_at "
            "FROM pulsestats_periods p JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            f"WHERE {' AND '.join(conditions)} GROUP BY e.target_name ORDER BY last_started_at DESC LIMIT %s",
            (*params, int(limit)),
        )

    def scope_periods(self, server_id: int, kind: str, scope: str, limit: int = 1000) -> list[dict[str, Any]]:
        """Every period of a kind that was about one thing - each time ze_mako was played - the newest first."""
        return self.db.fetch_all(
            "SELECT p.id, p.started_at, p.ended_at FROM pulsestats_periods p "
            "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE p.server_id = %s AND p.kind = %s AND e.target_name = %s "
            "ORDER BY p.started_at DESC, p.id DESC LIMIT %s",
            (server_id, kind, scope, int(limit)),
        )

    def get_period(self, period_id: int) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT p.id, p.server_id, p.kind, p.parent_id, p.scope_entity_id, p.started_at, p.ended_at, p.data, "
            "e.target_name AS scope_target_name "
            "FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id WHERE p.id = %s",
            (period_id,),
        )
        if row:
            row["data"] = json_loads_maybe(row["data"], {})
        return row

    def period_stats(self, period_id: int, stat_ids: list[int] | None = None, limit: int = 200,
                     type_id: int | None = None, exclude_hidden_players: bool = False,
                     per_stat: int | None = None) -> list[dict[str, Any]]:
        """
        The counters of a closed period, biggest first. The filters are in the SQL, before the LIMIT: filtering
        the top `limit` rows afterwards would leave a small type (maps) out behind the players' counters.

        `entity_data` is the entity's `data`, where its picture lives (a player's Steam avatar): the period page
        draws it beside every counter (#213).

        `per_stat`: the best of each stat instead of the biggest of all, where a damage stat leaves no room for the
        others. Each row then says how many entities moved its stat and what they came to (`stat_count`, `stat_total`).
        """
        conditions, params = ["ps.period_id = %s"], [period_id]
        if stat_ids:
            conditions.append(f"ps.stat_id IN ({_placeholders(stat_ids)})")
            params.extend(int(stat_id) for stat_id in stat_ids)
        if type_id is not None:
            conditions.append("e.type_id = %s")
            params.append(type_id)
        where = " AND ".join(conditions)
        source = (f"FROM pulsestats_period_stats ps JOIN pulsestats_entities e ON e.id = ps.entity_id "
                  f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
                  f"WHERE {where} {_RANK_VISIBILITY if exclude_hidden_players else ''}")
        columns = ("ps.entity_id, ps.stat_id, ps.value, ps.start_value, ps.end_value, e.target_name, "
                   "e.type_id, e.data AS entity_data, p.current_name")
        if per_stat is None:
            rows = self.db.fetch_all(f"SELECT {columns} {source}ORDER BY ps.value DESC LIMIT %s", (*params, int(limit)))
        else:
            # ranked by the ids alone, and joined to the names and the JSON afterwards: a week is every player x stat
            rows = self.db.fetch_all(
                f"SELECT {columns}, best.stat_count, best.stat_total FROM ("
                f"  SELECT ps.period_id, ps.entity_id, ps.stat_id, "
                f"  ROW_NUMBER() OVER (PARTITION BY ps.stat_id ORDER BY ps.value DESC, ps.entity_id) AS place, "
                f"  COUNT(*) OVER (PARTITION BY ps.stat_id) AS stat_count, "
                f"  SUM(ps.value) OVER (PARTITION BY ps.stat_id) AS stat_total {source}"
                f") best JOIN pulsestats_period_stats ps ON ps.period_id = best.period_id "
                f"AND ps.entity_id = best.entity_id AND ps.stat_id = best.stat_id "
                f"JOIN pulsestats_entities e ON e.id = ps.entity_id LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
                f"WHERE best.place <= %s ORDER BY ps.value DESC, ps.entity_id", (*params, int(per_stat)))
        for row in rows:
            row["start_value"] = json_loads_maybe(row["start_value"])
            row["end_value"] = json_loads_maybe(row["end_value"])
        return rows

    def period_active_seconds(self, period_id: int, player_ids: Collection[int]) -> dict[int, int]:
        """player id -> the seconds they were playing in that period; not in it, one whose seconds are not known."""
        if not player_ids:
            return {}
        return {int(row["player_id"]): int(row["active_seconds"]) for row in self.db.fetch_all(
            f"SELECT player_id, active_seconds FROM pulsestats_period_players WHERE period_id = %s "
            f"AND active_seconds IS NOT NULL AND player_id IN ({_placeholders(player_ids)})",
            (int(period_id), *(int(one) for one in player_ids)))}

    def player_scope_periods(self, server_id: int, kind: str, scope_entity_id: int, player_id: int, limit: int = 10,
                             offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        """
        One page of the periods of `kind` about one entity (every time a map was played) that a player was in, newest
        first, with `active_seconds`, how long they were playing in it (NULL: not known). Only the ones whose
        details are still kept (PeriodCleanupTimeDays).
        """
        source = ("FROM pulsestats_period_players pp JOIN pulsestats_periods p ON p.id = pp.period_id "
                  "WHERE pp.player_id = %s AND p.scope_entity_id = %s AND p.server_id = %s AND p.kind = %s")
        params = (int(player_id), int(scope_entity_id), int(server_id), kind)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total {source}", params)
        rows = self.db.fetch_all(f"SELECT p.id, p.started_at, p.ended_at, p.data, pp.active_seconds {source} "
                                 f"ORDER BY p.started_at DESC, p.id DESC LIMIT %s OFFSET %s",
                                 (*params, int(limit), int(offset)))
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {}) or {}
        return rows, int(total["total"]) if total else 0

    def period_awards(self, period_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT a.award_key, a.rank_position, a.value, a.entity_id, e.target_name, e.type_id, "
            "e.data AS entity_data, p.current_name, p.hide_rank, p.hide_profile "
            "FROM pulsestats_awards a JOIN pulsestats_entities e ON e.id = a.entity_id "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            "WHERE a.period_id = %s ORDER BY a.award_key, a.rank_position",
            (period_id,),
        )

    def latest_award_podiums(self, server_id: int, periods: int = 1,
                             exclude_types: Collection[int] = ()) -> list[dict[str, Any]]:
        """
        Every award's `periods` most recent podiums, newest first: the rows of the last period that gave it,
        then the one before, and so on. Each row carries `recency` - 1 for the current holder's period, 2 for
        the one before it - so the caller can group them without re-deriving the order.

        One query answers "who holds each award, and who held it before" for the whole server. That is what a
        wall of award cards is: a page of the newest award rows would let one popular award push every other one
        off the first page, and showing only the current holder throws away the thing people actually scroll an
        award for, which is whether the same name keeps appearing.

        `DENSE_RANK` rather than a correlated subquery because the subquery could only ever pick *one* period
        per award; the window numbers all of them in the same pass. `periods=1` gives exactly what the previous
        version did.
        """
        # numbered by id, then the names and pictures of the podiums that are kept
        return self.db.fetch_all(
            "SELECT a.award_key, a.rank_position, a.value, a.entity_id, e.target_name, e.type_id, e.data, "
            "p.current_name, p.hide_rank, p.hide_profile, pe.id AS period_id, pe.kind, pe.started_at, pe.ended_at, "
            "se.target_name AS scope_target_name, ranked.recency FROM ("
            "  SELECT a.id, DENSE_RANK() OVER (PARTITION BY a.award_key "
            "    ORDER BY pe.ended_at IS NULL, pe.ended_at DESC, a.period_id DESC) AS recency "
            "  FROM pulsestats_awards a "
            "  JOIN pulsestats_periods pe ON pe.id = a.period_id "
            f"  WHERE pe.server_id = %s {_not_won_by(exclude_types)}"
            ") ranked JOIN pulsestats_awards a ON a.id = ranked.id "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            "JOIN pulsestats_entities e ON e.id = a.entity_id "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            "LEFT JOIN pulsestats_entities se ON se.id = pe.scope_entity_id "
            "WHERE ranked.recency <= %s "
            "ORDER BY a.award_key, ranked.recency, a.rank_position",
            (server_id, *exclude_types, int(periods)),
        )

    # ----------------------------------------------------------------------------------------------
    # Period types and award definitions (the panel's editor)
    # ----------------------------------------------------------------------------------------------
    # A pack's period types and awards arrive through tools/import_pack_to_defaults.py and are cloned into a
    # server; nothing but SQL could change one afterwards. These writes are that editor's half - the period
    # manager's live copy is replaced by the route, in the same request, so an edit never leaves memory and the
    # database disagreeing.
    def save_period_type(self, server_id: int, fields: Mapping[str, Any]) -> None:
        """Insert or replace one period type, by its (server, kind) UNIQUE key."""
        self.db.execute(
            "INSERT INTO pulsestats_period_types "
            "  (server_id, kind, display_name, open_event, close_event, scope_role, interval_days, level, "
            "   requires_kind, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), open_event = VALUES(open_event), "
            "  close_event = VALUES(close_event), scope_role = VALUES(scope_role), "
            "  interval_days = VALUES(interval_days), level = VALUES(level), "
            "  requires_kind = VALUES(requires_kind), is_active = VALUES(is_active)",
            (server_id, fields["kind"], fields["display_name"], fields["open_event"], fields["close_event"],
             fields["scope_role"], fields["interval_days"], fields["level"], fields.get("requires_kind"),
             1 if fields["is_active"] else 0),
        )

    def delete_period_type(self, server_id: int, kind: str) -> int:
        """
        Delete a period type and the award definitions of its kind.

        The awards go with it because `period_kind` is the only thing tying them to it - a loose string, not a
        foreign key - so leaving them behind would leave rows nothing can ever evaluate. The periods themselves
        are history and are never touched: the route refuses the delete while any of them exist.
        """
        self.db.execute("DELETE FROM pulsestats_award_definitions WHERE server_id = %s AND period_kind = %s",
                        (server_id, kind))
        return self.db.execute("DELETE FROM pulsestats_period_types WHERE server_id = %s AND kind = %s",
                               (server_id, kind))

    def count_periods_of_kind(self, server_id: int, kind: str) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS total FROM pulsestats_periods WHERE server_id = %s AND kind = %s",
                                (server_id, kind))
        return int(row["total"]) if row else 0

    def save_award_definition(self, server_id: int, entity_type_id: int, fields: Mapping[str, Any]) -> None:
        """Insert or replace one award definition, by its (server, period_kind, award_key, scope_target) key."""
        self.db.execute(
            "INSERT INTO pulsestats_award_definitions "
            "  (server_id, period_kind, award_key, display_name, description, entity_type_id, value_expression, "
            "   value_config, image, sort_order, min_value, top_n, scope_target, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), "
            "  entity_type_id = VALUES(entity_type_id), value_expression = VALUES(value_expression), "
            "  value_config = VALUES(value_config), image = VALUES(image), sort_order = VALUES(sort_order), "
            "  min_value = VALUES(min_value), top_n = VALUES(top_n), is_active = VALUES(is_active)",
            (server_id, fields["period_kind"], fields["award_key"], fields["display_name"], fields["description"],
             int(entity_type_id), fields["value_expression"],
             json.dumps(fields["value_config"]) if fields["value_config"] is not None else None,
             fields["image"], fields["sort_order"], float(fields["min_value"]), int(fields["top_n"]),
             fields["scope_target"], 1 if fields["is_active"] else 0),
        )

    def delete_award_definition(self, server_id: int, period_kind: str, award_key: str, scope_target: str) -> int:
        """
        Delete one award definition. The awards it has already given stay: `pulsestats_awards` records who won
        what and when, and that is history, not configuration.
        """
        return self.db.execute(
            "DELETE FROM pulsestats_award_definitions "
            "WHERE server_id = %s AND period_kind = %s AND award_key = %s AND scope_target = %s",
            (server_id, period_kind, award_key, scope_target),
        )

    def update_award_definition(self, server_id: int, period_kind: str, award_key: str, scope_target: str,
                                fields: Mapping[str, Any]) -> int:
        """
        Change the presentation of one award definition: its picture, its name, its description.

        Only those three. What an award *ranks* is an expression compiled by the period manager against the stat
        definitions, and editing that through a PATCH would mean re-resolving it and reporting back which stats
        it can no longer read - a real editor, not a column write. A pack still owns the ranking; this is the
        panel being able to put a trophy next to it.
        """
        columns = [column for column in ("image", "display_name", "description") if column in fields]
        if not columns:
            return 0
        assignments = ", ".join(f"{column} = %s" for column in columns)
        return self.db.execute(
            f"UPDATE pulsestats_award_definitions SET {assignments} "
            f"WHERE server_id = %s AND period_kind = %s AND award_key = %s AND scope_target = %s",
            (*(fields[column] for column in columns), server_id, period_kind, award_key, scope_target),
        )

    def award_counts(self, server_id: int) -> dict[str, int]:
        """award_key -> how many times it has ever been given, for the subtitle of its card."""
        rows = self.db.fetch_all(
            "SELECT a.award_key, COUNT(*) AS total FROM pulsestats_awards a "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            "WHERE pe.server_id = %s GROUP BY a.award_key",
            (server_id,),
        )
        return {str(row["award_key"]): int(row["total"]) for row in rows}

    def _award_filter(self, server_id: int, entity_id: int | None = None, award_key: str | None = None,
                      period_kind: str | None = None, scope: str | None = None, winner: str | None = None,
                      rank: int | None = None, since: datetime | None = None, until: datetime | None = None,
                      period_id: int | None = None, type_id: int | None = None, target: str | None = None,
                      award_keys: Collection[str] | None = None, exclude_hidden_players: bool = False,
                      exclude_types: Collection[int] = (), exclude_hidden_profiles: bool = False,
                      ) -> tuple[str, str, list[Any]] | None:
        """
        The JOINs, the WHERE and its parameters of an award search: the log (`list_awards`) and the medal table
        (`award_leaders`) are the same search read two ways, so they are narrowed by one piece of SQL and can
        never disagree about what "the awards of ze_a" are.

        None means nothing can match - `award_keys` is an empty list, a text search over the award names that
        found no award - and the caller answers an empty page without asking the database.
        """
        if award_keys is not None and not award_keys:
            return None
        conditions, params = ["pe.server_id = %s"], [server_id]
        if entity_id is not None:
            conditions.append("a.entity_id = %s")
            params.append(entity_id)
        if award_key:
            conditions.append("a.award_key = %s")
            params.append(award_key)
        if award_keys is not None:
            keys = sorted(set(award_keys))
            conditions.append(f"a.award_key IN ({_placeholders(keys)})")
            params.extend(keys)
        if period_kind:
            conditions.append("pe.kind = %s")
            params.append(period_kind)
        if period_id is not None:
            # the awards ONE period gave: uq_award_rank leads with period_id, so this is an index range
            conditions.append("a.period_id = %s")
            params.append(int(period_id))
        if scope:
            conditions.append("scope.target_name = %s")
            params.append(scope)
        if type_id is not None:
            # what kind of thing won it - a player, a map, a weapon, a clan - whatever the award ranks
            conditions.append("e.type_id = %s")
            params.append(int(type_id))
        if target:
            # one winner exactly, by the name it is stored under (a player's SteamID, a map's file name); with
            # `type_id` it is the (type_id, target_name) key of pulsestats_entities and so one entity
            conditions.append("e.target_name = %s")
            params.append(target)
        if rank is not None:
            conditions.append("a.rank_position = %s")
            params.append(rank)
        # "won since" / "won until" is the moment the period closed, which is when an award is given
        if since is not None:
            conditions.append("pe.ended_at >= %s")
            params.append(since)
        if until is not None:
            conditions.append("pe.ended_at <= %s")
            params.append(until)
        if winner:
            # the display name a player carries now, the name an entity was stored under, or a raw SteamID
            steam, steam_params = _steam_match(winner)
            conditions.append(f"(p.current_name LIKE %s OR e.target_name LIKE %s{steam})")
            params.extend([f"%{winner}%", f"%{winner}%", *steam_params])
        if exclude_hidden_players:
            # a ranking of people: the players who asked to be left out of rankings are, as on the leaderboard
            conditions.append("(p.entity_id IS NULL OR (p.hide_rank = 0 AND p.hide_profile = 0))")
        if exclude_hidden_profiles:
            conditions.append("(p.entity_id IS NULL OR p.hide_profile = 0)")
        where = " AND ".join(conditions)
        if exclude_types:
            where = f"{where} {_not_won_by(exclude_types)}"
            params.extend(exclude_types)
        joins = ["JOIN pulsestats_periods pe ON pe.id = a.period_id",
                 *(join for alias, join in _AWARD_JOINS.items() if re.search(rf"\b{alias}\.", where))]
        return " ".join(joins), where, params

    def count_awards(self, server_id: int, **search: Any) -> int:
        """How many awards a search of the log (`list_awards`) finds: its pager's total, by the same filters."""
        found = self._award_filter(server_id, **search)
        if found is None:
            return 0
        join_sql, where, params = found
        row = self.db.fetch_one(
            f"SELECT COUNT(*) AS total FROM pulsestats_awards a {join_sql} WHERE {where}", params)
        return int(row["total"]) if row else 0

    def _award_page_edge(self, server_id: int, period_kind: str | None, search: tuple[str, str, list[Any]],
                         newest: bool, count: int) -> tuple[int, datetime | None]:
        """
        The first `count` periods that gave an award of this search, newest or oldest first: how many there are and
        when the last of them ended. Each gave at least one, so the first `count` awards were all given by then:
        the log sorts those instead of every award of the server. No date when one of them has no end.
        """
        join_sql, where, params = search
        kind = "AND given.kind = %s " if period_kind else ""
        row = self.db.fetch_one(
            f"SELECT {'MIN' if newest else 'MAX'}(ended_at) AS edge, COUNT(*) AS periods, COUNT(ended_at) AS ended "
            f"FROM (SELECT given.ended_at FROM pulsestats_periods given WHERE given.server_id = %s {kind}"
            f"      AND EXISTS (SELECT 1 FROM pulsestats_awards a {join_sql} WHERE a.period_id = given.id AND {where}) "
            f"      ORDER BY given.ended_at {'DESC' if newest else 'ASC'} LIMIT %s) nearest",
            (server_id, *([period_kind] if period_kind else []), *params, int(count)))
        return int(row["periods"]), row["edge"] if row["periods"] == row["ended"] else None

    def list_awards(self, server_id: int, entity_id: int | None = None, award_key: str | None = None,
                    limit: int = 50, offset: int = 0, period_kind: str | None = None,
                    scope: str | None = None, winner: str | None = None, rank: int | None = None,
                    since: datetime | None = None, until: datetime | None = None,
                    period_id: int | None = None, type_id: int | None = None, target: str | None = None,
                    award_keys: Collection[str] | None = None, sort: str = "newest",
                    exclude_types: Collection[int] = (), exclude_hidden_players: bool = False,
                    exclude_hidden_profiles: bool = False, with_total: bool = True,
                    ) -> tuple[list[dict[str, Any]], int]:
        """
        The award log, newest first, narrowed by whatever the caller asked for. `with_total=False` skips the
        COUNT(*) (the total is then 0): the public log keeps `count_awards` a minute.

        Every filter is SQL rather than a sieve over one page, so `total` and the pager agree with what is shown.
        `scope` is the period's scope entity — the map an award was won on — and `winner` matches a name or a
        target name, which for a player means their current name or their SteamID. `period_id`, `type_id`,
        `target` and `award_keys` (the awards a text search over their names found) are the "find an award"
        filters of the awards page, and `sort` one of AWARD_LOG_ORDERS.
        """
        order = AWARD_LOG_ORDERS.get(sort)
        if order is None:
            raise ValueError(f"Unknown award order {sort!r}")
        search = self._award_filter(server_id, entity_id, award_key, period_kind, scope, winner, rank, since,
                                    until, period_id, type_id, target, award_keys, exclude_hidden_players,
                                    exclude_types, exclude_hidden_profiles)
        if search is None:
            return [], 0
        join_sql, where, params = search
        total = 0
        if with_total:
            counted = self.db.fetch_one(
                f"SELECT COUNT(*) AS total FROM pulsestats_awards a {join_sql} WHERE {where}", params)
            total = int(counted["total"]) if counted else 0
        # by date, only the periods near the page are sorted; a search for a winner or in one period is small already
        if sort != "value" and entity_id is None and period_id is None and not winner and not target:
            periods, edge = self._award_page_edge(server_id, period_kind, search, sort == "newest",
                                                  int(limit) + int(offset))
            if not periods:
                return [], total
            if edge is not None:
                where += f" AND pe.ended_at {'>=' if sort == 'newest' else '<='} %s"
                params = [*params, edge]
        # the page is chosen as ids first: names and pictures are read for its rows, not for every award sorted
        rows = self.db.fetch_all(
            f"SELECT a.id, a.award_key, a.rank_position, a.value, a.entity_id, a.period_id, pe.kind, pe.started_at, "
            f"pe.ended_at, e.target_name, e.data AS entity_data, e.type_id, p.current_name, p.hide_rank, "
            f"p.hide_profile, scope.target_name AS scope_target_name "
            f"FROM (SELECT a.id FROM pulsestats_awards a {join_sql} "
            f"      WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s) page "
            f"JOIN pulsestats_awards a ON a.id = page.id JOIN pulsestats_periods pe ON pe.id = a.period_id "
            f"{' '.join(_AWARD_JOINS.values())} ORDER BY {order}",
            (*params, int(limit), int(offset)),
        )
        return rows, total

    def award_leaders(self, server_id: int, limit: int = 50, offset: int = 0, award_key: str | None = None,
                      period_kind: str | None = None, scope: str | None = None, since: datetime | None = None,
                      until: datetime | None = None, period_id: int | None = None, type_id: int | None = None,
                      award_keys: Collection[str] | None = None, exclude_hidden_players: bool = True,
                      exclude_types: Collection[int] = (),
                      ) -> tuple[list[dict[str, Any]], int]:
        """
        Who has the most awards: every entity that ever placed, ranked by its medals - golds (firsts), then
        silvers, then bronzes, then every placing - narrowed by the same search as the log.

        `award_holders` is this for ONE award, on that award's own page; this is the question across all of them
        ("who has won the most this month", "which map has the most best-map awards"), which no page of the log
        can answer because a log is one row per placing, not one per winner. `total` is the number of winners,
        so the pager walks the table and not the rows it was counted from.

        `exclude_hidden_players` is the leaderboard's rule: a medal table is a ranking, and a player who asked to
        stay out of rankings (hide_rank) or hid their profile is left out of it for whoever cannot see them.
        """
        search = self._award_filter(server_id, award_key=award_key, period_kind=period_kind, scope=scope,
                                    since=since, until=until, period_id=period_id, type_id=type_id,
                                    award_keys=award_keys, exclude_hidden_players=exclude_hidden_players,
                                    exclude_types=exclude_types)
        if search is None:
            return [], 0
        join_sql, where, params = search
        total = self.db.fetch_one(
            f"SELECT COUNT(DISTINCT a.entity_id) AS total FROM pulsestats_awards a {join_sql} WHERE {where}", params)
        # grouped by id alone, then the names and pictures of the page's winners
        order = "golds DESC, silvers DESC, bronzes DESC, podiums DESC, last_won DESC, a.entity_id"
        rows = self.db.fetch_all(
            f"SELECT a.entity_id, e.target_name, e.data AS entity_data, e.type_id, p.current_name, "
            f"a.golds, a.silvers, a.bronzes, a.podiums, a.last_won FROM ("
            f"  SELECT a.entity_id, SUM(CASE WHEN a.rank_position = 1 THEN 1 ELSE 0 END) AS golds, "
            f"  SUM(CASE WHEN a.rank_position = 2 THEN 1 ELSE 0 END) AS silvers, "
            f"  SUM(CASE WHEN a.rank_position = 3 THEN 1 ELSE 0 END) AS bronzes, "
            f"  COUNT(*) AS podiums, MAX(pe.ended_at) AS last_won "
            f"  FROM pulsestats_awards a {join_sql} WHERE {where} "
            f"  GROUP BY a.entity_id ORDER BY {order} LIMIT %s OFFSET %s) a "
            f"{_AWARD_JOINS['e']} {_AWARD_JOINS['p']} ORDER BY {order}",
            (*params, int(limit), int(offset)),
        )
        return rows, int(total["total"]) if total else 0

    def award_periods(self, server_id: int, kind: str, limit: int = 5, latest_per_scope: bool = False,
                      exclude_types: Collection[int] = ()) -> list[dict[str, Any]]:
        """
        The last `limit` periods of one kind that gave at least one award, newest first, with what each was
        scoped to.

        This is the award wall read the other way round: not "who holds each award" but "what each period gave
        out". A server that plays twenty maps a night gives the same five awards on every one of them, and a
        wall that only shows the current holder of each throws nineteen of those away - while a wall that shows
        them all mixed together answers no question at all. One row per period, named by its scope (the map),
        is the list people are actually looking for.

        With `latest_per_scope` it is one row per SCOPE instead: the most recent period played on each map,
        rather than the most recent periods full stop. The difference matters on a rotation - five periods of a
        map kind is five runs of the two maps that came up tonight, and the question "what did ze_bathroom last
        give out" has no answer in that list unless ze_bathroom happens to be one of them. Periods with no
        scope are left out, because "the last period of nothing in particular" is what the other mode already
        answers.

        An open period is excluded by the EXISTS: awards are written when a period closes. An award won by one of
        the `exclude_types` does not count: a period that gave nothing else is not in the list.
        """
        # The periods are chosen first and their awards counted after. The last one of each scope is numbered in one
        # pass: asked per period, it read every period of the same map again (two minutes for a year of 60 maps).
        order = "pe.ended_at IS NULL, pe.ended_at DESC, pe.id DESC"
        gave = ("FROM pulsestats_periods pe WHERE pe.server_id = %s AND pe.kind = %s "
                f"AND EXISTS (SELECT 1 FROM pulsestats_awards a WHERE a.period_id = pe.id {_not_won_by(exclude_types)})")
        chosen = (f"SELECT pe.id FROM (SELECT pe.id, pe.ended_at, "
                  f"  ROW_NUMBER() OVER (PARTITION BY pe.scope_entity_id ORDER BY {order}) AS recency "
                  f"  {gave} AND pe.scope_entity_id IS NOT NULL) pe WHERE pe.recency = 1"
                  ) if latest_per_scope else f"SELECT pe.id {gave}"
        return self.db.fetch_all(
            "SELECT pe.id, pe.kind, pe.started_at, pe.ended_at, pe.scope_entity_id, "
            "scope.target_name AS scope_target_name, scope.data AS scope_data, scope.type_id AS scope_type_id, "
            "COUNT(*) AS awards_count, COUNT(DISTINCT a.award_key) AS awards "
            f"FROM ({chosen} ORDER BY {order} LIMIT %s) page "
            "JOIN pulsestats_periods pe ON pe.id = page.id "
            "JOIN pulsestats_awards a ON a.period_id = pe.id "
            "LEFT JOIN pulsestats_entities scope ON scope.id = pe.scope_entity_id "
            f"WHERE a.period_id = page.id {_not_won_by(exclude_types)}"
            "GROUP BY pe.id, pe.kind, pe.started_at, pe.ended_at, pe.scope_entity_id, "
            "         scope.target_name, scope.data, scope.type_id "
            f"ORDER BY {order}",
            (server_id, kind, *exclude_types, int(limit), *exclude_types),
        )

    def awards_of_periods(self, period_ids: Sequence[int],
                          award_key: str | None = None) -> list[dict[str, Any]]:
        """
        Every award row of those periods, winners resolved: the same shape `list_awards` returns, so one
        serializer draws both. With `award_key`, only that one award's rows - one award's own history reads the
        same periods but wants one trophy out of each.

        One query for the whole page rather than one per period: a wall of ten periods is ten rounds of
        latency, and the rows are a few dozen in total.
        """
        ids = [int(period_id) for period_id in period_ids]
        if not ids:
            return []
        placeholders = ", ".join(["%s"] * len(ids))
        only_one = "AND a.award_key = %s " if award_key else ""
        params: tuple[Any, ...] = (*ids, award_key) if award_key else tuple(ids)
        return self.db.fetch_all(
            f"SELECT a.id, a.award_key, a.rank_position, a.value, a.entity_id, a.period_id, pe.kind, "
            f"pe.started_at, pe.ended_at, e.target_name, e.data AS entity_data, e.type_id, p.current_name, "
            f"p.hide_rank, p.hide_profile, scope.target_name AS scope_target_name "
            f"FROM pulsestats_awards a "
            f"JOIN pulsestats_periods pe ON pe.id = a.period_id "
            f"JOIN pulsestats_entities e ON e.id = a.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"LEFT JOIN pulsestats_entities scope ON scope.id = pe.scope_entity_id "
            f"WHERE a.period_id IN ({placeholders}) {only_one}"
            f"ORDER BY a.period_id DESC, a.award_key, a.rank_position",
            params,
        )

    def award_history_periods(self, server_id: int, award_key: str, limit: int = 20, offset: int = 0,
                              exclude_types: Collection[int] = ()) -> tuple[list[dict[str, Any]], int]:
        """
        Every period that gave ONE award, newest first, with what it was scoped to: one award's whole history,
        paged, so the page of a trophy is every time it has ever been handed out and when.

        `award_periods` answers this for a kind of period and every award at once, which is the wall; this is
        the other axis of the same table. A busy award has hundreds of these, hence the pager - and the count
        is the same number `award_counts` puts on the card, so the page and the card never disagree.
        """
        total = self.db.fetch_one(
            "SELECT COUNT(DISTINCT a.period_id) AS total FROM pulsestats_awards a "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            f"WHERE pe.server_id = %s AND a.award_key = %s {_not_won_by(exclude_types)}",
            (server_id, award_key, *exclude_types),
        )
        rows = self.db.fetch_all(
            "SELECT pe.id, pe.kind, pe.started_at, pe.ended_at, pe.scope_entity_id, "
            "scope.target_name AS scope_target_name, scope.data AS scope_data, scope.type_id AS scope_type_id, "
            "COUNT(*) AS awards_count "
            "FROM pulsestats_awards a "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            "LEFT JOIN pulsestats_entities scope ON scope.id = pe.scope_entity_id "
            f"WHERE pe.server_id = %s AND a.award_key = %s {_not_won_by(exclude_types)}"
            "GROUP BY pe.id, pe.kind, pe.started_at, pe.ended_at, pe.scope_entity_id, "
            "         scope.target_name, scope.data, scope.type_id "
            "ORDER BY pe.ended_at IS NULL, pe.ended_at DESC, pe.id DESC LIMIT %s OFFSET %s",
            (server_id, award_key, *exclude_types, int(limit), int(offset)),
        )
        return rows, int(total["total"]) if total else 0

    def award_holders(self, server_id: int, award_key: str, limit: int = 10, exclude_types: Collection[int] = (),
                      exclude_hidden_players: bool = False) -> list[dict[str, Any]]:
        """
        Who owns one award: every entity that has ever placed in it, by how many times they took first.

        This is the question a trophy's own page is opened for, and it is not in any list of periods - "who
        holds best killer" is one map's answer, while "whose trophy is it" is every map's. `podiums` counts
        every placing and `won` only the firsts, because a name that is second every week is a different story
        from one that never places.
        """
        return self.db.fetch_all(
            "SELECT a.entity_id, e.target_name, e.data AS entity_data, e.type_id, p.current_name, "
            "SUM(a.rank_position = 1) AS won, COUNT(*) AS podiums, "
            "MAX(pe.ended_at) AS last_won, MAX(CASE WHEN a.rank_position = 1 THEN a.value END) AS best_value "
            "FROM pulsestats_awards a "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            "JOIN pulsestats_entities e ON e.id = a.entity_id "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE pe.server_id = %s AND a.award_key = %s {_not_won_by(exclude_types)}"
            f"{_RANK_VISIBILITY if exclude_hidden_players else ''}"
            "GROUP BY a.entity_id, e.target_name, e.data, e.type_id, p.current_name "
            "ORDER BY won DESC, podiums DESC, last_won DESC LIMIT %s",
            (server_id, award_key, *exclude_types, int(limit)),
        )

    def award_scopes(self, server_id: int) -> list[dict[str, Any]]:
        """
        The scope entities awards have actually been won on — the maps, in practice — with how many each has.

        Read from the awards themselves rather than from the list of maps: a filter offering three hundred maps
        of which four have ever given an award is a worse filter than one offering the four.
        """
        return self.db.fetch_all(
            "SELECT scope.target_name, COUNT(*) AS awards "
            "FROM pulsestats_awards a "
            "JOIN pulsestats_periods pe ON pe.id = a.period_id "
            "JOIN pulsestats_entities scope ON scope.id = pe.scope_entity_id "
            "WHERE pe.server_id = %s "
            "GROUP BY scope.target_name ORDER BY awards DESC, scope.target_name",
            (server_id,),
        )

    # ==================================================================================
    # Raw events
    # ==================================================================================
    def list_events(self, server_id: int, event_type_id: int | None = None, entity_id: int | None = None,
                    limit: int = 50, offset: int = 0, since: datetime | None = None,
                    until: datetime | None = None,
                    event_type_ids: Collection[int] | None = None,
                    involving: Sequence[tuple[Collection[int], Collection[str]]] = (),
                    windows: Sequence[tuple[datetime, datetime | None]] | None = None) -> tuple[list[dict[str, Any]], int]:
        """
        `involving`: (entity ids, role keys) pairs, and somebody of EACH took part, in one of its roles when it names any;
        `windows`: only inside one of these spans (an open end is now). Both are the Activity tab's search.
        """
        conditions: list[str] = ["ev.server_id = %s"]
        where_params: list[Any] = [server_id]
        if event_type_id is not None:
            conditions.append("ev.event_type_id = %s")
            where_params.append(event_type_id)
        # "the events the server took part in" (#265): the types with a server role, not participant rows
        if event_type_ids is not None:
            if not event_type_ids:
                conditions.append("1 = 0")
            else:
                conditions.append(f"ev.event_type_id IN ({_placeholders(event_type_ids)})")
                where_params += [int(one) for one in event_type_ids]
        # the advanced search's "between these two moments"; occurred_at is the game server's clock, and indexed
        if since is not None:
            conditions.append("ev.occurred_at >= %s")
            where_params.append(since)
        if until is not None:
            conditions.append("ev.occurred_at <= %s")
            where_params.append(until)
        for ids, roles in involving:
            if not ids:
                return [], 0
            as_role = f" AND found.role_key IN ({_placeholders(roles)})" if roles else ""
            conditions.append("ev.id IN (SELECT found.event_id FROM pulsestats_event_participants found "
                              f"WHERE found.entity_id IN ({_placeholders(ids)}){as_role})")
            where_params += [*(int(one) for one in ids), *roles]
        if windows is not None:
            if not windows:
                return [], 0
            # the whole stretch first, which the index on occurred_at can use, then the spans in it
            conditions.append("ev.occurred_at >= %s")
            where_params.append(min(start for start, _end in windows))
            ends = [end for _start, end in windows if end is not None]
            if len(ends) == len(windows):
                conditions.append("ev.occurred_at <= %s")
                where_params.append(max(ends))
            spans = []
            for start, end in windows:
                spans.append("ev.occurred_at >= %s" if end is None else "ev.occurred_at BETWEEN %s AND %s")
                where_params += [start] if end is None else [start, end]
            conditions.append(f"({' OR '.join(spans)})")
        # "every event this entity took part in": the participants join comes first, so does its placeholder
        join, join_params = "", []
        if entity_id is not None:
            join = "JOIN pulsestats_event_participants ep ON ep.event_id = ev.id AND ep.entity_id = %s "
            join_params = [entity_id]
        where = " AND ".join(conditions)

        # the events table is the biggest one: the count stops at EVENTS_COUNT_CAP (the panel shows "10000+")
        total = self.db.fetch_one(
            f"SELECT COUNT(*) AS total FROM (SELECT 1 FROM pulsestats_events ev {join}WHERE {where} "
            f"LIMIT {EVENTS_COUNT_CAP}) capped",
            (*join_params, *where_params),
        )
        rows = self.db.fetch_all(
            f"SELECT ev.id, ev.event_type_id, ev.server_seq, ev.event_data, ev.occurred_at, ev.received_at, "
            f"et.event_name, et.event_displayname "
            f"FROM pulsestats_events ev {join}"
            f"JOIN pulsestats_event_types et ON et.id = ev.event_type_id "
            f"WHERE {where} ORDER BY ev.id DESC LIMIT %s OFFSET %s",
            (*join_params, *where_params, int(limit), int(offset)),
        )
        for row in rows:
            row["event_data"] = json_loads_maybe(row["event_data"], {})
        if rows:
            participants = self.event_participants([int(row["id"]) for row in rows])
            for row in rows:
                row["participants"] = participants.get(int(row["id"]), {})
        return rows, int(total["total"]) if total else 0

    def get_event(self, server_id: int, event_id: int) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT id, event_type_id, event_data, occurred_at FROM pulsestats_events WHERE id = %s AND server_id = %s",
            (int(event_id), int(server_id)),
        )
        if row:
            row["event_data"] = json_loads_maybe(row["event_data"], {})
            row["participants"] = self.event_participants([int(row["id"])]).get(int(row["id"]), {})
        return row

    def period_at(self, server_id: int, kind: str, moment: datetime, closed: bool) -> int | None:
        """The period of `kind` that closed (or opened) at that moment, by the event that did it: the clocks are one."""
        near = (moment - timedelta(seconds=2), moment + timedelta(seconds=2))
        if closed:
            condition, params = "p.ended_at BETWEEN %s AND %s", near
        else:
            # ended_at is what the index has: a period that opened then ended after it, or not yet
            condition = "(p.ended_at IS NULL OR p.ended_at BETWEEN %s AND %s) AND p.started_at BETWEEN %s AND %s"
            params = (near[0], moment + timedelta(days=2), *near)
        row = self.db.fetch_one(
            f"SELECT p.id FROM pulsestats_periods p WHERE p.server_id = %s AND p.kind = %s AND {condition} "
            f"ORDER BY p.id DESC LIMIT 1", (int(server_id), kind, *params))
        return int(row["id"]) if row else None

    def find_participants(self, type_ids: Collection[int], text: str, hidden: bool = False, limit: int = 50) -> list[int]:
        """
        The entities of those types whose name (a player's, a given one, the target name) has `text` in it, or whose
        SteamID it is, the shortest names first: a whole name typed comes before the longer ones it is part of. Without
        `hidden`, a player who hid their profile is not found: the search would say who they are.
        """
        if not type_ids or not text:
            return []
        steam, steam_params = _steam_match(text)
        like = _like_anywhere(text)
        rows = self.db.fetch_all(
            f"SELECT e.id FROM pulsestats_entities e LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE e.type_id IN ({_placeholders(type_ids)}) AND (p.current_name LIKE %s ESCAPE '!' "
            f"OR e.target_name LIKE %s ESCAPE '!' "
            f"OR JSON_UNQUOTE(JSON_EXTRACT(e.data, '$.display_name')) LIKE %s ESCAPE '!'{steam}) "
            f"{'' if hidden else 'AND COALESCE(p.hide_profile, 0) = 0 '}"
            f"ORDER BY CHAR_LENGTH(COALESCE(p.current_name, e.target_name)), e.id LIMIT %s",
            (*(int(one) for one in type_ids), like, like, like, *steam_params, int(limit)),
        )
        return [int(row["id"]) for row in rows]

    def event_participants(self, event_ids: Collection[int]) -> dict[int, dict[str, Any]]:
        if not event_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT ep.event_id, ep.role_key, ep.entity_id, e.target_name, e.type_id, p.current_name, p.hide_profile "
            f"FROM pulsestats_event_participants ep "
            f"JOIN pulsestats_entities e ON e.id = ep.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE ep.event_id IN ({_placeholders(event_ids)})",
            tuple(event_ids),
        )
        by_event: dict[int, dict[str, Any]] = {}
        for row in rows:
            by_event.setdefault(int(row["event_id"]), {})[row["role_key"]] = {
                "entity_id": int(row["entity_id"]),
                "target_name": row["target_name"],
                "name": row["current_name"] or row["target_name"],
                # the Activity tab says what happened without saying who (api/web/activity.py)
                **({"hidden": True} if row.get("hide_profile") else {}),
            }
        return by_event

    def head_to_head(self, server_id: int, player_ids: Sequence[int], event_type_ids: Collection[int],
                     attacker_role: str, victim_role: str,
                     scan_max: int = HEAD_TO_HEAD_SCAN_MAX) -> tuple[list[dict[str, Any]], bool]:
        """
        How many times each of `player_ids` was the `attacker_role` of an event in which another of them was the
        `victim_role`, per event type: rows of {event_type_id, attacker_id, victim_id, times}, and whether a
        player had more than `scan_max` events, so only their most recent ones were counted.

        The cost is the whole point of how this reads (#410: a public page never aggregates the events table).
        Each pair is found from ONE of its two players' participant rows - the first of them in the order given -
        through `idx_participant_entity (entity_id, event_id)`, newest first and at most `scan_max` rows; the
        other side, the attacker/victim rows and the event's server and type are then primary-key lookups of
        those events only. Four players are three such reads, each bounded, whatever the size of the table.
        """
        ids = [int(one) for one in player_ids]
        if len(ids) < 2 or not event_type_ids:
            return [], False
        types = [int(one) for one in event_type_ids]
        rows: list[dict[str, Any]] = []
        capped = False
        for index, player_id in enumerate(ids[:-1]):
            others = ids[index + 1:]
            rows += self.db.fetch_all(
                f"SELECT ev.event_type_id, a.entity_id AS attacker_id, v.entity_id AS victim_id, COUNT(*) AS times "
                f"FROM (SELECT DISTINCT event_id FROM pulsestats_event_participants WHERE entity_id = %s "
                f"ORDER BY event_id DESC LIMIT %s) mine "
                f"JOIN pulsestats_event_participants a ON a.event_id = mine.event_id AND a.role_key = %s "
                f"JOIN pulsestats_event_participants v ON v.event_id = mine.event_id AND v.role_key = %s "
                f"JOIN pulsestats_events ev ON ev.id = mine.event_id "
                f"WHERE ev.server_id = %s AND ev.event_type_id IN ({_placeholders(types)}) "
                f"AND ((a.entity_id = %s AND v.entity_id IN ({_placeholders(others)})) "
                f"OR (v.entity_id = %s AND a.entity_id IN ({_placeholders(others)}))) "
                f"GROUP BY ev.event_type_id, a.entity_id, v.entity_id",
                (player_id, int(scan_max), attacker_role, victim_role, server_id, *types,
                 player_id, *others, player_id, *others),
            )
            # the same bounded index range, counted: did the LIMIT above leave older events out?
            scanned = self.db.fetch_one(
                "SELECT COUNT(*) AS scanned FROM (SELECT DISTINCT event_id FROM pulsestats_event_participants "
                "WHERE entity_id = %s ORDER BY event_id DESC LIMIT %s) bounded",
                (player_id, int(scan_max) + 1),
            )
            capped = capped or bool(scanned and int(scanned["scanned"]) > int(scan_max))
        return rows, capped

    def player_events(self, server_id: int, entity_id: int, event_type_ids: Collection[int],
                      scan_max: int = HEAD_TO_HEAD_SCAN_MAX) -> tuple[list[dict[str, Any]], bool]:
        """
        The newest events one player took part in, as rows of {id, event_type_id, event_data}, and whether they
        had more than `scan_max` of them, so only their most recent ones were read.

        This is `head_to_head`'s bounded read for one player: `idx_participant_entity (entity_id, event_id)`
        gives at most `scan_max` ids, newest first, and the events and their payloads are primary-key lookups of
        those ids only (#410: a public page never aggregates the events table). The event types are the ones a
        caller asks for, so a page about kills does not load the chat or the connects.
        """
        types = [int(one) for one in event_type_ids]
        if not types:
            return [], False
        # The bounded range, one statement: the player's newest at most `scan_max` events OF THESE TYPES (the
        # index is on (entity_id, event_id), and the type filter is what makes "their newest 20,000 kills" mean
        # that rather than "their newest 20,000 events, of which the kills may be older").
        bounded = (
            f"SELECT DISTINCT p.event_id FROM pulsestats_event_participants p "
            f"JOIN pulsestats_events e ON e.id = p.event_id "
            f"WHERE p.entity_id = %s AND e.server_id = %s AND e.event_type_id IN ({_placeholders(types)}) "
            f"ORDER BY p.event_id DESC LIMIT %s"
        )
        rows = self.db.fetch_all(
            f"SELECT ev.id, ev.event_type_id, ev.event_data "
            f"FROM pulsestats_events ev "
            f"JOIN ({bounded}) mine ON mine.event_id = ev.id "
            f"ORDER BY ev.id DESC",
            (int(entity_id), int(server_id), *types, int(scan_max)),
        )
        for row in rows:
            row["event_data"] = json_loads_maybe(row["event_data"], {})
        # the same bounded range, counted: did the LIMIT above leave older events out?
        scanned = self.db.fetch_one(
            f"SELECT COUNT(*) AS scanned FROM ({bounded}) bounded",
            (int(entity_id), int(server_id), *types, int(scan_max) + 1),
        )
        return rows, bool(scanned and int(scanned["scanned"]) > int(scan_max))

    # ==================================================================================
    # Settings, server config, schedules
    # ==================================================================================
    def list_settings(self) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT setting_key, setting_value, description, updated_at FROM pulsestats_settings ORDER BY setting_key"
        )
        for row in rows:
            row["setting_value"] = json_loads_maybe(row["setting_value"])
        return rows

    def create_setting(self, key: str, value: Any, description: str | None = None) -> int:
        """
        Insert a setting that has no row yet, and never touch one that has: 0 means "it already exists", which
        the route answers as a 409 rather than silently overwriting a value somebody set.
        """
        return self.db.execute(
            "INSERT INTO pulsestats_settings (setting_key, setting_value, description) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE setting_key = setting_key",
            # cut to its column, as the daemon's own seeding (INSERT IGNORE) does: a few are longer
            (key, json.dumps(value), description and description[:255]),
        )

    def update_setting(self, key: str, value: Any) -> int:
        """
        Only an EXISTING key (the daemon seeds every known setting on start), so a typo cannot create one: 0 means
        there is no such row. MySQL counts the rows it changed, and a value saved again as it was changes none.
        """
        updated = self.db.execute(
            "UPDATE pulsestats_settings SET setting_value = %s WHERE setting_key = %s", (json.dumps(value), key)
        )
        return updated or len(self.db.fetch_all("SELECT 1 FROM pulsestats_settings WHERE setting_key = %s", (key,)))

    def server_config_rows(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT config_key, config_value, description, formula FROM pulsestats_servers_config WHERE server_id = %s "
            "ORDER BY config_key",
            (server_id,),
        )
        for row in rows:
            row["config_value"] = json_loads_maybe(row["config_value"])
            row["formula"] = json_loads_maybe(row["formula"]) if row.get("formula") is not None else None
        return rows

    def set_server_config(self, server_id: int, key: str, value: Any, description: str | None = None,
                          formula: dict[str, Any] | None = None) -> None:
        """One override of the server. No description (no formula) keeps the one the key has."""
        self.db.execute(
            "INSERT INTO pulsestats_servers_config (server_id, config_key, config_value, description, formula) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE config_value = VALUES(config_value), "
            "description = COALESCE(VALUES(description), description), formula = COALESCE(VALUES(formula), formula)",
            (server_id, key, json.dumps(value), description or None, json.dumps(formula) if formula else None),
        )

    def set_server_config_formula(self, server_id: int, key: str, formula: dict[str, Any] | None) -> int:
        """Set or clear (None) the {display_name, category} of one of the server's own keys."""
        return self.db.execute(
            "UPDATE pulsestats_servers_config SET formula = %s WHERE server_id = %s AND config_key = %s",
            (json.dumps(formula) if formula else None, server_id, key),
        )

    def set_server_config_description(self, server_id: int, key: str, description: str | None) -> int:
        """Set or clear (None) what one of the server's own keys is for."""
        return self.db.execute(
            "UPDATE pulsestats_servers_config SET description = %s WHERE server_id = %s AND config_key = %s",
            (description or None, server_id, key),
        )

    def set_game_config_default(self, game_id: int, key: str, value: Any, description: str | None = None,
                                formula: dict[str, Any] | None = None) -> None:
        """
        One key of the game's defaults (`pulsestats_servers_config_defaults`), which every server of it reads. No
        description (no formula) keeps the one the key has.
        """
        self.db.execute(
            "INSERT INTO pulsestats_servers_config_defaults (game_id, config_key, config_value, description, formula) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE config_value = VALUES(config_value), "
            "description = COALESCE(VALUES(description), description), formula = COALESCE(VALUES(formula), formula)",
            (game_id, key, json.dumps(value), description or None, json.dumps(formula) if formula else None),
        )

    def delete_server_config(self, server_id: int, key: str) -> int:
        return self.db.execute(
            "DELETE FROM pulsestats_servers_config WHERE server_id = %s AND config_key = %s", (server_id, key)
        )

    def list_schedules(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT id, name, entity_type, action, target_name, stat_keys, older_than_days, interval_hours, "
            "is_active, last_run_at, created_at FROM pulsestats_schedules WHERE server_id = %s ORDER BY name",
            (server_id,),
        )
        for row in rows:
            row["stat_keys"] = json_loads_maybe(row["stat_keys"])
        return rows

    def get_schedule(self, schedule_id: int, server_id: int | None = None) -> dict[str, Any] | None:
        condition = "id = %s" + (" AND server_id = %s" if server_id is not None else "")
        params = (schedule_id,) if server_id is None else (schedule_id, server_id)
        row = self.db.fetch_one(
            f"SELECT id, server_id, name, entity_type, action, target_name, stat_keys, older_than_days, "
            f"interval_hours, is_active, last_run_at, created_at FROM pulsestats_schedules WHERE {condition}", params)
        if row:
            row["stat_keys"] = json_loads_maybe(row["stat_keys"])
        return row

    def create_schedule(self, server_id: int, **fields: Any) -> int:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _SCHEDULE_COLUMNS})
        data["server_id"] = server_id
        if "stat_keys" in data:
            data["stat_keys"] = None if data["stat_keys"] is None else json.dumps(list(data["stat_keys"]))
        columns = ", ".join(data)
        with self.db.transaction() as cur:
            cur.execute(f"INSERT INTO pulsestats_schedules ({columns}) VALUES ({_placeholders(data)})",
                        tuple(data.values()))
            return int(cur.lastrowid)

    def update_schedule(self, schedule_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _SCHEDULE_COLUMNS})
        if "stat_keys" in data:
            data["stat_keys"] = None if data["stat_keys"] is None else json.dumps(list(data["stat_keys"]))
        if data:
            self.db.update_table("pulsestats_schedules", data, "id = %s", (schedule_id,))

    def delete_schedule(self, schedule_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_schedules WHERE id = %s", (schedule_id,))

    # ==================================================================================
    # Config groups (pulsestats_config_groups; server/ConfigGroups.py)
    # ==================================================================================
    def list_config_groups(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            f"SELECT id, server_id, {', '.join(_CONFIG_GROUP_COLUMNS)}, created_at FROM pulsestats_config_groups "
            "WHERE server_id = %s ORDER BY name", (server_id,))
        return [_config_group_row(row) for row in rows]

    def get_config_group(self, group_id: int, server_id: int) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            f"SELECT id, server_id, {', '.join(_CONFIG_GROUP_COLUMNS)}, created_at FROM pulsestats_config_groups "
            "WHERE id = %s AND server_id = %s", (group_id, server_id))
        return _config_group_row(row) if row else None

    def create_config_group(self, server_id: int, **fields: Any) -> int:
        data = _config_group_data(fields)
        data["server_id"] = server_id
        with self.db.transaction() as cur:
            cur.execute(f"INSERT INTO pulsestats_config_groups ({', '.join(data)}) VALUES ({_placeholders(data)})",
                        tuple(data.values()))
            return int(cur.lastrowid)

    def update_config_group(self, group_id: int, **fields: Any) -> None:
        data = _config_group_data(fields)
        if data:
            self.db.update_table("pulsestats_config_groups", data, "id = %s", (group_id,))

    def delete_config_group(self, group_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_config_groups WHERE id = %s", (group_id,))

    # ==================================================================================
    # Countdowns (pulsestats_countdowns, #232)
    #
    # Rows only. What a countdown is counting down TO is never stored: it is read from the schedule, the open
    # period or the typed date each time it is asked for (api/web/countdowns.py), because a stored deadline
    # would be a copy of somebody else's state that goes stale the moment that schedule runs.
    # ==================================================================================
    _COUNTDOWN_SELECT = ("SELECT id, server_id, name, title, description, source, schedule_id, period_kind, "
                         "ends_at, repeat_hours, entity_type, target_name, show_on_overview, is_active, "
                         "created_at FROM pulsestats_countdowns")

    def list_countdowns(self, server_id: int, only_shown: bool = False) -> list[dict[str, Any]]:
        """
        Every countdown of a server, by name. `only_shown` is what the overview asks for: the ones an operator
        both kept and chose to show.
        """
        condition = "server_id = %s" + (" AND is_active = 1 AND show_on_overview = 1" if only_shown else "")
        return self.db.fetch_all(f"{self._COUNTDOWN_SELECT} WHERE {condition} ORDER BY name", (server_id,))

    def get_countdown(self, countdown_id: int, server_id: int | None = None) -> dict[str, Any] | None:
        condition = "id = %s" + (" AND server_id = %s" if server_id is not None else "")
        params = (countdown_id,) if server_id is None else (countdown_id, server_id)
        return self.db.fetch_one(f"{self._COUNTDOWN_SELECT} WHERE {condition}", params)

    def create_countdown(self, server_id: int, **fields: Any) -> int:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _COUNTDOWN_COLUMNS})
        data["server_id"] = server_id
        columns = ", ".join(data)
        with self.db.transaction() as cur:
            cur.execute(f"INSERT INTO pulsestats_countdowns ({columns}) VALUES ({_placeholders(data)})",
                        tuple(data.values()))
            return int(cur.lastrowid)

    def update_countdown(self, countdown_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _COUNTDOWN_COLUMNS})
        if data:
            self.db.update_table("pulsestats_countdowns", data, "id = %s", (countdown_id,))

    def delete_countdown(self, countdown_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_countdowns WHERE id = %s", (countdown_id,))

    # ==================================================================================
    # Webhooks (pulsestats_webhooks): where a closed period's awards are posted
    #
    # The rows carry the URL whole, because the daemon and "Send a test message" need it to post. The routes never
    # answer it: serializers.webhook_row() masks it, and that is the only way a row leaves the API.
    # ==================================================================================
    # ---- stat pauses (pulsestats_stat_pauses): the route hands the daemon the new list after every write --------
    _STAT_PAUSE_SELECT = ("SELECT id, server_id, name, period_kind, scope_target, from_date, to_date, is_active, "
                          "condition_expr, created_at FROM pulsestats_stat_pauses")

    def list_stat_pauses(self, server_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(f"{self._STAT_PAUSE_SELECT} WHERE server_id = %s ORDER BY id", (server_id,))

    def get_stat_pause(self, pause_id: int, server_id: int) -> dict[str, Any] | None:
        return self.db.fetch_one(f"{self._STAT_PAUSE_SELECT} WHERE id = %s AND server_id = %s", (pause_id, server_id))

    def create_stat_pause(self, server_id: int, **fields: Any) -> int:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _STAT_PAUSE_COLUMNS})
        data["server_id"] = server_id
        columns = ", ".join(data)
        with self.db.transaction() as cur:
            cur.execute(f"INSERT INTO pulsestats_stat_pauses ({columns}) VALUES ({_placeholders(data)})",
                        tuple(data.values()))
            return int(cur.lastrowid)

    def update_stat_pause(self, pause_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _STAT_PAUSE_COLUMNS})
        if data:
            self.db.update_table("pulsestats_stat_pauses", data, "id = %s", (pause_id,))

    def delete_stat_pause(self, pause_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_stat_pauses WHERE id = %s", (pause_id,))

    _WEBHOOK_SELECT = ("SELECT id, server_id, name, url, format, period_kinds, is_active, last_sent_at, last_ok, "
                       "last_error, created_at FROM pulsestats_webhooks")

    def list_webhooks(self, server_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(f"{self._WEBHOOK_SELECT} WHERE server_id = %s ORDER BY name", (server_id,))

    def get_webhook(self, webhook_id: int, server_id: int) -> dict[str, Any] | None:
        return self.db.fetch_one(f"{self._WEBHOOK_SELECT} WHERE id = %s AND server_id = %s", (webhook_id, server_id))

    def create_webhook(self, server_id: int, **fields: Any) -> int:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _WEBHOOK_COLUMNS})
        data["server_id"] = server_id
        columns = ", ".join(data)
        with self.db.transaction() as cur:
            cur.execute(f"INSERT INTO pulsestats_webhooks ({columns}) VALUES ({_placeholders(data)})",
                        tuple(data.values()))
            return int(cur.lastrowid)

    def update_webhook(self, webhook_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _WEBHOOK_COLUMNS})
        if data:
            self.db.update_table("pulsestats_webhooks", data, "id = %s", (webhook_id,))

    def delete_webhook(self, webhook_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_webhooks WHERE id = %s", (webhook_id,))

    def record_webhook_result(self, webhook_id: int, ok: bool, error: str | None) -> None:
        """The same write as the daemon's (core/Repository.py), for "Send a test message"."""
        self.db.execute(
            "UPDATE pulsestats_webhooks SET last_sent_at = %s, last_ok = %s, last_error = %s WHERE id = %s",
            (utcnow(), int(bool(ok)), (error or None) and str(error)[:255], webhook_id))

    # ==================================================================================
    # Schema editing (what a game pack used to be the only way to change)
    #
    # The daemon's own repository has the upserts (a plugin registering its pack goes through them); what it has no
    # reason to own is the DELETEs and "create one entity by hand", which only the panel does.
    # ==================================================================================
    def create_entity(self, server_id: int, type_id: int, target_name: str,
                      data: Mapping[str, Any] | None = None) -> int:
        """
        Insert one entity. Unlike the daemon's `get_or_create_entity` this is not idempotent: the caller has
        already checked that the name is free, and a duplicate must be a 409, not a silent no-op.
        """
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_entities (server_id, type_id, target_name, data) VALUES (%s, %s, %s, %s)",
                (server_id, type_id, target_name, json.dumps(dict(data or {}))),
            )
            return int(cur.lastrowid)

    def set_entity_data(self, entity_id: int, data: Mapping[str, Any]) -> int:
        """
        The entity's `data` column (its display name, its image). A flush never writes this column - it only
        writes stat and info values - so a direct UPDATE cannot be overwritten by one.
        """
        return self.db.execute("UPDATE pulsestats_entities SET data = %s WHERE id = %s",
                               (json.dumps(dict(data)), entity_id))

    def count_entities_of_type(self, type_id: int) -> int:
        row = self.db.fetch_one("SELECT COUNT(*) AS total FROM pulsestats_entities WHERE type_id = %s", (type_id,))
        return int(row["total"]) if row else 0

    def delete_entity_type(self, type_id: int) -> int:
        """
        Delete an entity type with the definitions it owns, in one transaction: the stat/info definitions are
        part of the type (and their values and period rows go with them, ON DELETE CASCADE), while entities and
        event types are not and keep the type alive (ON DELETE RESTRICT). The route checks those first and says
        so, so reaching the RESTRICT here means a race, not a normal answer.
        """
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM pulsestats_stat_definitions WHERE entity_type_id = %s", (type_id,))
            cur.execute("DELETE FROM pulsestats_info_definitions WHERE entity_type_id = %s", (type_id,))
            cur.execute("DELETE FROM pulsestats_entity_types WHERE id = %s", (type_id,))
            return int(cur.rowcount)

    def delete_stat_definition(self, definition_id: int) -> int:
        """Its values, period rows and awards go with it (ON DELETE CASCADE): the history of that stat is gone."""
        return self.db.execute("DELETE FROM pulsestats_stat_definitions WHERE id = %s", (definition_id,))

    def delete_info_definition(self, definition_id: int) -> int:
        return self.db.execute("DELETE FROM pulsestats_info_definitions WHERE id = %s", (definition_id,))

    def count_events_of_type(self, event_type_id: int) -> int:
        """
        How many logged events belong to this event type. `pulsestats_events` RESTRICTs the delete, so the route
        asks first and offers to deactivate the event instead. LIMITed by the index, not a full count: the answer
        only has to be "none" or "some".
        """
        row = self.db.fetch_one(
            "SELECT 1 AS found FROM pulsestats_events WHERE event_type_id = %s LIMIT 1", (event_type_id,)
        )
        return 1 if row else 0

    def delete_event_type(self, event_type_id: int) -> int:
        """Its roles go with it (ON DELETE CASCADE); logged events do not, they RESTRICT the delete."""
        return self.db.execute("DELETE FROM pulsestats_event_types WHERE id = %s", (event_type_id,))

    # ==================================================================================
    # Games and servers (the panel replaces the INSERT statements of the README)
    # ==================================================================================
    def create_game(self, name: str, short_name: str, hidden: bool = False, image: str | None = None,
                    thumbnail: str | None = None) -> int:
        with self.db.transaction() as cur:
            cur.execute("INSERT INTO pulsestats_games (name, short_name, hidden, image, thumbnail) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (name, short_name, int(hidden), image, thumbnail))
            return int(cur.lastrowid)

    def update_game(self, game_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _GAME_COLUMNS})
        if data:
            self.db.update_table("pulsestats_games", data, "id = %s", (game_id,))

    def delete_game(self, game_id: int) -> int:
        """Fails (RESTRICT) while the game still has servers: the panel checks and says so first."""
        return self.db.execute("DELETE FROM pulsestats_games WHERE id = %s", (game_id,))

    def create_server(self, game_id: int, token_hash: str, name: str, short_name: str, ip: str, port: int,
                      hidden: bool = False, disabled: bool = False, main_player_stat: str | None = None,
                      image: str | None = None, thumbnail: str | None = None, name_from_hostname: bool = False) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_servers (game_id, token_hash, name, short_name, ip, port, hidden, disabled, "
                "main_player_stat, image, thumbnail, name_from_hostname) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (game_id, token_hash, name, short_name, ip, int(port), int(hidden), int(disabled), main_player_stat,
                 image, thumbnail, int(name_from_hostname)),
            )
            return int(cur.lastrowid)

    def update_server(self, server_id: int, **fields: Any) -> None:
        data = _bools_to_int({k: v for k, v in fields.items() if k in _SERVER_COLUMNS})
        if data:
            self.db.update_table("pulsestats_servers", data, "id = %s", (server_id,))

    def set_server_token(self, server_id: int, token_hash: str) -> None:
        self.db.update_table("pulsestats_servers", {"token_hash": token_hash}, "id = %s", (server_id,))

    # A server's own rows, in the order the foreign keys let them go: most of them are ON DELETE RESTRICT on the
    # server (and the definitions on its entity types), so a server that ever counted anything could not be deleted.
    # What hangs off these (a player's row, stat and info values, an event's participants, a period's stats and
    # awards, breakdowns...) goes with them by ON DELETE CASCADE; the server's config, schedules, countdowns, config
    # groups, webhooks and stat changes go with the server row itself.
    _SERVER_DATA_ORDER = (
        "pulsestats_events",                 # restricts event types; its participants cascade
        "pulsestats_periods",                # its stats, infos, players and awards cascade
        "pulsestats_award_definitions",
        "pulsestats_period_types",
        "pulsestats_player_sessions",
        "pulsestats_stat_changes",
        "pulsestats_event_types",            # their roles cascade
        "pulsestats_stat_definitions",       # values, changes, period and breakdown stats cascade
        "pulsestats_info_definitions",
        "pulsestats_entities",               # players, values, breakdowns cascade
        "pulsestats_entity_types",
    )
    _DELETE_CHUNK = 5000

    def delete_server(self, server_id: int) -> int:
        """
        Delete a server and everything it owns: its entities, players, stats, events, periods, awards, definitions
        and settings. Big tables go in chunks, so one delete never holds a lock for minutes. Not one transaction: a
        failure part way leaves the rest of the data, and running it again finishes the job.
        """
        for table in self._SERVER_DATA_ORDER:
            while self.db.execute(f"DELETE FROM {table} WHERE server_id = %s LIMIT {self._DELETE_CHUNK}",
                                  (server_id,)) >= self._DELETE_CHUNK:
                pass
        return self.db.execute("DELETE FROM pulsestats_servers WHERE id = %s", (server_id,))

    # ==================================================================================
    # Stat values of a listing, and which way they are going
    # ==================================================================================
    def stat_values_for(self, entity_ids: Collection[int],
                        stat_ids: Collection[int]) -> dict[int, dict[int, dict[str, Any]]]:
        """
        entity_id -> stat_id -> the stored row, for a whole page of a listing at once.

        A listing that shows the main stats of fifty players must not be fifty queries: this is the one that
        turns "the rows of this page" into their values. An entity with no row for a stat is simply absent, and
        the caller falls back to the definition's initial value.
        """
        if not entity_ids or not stat_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT entity_id, stat_id, value_int, value_real, value_text, updated_at "
            f"FROM pulsestats_stat_values "
            f"WHERE entity_id IN ({_placeholders(entity_ids)}) AND stat_id IN ({_placeholders(stat_ids)})",
            (*(int(entity_id) for entity_id in entity_ids), *(int(stat_id) for stat_id in stat_ids)),
        )
        values: dict[int, dict[int, dict[str, Any]]] = {}
        for row in rows:
            values.setdefault(int(row["entity_id"]), {})[int(row["stat_id"])] = row
        return values

    def stat_trends(self, server_id: int, entity_ids: Collection[int], stat_ids: Collection[int],
                    since: datetime, kind: str) -> dict[int, dict[int, float]]:
        """
        entity_id -> stat_id -> how much that stat moved since `since`, counted over periods of ONE kind.

        `pulsestats_period_stats.value` is the sum of the changes an entity made to a stat during one period, so
        summing it over the periods that started since a moment is exactly "what this player gained this week" -
        without a history table, and without recomputing anything. Admin edits do not count towards it, which is
        what makes it an honest trend.

        `kind` is not optional, and that is the whole point. A server's period kinds run *at the same time*: one
        kill is a row under the round, another under the map, another under the day, another under the week. The
        first version of this query summed every kind, so a player who had gained 10 kills was shown "+40" - the
        number grew with the number of period types the pack happened to define, which is why the arrows could
        not be trusted. Counting a single kind, whose periods tile the timeline instead of nesting inside each
        other, gives the real figure. The caller picks it (`listings.trend_kind`): the finest nested one.
        """
        if not entity_ids or not stat_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT ps.entity_id, ps.stat_id, SUM(ps.value) AS delta "
            f"FROM pulsestats_period_stats ps JOIN pulsestats_periods p ON p.id = ps.period_id "
            f"WHERE p.server_id = %s AND p.kind = %s AND p.started_at >= %s "
            f"  AND ps.entity_id IN ({_placeholders(entity_ids)}) AND ps.stat_id IN ({_placeholders(stat_ids)}) "
            f"GROUP BY ps.entity_id, ps.stat_id",
            (server_id, kind, since, *(int(entity_id) for entity_id in entity_ids),
             *(int(stat_id) for stat_id in stat_ids)),
        )
        trends: dict[int, dict[int, float]] = {}
        for row in rows:
            trends.setdefault(int(row["entity_id"]), {})[int(row["stat_id"])] = float(row["delta"] or 0.0)
        return trends

    def session_stat_trends(self, server_id: int, player_ids: Collection[int], stat_ids: Collection[int],
                            kind: str) -> dict[int, dict[int, float]]:
        """
        player_id -> stat_id -> how much that stat moved during the player's **most recent session**.

        "Up 1,284 over the last 7 days" is a true sentence that tells a reader nothing: of course a player who
        plays here has more kills than last week. What a listing is actually asked is "did they do well the last
        time they played", and a session is the unit that answers it - it is one sitting, it ends when they leave,
        and a player who has not been back since is not quietly credited with somebody else's week.

        The window is the latest session row (the open one when they are online), and the periods counted are
        the ones of `kind` that overlap it. A player who connected mid-map keeps that map's whole row, because
        the only changes it holds for them are the ones they made while connected.
        """
        if not player_ids or not stat_ids:
            return {}
        # The latest session of each player is picked first, in a derived table, and only then joined to the
        # periods and their stats. With the session filter as a correlated `s.id = (SELECT MAX(s2.id) ...)`,
        # MySQL 8.4 was free to start from pulsestats_period_stats instead: on the GunGame test server (26/11/2026,
        # 463k period_stats rows, kind 'map', 50 players) it scanned the whole table and re-ran the subquery for
        # every candidate session, 95M rows examined and 60 s for one players page. This shape reads 50 sessions,
        # the periods that overlap them and primary-key lookups on period_stats: 11 ms, same result.
        # STRAIGHT_JOIN makes that the order: left to itself, MySQL still starts from period_stats when the page is
        # mostly regulars, whose many sessions make the derived table look big.
        rows = self.db.fetch_all(
            f"SELECT STRAIGHT_JOIN ps.entity_id, ps.stat_id, SUM(ps.value) AS delta "
            # the latest session of each player, by id: the column is an AUTO_INCREMENT, so the newest row wins
            f"FROM (SELECT player_id, MAX(id) AS id FROM pulsestats_player_sessions "
            f"      WHERE server_id = %s AND player_id IN ({_placeholders(player_ids)}) "
            f"      GROUP BY player_id) latest "
            f"JOIN pulsestats_player_sessions s ON s.id = latest.id "
            f"JOIN pulsestats_periods p ON p.server_id = s.server_id AND p.kind = %s "
            f"  AND (p.ended_at IS NULL OR p.ended_at >= s.connected_at) "
            f"  AND p.started_at <= COALESCE(s.disconnected_at, UTC_TIMESTAMP()) "
            f"JOIN pulsestats_period_stats ps ON ps.period_id = p.id AND ps.entity_id = s.player_id "
            f"  AND ps.stat_id IN ({_placeholders(stat_ids)}) "
            f"GROUP BY ps.entity_id, ps.stat_id",
            (server_id, *(int(player_id) for player_id in player_ids), kind,
             *(int(stat_id) for stat_id in stat_ids)),
        )
        trends: dict[int, dict[int, float]] = {}
        for row in rows:
            trends.setdefault(int(row["entity_id"]), {})[int(row["stat_id"])] = float(row["delta"] or 0.0)
        return trends

    # ==================================================================================
    # Charts
    # ==================================================================================
    def period_player_counts(self, server_id: int, kind: str, limit: int = 30,
                             mode: str = "all") -> list[dict[str, Any]]:
        """
        How many players played in each of the last `limit` periods of a kind, oldest first.

        This is the server's activity graph: one point per map (or per day, week, month - whatever kinds the
        server's period types define), with the scope entity's name as the label, which for a map period is the
        map that was played.

        `mode` says which players (#774): "all" is everyone who played in it (pulsestats_period_players), "start"
        the players who were on the server when it started and "end" those still on it when it ended (now, for the
        one still open), both read from the sessions. A session goes on across a map change, so the players
        carried over to the next map are on it at its start.
        """
        if mode not in PERIOD_PLAYER_MODES:
            raise ValueError(f"mode is one of {', '.join(PERIOD_PLAYER_MODES)}, not {mode!r}")
        counted = ("(SELECT COUNT(*) FROM pulsestats_period_players pp WHERE pp.period_id = p.id)" if mode == "all"
                   else "0")
        rows = self.db.fetch_all(
            "SELECT p.id, p.started_at, p.ended_at, p.data, e.target_name AS scope_target_name, "
            f"{counted} AS players "
            "FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE p.server_id = %s AND p.kind = %s "
            "ORDER BY p.started_at DESC, p.id DESC LIMIT %s",
            (server_id, kind, int(limit)),
        )
        if mode != "all" and rows:
            present = self._players_present(server_id, rows, mode)
            for row in rows:
                row["players"] = present.get(int(row["id"]), 0)
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return list(reversed(rows))

    def _players_present(self, server_id: int, periods: Sequence[Mapping[str, Any]], mode: str) -> dict[int, int]:
        """
        period id -> how many players were on the server when it started or ended (a period_player_counts() mode).

        The sessions are read once for all the periods, from the oldest of those moments on. Counted period by
        period, each point of the graph read every session of the server: seconds, on a million of them.
        """
        now = utcnow()
        # the moment: its start, or its end - and the one still open ends now
        moments = [row["started_at"] if mode == "start" else row["ended_at"] or now for row in periods]
        moment = "p.started_at" if mode == "start" else "COALESCE(p.ended_at, %s)"
        after = ">" if mode == "start" else ">="
        ids = [int(row["id"]) for row in periods]
        rows = self.db.fetch_all(
            "SELECT p.id, COUNT(DISTINCT s.player_id) AS players "
            "FROM pulsestats_player_sessions s FORCE INDEX (idx_sessions_open) JOIN pulsestats_periods p "
            f"ON s.connected_at <= {moment} AND (s.disconnected_at IS NULL OR s.disconnected_at {after} {moment}) "
            "WHERE s.server_id = %s AND (s.disconnected_at IS NULL OR s.disconnected_at >= %s) AND s.connected_at <= %s "
            f"AND p.id IN ({_placeholders(ids)}) GROUP BY p.id",
            (*(() if mode == "start" else (now, now)), int(server_id), min(moments), max(moments), *ids))
        return {int(row["id"]): int(row["players"]) for row in rows}

    def players_tracked(self, server_ids: Sequence[int]) -> int:
        """How many players these servers have ever seen (#341): the dashboard's "tracking N players"."""
        ids = [int(server_id) for server_id in server_ids]
        if not ids:
            return 0
        row = self.db.fetch_one(
            f"SELECT COUNT(*) AS total FROM pulsestats_players p JOIN pulsestats_entities e ON e.id = p.entity_id "
            f"WHERE e.server_id IN ({_placeholders(ids)})", ids)
        return int(row["total"] or 0) if row else 0

    def activity_since(self, server_ids: Sequence[int], hours: int = 24) -> dict[str, int]:
        """
        The sessions of the last `hours` hours on these servers (#341): how many, by how many players, and the
        seconds of the closed ones (an open session's are written when it ends).

        A session was there during the window when it is still open or ended inside it. One that started inside
        it is one of those too (a session ends after it starts: the daemon writes both, and a crash closes it at
        its last heartbeat), so `connected_at` is not asked about: with it, the OR spanned two columns and MySQL
        read every session the servers ever had. Without it the condition is two ranges of idx_sessions_open
        (server_id, disconnected_at) per server - the open ones and the last day's - however old the table is.
        """
        ids = [int(server_id) for server_id in server_ids]
        if not ids:
            return {"sessions": 0, "players": 0, "playtime": 0}
        since = utcnow() - timedelta(hours=int(hours))
        row = self.db.fetch_one(
            "SELECT COUNT(*) AS sessions, COUNT(DISTINCT player_id) AS players, "
            "SUM(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.total')) AS UNSIGNED), 0)) AS playtime "
            f"FROM pulsestats_player_sessions WHERE server_id IN ({_placeholders(ids)}) "
            "AND (disconnected_at IS NULL OR disconnected_at >= %s)",
            (*ids, since))
        row = row or {}
        return {key: int(row.get(key) or 0) for key in ("sessions", "players", "playtime")}

    def stat_changes_since(self, server_id: int, kind: str, stat_ids: Collection[int],
                           hours: int = 24) -> dict[int, float]:
        """
        stat_id -> what every entity gained in it over the periods of `kind` that were open during the last
        `hours` hours (#341): the dashboard's "N headshots in the last 24 hours". One kind, so nothing is
        counted twice by periods nested in one another.
        """
        if not stat_ids:
            return {}
        since = utcnow() - timedelta(hours=int(hours))
        rows = self.db.fetch_all(
            "SELECT ps.stat_id, SUM(ps.value) AS total FROM pulsestats_period_stats ps "
            "JOIN pulsestats_periods pr ON pr.id = ps.period_id "
            f"WHERE pr.server_id = %s AND pr.kind = %s AND ps.stat_id IN ({_placeholders(stat_ids)}) "
            "AND (pr.ended_at IS NULL OR pr.ended_at >= %s) GROUP BY ps.stat_id",
            (int(server_id), kind, *(int(one) for one in stat_ids), since))
        return {int(row["stat_id"]): float(row["total"] or 0) for row in rows}

    def new_players_count(self, server_ids: Sequence[int], hours: int = 24) -> int:
        """
        How many players joined any of these servers for the first time over the last `hours` hours.

        The dashboard's "new players today" is this, not the sum of the new-players chart: the tile is shown to
        everyone who can see the overview, while the chart is only fetched when the site enables charts and the
        viewer may see them, and a tile that silently reads 0 because a graph was not asked for is a lie.
        """
        ids = [int(server_id) for server_id in server_ids]
        if not ids:
            return 0
        placeholders = ", ".join(["%s"] * len(ids))
        row = self.db.fetch_one(
            "SELECT COUNT(*) AS players FROM pulsestats_players p "
            "JOIN pulsestats_entities e ON e.id = p.entity_id "
            f"WHERE e.server_id IN ({placeholders}) "
            "AND p.first_joined >= (UTC_TIMESTAMP() - INTERVAL %s HOUR)",
            (*ids, int(hours)),
        )
        return int((row or {}).get("players") or 0)

    def new_players_per_hour(self, server_id: int, hours: int = 24) -> list[dict[str, Any]]:
        """
        How many players joined this server for the first time, per hour, over the last `hours` hours.

        Empty hours are not rows here - the caller fills the gaps, because a chart with holes in it lies about
        when nobody joined.

        The hour is a DATETIME (the moment cut to the hour), not a DATE_FORMAT string (#260). The driver
        hands back a string column whose result charset is `binary` as bytes, and `str(b"...")` never matched an
        hour of the window, so every bar was 0 while the "new players today" tile, which only counts, was right.
        """
        return self.db.fetch_all(
            "SELECT TIMESTAMP(DATE(p.first_joined), MAKETIME(HOUR(p.first_joined), 0, 0)) AS hour, "
            "COUNT(*) AS players "
            "FROM pulsestats_players p JOIN pulsestats_entities e ON e.id = p.entity_id "
            "WHERE e.server_id = %s AND p.first_joined >= (UTC_TIMESTAMP() - INTERVAL %s HOUR) "
            "GROUP BY hour ORDER BY hour",
            (server_id, int(hours)),
        )

    def entity_periods(self, server_id: int, entity_id: int | Collection[int], kind: str,
                       limit: int = 30) -> list[dict[str, Any]]:
        """
        The last `limit` periods of a kind this entity was part of, newest first.

        Part of, not "changed a stat in": a day somebody played and gained nothing is a day they played, and
        leaving it out would make the list say they were away. For a player that is `period_players`; every
        other entity type only ever appears through a stat it moved, so the second EXISTS never matches for one
        and costs nothing. A list of ids is a group's members (#385): the periods any of them was part of.
        """
        ids = _entity_ids(entity_id)
        if not ids:
            return []
        marks = _placeholders(ids)
        return self.db.fetch_all(
            "SELECT p.id, p.started_at, p.ended_at, p.data, e.target_name AS scope_target_name "
            "FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE p.server_id = %s AND p.kind = %s AND ("
            f"  EXISTS (SELECT 1 FROM pulsestats_period_stats ps WHERE ps.period_id = p.id AND ps.entity_id IN ({marks}))"
            "  OR EXISTS (SELECT 1 FROM pulsestats_period_players pp "
            f"             WHERE pp.period_id = p.id AND pp.player_id IN ({marks}))) "
            "ORDER BY p.started_at DESC, p.id DESC LIMIT %s",
            (server_id, kind, *ids, *ids, int(limit)),
        )

    def entity_period_stats(self, entity_id: int | Collection[int],
                            period_ids: Collection[int]) -> list[dict[str, Any]]:
        """
        Every stat this entity moved in those periods - all of them, not a chosen few.

        `entity_stat_history` asks for named stats because a chart draws named lines. A day is read the other
        way round: the days are picked first (`entity_periods`) and then whatever moved in them, because which
        stats a day is about is the answer, not the question.

        A list of ids is a group's members (#385): what they gained together, summed, with no `end_value` - the
        members of one period are not all of the group, so the sum of where they stood is nobody's total.
        """
        if not period_ids:
            return []
        if not isinstance(entity_id, int):
            ids = _entity_ids(entity_id)
            if not ids:
                return []
            # STRAIGHT_JOIN: the few periods first, then each one's rows by the primary key. Left to itself the
            # planner range-scanned idx_period_stats_entity for thousands of members instead: 5.9 s for a country
            # of 20k players over 2M rows, 65 ms this way.
            return self.db.fetch_all(
                f"SELECT STRAIGHT_JOIN ps.period_id, ps.stat_id, SUM(ps.value) AS value, NULL AS start_value, "
                f"NULL AS end_value FROM pulsestats_periods p JOIN pulsestats_period_stats ps ON ps.period_id = p.id "
                f"WHERE p.id IN ({_placeholders(period_ids)}) AND ps.entity_id IN ({_placeholders(ids)}) "
                f"GROUP BY ps.period_id, ps.stat_id",
                (*(int(period_id) for period_id in period_ids), *ids),
            )
        rows = self.db.fetch_all(
            f"SELECT ps.period_id, ps.stat_id, ps.value, ps.start_value, ps.end_value "
            f"FROM pulsestats_period_stats ps "
            f"WHERE ps.entity_id = %s AND ps.period_id IN ({_placeholders(period_ids)})",
            (entity_id, *(int(period_id) for period_id in period_ids)),
        )
        for row in rows:
            row["start_value"] = json_loads_maybe(row["start_value"])
            row["end_value"] = json_loads_maybe(row["end_value"])
        return rows

    def group_best(self, info_id: int, value: str, stat_ids: Collection[int], limit: int = 3,
                   exclude_hidden_players: bool = True,
                   rules: RankingRules | None = None) -> dict[int, list[dict[str, Any]]]:
        """
        stat id -> the `limit` best of the entities whose info holds `value` (a clan's players), the best first: every
        stat of a group's page in one query. Ordered and filtered as leaderboard() does, so the first one here is the
        first one of that stat's ranking narrowed to the group. A 0 is nobody's best.
        """
        if not stat_ids:
            return {}
        number = "COALESCE(v.value_int, v.value_real)"
        ruled, ruled_params = (rules or RankingRules()).clause()
        rows = self.db.fetch_all(
            "SELECT best.stat_id, best.place, COALESCE(best.value_int, best.value_real) AS value, e.id, e.target_name, "
            "e.data, p.current_name FROM ("
            "  SELECT v.stat_id, v.entity_id, v.value_int, v.value_real, "
            f"  ROW_NUMBER() OVER (PARTITION BY v.stat_id ORDER BY {number} DESC, v.entity_id) AS place "
            "  FROM pulsestats_info_values iv JOIN pulsestats_stat_values v ON v.entity_id = iv.entity_id "
            "  JOIN pulsestats_entities e ON e.id = v.entity_id "
            "  LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"  WHERE iv.info_id = %s AND iv.value_key = %s AND v.stat_id IN ({_placeholders(stat_ids)}) "
            f"  AND {number} > 0 {_RANK_VISIBILITY if exclude_hidden_players else ''}{ruled}"
            ") best JOIN pulsestats_entities e ON e.id = best.entity_id "
            "LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            "WHERE best.place <= %s ORDER BY best.stat_id, best.place",
            (int(info_id), str(value), *(int(one) for one in stat_ids), *ruled_params, int(limit)))
        best: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
            best.setdefault(int(row["stat_id"]), []).append(row)
        return best

    def group_ranked(self, info_id: int, value: str, exclude_hidden_players: bool = True,
                     rules: RankingRules | None = None) -> list[dict[str, Any]]:
        """The members of a group that a ranking counts, by id: whom a formula is worked out for (group_best has the rest)."""
        ruled, ruled_params = (rules or RankingRules()).clause()
        rows = self.db.fetch_all(
            "SELECT e.id, e.target_name, e.data, p.current_name FROM pulsestats_info_values iv "
            "JOIN pulsestats_entities e ON e.id = iv.entity_id LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE iv.info_id = %s AND iv.value_key = %s {_RANK_VISIBILITY if exclude_hidden_players else ''}{ruled}"
            "ORDER BY e.id", (int(info_id), str(value), *ruled_params))
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows

    def entity_scopes(self, server_id: int, entity_id: int | Collection[int], kind: str, since: datetime,
                      players: bool) -> list[dict[str, Any]]:
        """
        The periods of `kind` (the maps) still running after `since` that this entity - or any member of a group - had
        a part in, oldest first: what each was about ({"scope_id", "target_name", "type_id"}), when it ran, and
        `active_seconds`, how long they were playing in it (NULL when that is not known, and for what is no player).

        A map had a part in its own periods and a weapon in the ones it moved a stat in; a player in the ones they
        were in, moved or not (see entity_periods).
        """
        ids = _entity_ids(entity_id)
        if not ids:
            return []
        marks = _placeholders(ids)
        columns = "p.id, p.started_at, p.ended_at, e.id AS scope_id, e.target_name, e.type_id"
        if players:
            # one player: from their own rows. A group: the periods first, for the reason in entity_period_stats
            hint, tables = ("", "pulsestats_period_players pp JOIN pulsestats_periods p ON p.id = pp.period_id") \
                if len(ids) == 1 else ("STRAIGHT_JOIN ", "pulsestats_periods p JOIN pulsestats_period_players pp "
                                                         "ON pp.period_id = p.id")
            return self.db.fetch_all(
                f"SELECT {hint}{columns}, SUM(pp.active_seconds) AS active_seconds FROM {tables} "
                "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
                f"WHERE p.server_id = %s AND p.kind = %s AND (p.ended_at IS NULL OR p.ended_at > %s) "
                f"AND pp.player_id IN ({marks}) GROUP BY p.id, p.started_at, p.ended_at, e.id, e.target_name, e.type_id "
                "ORDER BY p.started_at, p.id",
                (int(server_id), kind, since, *ids))
        return self.db.fetch_all(
            f"SELECT {columns}, NULL AS active_seconds FROM pulsestats_periods p "
            "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE p.server_id = %s AND p.kind = %s AND (p.ended_at IS NULL OR p.ended_at > %s) "
            f"AND (p.scope_entity_id IN ({marks}) OR EXISTS (SELECT 1 FROM pulsestats_period_stats ps "
            f"WHERE ps.period_id = p.id AND ps.entity_id IN ({marks}))) ORDER BY p.started_at, p.id",
            (int(server_id), kind, since, *ids, *ids))

    def period_ranking(self, period_ids: Collection[int], stat_id: int, type_id: int, limit: int | None = 50,
                       offset: int = 0, exclude_hidden_players: bool = True,
                       search: str | None = None, info_id: int | None = None,
                       info_value: str | None = None,
                       rules: RankingRules | None = None, who: str = "moved",
                       descending: bool = True) -> tuple[list[dict[str, Any]], int]:
        """
        One page of a type ranked by what one stat GAINED over those periods - the leaderboard of a day - from the
        most, or from the least without `descending`. `limit` None is everybody.

        `leaderboard` ranks by the stored value, which is what somebody has ever done; this ranks by the
        counters a period kept, which is what they did while it was open. Several periods are summed because a
        day is a date and not a row: a day that was closed by hand and opened again is two rows of the same day.

        The sum is taken first and joined afterwards, so the JSON `data` column is never part of a GROUP BY.
        Somebody who played that day but never moved this stat has no row and is not ranked: they gained
        nothing on it, and the page says who did. `who` asks for them too: "all" is everybody who played in those
        periods, 0 when they never moved it, and "unchanged" only the ones it came to nothing for.

        `info_id` + `info_value` is the exact match on one info that list_players() has, and for the same
        reason: a country's page IS the players page narrowed to its people, so the day it ranks has to be
        narrowed the same way or the country's "today" is everybody's (#231).
        """
        if not period_ids:
            return [], 0
        conditions, params = ["e.type_id = %s"], [int(type_id)]
        if search:
            steam, steam_params = _steam_match(search)
            conditions.append(f"(p.current_name LIKE %s OR e.target_name LIKE %s{steam})")
            params += [f"%{search}%", f"%{search}%", *steam_params]
        if info_id is not None and info_value is not None:
            # info_value is a JSON column, so a stored string is quoted inside it
            conditions.append("EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
                              "AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s)")
            params += [int(info_id), str(info_value)]
        ruled, ruled_params = (rules or RankingRules()).clause()
        if ruled:
            conditions.append(ruled.removeprefix("AND ").strip())
            params += ruled_params
        visibility = _RANK_VISIBILITY if exclude_hidden_players else ""
        gained = (f"SELECT ps.entity_id, SUM(ps.value) AS value FROM pulsestats_period_stats ps "
                  f"WHERE ps.stat_id = %s AND ps.period_id IN ({_placeholders(period_ids)}) GROUP BY ps.entity_id")
        gained_params = [int(stat_id), *(int(period_id) for period_id in period_ids)]
        if who != "moved":
            gained = (f"SELECT played.entity_id, COALESCE(moved.value, 0) AS value FROM ("
                      f"SELECT player_id AS entity_id FROM pulsestats_period_players "
                      f"WHERE period_id IN ({_placeholders(period_ids)}) "
                      f"UNION SELECT entity_id FROM ({gained}) gainers) played "
                      f"LEFT JOIN ({gained}) moved ON moved.entity_id = played.entity_id")
            gained_params = [*(int(period_id) for period_id in period_ids), *gained_params, *gained_params]
        if who == "unchanged":
            conditions.append("t.value = 0")
        source = (f"FROM ({gained}) t JOIN pulsestats_entities e ON e.id = t.entity_id "
                  f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
                  f"WHERE {' AND '.join(conditions)} {visibility}")
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total {source}", (*gained_params, *params))
        page, page_params = ("", ()) if limit is None else (" LIMIT %s OFFSET %s", (int(limit), int(offset)))
        rows = self.db.fetch_all(
            f"SELECT e.id, e.target_name, e.data, p.current_name, p.first_joined, p.last_seen, p.hide_rank, "
            f"p.hide_profile, p.current_ip, t.value {source} "
            f"ORDER BY t.value {'DESC' if descending else 'ASC'}, e.id{page}",
            (*gained_params, *params, *page_params),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows, int(total["total"]) if total else 0

    def period_gains_for(self, period_ids: Collection[int], entity_ids: Collection[int],
                         stat_ids: Collection[int]) -> dict[int, dict[int, float]]:
        """entity id -> stat id -> what it gained over those periods: the other columns of a page of `period_ranking`."""
        if not period_ids or not entity_ids or not stat_ids:
            return {}
        rows = self.db.fetch_all(
            f"SELECT ps.entity_id, ps.stat_id, SUM(ps.value) AS value FROM pulsestats_period_stats ps "
            f"WHERE ps.period_id IN ({_placeholders(period_ids)}) AND ps.entity_id IN ({_placeholders(entity_ids)}) "
            f"AND ps.stat_id IN ({_placeholders(stat_ids)}) GROUP BY ps.entity_id, ps.stat_id",
            (*(int(value) for value in period_ids), *(int(value) for value in entity_ids),
             *(int(value) for value in stat_ids)),
        )
        gains: dict[int, dict[int, float]] = {}
        for row in rows:
            gains.setdefault(int(row["entity_id"]), {})[int(row["stat_id"])] = float(row["value"] or 0.0)
        return gains

    def entity_history_kinds(self, entity_id: int | Collection[int], stat_ids: Collection[int],
                             server_id: int | None = None) -> dict[str, int]:
        """
        period kind -> how many rows this entity has under it.

        Which kind to chart cannot be decided from the server's period types alone: a server defines maps, days
        and weeks, but a given player may only have ever been counted in one of them. Asking first is what keeps
        a profile from drawing three empty charts and calling it "no history".

        A list of ids is a group's members (#385), and for them the number is 1: whether any of them has a row
        under the kind, which is all the chart needs. Counting every row of thousands of members made the planner
        walk every period of `server_id` (or of every server without it) and read the whole table, 7 s for a
        country of 20k players over 2M rows; the EXISTS stops at the first row, 45 ms.
        """
        ids = _entity_ids(entity_id)
        if not stat_ids or not ids:
            return {}
        if not isinstance(entity_id, int):
            on_server = "AND p.server_id = %s " if server_id is not None else ""
            kinds_of = "WHERE server_id = %s" if server_id is not None else ""
            server_params = [int(server_id)] if server_id is not None else []
            rows = self.db.fetch_all(
                f"SELECT k.kind, EXISTS (SELECT 1 FROM pulsestats_periods p "
                f"JOIN pulsestats_period_stats ps ON ps.period_id = p.id WHERE p.kind = k.kind {on_server}"
                f"AND ps.entity_id IN ({_placeholders(ids)}) AND ps.stat_id IN ({_placeholders(stat_ids)})) AS total "
                f"FROM (SELECT DISTINCT kind FROM pulsestats_periods {kinds_of}) k",
                (*server_params, *ids, *(int(stat_id) for stat_id in stat_ids), *server_params),
            )
            return {str(row["kind"]): int(row["total"]) for row in rows if row["total"]}
        rows = self.db.fetch_all(
            f"SELECT p.kind, COUNT(*) AS total "
            f"FROM pulsestats_period_stats ps JOIN pulsestats_periods p ON p.id = ps.period_id "
            f"WHERE ps.entity_id IN ({_placeholders(ids)}) AND ps.stat_id IN ({_placeholders(stat_ids)}) "
            f"GROUP BY p.kind",
            (*ids, *(int(stat_id) for stat_id in stat_ids)),
        )
        return {str(row["kind"]): int(row["total"]) for row in rows}

    def entity_stat_history(self, entity_id: int | Collection[int], stat_ids: Collection[int], kind: str,
                            limit: int = 30, server_id: int | None = None) -> list[dict[str, Any]]:
        """
        One entity's stats over the last `limit` periods of a kind, oldest first.

        `end_value` is what the stat stood at when the period closed and `value` is what it gained during it, so
        the same rows draw either "how far they have come" or "what they did that map".

        A list of ids is a group's members (#385): what they gained together in each of the last `limit` periods
        of the kind (on `server_id`) any of them has a row in, summed, and no `end_value` (see
        entity_period_stats). Those periods are picked first, newest first, each by an EXISTS on its own rows, and
        only their rows are summed. Grouping every row of thousands of members before the LIMIT read the whole
        table: 5.9 s for a country of 400 players, and 7 s for one of 20k, over 2M rows; 0.1 s this way.
        """
        if not stat_ids:
            return []
        if not isinstance(entity_id, int):
            ids = _entity_ids(entity_id)
            if not ids:
                return []
            members = f"ps.entity_id IN ({_placeholders(ids)}) AND ps.stat_id IN ({_placeholders(stat_ids)})"
            member_params = [*ids, *(int(stat_id) for stat_id in stat_ids)]
            on_server = "AND p.server_id = %s " if server_id is not None else ""
            server_params = [int(server_id)] if server_id is not None else []
            rows = self.db.fetch_all(
                f"SELECT ps.stat_id, SUM(ps.value) AS value, NULL AS start_value, NULL AS end_value, "
                f"p.id AS period_id, p.started_at, p.ended_at, e.target_name AS scope_target_name "
                f"FROM (SELECT p.id FROM pulsestats_periods p WHERE p.kind = %s {on_server}"
                f"AND EXISTS (SELECT 1 FROM pulsestats_period_stats ps WHERE ps.period_id = p.id AND {members}) "
                f"ORDER BY p.started_at DESC, p.id DESC LIMIT %s) chosen "
                f"JOIN pulsestats_periods p ON p.id = chosen.id "
                f"JOIN pulsestats_period_stats ps ON ps.period_id = p.id "
                f"LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
                f"WHERE {members} GROUP BY ps.stat_id, p.id, p.started_at, p.ended_at, e.target_name "
                f"ORDER BY p.started_at DESC, p.id DESC",
                (kind, *server_params, *member_params, int(limit), *member_params),
            )
            return list(reversed(rows))
        rows = self.db.fetch_all(
            f"SELECT ps.stat_id, ps.value, ps.start_value, ps.end_value, p.id AS period_id, p.started_at, "
            f"p.ended_at, e.target_name AS scope_target_name "
            f"FROM pulsestats_period_stats ps JOIN pulsestats_periods p ON p.id = ps.period_id "
            f"LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            f"WHERE ps.entity_id = %s AND ps.stat_id IN ({_placeholders(stat_ids)}) AND p.kind = %s "
            f"ORDER BY p.started_at DESC, p.id DESC LIMIT %s",
            (entity_id, *(int(stat_id) for stat_id in stat_ids), kind, int(limit) * max(1, len(stat_ids))),
        )
        for row in rows:
            row["start_value"] = json_loads_maybe(row["start_value"])
            row["end_value"] = json_loads_maybe(row["end_value"])
        return list(reversed(rows))

    # ==================================================================================
    # Dashboard
    # ==================================================================================
    def server_totals(self, server_id: int, player_type_id: int | None = None) -> dict[str, int]:
        """A few counts for the server overview, in one round trip each (they are COUNT(*) on indexed columns)."""
        totals: dict[str, int] = {}
        queries = {
            "entities": ("SELECT COUNT(*) AS total FROM pulsestats_entities WHERE server_id = %s", (server_id,)),
            "events": ("SELECT COUNT(*) AS total FROM pulsestats_events WHERE server_id = %s", (server_id,)),
            "periods": ("SELECT COUNT(*) AS total FROM pulsestats_periods WHERE server_id = %s", (server_id,)),
            "sessions": ("SELECT COUNT(*) AS total FROM pulsestats_player_sessions WHERE server_id = %s", (server_id,)),
        }
        for key, (query, params) in queries.items():
            row = self.db.fetch_one(query, params)
            totals[key] = int(row["total"]) if row else 0
        if player_type_id is not None:
            # People and bots are both player entities; a bot's target_name is SourceMod's "BOT…" auth id
            # (player/PlayerManager.is_bot_id), which is the only thing that tells them apart. Counting them
            # together made "players known" a number nobody could use: a server running twenty bots has twenty
            # player entities that never were people.
            row = self.db.fetch_one(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN UPPER(target_name) LIKE 'BOT%%' THEN 1 ELSE 0 END) AS bots "
                "FROM pulsestats_entities WHERE type_id = %s",
                (player_type_id,),
            )
            total = int(row["total"]) if row else 0
            bots = int(row["bots"] or 0) if row else 0
            totals["players"] = total - bots
            totals["bots"] = bots
            totals["player_entities"] = total
        return totals
