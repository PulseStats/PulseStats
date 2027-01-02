"""
tests/MemoryWebRepository.py

An in-memory stand-in for `pulsestats/api/web/repository.py` (WebRepository), the way tests/MemoryRepository.py
stands in for the daemon's repository: same method names, same return shapes, no MySQL.

The panel's own tables (roles, users, sessions, audit) are dicts here. Everything else is derived from the
MemoryRepository the daemon is using in the same test, so a stat the fake game server pushed really does show up
in `/api/servers/.../leaderboard`.

Like MemoryRepository it is deliberately dumb: it does not validate SQL, only behaviour.
"""
from __future__ import annotations

import copy
from collections import Counter
from datetime import timedelta
from typing import Any, Collection, Sequence

from pulsestats.api.web.repository import day_activity
from pulsestats.utils.common import search_steam64, utcnow


def _ids(entity_id: Any) -> set[int]:
    """One entity id, or a group's members' (#385)."""
    return {int(entity_id)} if isinstance(entity_id, int) else {int(one) for one in entity_id}


class MemoryWebRepository:
    def __init__(self, repository: Any):
        self.repository = repository                 # the MemoryRepository of the same test
        self.roles: dict[int, dict] = {}
        self.users: dict[int, dict] = {}
        self.sessions: dict[int, dict] = {}
        self.audit: list[dict] = []
        self.server_config_overrides: dict[tuple[int, str], Any] = {}
        self.deleted_entities: list[int] = []
        self._ruled_names: dict[int, tuple[int, str]] = {}     # _entity_ids() as _ruled_out() last read it
        self._next = {"roles": 0, "users": 0, "sessions": 0, "audit": 0, "schedules": 0, "games": 0, "servers": 0,
                      "countdowns": 0, "webhooks": 0, "stat_pauses": 0}

    def _id(self, table: str) -> int:
        self._next[table] = self._next.get(table, 0) + 1
        return self._next[table]

    # ---- roles ----------------------------------------------------------------------------
    def seed_roles(self, roles: Sequence[tuple[str, str, Sequence[str]]]) -> int:
        created = 0
        for name, description, permissions in roles:
            if self.get_role_by_name(name) is None:
                role_id = self._id("roles")
                self.roles[role_id] = {"id": role_id, "name": name, "description": description,
                                       "permissions": list(permissions), "is_system": 1,
                                       "created_at": utcnow(), "updated_at": utcnow()}
                created += 1
        return created

    def list_roles(self) -> list[dict]:
        return [dict(role, users_count=self.count_users_with_role(role["id"]))
                for role in sorted(self.roles.values(), key=lambda r: (-r["is_system"], r["name"]))]

    def get_role(self, role_id: int) -> dict | None:
        role = self.roles.get(int(role_id))
        return dict(role) if role else None

    def get_role_by_name(self, name: str) -> dict | None:
        return next((dict(role) for role in self.roles.values() if role["name"] == name), None)

    def create_role(self, name: str, description: str | None, permissions: Sequence[str]) -> int:
        role_id = self._id("roles")
        self.roles[role_id] = {"id": role_id, "name": name, "description": description,
                               "permissions": list(permissions), "is_system": 0,
                               "created_at": utcnow(), "updated_at": utcnow()}
        return role_id

    def update_role(self, role_id: int, **fields: Any) -> None:
        role = self.roles.get(int(role_id))
        if role is None:
            return
        for key in ("name", "description"):
            if key in fields:
                role[key] = fields[key]
        if "permissions" in fields:
            role["permissions"] = list(fields["permissions"])
        role["updated_at"] = utcnow()

    def delete_role(self, role_id: int) -> int:
        role = self.roles.get(int(role_id))
        if role is None or role["is_system"]:
            return 0
        del self.roles[int(role_id)]
        return 1

    # ---- users ----------------------------------------------------------------------------
    def count_users(self) -> int:
        return len(self.users)

    def list_users(self) -> list[dict]:
        return [self._with_role(user) for user in sorted(self.users.values(), key=lambda u: u["username"])]

    def _with_role(self, user: dict) -> dict:
        role = self.roles.get(user["role_id"], {})
        return dict(user, role_name=role.get("name"), role_permissions=list(role.get("permissions", [])))

    def get_user(self, user_id: int) -> dict | None:
        user = self.users.get(int(user_id))
        return self._with_role(user) if user else None

    def get_user_by_username(self, username: str) -> dict | None:
        user = next((u for u in self.users.values() if u["username"] == username), None)
        return self._with_role(user) if user else None

    def create_user(self, username: str, password_hash: str, role_id: int, display_name: str = "",
                    email: str | None = None, steam_id: str | None = None, is_active: bool = True) -> int:
        user_id = self._id("users")
        self.users[user_id] = {"id": user_id, "username": username, "display_name": display_name or username,
                               "email": email, "password_hash": password_hash, "role_id": int(role_id),
                               "steam_id": steam_id, "is_active": bool(is_active), "last_login_at": None,
                               "created_at": utcnow()}
        return user_id

    def update_user(self, user_id: int, **fields: Any) -> None:
        user = self.users.get(int(user_id))
        if user is not None:
            user.update({k: v for k, v in fields.items() if k != "password"})

    def set_password(self, user_id: int, password_hash: str) -> None:
        if int(user_id) in self.users:
            self.users[int(user_id)]["password_hash"] = password_hash

    def delete_user(self, user_id: int) -> int:
        self.sessions = {sid: s for sid, s in self.sessions.items() if s["user_id"] != int(user_id)}
        return 1 if self.users.pop(int(user_id), None) else 0

    def count_users_with_role(self, role_id: int, only_active: bool = False) -> int:
        return sum(1 for user in self.users.values() if user["role_id"] == int(role_id)
                   and (not only_active or user["is_active"]))

    def touch_login(self, user_id: int, when: Any = None) -> None:
        if int(user_id) in self.users:
            self.users[int(user_id)]["last_login_at"] = when or utcnow()

    # ---- sessions -------------------------------------------------------------------------
    def create_session(self, user_id: int, token_hash: str, expires_at: Any, ip: str = "",
                       user_agent: str = "") -> int:
        session_id = self._id("sessions")
        self.sessions[session_id] = {"id": session_id, "user_id": int(user_id), "token_hash": token_hash,
                                     "ip": ip, "user_agent": user_agent, "created_at": utcnow(),
                                     "last_seen": utcnow(), "expires_at": expires_at}
        return session_id

    def get_session_user(self, token_hash: str) -> dict | None:
        session = next((s for s in self.sessions.values()
                        if s["token_hash"] == token_hash and s["expires_at"] > utcnow()), None)
        if session is None:
            return None
        user = self.get_user(session["user_id"])
        if user is None:
            return None
        return {**user, "session_id": session["id"], "expires_at": session["expires_at"],
                "session_created_at": session["created_at"]}

    def touch_session(self, session_id: int, when: Any = None) -> None:
        if int(session_id) in self.sessions:
            self.sessions[int(session_id)]["last_seen"] = when or utcnow()

    def list_sessions(self, user_id: int) -> list[dict]:
        return [dict(s) for s in self.sessions.values() if s["user_id"] == int(user_id)]

    def delete_session(self, token_hash: str) -> int:
        for session_id, session in list(self.sessions.items()):
            if session["token_hash"] == token_hash:
                del self.sessions[session_id]
                return 1
        return 0

    def delete_session_by_id(self, session_id: int, user_id: int | None = None) -> int:
        session = self.sessions.get(int(session_id))
        if session is None or (user_id is not None and session["user_id"] != int(user_id)):
            return 0
        del self.sessions[int(session_id)]
        return 1

    def delete_user_sessions(self, user_id: int, except_session_id: int | None = None) -> int:
        before = len(self.sessions)
        self.sessions = {sid: s for sid, s in self.sessions.items()
                         if s["user_id"] != int(user_id) or sid == except_session_id}
        return before - len(self.sessions)

    def delete_expired_sessions(self) -> int:
        before = len(self.sessions)
        self.sessions = {sid: s for sid, s in self.sessions.items() if s["expires_at"] > utcnow()}
        return before - len(self.sessions)

    # ---- audit ----------------------------------------------------------------------------
    def add_audit(self, user_id: int | None, username: str, action: str, target: str = "", detail: Any = None,
                  ip: str = "") -> None:
        self.audit.append({"id": self._id("audit"), "user_id": user_id, "username": username, "action": action,
                           "target": target, "detail": detail, "ip": ip, "created_at": utcnow()})

    def list_audit(self, limit: int = 50, offset: int = 0, action: str | None = None,
                   username: str | None = None, target: str | None = None, since: Any = None,
                   until: Any = None) -> tuple[list[dict], int]:
        rows = [row for row in reversed(self.audit)
                if (action is None or row["action"].startswith(action))
                and (username is None or row["username"] == username)
                and (target is None or target in (row.get("target") or ""))
                and (since is None or row["created_at"] >= since)
                and (until is None or row["created_at"] <= until)]
        return rows[offset:offset + limit], len(rows)

    # ---- entities -------------------------------------------------------------------------
    def _entity_ids(self) -> dict[int, tuple[int, str]]:
        return {entity_id: (type_id, name) for (type_id, name), entity_id in self.repository.entities.items()}

    def entity_number(self, type_id: int, entity_id: int) -> int:
        return sum(1 for (one_type, _name), one_id in self.repository.entities.items()
                   if one_type == int(type_id) and one_id <= int(entity_id))

    def count_entities_by_type(self, type_ids: Collection[int]) -> dict[int, int]:
        counts: dict[int, int] = {int(type_id): 0 for type_id in type_ids}
        for (type_id, _name) in self.repository.entities:
            if type_id in counts:
                counts[type_id] += 1
        return counts

    def list_entities(self, type_id: int, search: str | None = None, sort_stat_id: int | None = None,
                      sort_column: str | None = None, descending: bool = True, limit: int = 50,
                      offset: int = 0, exclude_hidden_profiles: bool = False, min_value: Any = None,
                      max_value: Any = None, created_since: Any = None,
                      created_before: Any = None, search_info_ids: Collection[int] = (),
                      info_id: int | None = None, info_value: Any = None, created_windows: Any = None,
                      search_info_targets: Any = None,
                      holders_info_id: int | None = None,
                      holders_sort: Any = None, text: str | None = None, text_info_ids: Collection[int] = (),
                      text_match: str = "contains", stat_filter: Any = None,
                      entity_ids: Collection[int] | None = None, ids_only: bool = False,
                      info_filters: Any = (), info_sort: Any = None) -> tuple[list[dict], int]:
        rows = []
        wanted_search_infos = {int(one) for one in search_info_ids}
        wanted_text_infos = {int(one) for one in text_info_ids}
        for (entity_type_id, name), entity_id in self.repository.entities.items():
            if entity_type_id != int(type_id) or (entity_ids is not None and entity_id not in entity_ids):
                continue
            profile = self.repository.players.get(entity_id) or {}
            if exclude_hidden_profiles and (profile.get("hide_profile") or profile.get("hide_rank")):
                continue
            if search:
                haystacks = [name, str(profile.get("current_name", "")), str(self._data_of(entity_id).get("display_name") or "")]
                # like the SQL: a free-text search also looks inside the text infos it was given
                haystacks += [str(value) for (eid, iid), value in self.repository.info_values.items()
                              if eid == entity_id and iid in wanted_search_infos]
                matched = any(search.lower() in one.lower() for one in haystacks) or name == search_steam64(search)
                # ...and matches an entity info against the target names whose NAME matched (the SQL's
                # search_info_targets): a chat row holds a SteamID, so "Alice" can only match this way
                for iid, targets in (search_info_targets or {}).items():
                    stored = self.repository.info_values.get((entity_id, int(iid)))
                    if stored is not None and str(stored) in {str(one) for one in targets}:
                        matched = True
                if not matched:
                    continue
            if stat_filter is not None and not self._stat_held(entity_id, stat_filter):
                continue
            if not all(self._info_held(entity_id, one) for one in info_filters):
                continue
            if info_id is not None and info_value is not None:
                # like the SQL: one value, or any of several (the players a name resolved to, #270)
                wanted = {info_value} if isinstance(info_value, str) else {str(one) for one in info_value}
                stored = self.repository.info_values.get((entity_id, int(info_id)))
                if stored is None or str(stored) not in wanted:
                    continue
            if text:
                # like the SQL (text_match_clause): only the text infos, case-insensitive, `%` and `_` literal -
                # which `in` on a str already is
                texts = [str(value).lower() for (eid, iid), value in self.repository.info_values.items()
                         if eid == entity_id and iid in wanted_text_infos]
                needle = text.lower()
                if text_match == "exact":
                    found = any(one == needle for one in texts)
                elif text_match == "words":
                    found = any(all(word in one for word in needle.split()) for one in texts)
                else:
                    found = any(needle in one for one in texts)
                if not found:
                    continue
            row = {"id": entity_id, "target_name": name, "data": self._data_of(entity_id),
                   # when it was created, as the daemon recorded it, so a date range has something to narrow
                   "created_at": self.repository.entity_created_at.get(entity_id) or utcnow(), "updated_at": None,
                   "current_name": profile.get("current_name"), "last_seen": profile.get("last_seen")}
            if holders_info_id is not None and sort_stat_id is None:
                # like the SQL: how many entities point at this row through that info (the players of a country)
                holders = [eid for (eid, iid), value in self.repository.info_values.items()
                           if iid == int(holders_info_id) and str(value) == name and eid in self.repository.players]
                row["holders"] = len(holders)
                if holders_sort is not None:
                    # like the SQL's derived table: each holder's value, or the initial without a row
                    stat_id, column, initial, aggregate = holders_sort
                    values = [(self.repository.stat_values.get((eid, int(stat_id))) or {}).get(column) for eid in holders]
                    # an average: above the initial, one with no row adding 0; a total or the latest: its initial
                    values = ([0 if value is None else value - (initial or 0) for value in values] if aggregate == "AVG"
                              else [initial if value is None else value for value in values])
                    row["holders_total"] = ((sum(values) if aggregate == "SUM" else sum(values) / len(values)
                                              if aggregate == "AVG" else max(values)) if values else 0)
            if sort_stat_id is not None and sort_column:
                value = (self.repository.stat_values.get((entity_id, int(sort_stat_id))) or {}).get(sort_column)
                row[sort_column] = value
                # like the SQL: a value range filters on the joined column, so an entity without a row drops out
                if min_value is not None and (value is None or value < min_value):
                    continue
                if max_value is not None and (value is None or value > max_value):
                    continue
            created = row["created_at"]
            if created_since is not None and created is not None and created < created_since:
                continue
            if created_before is not None and created is not None and created > created_before:
                continue
            if created_windows is not None and not any(
                    (start is None or (created is not None and created >= start))
                    and (end is None or (created is not None and created <= end)) for start, end in created_windows):
                continue
            rows.append(row)
        if ids_only:
            return [{"id": row["id"]} for row in rows], len(rows)
        if sort_stat_id is not None and sort_column:
            # "<column> IS NULL, <column> DESC|ASC, e.id" in SQL: an entity with no row for that stat comes last
            # in BOTH directions
            valued = sorted((r for r in rows if r.get(sort_column) is not None), key=lambda r: r["id"])
            valued.sort(key=lambda r: r[sort_column], reverse=descending)
            rows = valued + sorted((r for r in rows if r.get(sort_column) is None), key=lambda r: r["id"])
        elif info_sort is not None:
            rows.sort(key=lambda r: r["id"])
            rows.sort(key=lambda r: float(self.repository.info_values.get((r["id"], int(info_sort[0])), info_sort[1]) or 0),
                      reverse=descending)
        elif holders_info_id is not None:
            rows.sort(key=lambda r: r["id"])
            rows.sort(key=lambda r: (r.get("holders_total", 0), r["holders"]), reverse=descending)
        else:
            rows.sort(key=lambda r: r["id"], reverse=descending)
        return rows[offset:offset + limit], len(rows)

    def _info_held(self, entity_id: int, wanted: Any) -> bool:
        """repository.info_filter_clause by hand: an entity with no row holds the info's initial value."""
        held = self.repository.info_values.get((entity_id, int(wanted.info_id)))
        held = wanted.initial if held is None else held
        if wanted.op in ("empty", "filled"):
            return (held in (None, "") or (wanted.numeric and not held)) == (wanted.op == "empty")
        if wanted.numeric:
            number, value = float(held or 0), wanted.values[0]
            return {"is": number == value, "not": number != value, "min": number >= value, "max": number <= value}[wanted.op]
        text = str(held).lower()
        values = [str(value).lower() for value in wanted.values]
        found = text in values if wanted.op in ("is", "not") else any(value in text for value in values)
        return found == (wanted.op in ("is", "has"))

    def info_values_of(self, info_id: int) -> dict[int, Any]:
        return {entity: value for (entity, iid), value in self.repository.info_values.items() if iid == int(info_id)}

    def info_choices(self, info_id: int, limit: int = 50) -> list[dict]:
        counted = Counter(str(value) for (_entity, iid), value in self.repository.info_values.items()
                          if iid == int(info_id) and value not in (None, ""))
        return [{"value": value, "total": total} for value, total in sorted(counted.items(), key=lambda one: (-one[1], one[0]))[:limit]]

    def entities_of_type(self, type_id: int) -> list[dict]:
        return [{"id": entity_id, "target_name": name, "data": self._data_of(entity_id)}
                for (entity_type_id, name), entity_id in self.repository.entities.items()
                if entity_type_id == int(type_id)]

    def _data_of(self, entity_id: int) -> dict:
        return dict(self.repository.entity_data.get(int(entity_id)) or {})

    def entity_position(self, type_id: int, entity_id: int, descending: bool = True) -> int | None:
        ids = [one for (held_type, _name), one in self.repository.entities.items() if held_type == int(type_id)]
        if int(entity_id) not in ids:
            return None
        return sum(1 for one in ids if (one > int(entity_id) if descending else one < int(entity_id)))

    def get_entity_row(self, type_id: int, target_name: str) -> dict | None:
        entity_id = self.repository.entities.get((int(type_id), target_name))
        if entity_id is None:
            return None
        return {"id": entity_id, "server_id": 1, "type_id": int(type_id), "target_name": target_name,
                "data": self._data_of(entity_id),
                "created_at": self.repository.entity_created_at.get(entity_id),
                "updated_at": self.repository.entity_updated_at.get(entity_id)}

    def stat_values(self, entity_id: int) -> dict[int, dict]:
        return {stat_id: dict(row, updated_at=None)
                for (eid, stat_id), row in self.repository.stat_values.items() if eid == int(entity_id)}

    def entity_rows_by_ids(self, ids: Collection[Any]) -> dict[int, dict]:
        names = self._entity_ids()
        rows = {}
        for entity_id in {int(one) for one in ids}:
            found = names.get(entity_id)
            if found is None:
                continue
            type_id, target_name = found
            rows[entity_id] = {
                "id": entity_id, "type_id": int(type_id), "target_name": target_name,
                "data": self._data_of(entity_id),
                **self._profile_of(entity_id),
            }
        return rows

    def _profile_of(self, entity_id: int) -> dict:
        """The columns a query LEFT JOINs from pulsestats_players: all None for what is not a player."""
        player = self.repository.players.get(entity_id) or {}
        return {key: player.get(key) for key in ("current_name", "hide_rank", "hide_profile")}

    def _is_hidden(self, entity_id: int) -> bool:
        """repository._RANK_VISIBILITY, the other way round."""
        profile = self._profile_of(entity_id)
        return bool(profile["hide_rank"] or profile["hide_profile"])

    def entity_data_for(self, wanted: Collection[Any]) -> dict[Any, dict]:
        names = self._entity_ids()
        by_pair = {(type_id, target): entity_id for entity_id, (type_id, target) in names.items()}
        found: dict[Any, dict] = {}
        for type_id, target_name in wanted:
            entity_id = by_pair.get((int(type_id), str(target_name)))
            if entity_id is not None:
                found[(int(type_id), str(target_name))] = dict(self._data_of(entity_id) or {})
        return found

    def entity_names_for(self, wanted: Collection[Any]) -> dict[Any, str]:
        names = self._entity_ids()
        by_pair = {(type_id, target): entity_id for entity_id, (type_id, target) in names.items()}
        resolved: dict[Any, str] = {}
        for type_id, target_name in wanted:
            entity_id = by_pair.get((int(type_id), str(target_name)))
            if entity_id is None:
                continue
            profile = self.repository.players.get(entity_id) or {}
            data = self._data_of(entity_id)
            resolved[(int(type_id), str(target_name))] = str(
                profile.get("current_name") or data.get("display_name") or target_name
            )
        return resolved

    def hidden_profiles(self, type_id: int, target_names: Collection[str]) -> set[str]:
        return {str(name) for name in target_names
                if self._profile_of(self.repository.entities.get((int(type_id), str(name)), 0))["hide_profile"]}

    def entity_ids_named(self, type_id: int, search: str, hidden: bool = True) -> list[str]:
        found = []
        for (entity_type_id, target_name), entity_id in self.repository.entities.items():
            if entity_type_id != int(type_id):
                continue
            profile = self.repository.players.get(entity_id) or {}
            if profile.get("hide_profile") and not hidden:
                continue
            data = self._data_of(entity_id)
            haystack = f"{target_name} {profile.get('current_name') or ''} {data.get('display_name') or ''}"
            if search.lower() in haystack.lower() or str(target_name) == search_steam64(search):
                found.append(str(target_name))
        return found

    def info_values_for(self, entity_ids: Collection[int],
                        info_ids: Collection[int]) -> dict[int, dict[int, Any]]:
        wanted_entities = {int(one) for one in entity_ids}
        wanted_infos = {int(one) for one in info_ids}
        values: dict[int, dict[int, Any]] = {}
        for (entity_id, info_id), value in self.repository.info_values.items():
            if entity_id in wanted_entities and info_id in wanted_infos:
                values.setdefault(int(entity_id), {})[int(info_id)] = value
        return values

    def info_values(self, entity_id: int) -> dict[int, Any]:
        return {info_id: value for (eid, info_id), value in self.repository.info_values.items()
                if eid == int(entity_id)}

    def _ruled_out(self, entity_id: int, rules: Any) -> bool:
        """Like RankingRules.clause(): a player the server's ranking leaves out (a bot, one away too long)."""
        if rules is None or not rules.active:
            return False
        if entity_id not in self._ruled_names:               # built once, not again for every player of a ranking
            self._ruled_names = self._entity_ids()
        target = (self._ruled_names.get(entity_id) or (None, None))[1]
        return not rules.keeps(target, (self.repository.players.get(entity_id) or {}).get("last_seen"))

    def stat_rank(self, stat_id: int, column: str, value: Any, entity_id: int | None = None,
                  exclude_hidden_players: bool = True, rules: Any = None) -> int | None:
        if value is None:
            return None
        above = 0
        for (eid, sid), row in self.repository.stat_values.items():
            if sid != int(stat_id) or row.get(column) is None or self._ruled_out(eid, rules):
                continue
            profile = self.repository.players.get(eid) or {}
            if exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile")):
                continue
            if row[column] > value or (entity_id is not None and row[column] == value and eid < int(entity_id)):
                above += 1
        return above + 1

    def leaderboard(self, stat_id: int, column: str, limit: int = 50, offset: int = 0,
                    exclude_hidden_players: bool = True, info_id: int | None = None,
                    info_value: str | None = None, stat_filter: Any = None,
                    bots: bool | None = None, descending: bool = True, rules: Any = None,
                    total: int | None = None, searched: Any = None) -> tuple[list[dict], int]:
        names = self._entity_ids()
        rows = []
        for (entity_id, sid), row in self.repository.stat_values.items():
            if sid != int(stat_id) or row.get(column) is None or self._ruled_out(entity_id, rules):
                continue
            if info_id is not None and self.repository.info_values.get((entity_id, int(info_id))) != info_value:
                continue
            if stat_filter is not None and not self._stat_held(entity_id, stat_filter):
                continue
            if bots is not None and names[entity_id][1].upper().startswith("BOT") != bots:
                continue
            profile = self.repository.players.get(entity_id) or {}
            if exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile")):
                continue
            rows.append({"id": entity_id, "target_name": names[entity_id][1], "data": {},
                         "current_name": profile.get("current_name"), "last_seen": profile.get("last_seen"),
                         "value": row[column], "updated_at": None, "created_at": None,
                         "entity_updated_at": None})
        rows.sort(key=lambda r: (-r["value"] if descending else r["value"], r["id"]))
        if searched is not None and searched.active and rows:
            found, _total = self.list_entities(
                names[rows[0]["id"]][0], searched.search or None, sort_stat_id=stat_id, sort_column=column, ids_only=True,
                min_value=searched.min_value, max_value=searched.max_value, created_since=searched.created_since,
                created_before=searched.created_before, search_info_ids=searched.search_info_ids,
                search_info_targets=dict(searched.search_info_targets), info_filters=searched.info_filters)
            kept = {row["id"] for row in found}
            rows = [{**row, "place": place} for place, row in enumerate(rows, start=1) if row["id"] in kept]
        return rows[offset:offset + limit], len(rows) if total is None else total

    def leaderboard_total(self, stat_id: int, column: str, exclude_hidden_players: bool = True,
                          info_id: int | None = None, info_value: str | None = None, stat_filter: Any = None,
                          bots: bool | None = None, rules: Any = None) -> int:
        return self.leaderboard(stat_id, column, 0, 0, exclude_hidden_players, info_id, info_value, stat_filter,
                                bots, True, rules)[1]

    def create_entity(self, server_id: int, type_id: int, target_name: str, data: Any = None) -> int:
        key = (int(type_id), target_name)
        if key in self.repository.entities:
            raise ValueError(f"Duplicate entry for uq_entity: {key}")
        entity_id = self.repository.get_or_create_entity(int(server_id), int(type_id), target_name)
        self.repository.entity_data[entity_id] = dict(data or {})
        return entity_id

    def set_entity_data(self, entity_id: int, data: Any) -> int:
        self.repository.entity_data[int(entity_id)] = dict(data)
        return 1

    def count_entities_of_type(self, type_id: int) -> int:
        return sum(1 for (tid, _name) in self.repository.entities if tid == int(type_id))

    def delete_entity_type(self, type_id: int) -> int:
        repository = self.repository
        for key, row in list(repository.stat_defs.items()):
            if row["entity_type_id"] == int(type_id):
                self.delete_stat_definition(row["id"])
                repository.stat_defs.pop(key, None)
        for key, row in list(repository.info_defs.items()):
            if row["entity_type_id"] == int(type_id):
                self.delete_info_definition(row["id"])
                repository.info_defs.pop(key, None)
        removed = 0
        for key, row in list(repository.entity_types.items()):
            if row["id"] == int(type_id):
                del repository.entity_types[key]
                removed += 1
        return removed

    def delete_stat_definition(self, definition_id: int) -> int:
        repository = self.repository
        removed = 0
        for key, row in list(repository.stat_defs.items()):
            if row["id"] == int(definition_id):
                del repository.stat_defs[key]
                removed += 1
        # ON DELETE CASCADE: the values and the period rows of that stat
        repository.stat_values = {key: value for key, value in repository.stat_values.items()
                                  if key[1] != int(definition_id)}
        repository.period_stats = {key: value for key, value in repository.period_stats.items()
                                   if key[2] != int(definition_id)}
        repository.period_values = {key: value for key, value in repository.period_values.items()
                                    if key[2] != int(definition_id)}
        return removed

    def delete_info_definition(self, definition_id: int) -> int:
        repository = self.repository
        removed = 0
        for key, row in list(repository.info_defs.items()):
            if row["id"] == int(definition_id):
                del repository.info_defs[key]
                removed += 1
        repository.info_values = {key: value for key, value in repository.info_values.items()
                                  if key[1] != int(definition_id)}
        repository.period_infos = {key: value for key, value in repository.period_infos.items()
                                   if key[2] != int(definition_id)}
        return removed

    def count_events_of_type(self, event_type_id: int) -> int:
        return 1 if any(event["event_type_id"] == int(event_type_id) for event in self.repository.events) else 0

    def delete_event_type(self, event_type_id: int) -> int:
        repository = self.repository
        removed = 0
        for key, row in list(repository.event_types.items()):
            if row["id"] == int(event_type_id):
                del repository.event_types[key]
                removed += 1
        repository.event_roles.pop(int(event_type_id), None)
        return removed

    def delete_entity(self, entity_id: int) -> int:
        self.deleted_entities.append(int(entity_id))
        return self.repository.delete_entities_by_id([int(entity_id)])

    # ---- players --------------------------------------------------------------------------
    def list_players(self, server_id: int, player_type_id: int, search: str | None = None, sort: str = "last_seen",
                     descending: bool = True, limit: int = 50, offset: int = 0,
                     include_hidden: bool = False, seen_since: Any = None, seen_before: Any = None,
                     online: bool | None = None, min_sessions: int | None = None,
                     sort_stat_id: int | None = None, sort_column: str | None = None,
                     info_id: int | None = None, info_value: str | None = None,
                     bots: bool | None = None, joined_since: Any = None,
                     joined_before: Any = None, exclude_hidden_ranks: bool = False,
                     entity_ids: Collection[int] | None = None, ids_only: bool = False,
                     rules: Any = None, total: int | None = None,
                     search_ips: bool = False) -> tuple[list[dict], int]:
        rows = []
        for (type_id, name), entity_id in self.repository.entities.items():
            if type_id != int(player_type_id) or (entity_ids is not None and entity_id not in entity_ids):
                continue
            if self._ruled_out(entity_id, rules):
                continue
            if bots is not None and name.upper().startswith("BOT") != bots:
                continue
            profile = self.repository.players.get(entity_id)
            if profile is None:
                continue
            if not include_hidden and profile.get("hide_profile"):
                continue
            if exclude_hidden_ranks and profile.get("hide_rank"):
                continue
            if search and not self._player_found(entity_id, name, profile, search, search_ips):
                continue
            rows.append({"id": entity_id, "target_name": name, "created_at": utcnow(), "updated_at": None,
                         "data": dict(self.repository.entity_data.get(entity_id) or {}),
                         "current_name": profile.get("current_name"), "current_ip": profile.get("current_ip", ""),
                         "first_joined": profile.get("first_joined"), "last_seen": profile.get("last_seen"),
                         "hide_rank": profile.get("hide_rank", False),
                         "hide_profile": profile.get("hide_profile", False),
                         "sessions_count": sum(1 for s in self.repository.sessions.values()
                                               if s["player_id"] == entity_id),
                         "is_online": any(s["player_id"] == entity_id and s.get("disconnected_at") is None
                                          for s in self.repository.sessions.values())})
            last = rows[-1]
            drop = ((seen_since is not None and (last["last_seen"] or seen_since) < seen_since)
                    or (seen_before is not None and (last["last_seen"] or seen_before) > seen_before)
                    or (online is not None and bool(last["is_online"]) is not online)
                    or (joined_since is not None and (last["first_joined"] or joined_since) < joined_since)
                    or (joined_before is not None and (last["first_joined"] or joined_before) > joined_before)
                    or (min_sessions is not None and last["sessions_count"] < int(min_sessions))
                    or (info_id is not None and info_value is not None
                        and self.repository.info_values.get((entity_id, int(info_id))) != info_value))
            if drop:
                rows.pop()
        if ids_only:
            return [{"id": row["id"]} for row in rows], len(rows)
        rows.sort(key=lambda r: r["id"])
        if sort_stat_id is not None and sort_column:
            def ranked(row: dict) -> tuple:
                value = (self.repository.stat_values.get((row["id"], int(sort_stat_id))) or {}).get(sort_column)
                return (value is None, value if value is not None else 0)
            rows.sort(key=ranked, reverse=descending)
            rows.sort(key=lambda r: (self.repository.stat_values.get((r["id"], int(sort_stat_id))) or {}).get(
                sort_column) is None)
        elif sort == "activity":
            rows.sort(key=lambda r: (bool(r["is_online"]), r.get("last_seen") is not None, str(r.get("last_seen") or "")),
                      reverse=descending)
        else:
            column = {"last_seen": "last_seen", "first_joined": "first_joined",
                      "name": "current_name"}.get(sort, "last_seen")
            rows.sort(key=lambda r: str(r.get(column) or ""), reverse=descending)
        return rows[offset:offset + limit], len(rows) if total is None else total

    def _changes_of(self, entity_id: int, key: str) -> list[str]:
        return [value for (player_id, changed_key, value) in self.repository.changes
                if player_id == entity_id and changed_key == key]

    def _player_found(self, entity_id: int, target: str, profile: dict, search: str, search_ips: bool) -> bool:
        """WebRepository._players_filter's search: the name, the SteamID, an old name, and with search_ips an address."""
        needle = search.lower()
        if needle in target.lower() or needle in str(profile.get("current_name", "")).lower():
            return True
        if target == search_steam64(search):                  # any spelling of their SteamID
            return True
        if any(needle in old.lower() for old in self._changes_of(entity_id, "name")):
            return True
        return search_ips and any(address.startswith(search) for address in
                                  [str(profile.get("current_ip") or ""), *self._changes_of(entity_id, "ip")])

    def players_total(self, server_id: int, player_type_id: int, **filters: Any) -> int:
        return self.list_players(server_id, player_type_id, limit=0, **filters)[1]

    def search_players(self, player_type_ids: Collection[int], name: str | None = None, steam64: str | None = None,
                       include_hidden: bool = False, limit: int = 80, ip: str | None = None) -> list[dict]:
        types = {int(type_id) for type_id in player_type_ids}
        if not types or (not name and not steam64 and not ip):
            return []
        text = (name or "").lower()
        found = []
        for (type_id, target), entity_id in self.repository.entities.items():
            profile = self.repository.players.get(entity_id)
            if type_id not in types or profile is None:
                continue
            if not include_hidden and profile.get("hide_profile"):
                continue
            current = str(profile.get("current_name") or "").lower()
            matched: dict = {}
            rank = None
            if ip:
                addresses = [str(profile.get("current_ip") or ""), *self._changes_of(entity_id, "ip")]
                hits = [address for address in addresses if address.startswith(ip)]
                if hits:
                    rank = 0 if ip in addresses else 1
                    matched = {"matched_on": "ip", "matched_value": hits[0]}
            if steam64:
                rank = 0 if target == steam64 else rank
            if name and rank != 0:
                # the SQL reads the address and the name apart and keeps the better match of the two
                by_name = 0 if current == text else 1 if current.startswith(text) else 2 if text in current else None
                old = [value for value in self._changes_of(entity_id, "name") if text in value.lower()]
                if by_name is None and old:
                    by_name = 3
                if by_name is not None and (rank is None or by_name < rank):
                    rank = by_name
                    matched = {"matched_on": "old_name", "matched_value": old[0]} if by_name == 3 else {}
            if rank is None:
                continue
            found.append({"id": entity_id, "type_id": type_id, "target_name": target,
                          "data": dict(self.repository.entity_data.get(entity_id) or {}),
                          "current_name": profile.get("current_name"), "last_seen": profile.get("last_seen"),
                          "hide_rank": profile.get("hide_rank", False),
                          "hide_profile": profile.get("hide_profile", False), "match_rank": rank, **matched})
        found.sort(key=lambda row: row["id"])
        found.sort(key=lambda row: str(row["last_seen"] or ""), reverse=True)
        found.sort(key=lambda row: row["match_rank"])
        return found[:int(limit)]

    def player_position(self, server_id: int, player_type_id: int, entity_id: int, stat_id: int, column: str,
                        descending: bool = True, include_hidden: bool = False, info_id: int | None = None,
                        info_value: str | None = None, rules: Any = None) -> int | None:
        rows, _total = self.list_players(server_id, player_type_id, None, "stat", descending, 10 ** 9, 0,
                                         include_hidden, sort_stat_id=stat_id, sort_column=column,
                                         info_id=info_id, info_value=info_value, rules=rules,
                                         exclude_hidden_ranks=not include_hidden)
        ids = [int(row["id"]) for row in rows]
        return ids.index(int(entity_id)) if int(entity_id) in ids else None

    def players_per_info_value(self, info_id: int, values: Any = None) -> dict[str, int]:
        counts: dict[str, int] = {}
        wanted = None if values is None else {str(value) for value in values}
        for (entity_id, held_info), value in self.repository.info_values.items():
            if held_info != int(info_id) or not isinstance(value, str) or not value:
                continue
            if entity_id not in self.repository.players:
                continue
            if wanted is not None and value not in wanted:
                continue
            counts[value] = counts.get(value, 0) + 1
        return counts

    def holders_stat_totals(self, info_id: int, stat_ids: Collection[int],
                            values: Any = None) -> dict[str, dict[int, dict]]:
        return self.repository.holders_stat_totals(info_id, stat_ids, values)

    def info_holder_ids(self, info_id: int, value: str) -> list[int]:
        return sorted(entity_id for (entity_id, held_info), held in self.repository.info_values.items()
                      if held_info == int(info_id) and isinstance(held, str) and held == str(value))

    def get_player(self, entity_id: int) -> dict | None:
        profile = self.repository.players.get(int(entity_id))
        if profile is None:
            return None
        names = self._entity_ids()
        return {"id": int(entity_id), "target_name": names.get(int(entity_id), (0, ""))[1], "server_id": 1,
                "created_at": utcnow(), "updated_at": None,
                "current_name": profile.get("current_name"), "current_ip": profile.get("current_ip", ""),
                "first_joined": profile.get("first_joined"), "last_seen": profile.get("last_seen"),
                "hide_rank": profile.get("hide_rank", False), "hide_profile": profile.get("hide_profile", False)}

    def player_sessions(self, player_id: int, limit: int = 20, offset: int = 0) -> list[dict]:
        rows = [dict(session, session_seconds=session.get("session_seconds") or {})
                for session in self.repository.sessions.values() if session["player_id"] == int(player_id)]
        rows.sort(key=lambda session: session["connected_at"], reverse=True)
        return rows[offset:offset + limit]

    def sessions_period_gains(self, session_ids: Collection[int], kind: str) -> dict[int, dict[int, float]]:
        gains: dict[int, dict[int, float]] = {}
        for session in self.repository.sessions.values():
            if session["id"] not in session_ids:
                continue
            for (period_id, entity_id, stat_id), value in self.repository.period_stats.items():
                period = self.repository.periods[period_id]
                if (entity_id == session["player_id"] and period["kind"] == kind
                        and (period["ended_at"] is None or period["ended_at"] >= session["connected_at"])
                        and (session["disconnected_at"] is None or period["started_at"] <= session["disconnected_at"])):
                    one = gains.setdefault(session["id"], {})
                    one[stat_id] = one.get(stat_id, 0.0) + float(value)
        return gains

    def sessions_scopes(self, session_ids: Collection[int], kind: str) -> dict[int, list[dict]]:
        names = self._entity_ids()
        scopes: dict[int, list[dict]] = {}
        for session in self.repository.sessions.values():
            if session["id"] not in session_ids:
                continue
            for period_id, period in sorted(self.repository.periods.items(), key=lambda one: (one[1]["started_at"], one[0])):
                if (period["kind"] != kind or period["scope_entity_id"] is None
                        or (period_id, session["player_id"]) not in self.repository.period_players
                        or (period["ended_at"] is not None and period["ended_at"] <= session["connected_at"])
                        or (session["disconnected_at"] is not None and period["started_at"] > session["disconnected_at"])):
                    continue
                type_id, name = names[period["scope_entity_id"]]
                found = scopes.setdefault(session["id"], [])
                if {"target_name": name, "type_id": type_id} not in found:
                    found.append({"target_name": name, "type_id": type_id})
        return scopes

    def _stat_changes(self, server_id: int, player_id: Any, stat_id: int) -> list[dict]:
        ids = _ids(player_id)
        return [row for row in self.repository.stat_changes
                if row["server_id"] == int(server_id) and row["entity_id"] in ids and row["stat_id"] == int(stat_id)]

    @staticmethod
    def _searched(row: dict, since: Any, until: Any, direction: str | None, period_ids: Any = None) -> bool:
        return ((since is None or row["changed_at"] >= since) and (until is None or row["changed_at"] < until)
                and (period_ids is None or row["period_id"] in period_ids)
                and (direction != "gained" or row["delta"] > 0) and (direction != "lost" or row["delta"] < 0))

    def player_stat_changes(self, server_id: int, player_id: int, stat_id: int, limit: int = 50, offset: int = 0,
                            reason: str | None = None, with_total: bool = True, *, since: Any = None,
                            until: Any = None, direction: str | None = None, period_ids: Any = None,
                            order: str = "newest") -> tuple[list[dict], int]:
        rows = [dict(row) for row in self._stat_changes(server_id, player_id, stat_id)
                if (not reason or row["reason"] == reason)
                and self._searched(row, since, until, direction, period_ids)]
        rows.sort(key=lambda row: (row["changed_at"], row["id"]), reverse=order != "oldest")
        if order == "gained":
            rows.sort(key=lambda row: -row["delta"])
        elif order == "lost":
            rows.sort(key=lambda row: row["delta"])
        return rows[offset:offset + limit], len(rows) if with_total else 0

    def periods_by_ids(self, ids: Collection[int]) -> dict[int, dict]:
        wanted = {int(one) for one in ids if one is not None}
        return {pid: {"id": pid, "kind": period.get("kind"), "parent_id": period.get("parent_id"),
                      "started_at": period.get("started_at"), "ended_at": period.get("ended_at"),
                      "scope_target_name": None}
                for pid, period in self.repository.periods.items() if pid in wanted}

    def period_family_ids(self, period_id: Any) -> list[int]:
        found = [int(period_id)] if isinstance(period_id, int) else [int(one) for one in period_id]
        for one in found:
            found += [pid for pid, period in self.repository.periods.items() if period.get("parent_id") == one]
        return found

    def stat_change_ranking(self, server_id: int, stat_id: int, reason: str | None, type_id: int, order: str = "total",
                            limit: int = 50, offset: int = 0, entity_ids: Any = None,
                            exclude_hidden_players: bool = True, since: Any = None,
                            until: Any = None, period_ids: Any = None) -> tuple[list[dict], int]:
        if order not in ("total", "gained", "lost", "changes"):
            raise ValueError(f"Cannot rank by {order!r}")
        names = self._entity_ids()
        wanted = None if entity_ids is None else {int(one) for one in entity_ids}
        totals: dict[int, dict] = {}
        for row in self.repository.stat_changes:
            if (row["server_id"], row["stat_id"]) != (int(server_id), int(stat_id)) or (reason is not None
                                                                                  and row["reason"] != reason):
                continue
            if not self._searched(row, since, until, None, period_ids):
                continue
            entity_id = row["entity_id"]
            if names.get(entity_id, (None, None))[0] != int(type_id) or (wanted is not None and entity_id not in wanted):
                continue
            profile = self.repository.players.get(entity_id) or {}
            if exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile")):
                continue
            entry = totals.setdefault(entity_id, {"entity_id": entity_id, "total": 0.0, "gained": 0.0, "lost": 0.0,
                                                  "changes": 0})
            entry["total"] += row["delta"]
            entry["changes"] += 1
            entry["gained" if row["delta"] > 0 else "lost"] += abs(row["delta"])
        rows = sorted(totals.values(), key=lambda entry: (-entry[order], entry["entity_id"]))
        return rows[offset:offset + limit], len(rows)

    def player_stat_change_reasons(self, server_id: int, player_id: int, stat_id: int, *, since: Any = None,
                                   until: Any = None, direction: str | None = None,
                                   period_ids: Any = None) -> list[dict]:
        totals: dict[str, dict] = {}
        for row in self._stat_changes(server_id, player_id, stat_id):
            if not self._searched(row, since, until, direction, period_ids):
                continue
            entry = totals.setdefault(row["reason"], {"reason": row["reason"], "total": 0.0, "changes": 0,
                                                      "gained": 0.0, "lost": 0.0})
            entry["total"] += row["delta"]
            entry["changes"] += 1
            entry["gained" if row["delta"] > 0 else "lost"] += abs(row["delta"])
        return sorted(totals.values(), key=lambda entry: -entry["total"])

    def count_player_sessions(self, player_id: int) -> int:
        return sum(1 for session in self.repository.sessions.values() if session["player_id"] == int(player_id))

    def player_changes(self, player_id: int, key: str | None = None, limit: int = 50) -> list[dict]:
        return [{"changed_key": changed_key, "changed_value": value, "first_seen": utcnow(),
                 "last_seen": utcnow(), "times_used": times}
                for (entity_id, changed_key, value), times in self.repository.changes.items()
                if entity_id == int(player_id) and (key is None or changed_key == key)][:limit]

    def player_playtime_seconds(self, player_id: int) -> dict[str, int]:
        totals: dict[str, int] = {}
        for session in self.repository.sessions.values():
            if session["player_id"] != int(player_id):
                continue
            for key, value in (session.get("session_seconds") or {}).items():
                totals[key] = totals.get(key, 0) + int(value)
        return totals

    def _stat_held(self, entity_id: int, stat_filter: Any) -> bool:
        """Like the SQL's _stat_filter_clause: the entity's stored value of the stat compares to the value."""
        stat_id, column, op, value = stat_filter
        held = (self.repository.stat_values.get((entity_id, int(stat_id))) or {}).get(column)
        if held is None:
            return False
        return {"==": held == value, "!=": held != value, ">": held > value, ">=": held >= value,
                "<": held < value, "<=": held <= value}[op]

    def holders_playtime(self, info_id: int, value: str) -> int:
        holders = {eid for (eid, iid), held in self.repository.info_values.items()
                   if iid == int(info_id) and held == str(value)}
        return sum(int((session.get("session_seconds") or {}).get("total") or 0)
                   for session in self.repository.sessions.values() if int(session["player_id"]) in holders)

    def players_day_activity(self, player_ids: Collection[int], start, end) -> dict[int, dict[str, int]]:
        wanted = {int(one) for one in player_ids}
        rows = [{"player_id": session["player_id"], "connected_at": session.get("connected_at"),
                 "disconnected_at": session.get("disconnected_at"),
                 "total": (session.get("session_seconds") or {}).get("total") or 0,
                 "active": (session.get("session_seconds") or {}).get("active") or 0}
                for session in self.repository.sessions.values() if int(session["player_id"]) in wanted]
        return day_activity(rows, start, end)

    def players_active_since(self, player_ids: Collection[int], since) -> dict[int, int]:
        wanted = {int(one) for one in player_ids}
        out: dict[int, int] = {}
        for session in self.repository.sessions.values():
            player_id = int(session["player_id"])
            connected = session.get("connected_at")
            if player_id in wanted and connected is not None and connected >= since:
                out[player_id] = out.get(player_id, 0) + int((session.get("session_seconds") or {}).get("active") or 0)
        return out

    def holders_active_since(self, info_id: int, values: Collection[str], since) -> dict[str, int]:
        wanted = {str(one) for one in values}
        holders = {eid: str(value) for (eid, iid), value in self.repository.info_values.items()
                   if iid == int(info_id) and str(value) in wanted}
        out: dict[str, int] = {}
        for session in self.repository.sessions.values():
            holder = holders.get(int(session["player_id"]))
            connected = session.get("connected_at")
            if holder is not None and connected is not None and connected >= since:
                out[holder] = out.get(holder, 0) + int((session.get("session_seconds") or {}).get("active") or 0)
        return out

    def player_activity(self, player_id: int, days: int = 14) -> list[dict[str, Any]]:
        """One player's seconds per day, oldest first, the quiet days included (WebRepository.player_activity)."""
        days = max(1, int(days))
        today = utcnow().date()
        buckets = {today - timedelta(days=offset): 0 for offset in range(days)}
        for session in self.repository.sessions.values():
            started = session.get("connected_at")
            if int(session["player_id"]) != int(player_id) or started is None or not session.get("session_seconds"):
                continue
            day = started.date() if hasattr(started, "date") else None
            if day in buckets:
                buckets[day] += int((session.get("session_seconds") or {}).get("total") or 0)
        return [{"day": day.isoformat(), "seconds": seconds} for day, seconds in sorted(buckets.items())]

    def players_activity(self, player_ids: Collection[int], days: int = 14) -> dict[int, dict[str, int]]:
        since = utcnow() - timedelta(days=int(days))
        wanted = {int(one) for one in player_ids}
        out: dict[int, dict[str, Any]] = {}
        for session in self.repository.sessions.values():
            player_id = int(session["player_id"])
            if player_id not in wanted:
                continue
            entry = out.setdefault(player_id, {"playtime": 0, "active_playtime": 0, "days": set()})
            entry["playtime"] += int((session.get("session_seconds") or {}).get("total") or 0)
            entry["active_playtime"] += int((session.get("session_seconds") or {}).get("active") or 0)
            connected = session.get("connected_at")
            if connected is not None and connected >= since and session.get("identified_by") is None:
                entry["days"].add(connected.date())
        return {player_id: {"playtime": entry["playtime"], "active_playtime": entry["active_playtime"],
                            "active_days": len(entry["days"])}
                for player_id, entry in out.items()}

    def players_playtimes(self, player_type_id: int) -> list[dict]:
        ids = [eid for (type_id, _target), eid in self.repository.entities.items() if type_id == player_type_id]
        played = self.players_activity(ids)
        return [{"id": eid, **{key: (played.get(eid) or {}).get(key, 0) for key in ("playtime", "active_playtime")}}
                for eid in ids]

    def online_players(self, server_id: int) -> list[dict]:
        names = self._entity_ids()
        return [{"target_name": names.get(session["player_id"], (0, ""))[1],
                 **{key: (self.repository.players.get(session["player_id"]) or {}).get(key)
                    for key in ("current_name", "hide_rank", "hide_profile")},
                 "connected_at": session["connected_at"], "state": session.get("state", "active"),
                 "last_seen": session.get("last_seen")}
                for session in self.repository.sessions.values()
                if session["server_id"] == int(server_id) and session.get("disconnected_at") is None]

    def activity(self, server_id: int, days: int = 14) -> list[dict]:
        since = (utcnow() - timedelta(days=int(days))).date()
        by_day: dict[Any, list[int]] = {}
        for session in self.repository.sessions.values():
            if session["connected_at"].date() >= since:
                by_day.setdefault(session["connected_at"].date(), []).append(session["player_id"])
        return [{"day": day, "sessions": len(players), "players": len(set(players))} for day, players in sorted(by_day.items())]

    # ---- listing values, trends and charts ---------------------------------------------------
    def stat_values_for(self, entity_ids: Collection[int], stat_ids: Collection[int]) -> dict[int, dict[int, dict]]:
        wanted_entities = {int(entity_id) for entity_id in entity_ids}
        wanted_stats = {int(stat_id) for stat_id in stat_ids}
        values: dict[int, dict[int, dict]] = {}
        for (entity_id, stat_id), row in self.repository.stat_values.items():
            if entity_id in wanted_entities and stat_id in wanted_stats:
                values.setdefault(entity_id, {})[stat_id] = dict(row, updated_at=None)
        return values

    def stat_trends(self, server_id: int, entity_ids: Collection[int], stat_ids: Collection[int],
                    since: Any, kind: str) -> dict[int, dict[int, float]]:
        wanted_entities = {int(entity_id) for entity_id in entity_ids}
        wanted_stats = {int(stat_id) for stat_id in stat_ids}
        trends: dict[int, dict[int, float]] = {}
        for (period_id, entity_id, stat_id), value in self.repository.period_stats.items():
            period = self.repository.periods.get(period_id) or {}
            started = period.get("started_at")
            # one kind only, exactly like the SQL: the kinds overlap, so summing them all counts a change twice
            if period.get("server_id") != int(server_id) or period.get("kind") != kind:
                continue
            if since is not None and started is not None and started < since:
                continue
            if entity_id in wanted_entities and stat_id in wanted_stats:
                bucket = trends.setdefault(entity_id, {})
                bucket[stat_id] = bucket.get(stat_id, 0.0) + float(value)
        return trends

    def session_stat_trends(self, server_id: int, player_ids: Collection[int], stat_ids: Collection[int],
                            kind: str) -> dict[int, dict[int, float]]:
        wanted_stats = {int(stat_id) for stat_id in stat_ids}
        now = utcnow()
        # the latest session of each wanted player, by id (the SQL picks MAX(id) for the same reason)
        latest: dict[int, dict] = {}
        for session in self.repository.sessions.values():
            player_id = int(session["player_id"])
            if session.get("server_id") != int(server_id) or player_id not in {int(pid) for pid in player_ids}:
                continue
            if player_id not in latest or int(session["id"]) > int(latest[player_id]["id"]):
                latest[player_id] = session

        trends: dict[int, dict[int, float]] = {}
        for (period_id, entity_id, stat_id), value in self.repository.period_stats.items():
            session = latest.get(int(entity_id))
            if session is None or stat_id not in wanted_stats:
                continue
            period = self.repository.periods.get(period_id) or {}
            if period.get("server_id") != int(server_id) or period.get("kind") != kind:
                continue
            started, ended = period.get("started_at"), period.get("ended_at") or now
            connected = session.get("connected_at")
            left = session.get("disconnected_at") or now
            if started is not None and connected is not None and not (ended >= connected and started <= left):
                continue
            bucket = trends.setdefault(int(entity_id), {})
            bucket[stat_id] = bucket.get(stat_id, 0.0) + float(value)
        return trends

    def period_player_counts(self, server_id: int, kind: str, limit: int = 30, mode: str = "all") -> list[dict]:
        rows = []
        for period in self.repository.periods.values():
            if period.get("server_id") != int(server_id) or period.get("kind") != kind:
                continue
            if mode == "all":
                players = sum(1 for (pid, _) in self.repository.period_players if pid == period["id"])
            else:
                # like the SQL: the sessions open at its start, or at its end (now, while it is open)
                start = mode == "start"
                moment = period["started_at"] if start else (period.get("ended_at") or utcnow())
                players = len({s["player_id"] for s in self.repository.sessions.values()
                               if s["server_id"] == int(server_id) and s["connected_at"] <= moment
                               and (s.get("disconnected_at") is None
                                    or (s["disconnected_at"] > moment if start else s["disconnected_at"] >= moment))})
            rows.append({**period, "scope_target_name": None, "data": period.get("data") or {}, "players": players})
        rows.sort(key=lambda row: row["id"])
        return rows[-int(limit):]

    def players_tracked(self, server_ids) -> int:
        return len(self.repository.players) if list(server_ids) else 0

    def activity_since(self, server_ids, hours: int = 24) -> dict[str, int]:
        if not list(server_ids):
            return {"sessions": 0, "players": 0, "playtime": 0}
        since = utcnow() - timedelta(hours=int(hours))
        # what the SQL asks: still open, or ended inside the window (one that started in it ended in it too)
        found = [s for s in self.repository.sessions.values()
                 if s.get("disconnected_at") is None or s["disconnected_at"] >= since]
        return {"sessions": len(found), "players": len({s["player_id"] for s in found}),
                "playtime": sum(int((s.get("session_seconds") or {}).get("total") or 0) for s in found)}

    def stat_changes_since(self, server_id: int, kind: str, stat_ids, hours: int = 24) -> dict[int, float]:
        since = utcnow() - timedelta(hours=int(hours))
        wanted = {int(one) for one in stat_ids}
        periods = {pid for pid, p in self.repository.periods.items()
                   if p["kind"] == kind and (p["ended_at"] is None or p["ended_at"] >= since)}
        totals: dict[int, float] = {}
        for (period_id, _entity, stat_id), value in self.repository.period_stats.items():
            if period_id in periods and stat_id in wanted:
                totals[stat_id] = totals.get(stat_id, 0.0) + float(value)
        return totals

    def new_players_count(self, server_ids, hours: int = 24) -> int:
        # like new_players_per_hour here: the in-memory repository keeps one server's worth of rows, so there
        # is nothing to filter by server_id
        if not list(server_ids):
            return 0
        cutoff = utcnow() - timedelta(hours=int(hours))
        return sum(1 for profile in self.repository.players.values()
                   if profile.get("first_joined") is not None and profile["first_joined"] >= cutoff)

    def new_players_per_hour(self, server_id: int, hours: int = 24) -> list[dict]:
        counts: dict[str, int] = {}
        for profile in self.repository.players.values():
            joined = profile.get("first_joined")
            if joined is None:
                continue
            # a DATETIME cut to the hour, like the MySQL query answers (#260)
            key = joined.replace(minute=0, second=0, microsecond=0)
            counts[key] = counts.get(key, 0) + 1
        return [{"hour": hour, "players": players} for hour, players in sorted(counts.items())]

    def entity_periods(self, server_id: int, entity_id: Any, kind: str, limit: int = 30) -> list[dict]:
        ids = _ids(entity_id)
        played = {period_id for (period_id, player_id) in self.repository.period_players if player_id in ids}
        played |= {period_id for (period_id, row_entity, _stat) in self.repository.period_stats if row_entity in ids}
        rows = [{**period, "data": period.get("data") or {}, "scope_target_name": None}
                for period in self.repository.periods.values()
                if period.get("server_id") == int(server_id) and period.get("kind") == kind
                and period["id"] in played]
        rows.sort(key=lambda row: row["id"], reverse=True)
        return rows[:int(limit)]

    def entity_period_stats(self, entity_id: Any, period_ids: Collection[int]) -> list[dict]:
        wanted = {int(period_id) for period_id in period_ids}
        ids = _ids(entity_id)
        summed: dict[tuple[int, int], float] = {}
        for (period_id, row_entity, stat_id), value in self.repository.period_stats.items():
            if row_entity in ids and period_id in wanted:
                summed[(period_id, stat_id)] = summed.get((period_id, stat_id), 0) + value
        return [{"period_id": period_id, "stat_id": stat_id, "value": value, "start_value": None, "end_value": None}
                for (period_id, stat_id), value in summed.items()]

    def group_ranked(self, info_id: int, value: str, exclude_hidden_players: bool = True, rules: Any = None) -> list[dict]:
        names, rows = self._entity_ids(), []
        for entity_id in self.info_holder_ids(info_id, value):
            profile = self.repository.players.get(entity_id) or {}
            if self._ruled_out(entity_id, rules) or (
                    exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile"))):
                continue
            rows.append({"id": entity_id, "target_name": names[entity_id][1], "current_name": profile.get("current_name"),
                         "data": self.repository.entity_data.get(entity_id) or {}})
        return rows

    def group_best(self, info_id: int, value: str, stat_ids: Collection[int], limit: int = 3,
                   exclude_hidden_players: bool = True, rules: Any = None) -> dict[int, list[dict]]:
        best: dict[int, list[dict]] = {}
        for member in self.group_ranked(info_id, value, exclude_hidden_players, rules):
            for stat_id in stat_ids:
                row = self.repository.stat_values.get((member["id"], int(stat_id))) or {}
                held = row.get("value_int") if row.get("value_int") is not None else row.get("value_real")
                if held is not None and held > 0:
                    best.setdefault(int(stat_id), []).append({**member, "stat_id": stat_id, "value": held})
        for rows in best.values():
            rows.sort(key=lambda row: (-row["value"], row["id"]))
            rows[:] = [{**row, "place": place} for place, row in enumerate(rows[:limit], start=1)]
        return best

    def entity_scopes(self, server_id: int, entity_id: Any, kind: str, since: Any, players: bool) -> list[dict]:
        ids, names, rows = _ids(entity_id), self._entity_ids(), []
        for period in sorted(self.repository.periods.values(), key=lambda one: (one["started_at"], one["id"])):
            if (period["server_id"] != int(server_id) or period["kind"] != kind or period["scope_entity_id"] is None
                    or (period["ended_at"] is not None and period["ended_at"] <= since)):
                continue
            active = None
            if players:
                here = [player for (pid, player) in self.repository.period_players if pid == period["id"] and player in ids]
                known = [seconds for one in here
                         if (seconds := self.repository.period_active.get((period["id"], one))) is not None]
                active = sum(known) if known else None
            else:
                here = period["scope_entity_id"] in ids or any(
                    pid == period["id"] and entity in ids for (pid, entity, _stat) in self.repository.period_stats)
            if here:
                type_id, name = names[period["scope_entity_id"]]
                rows.append({"id": period["id"], "started_at": period["started_at"], "ended_at": period["ended_at"],
                             "scope_id": period["scope_entity_id"], "target_name": name, "type_id": type_id,
                             "active_seconds": active})
        return rows

    def period_ranking(self, period_ids: Collection[int], stat_id: int, type_id: int, limit: int = 50,
                       offset: int = 0, exclude_hidden_players: bool = True,
                       search: str | None = None, info_id: int | None = None,
                       info_value: str | None = None, rules: Any = None, who: str = "moved",
                       descending: bool = True) -> tuple[list[dict], int]:
        wanted = {int(period_id) for period_id in period_ids}
        names = self._entity_ids()
        gained: dict[int, float] = {}
        for (period_id, entity_id, row_stat), value in self.repository.period_stats.items():
            if period_id in wanted and row_stat == int(stat_id):
                gained[entity_id] = gained.get(entity_id, 0.0) + float(value)
        if who != "moved":
            for period_id, player_id in self.repository.period_players:
                if period_id in wanted:
                    gained.setdefault(player_id, 0.0)
        rows = []
        for entity_id, value in gained.items():
            if who == "unchanged" and value:
                continue
            row_type, target_name = names.get(entity_id, (None, None))
            if row_type != int(type_id) or self._ruled_out(entity_id, rules):
                continue
            profile = self.repository.players.get(entity_id) or {}
            if exclude_hidden_players and (profile.get("hide_rank") or profile.get("hide_profile")):
                continue
            if search and search.lower() not in target_name.lower() and search.lower() not in str(
                    profile.get("current_name", "")).lower() and target_name != search_steam64(search):
                continue
            if info_id is not None and info_value is not None:
                stored = self.repository.info_values.get((entity_id, int(info_id)))
                if stored is None or str(stored) != str(info_value):
                    continue
            rows.append({"id": entity_id, "target_name": target_name,
                         "data": dict(self.repository.entity_data.get(entity_id) or {}),
                         "current_name": profile.get("current_name"), "last_seen": profile.get("last_seen"),
                         "first_joined": profile.get("first_joined"), "current_ip": profile.get("current_ip"),
                         "hide_rank": bool(profile.get("hide_rank")), "hide_profile": bool(profile.get("hide_profile")),
                         "value": value})
        rows.sort(key=lambda row: (-row["value"] if descending else row["value"], row["id"]))
        return rows if limit is None else rows[offset:offset + limit], len(rows)

    def period_gains_for(self, period_ids: Collection[int], entity_ids: Collection[int],
                         stat_ids: Collection[int]) -> dict[int, dict[int, float]]:
        periods = {int(value) for value in period_ids}
        entities = {int(value) for value in entity_ids}
        stats = {int(value) for value in stat_ids}
        gains: dict[int, dict[int, float]] = {}
        for (period_id, entity_id, stat_id), value in self.repository.period_stats.items():
            if period_id in periods and entity_id in entities and stat_id in stats:
                per_entity = gains.setdefault(entity_id, {})
                per_entity[stat_id] = per_entity.get(stat_id, 0.0) + float(value)
        return gains

    def entity_history_kinds(self, entity_id: Any, stat_ids: Collection[int],
                             server_id: int | None = None) -> dict[str, int]:
        wanted = {int(stat_id) for stat_id in stat_ids}
        ids = _ids(entity_id)
        counts: dict[str, int] = {}
        for (period_id, row_entity, stat_id), _value in self.repository.period_stats.items():
            if row_entity not in ids or stat_id not in wanted:
                continue
            period = self.repository.periods.get(period_id) or {}
            if server_id is not None and period.get("server_id") not in (None, int(server_id)):
                continue
            kind = period.get("kind")
            if kind:
                counts[kind] = counts.get(kind, 0) + 1
        if not isinstance(entity_id, int):
            return {kind: 1 for kind in counts}          # a group: whether its members have a row, like the SQL
        return counts

    def entity_stat_history(self, entity_id: Any, stat_ids: Collection[int], kind: str,
                            limit: int = 30, server_id: int | None = None) -> list[dict]:
        wanted = {int(stat_id) for stat_id in stat_ids}
        ids = _ids(entity_id)
        summed: dict[tuple[int, int], dict] = {}
        for (period_id, row_entity, stat_id), value in self.repository.period_stats.items():
            period = self.repository.periods.get(period_id) or {}
            if row_entity not in ids or stat_id not in wanted or period.get("kind") != kind:
                continue
            if server_id is not None and period.get("server_id") not in (None, int(server_id)):
                continue
            entry = summed.setdefault((period_id, stat_id), {
                "stat_id": stat_id, "value": 0, "start_value": None, "end_value": None,
                "period_id": period_id, "started_at": period.get("started_at"),
                "ended_at": period.get("ended_at"), "scope_target_name": None})
            entry["value"] += value
        rows = list(summed.values())
        rows.sort(key=lambda row: row["period_id"])
        return rows[-int(limit) * max(1, len(wanted)):]

    # ---- periods, awards, events ------------------------------------------------------------
    def list_periods(self, server_id: int, kind: str | None = None, only_closed: bool = False, limit: int = 50,
                     offset: int = 0, only_open: bool = False, since: Any = None, until: Any = None,
                     parent_id: int | None = None, roots_only: bool = False,
                     scope: str | None = None) -> tuple[list[dict], int]:
        rows = []
        for period in self.repository.periods.values():
            if period.get("server_id") != int(server_id) or (kind and period["kind"] != kind):
                continue
            if parent_id is not None and period.get("parent_id") != int(parent_id):
                continue
            if scope and self._scope_name(period) != scope:
                continue
            if parent_id is None and roots_only and period.get("parent_id") is not None:
                continue
            if only_closed and period.get("ended_at") is None:
                continue
            if only_open and period.get("ended_at") is not None:
                continue
            started = period.get("started_at")
            if since is not None and started is not None and started < since:
                continue
            if until is not None and started is not None and started > until:
                continue
            rows.append({**period, "scope_target_name": self._scope_name(period), "players_count": 0, "awards_count": 0,
                         "children_count": sum(1 for other in self.repository.periods.values()
                                               if other.get("parent_id") == period["id"]),
                         "data": period.get("data") or {}})
        rows.sort(key=lambda row: row["id"], reverse=True)
        return rows[offset:offset + limit], len(rows)

    def _scope_name(self, period: dict) -> str | None:
        names = {eid: target for (_, target), eid in self.repository.entities.items()}
        return names.get(period.get("scope_entity_id"))

    def period_scopes(self, server_id: int, kind: str, search: str | None = None, limit: int = 200) -> list[dict]:
        found: dict[str, dict] = {}
        for period in self.repository.periods.values():
            if period.get("server_id") != int(server_id) or period["kind"] != kind:
                continue
            name = self._scope_name(period)
            if name is None or (search and search.lower() not in name.lower()):
                continue
            entry = found.setdefault(name, {"target_name": name, "periods": 0, "last_started_at": None})
            entry["periods"] += 1
            started = period.get("started_at")
            if started is not None and (entry["last_started_at"] is None or started > entry["last_started_at"]):
                entry["last_started_at"] = started
        rows = sorted(found.values(), key=lambda row: (row["last_started_at"] is not None, row["last_started_at"]),
                      reverse=True)
        return rows[:limit]

    def scope_periods(self, server_id: int, kind: str, scope: str, limit: int = 1000) -> list[dict]:
        rows = [{"id": period["id"], "started_at": period.get("started_at"), "ended_at": period.get("ended_at")}
                for period in self.repository.periods.values()
                if period.get("server_id") == int(server_id) and period["kind"] == kind
                and self._scope_name(period) == scope]
        rows.sort(key=lambda row: row["id"], reverse=True)
        return rows[:limit]

    def get_period(self, period_id: int) -> dict | None:
        period = self.repository.periods.get(int(period_id))
        if period is None:
            return None
        return {**period, "server_id": period.get("server_id", 1), "scope_target_name": self._scope_name(period),
                "data": period.get("data") or {}}

    def period_stats(self, period_id: int, stat_ids: list[int] | None = None, limit: int = 200,
                     type_id: int | None = None, exclude_hidden_players: bool = False,
                     per_stat: int | None = None) -> list[dict]:
        names = self._entity_ids()
        rows = []
        for (pid, entity_id, sid), value in self.repository.period_stats.items():
            if pid != int(period_id) or (stat_ids and sid not in {int(i) for i in stat_ids}):
                continue
            if exclude_hidden_players and self._is_hidden(entity_id):
                continue
            row_type_id, target_name = names.get(entity_id, (None, None))
            if type_id is not None and row_type_id != int(type_id):
                continue
            type_id_value = row_type_id
            rows.append({"entity_id": entity_id, "stat_id": sid, "value": value, "start_value": None,
                         "end_value": None, "target_name": target_name, "type_id": type_id_value,
                         "entity_data": self._data_of(entity_id),
                         "current_name": (self.repository.players.get(entity_id) or {}).get("current_name")})
        rows.sort(key=lambda row: row["value"], reverse=True)
        if per_stat is None:
            return rows[:limit]
        by_stat: dict[int, list[dict]] = {}
        for row in rows:
            by_stat.setdefault(row["stat_id"], []).append(row)
        return [{**row, "stat_count": len(by_stat[row["stat_id"]]),
                 "stat_total": sum(one["value"] for one in by_stat[row["stat_id"]])}
                for row in rows if any(row is one for one in by_stat[row["stat_id"]][:per_stat])]

    def period_active_seconds(self, period_id: int, player_ids: Collection[int]) -> dict[int, int]:
        return {player: seconds for (pid, player), seconds in self.repository.period_active.items()
                if pid == period_id and player in player_ids and seconds is not None}

    def player_scope_periods(self, server_id: int, kind: str, scope_entity_id: int, player_id: int, limit: int = 10,
                             offset: int = 0) -> tuple[list[dict], int]:
        rows = [{"id": period["id"], "started_at": period["started_at"], "ended_at": period["ended_at"],
                 "data": period.get("data") or {},
                 "active_seconds": self.repository.period_active.get((period["id"], player_id))}
                for period in self.repository.periods.values()
                if period["server_id"] == server_id and period["kind"] == kind
                and period["scope_entity_id"] == scope_entity_id
                and (period["id"], player_id) in self.repository.period_players]
        rows.sort(key=lambda row: (row["started_at"], row["id"]), reverse=True)
        return rows[offset:offset + limit], len(rows)

    def _awards_not_of(self, type_ids: Any) -> list[tuple]:
        """The awards without the ones entities of those types won (repository._not_won_by)."""
        names, hidden = self._entity_ids(), {int(type_id) for type_id in type_ids}
        return [award for award in self.repository.awards if names.get(award[2], (None, None))[0] not in hidden]

    def latest_award_podiums(self, server_id: int, periods: int = 1, exclude_types: Any = ()) -> list[dict]:
        names = self._entity_ids()
        awards = self._awards_not_of(exclude_types)
        # award_key -> its period ids, newest first: the DENSE_RANK window, by hand
        by_key: dict[str, list[int]] = {}
        for period_id, key, _entity, _rank, _value in awards:
            period = self.repository.periods.get(period_id) or {}
            if period.get("server_id") != int(server_id):
                continue
            if period_id not in by_key.setdefault(key, []):
                by_key[key].append(period_id)
        recency = {key: {period_id: index + 1 for index, period_id in enumerate(sorted(ids, reverse=True))}
                   for key, ids in by_key.items()}

        rows = []
        for period_id, key, entity_id, rank, value in awards:
            place = recency.get(key, {}).get(period_id)
            if place is None or place > int(periods):
                continue
            period = self.repository.periods.get(period_id) or {}
            type_id, target_name = names.get(entity_id, (None, None))
            rows.append({"award_key": key, "rank_position": rank, "value": value, "entity_id": entity_id,
                         "target_name": target_name, "type_id": type_id, "data": {}, **self._profile_of(entity_id),
                         "period_id": period_id, "kind": period.get("kind"),
                         "started_at": period.get("started_at"), "ended_at": period.get("ended_at"),
                         "scope_target_name": names.get(period.get("scope_entity_id"), (None, None))[1],
                         "recency": place})
        rows.sort(key=lambda row: (row["award_key"], row["recency"], row["rank_position"]))
        return rows

    # ---- the period and award editor --------------------------------------------------------
    def save_period_type(self, server_id: int, fields: Any) -> None:
        row = {"server_id": int(server_id), **dict(fields)}
        kept = [entry for entry in self.repository.period_types
                if not (entry.get("server_id") == int(server_id) and entry.get("kind") == fields["kind"])]
        self.repository.period_types[:] = [*kept, row]

    def delete_period_type(self, server_id: int, kind: str) -> int:
        self.repository.award_defs[:] = [
            row for row in self.repository.award_defs
            if not (row.get("server_id") == int(server_id) and row.get("period_kind") == kind)]
        before = len(self.repository.period_types)
        self.repository.period_types[:] = [
            row for row in self.repository.period_types
            if not (row.get("server_id") == int(server_id) and row.get("kind") == kind)]
        return before - len(self.repository.period_types)

    def count_periods_of_kind(self, server_id: int, kind: str) -> int:
        return sum(1 for period in self.repository.periods.values()
                   if period.get("server_id") == int(server_id) and period.get("kind") == kind)

    def save_award_definition(self, server_id: int, entity_type_id: int, fields: Any) -> None:
        # the stored row names the entity type by its code, the way load_award_definitions returns it; the id
        # is what the real table's foreign key needs and it travels with the code in the same fields
        sent = dict(fields)
        row = {"server_id": int(server_id), **sent}
        row.pop("entity_type", None)
        kept = [entry for entry in self.repository.award_defs
                if not (entry.get("server_id") == int(server_id)
                        and entry.get("period_kind") == sent["period_kind"]
                        and entry.get("award_key") == sent["award_key"]
                        and (entry.get("scope_target") or "") == (sent.get("scope_target") or ""))]
        self.repository.award_defs[:] = [*kept, row]

    def delete_award_definition(self, server_id: int, period_kind: str, award_key: str, scope_target: str) -> int:
        before = len(self.repository.award_defs)
        self.repository.award_defs[:] = [
            row for row in self.repository.award_defs
            if not (row.get("server_id") == int(server_id) and row.get("period_kind") == period_kind
                    and row.get("award_key") == award_key
                    and (row.get("scope_target") or "") == scope_target)]
        return before - len(self.repository.award_defs)

    def update_award_definition(self, server_id: int, period_kind: str, award_key: str, scope_target: str,
                                fields: Any) -> int:
        changed = 0
        for row in self.repository.award_defs:
            if (row.get("server_id") == int(server_id) and row.get("period_kind") == period_kind
                    and row.get("award_key") == award_key and (row.get("scope_target") or "") == scope_target):
                row.update({key: value for key, value in fields.items()
                            if key in ("image", "display_name", "description")})
                changed += 1
        return changed

    def award_counts(self, server_id: int) -> dict[str, int]:
        counts: dict[str, int] = {}
        for period_id, key, _entity, _rank, _value in self.repository.awards:
            period = self.repository.periods.get(period_id) or {}
            if period.get("server_id") == int(server_id):
                counts[key] = counts.get(key, 0) + 1
        return counts

    def period_awards(self, period_id: int) -> list[dict]:
        names = self._entity_ids()
        return [{"award_key": award[1], "rank_position": award[3], "value": award[4], "entity_id": award[2],
                 "target_name": names.get(award[2], (0, ""))[1], "type_id": names.get(award[2], (0, ""))[0],
                 "entity_data": self._data_of(award[2]), **self._profile_of(award[2])}
                for award in self.repository.awards if award[0] == int(period_id)]

    def _award_rows(self, server_id: int, entity_id: int | None = None, award_key: str | None = None,
                    period_kind: str | None = None, scope: str | None = None, winner: str | None = None,
                    rank: int | None = None, since: Any = None, until: Any = None, period_id: int | None = None,
                    type_id: int | None = None, target: str | None = None, award_keys: Any = None,
                    exclude_hidden_players: bool = False, exclude_types: Any = (),
                    exclude_hidden_profiles: bool = False) -> list[dict]:
        """WebRepository._award_filter by hand: the rows of the award search, unordered."""
        if award_keys is not None and not award_keys:
            return []
        names = self._entity_ids()
        rows = []
        for period_id_of, key, awarded_entity, rank_position, value in self._awards_not_of(exclude_types):
            if entity_id is not None and awarded_entity != int(entity_id):
                continue
            if award_key and key != award_key:
                continue
            if award_keys is not None and key not in set(award_keys):
                continue
            if rank is not None and int(rank_position) != int(rank):
                continue
            if period_id is not None and period_id_of != int(period_id):
                continue
            period = self.repository.periods.get(period_id_of, {})
            if period.get("server_id", 1) != int(server_id):
                continue
            if period_kind and period.get("kind") != period_kind:
                continue
            scope_name = names.get(period.get("scope_entity_id"), (0, None))[1]
            if scope and scope_name != scope:
                continue
            ended = period.get("ended_at")
            if since is not None and ended is not None and ended < since:
                continue
            if until is not None and ended is not None and ended > until:
                continue
            row_type_id, target_name = names.get(awarded_entity, (0, ""))
            if type_id is not None and row_type_id != int(type_id):
                continue
            if target and target_name != target:
                continue
            player = self.repository.players.get(awarded_entity) or {}
            current_name = player.get("current_name")
            if winner and winner.lower() not in f"{current_name or ''} {target_name or ''}".lower() \
                    and target_name != search_steam64(winner):
                continue
            if exclude_hidden_players and self._is_hidden(awarded_entity):
                continue
            if exclude_hidden_profiles and player.get("hide_profile"):
                continue
            rows.append({"id": len(rows) + 1, "award_key": key, "rank_position": rank_position, "value": value,
                         "entity_id": awarded_entity, "period_id": period_id_of, "kind": period.get("kind"),
                         "started_at": period.get("started_at"), "ended_at": ended,
                         "target_name": target_name, "type_id": row_type_id, "entity_data": {},
                         **self._profile_of(awarded_entity),
                         "scope_target_name": scope_name})
        return rows

    def list_awards(self, server_id: int, entity_id: int | None = None, award_key: str | None = None,
                    limit: int = 50, offset: int = 0, period_kind: str | None = None,
                    scope: str | None = None, winner: str | None = None, rank: int | None = None,
                    since: Any = None, until: Any = None, period_id: int | None = None,
                    type_id: int | None = None, target: str | None = None, award_keys: Any = None,
                    sort: str = "newest", exclude_types: Any = (), exclude_hidden_players: bool = False,
                    exclude_hidden_profiles: bool = False, with_total: bool = True) -> tuple[list[dict], int]:
        if sort not in ("newest", "oldest", "value"):
            raise ValueError(f"Unknown award order {sort!r}")
        rows = self._award_rows(server_id, entity_id, award_key, period_kind, scope, winner, rank, since, until,
                                period_id, type_id, target, award_keys, exclude_hidden_players, exclude_types,
                                exclude_hidden_profiles)
        # the SQL's ORDER BY, by hand: the period id stands in for ended_at where a test closed two in one tick
        by_recency = lambda row: (row["ended_at"] is not None, row["ended_at"] or 0, row["period_id"])
        if sort == "oldest":
            rows.sort(key=lambda row: (by_recency(row), row["award_key"], row["rank_position"]))
        elif sort == "value":
            rows.sort(key=lambda row: (-row["value"], row["award_key"], row["rank_position"]))
        else:
            rows.sort(key=lambda row: (row["award_key"], row["rank_position"]))
            rows.sort(key=by_recency, reverse=True)
        return rows[offset:offset + limit], len(rows) if with_total else 0

    def count_awards(self, server_id: int, **search: Any) -> int:
        return len(self._award_rows(server_id, **search))

    def award_leaders(self, server_id: int, limit: int = 50, offset: int = 0, award_key: str | None = None,
                      period_kind: str | None = None, scope: str | None = None, since: Any = None,
                      until: Any = None, period_id: int | None = None, type_id: int | None = None,
                      award_keys: Any = None, exclude_hidden_players: bool = True,
                      exclude_types: Any = ()) -> tuple[list[dict], int]:
        tally: dict[int, dict] = {}
        for row in self._award_rows(server_id, award_key=award_key, period_kind=period_kind, scope=scope,
                                    since=since, until=until, period_id=period_id, type_id=type_id,
                                    award_keys=award_keys, exclude_hidden_players=exclude_hidden_players,
                                    exclude_types=exclude_types):
            entry = tally.setdefault(row["entity_id"], {
                "entity_id": row["entity_id"], "target_name": row["target_name"], "entity_data": {},
                "type_id": row["type_id"], "current_name": row["current_name"],
                "golds": 0, "silvers": 0, "bronzes": 0, "podiums": 0, "last_won": None})
            rank = int(row["rank_position"])
            entry["golds"] += rank == 1
            entry["silvers"] += rank == 2
            entry["bronzes"] += rank == 3
            entry["podiums"] += 1
            if row["ended_at"] is not None and (entry["last_won"] is None or row["ended_at"] > entry["last_won"]):
                entry["last_won"] = row["ended_at"]
        ranked = sorted(tally.values(), key=lambda entry: (-entry["golds"], -entry["silvers"], -entry["bronzes"],
                                                           -entry["podiums"], entry["entity_id"]))
        return ranked[offset:offset + limit], len(ranked)

    def award_periods(self, server_id: int, kind: str, limit: int = 5, latest_per_scope: bool = False,
                      exclude_types: Any = ()) -> list[dict]:
        names = self._entity_ids()
        counts: dict[int, tuple[int, set]] = {}
        for period_id, key, _entity, _rank, _value in self._awards_not_of(exclude_types):
            period = self.repository.periods.get(period_id, {})
            if period.get("server_id") != int(server_id) or period.get("kind") != kind:
                continue
            rows, keys = counts.get(period_id, (0, set()))
            keys.add(key)
            counts[period_id] = (rows + 1, keys)
        items = []
        for period_id, (rows, keys) in counts.items():
            period = self.repository.periods.get(period_id, {})
            scope_id = period.get("scope_entity_id")
            items.append({"id": period_id, "kind": period.get("kind"), "started_at": period.get("started_at"),
                          "ended_at": period.get("ended_at"), "scope_entity_id": scope_id,
                          "scope_target_name": names.get(scope_id, (0, None))[1],
                          "scope_data": {}, "scope_type_id": names.get(scope_id, (None, None))[0],
                          "awards_count": rows, "awards": len(keys)})
        items.sort(key=lambda row: (row["ended_at"] is None, row["ended_at"] or 0, row["id"]), reverse=True)
        if latest_per_scope:                     # the newest period of each scope, the scopeless ones dropped
            seen = set()
            kept = []
            for row in items:
                scope_id = row["scope_entity_id"]
                if scope_id is None or scope_id in seen:
                    continue
                seen.add(scope_id)
                kept.append(row)
            items = kept
        return items[:int(limit)]

    def awards_of_periods(self, period_ids, award_key: str | None = None) -> list[dict]:
        wanted = {int(period_id) for period_id in period_ids}
        names = self._entity_ids()
        rows = []
        for period_id, key, awarded_entity, rank_position, value in self.repository.awards:
            if period_id not in wanted or (award_key is not None and key != award_key):
                continue
            period = self.repository.periods.get(period_id, {})
            type_id, target_name = names.get(awarded_entity, (0, ""))
            rows.append({"id": len(rows) + 1, "award_key": key, "rank_position": rank_position, "value": value,
                         "entity_id": awarded_entity, "period_id": period_id, "kind": period.get("kind"),
                         "started_at": period.get("started_at"), "ended_at": period.get("ended_at"),
                         "target_name": target_name, "type_id": type_id, "entity_data": {},
                         **self._profile_of(awarded_entity),
                         "scope_target_name": names.get(period.get("scope_entity_id"), (0, None))[1]})
        rows.sort(key=lambda row: (-int(row["period_id"]), row["award_key"], row["rank_position"]))
        return rows

    def award_history_periods(self, server_id: int, award_key: str, limit: int = 20, offset: int = 0,
                              exclude_types: Any = ()) -> tuple[list[dict], int]:
        names = self._entity_ids()
        counts: dict[int, int] = {}
        for period_id, key, _entity, _rank, _value in self._awards_not_of(exclude_types):
            period = self.repository.periods.get(period_id, {})
            if period.get("server_id") != int(server_id) or key != award_key:
                continue
            counts[period_id] = counts.get(period_id, 0) + 1
        items = []
        for period_id, rows in counts.items():
            period = self.repository.periods.get(period_id, {})
            scope_id = period.get("scope_entity_id")
            items.append({"id": period_id, "kind": period.get("kind"), "started_at": period.get("started_at"),
                          "ended_at": period.get("ended_at"), "scope_entity_id": scope_id,
                          "scope_target_name": names.get(scope_id, (0, None))[1],
                          "scope_data": {}, "scope_type_id": names.get(scope_id, (None, None))[0],
                          "awards_count": rows})
        items.sort(key=lambda row: (row["ended_at"] is None, row["ended_at"] or 0, row["id"]), reverse=True)
        return items[int(offset):int(offset) + int(limit)], len(items)

    def award_holders(self, server_id: int, award_key: str, limit: int = 10, exclude_types: Any = (),
                      exclude_hidden_players: bool = False) -> list[dict]:
        names = self._entity_ids()
        tally: dict[int, dict] = {}
        for period_id, key, awarded_entity, rank_position, value in self._awards_not_of(exclude_types):
            period = self.repository.periods.get(period_id, {})
            if period.get("server_id") != int(server_id) or key != award_key:
                continue
            if exclude_hidden_players and self._is_hidden(awarded_entity):
                continue
            type_id, target_name = names.get(awarded_entity, (0, ""))
            entry = tally.setdefault(awarded_entity, {
                "entity_id": awarded_entity, "target_name": target_name, "entity_data": {},
                "type_id": type_id, "won": 0, "podiums": 0, "last_won": None, "best_value": None,
                "current_name": (self.repository.players.get(awarded_entity) or {}).get("current_name"),
            })
            entry["podiums"] += 1
            if int(rank_position) == 1:
                entry["won"] += 1
                if entry["best_value"] is None or value > entry["best_value"]:
                    entry["best_value"] = value
            ended = period.get("ended_at")
            if ended is not None and (entry["last_won"] is None or ended > entry["last_won"]):
                entry["last_won"] = ended
        holders = sorted(tally.values(),
                         key=lambda row: (-row["won"], -row["podiums"], row["target_name"] or ""))
        return holders[:int(limit)]

    def award_scopes(self, server_id: int) -> list[dict]:
        names = self._entity_ids()
        counts: dict[str, int] = {}
        for period_id, _key, _entity, _rank, _value in self.repository.awards:
            period = self.repository.periods.get(period_id, {})
            if period.get("server_id") != int(server_id):
                continue
            scope_name = names.get(period.get("scope_entity_id"), (0, None))[1]
            if scope_name:
                counts[scope_name] = counts.get(scope_name, 0) + 1
        return [{"target_name": name, "awards": count}
                for name, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]

    def list_events(self, server_id: int, event_type_id: int | None = None, entity_id: int | None = None,
                    limit: int = 50, offset: int = 0, since: Any = None,
                    until: Any = None, event_type_ids: Any = None, involving: Any = (),
                    windows: Any = None) -> tuple[list[dict], int]:
        rows = []
        groups = [{event_id for event_id, role, entity_id in self.repository.participants
                   if entity_id in ids and (not roles or role in roles)} for ids, roles in involving]
        wanted_types = {int(one) for one in event_type_ids} if event_type_ids is not None else None
        involved = ({event_id for event_id, _role, eid in self.repository.participants if eid == int(entity_id)}
                    if entity_id is not None else None)
        for index, event in enumerate(reversed(self.repository.events), start=1):
            if event.get("server_id", server_id) != int(server_id):
                continue
            if event_type_id is not None and event["event_type_id"] != int(event_type_id):
                continue
            if involved is not None and event.get("id") not in involved:
                continue
            if any(event.get("id") not in group for group in groups):
                continue
            if wanted_types is not None and event["event_type_id"] not in wanted_types:
                continue
            occurred = event.get("occurred_at")
            if since is not None and occurred is not None and occurred < since:
                continue
            if until is not None and occurred is not None and occurred > until:
                continue
            if windows is not None and not any(start <= occurred and (end is None or occurred <= end) for start, end in windows):
                continue
            rows.append({"id": event.get("id", index), "event_type_id": event["event_type_id"],
                         "server_seq": event.get("server_seq"), "event_data": event.get("event_data") or {},
                         "occurred_at": event.get("occurred_at"), "received_at": event.get("occurred_at"),
                         "event_name": "", "event_displayname": "", "participants": {}})
        participants = self.event_participants([row["id"] for row in rows])
        for row in rows:
            row["participants"] = participants.get(row["id"], {})
        return rows[offset:offset + limit], len(rows)

    def get_event(self, server_id: int, event_id: int) -> dict | None:
        rows, _total = self.list_events(server_id, limit=10 ** 9)
        return next((row for row in rows if row["id"] == int(event_id)), None)

    def period_at(self, server_id: int, kind: str, moment: Any, closed: bool) -> int | None:
        found = [period["id"] for period in self.repository.periods.values() if period["kind"] == kind
                 and (at := period["ended_at" if closed else "started_at"]) is not None
                 and abs((at - moment).total_seconds()) <= 2]
        return max(found, default=None)

    def find_participants(self, type_ids: Collection[int], text: str, hidden: bool = False, limit: int = 50) -> list[int]:
        found = []
        for entity_id, (type_id, target_name) in self._entity_ids().items():
            profile = self.repository.players.get(entity_id) or {}
            names = (target_name, profile.get("current_name"), (self._data_of(entity_id) or {}).get("display_name"))
            if type_id in type_ids and (hidden or not profile.get("hide_profile")) and (
                    target_name == search_steam64(text) or any(text.lower() in str(name or "").lower() for name in names)):
                found.append((len(names[1] or target_name), entity_id))
        return [entity_id for _length, entity_id in sorted(found)][:limit]

    def event_participants(self, event_ids: Collection[int]) -> dict[int, dict]:
        names = self._entity_ids()
        wanted = {int(event_id) for event_id in event_ids}
        result: dict[int, dict] = {}
        for event_id, role, entity_id in self.repository.participants:
            if event_id in wanted:
                _type_id, target_name = names.get(entity_id, (None, None))
                current_name = (self.repository.players.get(entity_id) or {}).get("current_name")
                result.setdefault(event_id, {})[role] = {
                    "entity_id": entity_id, "target_name": target_name, "name": current_name or target_name,
                    **({"hidden": True} if (self.repository.players.get(entity_id) or {}).get("hide_profile") else {})}
        return result

    def player_events(self, server_id: int, entity_id: int, event_type_ids: Collection[int],
                      scan_max: int = 20_000) -> tuple[list[dict], bool]:
        types = {int(one) for one in event_type_ids}
        if not types:
            return [], False
        events = {event["id"]: event for event in self.repository.events}
        # the player's own events of these types, newest first and at most scan_max of them, as the SQL reads them
        mine = sorted({event_id for event_id, _role, eid in self.repository.participants
                       if int(eid) == int(entity_id)
                       and events.get(event_id, {}).get("server_id") == int(server_id)
                       and events.get(event_id, {}).get("event_type_id") in types}, reverse=True)
        capped = len(mine) > scan_max
        return [{"id": event_id, "event_type_id": events[event_id]["event_type_id"],
                 "event_data": events[event_id].get("event_data") or {}} for event_id in mine[:scan_max]], capped

    def head_to_head(self, server_id: int, player_ids: Sequence[int], event_type_ids: Collection[int],
                     attacker_role: str, victim_role: str, scan_max: int = 20_000) -> tuple[list[dict], bool]:
        ids = [int(one) for one in player_ids]
        types = {int(one) for one in event_type_ids}
        if len(ids) < 2 or not types:
            return [], False
        events = {event["id"]: event for event in self.repository.events}
        roles: dict[int, dict[str, int]] = {}
        for event_id, role, entity_id in self.repository.participants:
            roles.setdefault(event_id, {})[role] = entity_id
        counts: dict[tuple[int, int, int], int] = {}
        capped = False
        for index, player_id in enumerate(ids[:-1]):
            others = set(ids[index + 1:])
            # the player's own events, newest first and at most scan_max of them, as the SQL reads them
            mine = sorted({event_id for event_id, _role, entity_id in self.repository.participants
                           if entity_id == player_id}, reverse=True)
            capped = capped or len(mine) > scan_max
            for event_id in mine[:scan_max]:
                event = events.get(event_id) or {}
                if event.get("server_id") != int(server_id) or event.get("event_type_id") not in types:
                    continue
                attacker, victim = roles[event_id].get(attacker_role), roles[event_id].get(victim_role)
                if (attacker == player_id and victim in others) or (victim == player_id and attacker in others):
                    key = (event["event_type_id"], attacker, victim)
                    counts[key] = counts.get(key, 0) + 1
        return [{"event_type_id": type_id, "attacker_id": attacker, "victim_id": victim, "times": times}
                for (type_id, attacker, victim), times in counts.items()], capped

    # ---- settings, config, schedules ---------------------------------------------------------
    def list_settings(self) -> list[dict]:
        return [{"setting_key": key, "setting_value": value, "description": None, "updated_at": utcnow()}
                for key, value in sorted(self.repository.settings.items())]

    def create_setting(self, key: str, value: Any, description: str | None = None) -> int:
        if key in self.repository.settings:
            return 0
        self.repository.settings[key] = value
        return 1

    def update_setting(self, key: str, value: Any) -> int:
        if key not in self.repository.settings:
            return 0
        self.repository.settings[key] = value
        return 1

    def server_config_rows(self, server_id: int) -> list[dict]:
        described = self.repository.server_config_descriptions.get(int(server_id), {})
        formulas = self.repository.server_config_formulas.get(int(server_id), {})
        return [{"config_key": key, "config_value": value, "description": described.get(key),
                 "formula": formulas.get(key)}
                for key, value in sorted(self.repository.server_config.get(int(server_id), {}).items())]

    def set_server_config(self, server_id: int, key: str, value: Any, description: str | None = None,
                          formula: dict | None = None) -> None:
        self.repository.server_config.setdefault(int(server_id), {})[key] = value
        if description:
            self.repository.server_config_descriptions.setdefault(int(server_id), {})[key] = description
        if formula:
            self.repository.server_config_formulas.setdefault(int(server_id), {})[key] = dict(formula)

    def set_server_config_formula(self, server_id: int, key: str, formula: dict | None) -> int:
        if key not in self.repository.server_config.get(int(server_id), {}):
            return 0
        formulas = self.repository.server_config_formulas.setdefault(int(server_id), {})
        if formula:
            formulas[key] = dict(formula)
        else:
            formulas.pop(key, None)
        return 1

    def set_server_config_description(self, server_id: int, key: str, description: str | None) -> int:
        if key not in self.repository.server_config.get(int(server_id), {}):
            return 0
        described = self.repository.server_config_descriptions.setdefault(int(server_id), {})
        if description:
            described[key] = description
        else:
            described.pop(key, None)
        return 1

    def set_game_config_default(self, game_id: int, key: str, value: Any, description: str | None = None,
                                formula: dict | None = None) -> None:
        self.repository.game_config_defaults.setdefault(int(game_id), {})[key] = value
        if description:
            self.repository.game_config_descriptions.setdefault(int(game_id), {})[key] = description
        if formula:
            self.repository.game_config_formulas.setdefault(int(game_id), {})[key] = dict(formula)

    def delete_server_config(self, server_id: int, key: str) -> int:
        self.repository.server_config_descriptions.get(int(server_id), {}).pop(key, None)
        self.repository.server_config_formulas.get(int(server_id), {}).pop(key, None)
        return 1 if self.repository.server_config.get(int(server_id), {}).pop(key, None) is not None else 0

    def list_schedules(self, server_id: int) -> list[dict]:
        return [dict(row) for row in self.repository.schedules.values() if row["server_id"] == int(server_id)]

    def get_schedule(self, schedule_id: int, server_id: int | None = None) -> dict | None:
        row = self.repository.schedules.get(int(schedule_id))
        if row is None or (server_id is not None and row["server_id"] != int(server_id)):
            return None
        return dict(row)

    def create_schedule(self, server_id: int, **fields: Any) -> int:
        self._check_schedule_name(server_id, fields.get("name", ""))
        schedule_id = self._id("schedules")
        row = {"id": schedule_id, "server_id": int(server_id), "target_name": None, "stat_keys": None,
               "older_than_days": 28, "interval_hours": 24, "is_active": 1, "last_run_at": None,
               "created_at": utcnow(), **fields}
        self.repository.schedules[schedule_id] = row
        return schedule_id

    def update_schedule(self, schedule_id: int, **fields: Any) -> None:
        # like MySQL: these columns are NOT NULL, and (server_id, name) is unique
        nulls = [key for key in ("name", "entity_type", "action", "older_than_days", "interval_hours", "is_active")
                 if key in fields and fields[key] is None]
        if nulls:
            raise ValueError(f"Column cannot be null: {nulls}")
        row = self.repository.schedules.get(int(schedule_id))
        if row is not None:
            self._check_schedule_name(row["server_id"], fields.get("name", row["name"]), int(schedule_id))
            row.update(fields)

    def _check_schedule_name(self, server_id: int, name: str, schedule_id: int | None = None) -> None:
        if any(other["server_id"] == int(server_id) and other["name"] == name and other["id"] != schedule_id
               for other in self.repository.schedules.values()):
            raise ValueError(f"Duplicate entry for uq_schedule_name: {name}")

    def delete_schedule(self, schedule_id: int) -> int:
        return 1 if self.repository.schedules.pop(int(schedule_id), None) else 0

    # ---- config groups -----------------------------------------------------------------------
    def list_config_groups(self, server_id: int) -> list[dict]:
        rows = [copy.deepcopy(row) for row in self.repository.config_groups.values() if row["server_id"] == int(server_id)]
        return sorted(rows, key=lambda row: row["name"])

    def get_config_group(self, group_id: int, server_id: int) -> dict | None:
        row = self.repository.config_groups.get(int(group_id))
        return copy.deepcopy(row) if row is not None and row["server_id"] == int(server_id) else None

    def create_config_group(self, server_id: int, **fields: Any) -> int:
        self._check_config_group_name(server_id, fields.get("name", ""))
        group_id = self._id("config_groups")
        row = {"id": group_id, "server_id": int(server_id), "description": None, "config_values": {},
               "mode": "schedule", "starts_at": None, "ends_at": None, "yearly": 0, "weekdays": None,
               "daily_from": None, "daily_until": None, "priority": 0, "created_at": utcnow(),
               **copy.deepcopy(fields)}
        self.repository.config_groups[group_id] = row
        return group_id

    def update_config_group(self, group_id: int, **fields: Any) -> None:
        row = self.repository.config_groups.get(int(group_id))
        if row is not None:
            self._check_config_group_name(row["server_id"], fields.get("name", row["name"]), int(group_id))
            row.update(copy.deepcopy(fields))

    def _check_config_group_name(self, server_id: int, name: str, group_id: int | None = None) -> None:
        if any(other["server_id"] == int(server_id) and other["name"] == name and other["id"] != group_id
               for other in self.repository.config_groups.values()):
            raise ValueError(f"Duplicate entry for uq_config_group_name: {name}")

    def delete_config_group(self, group_id: int) -> int:
        return 1 if self.repository.config_groups.pop(int(group_id), None) else 0

    # ---- countdowns (#232) -------------------------------------------------------------------
    def list_countdowns(self, server_id: int, only_shown: bool = False) -> list[dict]:
        rows = [dict(row) for row in self.repository.countdowns.values() if row["server_id"] == int(server_id)]
        if only_shown:
            rows = [row for row in rows if row["is_active"] and row["show_on_overview"]]
        return sorted(rows, key=lambda row: row["name"])

    def get_countdown(self, countdown_id: int, server_id: int | None = None) -> dict | None:
        row = self.repository.countdowns.get(int(countdown_id))
        if row is None or (server_id is not None and row["server_id"] != int(server_id)):
            return None
        return dict(row)

    def create_countdown(self, server_id: int, **fields: Any) -> int:
        self._check_countdown_name(server_id, fields.get("name", ""))
        countdown_id = self._id("countdowns")
        row = {"id": countdown_id, "server_id": int(server_id), "description": None, "source": "manual",
               "schedule_id": None, "period_kind": None, "ends_at": None, "repeat_hours": None,
               "entity_type": None, "target_name": None, "show_on_overview": 1, "is_active": 1,
               "created_at": utcnow(), **fields}
        self.repository.countdowns[countdown_id] = row
        return countdown_id

    def update_countdown(self, countdown_id: int, **fields: Any) -> None:
        # like MySQL: these columns are NOT NULL, and (server_id, name) is unique
        nulls = [key for key in ("name", "title", "source", "show_on_overview", "is_active")
                 if key in fields and fields[key] is None]
        if nulls:
            raise ValueError(f"Column cannot be null: {nulls}")
        row = self.repository.countdowns.get(int(countdown_id))
        if row is not None:
            self._check_countdown_name(row["server_id"], fields.get("name", row["name"]), int(countdown_id))
            row.update(fields)

    def _check_countdown_name(self, server_id: int, name: str, countdown_id: int | None = None) -> None:
        if any(other["server_id"] == int(server_id) and other["name"] == name and other["id"] != countdown_id
               for other in self.repository.countdowns.values()):
            raise ValueError(f"Duplicate entry for uq_countdown_name: {name}")

    def delete_countdown(self, countdown_id: int) -> int:
        return 1 if self.repository.countdowns.pop(int(countdown_id), None) else 0

    # ---- webhooks (pulsestats_webhooks): the daemon's MemoryRepository reads the same dict -----------------
    def list_webhooks(self, server_id: int) -> list[dict]:
        return sorted((dict(row) for row in self.repository.webhooks.values() if row["server_id"] == int(server_id)),
                      key=lambda row: row["name"])

    def get_webhook(self, webhook_id: int, server_id: int) -> dict | None:
        row = self.repository.webhooks.get(int(webhook_id))
        return dict(row) if row is not None and row["server_id"] == int(server_id) else None

    def create_webhook(self, server_id: int, **fields: Any) -> int:
        self._check_webhook_name(server_id, fields.get("name", ""))
        webhook_id = self._id("webhooks")
        self.repository.webhooks[webhook_id] = {
            "id": webhook_id, "server_id": int(server_id), "format": "discord", "period_kinds": None, "is_active": 1,
            "last_sent_at": None, "last_ok": None, "last_error": None, "created_at": utcnow(),
            **{key: int(value) if isinstance(value, bool) else value for key, value in fields.items()}}
        return webhook_id

    def update_webhook(self, webhook_id: int, **fields: Any) -> None:
        nulls = [key for key in ("name", "url", "format", "is_active") if key in fields and fields[key] is None]
        if nulls:
            raise ValueError(f"Column cannot be null: {nulls}")
        row = self.repository.webhooks.get(int(webhook_id))
        if row is not None:
            self._check_webhook_name(row["server_id"], fields.get("name", row["name"]), int(webhook_id))
            row.update({key: int(value) if isinstance(value, bool) else value for key, value in fields.items()})

    def _check_webhook_name(self, server_id: int, name: str, webhook_id: int | None = None) -> None:
        if any(other["server_id"] == int(server_id) and other["name"] == name and other["id"] != webhook_id
               for other in self.repository.webhooks.values()):
            raise ValueError(f"Duplicate entry for uq_webhook_name: {name}")

    def delete_webhook(self, webhook_id: int) -> int:
        return 1 if self.repository.webhooks.pop(int(webhook_id), None) else 0

    def record_webhook_result(self, webhook_id: int, ok: bool, error: str | None) -> None:
        self.repository.record_webhook_result(webhook_id, ok, error)

    # ---- stat pauses (pulsestats_stat_pauses): the daemon's MemoryRepository reads the same dict -------------
    def list_stat_pauses(self, server_id: int) -> list[dict]:
        return sorted((dict(row) for row in self.repository.stat_pauses.values() if row["server_id"] == int(server_id)),
                      key=lambda row: row["id"])

    def get_stat_pause(self, pause_id: int, server_id: int) -> dict | None:
        row = self.repository.stat_pauses.get(int(pause_id))
        return dict(row) if row is not None and row["server_id"] == int(server_id) else None

    def create_stat_pause(self, server_id: int, **fields: Any) -> int:
        pause_id = self._id("stat_pauses")
        self.repository.stat_pauses[pause_id] = {
            "id": pause_id, "server_id": int(server_id), "scope_target": None, "from_date": None, "to_date": None,
            "is_active": 1, "condition_expr": None, "created_at": utcnow(),
            **{key: int(value) if isinstance(value, bool) else value for key, value in fields.items()}}
        return pause_id

    def update_stat_pause(self, pause_id: int, **fields: Any) -> None:
        row = self.repository.stat_pauses.get(int(pause_id))
        if row is not None:
            row.update({key: int(value) if isinstance(value, bool) else value for key, value in fields.items()})

    def delete_stat_pause(self, pause_id: int) -> int:
        return 1 if self.repository.stat_pauses.pop(int(pause_id), None) else 0

    # ---- games and servers -------------------------------------------------------------------
    def create_game(self, name: str, short_name: str, hidden: bool = False, image: str | None = None,
                    thumbnail: str | None = None) -> int:
        game_id = max((game["id"] for game in self.repository.games), default=0) + 1
        self.repository.games.append({"id": game_id, "name": name, "short_name": short_name,
                                      "hidden": int(hidden), "image": image, "thumbnail": thumbnail})
        return game_id

    def update_game(self, game_id: int, **fields: Any) -> None:
        for game in self.repository.games:
            if game["id"] == int(game_id):
                game.update(fields)

    def delete_game(self, game_id: int) -> int:
        before = len(self.repository.games)
        self.repository.games = [game for game in self.repository.games if game["id"] != int(game_id)]
        return before - len(self.repository.games)

    def create_server(self, game_id: int, token_hash: str, name: str, short_name: str, ip: str, port: int,
                      hidden: bool = False, disabled: bool = False, main_player_stat: str | None = None,
                      image: str | None = None, thumbnail: str | None = None, name_from_hostname: bool = False) -> int:
        server_id = max((server["id"] for server in self.repository.servers), default=0) + 1
        self.repository.servers.append({"id": server_id, "game_id": int(game_id), "token_hash": token_hash,
                                        "name": name, "short_name": short_name, "ip": ip, "port": int(port),
                                        "hidden": int(hidden), "disabled": int(disabled), "last_event_seq": 0,
                                        "main_player_stat": main_player_stat, "image": image,
                                        "thumbnail": thumbnail, "name_from_hostname": int(name_from_hostname)})
        return server_id

    def update_server(self, server_id: int, **fields: Any) -> None:
        for server in self.repository.servers:
            if server["id"] == int(server_id):
                server.update(fields)

    def set_server_token(self, server_id: int, token_hash: str) -> None:
        self.update_server(server_id, token_hash=token_hash)

    def delete_server(self, server_id: int) -> int:
        before = len(self.repository.servers)
        self.repository.servers = [s for s in self.repository.servers if s["id"] != int(server_id)]
        return before - len(self.repository.servers)

    def server_totals(self, server_id: int, player_type_id: int | None = None) -> dict[str, int]:
        totals = {"entities": len(self.repository.entities), "events": len(self.repository.events),
                  "periods": len(self.repository.periods), "sessions": len(self.repository.sessions)}
        if player_type_id is not None:
            names = [name for (type_id, name) in self.repository.entities if type_id == int(player_type_id)]
            bots = [name for name in names if str(name).upper().startswith("BOT")]
            totals["players"] = len(names) - len(bots)
            totals["bots"] = len(bots)
            totals["player_entities"] = len(names)
        return totals
