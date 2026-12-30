"""
api/game/Request.py

The requests a game server can send. Wire format: {"method": ..., "<method>": {...}, "request_id": n}.
    register   entity_type / info / stat / event / config / bundle (one object or a list)
    push       event / player / server / entity / entity_stat / info
    get        entity / leaderboard / server / rank / awards / period
    trigger    process one event now and return the stat changes
    ping       heartbeat
Messages and examples are documented in docs/reference/protocol.md.
"""
from __future__ import annotations

import asyncio
import functools
import math
import time
from datetime import UTC, datetime
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import (
    HIDDEN_PLAYER_NAME,
    MAX_ENTITIES_PER_PUSH,
    MAX_EVENTS_PER_PUSH,
    PLAYER_ENTITY_TYPE,
    SERVER_ENTITY_TYPE,
    Operation,
    ValueType,
    display_value,
)
from pulsestats.api.game import points
from pulsestats.core.Batch import STAT_CHANGE_REASON
from pulsestats.entity import breakdown, combined
from pulsestats.event.builtin import RANKING_PAUSE_EVENT
from pulsestats.period.PeriodManager import is_part
from pulsestats.player.PlayerManager import (
    IDENTITY_IP_MATCH, IDENTITY_STEAM, IDENTITY_UNVALIDATED, is_anonymous_id, is_bot_id,
)
from pulsestats.server.Server import MAX_PAUSE_LAG_SECONDS
from pulsestats.utils.common import from_unix, utcnow

# the packs' badge ladders (optional) are found by EntityManager.badge_ladders: the badges, the playtime badges...

# !compare (get compare): as many players as the website's Compare page takes, and its head to head - the roles of
# a kill, an infection, a backstab, and how many of each player's newest events it reads (WebRepository)
COMPARE_MAX = 4
HEAD_TO_HEAD_ATTACKER = "attacker"
HEAD_TO_HEAD_VICTIM = "victim"
HEAD_TO_HEAD_SCAN_MAX = 20_000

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
            "stat": functools.partial(em.stat_manager.manage_stat_registry, from_pack=True),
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

            with em.stat_manager.deferred():         # a list of stats: the index once, not once per stat
                ids = [await handler(item) for item in _as_list(payload)]
        except RequestError:
            raise
        except ValueError as e:
            raise RequestError(f"Error managing {register_type} registry: {e}") from None

        return self.ok({"ids": ids})


def _event_lag(sent_at: Any, played_at: Any) -> float:
    """
    How many seconds before its push an event was played (#736): `sent_at` of the push minus `time` of the event,
    both read on the game server's clock, so a game server whose clock is off from the daemon's changes nothing. Both
    are whole seconds (GetTime): the event may have been played up to the end of its second, so one is taken off,
    and an event sent as it happened is 0 - never earlier than it can have been played. 0 when either is missing
    (a plugin from before `sent_at`).

    0 as well beyond MAX_PAUSE_LAG_SECONDS, the bound the ranking pause's own time has: an event that old cannot be
    told from a game server clock stepped forward while it waited (NTP on a VM just after boot), which would add the
    step to every queued event. Processing time is what the daemon used before `sent_at`, so such an event is never
    timed worse than that; and a real backlog that old comes after a reconnection, whose resumed sessions began
    seconds ago, so a lag there could only have pushed a span back to the resume anyway.
    """
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
               for value in (sent_at, played_at)):
        return 0.0
    lag = float(sent_at) - float(played_at) - 1.0
    return lag if 0.0 < lag <= MAX_PAUSE_LAG_SECONDS else 0.0


