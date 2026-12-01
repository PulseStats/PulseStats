"""
Importing an HLstatsX:CE database into PulseStats (tools/import_hlstats.py).

HLstatsX:CE (https://github.com/NomisCZ/hlstatsx-community-edition) keeps one row per player and game
(`hlstats_Players`: kills, deaths, skill, connection time...), their Steam ids (`hlstats_PlayerUniqueIds`, the
"STEAM_0:" prefix stripped: `1:23456`), their names (`hlstats_PlayerNames`), a row per weapon, map and server
with totals, and a log of every frag, action and connection (`hlstats_Events_*`) that it prunes after
`DeleteDays` (28 by default).

This reads one HLstats game (`css`) and writes it into one PulseStats server whose pack is installed, through
the daemon's own Repository, stat by stat **by key**: a value is written only where the server has a stat of that
key, so the same import works for any pack, and whatever HLstats has that the pack does not is reported, not
invented. games/css_default.json has the keys of HLstats' CS:S: kills, deaths, skill, headshots, playtime,
kills_<weapon>, action_<code>, head_hits..., and the server's ct_wins, bombs_planted...

What comes from where:

* players (SteamID64 target names): the totals of `hlstats_Players`; profile (last name, IP, first and last
  seen, hidden rank); every name they used; their country (`flag`);
* per weapon, per action, per hit group and connections of a player: counted from the event log, so only as far
  back as HLstats still had it;
* weapons and maps: `hlstats_Weapons` / `hlstats_Maps_Counts` totals; the server: `hlstats_Servers` totals.

Not imported: HLstats clans (tag-based; a PulseStats clan is a Steam group), awards, daily history, bots and
players with no Steam id (LAN mode).

`existing` decides what happens to a player already in PulseStats: `skip` (default) leaves them alone, `add`
adds HLstats' counts to theirs (a stat that starts above 0, the skill, adds what HLstats gained over its own start
of 1000), `replace` overwrites with HLstats' values. Weapons, maps and the server always exist (the pack makes
them): with `skip` they only get the stats they have no value of yet.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pulsestats.Constants import ValueType
from pulsestats.core.Batch import FlushBatch
from pulsestats.utils.common import utcnow

STEAM64_BASE = 76561197960265728
EXISTING_MODES = ("skip", "add", "replace")
HLSTATS_SKILL_START = 1000                     # hlstats_Players.skill's default

# hlstats_Players column -> PulseStats player stat key (the ones that differ are renamed; connection_time is seconds)
PLAYER_COLUMNS = {
    "kills": "kills", "deaths": "deaths", "suicides": "suicides", "headshots": "headshots",
    "teamkills": "teamkills", "skill": "skill", "shots": "shots", "hits": "hits", "connection_time": "playtime",
}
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
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def steam64(unique_id: Any) -> str | None:
    """
    An HLstats uniqueId as a SteamID64, or None for a bot or an id that is no Steam account (LAN mode's IPs).

    Since HLstatsX:CE 1.5.1 it is the SteamID with "STEAM_0:" cut off (`1:23456`); older or hand-made rows may
    still carry it, or be a Steam3 `[U:1:N]` or already a SteamID64.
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


# ================================================================================================ the source
class HLstatsSource:
    """
    Reads one game of an HLstats database. `db` has fetch_all(query, params) (core.DatabaseHandler); `prefix`
    is the tables' prefix (`hlstats`), `server_ids` narrows the event log and the server totals to some of
    the game's servers (all of them by default). Every method answers plain rows; nothing is written.
    """

    def __init__(self, db: Any, game: str, prefix: str = "hlstats", server_ids: Sequence[int] | None = None):
        if not _IDENTIFIER.match(prefix):
            raise ValueError(f"Invalid table prefix: {prefix!r}")
        self.db = db
        self.game = game
        self.prefix = prefix
        self._server_ids = list(server_ids) if server_ids else None

    def _t(self, name: str) -> str:
        return f"`{self.prefix}_{name}`"

    def server_ids(self) -> list[int]:
        if self._server_ids is None:
            rows = self.db.fetch_all(f"SELECT serverId FROM {self._t('Servers')} WHERE game = %s", (self.game,))
            self._server_ids = [int(row["serverId"]) for row in rows]
        return self._server_ids

    def _in_servers(self, column: str = "serverId") -> tuple[str, list[int]]:
        ids = self.server_ids()
        if not ids:
            return "1 = 0", []
        return f"{column} IN ({', '.join(['%s'] * len(ids))})", ids

    def players(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            f"SELECT playerId, lastName, lastAddress, flag, kills, deaths, suicides, skill, shots, hits, teamkills, "
            f"headshots, connection_time, hideranking, last_event, createdate FROM {self._t('Players')} "
            f"WHERE game = %s", (self.game,))

    def unique_ids(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            f"SELECT playerId, uniqueId FROM {self._t('PlayerUniqueIds')} WHERE game = %s", (self.game,))

    def player_names(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            f"SELECT n.playerId, n.name, n.lastuse, n.numuses FROM {self._t('PlayerNames')} n "
            f"JOIN {self._t('Players')} p ON p.playerId = n.playerId WHERE p.game = %s", (self.game,))

    def weapon_frags(self) -> list[dict[str, Any]]:
        """[{playerId, weapon, kills, headshots}]: each player's kills with each weapon, from the frag log."""
        where, params = self._in_servers()
        return self.db.fetch_all(
            f"SELECT killerId AS playerId, weapon, COUNT(*) AS kills, SUM(headshot) AS headshots "
            f"FROM {self._t('Events_Frags')} WHERE {where} AND killerId <> victimId GROUP BY killerId, weapon",
            params)

    def actions(self) -> list[dict[str, Any]]:
        """[{playerId, code, count}]: how often each player did each action (bomb plants, kill streaks...)."""
        where, params = self._in_servers("e.serverId")
        rows = []
        for table in ("Events_PlayerActions", "Events_PlayerPlayerActions"):
            rows += self.db.fetch_all(
                f"SELECT e.playerId, a.code, COUNT(*) AS count FROM {self._t(table)} e "
                f"JOIN {self._t('Actions')} a ON a.id = e.actionId WHERE {where} GROUP BY e.playerId, a.code",
                params)
        return rows

    def hitgroups(self) -> list[dict[str, Any]]:
        where, params = self._in_servers()
        columns = ", ".join(f"SUM({column}) AS {column}" for column in HITGROUP_COLUMNS)
        return self.db.fetch_all(
            f"SELECT playerId, {columns} FROM {self._t('Events_Statsme2')} WHERE {where} GROUP BY playerId", params)

    def connections(self) -> list[dict[str, Any]]:
        where, params = self._in_servers()
        return self.db.fetch_all(
            f"SELECT playerId, COUNT(*) AS count FROM {self._t('Events_Connects')} WHERE {where} GROUP BY playerId",
            params)

    def player_ips(self) -> list[dict[str, Any]]:
        where, params = self._in_servers()
        return self.db.fetch_all(
            f"SELECT playerId, ipAddress, MIN(eventTime) AS first_seen, MAX(eventTime) AS last_seen, "
            f"COUNT(*) AS count FROM {self._t('Events_Connects')} WHERE {where} AND ipAddress <> '' "
            f"GROUP BY playerId, ipAddress", params)

    def weapons(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            f"SELECT code, name, kills, headshots FROM {self._t('Weapons')} WHERE game = %s", (self.game,))

    def maps(self) -> list[dict[str, Any]]:
        return self.db.fetch_all(
            f"SELECT map, kills, headshots FROM {self._t('Maps_Counts')} WHERE game = %s", (self.game,))

    def servers(self) -> list[dict[str, Any]]:
        where, params = self._in_servers()
        columns = ", ".join(SERVER_COLUMNS)
        return self.db.fetch_all(f"SELECT serverId, name, {columns} FROM {self._t('Servers')} WHERE {where}", params)


# ================================================================================================ the import
@dataclass
class ImportOptions:
    existing: str = "skip"               # skip | add | replace
    with_ips: bool = False               # the IPs of the connection log, as the players' IP history
    with_events: bool = True             # per weapon / action / hit group / connection counts from the event log
    dry_run: bool = False
    batch_size: int = 500


@dataclass
class ImportReport:
    players_read: int = 0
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

    def missing(self, key: str, count: int = 1) -> None:
        self.unmapped[key] = self.unmapped.get(key, 0) + count

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "mapped": sorted(self.mapped),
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


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


class HLstatsImporter:
    """One import of an HLstats game into one PulseStats server: `run()` returns what it did."""

    def __init__(self, repository: Any, server_id: int, server_short_name: str, source: HLstatsSource,
                 options: ImportOptions | None = None, log: Callable[[str], None] | None = None):
        self.repository = repository
        self.server_id = server_id
        self.server_short_name = server_short_name
        self.source = source
        self.options = options or ImportOptions()
        if self.options.existing not in EXISTING_MODES:
            raise ValueError(f"existing must be one of {', '.join(EXISTING_MODES)}")
        self.log = log or (lambda message: None)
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
        value_type = definition["type"]
        return float(hl_value) if value_type is ValueType.FLOAT else int(round(hl_value))

    def _stored(self, entity_id: int | None) -> dict[int, Any]:
        if entity_id is None:
            return {}
        values = {}
        for row in self.repository.load_stat_values(entity_id):
            values[int(row["stat_id"])] = next((row.get(column) for column in ("value_int", "value_real")
                                                if row.get(column) is not None), None)
        return values

    def _put(self, batch: FlushBatch, code: str, entity_id: int | None, existed: bool, stored: dict[int, Any],
             key: str, hl_value: float, baseline: float = 0.0) -> None:
        definition = self.defs.stat(code, key)
        if definition is None:
            self.report.missing(f"{code}.{key}")
            return
        value = self._value(definition, stored.get(definition["id"]), hl_value, baseline, existed)
        if value is None:
            return
        self.report.mapped.add(f"{code}.{key}")
        self.report.stats_written += 1
        if entity_id is not None:
            batch.stat_values.append((entity_id, definition["id"], definition["type"], value, utcnow()))

    def _flush(self, batch: FlushBatch) -> None:
        if not self.options.dry_run and not batch.is_empty:
            self.repository.write_batch(batch)

    # ---------------------------------------------------------------------------------------- players
    def _players(self) -> dict[str, dict[str, Any]]:
        """steam64 -> the player HLstats has, several HLstats rows of one account added together."""
        ids_of: dict[int, str] = {}
        for row in self.source.unique_ids():
            steam = steam64(row["uniqueId"])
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
                player = players[steam]
            else:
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
                kept["hideranking"] = max(int(kept["hideranking"] or 0), int(row["hideranking"] or 0))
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
                entry = player["names"].setdefault(str(row["name"])[:128], {"count": 0, "last": None})
                entry["count"] += int(row["numuses"] or 1)
                if row["lastuse"] and (entry["last"] is None or row["lastuse"] > entry["last"]):
                    entry["last"] = row["lastuse"]
        if not self.options.with_events:
            return
        for row in self.source.weapon_frags():
            weapon = str(row["weapon"]).lower()
            add(row["playerId"], f"kills_{weapon}", row["kills"])
            add(row["playerId"], f"headshots_{weapon}", row["headshots"])
        for row in self.source.actions():
            add(row["playerId"], f"action_{str(row['code']).lower()}", row["count"])
        for row in self.source.hitgroups():
            for column, key in HITGROUP_COLUMNS.items():
                add(row["playerId"], key, row[column])
        for row in self.source.connections():
            add(row["playerId"], "connections", row["count"])
        if self.options.with_ips:
            for row in self.source.player_ips():
                player = by_hl.get(int(row["playerId"]))
                if player is not None:
                    player["ips"][str(row["ipAddress"])[:45]] = row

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
        first_joined = from_unix(row["createdate"]) or last_seen
        if not self.options.dry_run:
            self.repository.import_player_profile(
                entity_id, str(row["lastName"] or steam)[:128], str(row["lastAddress"] or "").split(":")[0][:45],
                first_joined, last_seen, bool(int(row["hideranking"] or 0)))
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

        stored = self._stored(entity_id) if existed and self.options.existing == "add" else {}
        for column, key in PLAYER_COLUMNS.items():
            baseline = HLSTATS_SKILL_START if column == "skill" else 0.0
            self._put(batch, "player", entity_id, existed, stored, key, _num(row[column]), baseline)
        for key, value in player["stats"].items():
            self._put(batch, "player", entity_id, existed, stored, key, value)

        flag = str(row["flag"] or "").strip().upper()
        country = self.defs.infos.get(("player", "country"))
        if country is not None and len(flag) == 2 and flag.isalpha() and "country" in self.defs.types:
            if not self.options.dry_run:
                self.repository.get_or_create_entity(self.server_id, self.defs.types["country"], flag)
                batch.info_values.append((entity_id, int(country["id"]), flag))

    def _import_players(self) -> None:
        players = self._players()
        self._attach_events(players)
        self.log(f"{len(players)} player(s) with a Steam id out of {self.report.players_read}")
        batch = FlushBatch()
        for index, player in enumerate(players.values(), start=1):
            self._import_player(batch, player)
            if len(batch.stat_values) >= self.options.batch_size * 10 or index % self.options.batch_size == 0:
                self._flush(batch)
                batch = FlushBatch()
                self.log(f"  {index}/{len(players)} players")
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
            stored = self._stored(found) if existed else {}
            for key, value in values.items():
                self._put(batch, code, entity_id, existed, stored, key, value)
            written += 1
        self._flush(batch)
        self.report.entities[code] = written

    def run(self) -> ImportReport:
        self._import_players()
        self._import_totals("weapon", ((str(row["code"]).lower(),
                                        {"kills": _num(row["kills"]), "headshots": _num(row["headshots"])},
                                        row.get("name") or None)
                                       for row in self.source.weapons() if row["code"]))
        self._import_totals("map", ((str(row["map"]), {"kills": _num(row["kills"]),
                                                      "headshots": _num(row["headshots"])}, None)
                                    for row in self.source.maps() if row["map"]))
        totals: dict[str, float] = {}
        for row in self.source.servers():
            for column in SERVER_COLUMNS:
                totals[column] = totals.get(column, 0.0) + _num(row[column])
        if totals:
            self._import_totals("server", [(self.server_short_name, totals, None)])
        return self.report
