"""
core/Repository.py

ALL SQL of the project lives in this one class.

Every method here is SYNCHRONOUS and blocking.  Code running inside the asyncio loop calls them
through `await asyncio.to_thread(repo.method, ...)`.  Rule used everywhere: worker threads only
touch the database, they never touch the in-memory objects (no data races).
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Collection, Mapping, Sequence

from pulsestats.Constants import ValueType
from pulsestats.core.Batch import FlushBatch
from pulsestats.core.DatabaseHandler import DatabaseHandler, retry_on_lock_conflict
from pulsestats.utils.common import is_bot_id, json_loads_maybe, utcnow

# Columns of pulsestats_servers that update_server_runtime() may write.
_SERVER_RUNTIME_COLUMNS = {"is_online", "current_players_count", "max_players_count", "last_connected", "name"}


def _db_value(value_type: ValueType, value: Any) -> Any:
    """Python value -> value for the typed column (bools are stored as 0/1)."""
    return int(value) if value_type is ValueType.BOOL else value


def _json_or_null(value: Any) -> str | None:
    """A nullable JSON column: None stays SQL NULL (not the JSON literal null)."""
    return None if value is None else json.dumps(value)


def _placeholders(values: Collection[Any]) -> str:
    """"%s, %s, ..." for a dynamic IN (...) clause, one per value. `values` is never empty where this is used."""
    return ", ".join(["%s"] * len(values))


VALUE_COLUMNS = ("value_int", "value_real", "value_text")

# How long stat_ranked_count() is kept: it counts every ranked row (~130 ms for a stat of 139k players), and `!rank`
# and every end-of-session summary ask it (17/12/2026)
RANKED_COUNT_SECONDS = 60.0
FILTER_OPS = ("==", "!=", ">", ">=", "<", "<=")


@dataclass(frozen=True)
class RankingRules:
    """
    The players a server's ranking leaves out, and the rank numbers too (Server.ranking_rules): the bots, unless
    `RankingShowBots` shows them, and the players not seen since `active_since` (`RankingInactiveDays`, 90 by
    default) - a search still finds them, their profile still opens, they are only not ranked.

    `clause()` is the SQL of it for a query of a players' ranking that has the entity as `e` and its player row (a
    LEFT JOIN) as `p`: the callers give rules to a ranking of players only. A player whose last visit is unknown
    (no row, or NULL) is kept: nothing says they went away.
    """
    hide_bots: bool = False
    active_since: datetime | None = None

    @property
    def active(self) -> bool:
        return self.hide_bots or self.active_since is not None

    def clause(self, entity: str = "e", player: str = "p") -> tuple[str, list[Any]]:
        """Only ever given to a ranking of players: a bot is left out by its name, profile row or not."""
        sql = ""
        params: list[Any] = []
        if self.hide_bots:
            # a bot's target name is "BOT..." (utils.common.is_bot_id)
            sql += f"AND {entity}.target_name NOT LIKE %s "
            params.append("BOT%")
        if self.active_since is not None:
            sql += (f"AND ({player}.entity_id IS NULL OR {player}.last_seen IS NULL "
                    f"OR {player}.last_seen >= %s) ")
            params.append(self.active_since)
        return sql, params

    def keeps(self, target_name: Any, last_seen: datetime | None, is_player: bool = True) -> bool:
        """The same question for one player in memory: are they in the ranking?"""
        if not is_player:
            return True
        if self.hide_bots and is_bot_id(target_name):
            return False
        return self.active_since is None or last_seen is None or last_seen >= self.active_since


def stat_filter_clause(stat_filter: tuple[int, str, str, Any]) -> tuple[str, list[Any]]:
    """
    `(stat_id, column, op, value)` as a condition on `e`: its stored value of the stat compares to `value` (a
    sub-type by a stat, #329). An entity with no row for the stat has no value to compare, so it is not held.
    """
    stat_id, column, op, value = stat_filter
    if column not in VALUE_COLUMNS or op not in FILTER_OPS:
        raise ValueError(f"Cannot filter by {column!r} {op!r}")
    sql_op = {"==": "=", "!=": "<>"}.get(op, op)
    return (f"EXISTS (SELECT 1 FROM pulsestats_stat_values fv WHERE fv.entity_id = e.id AND fv.stat_id = %s "
            f"AND fv.{column} {sql_op} %s)", [int(stat_id), value])


def holders_stat_totals(db: DatabaseHandler, info_id: int, stat_ids: Collection[int],
                        values: Collection[str] | None = None) -> dict[str, dict[int, dict[str, Any]]]:
    """
    What the players holding each value of one info did together: `{"FR": {stat_id: {...}}}`.

    For every (value, stat) pair, `valued` is how many of those players have a row for the stat, `sum_int` /
    `sum_real` their total in each numeric column and `max_int` / `max_real` the biggest one - the caller
    picks the column of the stat's type and the aggregate its meaning allows, and adds the `initial` of the
    players with no row (entity/combined.py).

    One GROUP BY over the player -> country link and the values, never a query per player: this is what a
    country's combined stats, the columns of the listing of countries and `get group` in game are made of.
    `values` narrows it to the codes asked for.

    By `value_key` (migration 020), the unquoted value cut to a target name's length, which is all a group's
    value is ever matched against: its index finds the holders of one value in a range, and groups them, without
    reading every row of the info and unquoting its JSON.
    """
    if not stat_ids:
        return {}
    conditions = ["iv.info_id = %s", f"sv.stat_id IN ({_placeholders(stat_ids)})"]
    params: list[Any] = [int(info_id), *(int(one) for one in stat_ids)]
    if values is not None:
        if not values:
            return {}
        conditions.append(f"iv.value_key IN ({_placeholders(values)})")
        params += [str(value) for value in values]
    rows = db.fetch_all(
        "SELECT iv.value_key AS holder, sv.stat_id, COUNT(*) AS valued, "
        "SUM(sv.value_int) AS sum_int, SUM(sv.value_real) AS sum_real, "
        "MAX(sv.value_int) AS max_int, MAX(sv.value_real) AS max_real "
        "FROM pulsestats_info_values iv "
        "JOIN pulsestats_stat_values sv ON sv.entity_id = iv.entity_id "
        f"WHERE {' AND '.join(conditions)} "
        "GROUP BY iv.value_key, sv.stat_id", params)
    totals: dict[str, dict[int, dict[str, Any]]] = {}
    for row in rows:
        if row["holder"] is None:
            continue
        totals.setdefault(str(row["holder"]), {})[int(row["stat_id"])] = {
            "valued": int(row["valued"] or 0),
            "sum_int": row["sum_int"], "sum_real": row["sum_real"],
            "max_int": row["max_int"], "max_real": row["max_real"],
        }
    return totals


def _not_in(column: str, type_ids: Collection[int]) -> tuple[str, tuple[int, ...]]:
    """"<column> NOT IN (%s, ...)" + its params. type_ids is never empty: the player type is always in it."""
    ids = tuple(type_ids)
    return f"{column} NOT IN ({_placeholders(ids)})", ids


_PERIOD_STATS_UPSERT = (
    "INSERT INTO pulsestats_period_stats (period_id, entity_id, stat_id, value, start_value, end_value) VALUES (%s, %s, %s, %s, %s, %s) "
    "ON DUPLICATE KEY UPDATE value = VALUES(value), start_value = VALUES(start_value), end_value = VALUES(end_value)")
_PERIOD_INFOS_UPSERT = (
    "INSERT INTO pulsestats_period_infos (period_id, entity_id, info_id, start_value, end_value) VALUES (%s, %s, %s, %s, %s) "
    "ON DUPLICATE KEY UPDATE start_value = VALUES(start_value), end_value = VALUES(end_value)")
# not INSERT IGNORE: it would also hide a foreign key error, only an already known player is skipped
_PERIOD_PLAYERS_INSERT = ("INSERT INTO pulsestats_period_players (period_id, player_id, active_seconds) VALUES (%s, %s, %s) "
                          "ON DUPLICATE KEY UPDATE active_seconds = COALESCE(VALUES(active_seconds), active_seconds)")


# How long a player was PLAYING (not AFK, not spectating) during the period `p`, [start, end): what the daemon counted
# (pulsestats_period_players.active_seconds, PeriodManager.count_active), or for a period from before it did, their
# sessions of that server clipped to the window, each by the part of it they were active. `{start}` and `{end}` are
# SQL expressions (a column or %s); a session still open counts up to `end`.
_SESSION_PART = "CAST(JSON_UNQUOTE(JSON_EXTRACT(COALESCE(s.session_seconds, s.live_seconds), '$.%s')) AS SIGNED)"
_PRESENCE_SECONDS = (
    "COALESCE(pp.active_seconds, (SELECT ROUND(SUM(GREATEST(0, TIMESTAMPDIFF(SECOND, GREATEST(s.connected_at, {start}), "
    "LEAST(COALESCE(s.disconnected_at, {end}), {end}))) * LEAST(1, COALESCE("
    + _SESSION_PART.replace("%s", "active") + " / NULLIF(" + _SESSION_PART.replace("%s", "total") + ", 0), 1)))) "
    "FROM pulsestats_player_sessions s WHERE s.server_id = p.server_id AND s.player_id = pp.player_id "
    "AND s.connected_at < {end} AND (s.disconnected_at IS NULL OR s.disconnected_at > {start})), 0)")

# Whether a period is one more "times played" for its players: not one that never had MinPlayers (Period.uncounted).
_PERIOD_COUNTS = "IF(JSON_EXTRACT(p.data, '$.uncounted') IS NULL, 1, 0)"

# A closed period's players and their counters, added to the per-scope totals (EntityType.breakdown_period). The rows
# are the ones the close has just written, so the totals are exactly what the period kept - and it happens in the
# same transaction, so the period is either still open (counted live by the readers below) or in the totals, never
# both and never neither.
_BREAKDOWN_STATS_ROLLUP = (
    "INSERT INTO pulsestats_breakdown_stats (scope_entity_id, player_id, stat_id, value) "
    "SELECT p.scope_entity_id, ps.entity_id, ps.stat_id, ps.value FROM pulsestats_period_stats ps "
    "JOIN pulsestats_periods p ON p.id = ps.period_id "
    "JOIN pulsestats_entities e ON e.id = ps.entity_id AND e.type_id = %s "
    "WHERE ps.period_id = %s AND p.scope_entity_id IS NOT NULL AND ps.value <> 0 "
    "ON DUPLICATE KEY UPDATE value = pulsestats_breakdown_stats.value + VALUES(value)")
_BREAKDOWN_PLAYERS_ROLLUP = (
    "INSERT INTO pulsestats_breakdown_players (scope_entity_id, player_id, periods, seconds, last_at) "
    "SELECT p.scope_entity_id, pp.player_id, " + _PERIOD_COUNTS + ", "
    + _PRESENCE_SECONDS.format(start="p.started_at", end="%s") + ", %s "
    "FROM pulsestats_period_players pp JOIN pulsestats_periods p ON p.id = pp.period_id "
    "WHERE pp.period_id = %s AND p.scope_entity_id IS NOT NULL "
    "ON DUPLICATE KEY UPDATE periods = pulsestats_breakdown_players.periods + VALUES(periods), "
    "seconds = pulsestats_breakdown_players.seconds + VALUES(seconds), "
    "last_at = GREATEST(pulsestats_breakdown_players.last_at, VALUES(last_at))")


_EVENTS_INSERT = ("INSERT IGNORE INTO pulsestats_events "
                  "(server_id, event_type_id, server_seq, event_data, occurred_at, received_at) VALUES (%s, %s, %s, %s, %s, %s)")
_EVENTS_CHUNK = 500       # rows per multi-row statement: well under max_allowed_packet with a few KB of payload each
# ids per query of load_stat_values_for()
_STAT_VALUES_CHUNK = 1000


def _write_events(cur: Any, events: list[Any]) -> None:
    """
    The raw events of a flush and their participants, in a few statements whatever their number.

    One INSERT per event (and one more for its participants) was 2N round trips inside the flush transaction. Now:
    the seqs already stored are read first (a replayed (server_id, server_seq) is skipped, as INSERT IGNORE did,
    and so are its participants: a "poison row" must not fail the batch forever), the new events go in as
    multi-row INSERTs (executemany), their ids are read back by that same unique key, and every participant goes
    in with one executemany. An event without a seq (the daemon's own) has no key to find it by, so it is still
    inserted alone and read by lastrowid.

    The rows go in in the order of `events`: every page reads them by id, newest first, so a player's connection
    stored after the kills that followed it would be shown as the latest thing that happened.
    """
    keyed: dict[tuple[int, int], Any] = {}
    for event in events:
        if event.seq is not None:
            keyed.setdefault((event.server_id, event.seq), event)    # twice in one batch: the first one counts
    participants: list[tuple[int, str, int]] = []
    if keyed:
        for stored in _stored_events(cur, keyed, "server_seq"):
            del keyed[(stored["server_id"], int(stored["server_seq"]))]
    run: list[tuple] = []                                             # the events with a seq since the last one without
    for event in events:
        if event.seq is not None:
            if keyed.get((event.server_id, event.seq)) is event:
                run.append(_event_row(event))
            continue
        _insert_events(cur, run)
        run = []
        cur.execute(_EVENTS_INSERT, _event_row(event))
        if cur.rowcount and event.participants:
            participants += [(cur.lastrowid, role, entity_id) for role, entity_id in event.participants.items()]
    _insert_events(cur, run)
    if any(event.participants for event in keyed.values()):
        for stored in _stored_events(cur, keyed, "id, server_seq"):
            event = keyed[(stored["server_id"], int(stored["server_seq"]))]
            participants += [(int(stored["id"]), role, entity_id) for role, entity_id in event.participants.items()]
    for start in range(0, len(participants), _EVENTS_CHUNK):
        cur.executemany("INSERT INTO pulsestats_event_participants (event_id, role_key, entity_id) VALUES (%s, %s, %s)",
                        participants[start:start + _EVENTS_CHUNK])


def _insert_events(cur: Any, rows: list[tuple]) -> None:
    for start in range(0, len(rows), _EVENTS_CHUNK):
        cur.executemany(_EVENTS_INSERT, rows[start:start + _EVENTS_CHUNK])


def _event_row(event: Any) -> tuple:
    return (event.server_id, event.event_type_id, event.seq, json.dumps(event.data), event.occurred_at, event.received_at)


def _stored_events(cur: Any, keys: Collection[tuple[int, int]], columns: str) -> list[dict[str, Any]]:
    """The stored events among these (server_id, seq) keys, by the unique key uq_event_seq, each with its server_id."""
    by_server: dict[int, list[int]] = {}
    for server_id, seq in keys:
        by_server.setdefault(server_id, []).append(seq)
    rows: list[dict[str, Any]] = []
    for server_id, seqs in by_server.items():
        for start in range(0, len(seqs), _EVENTS_CHUNK):
            chunk = seqs[start:start + _EVENTS_CHUNK]
            cur.execute(f"SELECT {columns} FROM pulsestats_events WHERE server_id = %s "
                        f"AND server_seq IN ({_placeholders(chunk)})", (server_id, *chunk))
            rows += [{**row, "server_id": server_id} for row in cur.fetchall()]
    return rows


def _write_period_rows(cur: Any, stats: list[tuple], infos: list[tuple], players: list[tuple]) -> None:
    """The rows of pulsestats_period_stats / _infos / _players (a flush and a period close write the same way)."""
    if stats:
        cur.executemany(_PERIOD_STATS_UPSERT, [(p, e, s, v, _json_or_null(start), _json_or_null(end))
                                               for p, e, s, v, start, end in stats])
    if infos:
        cur.executemany(_PERIOD_INFOS_UPSERT, [(p, e, i, _json_or_null(start), _json_or_null(end))
                                               for p, e, i, start, end in infos])
    if players:
        cur.executemany(_PERIOD_PLAYERS_INSERT, players)


class Repository:
    def __init__(self, db: DatabaseHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.db = db
        self._ranked_counts: dict[tuple, tuple[float, int]] = {}       # stat_ranked_count(): key -> (when, total)

    # ======================================================================================
    # Games / servers
    # ======================================================================================
    def load_games(self) -> list[dict[str, Any]]:
        return self.db.fetch_all("SELECT id, name, short_name, hidden, image, thumbnail FROM pulsestats_games")

    def load_servers(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT id, game_id, token_hash, name, name_from_hostname, short_name, ip, port, hidden, disabled, last_event_seq, "
            "main_player_stat, image, thumbnail FROM pulsestats_servers"
        )

    def load_server_config(self, server_id: int) -> dict[str, Any]:
        """key -> decoded JSON value (the table stores JSON so types survive: 1 stays int, true stays bool)."""
        rows = self.db.fetch_all(
            "SELECT config_key, config_value FROM pulsestats_servers_config WHERE server_id = %s", (server_id,)
        )
        return {row["config_key"]: json_loads_maybe(row["config_value"]) for row in rows}

    def load_server_config_descriptions(self, server_id: int) -> dict[str, str]:
        """key -> what it is for, of this server's own keys that were given a description (the panel's "Add a key")."""
        rows = self.db.fetch_all(
            "SELECT config_key, description FROM pulsestats_servers_config "
            "WHERE server_id = %s AND description IS NOT NULL AND description <> ''", (server_id,)
        )
        return {row["config_key"]: row["description"] for row in rows}

    def load_game_config_defaults(self, game_id: int) -> dict[str, Any]:
        """
        key -> value of the game's `pulsestats_servers_config_defaults`: a pack's `server_config`, written by the
        panel's "Load a pack" or by tools/import_pack_to_defaults.py. Every server of the game starts from them.
        """
        rows = self.db.fetch_all(
            "SELECT config_key, config_value FROM pulsestats_servers_config_defaults WHERE game_id = %s", (game_id,)
        )
        return {row["config_key"]: json_loads_maybe(row["config_value"]) for row in rows}

    def load_game_config_descriptions(self, game_id: int) -> dict[str, str]:
        """key -> what it is for, of the game's defaults that have a description (a pack's server_config_descriptions)."""
        rows = self.db.fetch_all(
            "SELECT config_key, description FROM pulsestats_servers_config_defaults "
            "WHERE game_id = %s AND description IS NOT NULL AND description <> ''", (game_id,)
        )
        return {row["config_key"]: row["description"] for row in rows}

    def load_server_config_formulas(self, server_id: int) -> dict[str, Any]:
        """key -> {display_name, category}, of this server's own keys that are formulas (the Formulas page)."""
        rows = self.db.fetch_all(
            "SELECT config_key, formula FROM pulsestats_servers_config WHERE server_id = %s AND formula IS NOT NULL",
            (server_id,)
        )
        return {row["config_key"]: json_loads_maybe(row["formula"]) for row in rows}

    def load_game_config_formulas(self, game_id: int) -> dict[str, Any]:
        """key -> {display_name, category}, of the game's defaults that are formulas (a pack's `formulas`)."""
        rows = self.db.fetch_all(
            "SELECT config_key, formula FROM pulsestats_servers_config_defaults WHERE game_id = %s AND formula IS NOT NULL",
            (game_id,)
        )
        return {row["config_key"]: json_loads_maybe(row["formula"]) for row in rows}

    def update_server_runtime(self, server_id: int, **fields: Any) -> None:
        data = {k: v for k, v in fields.items() if k in _SERVER_RUNTIME_COLUMNS}
        if data:
            self.db.update_table("pulsestats_servers", data, "id = %s", (server_id,))

    def reset_servers_online(self) -> None:
        """After a daemon crash the table still says is_online = 1 (and the last player count) for everyone."""
        self.db.execute("UPDATE pulsestats_servers SET is_online = 0, current_players_count = 0 "
                        "WHERE is_online = 1 OR current_players_count <> 0")

    # ======================================================================================
    # Definitions (per server)
    # ======================================================================================
    def load_entity_types(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT id, code, display_name, data FROM pulsestats_entity_types WHERE server_id = %s",
            (server_id,),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows

    @retry_on_lock_conflict  # one transaction
    def upsert_entity_type(self, server_id: int, code: str, display_name: str, data: dict) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_entity_types (server_id, code, display_name, data) "
                "VALUES (%s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), "
                "data = VALUES(data), id = LAST_INSERT_ID(id)",
                (server_id, code, display_name, json.dumps(data)),
            )
            return int(cur.lastrowid)

    def load_stat_definitions(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT d.id, t.code AS entity_type_code, d.stat_key, d.display_name, d.description, d.value_config, "
            "d.is_main, d.is_leaderboard, d.is_hidden "
            "FROM pulsestats_stat_definitions d JOIN pulsestats_entity_types t ON t.id = d.entity_type_id "
            "WHERE d.server_id = %s",
            (server_id,),
        )
        for row in rows:
            row["value_config"] = json_loads_maybe(row["value_config"], {})
            for flag in ("is_main", "is_leaderboard", "is_hidden"):
                row[flag] = bool(row[flag])
        return rows

    @retry_on_lock_conflict  # one transaction
    def upsert_stat_definition(
        self, server_id: int, entity_type_id: int, stat_key: str, display_name: str, description: str | None,
        value_config: dict, is_main: bool, is_leaderboard: bool, is_hidden: bool,
    ) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_stat_definitions "
                "(server_id, entity_type_id, stat_key, display_name, description, value_config, is_main, is_leaderboard, is_hidden) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), "
                "value_config = VALUES(value_config), is_main = VALUES(is_main), "
                "is_leaderboard = VALUES(is_leaderboard), is_hidden = VALUES(is_hidden), id = LAST_INSERT_ID(id)",
                (server_id, entity_type_id, stat_key, display_name, description, json.dumps(value_config),
                 int(is_main), int(is_leaderboard), int(is_hidden)),
            )
            return int(cur.lastrowid)

    def load_info_definitions(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT d.id, t.code AS entity_type_code, d.info_key, d.display_name, d.description, d.value_type, "
            "d.default_value, d.value_config, d.is_hidden "
            "FROM pulsestats_info_definitions d JOIN pulsestats_entity_types t ON t.id = d.entity_type_id "
            "WHERE d.server_id = %s AND (d.web_only IS NULL OR d.web_only = FALSE)",   # web_only may be NULL
            (server_id,),
        )
        for row in rows:
            row["default_value"] = json_loads_maybe(row["default_value"])
            row["value_config"] = json_loads_maybe(row["value_config"]) if row.get("value_config") else None
            row["is_hidden"] = bool(row["is_hidden"])
        return rows

    @retry_on_lock_conflict  # one transaction
    def upsert_info_definition(
        self, server_id: int, entity_type_id: int, info_key: str, display_name: str, description: str | None,
        value_type: str, default_value: Any, is_hidden: bool, value_config: dict[str, Any] | None = None,
    ) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_info_definitions "
                "(server_id, entity_type_id, info_key, display_name, description, value_type, default_value, value_config, is_hidden) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), "
                "value_type = VALUES(value_type), default_value = VALUES(default_value), value_config = VALUES(value_config), "
                "is_hidden = VALUES(is_hidden), id = LAST_INSERT_ID(id)",
                (server_id, entity_type_id, info_key, display_name, description, value_type,
                 json.dumps(default_value), json.dumps(value_config or {"type": value_type, "initial": default_value}),
                 int(is_hidden)),
            )
            return int(cur.lastrowid)

    def load_event_types(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT e.id, e.event_name, e.event_displayname, t.code AS event_entity_type_code, e.event_data, "
            "e.event_override_name, e.description, e.dont_save, e.ignore_min_players, e.is_active, e.listeners "
            "FROM pulsestats_event_types e LEFT JOIN pulsestats_entity_types t ON t.id = e.event_entity_type_id "
            "WHERE e.server_id = %s",
            (server_id,),
        )
        for row in rows:
            row["event_data"] = json_loads_maybe(row["event_data"], {})
            row["is_active"] = bool(row["is_active"])
            row["dont_save"] = bool(row["dont_save"])
            row["ignore_min_players"] = bool(row["ignore_min_players"])
            row["listeners"] = json_loads_maybe(row.get("listeners"), []) or []
        return rows

    def load_event_roles(self, server_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT r.event_type_id, r.role_key, t.code AS role_entity_type_code "
            "FROM pulsestats_event_roles r "
            "JOIN pulsestats_event_types e ON e.id = r.event_type_id "
            "JOIN pulsestats_entity_types t ON t.id = r.role_entity_type_id "
            "WHERE e.server_id = %s "
            # a pack's roles in the order it declared them (the ids are assigned in that order): the panel pairs
            # the first two player roles of an event, and "the first two" has to be the same on every start
            "ORDER BY r.id",
            (server_id,),
        )

    @retry_on_lock_conflict  # one transaction
    def upsert_event_type(
        self, server_id: int, event_name: str, event_displayname: str, event_entity_type_id: int | None,
        event_data: dict, event_override_name: str | None, description: str | None, is_active: bool,
        dont_save: bool = False, ignore_min_players: bool = False, listeners: list | None = None,
    ) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_event_types "
                "(server_id, event_name, event_displayname, event_entity_type_id, event_data, event_override_name, "
                "description, dont_save, ignore_min_players, is_active, listeners) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE event_displayname = VALUES(event_displayname), "
                "event_entity_type_id = VALUES(event_entity_type_id), event_data = VALUES(event_data), "
                "event_override_name = VALUES(event_override_name), description = VALUES(description), "
                "dont_save = VALUES(dont_save), ignore_min_players = VALUES(ignore_min_players), "
                "is_active = VALUES(is_active), listeners = VALUES(listeners), id = LAST_INSERT_ID(id)",
                (server_id, event_name, event_displayname, event_entity_type_id, json.dumps(event_data),
                 event_override_name, description, int(dont_save), int(ignore_min_players), int(is_active),
                 json.dumps(listeners) if listeners else None),
            )
            return int(cur.lastrowid)

    @retry_on_lock_conflict  # one transaction
    def replace_event_roles(self, event_type_id: int, roles: list[tuple[str, int]]) -> None:
        """roles = [(role_key, entity_type_id), ...] replaces ALL roles of the event atomically."""
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM pulsestats_event_roles WHERE event_type_id = %s", (event_type_id,))
            if roles:
                cur.executemany(
                    "INSERT INTO pulsestats_event_roles (event_type_id, role_key, role_entity_type_id) "
                    "VALUES (%s, %s, %s)",
                    [(event_type_id, key, type_id) for key, type_id in roles],
                )

    # ======================================================================================
    # Entities
    # ======================================================================================
    @retry_on_lock_conflict  # one transaction
    def get_or_create_entity(self, server_id: int, type_id: int, target_name: str) -> int:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_entities (server_id, type_id, target_name, data) VALUES (%s, %s, %s, '{}') "
                "ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id)",
                (server_id, type_id, target_name),
            )
            return int(cur.lastrowid)

    @retry_on_lock_conflict  # one transaction
    def create_entity_with_data(self, server_id: int, type_id: int, target_name: str,
                                data: dict[str, Any]) -> tuple[int, bool]:
        """
        Create an entity with its `data` already set, or return the existing one. `(entity_id, created)`.

        The plain `get_or_create_entity` always writes `'{}'`, because the entities it makes are the ones events
        discover by name and nothing is known about them yet. A `push entity` request is the opposite case: the
        plugin is telling us about something it already knows - a boss, a map, a shop item - and its display name
        is part of what it is telling us. Writing it in the same INSERT means the entity is never briefly nameless.

        `created` is what lets the caller tell "I made this" from "it was already here", which decides whether a
        display name that was sent should overwrite one somebody has since edited in the panel.
        """
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_entities (server_id, type_id, target_name, data) VALUES (%s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id)",
                (server_id, type_id, target_name, json.dumps(data or {})),
            )
            # mysql-connector reports 1 affected row for an insert and 0 (or 2) for the duplicate branch
            return int(cur.lastrowid), cur.rowcount == 1

    def set_entity_data(self, entity_id: int, data: dict[str, Any]) -> None:
        """
        Replace an entity's `data` column - its display name, its image, whatever a pack put there.

        No flush ever writes this column (it is not a stat or an info), so this is a plain UPDATE and not a
        change that something else will overwrite a few seconds later.
        """
        self.db.execute("UPDATE pulsestats_entities SET data = %s WHERE id = %s",
                        (json.dumps(data or {}), int(entity_id)))

    def find_entity(self, type_id: int, target_name: str) -> int | None:
        row = self.db.fetch_one(
            "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = %s", (type_id, target_name)
        )
        return int(row["id"]) if row else None

    def load_entity_data(self, entity_id: int) -> dict[str, Any]:
        """The `data` column of one entity: its display name, its picture and who chose it."""
        row = self.db.fetch_one("SELECT data FROM pulsestats_entities WHERE id = %s", (entity_id,))
        return json_loads_maybe(row["data"], {}) if row else {}

    # ---- every entity of a server at once (startup), except the types not worth bulk-loading: the players and
    # any type with keep_in_memory=false (EntityType.keep_in_memory) ----------------------------------------
    def load_entities(self, server_id: int, except_type_ids: Collection[int]) -> list[dict[str, Any]]:
        clause, ids = _not_in("type_id", except_type_ids)
        rows = self.db.fetch_all(
            f"SELECT id, type_id, target_name, data FROM pulsestats_entities WHERE server_id = %s AND {clause}",
            (server_id, *ids),
        )
        for row in rows:
            row["data"] = json_loads_maybe(row["data"], {})
        return rows

    def load_server_stat_values(self, server_id: int, except_type_ids: Collection[int]) -> list[dict[str, Any]]:
        clause, ids = _not_in("e.type_id", except_type_ids)
        return self.db.fetch_all(
            "SELECT v.entity_id, v.stat_id, v.value_int, v.value_real, v.value_text, v.updated_at "
            "FROM pulsestats_stat_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id WHERE e.server_id = %s AND {clause}",
            (server_id, *ids),
        )

    def load_server_info_values(self, server_id: int, except_type_ids: Collection[int]) -> list[dict[str, Any]]:
        clause, ids = _not_in("e.type_id", except_type_ids)
        rows = self.db.fetch_all(
            "SELECT v.entity_id, v.info_id, v.info_value FROM pulsestats_info_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id WHERE e.server_id = %s AND {clause}",
            (server_id, *ids),
        )
        for row in rows:
            row["info_value"] = json_loads_maybe(row["info_value"])
        return rows

    def load_stat_values(self, entity_id: int) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT stat_id, value_int, value_real, value_text, updated_at "
            "FROM pulsestats_stat_values WHERE entity_id = %s",
            (entity_id,),
        )

    def load_stat_values_for(self, entity_ids: Collection[int]) -> dict[int, list[dict[str, Any]]]:
        """load_stat_values() of many entities, a chunk of ids per query: entity_id -> its rows (none: no key)."""
        wanted = sorted({int(one) for one in entity_ids})
        found: dict[int, list[dict[str, Any]]] = {}
        for start in range(0, len(wanted), _STAT_VALUES_CHUNK):
            chunk = wanted[start:start + _STAT_VALUES_CHUNK]
            rows = self.db.fetch_all(
                "SELECT entity_id, stat_id, value_int, value_real, value_text, updated_at "
                f"FROM pulsestats_stat_values WHERE entity_id IN ({_placeholders(chunk)})",
                tuple(chunk),
            )
            for row in rows:
                found.setdefault(int(row.pop("entity_id")), []).append(row)
        return found

    def load_info_values(self, entity_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT info_id, info_value FROM pulsestats_info_values WHERE entity_id = %s", (entity_id,)
        )
        for row in rows:
            row["info_value"] = json_loads_maybe(row["info_value"])
        return rows

    def load_ladder_players(self, type_id: int, info_id: int, stat_ids: Collection[int]
                            ) -> tuple[list[dict[str, Any]], dict[int, dict[int, Any]]]:
        """
        What the badges of every player of a server are worked out from (EntityInfoManager.refresh_ladders): the
        players ({id, target_name, info_value: the badge they wear}), and entity_id -> {stat_id: value}.
        """
        players = self.db.fetch_all(
            "SELECT e.id, e.target_name, v.info_value FROM pulsestats_entities e "
            "LEFT JOIN pulsestats_info_values v ON v.entity_id = e.id AND v.info_id = %s WHERE e.type_id = %s",
            (info_id, type_id))
        for row in players:
            row["id"], row["info_value"] = int(row["id"]), json_loads_maybe(row["info_value"])
        values: dict[int, dict[int, Any]] = {}
        if stat_ids:
            for row in self.db.fetch_all(
                    "SELECT s.entity_id, s.stat_id, COALESCE(s.value_int, s.value_real) AS value "
                    "FROM pulsestats_stat_values s JOIN pulsestats_entities e ON e.id = s.entity_id "
                    f"WHERE e.type_id = %s AND s.stat_id IN ({_placeholders(stat_ids)})", (type_id, *stat_ids)):
                if row["value"] is not None:
                    values.setdefault(int(row["entity_id"]), {})[int(row["stat_id"])] = float(row["value"])
        return players, values

    @retry_on_lock_conflict  # one transaction
    def set_info_values(self, info_id: int, values: Collection[tuple[int, Any]]) -> None:
        """
        One info of many entities, (entity id, value). `updated_at` stays: it is their last activity, which a
        delete_entities schedule goes by, and this is not theirs.
        """
        with self.db.transaction() as cur:
            cur.executemany(
                "INSERT INTO pulsestats_info_values (entity_id, info_id, info_value) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE info_value = VALUES(info_value)",
                [(entity_id, info_id, json.dumps(value)) for entity_id, value in values])

    # ---- players ---------------------------------------------------------------------------
    def load_player_profile(self, entity_id: int) -> dict[str, Any] | None:
        return self.db.fetch_one(
            "SELECT current_name, current_ip, first_joined, last_seen, hide_rank, hide_profile "
            "FROM pulsestats_players WHERE entity_id = %s",
            (entity_id,),
        )

    def hidden_players(self, entity_ids: Collection[int]) -> set[int]:
        """Which of those players hid their rank or their profile."""
        if not entity_ids:
            return set()
        rows = self.db.fetch_all(
            f"SELECT entity_id FROM pulsestats_players WHERE entity_id IN ({_placeholders(entity_ids)}) "
            "AND (hide_rank = 1 OR hide_profile = 1)",
            tuple(entity_ids),
        )
        return {int(row["entity_id"]) for row in rows}

    def upsert_player_profile(self, entity_id: int, name: str, ip: str) -> None:
        now = utcnow()
        self.db.execute(
            "INSERT INTO pulsestats_players (entity_id, current_name, current_ip, first_joined, last_seen) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE current_name = VALUES(current_name), current_ip = VALUES(current_ip), "
            "last_seen = VALUES(last_seen)",
            (entity_id, name, ip, now, now),
        )

    def import_player_profile(self, entity_id: int, name: str, ip: str, first_joined: Any, last_seen: Any,
                              hide_rank: bool) -> None:
        """
        A player brought in from another stats system (tools/import_hlstats.py): their own dates rather than now.
        Merged into a profile that exists: the earliest first join, the latest visit (and the name and IP of
        whichever is more recent), and a hidden rank stays hidden.
        """
        self.db.execute(
            "INSERT INTO pulsestats_players (entity_id, current_name, current_ip, first_joined, last_seen, hide_rank) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE "
            "current_name = IF(VALUES(last_seen) > last_seen, VALUES(current_name), current_name), "
            "current_ip = IF(VALUES(last_seen) > last_seen, VALUES(current_ip), current_ip), "
            "first_joined = LEAST(first_joined, VALUES(first_joined)), "
            "last_seen = GREATEST(last_seen, VALUES(last_seen)), "
            "hide_rank = GREATEST(hide_rank, VALUES(hide_rank))",
            (entity_id, name, ip, first_joined, last_seen, int(bool(hide_rank))),
        )

    def import_player_change(self, entity_id: int, key: str, value: str, first_seen: Any, last_seen: Any,
                             times_used: int) -> None:
        """One name or IP of an imported player's history, with its own dates and how often it was used."""
        self.db.execute(
            "INSERT INTO pulsestats_player_changes (player_id, changed_key, changed_value, first_seen, last_seen, "
            "times_used) VALUES (%s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE times_used = times_used + VALUES(times_used), "
            "first_seen = LEAST(first_seen, VALUES(first_seen)), last_seen = GREATEST(last_seen, VALUES(last_seen))",
            (entity_id, key, value, first_seen, last_seen, int(times_used)),
        )

    def touch_player(self, entity_id: int) -> None:
        self.db.execute("UPDATE pulsestats_players SET last_seen = %s WHERE entity_id = %s", (utcnow(), entity_id))

    def update_player_privacy(self, entity_id: int, hide_rank: bool, hide_profile: bool) -> None:
        self.db.execute(
            "UPDATE pulsestats_players SET hide_rank = %s, hide_profile = %s WHERE entity_id = %s",
            (int(hide_rank), int(hide_profile), entity_id),
        )

    def record_player_change(self, entity_id: int, key: str, value: str) -> None:
        """key is 'ip' or 'name'. Seen again -> times_used + 1."""
        now = utcnow()
        self.db.execute(
            "INSERT INTO pulsestats_player_changes (player_id, changed_key, changed_value, first_seen, last_seen) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE times_used = times_used + 1, last_seen = VALUES(last_seen)",
            (entity_id, key, value, now, now),
        )

    # ---- leaderboard -------------------------------------------------------------------------
    def stat_rank(self, stat_id: int, value_type: ValueType, value: Any, entity_id: int | None = None,
                  exclude_hidden_players: bool = True, rules: RankingRules | None = None) -> int:
        """
        1-based position of `value` in the leaderboard of that stat, counted the way get_leaderboard() orders
        it: the entities strictly above it, plus the ties with a smaller entity id, and players hidden from the
        ranking do not count.

        `entity_id` is the entity the value belongs to, which is what breaks the ties the same way the listing
        does; without it a tie is counted as being behind every entity it is tied with.
        """
        column = value_type.column  # comes from an enum -> safe to put into the query
        if value is None:
            return 0
        visibility = ""
        if exclude_hidden_players:
            visibility = "AND (p.entity_id IS NULL OR (p.hide_rank = 0 AND p.hide_profile = 0)) "
        tie = f" OR (v.{column} = %s AND v.entity_id < %s)" if entity_id is not None else ""
        parameters: tuple[Any, ...] = ((stat_id, value, value, entity_id) if entity_id is not None
                                       else (stat_id, value))
        # the server's ranking rules (Server.ranking_rules): a bot or a player away for too long is above nobody
        ruled, ruled_params = (rules or RankingRules()).clause()
        row = self.db.fetch_one(
            f"SELECT COUNT(*) AS above FROM pulsestats_stat_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = v.entity_id "
            f"WHERE v.stat_id = %s AND (v.{column} > %s{tie}) {visibility}{ruled}",
            (*parameters, *ruled_params),
        )
        return int(row["above"]) + 1 if row else 0

    def stat_ranked_count(self, stat_id: int, value_type: ValueType, exclude_hidden_players: bool = True,
                          rules: RankingRules | None = None) -> int:
        """
        How many entities are in that stat's leaderboard at all - the denominator of a rank.

        "#42" on its own is not an answer: 42nd of 48 and 42nd of 4,000 are opposite facts, and the number of
        ranked entities is the only thing that tells them apart. Counted the way get_leaderboard() lists them,
        so the two never disagree.
        """
        column = value_type.column  # comes from an enum -> safe to put into the query
        rules = rules or RankingRules()
        # kept RANKED_COUNT_SECONDS; the rules' active_since moves with the clock: the same minute is the same count
        since = rules.active_since.replace(second=0, microsecond=0) if rules.active_since else None
        key = (stat_id, column, exclude_hidden_players, rules.hide_bots, since)
        now = time.monotonic()
        kept = self._ranked_counts.get(key)
        if kept is not None and now - kept[0] < RANKED_COUNT_SECONDS:
            return kept[1]
        visibility = ""
        if exclude_hidden_players:
            visibility = "AND (p.entity_id IS NULL OR (p.hide_rank = 0 AND p.hide_profile = 0)) "
        ruled, ruled_params = rules.clause()
        row = self.db.fetch_one(
            f"SELECT COUNT(*) AS total FROM pulsestats_stat_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = v.entity_id "
            f"WHERE v.stat_id = %s AND v.{column} IS NOT NULL {visibility}{ruled}",
            (stat_id, *ruled_params),
        )
        total = int(row["total"]) if row else 0
        if len(self._ranked_counts) > 1_000:
            self._ranked_counts.clear()
        self._ranked_counts[key] = (now, total)
        return total

    def entity_awards(self, entity_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """
        The awards one entity has won, most recent first - what `!awards` shows in game.

        `scope_target` is what the period was about, which for a map period is the map it was won on, because
        "best killer" means something different on every map and the award alone does not say which.
        """
        return self.db.fetch_all(
            "SELECT a.award_key, a.rank_position, a.value, a.period_id, p.kind AS period_kind, "
            "p.started_at, p.ended_at, e.target_name AS scope_target "
            "FROM pulsestats_awards a "
            "JOIN pulsestats_periods p ON p.id = a.period_id "
            "LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE a.entity_id = %s "
            "ORDER BY p.ended_at IS NULL, p.ended_at DESC, a.period_id DESC, a.rank_position "
            "LIMIT %s",
            (entity_id, int(limit)),
        )

    def count_entity_awards(self, entity_id: int, rank: int | None = None) -> int:
        """
        Every award it has ever won, so a menu of ten can say how many more there are - or only those it won at
        `rank` (1: won outright, what `!compare` counts beside the total, as the website's comparison does).
        """
        if rank is None:
            row = self.db.fetch_one("SELECT COUNT(*) AS total FROM pulsestats_awards WHERE entity_id = %s",
                                    (entity_id,))
        else:
            row = self.db.fetch_one("SELECT COUNT(*) AS total FROM pulsestats_awards "
                                    "WHERE entity_id = %s AND rank_position = %s", (entity_id, int(rank)))
        return int(row["total"]) if row else 0

    def player_playtime_seconds(self, player_id: int) -> dict[str, int]:
        """
        Sum of the session_seconds JSON of every closed session ({"total": .., "active": .., ...}): a player's
        playtime as their profile counts it (WebRepository.player_playtime_seconds), for `!compare`.
        """
        rows = self.db.fetch_all(
            "SELECT session_seconds FROM pulsestats_player_sessions "
            "WHERE player_id = %s AND session_seconds IS NOT NULL",
            (player_id,),
        )
        totals: dict[str, int] = {}
        for row in rows:
            seconds = json_loads_maybe(row["session_seconds"], {}) or {}
            for key, value in (seconds if isinstance(seconds, dict) else {}).items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[key] = totals.get(key, 0) + int(value)
        return totals

    def head_to_head(self, server_id: int, player_ids: Sequence[int], event_type_ids: Collection[int],
                     attacker_role: str, victim_role: str,
                     scan_max: int = 20_000) -> tuple[list[dict[str, Any]], bool]:
        """
        How many times each of `player_ids` was the `attacker_role` of an event in which another of them was the
        `victim_role`, per event type, and whether a player had more than `scan_max` events: `!compare`'s head to
        head. The website's read (WebRepository.head_to_head), bounded the same way: each pair is found from ONE of
        its players' participant rows through idx_participant_entity, newest first and at most `scan_max` (#410).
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
            scanned = self.db.fetch_one(
                "SELECT COUNT(*) AS scanned FROM (SELECT DISTINCT event_id FROM pulsestats_event_participants "
                "WHERE entity_id = %s ORDER BY event_id DESC LIMIT %s) bounded",
                (player_id, int(scan_max) + 1),
            )
            capped = capped or bool(scanned and int(scanned["scanned"]) > int(scan_max))
        return rows, capped

    def get_leaderboard(
        self, stat_id: int, value_type: ValueType, limit: int, offset: int = 0,
        exclude_hidden_players: bool = False,
        info_filter: tuple[int, str] | None = None, stat_filter: tuple[int, str, str, Any] | None = None,
        rules: RankingRules | None = None,
    ) -> list[dict[str, Any]]:
        """
        The best entities by one stat. `info_filter` (an info id, the value it must hold) or `stat_filter` keep
        only the entities of a filter sub-type (#319, #329): `!getstats nemesis_maps` is the maps ranked, narrowed.
        """
        column = value_type.column  # comes from an enum -> safe to put into the query
        conditions = ""
        params: list[Any] = [stat_id]
        if exclude_hidden_players:
            conditions += "AND (p.entity_id IS NULL OR (p.hide_rank = 0 AND p.hide_profile = 0)) "
        if info_filter is not None:
            conditions += ("AND EXISTS (SELECT 1 FROM pulsestats_info_values iv WHERE iv.entity_id = e.id "
                           "AND iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s) ")
            params += [int(info_filter[0]), str(info_filter[1])]
        if stat_filter is not None:
            clause, clause_params = stat_filter_clause(stat_filter)
            conditions += f"AND {clause} "
            params += clause_params
        # the server's ranking rules (Server.ranking_rules): no bots, nobody away for too long
        ruled, ruled_params = (rules or RankingRules()).clause()
        conditions += ruled
        params += ruled_params
        # STRAIGHT_JOIN: read in the order of idx_leaderboard_int/_real, unless a filter keeps few entities, see
        # WebRepository.leaderboard()
        index_first = info_filter is None and stat_filter is None
        return self.db.fetch_all(
            f"SELECT {'STRAIGHT_JOIN ' if index_first else ''}e.target_name, p.current_name AS name, v.{column} AS value "
            f"FROM pulsestats_stat_values v "
            f"JOIN pulsestats_entities e ON e.id = v.entity_id "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id "
            f"WHERE v.stat_id = %s AND v.{column} IS NOT NULL {conditions}"
            f"ORDER BY v.{column} DESC, v.entity_id LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )

    def holders_stat_totals(self, info_id: int, stat_ids: Collection[int],
                            values: Collection[str] | None = None) -> dict[str, dict[int, dict[str, Any]]]:
        """See holders_stat_totals() above: what `get group` says a clan or a country did together (#381)."""
        return holders_stat_totals(self.db, info_id, stat_ids, values)

    def info_holder_ids(self, info_id: int, value: str) -> list[int]:
        """The ids of the entities holding `value` in one info: a group's members (a country's players, #385)."""
        rows = self.db.fetch_all(
            "SELECT iv.entity_id FROM pulsestats_info_values iv "
            "WHERE iv.info_id = %s AND iv.value_key = %s", (int(info_id), str(value)))   # idx_info_values_key
        return [int(row["entity_id"]) for row in rows]

    def group_totals(self, info_id: int, stat_id: int | None, value_type: ValueType | None,
                     aggregate: str = "sum", initial: Any = None) -> list[dict[str, Any]]:
        """
        Every value of one player info (a clan, a country) with how many players hold it and what they did
        together in one stat - summed, what one of them holds on average above the stat's `initial` ("avg": a
        member with no row adds 0, as on the website), or the latest one for a point in time - best first (#304, #680). What the
        in-game `get group` / `get groups` read. Never one query per group. Grouped by `value_key` (see
        holders_stat_totals): its index walks the info's values in order, without reading the rows.
        """
        if stat_id is None or value_type is None:
            rows = self.db.fetch_all(
                "SELECT iv.value_key AS target_name, COUNT(*) AS members, NULL AS value "
                "FROM pulsestats_info_values iv WHERE iv.info_id = %s AND iv.value_key <> '' "
                "GROUP BY iv.value_key ORDER BY members DESC", (int(info_id),))
            return [dict(row) for row in rows]
        column = value_type.column              # from an enum: safe in the statement
        if aggregate == "avg":
            # what each member made of it above its initial (a skill's 1000 is nobody's points): one with no row adds 0
            value, params = f"AVG(COALESCE(sv.{column} - %s, 0))", [initial if initial is not None else 0]
        else:
            value, params = f"{'MAX' if aggregate == 'max' else 'SUM'}(sv.{column})", []
        rows = self.db.fetch_all(
            f"SELECT iv.value_key AS target_name, COUNT(*) AS members, {value} AS value "
            f"FROM pulsestats_info_values iv "
            f"LEFT JOIN pulsestats_stat_values sv ON sv.entity_id = iv.entity_id AND sv.stat_id = %s "
            f"WHERE iv.info_id = %s AND iv.value_key <> '' "
            f"GROUP BY iv.value_key "
            f"ORDER BY {value} IS NULL, {value} DESC, COUNT(*) DESC",
            (*params, int(stat_id), int(info_id), *params, *params))
        return [dict(row) for row in rows]

    # ======================================================================================
    # Flush (the hot write path)
    # ======================================================================================
    @retry_on_lock_conflict  # one transaction
    def write_batch(self, batch: FlushBatch) -> None:
        """Write a FlushBatch in ONE transaction (all or nothing)."""
        with self.db.transaction() as cur:
            # ---- raw events + participants, first: their rows are new, so they wait on no lock, and the row
            # locks the stat upserts below take are held for less time --------------------------------
            _write_events(cur, batch.events)

            # ---- stat values: one executemany per typed column ------------------------------
            for column in ("value_int", "value_real", "value_text"):
                rows = [
                    (entity_id, stat_id, _db_value(vtype, value), modified_at or utcnow())
                    for entity_id, stat_id, vtype, value, modified_at in batch.stat_values
                    if vtype.column == column
                ]
                if rows:
                    cur.executemany(
                        f"INSERT INTO pulsestats_stat_values (entity_id, stat_id, {column}, updated_at) "
                        f"VALUES (%s, %s, %s, %s) "
                        f"ON DUPLICATE KEY UPDATE {column} = VALUES({column}), updated_at = VALUES(updated_at)",
                        rows,
                    )

            # ---- info values (JSON typed) -----------------------------------------------------
            if batch.info_values:
                cur.executemany(
                    "INSERT INTO pulsestats_info_values (entity_id, info_id, info_value) VALUES (%s, %s, %s) "
                    "ON DUPLICATE KEY UPDATE info_value = VALUES(info_value)",
                    [(entity_id, info_id, json.dumps(value)) for entity_id, info_id, value in batch.info_values],
                )

            # ---- last activity, for a delete_entities schedule (pulsestats_schedules) ----------
            touched = {entity_id for entity_id, *_ in batch.stat_values} | {entity_id for entity_id, *_ in batch.info_values}
            if touched:
                ids = tuple(touched)
                cur.execute(
                    f"UPDATE pulsestats_entities SET updated_at = %s WHERE id IN ({_placeholders(ids)})",
                    (utcnow(), *ids),
                )

            _write_period_rows(cur, batch.period_stats, batch.period_infos, batch.period_players)
            if batch.period_data:                    # the close writes the period's own `data` over it
                cur.executemany("UPDATE pulsestats_periods SET data = %s WHERE id = %s AND ended_at IS NULL",
                                [(json.dumps(data) if data else None, period_id) for period_id, data in batch.period_data])

            # ---- the main player stat's log (#363) -----------------------------------------------
            if batch.stat_changes:
                cur.executemany(
                    "INSERT INTO pulsestats_stat_changes (server_id, entity_id, stat_id, reason, delta, value, "
                    "changed_at, period_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [(row.server_id, row.entity_id, row.stat_id, row.reason, row.delta, row.value, row.changed_at,
                      row.period_id) for row in batch.stat_changes],
                )

            # ---- the breakdowns kept by event (#776, EntityType.breakdown_events): added to the totals at once ----
            if batch.breakdown_stats:
                cur.executemany(
                    "INSERT INTO pulsestats_breakdown_stats (scope_entity_id, player_id, stat_id, value) "
                    "VALUES (%s, %s, %s, %s) "
                    "ON DUPLICATE KEY UPDATE value = pulsestats_breakdown_stats.value + VALUES(value)",
                    batch.breakdown_stats,
                )
            if batch.breakdown_players:
                # no periods and no time: an event has neither, only when the player last did something against it
                cur.executemany(
                    "INSERT INTO pulsestats_breakdown_players (scope_entity_id, player_id, periods, seconds, last_at) "
                    "VALUES (%s, %s, 0, 0, %s) ON DUPLICATE KEY UPDATE last_at = "
                    "GREATEST(COALESCE(pulsestats_breakdown_players.last_at, VALUES(last_at)), VALUES(last_at))",
                    batch.breakdown_players,
                )

            for server_id, seq in batch.server_seqs.items():
                cur.execute(
                    "UPDATE pulsestats_servers SET last_event_seq = GREATEST(last_event_seq, %s) WHERE id = %s",
                    (seq, server_id),
                )

    @retry_on_lock_conflict  # one transaction
    def stored_seq(self, server_id: int) -> int:
        """
        The last event seq a flush stored. FOR UPDATE: a flush whose connection was lost can still be finishing in the
        database, and this waits for it (write_batch updates that row) instead of reading the seq from before it.
        """
        with self.db.transaction() as cur:
            cur.execute("SELECT last_event_seq FROM pulsestats_servers WHERE id = %s FOR UPDATE", (server_id,))
            row = cur.fetchone()
            return int(row["last_event_seq"]) if row else 0

    # ======================================================================================
    # Global settings
    # ======================================================================================
    def load_settings(self) -> dict[str, Any]:
        rows = self.db.fetch_all("SELECT setting_key, setting_value FROM pulsestats_settings")
        return {r["setting_key"]: json_loads_maybe(r["setting_value"]) for r in rows}

    @retry_on_lock_conflict  # one transaction
    def seed_settings(self, rows: dict[str, tuple[Any, str | None]]) -> None:
        """Insert the defaults that are missing ({key: (value, description)}); never overwrites an edited setting."""
        with self.db.transaction() as cur:
            cur.executemany(
                "INSERT IGNORE INTO pulsestats_settings (setting_key, setting_value, description) VALUES (%s, %s, %s)",
                [(key, json.dumps(value), description) for key, (value, description) in rows.items()])

    # ======================================================================================
    # Player sessions
    # ======================================================================================
    @retry_on_lock_conflict  # one transaction
    def open_player_session(self, server_id: int, player_id: int, connected_at: Any,
                            identified_by: str | None = None) -> int:
        """`identified_by`: None when Steam validated the id, 'ip_match' or 'unvalidated' otherwise (#737)."""
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO pulsestats_player_sessions (server_id, player_id, connected_at, last_seen, state, "
                "identified_by) VALUES (%s, %s, %s, %s, 'active', %s)",
                (server_id, player_id, connected_at, connected_at, identified_by))
            return int(cur.lastrowid)

    def set_session_identified_by(self, session_id: int, identified_by: str | None) -> None:
        """Steam validated the client of an open session after all, as the account it was counted under (#737)."""
        self.db.execute("UPDATE pulsestats_player_sessions SET identified_by = %s WHERE id = %s",
                        (identified_by, session_id))

    def players_with_ip(self, player_type_id: int, ip: str, limit: int = 2) -> list[dict[str, Any]]:
        """
        The players of a server (its player type) whose last address is `ip`, bots left out, at most `limit` of
        them: the IP match of a client Steam has not validated (#737), which only needs to know whether there is
        exactly one. Read through idx_players_current_ip (migration 033): any client can cause this lookup.
        """
        return self.db.fetch_all(
            "SELECT e.id AS entity_id, e.target_name, p.hide_rank, p.hide_profile, p.last_seen "
            "FROM pulsestats_players p JOIN pulsestats_entities e ON e.id = p.entity_id "
            "WHERE p.current_ip = %s AND e.type_id = %s AND e.target_name NOT LIKE %s LIMIT %s",
            (ip, player_type_id, "BOT%", int(limit)),          # a bot's target name is "BOT..." (is_bot_id)
        )

    def update_session_state(self, session_id: int, state: str, now: Any, seconds: dict) -> None:
        self.db.execute("UPDATE pulsestats_player_sessions SET state = %s, last_seen = %s, live_seconds = %s WHERE id = %s",
                        (state, now, json.dumps(seconds), session_id))

    def close_player_session(self, session_id: int, disconnected_at: Any, seconds: dict,
                             stats: dict | None = None) -> None:
        """`stats`: what the visit gained (PlayerSession.moved_stats), None when it is not known."""
        self.db.execute(
            "UPDATE pulsestats_player_sessions SET disconnected_at = %s, last_seen = %s, session_seconds = %s, "
            "live_seconds = NULL, session_stats = %s WHERE id = %s",
            (disconnected_at, disconnected_at, json.dumps(seconds),
             json.dumps(stats) if stats is not None else None, session_id))

    @retry_on_lock_conflict  # one transaction
    def touch_sessions(self, now: Any, seconds: dict[int, dict]) -> None:
        """Heartbeat of the open sessions: {session id: its seconds per state so far}."""
        with self.db.transaction() as cur:
            cur.executemany(
                "UPDATE pulsestats_player_sessions SET last_seen = %s, live_seconds = %s "
                "WHERE id = %s AND disconnected_at IS NULL",
                [(now, json.dumps(totals), session_id) for session_id, totals in sorted(seconds.items())])

    @retry_on_lock_conflict  # one transaction
    def close_stale_sessions(self, server_id: int, credits: Mapping[int, str] | None = None) -> int:
        """
        After a crash: close open sessions at their last heartbeat, with what it knew of them. `credits` (stat id ->
        "active", "total"...) are the stats that would have added those seconds when the visit ended: they get them.
        """
        with self.db.transaction() as cur:
            cur.execute("SELECT player_id, live_seconds, TIMESTAMPDIFF(SECOND, connected_at, last_seen) AS total "
                        "FROM pulsestats_player_sessions WHERE server_id = %s AND disconnected_at IS NULL FOR UPDATE",
                        (server_id,))
            rows = []
            for row in cur.fetchall():
                seconds = json_loads_maybe(row["live_seconds"]) or {"total": int(row["total"] or 0)}
                rows += [(row["player_id"], stat_id, int(seconds.get(key) or 0), utcnow())
                         for stat_id, key in (credits or {}).items() if seconds.get(key)]
            if rows:
                cur.executemany(
                    "INSERT INTO pulsestats_stat_values (entity_id, stat_id, value_int, updated_at) "
                    "VALUES (%s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
                    "value_int = COALESCE(value_int, 0) + VALUES(value_int), updated_at = VALUES(updated_at)", rows)
            cur.execute(
                "UPDATE pulsestats_player_sessions SET disconnected_at = last_seen, session_seconds = JSON_MERGE_PATCH("
                "COALESCE(live_seconds, JSON_OBJECT('total', TIMESTAMPDIFF(SECOND, connected_at, last_seen))), "
                "JSON_OBJECT('aborted', TRUE)), live_seconds = NULL "
                "WHERE server_id = %s AND disconnected_at IS NULL", (server_id,))
            return int(cur.rowcount or 0)

    # ======================================================================================
    # Periods and awards
    # ======================================================================================
    def load_period_types(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT kind, display_name, open_event, close_event, scope_role, interval_days, level, requires_kind, "
            "is_active FROM pulsestats_period_types WHERE server_id = %s", (server_id,))
        for row in rows:
            row["is_active"] = bool(row["is_active"])
        return rows

    def load_stat_pauses(self, server_id: int) -> list[dict[str, Any]]:
        """The stat pauses of the panel (pulsestats_stat_pauses): the periods no stat counts in."""
        rows = self.db.fetch_all(
            "SELECT id, name, period_kind, scope_target, from_date, to_date, is_active, condition_expr "
            "FROM pulsestats_stat_pauses "
            "WHERE server_id = %s ORDER BY id", (server_id,))
        for row in rows:
            row["is_active"] = bool(row["is_active"])
        return rows

    def load_award_definitions(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT a.period_kind, a.award_key, a.display_name, a.description, t.code AS entity_type_code, "
            "a.value_expression, a.value_config, a.image, a.sort_order, a.min_value, a.top_n, a.scope_target, "
            "a.is_active "
            "FROM pulsestats_award_definitions a JOIN pulsestats_entity_types t ON t.id = a.entity_type_id "
            "WHERE a.server_id = %s", (server_id,))
        for row in rows:
            row["is_active"] = bool(row["is_active"])
            row["min_value"] = float(row["min_value"])
            row["value_config"] = json_loads_maybe(row["value_config"])
        return rows

    def load_webhooks(self, server_id: int) -> list[dict[str, Any]]:
        """
        The server's webhooks (pulsestats_webhooks), read when a period closes rather than kept in memory: a close
        is minutes apart at the busiest, and a row the panel just changed is then simply the row that is read.
        """
        return self.db.fetch_all(
            "SELECT id, name, url, format, period_kinds, is_active FROM pulsestats_webhooks WHERE server_id = %s "
            "ORDER BY name", (server_id,))

    def record_webhook_result(self, webhook_id: int, ok: bool, error: str | None) -> None:
        """What the last post of a webhook did, for the panel: when, whether it worked, why not (never the URL)."""
        self.db.execute(
            "UPDATE pulsestats_webhooks SET last_sent_at = %s, last_ok = %s, last_error = %s WHERE id = %s",
            (utcnow(), int(bool(ok)), (error or None) and str(error)[:255], webhook_id))

    def entity_names(self, entity_ids: Collection[int]) -> dict[int, str]:
        """entity id -> what it is called (a player's last name, another entity's display name), when it has a name."""
        ids = tuple(int(one) for one in entity_ids)
        if not ids:
            return {}
        rows = self.db.fetch_all(
            "SELECT e.id, e.data, p.current_name FROM pulsestats_entities e "
            f"LEFT JOIN pulsestats_players p ON p.entity_id = e.id WHERE e.id IN ({_placeholders(ids)})", ids)
        names = {int(row["id"]): row["current_name"] or (json_loads_maybe(row["data"]) or {}).get("display_name")
                 for row in rows}
        return {entity_id: str(name) for entity_id, name in names.items() if name}

    def load_open_periods(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT p.id, p.kind, p.parent_id, p.scope_entity_id, p.started_at, p.data, e.target_name AS scope_target "
            "FROM pulsestats_periods p LEFT JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
            "WHERE p.server_id = %s AND p.ended_at IS NULL ORDER BY p.id", (server_id,))
        for row in rows:
            row["data"] = json_loads_maybe(row["data"])
        return rows

    def load_period_counters(self, period_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT s.entity_id, s.stat_id, s.value, s.start_value, s.end_value, t.code AS type_code, e.target_name "
            "FROM pulsestats_period_stats s JOIN pulsestats_entities e ON e.id = s.entity_id "
            "JOIN pulsestats_entity_types t ON t.id = e.type_id WHERE s.period_id = %s", (period_id,))
        for row in rows:
            row["start_value"], row["end_value"] = json_loads_maybe(row["start_value"]), json_loads_maybe(row["end_value"])
        return rows

    def load_period_infos(self, period_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT entity_id, info_id, start_value, end_value FROM pulsestats_period_infos WHERE period_id = %s", (period_id,))
        for row in rows:
            row["start_value"], row["end_value"] = json_loads_maybe(row["start_value"]), json_loads_maybe(row["end_value"])
        return rows

    def load_period_players(self, period_id: int) -> dict[int, int | None]:
        """player id -> the seconds they were playing in it, None when they are not known."""
        return {int(r["player_id"]): None if r["active_seconds"] is None else int(r["active_seconds"])
                for r in self.db.fetch_all("SELECT player_id, active_seconds FROM pulsestats_period_players "
                                           "WHERE period_id = %s", (period_id,))}

    @retry_on_lock_conflict  # one transaction
    def insert_period(self, server_id: int, kind: str, scope_entity_id: int | None, started_at: Any, parent_id: int | None = None) -> int:
        with self.db.transaction() as cur:
            cur.execute("INSERT INTO pulsestats_periods (server_id, kind, parent_id, scope_entity_id, started_at) VALUES (%s, %s, %s, %s, %s)",
                        (server_id, kind, parent_id, scope_entity_id, started_at))
            return int(cur.lastrowid)

    @retry_on_lock_conflict  # one transaction
    def close_period(self, period_id: int, ended_at: Any, data: dict, stats: list[tuple], infos: list[tuple],
                     players: list[tuple], awards: list[tuple], breakdown_type_id: int | None = None) -> None:
        """
        stats = [(period_id, entity_id, stat_id, counter, before, after)], infos = [(period_id, entity_id, info_id, before, after)],
        players = [(period_id, player_id)], awards = [(award_key, entity_id, rank, value)]. One transaction.

        `breakdown_type_id` (the player type) adds the period's players and their counters to the per-scope totals
        (EntityType.breakdown_period). Only the FIRST close does: a close that is written again - its commit was
        lost on the way back, and tick() retries it - must not count the same map twice.
        """
        with self.db.transaction() as cur:
            cur.execute("SELECT ended_at FROM pulsestats_periods WHERE id = %s FOR UPDATE", (period_id,))
            row = cur.fetchone()
            first_close = row is not None and row["ended_at"] is None
            _write_period_rows(cur, stats, infos, players)
            cur.execute("DELETE FROM pulsestats_awards WHERE period_id = %s", (period_id,))
            if awards:
                cur.executemany(
                    "INSERT INTO pulsestats_awards (period_id, award_key, entity_id, rank_position, value) VALUES (%s, %s, %s, %s, %s)",
                    [(period_id, key, entity_id, rank, value) for key, entity_id, rank, value in awards])
            cur.execute("UPDATE pulsestats_periods SET ended_at = %s, data = %s WHERE id = %s", (ended_at, json.dumps(data), period_id))
            if breakdown_type_id is not None and first_close:
                cur.execute(_BREAKDOWN_STATS_ROLLUP, (breakdown_type_id, period_id))
                cur.execute(_BREAKDOWN_PLAYERS_ROLLUP, (ended_at, ended_at, ended_at, ended_at, period_id))

    # ======================================================================================
    # Breakdowns: a player's totals per scope entity (per map), see EntityType.breakdown_period
    # ======================================================================================
    # Each read is the closed periods' totals PLUS the periods of that kind that are still open, whose rows the
    # flush keeps writing: so the map being played right now is on the page as of the last flush, and the close
    # moves it from one side to the other in one transaction. A breakdown kept by event (`kind` None, #776) is
    # its totals alone: the flush adds to them directly, and there is no period to read.
    @staticmethod
    def _breakdown_filters(alias: str, player_column: str, player_ids: Collection[int] | None,
                           scope_entity_id: int | None) -> tuple[str, tuple]:
        sql, params = "", ()
        if player_ids is not None:
            sql += f" AND {player_column} IN ({_placeholders(player_ids)})"
            params += tuple(int(one) for one in player_ids)
        if scope_entity_id is not None:
            sql += f" AND {alias}.scope_entity_id = %s"
            params += (int(scope_entity_id),)
        return sql, params

    def _breakdown_presence_sql(self, server_id: int, kind: str | None, scope_type_id: int, now: Any,
                                player_ids: Collection[int] | None, scope_entity_id: int | None) -> tuple[str, tuple]:
        closed, closed_params = self._breakdown_filters("b", "b.player_id", player_ids, scope_entity_id)
        live, live_params = self._breakdown_filters("p", "pp.player_id", player_ids, scope_entity_id)
        open_part, open_params = "", ()
        if kind is not None:
            open_part = (
                " UNION ALL "
                "SELECT p.scope_entity_id, pp.player_id, " + _PERIOD_COUNTS + ", " + _PRESENCE_SECONDS.format(start="p.started_at", end="%s")
                + ", CAST(%s AS DATETIME) FROM pulsestats_periods p JOIN pulsestats_period_players pp ON pp.period_id = p.id "
                "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
                f"WHERE p.server_id = %s AND p.kind = %s AND p.ended_at IS NULL AND e.type_id = %s{live}")
            open_params = (now, now, now, now, server_id, kind, scope_type_id, *live_params)
        sql = (
            "SELECT g.*, se.target_name AS scope_target FROM ("
            "SELECT x.scope_entity_id, x.player_id, SUM(x.periods) AS periods, SUM(x.seconds) AS seconds, "
            "MAX(x.last_at) AS last_at FROM ("
            "SELECT b.scope_entity_id, b.player_id, b.periods, b.seconds, b.last_at "
            "FROM pulsestats_breakdown_players b JOIN pulsestats_entities e ON e.id = b.scope_entity_id "
            f"WHERE e.type_id = %s{closed}"
            f"{open_part}"
            ") x GROUP BY x.scope_entity_id, x.player_id"
            ") g JOIN pulsestats_entities se ON se.id = g.scope_entity_id")
        params = (scope_type_id, *closed_params, *open_params)
        return sql, params

    def _breakdown_stats_sql(self, server_id: int, kind: str | None, scope_type_id: int,
                             player_ids: Collection[int] | None, scope_entity_id: int | None,
                             stat_id: int | None = None) -> tuple[str, tuple]:
        closed, closed_params = self._breakdown_filters("b", "b.player_id", player_ids, scope_entity_id)
        live, live_params = self._breakdown_filters("p", "ps.entity_id", player_ids, scope_entity_id)
        if stat_id is not None:
            closed, closed_params = closed + " AND b.stat_id = %s", (*closed_params, int(stat_id))
            live, live_params = live + " AND ps.stat_id = %s", (*live_params, int(stat_id))
        open_part, open_params = "", ()
        if kind is not None:
            open_part = (
                " UNION ALL "
                "SELECT p.scope_entity_id, ps.entity_id, ps.stat_id, ps.value "
                "FROM pulsestats_periods p JOIN pulsestats_period_stats ps ON ps.period_id = p.id "
                "JOIN pulsestats_entities e ON e.id = p.scope_entity_id "
                f"WHERE p.server_id = %s AND p.kind = %s AND p.ended_at IS NULL AND e.type_id = %s AND ps.value <> 0{live}")
            open_params = (server_id, kind, scope_type_id, *live_params)
        sql = (
            "SELECT x.scope_entity_id, x.player_id, x.stat_id, SUM(x.value) AS value FROM ("
            "SELECT b.scope_entity_id, b.player_id, b.stat_id, b.value "
            "FROM pulsestats_breakdown_stats b JOIN pulsestats_entities e ON e.id = b.scope_entity_id "
            f"WHERE e.type_id = %s{closed}"
            f"{open_part}"
            ") x GROUP BY x.scope_entity_id, x.player_id, x.stat_id")
        return sql, (scope_type_id, *closed_params, *open_params)

    def breakdown_presence(self, server_id: int, kind: str | None, scope_type_id: int, now: Any,
                           player_ids: Collection[int] | None = None,
                           scope_entity_id: int | None = None) -> list[dict[str, Any]]:
        """
        [{scope_entity_id, scope_target, player_id, periods, seconds, last_at}]: in how many periods of each scope
        entity a player was, for how long, and when the last one ended (now, for one still open).
        """
        if player_ids is not None and not player_ids:
            return []
        sql, params = self._breakdown_presence_sql(server_id, kind, scope_type_id, now, player_ids, scope_entity_id)
        return [{"scope_entity_id": int(r["scope_entity_id"]), "scope_target": r["scope_target"],
                 "player_id": int(r["player_id"]),
                 "periods": int(r["periods"] or 0), "seconds": int(r["seconds"] or 0), "last_at": r["last_at"]}
                for r in self.db.fetch_all(sql, params)]

    def breakdown_stats(self, server_id: int, kind: str | None, scope_type_id: int,
                        player_ids: Collection[int] | None = None,
                        scope_entity_id: int | None = None) -> list[dict[str, Any]]:
        """[{scope_entity_id, player_id, stat_id, value}]: what each player gained in each scope entity, per stat."""
        if player_ids is not None and not player_ids:
            return []
        sql, params = self._breakdown_stats_sql(server_id, kind, scope_type_id, player_ids, scope_entity_id)
        return [{"scope_entity_id": int(r["scope_entity_id"]), "player_id": int(r["player_id"]),
                 "stat_id": int(r["stat_id"]), "value": float(r["value"])}
                for r in self.db.fetch_all(sql, params)]

    def breakdown_together(self, server_id: int, kind: str | None, scope_type_id: int, now: Any,
                           player_ids: Collection[int], stat_ids: Collection[int] | None = None,
                           ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """
        breakdown_presence() and breakdown_stats() of these players added up, as if they were one: a row per scope
        entity, and one per scope entity and stat (`player_id` None). `stat_ids`: only these stats; None, every one.
        """
        sql, params = self._breakdown_presence_sql(server_id, kind, scope_type_id, now, player_ids, None)
        presence = [{"scope_entity_id": int(r["scope_entity_id"]), "scope_target": r["scope_target"], "player_id": None,
                     "periods": int(r["periods"] or 0), "seconds": int(r["seconds"] or 0), "last_at": r["last_at"]}
                    for r in self.db.fetch_all(
                        "SELECT f.scope_entity_id, MAX(f.scope_target) AS scope_target, SUM(f.periods) AS periods, "
                        f"SUM(f.seconds) AS seconds, MAX(f.last_at) AS last_at FROM ({sql}) f GROUP BY f.scope_entity_id",
                        params)]
        stats = []
        for stat_id in (None,) if stat_ids is None else stat_ids:
            sql, params = self._breakdown_stats_sql(server_id, kind, scope_type_id, player_ids, None, stat_id)
            stats += [{"scope_entity_id": int(r["scope_entity_id"]), "player_id": None, "stat_id": int(r["stat_id"]),
                       "value": float(r["value"])}
                      for r in self.db.fetch_all(
                          f"SELECT f.scope_entity_id, f.stat_id, SUM(f.value) AS value FROM ({sql}) f "
                          "GROUP BY f.scope_entity_id, f.stat_id", params)]
        return presence, stats

    # ---- everybody's favourites at once: the winner of each player's own ranking (EntityType.favourites,
    # entity/breakdown.py favourite), worked out in the database rather than a row per player and stat here ----
    @staticmethod
    def _favourite_winners(totals: str, order: str, hide_bots: bool) -> tuple[str, list[Any]]:
        """The SQL of (player_id, favourite) over `totals` (player_id, place, total...): players anybody may see only."""
        bots, params = RankingRules(hide_bots=hide_bots).clause()
        return (f"SELECT t.player_id, SUBSTRING_INDEX(GROUP_CONCAT(t.place ORDER BY {order} SEPARATOR '\n'), '\n', 1) "
                f"AS favourite FROM ({totals}) t JOIN pulsestats_entities e ON e.id = t.player_id "
                "JOIN pulsestats_players p ON p.entity_id = e.id "
                f"WHERE t.total > 0 AND p.hide_rank = 0 AND p.hide_profile = 0 {bots}GROUP BY t.player_id", params)

    def favourites_by_stats(self, weights: Collection[tuple[int, str, float]],
                            hide_bots: bool = True) -> dict[int, str]:
        """
        player id -> the target name whose stats add up to the most, of `weights`: (stat id, the target name the stat
        is about, its weight). A tie goes to the first name, and nobody without anything above 0 is in it.
        """
        if not weights:
            return {}
        names = sorted({name for _stat, name, _weight in weights})
        rows = [(int(stat_id), names.index(name), float(weight)) for stat_id, name, weight in weights]
        place = "CASE sv.stat_id " + "WHEN %s THEN %s " * len(rows) + "END"
        weight = "CASE sv.stat_id " + "WHEN %s THEN %s " * len(rows) + "END"
        totals = (f"SELECT sv.entity_id AS player_id, {place} AS place, "
                  f"SUM(COALESCE(sv.value_int, sv.value_real, 0) * {weight}) AS total "
                  f"FROM pulsestats_stat_values sv WHERE sv.stat_id IN ({_placeholders(rows)}) "
                  "GROUP BY sv.entity_id, place")
        sql, params = self._favourite_winners(totals, "t.total DESC, t.place", hide_bots)
        found = self.db.fetch_all(sql, (*(value for stat, at, _w in rows for value in (stat, at)),
                                        *(value for stat, _at, w in rows for value in (stat, w)),
                                        *(stat for stat, _at, _w in rows), *params))
        return {int(row["player_id"]): names[int(row["favourite"])] for row in found}

    def favourites_by_breakdown(self, server_id: int, kind: str | None, scope_type_id: int, now: Any,
                                score: Mapping[str | int, float], multiply: Mapping[str | int, float],
                                hide_bots: bool = True) -> dict[int, str]:
        """
        player id -> the scope entity (their map) that scores highest: entity/breakdown.py favourite()'s own score
        and ties. The keys of `score` and `multiply` are "periods", "seconds" or a stat id.
        """
        base, params = self._breakdown_presence_sql(server_id, kind, scope_type_id, now, None, None)
        joins = ""
        columns: dict[str | int, str] = {"periods": "g.periods", "seconds": "g.seconds"}
        for stat_id in sorted({key for key in (*score, *multiply) if isinstance(key, int)}):
            stats, stats_params = self._breakdown_stats_sql(server_id, kind, scope_type_id, None, None, stat_id)
            joins += (f" LEFT JOIN ({stats}) s{stat_id} ON s{stat_id}.scope_entity_id = g.scope_entity_id "
                      f"AND s{stat_id}.player_id = g.player_id")
            params += stats_params
            columns[stat_id] = f"COALESCE(s{stat_id}.value, 0)"
        total = "(" + " + ".join(f"{columns[key]} * {float(weight)!r}" for key, weight in score.items()) + ")"
        for key, weight in multiply.items():
            total += f" * (1 + {float(weight)!r} * LOG2(1 + GREATEST(0, {columns[key]})))"
        totals = (f"SELECT g.player_id, g.scope_target AS place, g.seconds, g.periods, {total} AS total "
                  f"FROM ({base}) g{joins}")
        sql, bot_params = self._favourite_winners(totals, "t.total DESC, t.seconds DESC, t.periods DESC, t.place",
                                                  hide_bots)
        return {int(row["player_id"]): str(row["favourite"])
                for row in self.db.fetch_all(sql, (*params, *bot_params))}

    def breakdown_ranking(self, server_id: int, kind: str | None, scope_type_id: int, scope_entity_id: int, now: Any,
                          order_by: int | str, descending: bool = True, limit: int = 50, offset: int = 0,
                          exclude_hidden_players: bool = True) -> tuple[list[dict[str, Any]], int]:
        """
        The players of one scope entity (everybody who played a period of it), ranked by `order_by`: a stat id,
        or "periods" / "seconds". Returns ([{player_id, target_name, current_name, data, value}], total): `data`
        is the player entity's, for their picture.
        """
        presence, presence_params = self._breakdown_presence_sql(server_id, kind, scope_type_id, now, None,
                                                                 scope_entity_id)
        if isinstance(order_by, str):
            if order_by not in ("periods", "seconds"):
                raise ValueError(f"Cannot rank a breakdown by {order_by!r}")
            value, joined, joined_params = f"pr.{order_by}", "", ()
        else:
            stats, joined_params = self._breakdown_stats_sql(server_id, kind, scope_type_id, None, scope_entity_id,
                                                             int(order_by))
            value, joined = "COALESCE(st.value, 0)", f" LEFT JOIN ({stats}) st ON st.player_id = pr.player_id"
        visibility = (" WHERE (pl.entity_id IS NULL OR (pl.hide_rank = 0 AND pl.hide_profile = 0))"
                      if exclude_hidden_players else "")
        base = (f"FROM ({presence}) pr{joined} JOIN pulsestats_entities e ON e.id = pr.player_id "
                f"LEFT JOIN pulsestats_players pl ON pl.entity_id = pr.player_id{visibility}")
        params = (*presence_params, *joined_params)
        total = self.db.fetch_one(f"SELECT COUNT(*) AS total {base}", params)
        rows = self.db.fetch_all(
            f"SELECT pr.player_id, e.target_name, e.data, pl.current_name, {value} AS value {base} "
            f"ORDER BY value {'DESC' if descending else 'ASC'}, pr.player_id LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)))
        return ([{"player_id": int(r["player_id"]), "target_name": r["target_name"],
                  "current_name": r["current_name"], "data": json_loads_maybe(r["data"]),
                  "value": float(r["value"] or 0)} for r in rows],
                int(total["total"]) if total else 0)

    def reset_breakdowns(self, entity_type_id: int, entity_id: int | None = None,
                         as_scope: bool = False) -> int:
        """
        Delete breakdown totals, so what is left is only what the periods still open are counting (#182).

        `as_scope` says which side of a (scope entity, player) row the entity is: False deletes a PLAYER's
        totals on every map, True deletes every player's totals on one map - a reset of a player, or a reset of
        a map. `entity_id` = one entity, None = every entity of `entity_type_id`.

        Both tables are cleared together: leaving pulsestats_breakdown_players behind would keep a times played
        with no stats under it, which reads as a map somebody played and did nothing on.
        """
        column = "scope_entity_id" if as_scope else "player_id"
        deleted = 0
        for table in ("pulsestats_breakdown_stats", "pulsestats_breakdown_players"):
            if entity_id is not None:
                deleted += self.db.execute(f"DELETE FROM {table} WHERE {column} = %s", (entity_id,))
            else:
                deleted += self.db.execute(
                    f"DELETE FROM {table} WHERE {column} IN "
                    "(SELECT id FROM pulsestats_entities WHERE type_id = %s)", (entity_type_id,))
        return deleted

    def reset_open_period_stats(self, period_ids: Collection[int], entity_type_id: int,
                                entity_id: int | None = None) -> int:
        """
        Delete the rows the periods still open have written for an entity, so a reset is not undone when they
        close: a close adds the period's counters to the breakdown totals, and a map open at the time of the
        reset would otherwise put back what it had already flushed. The in-memory counters are dropped by
        PeriodManager.forget_entity_stats(), which is what stops the rest from being written after this.

        Only the counters go. pulsestats_period_players is left alone, so the entity is still somebody who
        played in that period: they really were there, and a reset is about the numbers. A map still open when
        the reset runs therefore counts as one played once it closes, with no stats under it.
        """
        if not period_ids:
            return 0
        ids = tuple(int(one) for one in period_ids)
        if entity_id is not None:
            return self.db.execute(
                f"DELETE FROM pulsestats_period_stats WHERE period_id IN ({_placeholders(ids)}) AND entity_id = %s",
                (*ids, entity_id))
        return self.db.execute(
            f"DELETE FROM pulsestats_period_stats WHERE period_id IN ({_placeholders(ids)}) AND entity_id IN "
            "(SELECT id FROM pulsestats_entities WHERE type_id = %s)", (*ids, entity_type_id))

    def abort_period(self, period_id: int, ended_at: Any) -> None:
        self.db.execute("UPDATE pulsestats_periods SET ended_at = %s, data = %s WHERE id = %s",
                        (ended_at, json.dumps({"aborted": True}), period_id))

    # ======================================================================================
    # Maintenance
    # ======================================================================================
    def cleanup_period_details(self, older_than_days: float, batch_size: int = 5000, periods_per_batch: int = 200) -> int:
        """
        Delete the stats, infos and players of the periods that ENDED more than N days ago, in small batches. The period
        rows, their `data` summary and their awards stay. Open periods are never touched.

        The expired periods are picked first, a few hundred ids at a time (a cursor on the id), and their rows deleted
        by primary-key prefix. `DELETE ... WHERE period_id IN (SELECT ...) LIMIT` cannot be
        rewritten as a semijoin, so MySQL scanned the whole child table for it and locked every row it read, open
        periods' rows and pulsestats_periods included: 2M rows, 4.9 s and 2M row locks on MySQL 8.4 with nothing to
        delete, every day, blocking the flushes meanwhile.
        """
        if older_than_days <= 0:
            return 0
        cutoff = utcnow() - timedelta(days=older_than_days)
        total, after = 0, 0
        while True:
            rows = self.db.fetch_all(
                "SELECT id FROM pulsestats_periods WHERE ended_at IS NOT NULL AND ended_at < %s AND id > %s "
                "ORDER BY id LIMIT %s", (cutoff, after, int(periods_per_batch)))
            ids = [int(row["id"]) for row in rows]
            if not ids:
                break
            for table in ("pulsestats_period_stats", "pulsestats_period_infos", "pulsestats_period_players"):
                while True:
                    deleted = self.db.execute(
                        f"DELETE FROM {table} WHERE period_id IN ({_placeholders(ids)}) LIMIT %s", (*ids, int(batch_size)))
                    total += deleted
                    if deleted < batch_size:
                        break
            after = ids[-1]
            if len(ids) < periods_per_batch:
                break
        return total

    def cleanup_stat_changes(self, older_than_days: float, batch_size: int = 5000) -> int:
        """The main stat's log (#363) is kept as long as the raw events are: CleanupTimeDays."""
        if older_than_days <= 0:
            return 0
        cutoff = utcnow() - timedelta(days=older_than_days)
        total = 0
        while True:
            deleted = self.db.execute(
                "DELETE FROM pulsestats_stat_changes WHERE changed_at < %s LIMIT %s", (cutoff, int(batch_size))
            )
            total += deleted
            if deleted < batch_size:
                return total

    def cleanup_events(self, older_than_days: float, batch_size: int = 5000) -> int:
        """
        Delete raw events older than N days in small batches (a single huge DELETE locks the
        table for a long time). event_participants rows go away by ON DELETE CASCADE.
        """
        if older_than_days <= 0:
            return 0
        cutoff = utcnow() - timedelta(days=older_than_days)
        total = 0
        while True:
            deleted = self.db.execute(
                "DELETE FROM pulsestats_events WHERE occurred_at < %s LIMIT %s", (cutoff, int(batch_size))
            )
            total += deleted
            if deleted < batch_size:
                return total

    # ======================================================================================
    # Schedules (pulsestats_schedules; ScheduleManager runs them)
    # ======================================================================================
    def load_active_schedules(self, server_id: int) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT id, name, entity_type, action, target_name, stat_keys, older_than_days, interval_hours, "
            "last_run_at FROM pulsestats_schedules WHERE server_id = %s AND is_active = 1",
            (server_id,),
        )
        for row in rows:
            row["stat_keys"] = json_loads_maybe(row["stat_keys"])
        return rows

    def mark_schedule_run(self, schedule_id: int, when: Any) -> None:
        self.db.execute("UPDATE pulsestats_schedules SET last_run_at = %s WHERE id = %s", (when, schedule_id))

    # ======================================================================================
    # Config groups (pulsestats_config_groups; server/ConfigGroups.py turns them on and off)
    # ======================================================================================
    def load_config_groups(self, server_id: int) -> list[dict[str, Any]]:
        """Every group of the server but the ones that are `off`: those are never on, so the daemon needs none of them."""
        return self.db.fetch_all(
            "SELECT id, name, config_values, mode, starts_at, ends_at, yearly, weekdays, daily_from, daily_until, "
            "priority FROM pulsestats_config_groups WHERE server_id = %s AND mode <> 'off'",
            (server_id,),
        )

    def find_stale_entity_ids(self, type_id: int, cutoff: Any, limit: int = 5000) -> list[int]:
        """Candidate ids for delete_entities: not touched since `cutoff`. The caller still has to check each one
        isn't dirty in memory before actually deleting it (ScheduleManager, not here: this module never touches
        in-memory objects)."""
        rows = self.db.fetch_all(
            "SELECT id FROM pulsestats_entities WHERE type_id = %s AND COALESCE(updated_at, created_at) < %s LIMIT %s",
            (type_id, cutoff, int(limit)),
        )
        return [row["id"] for row in rows]

    def delete_entities_by_id(self, entity_ids: Collection[int]) -> int:
        """Cascades to stat_values/info_values/event_participants/sessions/etc. (ON DELETE CASCADE)."""
        if not entity_ids:
            return 0
        ids = tuple(entity_ids)
        return self.db.execute(f"DELETE FROM pulsestats_entities WHERE id IN ({_placeholders(ids)})", ids)

    def reset_stat_values(self, stat_ids: Collection[int], entity_type_id: int, entity_id: int | None = None) -> int:
        """
        Delete stat_values rows so the next read is value_config.initial again (stat.py's current_value
        fallback for a stat with no row). `entity_id` = one entity; None = every entity of `entity_type_id`.
        """
        if not stat_ids:
            return 0
        ids = tuple(stat_ids)
        if entity_id is not None:
            return self.db.execute(
                f"DELETE FROM pulsestats_stat_values WHERE entity_id = %s AND stat_id IN ({_placeholders(ids)})",
                (entity_id, *ids),
            )
        return self.db.execute(
            f"DELETE FROM pulsestats_stat_values WHERE stat_id IN ({_placeholders(ids)}) "
            "AND entity_id IN (SELECT id FROM pulsestats_entities WHERE type_id = %s)",
            (*ids, entity_type_id),
        )