# ======================================================================================
# push
# ======================================================================================
class PushRequest(Request):
    """
    Things that HAPPENED on the game server.

      {"method":"push","push":{"type":"event","events":[
            {"name":"player_death","seq":41,"time":1760000000.5,"data":{"attacker":"7656...","victim":"7656...","headshot":true}}]}}
            (`"sent_at"` next to `events`, in unix seconds, is when the game server sent the push: an event's `time`
            against it, the same clock, is how long it waited in the queue - #736, see _event_lag)
            (`"paused": true` on an event = it was played while the ranking was paused, #753: state only. The
            pause itself is an item of the stream, `{"name":"ranking_pause","seq":42,"time":...,"data":{"paused":true}}`,
            so what was queued before it counts and what was queued after it does not, resent or not)
            (`"warmup": true` on an event = it was played during the plugin's warmup, #384: `server.counting.warmup`)
      {"method":"push","push":{"type":"player","action":"connect","player":{"unique_id":"7656...","name":"x","ip":"1.2.3.4","userid":12}}}
            (`"resumed": true` = announced again after a reconnection: a session, but no player_connect event;
            `"alive": true` = they are alive in the round already)
      {"method":"push","push":{"type":"player","action":"unvalidated","player":{"userid":12,"name":"x","ip":"198.51.100.7"}}}
            (#737: a human Steam has not validated; the reply is the id their events go by, from UnvalidatedPlayers,
            which the core takes with a `connect` carrying `"identity"`; `"action":"validated"` with their
            `unique_id`: Steam validated them as that account after all)
      {"method":"push","push":{"type":"server","server":{"max_players":64,"ranking_paused":false}}}
            (`ranking_paused`, with `paused_since` in unix seconds: the pause the events it has not sent yet start
            from, in the first push of a connection - #753)
      {"method":"push","push":{"type":"entity","entity_type":"boss","target_name":"ze_boss_mako","display_name":"Mako"}}
      {"method":"push","push":{"type":"entity_stat","entity_type":"player","target_name":"7656...","stat_key":"points","operation":"increment","value":5}}
      (an optional "reason" is what the main stat's log says the change was for, #363; "push" without one)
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
        sent_at = push.get("sent_at")
        processed = duplicates = crashed = 0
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
            accepted = False
            try:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    raise ValueError("every event needs a 'name'")
                if not self.server.accept_seq(seq):
                    duplicates += 1          # already processed (replay after a reconnect)
                    reports.append({"seq": seq, "status": "duplicate", "changes": []})
                    continue
                accepted = True
                if item["name"] == RANKING_PAUSE_EVENT:
                    # the pause of an event (#753), in its place among the events it splits
                    data = item.get("data") if isinstance(item.get("data"), dict) else {}
                    await self.server.set_ranking_paused(data.get("paused") is True, item.get("time"))
                    self.server.seq_processed(seq)
                    processed += 1
                    continue
                self.server.warmup = item.get("warmup") is True
                changes = await manager.process_event(
                    item["name"], item.get("data") or {}, seq=seq, occurred_at=from_unix(item.get("time")),
                    paused=item.get("paused") is True, lag=_event_lag(sent_at, item.get("time")),
                )
                self.server.seq_processed(seq)
                processed += 1
                if has_notification:
                    report_data: dict[str, Any] = {"seq": seq, "status": "processed"}
                    # `"changes": false` (#1047): nobody reads them, and the plugin decodes the whole reply on the
                    # game thread. A plugin that does not say (an older one) gets them.
                    if item.get("changes") is not False:
                        report_data["changes"] = [change.to_dict() for change in changes]
                    report_data["notifications"] = await manager.render_notifications(
                        item["name"], item.get("data") or {}, changes
                    )
                    reports.append(report_data)
            except ValueError as e:
                # a bad event must not stop the rest of the batch; its seq is consumed on purpose,
                # otherwise a replay would resend the same broken event forever
                if accepted:
                    self.server.seq_processed(seq)
                errors.append({"seq": seq, "error": str(e)})
                reports.append({"seq": seq, "status": "error", "error": str(e), "changes": []})
            except Exception:
                # Anything else (the database failing while a new player, map or weapon loads, a bug in a rule) used
                # to abort the whole push: the events after this one were never processed, and since the plugin
                # never sends a push twice on one connection and the next push moved last_seq past them, they were
                # lost without a word. This event is reported as failed like a refused one (its seq consumed, for
                # the same reason) and the rest of the batch goes on. The first traceback of a push is enough.
                if accepted:
                    self.server.seq_processed(seq)
                crashed += 1
                if crashed == 1:
                    self.server.logger.exception("[%s] event %r (seq %s) failed", self.server.short_name,
                                                 event_name, seq)
                errors.append({"seq": seq, "error": "Internal server error"})
                reports.append({"seq": seq, "status": "error", "error": "Internal server error", "changes": []})
        if crashed > 1:
            self.server.logger.error("[%s] %d events of one push failed (the first one is logged above)",
                                     self.server.short_name, crashed)
        # every event up to stored_seq is in the database: the plugin can forget it (it keeps the others to send them
        # again after a reconnection, in case the daemon stopped before writing them)
        reply = {"processed": processed, "duplicates": duplicates, "errors": errors, "stored_seq": self.server.flushed_seq}
        if reports:
            reply["reports"] = reports
        # a rule edited since the plugin was told (the panel, an `edit`) may have given an event its first
        # notification or taken its last one away: `notify_events` goes out before the plugin pushes more of them.
        # Nothing is sent when nothing changed.
        await self.server.notify_counting()
        return self.ok(reply)

    # ---- players -------------------------------------------------------------------------------
    PLAYER_PUSH_ACTIONS = ("connect", "disconnect", "state", "alive", "name", "privacy", "clan", "unvalidated",
                           "validated")

    async def _push_players(self, push: dict[str, Any]) -> Response:
        action = push.get("action")
        players = push.get("players")
        if players is None and isinstance(push.get("player"), dict):
            players = [push["player"]]
        if action not in self.PLAYER_PUSH_ACTIONS or not isinstance(players, list) or not players:
            raise RequestError(
                f"player push needs action {' / '.join(self.PLAYER_PUSH_ACTIONS)} and a 'player'/'players' value"
            )

        pm = self.server.player_manager
        if action == "unvalidated":
            # #737: a human Steam has not validated. One per push: the reply is what the daemon chose for THEM (the
            # id their events go by, or none), which the core adopts.
            if len(players) != 1 or not isinstance(players[0], dict):
                raise RequestError("an 'unvalidated' push names exactly one player")
            result = await pm.add_unvalidated(players[0])
            return self.ok({**result, "online": pm.counted_count})
        accepted = 0
        privacy = None
        for info in players:
            if not isinstance(info, dict):
                raise RequestError("player entries must be objects")
            if action != "connect":     # #753: its clock on the side of the pause the plugin was on
                self.server.follow_pushed_pause(pm.find(info.get("unique_id")) or pm.find(info.get("userid")))
            if action == "connect":
                # #737: `"identity": "ip_match" | "unvalidated"` takes the id an `unvalidated` push was offered; no
                # identity (or "steam") is a validated connect. Any other value opens nothing: a typo or a value of
                # another version must never be read as "Steam validated them".
                identity = info.get("identity", IDENTITY_STEAM)
                if identity is None:
                    identity = IDENTITY_STEAM
                if identity not in (IDENTITY_STEAM, IDENTITY_IP_MATCH, IDENTITY_UNVALIDATED):
                    continue
                session = await pm.add_player(
                    info.get("unique_id"), info.get("name"), info.get("ip", ""), info.get("userid"), bool(info.get("bot", False)),
                    resumed=info.get("resumed") is True, clan_id=info.get("clan_id"),
                    clan_tag=info.get("clan_tag"), clan_name=info.get("clan_name"), alive=info.get("alive") is True,
                    identity=identity,
                )
                accepted += 1 if session else 0
            elif action == "clan":      # {"unique_id" or "userid", "clan_id": their cl_clanid, "clan_tag", "clan_name"}
                accepted += 1 if await pm.set_clan(info.get("unique_id"), info.get("userid"), info.get("clan_id"),
                                                   info.get("clan_tag"), info.get("clan_name")) else 0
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
            elif action == "alive":     # {"unique_id" or "userid", "alive": true | false}
                accepted += 1 if await pm.set_alive(info.get("unique_id"), info.get("userid"),
                                                    info.get("alive")) else 0
            elif action == "validated":     # #737 {"unique_id"}: Steam validated them as the account counted
                accepted += 1 if await pm.confirm_validated(info.get("unique_id")) else 0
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
        await self.server.set_hostname(info.get("hostname"))
        await self.server.confirm_ranking_pause(info)          # #753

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
            data = item.get("data") or {}
            if not isinstance(data, dict):
                results.append({"target_name": item.get("target_name"), "error": "'data' must be an object"})
                continue
            data = dict(data)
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
        if self.server.ranking_paused or self.server.stats_paused():
            return self.ok({"ignored": "paused"})       # a plugin's own points, during an event's pause (#753) or a stat pause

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
        # gameplay, unlike an `edit`; `reason` is what the main stat's log says it was for (#363)
        reason = push.get("reason")
        token = STAT_CHANGE_REASON.set(reason.strip()[:64] if isinstance(reason, str) and reason.strip() else "push")
        try:
            self.server.count_stat_change(entity, definition.stat_key, old, new)
        finally:
            STAT_CHANGE_REASON.reset(token)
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
        await self.server.player_manager.note_info_change(entity, definition.info_key, new)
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
      {"method":"get","get":{"type":"rank","entity_type":"player","target_name":"7656..."}}
      {"method":"get","get":{"type":"badge","target_name":"7656..."}}            (the badge worn, the next one up)
      {"method":"get","get":{"type":"awards","entity_type":"player","target_name":"7656...","limit":10}}
      {"method":"get","get":{"type":"period","kind":"map","target_name":"7656..."}}
      {"method":"get","get":{"type":"session","target_name":"7656..."}}
      {"method":"get","get":{"type":"compare","targets":["7656...","7656..."]}}   (2 to 4 players side by side)
      {"method":"get","get":{"type":"group","entity_type":"clan","player":"7656..."}}    (or "target_name": the clan)
      {"method":"get","get":{"type":"groups","entity_type":"clan","limit":10}}
      {"method":"get","get":{"type":"points"}}                 (what each action gives on this map, now)
      {"method":"get","get":{"type":"leaderboard","entity_type":"country"}}     (a group type: get groups)
      {"method":"get","get":{"type":"leaderboard","entity_type":"nemesis_maps"}}  (a filter sub-type: the maps, narrowed)
    """

    # the built-in types whose people are players, and the player info that says which one a player is in (#304)

    async def run(self) -> Response | None:
        get_data = self.section("get")
        get_type = get_data.get("type")
        handlers = {
            "entity": self._get_entity,
            "leaderboard": self._get_leaderboard,
            "server": self._get_server,
            "rank": self._get_rank,
            "badge": self._get_badge,
            "badges": self._get_badges,
            "awards": self._get_awards,
            "period": self._get_period,
            "session": self._get_session,
            "compare": self._get_compare,
            "group": self._get_group,
            "groups": self._get_groups,
            "counting": self._get_counting,
            "points": self._get_points,
        }
        handler = handlers.get(get_type.lower()) if isinstance(get_type, str) else None
        if handler is None:
            raise RequestError("'type' must be one of: entity, leaderboard, server, rank, badge, badges, awards, period, "
                               "session, compare, group, groups, counting, points")
        return await handler(get_data)

    async def _get_counting(self, get: dict[str, Any]) -> Response:
        """
        Whether the stats are counted right now, and why not: `server.counting` as a pack reads it. `warmup` is the
        plugin's to say (it is the one that knows), as it is on an event.
        """
        if "warmup" in get:
            self.server.warmup = get["warmup"] is True
        return self.ok(self.server.counting_context())

    async def _get_points(self, get: dict[str, Any]) -> Response:
        """What each action gives on the map being played, with the players on (api/game/points.py)."""
        return self.ok(points.points(self.server))

    # ----------------------------------------------------------------------------------
    # Shared by rank / awards / period
    # ----------------------------------------------------------------------------------
    def _viewer(self, get: dict[str, Any]) -> tuple[str | None, bool]:
        """`viewer_id` and `admin`, validated the way _get_entity validates them."""
        raw_viewer = get.get("viewer_id")
        viewer_id = raw_viewer.strip() if isinstance(raw_viewer, str) else None
        if raw_viewer is not None and (viewer_id is None or not viewer_id or len(viewer_id) > 64):
            raise RequestError("'viewer_id' must be a valid player id")
        is_admin = get.get("admin", False)
        if not isinstance(is_admin, bool):
            raise RequestError("'admin' must be a boolean")
        return self._self_viewer(viewer_id), is_admin

    def _self_viewer(self, viewer_id: str | None) -> str | None:
        """
        The `viewer_id` a request may treat as "the player themself" (a hidden profile, their privacy, their own
        hidden rank), or None. #737: the id a client is counted under without Steam's word - an IP
        match's guess, an id they announced, `ANON_<userid>` - is not them, whatever it says: their live session
        on this server must be a validated one. With no live session the id is taken as it was before.
        """
        if viewer_id is None or is_anonymous_id(viewer_id):
            return None
        session = self.server.player_manager.sessions.get(viewer_id)
        return viewer_id if session is None or session.trusted else None

    async def _target(self, get: dict[str, Any]) -> tuple[Any, Any, str | None, bool]:
        """
        (entity type, entity, viewer_id, viewer is admin) for a request about one entity.

        A player who hid their profile is "unknown target_name" to everybody but themselves and an admin - the
        same answer `get entity` gives, because a different one would confirm they exist.
        """
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=get.get("entity_type", PLAYER_ENTITY_TYPE))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{get.get('entity_type')}'")
        viewer_id, is_admin = self._viewer(get)
        if entity_type.code == SERVER_ENTITY_TYPE and get.get("target_name") is None:
            entity = self.server.entity
        else:
            entity = await em.get_or_create_entity(entity_type, get.get("target_name"), create=False)
        if entity is None:
            raise RequestError("Unknown target_name")
        if (entity_type.is_player and getattr(entity, "hide_profile", False)
                and viewer_id != entity.target_name and not is_admin):
            raise RequestError("This player has hidden their profile")
        return entity_type, entity, viewer_id, is_admin

    async def _get_rank(self, get: dict[str, Any]) -> Response:
        """
        Where one entity stands in a stat's leaderboard, and how many entities are in it.

        `!top` says who the best ten are, which answers nothing for the nine hundredth player; this is the
        number they actually want. Without `stat_key` it is the stat the server ranks by (`Server.main_stat`),
        so it is the same ranking `!top` and the website show.

        `position` is null for somebody who hides their rank (to anybody but themselves and an admin) and for
        an entity whose stat has no value yet: both mean "there is no position", which is not 0th place.
        """
        entity_type, entity, viewer_id, is_admin = await self._target(get)
        stat_key = get.get("stat_key")
        if stat_key is None:
            definition = self.server.main_stat(entity_type)
            if definition is None:
                raise RequestError(f"'{entity_type.code}' has no leaderboard stat")
        else:
            definition = entity_type.stats.get(stat_key) if isinstance(stat_key, str) else None
        if definition is None or definition.is_derived or not definition.is_leaderboard:
            raise RequestError("Unknown stat, or it is not a leaderboard stat")

        value, position, total, hidden = await self._rank_place(entity_type, entity, definition, viewer_id, is_admin)
        return self.ok({"entity_type": entity_type.code, "target_name": entity.target_name,
                        "name": entity.display_name, "stat_key": definition.stat_key,
                        "display_name": definition.display_name, "value": value,
                        **_display(definition.stat_type, value),
                        "position": position, "total": total, "hidden": hidden,
                        # the badge they wear, by name, so !rank says it too (null on a server without badges)
                        "badge": self._badge_name(entity_type, entity)})

    async def _rank_place(self, entity_type: Any, entity: Any, definition: Any, viewer_id: str | None,
                          is_admin: bool) -> tuple[Any, int | None, int, bool]:
        """
        (value, position, total, hidden) of an entity in one stat's ranking, as `!rank` and the website count it.
        `hidden` is a player who hides their rank (to anybody but themselves and an admin) or whom the server's
        ranking rules leave out; `position` is then None, as it is for a value there is none of yet.
        """
        value = self.server.entity_manager.stat_manager.read_value(
            entity, definition.stat_key, self.server.config.to_context())
        hidden = bool(entity_type.is_player and getattr(entity, "hide_rank", False)
                      and viewer_id != entity.target_name and not is_admin)
        position = None
        # the server's ranking rules (RankingShowBots, RankingInactiveDays): a bot or a player away too long is
        # not ranked, and nobody counts them in front of them
        rules = self.server.ranking_rules() if entity_type.is_player else None
        if rules is not None and not rules.keeps(entity.target_name, getattr(entity, "last_seen", None)):
            hidden = True
        total = await asyncio.to_thread(self.handler.repository.stat_ranked_count,
                                        definition.id, definition.stat_type, True, rules)
        if value is not None and not hidden:
            position = await asyncio.to_thread(self.handler.repository.stat_rank, definition.id,
                                               definition.stat_type, value, entity.id, True, rules)
            total = max(total, position)            # the total is kept a minute (stat_ranked_count): never "#5 of 4"
        return value, position, total, hidden

    async def _player_info(self, entity_type: Any, entity: Any, viewer_id: str | None,
                           is_admin: bool) -> list[dict[str, Any]]:
        """
        The "Player info" category of `!stats`, `!rank`, `!points` and `!session`: what a player IS rather than
        what they did - their place in the server's ranking, the badge they wear, their clan and their country -
        as [{"key", "name", "value"}] lines ready to print. Every reader sees it (the other infos are an admin's),
        and a hidden rank reads "hidden" to anybody but them and an admin.
        """
        if not entity_type.is_player:
            return []
        lines: list[dict[str, Any]] = []
        main = self.server.main_stat(entity_type)
        if main is not None and not main.is_derived and main.is_leaderboard:
            _value, position, total, hidden = await self._rank_place(entity_type, entity, main, viewer_id, is_admin)
            text = ("hidden" if hidden else f"#{position:,} of {total:,}" if position is not None
                    else "not ranked yet")
            lines.append({"key": "rank", "name": f"Rank ({main.display_name})", "value": text})
        # the badge they wear on each ladder: "Badge: Soldier", "Playtime badge: Regular"
        for definition, ladder in self._ladders():
            badge = self._worn(entity, definition, ladder)
            if badge:
                lines.append({"key": definition.info_key, "name": definition.display_name, "value": badge})
        em = self.server.entity_manager
        for key, definition in entity_type.infos.items():
            code = getattr(definition, "value_entity_type_code", None)
            # the groups they belong to (a clan, a country): never their team of the moment, nor an IP
            if definition.is_hidden or code not in ("clan", "country"):
                continue
            target = entity.get_info_value(key)
            if not isinstance(target, str) or not target:
                continue
            lines.append({"key": key, "name": definition.display_name,
                          "value": self._category_name(em, code, target)})
        return lines

    def _ladders(self) -> list[tuple[Any, Any]]:
        """(the player info, the ladder's type) of every ladder a player climbs: their badge, their playtime badge."""
        return self.server.entity_manager.badge_ladders()

    def _badge_ladder(self, ladder: Any = None) -> list[tuple[tuple, Any, str, float]]:
        """
        One ladder's rungs, lowest first: (place on the ladder, badge, the player stat it is about, how much of it it
        takes), the same reading as `EntityManager.highest_earned`. The first ladder (the badges) without `ladder`.
        Empty when the server has no badges (they are optional).
        """
        if ladder is None:
            ladders = self._ladders()
            ladder = ladders[0][1] if ladders else None
        if ladder is None or "needed" not in ladder.infos:
            return []

        def number(value: Any) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool)

        steps = []
        for badge in list(ladder.entities.values()):
            needed = badge.get_info_value("needed")
            if not number(needed):
                continue
            stat_key = badge.get_info_value("stat") if "stat" in ladder.infos else None
            order = badge.get_info_value("order") if "order" in ladder.infos else None
            steps.append(((order if number(order) else 0, needed), badge,
                          stat_key if isinstance(stat_key, str) and stat_key else "skill", needed))
        return sorted(steps, key=lambda step: step[0])

    def _worn(self, entity: Any, definition: Any, ladder: Any) -> str | None:
        """The name of the rung of `ladder` a player is on (their `definition` info), None for none."""
        worn = entity.get_info_value(definition.info_key)
        for _key, badge, _stat, _needed in self._badge_ladder(ladder):
            if badge.target_name == worn:
                return badge.display_name
        return None

    def _badge_name(self, entity_type: Any, entity: Any) -> str | None:
        """The badge a player wears on the first ladder (the badges), for `!rank`."""
        ladders = self._ladders() if entity_type.is_player else []
        return self._worn(entity, *ladders[0]) if ladders else None

    async def _get_badge(self, get: dict[str, Any]) -> Response:
        """
        The badges a player wears and the next one up each ladder, with the stat it takes and how far they are:
        !badge. A player climbs every ladder at once - the badges (skill), the playtime badges - and `ladders` has
        each one (`name` is the player info's: "Badge", "Playtime badge"). The first one is also at the top level
        (`badge`, `next`, `badges`), as it was when there was only one. A server without badges answers so -
        they are optional.
        """
        entity_type, entity, _viewer_id, _is_admin = await self._target({**get, "entity_type": PLAYER_ENTITY_TYPE})
        ladders = [(definition, ladder, self._badge_ladder(ladder)) for definition, ladder in self._ladders()]
        ladders = [(definition, ladder, steps) for definition, ladder, steps in ladders if steps]
        if not ladders:
            raise RequestError("This server has no badges")
        config = self.server.config.to_context()
        stat_manager = self.server.entity_manager.stat_manager

        def step(steps: list, index: int) -> dict[str, Any]:
            _key, badge, stat_key, needed = steps[index]
            definition = entity_type.stats.get(stat_key)
            value = stat_manager.read_value(entity, stat_key, config) if definition is not None else None
            value_type = definition.stat_type if definition is not None else None
            return {"target_name": badge.target_name, "name": badge.display_name, "place": index + 1,
                    "stat_key": stat_key, "stat_name": definition.display_name if definition is not None else stat_key,
                    "needed": needed, "needed_text": _plain(value_type, needed),
                    "value": value, "value_text": _plain(value_type, value)}

        found = []
        for definition, ladder, steps in ladders:
            worn = entity.get_info_value(definition.info_key)
            index = next((i for i, (_key, badge, _stat, _needed) in enumerate(steps) if badge.target_name == worn),
                         None)
            upcoming = 0 if index is None else index + 1
            found.append({"info_key": definition.info_key, "name": definition.display_name,
                          "entity_type": ladder.code, "type_name": ladder.display_name, "badges": len(steps),
                          "badge": step(steps, index) if index is not None else None,
                          "next": step(steps, upcoming) if upcoming < len(steps) else None})
        first = found[0]
        return self.ok({"target_name": entity.target_name, "name": entity.display_name, "badges": first["badges"],
                        "badge": first["badge"], "next": first["next"], "ladders": found})

    async def _get_badges(self, get: dict[str, Any]) -> Response:
        """
        Every ladder of this server with all of its badges, lowest first, and how many players wear each: !badges.
        Who wears one is `get leaderboard` with the badge as its `group`, by `rank_stat` - the stat the badge is
        about, so the wearers of a playtime badge are ranked by their playtime (the main stat when it cannot rank them).
        """
        em = self.server.entity_manager
        player_stats = em.player_entity_type.stats
        main = self.server.main_stat(em.player_entity_type)
        await self.server.flush()                 # a badge just earned counts
        found = []
        for definition, ladder in self._ladders():
            steps = self._badge_ladder(ladder)
            if not steps or ladder.is_hidden or ladder.is_restricted:
                continue
            rows = await asyncio.to_thread(self.handler.repository.group_totals, definition.id, None, None, "sum", None)
            worn = {str(row["target_name"]): int(row.get("members") or 0) for row in rows}
            badges = []
            for place, (_key, badge, stat_key, needed) in enumerate(steps, start=1):
                stat = player_stats.get(stat_key)
                ranked = stat if stat is not None and _group_rankable(stat) else main
                badges.append({"target_name": badge.target_name, "name": badge.display_name, "place": place,
                               "stat_key": stat_key, "stat_name": stat.display_name if stat is not None else stat_key,
                               "needed": needed, "needed_text": _plain(stat.stat_type if stat is not None else None, needed),
                               "rank_stat": ranked.stat_key if ranked is not None else "",
                               "players": worn.get(badge.target_name, 0)})
            found.append({"info_key": definition.info_key, "entity_type": ladder.code, "name": ladder.display_name,
                          "players": sum(badge["players"] for badge in badges), "badges": badges})
        if not found:
            raise RequestError("This server has no badges")
        return self.ok({"ladders": found})

    async def _get_compare(self, get: dict[str, Any]) -> Response:
        """
        Two to four players side by side - `!compare`, the website's Compare page in game: who they are (their rank
        by the stat the server ranks by, playtime, awards, first joined, last seen), every stat in a row with who
        leads it, how many rows each leads, and what they did to each other (head to head).

        `targets` is a list of target names, or one string of them comma separated, in the order to show them. A
        row's leader is the HIGHEST value (`best`: their indexes in `players`), the way every leaderboard of the
        server orders the stat; a row everybody ties leads nobody. Without `all_stats` only the stats a profile
        leads with come back (the main one and the leaderboard ones), as the page shows them before "Every stat";
        `stat_count` says how many there are in all.

        Privacy is each profile's: a hidden profile refuses the whole comparison (to anybody but them and an
        admin, the message `get entity` gives), and a hidden rank keeps its stats but shows no place.
        """
        raw = get.get("targets")
        if isinstance(raw, str):
            raw = raw.split(",")
        if not isinstance(raw, list) or not all(isinstance(one, str) for one in raw):
            raise RequestError("'targets' must be a list of 2 to 4 player ids")
        names = [one.strip() for one in raw if one.strip()]
        if len(set(names)) != len(names):
            raise RequestError("The same player is in the comparison twice")
        if not 2 <= len(names) <= COMPARE_MAX:
            raise RequestError(f"Compare 2 to {COMPARE_MAX} players, not {len(names)}")
        every_stat = get.get("all_stats", False)
        if not isinstance(every_stat, bool):
            raise RequestError("'all_stats' must be a boolean")

        em = self.server.entity_manager
        player_type = em.player_entity_type
        viewer = {key: get[key] for key in ("viewer_id", "admin") if key in get}
        viewer_id, is_admin = self._viewer(get)
        config = self.server.config.to_context()
        main = self.server.main_stat(player_type)
        if main is not None and (main.is_derived or not main.is_leaderboard):
            main = None
        now = time.monotonic()

        entities, players = [], []
        for target_name in names:
            try:
                _type, entity, _viewer, _admin = await self._target(
                    {**viewer, "entity_type": player_type.code, "target_name": target_name})
            except RequestError as error:
                if str(error) == "Unknown target_name":
                    raise RequestError(f"No player '{target_name}' on this server") from None
                raise
            entities.append(entity)
            online = self.server.player_manager.is_online(entity.target_name)
            playtime = await asyncio.to_thread(self.handler.repository.player_playtime_seconds, entity.id)
            live = self.server.player_manager.sessions.get(entity.target_name)
            if live is not None:
                for key, value in live.totals(now).items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        playtime[key] = int(playtime.get(key, 0)) + int(value)
            rank = None
            if main is not None:
                _value, position, total, hidden = await self._rank_place(player_type, entity, main, viewer_id,
                                                                         is_admin)
                rank = {"position": position, "total": total, "hidden": hidden,
                        "text": ("hidden" if hidden else f"#{position:,}" if position is not None else "-")}
            awards_total = await asyncio.to_thread(self.handler.repository.count_entity_awards, entity.id)
            awards_first = await asyncio.to_thread(self.handler.repository.count_entity_awards, entity.id, 1)
            first_joined, last_seen = getattr(entity, "first_joined", None), getattr(entity, "last_seen", None)
            players.append({
                "target_name": entity.target_name, "name": entity.display_name, "online": online,
                "rank": rank,
                "playtime": int(playtime.get("total", 0)),
                "playtime_text": display_value(ValueType.DURATION, int(playtime.get("total", 0))) or "0s",
                "awards_total": awards_total, "awards_first": awards_first,
                "first_joined": _unix(first_joined),
                "first_joined_text": first_joined.strftime("%Y-%m-%d") if first_joined is not None else "-",
                "last_seen": _unix(last_seen),
                "last_seen_text": ("now" if online else display_value(ValueType.TIME, _unix(last_seen))
                                   if last_seen is not None else "-"),
            })

        # the stats in the order a profile leads with them: the ranked one, the leaderboard ones, then the rest
        definitions = [d for d in player_type.stats.values() if not d.is_hidden]
        leading = [d for d in definitions if d is main or d.is_main or d.is_leaderboard]
        leading.sort(key=lambda d: d is not main)
        ordered = leading + [d for d in definitions if d not in leading]
        stats = []
        for definition in ordered if every_stat or not leading else leading:
            values = [em.stat_manager.read_value(entity, definition.stat_key, config) for entity in entities]
            stats.append({
                "stat_key": definition.stat_key, "display_name": definition.display_name,
                "leading": definition in leading, "is_derived": definition.is_derived,
                "values": values, "texts": [_plain(definition.stat_type, value) for value in values],
                "best": _compare_leaders(values),
            })

        facts = [
            {"key": "playtime", "name": "Playtime", "texts": [player["playtime_text"] for player in players],
             "best": _compare_leaders([player["playtime"] for player in players])},
            {"key": "awards", "name": "Awards",
             "texts": [f"{player['awards_total']:,} ({player['awards_first']:,} won)" for player in players],
             "best": _compare_leaders([player["awards_total"] for player in players])},
            {"key": "first_joined", "name": "First joined",
             "texts": [player["first_joined_text"] for player in players], "best": []},
            {"key": "last_seen", "name": "Last seen", "texts": [player["last_seen_text"] for player in players],
             "best": []},
        ]
        if main is not None:
            positions = [player["rank"]["position"] for player in players]
            facts.insert(0, {"key": "rank", "name": f"Rank by {main.display_name}",
                             "texts": [player["rank"]["text"] for player in players],
                             "best": _compare_leaders([-position if position is not None else None for position in positions])})

        return self.ok({
            "players": players,
            "ranked_by": {"stat_key": main.stat_key, "display_name": main.display_name} if main is not None else None,
            "facts": facts,
            "stats": stats,
            "stat_count": len(ordered),
            "all_stats": every_stat or not leading,
            "rows_led": [sum(1 for stat in stats if index in stat["best"]) for index in range(len(players))],
            "head_to_head": await self._head_to_head(entities),
        })

    async def _head_to_head(self, entities: list[Any]) -> dict[str, Any]:
        """
        What compared players did to each other: per event type whose attacker and victim are both players (a
        kill, an infection, a backstab), how many times each was the attacker against each other one -
        `counts` of {attacker, victim, times}, the two as indexes in the comparison. See Repository.head_to_head.
        """
        player_code = self.server.entity_manager.player_entity_type.code
        duels = {event.id: event for event in self.server.event_manager.events.values()
                 if not event.dont_save
                 and all(role in event.roles and event.roles[role].entity_type.code == player_code
                         for role in (HEAD_TO_HEAD_ATTACKER, HEAD_TO_HEAD_VICTIM))}
        index_of = {entity.id: index for index, entity in enumerate(entities)}
        rows, capped = await asyncio.to_thread(self.handler.repository.head_to_head, self.server.id,
                                               [entity.id for entity in entities], list(duels),
                                               HEAD_TO_HEAD_ATTACKER, HEAD_TO_HEAD_VICTIM, HEAD_TO_HEAD_SCAN_MAX)
        events: dict[int, dict[str, Any]] = {}
        for found in rows:
            event = duels.get(int(found["event_type_id"]))
            attacker, victim = index_of.get(int(found["attacker_id"])), index_of.get(int(found["victim_id"]))
            if event is None or attacker is None or victim is None:
                continue
            entry = events.setdefault(event.id, {"event_name": event.event_name,
                                                 "display_name": event.event_displayname or event.event_name,
                                                 "counts": []})
            entry["counts"].append({"attacker": attacker, "victim": victim, "times": int(found["times"])})
        ordered = sorted(events.values(),
                         key=lambda entry: (-sum(count["times"] for count in entry["counts"]), entry["event_name"]))
        return {"events": ordered, "capped": capped, "scan_max": HEAD_TO_HEAD_SCAN_MAX}

    async def _get_awards(self, get: dict[str, Any]) -> Response:
        """
        The awards one entity has won, most recent first, with the period each was won in.

        The daemon announces an award when it is given and then nothing ever mentions it again: a player who
        was away that evening has no way to learn they won anything. `scope_target` is what the period was
        about, which for a map period is the map - "best killer" on which map is half the fact.
        """
        _entity_type, entity, _viewer_id, _is_admin = await self._target(get)
        limit = get.get("limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
            raise RequestError("limit must be 1-50")

        rows = await asyncio.to_thread(self.handler.repository.entity_awards, entity.id, limit)
        total = await asyncio.to_thread(self.handler.repository.count_entity_awards, entity.id)
        names = self.server.period_manager
        return self.ok({
            "entity_type": entity.type.code, "target_name": entity.target_name, "name": entity.display_name,
            "total": total,
            "rows": [{
                "award_key": row["award_key"],
                # an award whose definition was deleted still has the awards it gave: its key is then its name
                "display_name": _award_name(names, row["period_kind"], row["award_key"]),
                "period_kind": row["period_kind"],
                "period_id": row["period_id"],
                "period_display_name": _period_name(names, row["period_kind"]),
                "scope_target": row.get("scope_target"),
                "rank_position": int(row["rank_position"]),
                "value": float(row["value"]),
                "won_at": _unix(row.get("ended_at") or row.get("started_at")),
                "is_open": row.get("ended_at") is None,
            } for row in rows],
        })

    async def _get_session(self, get: dict[str, Any]) -> Response:
        """
        What one player has done since they connected, and nowhere else (#209).

        `!session` used to answer with the open map period, which is a different question: a period is a map, a
        day or a week, and a visit is none of those - somebody who joined halfway through a map and stayed for
        three has no period that covers their visit, and the reply carried the period's awards and the other
        open periods, which is what `!periods` is for.

        So this is the visit and only the visit: how long, how it was spent, every stat that moved with what it
        moved from and by, and the places they have gained or lost in the server's own ranking. The before
        values are the snapshot taken when the session opened (PlayerManager.snapshot_session); nothing is
        stored for it and nothing is computed per event.

        A player who is not connected has no session: that is an error rather than an empty answer, because
        "nothing happened" and "they are not here" are different things to be told in chat.
        """
        entity_type, entity, viewer_id, is_admin = await self._target(get)
        if not entity_type.is_player:
            raise RequestError("A session is a player's: 'entity_type' must be the player type")
        session = next((candidate for candidate in self.server.player_manager.sessions.values()
                        if candidate.player is not None and candidate.player.id == entity.id), None)
        if session is None:
            raise RequestError("That player is not connected right now")

        now = time.monotonic()
        config_context = self.server.config.to_context()
        changes = []
        for key, definition in entity_type.stats.items():
            if definition.is_derived or definition.is_hidden or key not in session.start_stats:
                continue
            before, after = session.start_stats[key], self.server.entity_manager.stat_manager.read_value(
                entity, key, config_context)
            if after == before:
                continue
            gain = None
            if isinstance(before, (int, float)) and isinstance(after, (int, float))                     and not isinstance(before, bool) and not isinstance(after, bool):
                gain = after - before
            changes.append({
                "stat_key": key, "display_name": definition.display_name,
                "old": before, "new": after, "gain": gain,
                # printed the way the website prints them, for a duration or a point in time (#203)
                "display": display_value(definition.stat_type, after),
                "display_gain": display_value(definition.stat_type, gain) if gain is not None else None,
            })
        # biggest movement first: a session's answer is "what did I get", and a list in definition order buries
        # it under whatever the pack happens to declare first
        changes.sort(key=lambda change: abs(change["gain"]) if change["gain"] is not None else 0, reverse=True)

        return self.ok({
            "entity_type": entity_type.code, "target_name": entity.target_name, "name": entity.display_name,
            "state": session.state, "is_alive": session.is_alive, "team": session.team,
            "seconds": session.totals(now), "team_seconds": session.team_totals(now),
            # "connect", or "resume" when the daemon was restarted in the middle of the visit and the numbers
            # below count from there: a plugin can say which, and nothing has to pretend it knows more
            "counted_from": "resume" if session.start_is_resume else "connect",
            "display_seconds": display_value(ValueType.DURATION, session.totals(now)["total"]),
            "changes": changes,
            # the categories the changes are in (entity/sections.py), biggest movement first in each, the main
            # stat in none (the rank line heads the menu): `!session` opens these the way `!stats` does
            "sections": entity_type.sectioned([change["stat_key"] for change in changes], [],
                                              main.stat_key if (main := self.server.main_stat(entity_type)) else None),
            "rank": await self._session_rank(entity_type, entity, session, viewer_id, is_admin),
            "player_info": await self._player_info(entity_type, entity, viewer_id, is_admin),
        })

    async def _session_rank(self, entity_type: Any, entity: Any, session: Any, viewer_id: str | None = None,
                            is_admin: bool = True) -> dict[str, Any]:
        """
        Where they stand in the server's ranking now, and how far they have moved this visit.

        `moved` is positive for places **gained**, because a rank improves as its number falls and "+3" meaning
        "three worse" is the kind of thing a player reads exactly backwards. It is null when either end has no
        place to compare: somebody whose stat had no value when they connected has not moved from 0th.
        """
        definition = self.server.main_stat(entity_type)
        if definition is None:
            return {}
        value = self.server.entity_manager.stat_manager.read_value(
            entity, definition.stat_key, self.server.config.to_context())
        position = None
        rules = self.server.ranking_rules() if entity_type.is_player else None
        # a rank they hide is nobody else's to read (!getsession): no place, and no places moved
        hidden = bool(getattr(entity, "hide_rank", False) and viewer_id != entity.target_name and not is_admin)
        if value is not None and not hidden and (rules is None or rules.keeps(entity.target_name, None)):
            position = await asyncio.to_thread(self.handler.repository.stat_rank, definition.id,
                                               definition.stat_type, value, entity.id, True, rules)
        start = None if hidden else (session.start_rank or None)
        # what this visit did to the stat itself, 0 included: "+0" is an answer, no number is not
        gain = None
        before = session.start_stats.get(definition.stat_key)
        if all(isinstance(one, (int, float)) and not isinstance(one, bool) for one in (before, value)):
            gain = value - before
        return {
            "stat_key": definition.stat_key, "display_name": definition.display_name, "value": value,
            **_display(definition.stat_type, value),
            "gain": gain, "display_gain": display_value(definition.stat_type, gain) if gain is not None else None,
            "hidden": hidden,
            "position": position, "start": start,
            "moved": None if (position is None or start is None) else start - position,
            "total": max(position or 0, await asyncio.to_thread(self.handler.repository.stat_ranked_count,
                                                                definition.id, definition.stat_type, True, rules)),
        }

    async def _get_period(self, get: dict[str, Any]) -> Response:
        """
        The period running right now: what it has counted, and what it would give out if it ended here.

        Entirely from memory - an open period's counters are not in the database yet, which is the whole
        reason this exists. Two questions, one answer:

        * with `target_name`, what that entity has gained since the period opened. "What have I done this map"
          and "how am I doing today" are the same question asked of a different kind of period, and neither
          could be asked at all before: every other `get` reads all-time totals.
        * always, `awards` - the awards the period would give if it closed now, computed by the same
          `compute_awards` that really gives them when it does. A map's top is not its leaderboard: it is
          whoever is winning the award the map hands out.

        Without `kind` it is the finest open period (the lowest `level`), which is the map on a pack that has
        one - the period a player notices. A round is finer still, but it is a part of the map (`is_part`, #535)
        and is only the default while no map period is open.
        """
        manager = self.server.period_manager
        kind = get.get("kind")
        if kind is not None and not isinstance(kind, str):
            raise RequestError("'kind' must be a period kind")
        if kind:
            period = manager.open.get(kind)
            if kind not in manager.types:
                raise RequestError(f"Unknown period '{kind}'")
            if period is None:
                raise RequestError(f"No '{kind}' period is open right now")
        else:
            # the finest open one: a type with no level is the widest thing there is, so it sorts last, and a
            # part of a wider kind (a round of the map) only comes before nothing
            parts = {ptype.kind for ptype in manager.types.values() if is_part(ptype, manager.types.values())}
            candidates = sorted(manager.open.values(),
                                key=lambda p: (p.kind in parts,
                                               manager.types[p.kind].level is None
                                               if p.kind in manager.types else True,
                                               (manager.types[p.kind].level or 0) if p.kind in manager.types else 0))
            if not candidates:
                raise RequestError("No period is open right now")
            period = candidates[0]

        limit = get.get("limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
            raise RequestError("limit must be 1-50")

        gained: list[dict[str, Any]] = []
        target_name = get.get("target_name")
        if target_name is not None:
            _entity_type, entity, _viewer_id, _is_admin = await self._target(get)
            gained = _period_gains(self.server, period, entity.id)

        return self.ok({
            "kind": period.kind,
            "display_name": _period_name(manager, period.kind),
            "period_id": period.id,
            "scope_target": period.scope_target,
            "started_at": _unix(period.started_at),
            "seconds": max(0, int(time.time() - period.started_at.timestamp())),
            "players": len(period.players),
            "entities": len(period.meta),
            "target_name": target_name if gained or target_name is None else target_name,
            "gained": gained,
            "awards": await self._visible_awards(period, limit),
            # every kind that is open, so a menu can offer "this map" and "today" without asking again
            "open_kinds": [{"kind": open_period.kind, "display_name": _period_name(manager, open_period.kind),
                            "period_id": open_period.id, "scope_target": open_period.scope_target}
                           for open_period in manager.open.values()],
        })

    async def _visible_awards(self, period: Any, limit: int) -> list[dict[str, Any]]:
        """
        _period_awards() as everybody may read it: a player who hid their rank or their profile keeps the place and
        the value without the name and the id, as on the website (serializers.without_hidden_winners).
        """
        awards = _period_awards(self.server, period, limit)
        winners = {row["entity_id"] for award in awards for row in award["rows"]
                   if row["entity_type"] == PLAYER_ENTITY_TYPE}
        hidden = await asyncio.to_thread(self.handler.repository.hidden_players, winners) if winners else set()
        for award in awards:
            for row in award["rows"]:
                if row.pop("entity_id") in hidden:
                    row.update(target_name=None, name=HIDDEN_PLAYER_NAME)
        return awards

    async def _get_entity(self, get: dict[str, Any]) -> Response:
        em = self.server.entity_manager
        entity_type = em.get_entity_type(code=get.get("entity_type"))
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{get.get('entity_type')}'")
        # a country or a clan has no stats of its own: its content is what its people did together (#381)
        if entity_type in em.group_types():
            return await self._get_group({**get, "entity_type": entity_type.code})
        entity_type = self._filter_super_type(entity_type)[0]   # a Nemesis map is a map
        viewer_id, viewer_is_admin = self._viewer(get)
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
        main = self.server.main_stat(entity_type)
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
                                          "infos": {key: d.display_name for key, d in info_definitions.items()}},
                        # and how to print the durations and points in time ("2h 06m", "5m ago"): the plugin
                        # only sees numbers. Only the keys whose raw value would read wrong are listed.
                        "display_values": {"stats": _display_values(stat_definitions, stats)},
                        # the type's main stat (a player's skill): in no section, shown first, above them
                        "main_stat": ({"key": main.stat_key, "name": main.display_name}
                                      if main is not None and main.stat_key in stat_definitions else None),
                        # the categories they are shown in (entity/sections.py): `!stats` opens these as a menu
                        # first, each one's stats in stat_order and its infos
                        "sections": entity_type.sectioned(
                            [key for key in sorted(stat_definitions, key=lambda key: (
                                entity.stats[key].modified_at if key in entity.stats
                                and entity.stats[key].modified_at is not None else datetime.min), reverse=True)],
                            list(info_definitions), main.stat_key if main is not None else None),
                        }
        if entity_type.favourites_available:
            # "Favourite team: Zombies" without the plugin knowing what a team is: the pack tagged the stats
            # with what they are about (value_config.category) and the daemon adds them up per group.
            all_values = {key: em.stat_manager.read_value(entity, key, config_context)
                          for key in entity_type.stats}
            result["favourites"] = {
                row["group"]: {"entity_type": row["entity_type"], "target_name": row["target_name"],
                               "name": self._category_name(em, row["entity_type"], row["target_name"]),
                               "label": self._favourite_label(em, row), "value": row["value"]}
                for row in entity_type.favourites(lambda d: all_values.get(d.stat_key))
            }
        if entity_type.is_player:
            await self._player_breakdowns(get, entity, result)
            result["player_info"] = await self._player_info(entity_type, entity, viewer_id, viewer_is_admin)
        if entity_type.is_player and viewer_id == entity.target_name:
            result["privacy"] = {"hide_rank": entity.hide_rank, "hide_profile": entity.hide_profile}
        elif entity_type.is_player and viewer_is_admin:
            result["privacy"] = {"hide_rank": entity.hide_rank, "hide_profile": entity.hide_profile}
        return self.ok(result)

    async def _player_breakdowns(self, get: dict[str, Any], entity: Any, result: dict[str, Any]) -> None:
        """
        A player's breakdowns (EntityType.breakdown_period) in a `get entity` reply.

        `favourites.<type>` always: their favourite map, next to the favourite team and weapon, so "Favourite map:
        ze_frostdrake" needs nothing more from the plugin. With `"breakdown": "map"` the reply also carries
        `breakdown`, what the player did on one map - `"breakdown_target"`, or the map being played right now
        when it is left out, which is the `!mapstats` a chat command wants without knowing the map's name.
        """
        em = self.server.entity_manager
        repository = self.handler.repository
        now = utcnow()
        player_type = em.player_entity_type
        favourites = result.get("favourites") or {}
        for scope_type, spec in breakdown.favourite_specs(player_type, em):
            presence, stats = await asyncio.to_thread(breakdown.read_player, repository, self.server.id,
                                                      scope_type.id, scope_type.breakdown_period, entity.id, now)
            totals = breakdown.describe(player_type, presence, stats, include_hidden=True)
            row = breakdown.favourite(scope_type, totals, spec, player_type)
            favourites[row["group"]] = {"entity_type": row["entity_type"], "target_name": row["target_name"],
                                        "name": self._category_name(em, row["entity_type"], row["target_name"]),
                                        "label": self._favourite_label(em, row), "value": row["value"]}
        if favourites:
            # in the order the pack declared them (data.favourites), so a plugin listing them reads them that way
            order = [row["group"] for row in breakdown.order_favourites(
                player_type, [{"group": key} for key in favourites])]
            result["favourites"] = {key: favourites[key] for key in order}

        code = get.get("breakdown")
        if code is None:
            return
        scope_type = em.get_entity_type(code=code) if isinstance(code, str) else None
        if scope_type is None or not scope_type.keeps_breakdown:
            raise RequestError(f"'{code}' keeps no breakdown of its players' stats")
        target = get.get("breakdown_target")
        if target is None and scope_type.breakdown_period is None:
            # a breakdown kept by event (#776, a boss) has no period that says which one is "now"
            raise RequestError(f"'{code}' keeps its breakdown by event: name the 'breakdown_target'")
        if target is None:
            period = self.server.period_manager.open.get(scope_type.breakdown_period)
            target = period.scope_target if period is not None else None
            if target is None:
                raise RequestError(f"No '{scope_type.breakdown_period}' period is open: name the "
                                   f"'breakdown_target'")
        scope = scope_type.get_entity_by_targetname(target) if isinstance(target, str) else None
        scope_id = scope.id if scope is not None else (
            await asyncio.to_thread(repository.find_entity, scope_type.id, target) if isinstance(target, str) else None)
        if scope_id is None:
            raise RequestError(f"Unknown {scope_type.code} '{target}'")
        presence, stats = await asyncio.to_thread(breakdown.read_scope, repository, self.server.id, scope_type.id,
                                                  scope_type.breakdown_period, scope_id, [entity.id], now)
        totals = breakdown.describe(em.player_entity_type, presence, stats, key="player_id").get(entity.id)
        values = dict(totals["values"]) if totals is not None else {"periods": 0, "seconds": 0}
        columns = breakdown.stat_columns(em.player_entity_type)
        result["breakdown"] = {
            "entity_type": scope_type.code, "target_name": target,
            "name": scope.display_name if scope is not None else target,
            "periods": values.pop("periods"), "seconds": values.pop("seconds"),
            "stats": values,
            "display_names": {column["stat_key"]: column["display_name"] for column in columns},
        }

    @staticmethod
    def _category_name(entity_manager: Any, type_code: str, target_name: Any) -> Any:
        """A favourite's display name, so a chat message says "Zombies" rather than "zombies"."""
        category_type = entity_manager.get_entity_type(code=type_code)
        entity = (category_type.get_entity_by_targetname(target_name)
                  if category_type is not None and isinstance(target_name, str) else None)
        return entity.display_name if entity is not None else target_name

    @staticmethod
    def _favourite_label(entity_manager: Any, row: dict[str, Any]) -> str:
        """What a favourite is one of ("Weapons"): the pack's own name for it, else its type's, else its group."""
        category_type = entity_manager.get_entity_type(code=row["entity_type"])
        return row.get("display_name") or (category_type.display_name if category_type is not None else row["group"])

    async def _get_leaderboard(self, get: dict[str, Any]) -> Response:
        """
        The best entities of a type by one stat. `entity_type` defaults to player; without `stat_key` the type's main
        stat is used (Server.main_stat: the server's main_player_stat for players).

        With `group` ({"entity_type": "clan", "target_name": ...}) only the members of that clan or country are
        ranked, by any stat its page shows that is stored (`rankable` in `get group`), not only the leaderboard ones.

        A player who hides their rank or profile is in no ranking, for anybody: not for an admin, nor for themselves.
        """
        if get.get("group") is not None:
            return await self._get_group_top(get)
        em = self.server.entity_manager
        type_code, stat_key = get.get("entity_type", PLAYER_ENTITY_TYPE), get.get("stat_key")
        entity_type = em.get_entity_type(code=type_code) if isinstance(type_code, str) else None
        if entity_type is None:
            raise RequestError(f"Unknown entity type '{type_code}'")
        # the best countries or clans are ranked by what their people did together (#381): `!getstats country`
        if entity_type in em.group_types() and stat_key is None:
            return await self._get_groups({**get, "entity_type": entity_type.code})
        # a filter sub-type is its super type narrowed (#319): `!getstats nemesis_maps` ranks the Nemesis maps
        entity_type, part, info_filter, stat_filter = self._filter_super_type(entity_type)
        if stat_key is None:
            # ...by its own choice of the super type's stats when it makes one (#347), as on the website
            chosen = self.server.main_stat(part) if part is not None else None
            definition = chosen if chosen is not None and entity_type.stats.get(chosen.stat_key) is chosen \
                else self.server.main_stat(entity_type)
            if definition is None:
                raise RequestError(f"'{entity_type.code}' has no leaderboard stat")
        else:
            definition = entity_type.stats.get(stat_key) if isinstance(stat_key, str) else None
        if definition is None or definition.is_derived or not definition.is_leaderboard:
            raise RequestError("Unknown stat, or it is not a leaderboard stat")
        limit = get.get("limit", 10)
        offset = get.get("offset", 0)
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (limit, offset)) or limit > 100:
            raise RequestError("limit must be 0-100 and offset >= 0")

        # unsaved changes are not in the database yet: flush first so the ranking is current
        await self.server.flush()
        rows = await asyncio.to_thread(
            self.handler.repository.get_leaderboard, definition.id, definition.stat_type, limit, offset,
            entity_type.is_player, info_filter, stat_filter,
            self.server.ranking_rules() if entity_type.is_player else None,
        )
        for row in rows:
            row.update(_display(definition.stat_type, row.get("value")))
        # `entity_type` is what each row is (a map, which opens as one); `type_name` is what was ranked
        return self.ok({"entity_type": entity_type.code, "subtype": part.code if part is not None else None,
                        "type_name": (part or entity_type).display_name, "stat_key": definition.stat_key,
                        "display_name": definition.display_name, "rows": rows})

    def _filter_super_type(self, entity_type: Any) -> tuple[Any, Any, tuple[int, str] | None,
                                                            tuple[int, str, str, Any] | None]:
        """
        (the type its entities are, the filter sub-type or None, an info filter, a stat filter) for a ranking.

        A filter sub-type (#319) has no entities of its own: the Nemesis maps are the maps whose `type` info
        holds "Nemesis", the maps played a lot those whose `rounds` stat is >= 50 (#329). Anything else is
        itself, unfiltered.
        """
        em = self.server.entity_manager
        rule = entity_type.subtype
        link = em.subtype_link(entity_type) if rule is not None and not rule.groups else None
        if link is None or link[0] is entity_type:
            return entity_type, None, None, None
        super_type, key = link
        if rule.source == "stat":
            column = key.stat_type.column
            try:
                value: Any = float(rule.value) if column != "value_text" else rule.value
            except ValueError:
                value = rule.value
            return super_type, entity_type, None, (key.id, column, rule.op, value)
        return super_type, entity_type, (key.id, rule.value), None

    # ----------------------------------------------------------------------------------
    # Groups of players: a clan, a country (#304)
    # ----------------------------------------------------------------------------------
    async def _group_rows(self, get: dict[str, Any]) -> tuple[Any, Any, Any, list[dict[str, Any]]]:
        """
        (group type, the player info linking to it, the stat it is ranked by or None, every group best first).

        Ranked the way the website ranks it (data.group_ranking, #680): the members' stat the type names, else
        their main one, as what one member holds on average (the default) or all of it added up. A point in time
        is always its latest. `self._group_how` says which, for the answer.
        """
        em = self.server.entity_manager
        code = get.get("entity_type", "clan")
        # any type whose data.subtype groups another one's entities (#319): a clan, a country, a pack's own
        groups = {entity_type.code: entity_type for entity_type in em.group_types()}
        group_type = groups.get(code) if isinstance(code, str) else None
        if group_type is None:
            raise RequestError("'entity_type' must be one of: " + ", ".join(sorted(groups)))
        player_type, link = em.subtype_link(group_type)
        chosen_key, how = group_type.group_ranking

        def rankable(definition: Any) -> bool:
            return definition is not None and not definition.is_derived and not definition.is_hidden and (
                definition.stat_type.is_cumulative or definition.stat_type is ValueType.TIME)

        chosen = player_type.stats.get(chosen_key) if chosen_key else None
        stat = chosen if rankable(chosen) else self.server.main_stat(player_type)
        if stat is not None and (stat.is_derived or not (stat.stat_type.is_cumulative
                                                          or stat.stat_type is ValueType.TIME)):
            stat = None
        by_info = group_type.ranked_by_info
        if group_type.ranked_by_players or by_info is not None:
            stat = None                           # by how many members each has, or a number of its own (a badge's)
        aggregate = "sum"
        if stat is not None:
            aggregate = "max" if stat.stat_type is ValueType.TIME else "avg" if how == "average" else "sum"
        self._group_how = "average" if aggregate == "avg" else "total"
        await self.server.flush()                 # what has not been written yet counts too
        rows = await asyncio.to_thread(self.handler.repository.group_totals, link.id,
                                       stat.id if stat else None, stat.stat_type if stat else None,
                                       aggregate, stat.initial_value if stat else None)
        if by_info is not None:
            def needed(row: dict[str, Any]) -> float:
                entity = group_type.get_entity_by_targetname(str(row["target_name"]))
                value = entity.get_info_value(by_info.info_key) if entity is not None else by_info.default_value
                return float(value or 0)
            rows = sorted(rows, key=needed, reverse=True)
        if aggregate == "avg":
            # an average of whole numbers is not one: two decimals, like the website prints it
            for row in rows:
                if row.get("value") is not None:
                    row["value"] = round(float(row["value"]), 2)
        return group_type, link, stat, rows

    async def _group_entry(self, group_type: Any, stat: Any, row: dict[str, Any]) -> dict[str, Any]:
        entity = await self.server.entity_manager.get_or_create_entity(group_type, row["target_name"], create=False)
        name = entity.get_info_value("name") if entity is not None else None
        url = entity.get_info_value("url") if entity is not None and "url" in group_type.infos else None
        value = row.get("value")
        entry = {"target_name": row["target_name"],
                 "name": name if isinstance(name, str) and name.strip() else row["target_name"],
                 "members": int(row.get("members") or 0), "value": value}
        if isinstance(url, str) and url:
            entry["url"] = url
        if stat is not None:
            entry.update(_display(stat.stat_type, value))
        return entry

    async def _get_group(self, get: dict[str, Any]) -> Response:
        """
        One clan (or country): its name, its link, how many players are in it and what they did together in
        the server's main stat, and where that puts it among the others. `player` asks for that player's own.
        """
        group_type, link, stat, rows = await self._group_rows(get)
        target = get.get("target_name")
        player_id = get.get("player")
        if target is None and isinstance(player_id, str) and player_id.strip():
            player = await self.server.entity_manager.get_or_create_entity(
                self.server.entity_manager.subtype_link(group_type)[0], player_id.strip(), create=False)
            if player is None:
                raise RequestError("Unknown player")
            target = player.get_info_value(link.info_key)
            if not isinstance(target, str) or not target:
                raise RequestError(f"Not in any {group_type.display_name.lower()}")
        if not isinstance(target, str) or not target:
            raise RequestError("Name the 'target_name' or the 'player'")
        position = next((index + 1 for index, row in enumerate(rows) if row["target_name"] == target), None)
        if position is None:
            raise RequestError("Unknown target_name")
        entry = await self._group_entry(group_type, stat, rows[position - 1])
        members_limit = get.get("members_limit", 50)
        if not isinstance(members_limit, int) or isinstance(members_limit, bool) or not 0 <= members_limit <= 100:
            raise RequestError("'members_limit' must be 0-100")
        members_type, _link = self.server.entity_manager.subtype_link(group_type)
        members = await self._group_members(group_type, target, members_limit)
        return self.ok({"entity_type": group_type.code, "group": True, "type_name": group_type.display_name,
                        **entry, "position": position, "total": len(rows), "ranking": self._group_how,
                        "stat_key": stat.stat_key if stat else None,
                        "display_name": stat.display_name if stat else "Members",
                        # what the members are, named the way their own type is ("Players"), so a plugin labels
                        # a group of any type's entities without knowing it (#319)
                        "members_type": {"code": members_type.code, "display_name": members_type.display_name},
                        **members,
                        "stats": await self._group_stats(group_type, target, entry["members"]),
                        "favourites": await self._group_favourites(group_type, target, entry["members"]),
                        "infos": await self._group_infos(group_type, target)})

    async def _group_members(self, group_type: Any, target: str, limit: int) -> dict[str, Any]:
        """
        The members of one group, best first by their own type's main stat (what their ranking list shows): the
        "Players" tab of a country's page. Players who hide their rank are left out, as on every leaderboard.
        """
        em = self.server.entity_manager
        members_type, link = em.subtype_link(group_type)
        main = self.server.main_stat(members_type)
        if main is None or main.is_derived or limit == 0:
            return {"members_stat": None, "members_list": []}
        rows = await asyncio.to_thread(self.handler.repository.get_leaderboard, main.id, main.stat_type, limit, 0,
                                       members_type.is_player, (link.id, target), None,
                                       self.server.ranking_rules() if members_type.is_player else None)
        listed = []
        for row in rows:
            name = row.get("name")
            if not name:
                cached = members_type.get_entity_by_targetname(row["target_name"])
                name = cached.display_name if cached is not None else row["target_name"]
            listed.append({"target_name": row["target_name"], "name": name, "value": row["value"],
                           "text": _plain(main.stat_type, row["value"])})
        return {"members_stat": {"stat_key": main.stat_key, "display_name": main.display_name},
                "members_list": listed}

    async def _get_group_top(self, get: dict[str, Any]) -> Response:
        """The members of one clan or country by one stat: `get leaderboard` with a `group`."""
        em = self.server.entity_manager
        group = get["group"]
        code, target = (group.get("entity_type"), group.get("target_name")) if isinstance(group, dict) else (None, None)
        group_type = em.get_entity_type(code=code) if isinstance(code, str) else None
        if group_type is None or group_type not in em.group_types():
            raise RequestError(f"'{code}' is not a group type")
        if not isinstance(target, str) or not target:
            raise RequestError("Name the group's 'target_name'")
        members_type, link = em.subtype_link(group_type)
        stat_key = get.get("stat_key")
        definition = (self.server.main_stat(members_type) if stat_key is None
                      else members_type.stats.get(stat_key) if isinstance(stat_key, str) else None)
        if definition is None or not _group_rankable(definition):
            raise RequestError("Unknown stat, or its members cannot be ranked by it")
        limit = get.get("limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 0 <= limit <= 100:
            raise RequestError("limit must be 0-100")
        await self.server.flush()
        rows = await asyncio.to_thread(
            self.handler.repository.get_leaderboard, definition.id, definition.stat_type, limit, 0,
            members_type.is_player, (link.id, target), None,
            self.server.ranking_rules() if members_type.is_player else None)
        for row in rows:
            if not row.get("name"):
                cached = members_type.get_entity_by_targetname(row["target_name"])
                row["name"] = cached.display_name if cached is not None else row["target_name"]
            row["text"] = _plain(definition.stat_type, row["value"])
        return self.ok({"entity_type": members_type.code, "type_name": members_type.display_name,
                        "stat_key": definition.stat_key, "display_name": definition.display_name,
                        "members_of": {"entity_type": group_type.code, "target_name": target,
                                       "name": self._category_name(em, group_type.code, target)},
                        "rows": rows})

    async def _group_favourites(self, group_type: Any, target: str, members: int) -> list[dict[str, Any]]:
        """
        What the members prefer together (#385): their favourite team and weapon from their categorised stats added
        up, and - players - their favourite map from their breakdowns folded into one. As the website shows them.
        """
        em = self.server.entity_manager
        members_type, link = em.subtype_link(group_type)
        repository = self.handler.repository
        rows: list[dict[str, Any]] = []
        if members_type.favourites_available:
            definitions = [definition for definition in members_type.stats.values()
                           if combined.combined_aggregate(definition) == "sum"]
            totals = await asyncio.to_thread(repository.holders_stat_totals, link.id,
                                             [definition.id for definition in definitions], [target])
            values = {row["stat_key"]: row["value"] for row in combined.combined_stats(
                members_type, definitions, members, totals.get(target, {}))}
            rows += members_type.favourites(lambda definition: values.get(definition.stat_key))
        if members_type.is_player:
            ids = await asyncio.to_thread(repository.info_holder_ids, link.id, target)
            now = utcnow()
            for scope_type, spec in breakdown.favourite_specs(members_type, em):
                presence, stats = await asyncio.to_thread(breakdown.read_players, repository, self.server.id,
                                                          scope_type.id, scope_type.breakdown_period, ids, now,
                                                          breakdown.favourite_stat_ids(members_type, spec))
                totals_by_scope = breakdown.describe(members_type, presence, stats, include_hidden=True)
                rows.append(breakdown.favourite(scope_type, totals_by_scope, spec, members_type))
            rows = breakdown.order_favourites(members_type, rows)
        result = []
        for row in rows:
            if row.get("target_name") is None:
                continue                                 # nothing yet: no favourite rather than an arbitrary one
            result.append({"group": row["group"], "label": self._favourite_label(em, row), "entity_type": row["entity_type"],
                           "target_name": row["target_name"],
                           "name": self._category_name(em, row["entity_type"], row["target_name"])})
        return result

    async def _group_infos(self, group_type: Any, target: str) -> list[dict[str, Any]]:
        """The group's own infos the website shows (a clan's tag, name, headline, link): the visible, set ones."""
        entity = await self.server.entity_manager.get_or_create_entity(group_type, target, create=False)
        if entity is None:
            return []
        result = []
        for key, definition in group_type.infos.items():
            if definition.is_hidden:
                continue
            value = entity.get_info_value(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if definition.value_entity_type is not None:
                value = self._category_name(self.server.entity_manager, definition.value_entity_type.code, value)
            result.append({"info_key": key, "display_name": definition.display_name,
                           "text": _plain(definition.value_type, value)})
        return result

    async def _group_stats(self, group_type: Any, target: str, members: int) -> list[dict[str, Any]]:
        """
        What the members of one group did together, and per member (#381): the "Their stats" tab of a clan's or a
        country's page on the website (entity/combined.py), in the same order - the server's main stat first,
        then the main ones, then the rest. `text` and `average_text` are printed already ("2h 06m", "12.5").
        """
        em = self.server.entity_manager
        player_type, link = em.subtype_link(group_type)
        definitions = [definition for definition in player_type.stats.values()
                       if not definition.is_hidden and combined.combined_aggregate(definition) is not None]
        inputs = combined.combined_inputs(player_type, definitions)
        totals = await asyncio.to_thread(self.handler.repository.holders_stat_totals, link.id,
                                         [definition.id for definition in inputs], [target])
        rows = combined.combined_stats(player_type, definitions, members, totals.get(target, {}), inputs)
        main = self.server.main_stat(player_type)
        rows.sort(key=lambda row: (row["stat_key"] != (main.stat_key if main else None), not row["is_main"]))
        result = []
        for row in rows:
            definition = player_type.stats[row["stat_key"]]
            value_type = definition.stat_type
            # the pack's own answer to what a stat is about (value_config.category): the sections of the website's
            # Stats tab, so a plugin can show them the same way
            group = definition.category.group if definition.category is not None else None
            result.append({"stat_key": row["stat_key"], "display_name": row["display_name"],
                           "category": group.replace("_", " ").title() if group else None,
                           # its members can be ranked by it: `get leaderboard` with this `group`
                           "rankable": _group_rankable(definition),
                           "value": row["value"], "average": row["average"],
                           "text": _plain(value_type, row["value"]),
                           "average_text": _plain(value_type, row["average"]) if row["average"] is not None else None})
        return result

    async def _get_groups(self, get: dict[str, Any]) -> Response:
        """The best clans (or countries) by what their players did together: the shape of `get leaderboard`."""
        limit, offset = get.get("limit", 10), get.get("offset", 0)
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (limit, offset)) or limit > 100:
            raise RequestError("limit must be 0-100 and offset >= 0")
        group_type, _link, stat, rows = await self._group_rows(get)
        page = [await self._group_entry(group_type, stat, row) for row in rows[offset:offset + limit]]
        if stat is None:
            for entry in page:
                entry["value"] = entry["members"]
        return self.ok({"entity_type": group_type.code, "group": True, "type_name": group_type.display_name,
                        "stat_key": stat.stat_key if stat else None,
                        "display_name": stat.display_name if stat else "Members", "rows": page,
                        "total": len(rows), "ranking": self._group_how})

    async def _get_server(self, get: dict[str, Any]) -> Response:
        main = self.server.main_stat(self.server.entity_manager.player_entity_type)
        # who is on the server, in a line each. The context's own `online_players` is a rule's view of every player
        # (each one's every stat and info, LazyView objects): json.dumps(default=str) sent each as a Python repr
        # string no plugin can read, and building them all on every call could take the frame past what the core
        # plugin accepts (PS_RECEIVE_BUFFER) on a full server.
        online = [{"target_name": session.unique_id, "name": session.name, "team": session.team}
                  for session in self.server.player_manager.counted_players()]
        return self.ok({**self.server.to_context(), "online_players": online, "config": self.server.config.to_context(),
                        "time": time.time(), "main_player_stat": main.stat_key if main is not None else None})


def _display(value_type: Any, value: Any) -> dict[str, str]:
    """{"display": "2h 06m"} for a duration or a time, {} otherwise (see Constants.display_value)."""
    text = display_value(value_type, value) if value is not None else None
    return {"display": text} if text is not None else {}


def _group_rankable(definition: Any) -> bool:
    """Whether a group's members can be ranked by this stat: one its page shows, and stored (a formula is not)."""
    return not definition.is_hidden and not definition.is_derived and combined.combined_aggregate(definition) is not None


def _plain(value_type: Any, value: Any) -> str:
    """A value as a plugin prints it: "2h 06m" for a duration, "12.5" rather than 12.499999, "-" for none."""
    if value is None:
        return "-"
    if value_type in (ValueType.DURATION, ValueType.TIME) and isinstance(value, float):
        value = int(round(value))
    shown = display_value(value_type, value)
    if shown is not None:
        return shown
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _display_values(definitions: dict[str, Any], values: dict[str, Any]) -> dict[str, str]:
    """key -> printed value, for the durations and points in time among `values`."""
    shown = {}
    for key, definition in definitions.items():
        text = display_value(definition.stat_type, values.get(key)) if values.get(key) is not None else None
        if text is not None:
            shown[key] = text
    return shown


def _compare_leaders(values: list[Any]) -> list[int]:
    """
    The indexes of the highest of `values` (the leaders of a compared row), none when nothing tells them apart:
    fewer than two numbers, or everybody tied - "best" about a row of zeros says nothing.
    """
    numbers = {index: value for index, value in enumerate(values)
               if isinstance(value, (int, float)) and not isinstance(value, bool)}
    if len(numbers) < 2 or len(set(numbers.values())) == 1:
        return []
    top = max(numbers.values())
    return [index for index, value in numbers.items() if value == top]


def _unix(moment: datetime | None) -> int | None:
    """A naive-UTC datetime as unix seconds: the plugins have no date parser, only a clock."""
    return None if moment is None else int(moment.replace(tzinfo=UTC).timestamp())


def _period_name(manager: Any, kind: str | None) -> str | None:
    period_type = manager.types.get(kind) if kind else None
    return period_type.display_name if period_type is not None else kind


def _award_name(manager: Any, kind: str | None, award_key: str) -> str:
    """An award's name, or its key when the definition is gone: the award it gave is still history."""
    for definition in manager.awards.get(kind, []):
        if definition.award_key == award_key:
            return definition.display_name
    for row in manager._award_rows:
        if row["period_kind"] == kind and row["award_key"] == award_key:
            return row["display_name"]
    return award_key


def _stat_by_id(server: Server, stat_id: int) -> Any:
    """A stat definition by its id: a period counter knows the id, not which type the stat belongs to."""
    for entity_type in server.entity_manager.entity_types.values():
        definition = entity_type.get_stat_by_id(int(stat_id))
        if definition is not None:
            return definition
    return None


def _period_gains(server: Server, period: Any, entity_id: int) -> list[dict[str, Any]]:
    """What one entity's stats gained while this period has been open, the biggest move first."""
    gains = []
    for (counted_entity, stat_id), value in period.counters.items():
        if counted_entity != entity_id or not value:
            continue
        definition = _stat_by_id(server, stat_id)
        if definition is None or definition.is_hidden:
            continue
        gains.append({"stat_key": definition.stat_key, "display_name": definition.display_name,
                      "value": value, **_display(definition.stat_type, value)})
    gains.sort(key=lambda gain: abs(gain["value"]), reverse=True)
    return gains


def _period_awards(server: Server, period: Any, limit: int) -> list[dict[str, Any]]:
    """
    The awards this period would give if it closed now, each with its ranks.

    `compute_awards` is the function that really gives them when the period ends, so this cannot drift from
    what will happen: it is the same ranking of the same counters, read a moment earlier.
    """
    try:
        computed = server.period_manager.compute_awards(period)
    except Exception:
        return []
    manager = server.period_manager
    by_key: dict[str, list[dict[str, Any]]] = {}
    for award_key, entity_id, rank, value in computed:
        if rank > limit:
            continue
        type_code, target_name = period.meta.get(entity_id, (None, None))
        entity_type = server.entity_manager.get_entity_type(code=type_code) if type_code else None
        entity = entity_type.get_entity_by_id(entity_id) if entity_type is not None else None
        by_key.setdefault(award_key, []).append({
            "rank": rank,
            "entity_id": entity_id,
            "entity_type": type_code,
            "target_name": target_name,
            "name": (getattr(entity, "display_name", None) if entity is not None else None) or target_name,
            "value": value,
        })
    return [{"award_key": award_key,
             "display_name": _award_name(manager, period.kind, award_key),
             "rows": sorted(rows, key=lambda row: row["rank"])}
            for award_key, rows in by_key.items()]


# ======================================================================================
# trigger
# ======================================================================================
class TriggerRequest(Request):
    """
    Process one event NOW and get the resulting stat changes back (e.g. to show "+2 points" in chat):
      {"method":"trigger","trigger":{"event":"player_death","data":{...}}}
    Unlike push/event it has no `seq` (it is not replayed). It is logged like any other event. Without `report` every
    change is returned. While the ranking is paused (#753) it is processed as paused: no change.
    """

    async def run(self) -> Response | None:
        trigger = self.section("trigger")
        name = trigger.get("event")
        if not isinstance(name, str):
            raise RequestError("Missing 'event' name")
        try:
            changes = await self.server.event_manager.process_event(name, trigger.get("data") or {},
                                                                    paused=self.server.ranking_paused
                                                                    or self.server.pause_in_effect())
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
