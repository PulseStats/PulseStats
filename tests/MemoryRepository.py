"""
tests/MemoryRepository.py

An in-memory stand-in for core/Repository.py (same method names, same return shapes) so the whole
daemon can be tested - including the real TCP server - without a MySQL server.

It is deliberately tiny and dumb. It does NOT validate SQL (that part, Repository.py + schema.sql,
can only be tested against a real MySQL/MariaDB).
"""
from __future__ import annotations

import json
import math
import threading
from datetime import timedelta
from typing import Any

from pulsestats.Constants import ValueType
from pulsestats.core.Batch import FlushBatch
from pulsestats.utils.common import hash_token, is_bot_id, utcnow


class MemoryRepository:
    def __init__(self, token: str = "secret-token", game_short_name: str = "css"):
        self._lock = threading.RLock()     # worker threads call these methods concurrently
        self._next: dict[str, int] = {}

        self.games = [{"id": 1, "name": "Counter-Strike: Source", "short_name": game_short_name, "hidden": 0,
                       "image": None, "thumbnail": None}]
        self.servers = [{
            "id": 1, "game_id": 1, "token_hash": hash_token(token), "name": "Test server", "short_name": "test1",
            "ip": "127.0.0.1", "port": 27015, "hidden": 0, "disabled": 0, "last_event_seq": 0,
            "main_player_stat": None, "image": None, "thumbnail": None,
        }]
        self.server_runtime: dict[int, dict[str, Any]] = {}
        self.server_config: dict[int, dict[str, Any]] = {}
        self.game_config_defaults: dict[int, dict[str, Any]] = {}
        self.game_config_descriptions: dict[int, dict[str, str]] = {}
        self.server_config_descriptions: dict[int, dict[str, str]] = {}
        self.server_config_formulas: dict[int, dict[str, dict]] = {}
        self.game_config_formulas: dict[int, dict[str, dict]] = {}

        self.entity_types: dict[tuple[int, str], dict] = {}
        self.stat_defs: dict[tuple[int, str], dict] = {}
        self.info_defs: dict[tuple[int, str], dict] = {}
        self.event_types: dict[tuple[int, str], dict] = {}
        self.event_roles: dict[int, list[tuple[str, int]]] = {}
        self.entities: dict[tuple[int, str], int] = {}
        self.entity_data: dict[int, dict] = {}                                     # entity id -> its `data` column
        self.entity_created_at: dict[int, Any] = {}
        self.entity_updated_at: dict[int, Any] = {}
        self.schedules: dict[int, dict] = {}
        self.config_groups: dict[int, dict] = {}                                   # pulsestats_config_groups
        self.countdowns: dict[int, dict] = {}
        self.webhooks: dict[int, dict] = {}                                         # pulsestats_webhooks
        self.stat_pauses: dict[int, dict] = {}                                      # pulsestats_stat_pauses
        self.stat_values: dict[tuple[int, int], dict] = {}
        self.info_values: dict[tuple[int, int], Any] = {}
        self.players: dict[int, dict] = {}
        self.changes: dict[tuple[int, str, str], int] = {}
        self.events: list[dict] = []
        self.stat_changes: list[dict] = []          # pulsestats_stat_changes (#363)
        self.participants: list[tuple[int, str, int]] = []
        self.batches_written = 0
        # ---- settings, sessions, periods, awards
        self.settings: dict[str, Any] = {}
        self.sessions: dict[int, dict] = {}
        self.period_types: list[dict] = []
        self.award_defs: list[dict] = []
        self.periods: dict[int, dict] = {}
        self.period_stats: dict[tuple[int, int, int], float] = {}                  # (period, entity, stat) -> counter
        self.period_values: dict[tuple[int, int, int], tuple] = {}                 # (period, entity, stat) -> (before, after)
        self.period_infos: dict[tuple[int, int, int], tuple] = {}                  # (period, entity, info) -> (before, after)
        self.period_players: set[tuple[int, int]] = set()                          # (period, player)
        self.period_active: dict[tuple[int, int], int] = {}                        # (period, player) -> active_seconds
        self.awards: list[tuple] = []
        self.breakdown_stat_rows: dict[tuple[int, int, int], float] = {}           # (scope, player, stat) -> total
        self.breakdown_player_rows: dict[tuple[int, int], dict] = {}                 # (scope, player) -> periods, seconds, last_at

    def _id(self, table: str) -> int:
        self._next[table] = self._next.get(table, 0) + 1
        return self._next[table]

    def _type_code(self, type_id: int) -> str:
        return next(code for (_, code), row in self.entity_types.items() if row["id"] == type_id)

    # ---- games / servers ------------------------------------------------------------------
    def load_games(self):
        return [dict(g) for g in self.games]

    def load_servers(self):
        return [dict(s) for s in self.servers]

    def load_server_config(self, server_id):
        with self._lock:
            return dict(self.server_config.get(server_id, {}))

    def load_server_config_descriptions(self, server_id):
        with self._lock:
            return dict(self.server_config_descriptions.get(server_id, {}))

    def load_server_config_formulas(self, server_id):
        return dict(self.server_config_formulas.get(server_id, {}))

    def load_game_config_formulas(self, game_id):
        return dict(self.game_config_formulas.get(game_id, {}))

    def load_game_config_defaults(self, game_id):
        with self._lock:
            return dict(self.game_config_defaults.get(game_id, {}))

    def load_game_config_descriptions(self, game_id):
        with self._lock:
            return dict(self.game_config_descriptions.get(game_id, {}))

    def update_server_runtime(self, server_id, **fields):
        with self._lock:
            self.server_runtime.setdefault(server_id, {}).update(fields)

    def reset_servers_online(self):
        with self._lock:
            for runtime in self.server_runtime.values():
                runtime["is_online"] = 0
                runtime["current_players_count"] = 0

    # ---- definitions -----------------------------------------------------------------------
    def load_entity_types(self, server_id):
        with self._lock:
            return [dict(r) for (g, _), r in self.entity_types.items() if g == server_id]

    def upsert_entity_type(self, server_id, code, display_name, data):
        with self._lock:
            row = self.entity_types.get((server_id, code))
            if row is None:
                row = {"id": self._id("entity_types"), "code": code}
                self.entity_types[(server_id, code)] = row
            row.update(display_name=display_name, data=dict(data))
            return row["id"]

    def load_stat_definitions(self, server_id):
        with self._lock:
            # the key is (entity_type_id, stat_key): filter on the row's server, like the SQL does
            return [dict(r, entity_type_code=self._type_code(r["entity_type_id"]))
                    for r in self.stat_defs.values() if r["server_id"] == server_id]

    def upsert_stat_definition(self, server_id, entity_type_id, stat_key, display_name, description, value_config,
                               is_main, is_leaderboard, is_hidden):
        with self._lock:
            row = self.stat_defs.get((entity_type_id, stat_key))
            if row is None:
                row = {"id": self._id("stat_defs"), "stat_key": stat_key, "entity_type_id": entity_type_id}
                self.stat_defs[(entity_type_id, stat_key)] = row
            row.update(display_name=display_name, description=description, value_config=dict(value_config),
                       is_main=is_main, is_leaderboard=is_leaderboard, is_hidden=is_hidden, server_id=server_id)
            return row["id"]

    def load_info_definitions(self, server_id):
        with self._lock:
            return [dict(r, entity_type_code=self._type_code(r["entity_type_id"]))
                    for (g, _), r in self.info_defs.items() if r["server_id"] == server_id]

    def upsert_info_definition(self, server_id, entity_type_id, info_key, display_name, description, value_type,
                               default_value, is_hidden, value_config=None):
        with self._lock:
            row = self.info_defs.get((entity_type_id, info_key))
            if row is None:
                row = {"id": self._id("info_defs"), "info_key": info_key, "entity_type_id": entity_type_id}
                self.info_defs[(entity_type_id, info_key)] = row
            row.update(display_name=display_name, description=description, value_type=value_type,
                       default_value=default_value, value_config=dict(value_config or {"type": value_type, "initial": default_value}),
                       is_hidden=is_hidden, server_id=server_id)
            return row["id"]

    def load_event_types(self, server_id):
        with self._lock:
            rows = []
            for (g, _), r in self.event_types.items():
                if g == server_id:
                    type_id = r["event_entity_type_id"]
                    rows.append(dict({"dont_save": False, "ignore_min_players": False, "listeners": []}, **r,
                                     event_entity_type_code=self._type_code(type_id) if type_id else None))
            return rows

    def load_event_roles(self, server_id):
        with self._lock:
            by_id = {r["id"]: r for (g, _), r in self.event_types.items() if g == server_id}
            return [
                {"event_type_id": eid, "role_key": key, "role_entity_type_code": self._type_code(tid)}
                for eid, roles in self.event_roles.items() if eid in by_id for key, tid in roles
            ]

    def upsert_event_type(self, server_id, event_name, event_displayname, event_entity_type_id, event_data,
                          event_override_name, description, is_active, dont_save=False, ignore_min_players=False,
                          listeners=None):
        with self._lock:
            row = self.event_types.get((server_id, event_name))
            if row is None:
                row = {"id": self._id("event_types"), "event_name": event_name}
                self.event_types[(server_id, event_name)] = row
            row.update(event_displayname=event_displayname, event_entity_type_id=event_entity_type_id,
                       event_data=dict(event_data), event_override_name=event_override_name,
                       description=description, is_active=is_active, dont_save=dont_save,
                       ignore_min_players=ignore_min_players, listeners=list(listeners or []))
            return row["id"]

    def replace_event_roles(self, event_type_id, roles):
        with self._lock:
            self.event_roles[event_type_id] = list(roles)

    # ---- entities ------------------------------------------------------------------------------
    def get_or_create_entity(self, server_id, type_id, target_name):
        with self._lock:
            key = (type_id, target_name)
            if key not in self.entities:
                eid = self._id("entities")
                self.entities[key] = eid
                self.entity_created_at[eid] = utcnow()
            return self.entities[key]

    def create_entity_with_data(self, server_id, type_id, target_name, data):
        with self._lock:
            key = (type_id, target_name)
            if key in self.entities:
                return self.entities[key], False
            eid = self._id("entities")
            self.entities[key] = eid
            self.entity_created_at[eid] = utcnow()
            self.entity_data[eid] = dict(data or {})
            return eid, True

    def set_entity_data(self, entity_id, data):
        with self._lock:
            self.entity_data[int(entity_id)] = dict(data or {})

    def find_entity(self, type_id, target_name):
        with self._lock:
            return self.entities.get((type_id, target_name))

    def load_entity_data(self, entity_id):
        with self._lock:
            return dict(self.entity_data.get(entity_id) or {})

    def load_stat_values(self, entity_id):
        with self._lock:
            return [dict(v, stat_id=sid) for (eid, sid), v in self.stat_values.items() if eid == entity_id]

    def load_stat_values_for(self, entity_ids):
        wanted = {int(one) for one in entity_ids}
        with self._lock:
            found = {}
            for (eid, sid), v in self.stat_values.items():
                if eid in wanted:
                    found.setdefault(eid, []).append(dict(v, stat_id=sid))
            return found

    def load_info_values(self, entity_id):
        with self._lock:
            return [{"info_id": iid, "info_value": v} for (eid, iid), v in self.info_values.items() if eid == entity_id]

    def load_ladder_players(self, type_id, info_id, stat_ids):
        with self._lock:
            players = [{"id": eid, "target_name": name, "info_value": self.info_values.get((eid, info_id))}
                       for (tid, name), eid in self.entities.items() if tid == type_id]
            values = {}
            for (eid, sid), row in self.stat_values.items():
                value = row.get("value_int") if row.get("value_int") is not None else row.get("value_real")
                if sid in stat_ids and value is not None:
                    values.setdefault(eid, {})[sid] = value
            return players, values

    def set_info_values(self, info_id, values):
        with self._lock:
            for entity_id, value in values:
                self.info_values[(entity_id, info_id)] = value

    def load_entities(self, server_id, except_type_ids):
        with self._lock:
            types = {row["id"] for (sid, _), row in self.entity_types.items() if sid == server_id} - set(except_type_ids)
            return [{"id": eid, "type_id": tid, "target_name": name, "data": dict(self.entity_data.get(eid) or {})}
                    for (tid, name), eid in self.entities.items() if tid in types]

    def load_server_stat_values(self, server_id, except_type_ids):
        with self._lock:
            ids = {row["id"] for row in self.load_entities(server_id, except_type_ids)}
            return [dict(v, entity_id=eid, stat_id=sid) for (eid, sid), v in self.stat_values.items() if eid in ids]

    def load_server_info_values(self, server_id, except_type_ids):
        with self._lock:
            ids = {row["id"] for row in self.load_entities(server_id, except_type_ids)}
            return [{"entity_id": eid, "info_id": iid, "info_value": v} for (eid, iid), v in self.info_values.items() if eid in ids]

    def load_player_profile(self, entity_id):
        with self._lock:
            row = self.players.get(entity_id)
            return dict(row) if row else None

    def hidden_players(self, entity_ids):
        with self._lock:
            return {entity_id for entity_id in entity_ids if (row := self.players.get(entity_id))
                    and (row.get("hide_rank") or row.get("hide_profile"))}

    def upsert_player_profile(self, entity_id, name, ip):
        with self._lock:
            now = utcnow()
            row = self.players.setdefault(entity_id, {"first_joined": now})
            row.setdefault("hide_rank", False)
            row.setdefault("hide_profile", False)
            row.update(current_name=name, current_ip=ip, last_seen=now)

    def import_player_profile(self, entity_id, name, ip, first_joined, last_seen, hide_rank):
        with self._lock:
            row = self.players.get(entity_id)
            if row is None:
                self.players[entity_id] = {"current_name": name, "current_ip": ip, "first_joined": first_joined,
                                           "last_seen": last_seen, "hide_rank": bool(hide_rank), "hide_profile": False}
                return
            if last_seen > row["last_seen"]:
                row.update(current_name=name, current_ip=ip, last_seen=last_seen)
            row["first_joined"] = min(row["first_joined"], first_joined)
            row["hide_rank"] = bool(row.get("hide_rank")) or bool(hide_rank)

    def import_player_change(self, entity_id, key, value, first_seen, last_seen, times_used):
        with self._lock:
            if entity_id not in self.players:
                raise RuntimeError("foreign key violation: player profile does not exist yet")
            k = (entity_id, key, value)
            self.changes[k] = self.changes.get(k, 0) + int(times_used)

    def update_player_privacy(self, entity_id, hide_rank, hide_profile):
        with self._lock:
            self.players[entity_id].update(hide_rank=bool(hide_rank), hide_profile=bool(hide_profile))

    def touch_player(self, entity_id):
        with self._lock:
            if entity_id in self.players:
                self.players[entity_id]["last_seen"] = utcnow()

    def record_player_change(self, entity_id, key, value):
        with self._lock:
            if entity_id not in self.players:   # same as the FK pulsestats_player_changes -> pulsestats_players
                raise RuntimeError("foreign key violation: player profile does not exist yet")
            k = (entity_id, key, value)
            self.changes[k] = self.changes.get(k, 0) + 1

    def _ruled_out(self, eid, rules):
        """Like RankingRules.clause(): a player the server's ranking leaves out (a bot, one away too long)."""
        if rules is None or not rules.active:
            return False
        target = next((name for (_type, name), entity in self.entities.items() if entity == eid), None)
        return not rules.keeps(target, (self.players.get(eid) or {}).get("last_seen"))

    def stat_rank(self, stat_id, value_type, value, entity_id=None, exclude_hidden_players=True, rules=None):
        with self._lock:
            if value is None:
                return 0
            column = value_type.column
            above = 0
            for (eid, sid), row in self.stat_values.items():
                if sid != stat_id or row.get(column) is None or self._ruled_out(eid, rules):
                    continue
                if exclude_hidden_players:
                    player = self.players.get(eid) or {}
                    if player.get("hide_rank", False) or player.get("hide_profile", False):
                        continue
                if row[column] > value or (entity_id is not None and row[column] == value and eid < entity_id):
                    above += 1
            return above + 1

    def stat_ranked_count(self, stat_id, value_type, exclude_hidden_players=True, rules=None):
        with self._lock:
            total = 0
            for (eid, sid), row in self.stat_values.items():
                if sid != stat_id or row.get(value_type.column) is None or self._ruled_out(eid, rules):
                    continue
                if exclude_hidden_players:
                    player = self.players.get(eid) or {}
                    if player.get("hide_rank", False) or player.get("hide_profile", False):
                        continue
                total += 1
            return total

    def entity_awards(self, entity_id, limit=10):
        with self._lock:
            names = {eid: target for (_, target), eid in self.entities.items()}
            rows = []
            for period_id, award_key, eid, rank, value in self.awards:
                if eid != int(entity_id):
                    continue
                period = self.periods.get(period_id) or {}
                rows.append({
                    "award_key": award_key, "rank_position": rank, "value": value, "period_id": period_id,
                    "period_kind": period.get("kind"), "started_at": period.get("started_at"),
                    "ended_at": period.get("ended_at"),
                    "scope_target": names.get(period.get("scope_entity_id")),
                })
            # newest first, the open period before every closed one, then by rank - as the SQL orders it
            rows.sort(key=lambda row: (row["ended_at"] is not None,
                                       -(row["ended_at"].timestamp() if row["ended_at"] else 0),
                                       -row["period_id"], row["rank_position"]))
            return rows[:int(limit)]

    def count_entity_awards(self, entity_id, rank=None):
        with self._lock:
            return sum(1 for (_p, _k, eid, r, _v) in self.awards
                       if eid == int(entity_id) and (rank is None or int(r) == int(rank)))

    def player_playtime_seconds(self, player_id):
        with self._lock:
            totals = {}
            for s in self.sessions.values():
                if s["player_id"] != int(player_id) or not s.get("session_seconds"):
                    continue
                for key, value in s["session_seconds"].items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        totals[key] = totals.get(key, 0) + int(value)
            return totals

    def head_to_head(self, server_id, player_ids, event_type_ids, attacker_role, victim_role, scan_max=20_000):
        with self._lock:
            ids = [int(one) for one in player_ids]
            types = {int(one) for one in event_type_ids}
            if len(ids) < 2 or not types:
                return [], False
            events = {e["id"]: e for e in self.events}
            roles = {}
            for event_id, role, entity_id in self.participants:
                roles.setdefault(event_id, {})[role] = entity_id
            counts, capped = {}, False
            for index, player_id in enumerate(ids[:-1]):
                others = set(ids[index + 1:])
                mine = sorted({eid for eid, _role, entity in self.participants if entity == player_id}, reverse=True)
                capped = capped or len(mine) > scan_max
                for event_id in mine[:scan_max]:
                    event = events.get(event_id)
                    if event is None or event["server_id"] != server_id or event["event_type_id"] not in types:
                        continue
                    attacker, victim = roles[event_id].get(attacker_role), roles[event_id].get(victim_role)
                    if (attacker == player_id and victim in others) or (victim == player_id and attacker in others):
                        key = (event["event_type_id"], attacker, victim)
                        counts[key] = counts.get(key, 0) + 1
            return [{"event_type_id": t, "attacker_id": a, "victim_id": v, "times": n}
                    for (t, a, v), n in counts.items()], capped

    def get_leaderboard(self, stat_id, value_type, limit, offset=0, exclude_hidden_players=False,
                        info_filter=None, stat_filter=None, rules=None):
        def held(eid):
            if info_filter is not None and self.info_values.get((eid, int(info_filter[0]))) != info_filter[1]:
                return False
            if stat_filter is not None:
                sid, column, op, wanted = stat_filter
                value = (self.stat_values.get((eid, int(sid))) or {}).get(column)
                if value is None:
                    return False
                return {"==": value == wanted, "!=": value != wanted, ">": value > wanted, ">=": value >= wanted,
                        "<": value < wanted, "<=": value <= wanted}[op]
            return True

        with self._lock:
            names = {eid: target for (_, target), eid in self.entities.items()}
            rows = [
                {"target_name": names[eid], "name": (self.players.get(eid) or {}).get("current_name"), "value": v[value_type.column]}
                for (eid, sid), v in self.stat_values.items()
                if sid == stat_id and v.get(value_type.column) is not None
                and (not exclude_hidden_players or (
                    not (self.players.get(eid) or {}).get("hide_rank", False)
                    and not (self.players.get(eid) or {}).get("hide_profile", False)
                )) and held(eid) and not self._ruled_out(eid, rules)
            ]
            rows.sort(key=lambda r: r["value"], reverse=True)
            return rows[offset: offset + limit]

    def group_totals(self, info_id, stat_id, value_type, aggregate="sum", initial=None):
        with self._lock:
            groups: dict[str, dict] = {}
            for (entity_id, iid), value in self.info_values.items():
                if iid != int(info_id) or not isinstance(value, str) or not value:
                    continue
                row = groups.setdefault(value, {"target_name": value, "members": 0, "value": None})
                row["members"] += 1
                if stat_id is None:
                    continue
                stored = (self.stat_values.get((entity_id, int(stat_id))) or {}).get(value_type.column)
                if aggregate == "avg":
                    # like the SQL: every member counts, above its initial value - one with no row adds 0
                    row.setdefault("_values", []).append(stored - (initial or 0) if stored is not None else 0)
                    continue
                if stored is not None:
                    row["value"] = stored if row["value"] is None else (
                        max(row["value"], stored) if aggregate == "max" else row["value"] + stored)
            rows = list(groups.values())
            for row in rows:
                values = row.pop("_values", None)
                if values:
                    row["value"] = sum(values) / len(values)
            rows.sort(key=lambda r: (r["value"] is None, -(r["value"] or 0), -r["members"]))
            return rows

    def info_holder_ids(self, info_id, value):
        with self._lock:
            return sorted(entity_id for (entity_id, held_info), held in self.info_values.items()
                          if held_info == int(info_id) and isinstance(held, str) and held == str(value))

    def holders_stat_totals(self, info_id, stat_ids,
                            values=None):
        """Like the SQL GROUP BY: per value of the info and per stat, the holders' rows counted, summed, maxed."""
        wanted = None if values is None else {str(value) for value in values}
        ids = {int(one) for one in stat_ids}
        totals: dict[str, dict[int, dict]] = {}
        for (entity_id, held_info), holder in self.info_values.items():
            if held_info != int(info_id) or not isinstance(holder, str) or not holder:
                continue
            if wanted is not None and holder not in wanted:
                continue
            for (eid, stat_id), row in self.stat_values.items():
                if eid != entity_id or stat_id not in ids:
                    continue
                entry = totals.setdefault(holder, {}).setdefault(stat_id, {
                    "valued": 0, "sum_int": None, "sum_real": None, "max_int": None, "max_real": None})
                entry["valued"] += 1
                for column in ("int", "real"):
                    value = row.get(f"value_{column}")
                    if value is None:
                        continue
                    entry[f"sum_{column}"] = (entry[f"sum_{column}"] or 0) + value
                    current = entry[f"max_{column}"]
                    entry[f"max_{column}"] = value if current is None else max(current, value)
        return totals

    # ---- flush ------------------------------------------------------------------------------------
    def write_batch(self, batch: FlushBatch):
        with self._lock:
            self.batches_written += 1
            touched_now = utcnow()
            for entity_id, stat_id, vtype, value, modified_at in batch.stat_values:
                row = self.stat_values.setdefault((entity_id, stat_id), {})
                row[vtype.column] = int(value) if vtype is ValueType.BOOL else value
                row["updated_at"] = modified_at
                self.entity_updated_at[entity_id] = touched_now
            for entity_id, info_id, value in batch.info_values:
                self.info_values[(entity_id, info_id)] = value
                self.entity_updated_at[entity_id] = touched_now
            for event in batch.events:
                if event.seq is not None and any(
                    e["server_id"] == event.server_id and e["server_seq"] == event.seq for e in self.events
                ):
                    continue   # INSERT IGNORE
                event_id = len(self.events) + 1
                self.events.append({"id": event_id, "server_id": event.server_id, "event_type_id": event.event_type_id,
                                    "server_seq": event.seq, "event_data": event.data, "occurred_at": event.occurred_at,
                                    "received_at": event.received_at})
                for role, entity_id in event.participants.items():
                    self.participants.append((event_id, role, entity_id))
            self._write_period_rows(batch.period_stats, batch.period_infos, batch.period_players)
            for period_id, data in batch.period_data:
                if self.periods[period_id]["ended_at"] is None:
                    self.periods[period_id]["data"] = json.loads(json.dumps(data)) or None
            for row in batch.stat_changes:
                self.stat_changes.append({"id": len(self.stat_changes) + 1, "server_id": row.server_id,
                                          "entity_id": row.entity_id, "stat_id": row.stat_id, "reason": row.reason,
                                          "delta": row.delta, "value": row.value, "changed_at": row.changed_at,
                                          "period_id": row.period_id})
            for scope, player, stat, delta in batch.breakdown_stats:
                self.breakdown_stat_rows[(scope, player, stat)] = self.breakdown_stat_rows.get((scope, player, stat), 0.0) + delta
            for scope, player, at in batch.breakdown_players:
                row = self.breakdown_player_rows.setdefault((scope, player), {"periods": 0, "seconds": 0, "last_at": None})
                row["last_at"] = at if row["last_at"] is None else max(row["last_at"], at)
            for server_id, seq in batch.server_seqs.items():
                for server in self.servers:
                    if server["id"] == server_id:
                        server["last_event_seq"] = max(server["last_event_seq"], seq)

    def stored_seq(self, server_id):
        with self._lock:
            return next((server["last_event_seq"] for server in self.servers if server["id"] == server_id), 0)

    def cleanup_stat_changes(self, older_than_days, batch_size=5000):
        with self._lock:
            cutoff = utcnow() - timedelta(days=older_than_days)
            before = len(self.stat_changes)
            self.stat_changes = [row for row in self.stat_changes if row["changed_at"] >= cutoff]
            return before - len(self.stat_changes)

    def cleanup_events(self, older_than_days, batch_size=5000):
        with self._lock:
            cutoff = utcnow() - timedelta(days=older_than_days)
            before = len(self.events)
            self.events = [e for e in self.events if e["occurred_at"] >= cutoff]
            return before - len(self.events)

    def cleanup_period_details(self, older_than_days, batch_size=5000):
        if older_than_days <= 0:
            return 0
        with self._lock:
            cutoff = utcnow() - timedelta(days=older_than_days)
            old = {pid for pid, p in self.periods.items() if p["ended_at"] is not None and p["ended_at"] < cutoff}
            total = 0
            for rows in (self.period_stats, self.period_values, self.period_infos):
                for key in [k for k in rows if k[0] in old]:
                    del rows[key]
                    total += rows is not self.period_values          # one database row per (period, entity, stat)
            players = {row for row in self.period_players if row[0] in old}
            self.period_players -= players
            return total + len(players)

    # ---- schedules --------------------------------------------------------------------------------
    def load_active_schedules(self, server_id):
        with self._lock:
            return [dict(r) for r in self.schedules.values() if r["server_id"] == server_id and r["is_active"]]

    def mark_schedule_run(self, schedule_id, when):
        with self._lock:
            self.schedules[schedule_id]["last_run_at"] = when

    # ---- config groups ----------------------------------------------------------------------------
    def load_config_groups(self, server_id):
        with self._lock:
            return [dict(r) for r in self.config_groups.values() if r["server_id"] == server_id and r["mode"] != "off"]

    def find_stale_entity_ids(self, type_id, cutoff, limit=5000):
        with self._lock:
            ids = [
                eid for (tid, _), eid in self.entities.items()
                if tid == type_id and (self.entity_updated_at.get(eid) or self.entity_created_at[eid]) < cutoff
            ]
            return ids[:limit]

    def delete_entities_by_id(self, entity_ids):
        with self._lock:
            ids = set(entity_ids)
            removed = sum(1 for eid in self.entities.values() if eid in ids)
            self.entities = {key: eid for key, eid in self.entities.items() if eid not in ids}
            self.stat_values = {key: v for key, v in self.stat_values.items() if key[0] not in ids}
            self.info_values = {key: v for key, v in self.info_values.items() if key[0] not in ids}
            self.entity_created_at = {eid: v for eid, v in self.entity_created_at.items() if eid not in ids}
            self.entity_updated_at = {eid: v for eid, v in self.entity_updated_at.items() if eid not in ids}
            # ON DELETE CASCADE, both ways: a deleted map takes its players' totals, a deleted player theirs
            self.breakdown_stat_rows = {key: v for key, v in self.breakdown_stat_rows.items() if not ids & set(key[:2])}
            self.breakdown_player_rows = {key: v for key, v in self.breakdown_player_rows.items() if not ids & set(key)}
            return removed

    def reset_stat_values(self, stat_ids, entity_type_id, entity_id=None):
        with self._lock:
            stat_id_set = set(stat_ids)
            if entity_id is not None:
                keys = [k for k in self.stat_values if k[0] == entity_id and k[1] in stat_id_set]
            else:
                type_entity_ids = {eid for (tid, _), eid in self.entities.items() if tid == entity_type_id}
                keys = [k for k in self.stat_values if k[0] in type_entity_ids and k[1] in stat_id_set]
            for key in keys:
                del self.stat_values[key]
            return len(keys)

    def reset_breakdowns(self, entity_type_id, entity_id=None, as_scope=False):
        with self._lock:
            index = 0 if as_scope else 1          # (scope, player) / (scope, player, stat)
            if entity_id is not None:
                ids = {entity_id}
            else:
                ids = {eid for (tid, _), eid in self.entities.items() if tid == entity_type_id}
            stats = [k for k in self.breakdown_stat_rows if k[index] in ids]
            players = [k for k in self.breakdown_player_rows if k[index] in ids]
            for key in stats:
                del self.breakdown_stat_rows[key]
            for key in players:
                del self.breakdown_player_rows[key]
            return len(stats) + len(players)

    def reset_open_period_stats(self, period_ids, entity_type_id, entity_id=None):
        with self._lock:
            periods = {int(one) for one in period_ids}
            if not periods:
                return 0
            if entity_id is not None:
                ids = {entity_id}
            else:
                ids = {eid for (tid, _), eid in self.entities.items() if tid == entity_type_id}
            removed = 0
            for key in [k for k in self.period_stats if k[0] in periods and k[1] in ids]:
                del self.period_stats[key]
                removed += 1
            return removed

    # ---- settings -------------------------------------------------------------------------------
    def load_settings(self):
        with self._lock:
            return dict(self.settings)

    def seed_settings(self, rows):
        with self._lock:
            for key, (value, _description) in rows.items():
                self.settings.setdefault(key, value)

    # ---- player sessions -----------------------------------------------------------------------------
    def open_player_session(self, server_id, player_id, connected_at, identified_by=None):
        with self._lock:
            sid = self._id("sessions")
            self.sessions[sid] = {"id": sid, "server_id": server_id, "player_id": player_id, "connected_at": connected_at,
                                  "disconnected_at": None, "last_seen": connected_at, "state": "active", "session_seconds": None,
                                  "live_seconds": None, "identified_by": identified_by}
            return sid

    def set_session_identified_by(self, session_id, identified_by):
        with self._lock:
            self.sessions[session_id]["identified_by"] = identified_by

    def players_with_ip(self, player_type_id, ip, limit=2):
        with self._lock:
            rows = []
            for (type_id, target_name), entity_id in sorted(self.entities.items(), key=lambda item: item[1]):
                profile = self.players.get(entity_id)
                if type_id == player_type_id and profile is not None and profile.get("current_ip") == ip \
                        and not is_bot_id(target_name):
                    rows.append({"entity_id": entity_id, "target_name": target_name,
                                 "hide_rank": profile.get("hide_rank", False),
                                 "hide_profile": profile.get("hide_profile", False),
                                 "last_seen": profile.get("last_seen")})
            return rows[:limit]

    def update_session_state(self, session_id, state, now, seconds):
        with self._lock:
            self.sessions[session_id].update(state=state, last_seen=now, live_seconds=dict(seconds))

    def close_player_session(self, session_id, disconnected_at, seconds, stats=None):
        with self._lock:
            self.sessions[session_id].update(disconnected_at=disconnected_at, last_seen=disconnected_at,
                                             session_seconds=dict(seconds), live_seconds=None, session_stats=stats)

    def touch_sessions(self, now, seconds):
        with self._lock:
            for session_id, totals in seconds.items():
                s = self.sessions.get(session_id)
                if s is not None and s["disconnected_at"] is None:
                    s.update(last_seen=now, live_seconds=dict(totals))

    def close_stale_sessions(self, server_id, credits=None):
        with self._lock:
            n = 0
            for s in self.sessions.values():
                if s["server_id"] == server_id and s["disconnected_at"] is None:
                    live = s["live_seconds"] or {"total": int((s["last_seen"] - s["connected_at"]).total_seconds())}
                    for stat_id, key in (credits or {}).items():
                        if not live.get(key):
                            continue
                        row = self.stat_values.setdefault((s["player_id"], stat_id), {"updated_at": utcnow()})
                        row["value_int"] = (row.get("value_int") or 0) + int(live[key])
                    s.update(disconnected_at=s["last_seen"], session_seconds={**live, "aborted": True}, live_seconds=None)
                    n += 1
            return n

    # ---- periods and awards -----------------------------------------------------------------------------
    def load_period_types(self, server_id):
        with self._lock:
            return [{k: v for k, v in r.items() if k != "server_id"} for r in self.period_types if r["server_id"] == server_id]

    def load_award_definitions(self, server_id):
        with self._lock:
            return [{k: v for k, v in r.items() if k != "server_id"} for r in self.award_defs if r["server_id"] == server_id]

    def load_stat_pauses(self, server_id):
        with self._lock:
            return sorted(({k: v for k, v in row.items() if k != "server_id"} for row in self.stat_pauses.values()
                           if row["server_id"] == server_id), key=lambda row: row["id"])

    def load_webhooks(self, server_id):
        with self._lock:
            return sorted((dict(row) for row in self.webhooks.values() if row["server_id"] == server_id),
                          key=lambda row: row["name"])

    def record_webhook_result(self, webhook_id, ok, error):
        with self._lock:
            row = self.webhooks.get(int(webhook_id))
            if row is not None:
                row.update(last_sent_at=utcnow(), last_ok=int(bool(ok)), last_error=(error or None) and str(error)[:255])

    def entity_names(self, entity_ids):
        with self._lock:
            names = {eid: (self.players.get(eid) or {}).get("current_name")
                     or (self.entity_data.get(eid) or {}).get("display_name") for eid in entity_ids}
            return {eid: str(name) for eid, name in names.items() if name}

    def load_open_periods(self, server_id):
        with self._lock:
            names = {eid: t for (_, t), eid in self.entities.items()}
            return [{"id": p["id"], "kind": p["kind"], "parent_id": p["parent_id"], "scope_entity_id": p["scope_entity_id"],
                     "started_at": p["started_at"], "data": p["data"], "scope_target": names.get(p["scope_entity_id"])}
                    for p in self.periods.values() if p["server_id"] == server_id and p["ended_at"] is None]

    def load_period_counters(self, period_id):
        with self._lock:
            names = {eid: (self._type_code(tid), t) for (tid, t), eid in self.entities.items()}
            return [{"entity_id": e, "stat_id": s, "value": v, "type_code": names[e][0], "target_name": names[e][1],
                     "start_value": self.period_values.get((p, e, s), (None, None))[0],
                     "end_value": self.period_values.get((p, e, s), (None, None))[1]}
                    for (p, e, s), v in self.period_stats.items() if p == period_id]

    def load_period_infos(self, period_id):
        with self._lock:
            return [{"entity_id": e, "info_id": i, "start_value": start, "end_value": end}
                    for (p, e, i), (start, end) in self.period_infos.items() if p == period_id]

    def load_period_players(self, period_id):
        with self._lock:
            return {player: self.period_active.get((p, player)) for p, player in self.period_players if p == period_id}

    def insert_period(self, server_id, kind, scope_entity_id, started_at, parent_id=None):
        with self._lock:
            pid = self._id("periods")
            self.periods[pid] = {"id": pid, "server_id": server_id, "kind": kind, "parent_id": parent_id,
                                 "scope_entity_id": scope_entity_id, "started_at": started_at, "ended_at": None, "data": None}
            return pid

    def _write_period_rows(self, stats, infos, players):
        # through JSON like the real JSON columns: what cannot be stored fails here too
        as_json = lambda v: None if v is None else json.loads(json.dumps(v))
        for p, e, s, v, start, end in stats:
            self.period_stats[(p, e, s)] = v
            self.period_values[(p, e, s)] = (as_json(start), as_json(end))
        for p, e, i, start, end in infos:
            self.period_infos[(p, e, i)] = (as_json(start), as_json(end))
        for period, player, active in players:
            self.period_players.add((period, player))
            if active is not None:
                self.period_active[(period, player)] = active

    def close_period(self, period_id, ended_at, data, stats, infos, players, awards, breakdown_type_id=None):
        with self._lock:
            first_close = self.periods[period_id]["ended_at"] is None
            self._write_period_rows(stats, infos, players)
            self.awards = [a for a in self.awards if a[0] != period_id] + [(period_id, k, e, r, v) for k, e, r, v in awards]
            self.periods[period_id].update(ended_at=ended_at, data=dict(data))
            if breakdown_type_id is not None and first_close:
                self._roll_up(self.periods[period_id], breakdown_type_id)

    # ---- breakdowns (Repository.close_period / breakdown_*) ---------------------------------------------------
    def _entity_type_id(self, entity_id):
        return next((tid for (tid, _t), eid in self.entities.items() if eid == entity_id), None)

    def _presence_seconds(self, period, player_id, end):
        if (period["id"], player_id) in self.period_active:
            return self.period_active[(period["id"], player_id)]
        total = 0
        for s in self.sessions.values():
            if s["server_id"] != period["server_id"] or s["player_id"] != player_id or s["connected_at"] >= end:
                continue
            if s["disconnected_at"] is not None and s["disconnected_at"] <= period["started_at"]:
                continue
            stop = min(s["disconnected_at"] or end, end)
            seconds = s["session_seconds"] or s["live_seconds"] or {}
            part = min(1, seconds["active"] / seconds["total"]) if seconds.get("total") and "active" in seconds else 1
            total += round(max(0, int((stop - max(s["connected_at"], period["started_at"])).total_seconds())) * part)
        return total

    def _period_breakdown(self, period, player_type_id, end):
        """What one period adds: ({(player, stat): value}, {player: seconds})."""
        stats = {(e, st): v for (p, e, st), v in self.period_stats.items()
                 if p == period["id"] and v != 0 and self._entity_type_id(e) == player_type_id}
        seconds = {player: self._presence_seconds(period, player, end)
                   for p, player in self.period_players if p == period["id"]}
        return stats, seconds

    def _roll_up(self, period, player_type_id):
        if period["scope_entity_id"] is None:
            return
        scope, end = period["scope_entity_id"], period["ended_at"]
        stats, seconds = self._period_breakdown(period, player_type_id, end)
        for (player, stat), value in stats.items():
            self.breakdown_stat_rows[(scope, player, stat)] = self.breakdown_stat_rows.get((scope, player, stat), 0.0) + value
        for player, played in seconds.items():
            row = self.breakdown_player_rows.setdefault((scope, player), {"periods": 0, "seconds": 0, "last_at": None})
            row["periods"] += 0 if (period["data"] or {}).get("uncounted") is not None else 1
            row["seconds"] += played
            row["last_at"] = end if row["last_at"] is None else max(row["last_at"], end)

    def _live_periods(self, server_id, kind, scope_type_id):
        return [p for p in self.periods.values()
                if p["server_id"] == server_id and p["kind"] == kind and p["ended_at"] is None
                and p["scope_entity_id"] is not None and self._entity_type_id(p["scope_entity_id"]) == scope_type_id]

    def breakdown_presence(self, server_id, kind, scope_type_id, now, player_ids=None, scope_entity_id=None):
        with self._lock:
            wanted = lambda scope, player: ((player_ids is None or player in player_ids)
                                            and (scope_entity_id is None or scope == scope_entity_id))
            out: dict[tuple[int, int], dict] = {}
            for (scope, player), row in self.breakdown_player_rows.items():
                if wanted(scope, player) and self._entity_type_id(scope) == scope_type_id:
                    out[(scope, player)] = dict(row)
            for period in self._live_periods(server_id, kind, scope_type_id):
                for p, player in self.period_players:
                    if p != period["id"] or not wanted(period["scope_entity_id"], player):
                        continue
                    row = out.setdefault((period["scope_entity_id"], player), {"periods": 0, "seconds": 0, "last_at": None})
                    row["periods"] += 0 if (period["data"] or {}).get("uncounted") is not None else 1
                    row["seconds"] += self._presence_seconds(period, player, now)
                    row["last_at"] = now if row["last_at"] is None else max(row["last_at"], now)
            names = {eid: t for (_tid, t), eid in self.entities.items()}
            return [{"scope_entity_id": scope, "scope_target": names.get(scope), "player_id": player, **row}
                    for (scope, player), row in out.items()]

    def breakdown_stats(self, server_id, kind, scope_type_id, player_ids=None, scope_entity_id=None):
        with self._lock:
            wanted = lambda scope, player: ((player_ids is None or player in player_ids)
                                            and (scope_entity_id is None or scope == scope_entity_id))
            out: dict[tuple[int, int, int], float] = {}
            for (scope, player, stat), value in self.breakdown_stat_rows.items():
                if wanted(scope, player) and self._entity_type_id(scope) == scope_type_id:
                    out[(scope, player, stat)] = value
            for period in self._live_periods(server_id, kind, scope_type_id):
                for (p, player, stat), value in self.period_stats.items():
                    if p == period["id"] and value != 0 and wanted(period["scope_entity_id"], player):
                        key = (period["scope_entity_id"], player, stat)
                        out[key] = out.get(key, 0.0) + value
            return [{"scope_entity_id": scope, "player_id": player, "stat_id": stat, "value": float(value)}
                    for (scope, player, stat), value in out.items()]

    def breakdown_together(self, server_id, kind, scope_type_id, now, player_ids, stat_ids=None):
        presence, stats = {}, {}
        for row in self.breakdown_presence(server_id, kind, scope_type_id, now, player_ids=player_ids):
            entry = presence.setdefault(row["scope_entity_id"],
                                        {**row, "player_id": None, "periods": 0, "seconds": 0, "last_at": None})
            entry["periods"] += row["periods"]
            entry["seconds"] += row["seconds"]
            entry["last_at"] = max(filter(None, (entry["last_at"], row["last_at"])), default=None)
        for row in self.breakdown_stats(server_id, kind, scope_type_id, player_ids=player_ids):
            if stat_ids is None or row["stat_id"] in stat_ids:
                key = (row["scope_entity_id"], row["stat_id"])
                stats[key] = stats.get(key, 0.0) + row["value"]
        return list(presence.values()), [{"scope_entity_id": scope, "player_id": None, "stat_id": stat, "value": value}
                                         for (scope, stat), value in stats.items()]

    def _favourite_players(self, hide_bots):
        names = {eid: name for (_tid, name), eid in self.entities.items()}
        return {eid for eid, row in self.players.items() if not row.get("hide_rank") and not row.get("hide_profile")
                and not (hide_bots and names[eid].upper().startswith("BOT"))}

    def favourites_by_stats(self, weights, hide_bots=True):
        with self._lock:
            totals = {}
            for stat_id, name, weight in weights:
                for eid in self._favourite_players(hide_bots):
                    row = self.stat_values.get((eid, stat_id)) or {}
                    value = row.get("value_int") if row.get("value_int") is not None else row.get("value_real")
                    held = totals.setdefault(eid, {})
                    held[name] = held.get(name, 0) + (value or 0) * weight
            return {eid: min(held, key=lambda name: (-held[name], name)) for eid, held in totals.items()
                    if max(held.values()) > 0}

    def favourites_by_breakdown(self, server_id, kind, scope_type_id, now, score, multiply, hide_bots=True):
        shown = self._favourite_players(hide_bots)
        gained = {(row["player_id"], row["scope_entity_id"], row["stat_id"]): row["value"]
                  for row in self.breakdown_stats(server_id, kind, scope_type_id)}
        best = {}
        for row in self.breakdown_presence(server_id, kind, scope_type_id, now):
            def value(key, row=row):
                return row[key] if isinstance(key, str) else gained.get((row["player_id"], row["scope_entity_id"], key), 0)
            total = sum(value(key) * weight for key, weight in score.items())
            for key, weight in multiply.items():
                total *= 1 + weight * math.log2(1 + max(0, value(key)))
            rank = (-total, -row["seconds"], -row["periods"], row["scope_target"])
            if row["player_id"] in shown and total > 0 and rank < best.get(row["player_id"], (1,)):
                best[row["player_id"]] = rank
        return {player_id: rank[3] for player_id, rank in best.items()}

    def breakdown_ranking(self, server_id, kind, scope_type_id, scope_entity_id, now, order_by, descending=True,
                          limit=50, offset=0, exclude_hidden_players=True):
        presence = self.breakdown_presence(server_id, kind, scope_type_id, now, scope_entity_id=scope_entity_id)
        if isinstance(order_by, str):
            if order_by not in ("periods", "seconds"):
                raise ValueError(f"Cannot rank a breakdown by {order_by!r}")
            values = {row["player_id"]: float(row[order_by]) for row in presence}
        else:
            stats = {row["player_id"]: row["value"]
                     for row in self.breakdown_stats(server_id, kind, scope_type_id, scope_entity_id=scope_entity_id)
                     if row["stat_id"] == order_by}
            values = {row["player_id"]: float(stats.get(row["player_id"], 0.0)) for row in presence}
        with self._lock:
            names = {eid: t for (_tid, t), eid in self.entities.items()}
            rows = []
            for player, value in values.items():
                profile = self.players.get(player) or {}
                if exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile")):
                    continue
                rows.append({"player_id": player, "target_name": names.get(player),
                             "current_name": profile.get("current_name"),
                             "data": dict(self.entity_data.get(player) or {}), "value": value})
        rows.sort(key=lambda r: ((-r["value"] if descending else r["value"]), r["player_id"]))
        return rows[offset:offset + limit], len(rows)

    def abort_period(self, period_id, ended_at):
        with self._lock:
            self.periods[period_id].update(ended_at=ended_at, data={"aborted": True})
