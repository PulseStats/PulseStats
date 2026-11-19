"""
api/game/Request.py

The requests a game server can send. Wire format: {"method": ..., "<method>": {...}, "request_id": n}.
    register   entity_type / info / stat / event / config / bundle (one object or a list)
    push       event / player / server / entity / entity_stat / info
    get        entity / leaderboard / server
    trigger    process one event now and return the stat changes
    ping       heartbeat
Messages and examples are documented in README.md ("Protocol").
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import (
    MAX_ENTITIES_PER_PUSH,
    MAX_EVENTS_PER_PUSH,
    PLAYER_ENTITY_TYPE,
    SERVER_ENTITY_TYPE,
    Operation,
)
from pulsestats.player.PlayerManager import is_bot_id
from pulsestats.utils.common import from_unix

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType
    from pulsestats.server.Server import Server


class RequestError(ValueError):
    """A problem with the request itself; the message is sent back to the plugin."""


class Response:
    def __init__(self, request_id: int, success: bool, data: Any = None, error: Any = None):
        self.request_id = request_id
        self.success = success
        self.data = data
        self.error = error

    def to_dict(self) -> dict:
        result: dict[str, Any] = {"request_id": self.request_id, "success": self.success}
        if self.success:
            result["data"] = self.data
        else:
            result["error"] = self.error
        return result


class Request:
    def __init__(self, request_id: int, server: Server, data: dict[str, Any]) -> None:
        self.id = request_id
        self.server = server
        self.data = data
        self.handler = server.pulsestats_handler

    def ok(self, data: Any = None) -> Response:
        return Response(self.id, True, data if data is not None else {})

    def section(self, name: str) -> dict[str, Any]:
        value = self.data.get(name)
        if not isinstance(value, dict) or not value:
            raise RequestError(f"Missing '{name}' data in request.")
        return value

    async def run(self) -> Response | None:
        raise NotImplementedError


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else [value]


# ======================================================================================
# register
# ======================================================================================
class RegisterRequest(Request):
    """
    {"method":"register","register":{"type":"stat","stat":{...}}}
    types: entity_type | info | stat | event | config | bundle
    `register.<type>` may be one object or a list of them. Registry changes are idempotent: sending
    the same definition again on every connect is expected and costs no database write.
    """

    async def run(self) -> Response | None:
        register_data = self.section("register")
        register_type = register_data.get("type")
        if not isinstance(register_type, str) or not register_type:
            raise RequestError("Missing 'type' in 'register' data.")
        register_type = register_type.lower()

        em = self.server.entity_manager
        handlers = {
            "entity_type": em.manage_entity_type_registry,
            "info": em.info_manager.manage_info_registry,
            "stat": em.stat_manager.manage_stat_registry,
            "event": self.server.event_manager.manage_event_registry,
        }

        payload = register_data.get(register_type)
        if not payload:
            raise RequestError(f"Missing '{register_type}' data in 'register' data")

        try:
            if register_type == "bundle":
                counts, errors = await self.server.apply_schema_bundle(payload)
                if errors:
                    raise RequestError("; ".join(errors[:5]))
                return self.ok({"registered": counts})

            if register_type == "config":
                count = await self.handler.server_manager.manage_server_config_registry(payload, self.server)
                return self.ok({"registered": count})

            handler = handlers.get(register_type)
            if handler is None:
                raise RequestError(f"Unknown register type: {register_type}")

            ids = [await handler(item) for item in _as_list(payload)]
        except RequestError:
            raise
        except ValueError as e:
            raise RequestError(f"Error managing {register_type} registry: {e}") from None

        return self.ok({"ids": ids})


# ======================================================================================
# push
# ======================================================================================
class PushRequest(Request):
    """
    Things that HAPPENED on the game server.

      {"method":"push","push":{"type":"event","events":[
            {"name":"player_death","seq":41,"time":1760000000.5,"data":{"attacker":"7656...","victim":"7656...","headshot":true}}]}}
      {"method":"push","push":{"type":"player","action":"connect","player":{"unique_id":"7656...","name":"x","ip":"1.2.3.4","userid":12}}}
      {"method":"push","push":{"type":"server","server":{"max_players":64}}}
      {"method":"push","push":{"type":"entity","entity_type":"boss","target_name":"ze_boss_mako","display_name":"Mako"}}
      {"method":"push","push":{"type":"entity_stat","entity_type":"player","target_name":"7656...","stat_key":"points","operation":"increment","value":5}}
      {"method":"push","push":{"type":"info","entity_type":"server","info_key":"current_map","value":"de_dust2"}}
    For the `server` type, target_name is this server's own entity (it can be left out, another name is refused).
    """

    async def run(self) -> Response | None:
        push_data = self.section("push")
        push_type = push_data.get("type")
        if not isinstance(push_type, str) or not push_type:
            raise RequestError("Missing 'type' in 'push' data.")

        handlers = {
            "event": self._push_events,
            "player": self._push_players,
            "server": self._push_server,
            "entity": self._push_entity,
            "entity_stat": self._push_entity_stat,
            "info": self._push_entity_info,
        }
        handler = handlers.get(push_type.lower())
        if handler is None:
            raise RequestError(f"Unknown push type: {push_type}")
        return await handler(push_data)

    # ---- events ------------------------------------------------------------------------------
    async def _push_events(self, push: dict[str, Any]) -> Response:
        items = push.get("events")
        if items is None and isinstance(push.get("event"), dict):
            items = [push["event"]]
        if not isinstance(items, list) or not items:
            raise RequestError("'events' must be a non-empty list")
        if len(items) > MAX_EVENTS_PER_PUSH:
            raise RequestError(f"Too many events in one push (max {MAX_EVENTS_PER_PUSH})")

        manager = self.server.event_manager
        processed = duplicates = 0
        errors: list[dict[str, Any]] = []
        # one entry per event that has a `report`: what happened to it and the stat changes it asked for. A push carries
        # many events under one request_id, so this is how the plugin finds the result of each one (by its seq).
        reports: list[dict[str, Any]] = []
        for item in items:
            seq = item.get("seq") if isinstance(item, dict) else None
            event_name = item.get("name") if isinstance(item, dict) else None
            has_notification = self.server.entity_manager.stat_manager.has_notifications_for_event(
                event_name if isinstance(event_name, str) else ""
            )
            try:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    raise ValueError("every event needs a 'name'")
                if not self.server.accept_seq(seq):
                    duplicates += 1          # already processed (replay after a reconnect)
                    reports.append({"seq": seq, "status": "duplicate", "changes": []})
                    continue
                changes = await manager.process_event(
                    item["name"], item.get("data") or {}, seq=seq, occurred_at=from_unix(item.get("time"))
                )
                processed += 1
                if has_notification:
                    report_data = {
                        "seq": seq,
                        "status": "processed",
                        "changes": [change.to_dict() for change in changes],
                    }
                    if has_notification:
                        report_data["notifications"] = await manager.render_notifications(
                            item["name"], item.get("data") or {}, changes
                        )
                    reports.append(report_data)
            except ValueError as e:
                # a bad event must not stop the rest of the batch; its seq is consumed on purpose,
                # otherwise a replay would resend the same broken event forever
                errors.append({"seq": seq, "error": str(e)})
                reports.append({"seq": seq, "status": "error", "error": str(e), "changes": []})
        # every event up to stored_seq is in the database: the plugin can forget it (it keeps the others to send them
        # again after a reconnection, in case the daemon stopped before writing them)
        reply = {"processed": processed, "duplicates": duplicates, "errors": errors, "stored_seq": self.server.flushed_seq}
        if reports:
            reply["reports"] = reports
        return self.ok(reply)

    # ---- players -------------------------------------------------------------------------------
    async def _push_players(self, push: dict[str, Any]) -> Response:
        action = push.get("action")
        players = push.get("players")
        if players is None and isinstance(push.get("player"), dict):
            players = [push["player"]]
        if action not in ("connect", "disconnect", "state", "name", "privacy") or not isinstance(players, list) or not players:
            raise RequestError(
                "player push needs action 'connect', 'disconnect', 'state', 'name' or 'privacy' "
                "and a 'player'/'players' value"
            )

        pm = self.server.player_manager
        accepted = 0
        privacy = None
        for info in players:
            if not isinstance(info, dict):
                raise RequestError("player entries must be objects")
            if action == "connect":
                session = await pm.add_player(
                    info.get("unique_id"), info.get("name"), info.get("ip", ""), info.get("userid"), bool(info.get("bot", False))
                )
                accepted += 1 if session else 0
            elif action == "name":
                accepted += 1 if await pm.change_name(info.get("unique_id"), info.get("name")) else 0
            elif action == "privacy":
                changed = await pm.set_privacy(
                    info.get("unique_id"), info.get("hide_rank"), info.get("hide_profile")
                )
                accepted += 1 if changed else 0
                if changed:
                    session = pm.find(info.get("unique_id"))
                    if session is not None and session.player is not None:
                        privacy = {
                            "hide_rank": session.player.hide_rank,
                            "hide_profile": session.player.hide_profile,
                        }
            elif action == "state":     # {"unique_id" or "userid", "state": "active" | "afk" | "spec"}
                accepted += 1 if await pm.set_state(info.get("unique_id"), info.get("userid"), info.get("state")) else 0
            else:
                session = await pm.remove_player(info.get("unique_id"), info.get("userid"))
                accepted += 1 if session else 0
        result = {"accepted": accepted, "online": pm.counted_count}
        if privacy is not None:
            result["privacy"] = privacy
        return self.ok(result)

    # ---- server runtime ---------------------------------------------------------------------------
    async def _push_server(self, push: dict[str, Any]) -> Response:
        info = push.get("server")
        if not isinstance(info, dict):
            raise RequestError("Missing 'server' object")
        max_players = info.get("max_players")
        if isinstance(max_players, int) and not isinstance(max_players, bool) and 0 <= max_players <= 1024:
            self.server.max_players_count = max_players

        await self.server.save_runtime()           # only what changed since the last write
        return self.ok()

    def _is_untracked_bot(self, entity_type: EntityType, target_name: Any) -> bool:
        """A bot has no entity while IncludeBotsPlayers is off: a push must not create a permanent row."""
        return (entity_type.is_player and isinstance(target_name, str) and is_bot_id(target_name.strip())
                and not self.server.config.get("IncludeBotsPlayers", False))

    # ---- direct stat change (the plugin computed it itself) ------------------------------------------
    # ---- "this thing exists, and here is what it is called" -----------------------------------------
    async def _push_entity(self, push: dict[str, Any]) -> Response:
        """
        {"method":"push","push":{"type":"entity","entity_type":"boss","target_name":"ze_boss_mako",
                                 "display_name":"Mako","image":"/img/bosses/mako.png",
                                 "stats":{"wins":0},"infos":{"difficulty":"hard"},"overwrite":false}}

        `entities` takes a list of the same objects, which is how a pack declares its bosses in one request on
        connect. One bad entry does not lose the good ones: each is reported in `results`.
        """
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=push.get("entity_type"))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{push.get('entity_type')}'")

        items = push.get("entities")
        if not isinstance(items, list):
            # a single entity may be sent inline, so the simple case needs no wrapper list
            items = [push.get("entity") if isinstance(push.get("entity"), dict) else push]
        if not items:
            raise RequestError("'entity' or 'entities' must describe at least one entity")
        if len(items) > MAX_ENTITIES_PER_PUSH:
            raise RequestError(f"At most {MAX_ENTITIES_PER_PUSH} entities per push")

        overwrite = bool(push.get("overwrite", False))
        results, created_count = [], 0
        for item in items:
            if not isinstance(item, dict):
                results.append({"error": "each entity must be an object"})
                continue
            data = dict(item.get("data") or {})
            for field in ("display_name", "image"):
                if item.get(field) is not None:
                    data[field] = item[field]
            try:
                entity, created = await em.declare_entity(entity_type, item.get("target_name"), data,
                                                           bool(item.get("overwrite", overwrite)))
            except ValueError as e:
                results.append({"target_name": item.get("target_name"), "error": str(e)})
                continue
            created_count += int(created)
            # the starting values are applied the same way an `edit entity` applies them, so the stats' limits
            # hold and nothing here is a path around them
            stats, infos = item.get("stats") or {}, item.get("infos") or {}
            if isinstance(stats, dict) and isinstance(infos, dict) and (stats or infos):
                try:
                    await em.edit_values(entity_type.code, entity.target_name, stats, infos,
                                         self.server.config.to_context())
                except ValueError as e:
                    results.append({"target_name": entity.target_name, "created": created, "error": str(e)})
                    continue
            results.append({"target_name": entity.target_name, "name": entity.display_name,
                            "created": created, "entity_id": entity.id})
        return self.ok({"entity_type": entity_type.code, "created": created_count, "results": results})

    async def _push_entity_stat(self, push: dict[str, Any]) -> Response:
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=push.get("entity_type"))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{push.get('entity_type')}'")
        definition = entity_type.stats.get(push.get("stat_key"))
        if definition is None or definition.is_derived:
            raise RequestError(f"Unknown (or derived) stat '{push.get('stat_key')}'")
        try:
            operation = Operation(push.get("operation", "absolute"))
        except ValueError:
            raise RequestError("operation must be increment, decrement or absolute") from None
        if self._is_untracked_bot(entity_type, push.get("target_name")):
            return self.ok({"ignored": "bot"})

        try:
            entity = await em.get_target_entity(entity_type, push.get("target_name"))
            old = entity.get_stat_value(definition.stat_key)
            new = definition.handle_operation(operation, old, push.get("value"))
            new = definition.apply_limits(new, {"config": self.server.config.to_context()})
        except ValueError as e:
            raise RequestError(str(e)) from None
        except TypeError:                      # `5 + "abc"`: a value that is not a number, for a number stat
            raise RequestError(f"Invalid value for stat '{definition.stat_key}'") from None
        entity.set_stat_value(definition.stat_key, new)
        self.server.period_manager.count_change(entity, definition.stat_key, old, new)      # gameplay, unlike an `edit`
        return self.ok({"old": old, "new": new})

    # ---- direct info change (the plugin computed it itself) ------------------------------------------
    async def _push_entity_info(self, push: dict[str, Any]) -> Response:
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=push.get("entity_type"))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{push.get('entity_type')}'")
        definition = entity_type.infos.get(push.get("info_key"))
        if definition is None:
            raise RequestError(f"Unknown info '{push.get('info_key')}'")
        try:
            operation = Operation(push.get("operation", "absolute"))
        except ValueError:
            raise RequestError("operation must be increment, decrement or absolute") from None
        if operation is not Operation.ABSOLUTE:
            raise RequestError("Info values only support the absolute operation")
        if self._is_untracked_bot(entity_type, push.get("target_name")):
            return self.ok({"ignored": "bot"})

        try:
            entity = await em.get_target_entity(entity_type, push.get("target_name"))
            old = entity.get_info_value(definition.info_key)
            new = await em.check_info_value(definition, push.get("value"))
        except ValueError as e:
            raise RequestError(str(e)) from None
        if not entity.set_info_value(definition.info_key, new):
            raise RequestError(f"Invalid value for info '{definition.info_key}'")
        self.server.period_manager.count_info_change(entity, definition.info_key, old, new)
        return self.ok({"old": old, "new": new})

# ======================================================================================
# get
# ======================================================================================
class GetRequest(Request):
    """
      {"method":"get","get":{"type":"entity","entity_type":"player","target_name":"7656..."}}
      {"method":"get","get":{"type":"leaderboard","entity_type":"player","stat_key":"kills","limit":10}}
      {"method":"get","get":{"type":"leaderboard","entity_type":"map"}}        (no stat_key: the type's main stat)
      {"method":"get","get":{"type":"server"}}
    """

    async def run(self) -> Response | None:
        get_data = self.section("get")
        get_type = get_data.get("type")
        handlers = {
            "entity": self._get_entity,
            "leaderboard": self._get_leaderboard,
            "server": self._get_server
        }
        handler = handlers.get(get_type.lower()) if isinstance(get_type, str) else None
        if handler is None:
            raise RequestError("'type' must be one of: entity, leaderboard, server")
        return await handler(get_data)

    async def _get_entity(self, get: dict[str, Any]) -> Response:
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=get.get("entity_type"))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{get.get('entity_type')}'")
        viewer_raw = get.get("viewer_id")
        viewer_id = viewer_raw.strip() if isinstance(viewer_raw, str) else None
        if viewer_raw is not None and (viewer_id is None or not viewer_id or len(viewer_id) > 64):
            raise RequestError("'viewer_id' must be a valid player id")
        viewer_is_admin = get.get("admin", False)
        if not isinstance(viewer_is_admin, bool):
            raise RequestError("'admin' must be a boolean")
        if entity_type.code == SERVER_ENTITY_TYPE and get.get("target_name") is None:
            entity = self.server.entity                       # this server's own entity
        else:
            entity = await em.get_or_create_entity(entity_type, get.get("target_name"), create=False)
        if entity is None:
            raise RequestError("Unknown target_name")
        if (entity_type.is_player and getattr(entity, "hide_profile", False)
            and viewer_id != entity.target_name and not viewer_is_admin):
            raise RequestError("This player has hidden their profile")

        config_context = self.server.config.to_context()
        stat_definitions = {key: d for key, d in entity_type.stats.items() if not d.is_hidden}
        info_definitions = {key: d for key, d in entity_type.infos.items() if not d.is_hidden}
        stats = {key: em.stat_manager.read_value(entity, key, config_context) for key in stat_definitions}
        infos = {key: entity.get_info_value(key) for key in info_definitions}
        result = {"entity_type": entity_type.code, "target_name": entity.target_name,
                        "name": entity.display_name, "stats": stats, "infos": infos,
                        "stat_order": sorted(stat_definitions,
                            key=lambda key: (
                                entity.stats[key].modified_at if key in entity.stats
                                and entity.stats[key].modified_at is not None else datetime.min
                            ), reverse=True),
                        "leaderboard_stats": [key for key, definition in stat_definitions.items()
                                              if definition.is_leaderboard and not definition.is_derived],
                        # what a plugin shows next to the values ("Skill: 1005")
                        "display_names": {"stats": {key: d.display_name for key, d in stat_definitions.items()},
                                          "infos": {key: d.display_name for key, d in info_definitions.items()}}
                        }
        if entity_type.is_player and viewer_id == entity.target_name:
            result["privacy"] = {"hide_rank": entity.hide_rank, "hide_profile": entity.hide_profile}
        elif entity_type.is_player and viewer_is_admin:
            result["privacy"] = {"hide_rank": entity.hide_rank, "hide_profile": entity.hide_profile}
        return self.ok(result)

    async def _get_leaderboard(self, get: dict[str, Any]) -> Response:
        """
        The best entities of a type by one stat. `entity_type` defaults to player; without `stat_key` the type's main
        stat is used (Server.main_stat: the server's main_player_stat for players).
        """
        em = self.server.entity_manager
        type_code, stat_key = get.get("entity_type", PLAYER_ENTITY_TYPE), get.get("stat_key")
        entity_type = em.get_entity_type(code=type_code) if isinstance(type_code, str) else None
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{type_code}'")
        if stat_key is None:
            definition = self.server.main_stat(entity_type)
            if definition is None:
                raise RequestError(f"'{entity_type.code}' has no leaderboard stat")
        else:
            definition = entity_type.stats.get(stat_key) if isinstance(stat_key, str) else None
        if definition is None or definition.is_derived or not definition.is_leaderboard:
            raise RequestError("Unknown stat, or it is not a leaderboard stat")
        limit = get.get("limit", 10)
        offset = get.get("offset", 0)
        viewer_id = get.get("viewer_id")
        if viewer_id is not None and (not isinstance(viewer_id, str) or not viewer_id.strip() or len(viewer_id) > 64):
            raise RequestError("'viewer_id' must be a valid player id")
        viewer_is_admin = get.get("admin", False)
        if not isinstance(viewer_is_admin, bool):
            raise RequestError("'admin' must be a boolean")
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (limit, offset)) or limit > 100:
            raise RequestError("limit must be 0-100 and offset >= 0")

        # unsaved changes are not in the database yet: flush first so the ranking is current
        await self.server.flush()
        rows = await asyncio.to_thread(
            self.handler.repository.get_leaderboard, definition.id, definition.stat_type, limit, offset,
            viewer_id.strip() if isinstance(viewer_id, str) else None,
            entity_type.is_player and not viewer_is_admin,
        )
        return self.ok({"entity_type": entity_type.code, "stat_key": definition.stat_key,
                        "display_name": definition.display_name, "rows": rows})

    async def _get_server(self, get: dict[str, Any]) -> Response:
        main = self.server.main_stat(self.server.entity_manager.player_entity_type)
        return self.ok({**self.server.to_context(), "config": self.server.config.to_context(), "time": time.time(),
                        "main_player_stat": main.stat_key if main is not None else None})


# ======================================================================================
# trigger
# ======================================================================================
class TriggerRequest(Request):
    """
    Process one event NOW and get the resulting stat changes back (e.g. to show "+2 points" in chat):
      {"method":"trigger","trigger":{"event":"player_death","data":{...}}}
    Unlike push/event it has no `seq` (it is not replayed). It is logged like any other event. Without `report` every
    change is returned.
    """

    async def run(self) -> Response | None:
        trigger = self.section("trigger")
        name = trigger.get("event")
        if not isinstance(name, str):
            raise RequestError("Missing 'event' name")
        try:
            changes = await self.server.event_manager.process_event(name, trigger.get("data") or {})
        except ValueError as e:
            raise RequestError(str(e)) from None
        return self.ok({"changes": [c.to_dict() for c in changes]})


# ======================================================================================
# ping
# ======================================================================================
class PingRequest(Request):
    """Heartbeat: keeps the idle timeout from closing a quiet but healthy connection."""

    async def run(self) -> Response | None:
        return self.ok({"pong": time.time()})


# ======================================================================================
# edit
# ======================================================================================
class EditRequest(Request):
    """
    Change part of something that exists, instead of registering it again with every field.

    For a definition, `fields` is a JSON Merge Patch (RFC 7386) over what is stored: objects are merged, null removes
    a key, anything else replaces it. So the same request can modify a field and extend one (add an event rule, a
    payload field, a role). The result is validated and saved like a `register`, all or nothing.
      {"method":"edit","edit":{"type":"stat","entity_type":"player","stat_key":"kills","fields":{"display_name":"Frags"}}}
      {"method":"edit","edit":{"type":"stat","entity_type":"player","stat_key":"deaths",
                               "fields":{"value_config":{"events":{"player_infect":{"role":"victim","increment":1}}}}}}
      {"method":"edit","edit":{"type":"info","entity_type":"weapon","info_key":"slot","fields":{"default_value":"primary"}}}
      {"method":"edit","edit":{"type":"event","event_name":"player_death","fields":{"event_data":{"noscope":{"type":"bool","default":false}}}}}
    For one entity, `stats` and `infos` set values (absolute):
      {"method":"edit","edit":{"type":"entity","entity_type":"weapon","target_name":"ak47","infos":{"slot":"primary"},"stats":{"kills":10}}}
    """

    async def run(self) -> Response | None:
        edit = self.section("edit")
        edit_type = edit.get("type")
        handlers = {
            "stat": self._edit_stat,
            "info": self._edit_info,
            "event": self._edit_event,
            "entity": self._edit_entity,
        }
        handler = handlers.get(edit_type.lower()) if isinstance(edit_type, str) else None
        if handler is None:
            raise RequestError("'type' must be one of: stat, info, event, entity")
        try:
            return await handler(edit)
        except RequestError:
            raise
        except ValueError as e:
            raise RequestError(f"Error editing {edit_type}: {e}") from None

    @staticmethod
    def _patch(edit: dict[str, Any]) -> dict[str, Any]:
        fields = edit.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise RequestError("'fields' must be a non-empty object")
        return fields

    async def _edit_stat(self, edit: dict[str, Any]) -> Response:
        stat_manager = self.server.entity_manager.stat_manager
        definition_id, fields = await stat_manager.edit_stat(edit.get("entity_type"), edit.get("stat_key"), self._patch(edit))
        return self.ok({"id": definition_id, "stat_key": edit["stat_key"], "fields": fields})

    async def _edit_info(self, edit: dict[str, Any]) -> Response:
        info_manager = self.server.entity_manager.info_manager
        definition_id, fields = await info_manager.edit_info(edit.get("entity_type"), edit.get("info_key"), self._patch(edit))
        return self.ok({"id": definition_id, "info_key": edit["info_key"], "fields": fields})

    async def _edit_event(self, edit: dict[str, Any]) -> Response:
        event_id, fields = await self.server.event_manager.edit_event(edit.get("event_name"), self._patch(edit))
        return self.ok({"id": event_id, "event_name": edit["event_name"], "fields": fields})

    async def _edit_entity(self, edit: dict[str, Any]) -> Response:
        stats, infos = edit.get("stats") or {}, edit.get("infos") or {}
        if not isinstance(stats, dict) or not isinstance(infos, dict) or not (stats or infos):
            raise RequestError("an entity edit needs 'stats' and/or 'infos' objects")
        em = self.server.entity_manager
        entity = await em.edit_values(edit.get("entity_type"), edit.get("target_name"), stats, infos,
                                      self.server.config.to_context())
        return self.ok({
            "entity_type": entity.type.code, "target_name": entity.target_name,
            "stats": {key: entity.get_stat_value(key) for key in stats},
            "infos": {key: entity.get_info_value(key) for key in infos},
        })
