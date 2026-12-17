"""
Importing an HLstats database into one PulseStats server: the panel's **Import from HLstats** page
(api/web/routes/hlstats.py) and tools/import_hlstats.py.

Every kind of HLstats keeps the same `hlstats_*` tables - the original HLstats 1.x, HLstatsX, ELstatsNEO and
HLstatsX:CE up to 1.7 - but not the same COLUMNS: HLstats 1.x has no `last_event`, `connection_time`, `flag`,
`shots`/`hits`/`headshots` on its players, no totals on its servers and weapons, no `Maps_Counts`, no
`headshot` on a frag. So nothing here assumes a column: the tables and columns are read from
information_schema first (`HLstatsSchema`), a missing column is read as its default, and a missing total is
counted from the event log instead. The table prefix is configurable, and a server with lower_case_table_names
(Windows) is found too.

**Everything starts from one row of hlstats_Servers** (`serverId`): the server being moved. Its game
(`hlstats_Servers.game`) decides which players, weapons and maps are its own, since an HLstats database holds
many games and a PulseStats server is one. A player's totals in HLstats are per GAME, not per server, so
`player_scope` says which to take:

* `game` (default): `hlstats_Players` as it is - complete, but on a game with several HLstats servers it is
  their sum;
* `server`: only the players seen on that server, their kills, deaths, suicides, teamkills, time, shots and
  hits counted from its event log - this server's alone, but only as far back as HLstats still has events
  (`DeleteDays`, 28 days by default). The skill cannot be split and stays the game's.

Values are written stat by stat **by key**: only where the PulseStats server has a stat of that key (the
games/css_default.json keys are HLstats' CS:S ones). What HLstats had that the server does not is reported, not
invented. Not imported: HLstats clans (tags; a PulseStats clan is a Steam group), awards, the daily history,
bots and players without a Steam id (LAN mode).

`existing` decides what happens to a player already in PulseStats: `skip` (default) leaves them alone, `add`
adds HLstats' counts to theirs (the skill adds what HLstats gained above its start of 1000), `replace`
overwrites. Weapons, maps and the server always exist (the pack makes them): with `skip` they only get the
stats they have no value of yet.

**A running daemon**: the entities it holds in memory (the weapons, the maps, the server, the online players)
are written back by its next flush, so writing them in the database alone would be undone. `ImportOptions.live`
is a snapshot of their values; the import reads them from it and hands their new values back in
`report.live` instead of writing them, for the caller to set in memory (api/web/routes/hlstats.py).
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pulsestats.Constants import ValueType
from pulsestats.core.Batch import FlushBatch
from pulsestats.utils.common import utcnow

STEAM64_BASE = 76561197960265728
EXISTING_MODES = ("skip", "add", "replace")
PLAYER_SCOPES = ("game", "server")
HLSTATS_SKILL_START = 1000                     # hlstats_Players.skill's default

# hlstats_Players column -> PulseStats player stat key (connection_time is seconds)
PLAYER_COLUMNS = {
    "kills": "kills", "deaths": "deaths", "suicides": "suicides", "headshots": "headshots",
    "teamkills": "teamkills", "skill": "skill", "shots": "shots", "hits": "hits", "connection_time": "playtime",
}
# what a player row is read with, and the value of a column the HLstats version does not have
PLAYER_DEFAULTS: dict[str, Any] = {
    "lastName": "", "lastAddress": "", "flag": "", "kills": 0, "deaths": 0, "suicides": 0, "skill": 1000,
    "shots": 0, "hits": 0, "teamkills": 0, "headshots": 0, "connection_time": 0, "hideranking": 0,
    "last_event": 0, "createdate": 0,
}
# hlstats_Players.hideranking values that hide a player's rank: 1 the player's own choice (hlx_hideranking) or an
# admin's, 2 a banned player. 3 is HLstatsX:CE's own "inactive" flag (hlstats-awards.pl sets it once a player's
# activity runs out, and their next event clears it back to 0): a player who comes back is not hiding, and
# PulseStats leaves inactive players out of its rankings by itself (RankingInactiveDays).
HIDDEN_RANKINGS = (1, 2)
# hlstats_Events_Statsme2 column -> player stat key (games/css_default.json's hit groups)
HITGROUP_COLUMNS = {
    "head": "head_hits", "chest": "chest_hits", "stomach": "stomach_hits", "leftarm": "left_arm_hits",
    "rightarm": "right_arm_hits", "leftleg": "left_leg_hits", "rightleg": "right_leg_hits",
}
# hlstats_Servers columns that are totals of the whole server (the map_* ones are the current map, except this one)
SERVER_COLUMNS = ("kills", "rounds", "suicides", "headshots", "bombs_planted", "bombs_defused", "ct_wins",
                  "ts_wins", "ct_shots", "ct_hits", "ts_shots", "ts_hits", "map_changes")

_STEAM2 = re.compile(r"^(?:STEAM_\d:)?(?:\d:)?([01]):(\d+)$", re.IGNORECASE)
_STEAM3 = re.compile(r"^\[?U:1:(\d+)\]?$", re.IGNORECASE)
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]+$")


def steam64(unique_id: Any) -> str | None:
    """
    An HLstats uniqueId as a SteamID64, or None for a bot or an id that is no Steam account (LAN mode's IPs).

    Since HLstatsX:CE 1.5.1 it is the SteamID with "STEAM_0:" cut off (`1:23456`); older versions keep the
    prefix, and newer games may store a Steam3 `[U:1:N]` or a SteamID64.
    """
    text = str(unique_id or "").strip()
    if not text or text.upper().startswith("BOT"):
        return None
    if text.isdigit() and len(text) == 17 and text.startswith("7656"):
        return text
    match = _STEAM2.match(text)
    if match:
        return str(STEAM64_BASE + int(match.group(2)) * 2 + int(match.group(1)))
    match = _STEAM3.match(text)
    if match:
        return str(STEAM64_BASE + int(match.group(1)))
    return None


def from_unix(seconds: Any) -> datetime | None:
    """An HLstats unix time (0 is "never") as the naive UTC datetime the PulseStats tables hold."""
    try:
        value = int(seconds or 0)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return datetime.fromtimestamp(value, timezone.utc).replace(tzinfo=None)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, (bytes, bytearray)) else str(value)


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _hideranking(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def hides_rank(hideranking: Any) -> bool:
    """Whether an hlstats_Players.hideranking hides the player's rank in PulseStats (HIDDEN_RANKINGS)."""
    return _hideranking(hideranking) in HIDDEN_RANKINGS


# ================================================================================================ the source
class HLstatsSchema:
    """
    Which `<prefix>_*` tables and columns this HLstats database has, read from information_schema. Names are
    matched without case (a MySQL on Windows lowers them) and quoted as they really are.
    """

    def __init__(self, db: Any, prefix: str = "hlstats"):
        if not _IDENTIFIER.match(prefix):
            raise ValueError(f"Invalid table prefix: {prefix!r}")
        self.db = db
        self.prefix = prefix
        rows = db.fetch_all(
            "SELECT TABLE_NAME AS t, COLUMN_NAME AS c FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s", (prefix.replace("_", "\\_") + "\\_%",))
        self.tables: dict[str, tuple[str, dict[str, str]]] = {}
        start = len(prefix) + 1
        for row in rows:
            actual, column = _text(row["t"]), _text(row["c"])
            name, columns = self.tables.setdefault(actual[start:].lower(), (actual, {}))
            columns[column.lower()] = column
        if "players" not in self.tables or "servers" not in self.tables:
            raise ValueError(f"No HLstats database here: no {prefix}_Players / {prefix}_Servers table")

    def has(self, table: str, column: str | None = None) -> bool:
        found = self.tables.get(table.lower())
        return found is not None and (column is None or column.lower() in found[1])

    def t(self, table: str) -> str:
        return f"`{self.tables[table.lower()][0]}`"

    def c(self, table: str, column: str, default: Any = 0, alias: str | None = None, prefix: str = "") -> str:
        """`column` AS alias when the table has it, else the default AS alias."""
        alias = alias or column
        found = self.tables.get(table.lower())
        if found is not None and column.lower() in found[1]:
            return f"{prefix}`{found[1][column.lower()]}` AS `{alias}`"
        literal = "''" if isinstance(default, str) else str(int(default))
        return f"{literal} AS `{alias}`"

    def version(self) -> str:
        """What the database says it is: hlstats_Options' `version` (HLstatsX:CE), else what its tables show."""
        if self.has("options", "keyname") and self.has("options", "value"):
            row = self.db.fetch_one(f"SELECT value FROM {self.t('options')} WHERE keyname = 'version'")
            if row and row.get("value"):
                return f"HLstatsX:CE {_text(row['value'])}"
        if self.has("players", "createdate"):
            return "HLstatsX:CE"
        if self.has("players", "last_event"):
            return "HLstatsX"
        return "HLstats 1.x"


def list_servers(db: Any, prefix: str = "hlstats") -> dict[str, Any]:
    """
    Every server of the HLstats database, for the panel to pick one from: its id, name, address:port, game and
    how many other servers share that game (whose players' totals are shared with it).
    """
    schema = HLstatsSchema(db, prefix)
    games = ""
    if schema.has("games"):
        games = (f"LEFT JOIN {schema.t('games')} g ON g.code = s.game")
    columns = [
        "s.serverId", schema.c("servers", "name", "", prefix="s."), schema.c("servers", "address", "", prefix="s."),
        schema.c("servers", "port", 0, prefix="s."), schema.c("servers", "publicaddress", "", prefix="s."),
        "s.game", schema.c("servers", "kills", 0, prefix="s."), schema.c("servers", "players", 0, prefix="s."),
    ]
    if games:
        columns += [schema.c("games", "name", "", alias="game_name", prefix="g."),
                    schema.c("games", "realgame", "", prefix="g.")]
    rows = db.fetch_all(f"SELECT {', '.join(columns)} FROM {schema.t('servers')} s {games} "
                        f"ORDER BY s.game, s.serverId")
    per_game: dict[str, int] = {}
    for row in rows:
        per_game[str(row["game"])] = per_game.get(str(row["game"]), 0) + 1
    players: dict[str, int] = {}
    if schema.has("players", "game"):
        for row in db.fetch_all(f"SELECT game, COUNT(*) AS n FROM {schema.t('players')} GROUP BY game"):
            players[_text(row["game"])] = int(row["n"])
    servers = []
    for row in rows:
        game = _text(row["game"])
        servers.append({
            "id": int(row["serverId"]), "name": _text(row["name"]), "address": _text(row["address"]),
            "port": int(row["port"] or 0), "public_address": _text(row["publicaddress"]), "game": game,
            "game_name": _text(row.get("game_name") or "") or game, "realgame": _text(row.get("realgame") or ""),
            "kills": int(row["kills"] or 0), "game_servers": per_game[game], "game_players": players.get(game),
        })
    return {"version": schema.version(), "servers": servers}


class HLstatsSource:
    """
    One HLstats server's data (`server_id` of hlstats_Servers), read with the columns this database has. `db`
    has fetch_all / fetch_one (core.DatabaseHandler). Nothing is ever written.
    """

    def __init__(self, db: Any, server_id: int, prefix: str = "hlstats", player_scope: str = "game"):
        if player_scope not in PLAYER_SCOPES:
            raise ValueError(f"player_scope must be one of {', '.join(PLAYER_SCOPES)}")
        self.db = db
        self.schema = HLstatsSchema(db, prefix)
        self.player_scope = player_scope
        s = self.schema
        row = db.fetch_one(f"SELECT serverId, game FROM {s.t('servers')} WHERE serverId = %s", (int(server_id),))
        if row is None:
            raise ValueError(f"No HLstats server {server_id}")
        self.server_id = int(row["serverId"])
        self.game = _text(row["game"])

    # ---- helpers -------------------------------------------------------------------------------------
    def _fetch(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return self.db.fetch_all(sql, tuple(params))

    def _game_filter(self, table: str, alias: str = "") -> tuple[str, list[Any]]:
        if self.schema.has(table, "game"):
            return f"{alias}game = %s", [self.game]
        return "1 = 1", []

    def _seen_here(self) -> tuple[str, list[Any]]:
        """A subquery of the players seen on this server, as far back as its event log goes."""
        s, parts, params = self.schema, [], []
        for table, column in (("events_entries", "playerId"), ("events_connects", "playerId"),
                              ("events_frags", "killerId"), ("events_frags", "victimId")):
            if s.has(table, column) and s.has(table, "serverId"):
                parts.append(f"SELECT {column} FROM {s.t(table)} WHERE serverId = %s")
                params.append(self.server_id)
        if not parts:
            return "SELECT NULL", []
        return " UNION ".join(parts), params

    # ---- players -------------------------------------------------------------------------------------
    def players(self) -> list[dict[str, Any]]:
        s = self.schema
        columns = ", ".join(s.c("players", name, default) for name, default in PLAYER_DEFAULTS.items())
        where, params = self._game_filter("players")
        if self.player_scope == "server":
            seen, seen_params = self._seen_here()
            where += f" AND playerId IN ({seen})"
            params += seen_params
        rows = self._fetch(f"SELECT playerId, {columns} FROM {s.t('players')} WHERE {where}", params)
        if not s.has("players", "last_event") or not s.has("players", "createdate"):
            self._dates_from_connects(rows)
        if self.player_scope == "server":
            self._server_counters(rows)
        return rows

    def _dates_from_connects(self, rows: list[dict[str, Any]]) -> None:
        """An HLstats without last_event / createdate: the first and last connection of the log stand for them."""
        s = self.schema
        if not s.has("events_connects", "eventTime"):
            return
        found = {int(row["playerId"]): row for row in self._fetch(
            f"SELECT playerId, UNIX_TIMESTAMP(MIN(eventTime)) AS first, UNIX_TIMESTAMP(MAX(eventTime)) AS last "
            f"FROM {s.t('events_connects')} GROUP BY playerId")}
        for row in rows:
            dates = found.get(int(row["playerId"]))
            if dates is None:
                continue
            if not int(row["last_event"] or 0):
                row["last_event"] = int(dates["last"] or 0)
            if not int(row["createdate"] or 0):
                row["createdate"] = int(dates["first"] or 0)

    def _counted(self, table: str, select: str, group: str, where: str = "") -> dict[int, dict[str, Any]]:
        if not self.schema.has(table):
            return {}
        rows = self._fetch(f"SELECT {group} AS pid, {select} FROM {self.schema.t(table)} "
                           f"WHERE serverId = %s {where} GROUP BY {group}", [self.server_id])
        return {int(row["pid"]): row for row in rows}

    def _server_counters(self, rows: list[dict[str, Any]]) -> None:
        """player_scope=server: this server's counts from its event log replace the game's totals."""
        s = self.schema
        headshot = "SUM(headshot)" if s.has("events_frags", "headshot") else "0"
        kills = self._counted("events_frags", f"COUNT(*) AS kills, {headshot} AS headshots", "killerId",
                              "AND killerId <> victimId")
        deaths = self._counted("events_frags", "COUNT(*) AS deaths", "victimId")
        suicides = self._counted("events_suicides", "COUNT(*) AS suicides", "playerId")
        teamkills = self._counted("events_teamkills", "COUNT(*) AS teamkills", "killerId")
        time: dict[int, dict[str, Any]] = {}
        if s.has("events_connects", "eventTime_Disconnect"):
            time = self._counted("events_connects",
                                 "SUM(TIMESTAMPDIFF(SECOND, eventTime, eventTime_Disconnect)) AS connection_time",
                                 "playerId", "AND eventTime_Disconnect > eventTime")
        shots = {}
        if s.has("events_statsme", "shots"):
            shots = self._counted("events_statsme", "SUM(shots) AS shots, SUM(hits) AS hits", "playerId")
        for row in rows:
            pid = int(row["playerId"])
            row["kills"] = _num((kills.get(pid) or {}).get("kills"))
            row["headshots"] = _num((kills.get(pid) or {}).get("headshots"))
            row["deaths"] = _num((deaths.get(pid) or {}).get("deaths"))
            row["suicides"] = _num((suicides.get(pid) or {}).get("suicides"))
            row["teamkills"] = _num((teamkills.get(pid) or {}).get("teamkills"))
            row["connection_time"] = _num((time.get(pid) or {}).get("connection_time"))
            row["shots"] = _num((shots.get(pid) or {}).get("shots"))
            row["hits"] = _num((shots.get(pid) or {}).get("hits"))

    def unique_ids(self) -> list[dict[str, Any]]:
        where, params = self._game_filter("playeruniqueids")
        return self._fetch(f"SELECT playerId, uniqueId FROM {self.schema.t('playeruniqueids')} WHERE {where}",
                           params)

    def player_names(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("playernames"):
            return []
        where, params = self._game_filter("players", "p.")
        return self._fetch(
            f"SELECT n.playerId, n.name, {s.c('playernames', 'lastuse', 0, prefix='n.')}, "
            f"{s.c('playernames', 'numuses', 1, prefix='n.')} FROM {s.t('playernames')} n "
            f"JOIN {s.t('players')} p ON p.playerId = n.playerId WHERE {where}", params)

    # ---- the event log of this server ----------------------------------------------------------------
    def weapon_frags(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("events_frags", "weapon"):
            return []
        headshot = "SUM(headshot)" if s.has("events_frags", "headshot") else "0"
        return self._fetch(
            f"SELECT killerId AS playerId, weapon, COUNT(*) AS kills, {headshot} AS headshots "
            f"FROM {s.t('events_frags')} WHERE serverId = %s AND killerId <> victimId GROUP BY killerId, weapon",
            [self.server_id])

    def actions(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("actions", "code"):
            return []
        rows: list[dict[str, Any]] = []
        for table in ("events_playeractions", "events_playerplayeractions"):
            if s.has(table, "actionId"):
                rows += self._fetch(
                    f"SELECT e.playerId, a.code, COUNT(*) AS count FROM {s.t(table)} e "
                    f"JOIN {s.t('actions')} a ON a.id = e.actionId WHERE e.serverId = %s GROUP BY e.playerId, a.code",
                    [self.server_id])
        return rows

    def hitgroups(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("events_statsme2"):
            return []
        columns = ", ".join(f"SUM({column}) AS {column}" if s.has("events_statsme2", column) else f"0 AS {column}"
                            for column in HITGROUP_COLUMNS)
        return self._fetch(f"SELECT playerId, {columns} FROM {s.t('events_statsme2')} WHERE serverId = %s "
                           f"GROUP BY playerId", [self.server_id])

    def connections(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("events_connects"):
            return []
        return self._fetch(f"SELECT playerId, COUNT(*) AS count FROM {s.t('events_connects')} WHERE serverId = %s "
                           f"GROUP BY playerId", [self.server_id])

    def player_ips(self) -> list[dict[str, Any]]:
        s = self.schema
        if not s.has("events_connects", "ipAddress"):
            return []
        return self._fetch(
            f"SELECT playerId, ipAddress, MIN(eventTime) AS first_seen, MAX(eventTime) AS last_seen, "
            f"COUNT(*) AS count FROM {s.t('events_connects')} WHERE serverId = %s AND ipAddress <> '' "
            f"GROUP BY playerId, ipAddress", [self.server_id])

    # ---- weapons, maps, the server --------------------------------------------------------------------
    def weapons(self) -> list[dict[str, Any]]:
        """The game's weapon totals (player_scope=game) when HLstats keeps them, else this server's frags per weapon."""
        s = self.schema
        names: dict[str, str] = {}
        if s.has("weapons", "code"):
            where, params = self._game_filter("weapons")
            rows = self._fetch(f"SELECT code, {s.c('weapons', 'name', '')}, {s.c('weapons', 'kills', 0)}, "
                               f"{s.c('weapons', 'headshots', 0)} FROM {s.t('weapons')} WHERE {where}", params)
            if self.player_scope == "game" and s.has("weapons", "kills"):
                return rows
            names = {_text(row["code"]).lower(): _text(row["name"]) for row in rows}
        totals: dict[str, dict[str, Any]] = {}
        for row in self.weapon_frags():
            code = _text(row["weapon"]).lower()
            entry = totals.setdefault(code, {"code": code, "name": names.get(code, ""), "kills": 0, "headshots": 0})
            entry["kills"] += _num(row["kills"])
            entry["headshots"] += _num(row["headshots"])
        return list(totals.values())

    def maps(self) -> list[dict[str, Any]]:
        """The game's map totals (Maps_Counts, player_scope=game) when there are, else this server's frags per map."""
        s = self.schema
        if self.player_scope == "game" and s.has("maps_counts", "map"):
            where, params = self._game_filter("maps_counts")
            return self._fetch(f"SELECT map, {s.c('maps_counts', 'kills', 0)}, {s.c('maps_counts', 'headshots', 0)} "
                               f"FROM {s.t('maps_counts')} WHERE {where}", params)
        if not s.has("events_frags", "map"):
            return []
        headshot = "SUM(headshot)" if s.has("events_frags", "headshot") else "0"
        return self._fetch(f"SELECT map, COUNT(*) AS kills, {headshot} AS headshots FROM {s.t('events_frags')} "
                           f"WHERE serverId = %s AND killerId <> victimId AND map <> '' GROUP BY map",
                           [self.server_id])

    def server_totals(self) -> dict[str, float]:
        """This server's row of hlstats_Servers; kills, headshots and suicides from its log when it has none."""
        s = self.schema
        columns = [column for column in SERVER_COLUMNS if s.has("servers", column)]
        totals: dict[str, float] = {}
        if columns:
            row = self.db.fetch_one(f"SELECT {', '.join(columns)} FROM {s.t('servers')} WHERE serverId = %s",
                                    (self.server_id,)) or {}
            totals = {column: _num(row.get(column)) for column in columns}
        if "kills" not in totals and s.has("events_frags"):
            headshot = "SUM(headshot)" if s.has("events_frags", "headshot") else "0"
            row = self.db.fetch_one(f"SELECT COUNT(*) AS kills, {headshot} AS headshots FROM {s.t('events_frags')} "
                                    f"WHERE serverId = %s AND killerId <> victimId", (self.server_id,)) or {}
            totals["kills"] = _num(row.get("kills"))
            totals.setdefault("headshots", _num(row.get("headshots")))
        if "suicides" not in totals and s.has("events_suicides"):
            row = self.db.fetch_one(f"SELECT COUNT(*) AS n FROM {s.t('events_suicides')} WHERE serverId = %s",
                                    (self.server_id,)) or {}
            totals["suicides"] = _num(row.get("n"))
        return totals


# ================================================================================================ the import
@dataclass
class ImportOptions:
    existing: str = "skip"               # skip | add | replace
    with_ips: bool = False               # the IPs of the connection log, as the players' IP history
    with_events: bool = True             # per weapon / action / hit group / connection counts from the event log
    dry_run: bool = False
    batch_size: int = 500
    # (entity type code, target name) -> {stat key: value} of the entities a running daemon holds in memory
    live: dict[tuple[str, str], dict[str, Any]] | None = None


@dataclass
class ImportReport:
    players_read: int = 0
    players_total: int = 0               # with a Steam id: what the progress counts to
    players_done: int = 0
    players_created: int = 0
    players_updated: int = 0
    players_skipped: int = 0             # already in PulseStats, existing=skip
    bots_or_invalid: int = 0             # no Steam id: bots, LAN mode
    merged: int = 0                      # several HLstats players with one Steam id, added together
    names: int = 0
    ips: int = 0
    stats_written: int = 0
    entities: dict[str, int] = field(default_factory=dict)          # weapon / map / server -> how many written
    mapped: set[str] = field(default_factory=set)                   # PulseStats stat keys that received values
    unmapped: dict[str, int] = field(default_factory=dict)          # what HLstats had and the server has no key for
    # ("stat" | "info", type code, target name, key, value) of the entities in ImportOptions.live
    live: list[tuple[str, str, str, str, Any]] = field(default_factory=list)

    def missing(self, key: str, count: int = 1) -> None:
        self.unmapped[key] = self.unmapped.get(key, 0) + count

    def as_dict(self) -> dict[str, Any]:
        data = {key: value for key, value in self.__dict__.items() if key != "live"}
        return {**data, "mapped": sorted(self.mapped), "live_values": len(self.live),
                "unmapped": dict(sorted(self.unmapped.items(), key=lambda item: -item[1]))}


class _Definitions:
    """The stat and info definitions of the target server, by entity type code and key."""

    def __init__(self, repository: Any, server_id: int):
        self.types = {row["code"]: int(row["id"]) for row in repository.load_entity_types(server_id)}
        self.stats: dict[tuple[str, str], dict[str, Any]] = {}
        for row in repository.load_stat_definitions(server_id):
            config = row.get("value_config") or {}
            if not isinstance(config, dict) or config.get("derived") or config.get("formula"):
                continue                                      # a formula is computed, never stored
            try:
                value_type = ValueType(config.get("type", "int"))
            except ValueError:
                continue
            if not value_type.is_numeric:
                continue
            self.stats[(row["entity_type_code"], row["stat_key"])] = {
                "id": int(row["id"]), "type": value_type, "initial": config.get("initial", 0) or 0}
        self.infos = {(row["entity_type_code"], row["info_key"]): row
                      for row in repository.load_info_definitions(server_id)}

    def stat(self, code: str, key: str) -> dict[str, Any] | None:
        return self.stats.get((code, key))


class HLstatsImporter:
    """One import of an HLstats server into one PulseStats server: `run()` returns what it did. Blocking."""

    def __init__(self, repository: Any, server_id: int, server_short_name: str, source: Any,
                 options: ImportOptions | None = None, log: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None):
        self.repository = repository
        self.server_id = server_id
        self.server_short_name = server_short_name
        self.source = source
        self.options = options or ImportOptions()
        if self.options.existing not in EXISTING_MODES:
            raise ValueError(f"existing must be one of {', '.join(EXISTING_MODES)}")
        self.live = self.options.live or {}
        self.log = log or (lambda message: None)
        self.cancel = cancel
        self.report = ImportReport()
        self.defs = _Definitions(repository, server_id)
        if "player" not in self.defs.types:
            raise ValueError("The PulseStats server has no player type: install its game pack first")

    # ---------------------------------------------------------------------------------------- values
    def _value(self, definition: dict[str, Any], stored: Any, hl_value: float, baseline: float,
               existed: bool) -> Any | None:
        """What to store for one stat, or None to leave it: `existing` applied to what is there."""
        mode = self.options.existing
        if existed and stored is not None:
            if mode == "skip":
                return None
            if mode == "add":
                hl_value = _num(stored) + hl_value - baseline
        elif mode == "add" and baseline:
            hl_value = _num(definition["initial"]) + hl_value - baseline
        return float(hl_value) if definition["type"] is ValueType.FLOAT else int(round(hl_value))

    def _stored(self, code: str, target: str, entity_id: int | None) -> dict[int, Any]:
        """stat id -> the value there now: from the daemon's memory for a live entity, else from the database."""
        live = self.live.get((code, target))
        if live is not None:
            return {definition["id"]: live[key] for key in live
                    if (definition := self.defs.stat(code, key)) is not None}
        if entity_id is None:
            return {}
        values = {}
        for row in self.repository.load_stat_values(entity_id):
            values[int(row["stat_id"])] = next((row.get(column) for column in ("value_int", "value_real")
                                                if row.get(column) is not None), None)
        return values

    def _put(self, batch: FlushBatch, code: str, target: str, entity_id: int | None, existed: bool,
             stored: dict[int, Any], key: str, hl_value: float, baseline: float = 0.0) -> None:
        definition = self.defs.stat(code, key)
        if definition is None:
            self.report.missing(f"{code}.{key}")
            return
        value = self._value(definition, stored.get(definition["id"]), hl_value, baseline, existed)
        if value is None:
            return
        self.report.mapped.add(f"{code}.{key}")
        self.report.stats_written += 1
        if (code, target) in self.live:
            self.report.live.append(("stat", code, target, key, value))
        elif entity_id is not None:
            batch.stat_values.append((entity_id, definition["id"], definition["type"], value, utcnow()))

    def _flush(self, batch: FlushBatch) -> None:
        if not self.options.dry_run and not batch.is_empty:
            self.repository.write_batch(batch)

    def _cancelled(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    # ---------------------------------------------------------------------------------------- players
    def _players(self) -> dict[str, dict[str, Any]]:
        """steam64 -> the player HLstats has, several HLstats rows of one account added together."""
        ids_of: dict[int, str] = {}
        for row in self.source.unique_ids():
            steam = steam64(_text(row["uniqueId"]))
            if steam is not None:
                ids_of.setdefault(int(row["playerId"]), steam)
        players: dict[str, dict[str, Any]] = {}
        for row in self.source.players():
            self.report.players_read += 1
            steam = ids_of.get(int(row["playerId"]))
            if steam is None:
                self.report.bots_or_invalid += 1
                continue
            player = players.get(steam)
            if player is None:
                players[steam] = {"steam": steam, "hl_ids": [int(row["playerId"])], "row": dict(row),
                                  "stats": {}, "names": {}, "ips": {}}
                continue
            self.report.merged += 1
            player["hl_ids"].append(int(row["playerId"]))
            kept = player["row"]
            for column in PLAYER_COLUMNS:
                if column != "skill":
                    kept[column] = _num(kept[column]) + _num(row[column])
            kept["skill"] = max(_num(kept["skill"]), _num(row["skill"]))
            if int(row["last_event"] or 0) > int(kept["last_event"] or 0):
                for column in ("lastName", "lastAddress", "flag", "last_event"):
                    kept[column] = row[column]
            created = [int(value) for value in (kept["createdate"], row["createdate"]) if int(value or 0) > 0]
            kept["createdate"] = min(created) if created else 0
            # hidden when any of the account's rows is (an inactive 3 must not outweigh a chosen 1)
            kept["hideranking"] = max(_hideranking(kept["hideranking"]), _hideranking(row["hideranking"]),
                                      key=lambda value: (hides_rank(value), value))
        return players

    def _attach_events(self, players: dict[str, dict[str, Any]]) -> None:
        by_hl = {hl_id: player for player in players.values() for hl_id in player["hl_ids"]}

        def add(hl_id: Any, key: str, value: Any) -> None:
            player = by_hl.get(int(hl_id))
            if player is not None and _num(value):
                player["stats"][key] = player["stats"].get(key, 0.0) + _num(value)

        for row in self.source.player_names():
            player = by_hl.get(int(row["playerId"]))
            if player is not None and row["name"]:
                last = row["lastuse"] if isinstance(row.get("lastuse"), datetime) else None
                entry = player["names"].setdefault(_text(row["name"])[:128], {"count": 0, "last": None})
                entry["count"] += int(row.get("numuses") or 1)
                if last is not None and (entry["last"] is None or last > entry["last"]):
                    entry["last"] = last
        if not self.options.with_events:
            return
        for row in self.source.weapon_frags():
            weapon = _text(row["weapon"]).lower()
            add(row["playerId"], f"kills_{weapon}", row["kills"])
            add(row["playerId"], f"headshots_{weapon}", row["headshots"])
        for row in self.source.actions():
            add(row["playerId"], f"action_{_text(row['code']).lower()}", row["count"])
        for row in self.source.hitgroups():
            for column, key in HITGROUP_COLUMNS.items():
                add(row["playerId"], key, row[column])
        for row in self.source.connections():
            add(row["playerId"], "connections", row["count"])
        if self.options.with_ips:
            for row in self.source.player_ips():
                player = by_hl.get(int(row["playerId"]))
                if player is not None:
                    player["ips"][_text(row["ipAddress"]).split(":")[0][:45]] = row

    def _import_player(self, batch: FlushBatch, player: dict[str, Any]) -> None:
        player_type = self.defs.types["player"]
        steam = player["steam"]
        found = self.repository.find_entity(player_type, steam)
        existed = found is not None
        if existed and self.options.existing == "skip":
            self.report.players_skipped += 1
            return
        if self.options.dry_run:
            entity_id = found
        else:
            entity_id = found if existed else self.repository.get_or_create_entity(self.server_id, player_type, steam)
        if existed:
            self.report.players_updated += 1
        else:
            self.report.players_created += 1

        row = player["row"]
        last_seen = from_unix(row["last_event"]) or utcnow()
        first_joined = min(from_unix(row["createdate"]) or last_seen, last_seen)
        if not self.options.dry_run:
            self.repository.import_player_profile(
                entity_id, _text(row["lastName"] or steam)[:128], _text(row["lastAddress"] or "").split(":")[0][:45],
                first_joined, last_seen, hides_rank(row["hideranking"]))
        for name, entry in player["names"].items():
            self.report.names += 1
            if not self.options.dry_run:
                self.repository.import_player_change(entity_id, "name", name, entry["last"] or last_seen,
                                                     entry["last"] or last_seen, max(1, entry["count"]))
        for ip, entry in player["ips"].items():
            self.report.ips += 1
            if not self.options.dry_run:
                self.repository.import_player_change(entity_id, "ip", ip, entry["first_seen"] or last_seen,
                                                     entry["last_seen"] or last_seen, max(1, int(entry["count"] or 1)))

        stored = self._stored("player", steam, entity_id) if existed and self.options.existing == "add" else {}
        for column, key in PLAYER_COLUMNS.items():
            baseline = HLSTATS_SKILL_START if column == "skill" else 0.0
            self._put(batch, "player", steam, entity_id, existed, stored, key, _num(row[column]), baseline)
        for key, value in player["stats"].items():
            self._put(batch, "player", steam, entity_id, existed, stored, key, value)

        flag = _text(row["flag"] or "").strip().upper()
        country = self.defs.infos.get(("player", "country"))
        if country is not None and len(flag) == 2 and flag.isalpha() and "country" in self.defs.types:
            if ("player", steam) in self.live:
                self.report.live.append(("info", "player", steam, "country", flag))
            elif not self.options.dry_run:
                self.repository.get_or_create_entity(self.server_id, self.defs.types["country"], flag)
                batch.info_values.append((entity_id, int(country["id"]), flag))

    def _import_players(self) -> None:
        players = self._players()
        self._attach_events(players)
        self.report.players_total = len(players)
        self.log(f"{len(players)} player(s) with a Steam id out of {self.report.players_read} read")
        batch = FlushBatch()
        for index, player in enumerate(players.values(), start=1):
            if self._cancelled():
                self.log("Cancelled")
                break
            self._import_player(batch, player)
            self.report.players_done = index
            if len(batch.stat_values) >= self.options.batch_size * 10 or index % self.options.batch_size == 0:
                self._flush(batch)
                batch = FlushBatch()
                self.log(f"{index} / {len(players)} players")
        self._flush(batch)

    # ---------------------------------------------------------------------------------------- the rest
    def _import_totals(self, code: str, rows: Iterable[tuple[str, dict[str, float], str | None]]) -> None:
        """(target name, {stat key: value}, display name) of a type the pack already has: weapons, maps, the server."""
        type_id = self.defs.types.get(code)
        if type_id is None:
            self.report.missing(code)
            return
        batch = FlushBatch()
        written = 0
        for target, values, display_name in rows:
            found = self.repository.find_entity(type_id, target)
            existed = found is not None
            entity_id = found
            if not existed and not self.options.dry_run:
                entity_id, _created = self.repository.create_entity_with_data(
                    self.server_id, type_id, target, {"display_name": display_name} if display_name else {})
            stored = self._stored(code, target, found) if existed else {}
            for key, value in values.items():
                self._put(batch, code, target, entity_id, existed, stored, key, value)
            written += 1
        self._flush(batch)
        self.report.entities[code] = written

    def run(self) -> ImportReport:
        self._import_players()
        if self._cancelled():
            return self.report
        self.log("Weapons, maps and the server")
        self._import_totals("weapon", ((_text(row["code"]).lower(),
                                        {"kills": _num(row["kills"]), "headshots": _num(row["headshots"])},
                                        _text(row.get("name") or "") or None)
                                       for row in self.source.weapons() if row["code"]))
        self._import_totals("map", ((_text(row["map"]), {"kills": _num(row["kills"]),
                                                        "headshots": _num(row["headshots"])}, None)
                                    for row in self.source.maps() if row["map"]))
        totals = self.source.server_totals()
        if totals:
            self._import_totals("server", [(self.server_short_name, totals, None)])
        self.log("Done")
        return self.report
