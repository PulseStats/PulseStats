#!/usr/bin/env python3
"""
One-off: import a pack file (games/css_default.json) into the *_defaults tables of a game.

    python tools/import_pack_to_defaults.py --pack games/css_default.json --game css
    python tools/import_pack_to_defaults.py --pack games/cssze.json --game cssze --prune
    python tools/import_pack_to_defaults.py --pack games/css_default.json --game css --dry-run

Run it from the repository folder (the one with pulsestats/ and schema.sql). It connects with the same environment
variables as the daemon (PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME) and needs the game row to exist already (pulsestats_games.short_name).

What it does
  1. VALIDATES the whole pack with the daemon's own classes before writing anything: field rules, value types,
     every if/elif/else expression, roles, events, and that expressions only use names that exist (event, server,
     config, now, this and the roles of THAT event). A typo is reported here instead of becoming a warning on every
     server cloned from the defaults.
  2. Creates the *_defaults tables if missing (they are in schema.sql).
  3. Upserts everything in ONE transaction (all or nothing). Re-running it updates rows in place, same ids.
  4. --prune also deletes default stats/infos/entities/events that are no longer in the file (default: keep them).
The built-in entity types 'player' and 'server' are added to the defaults automatically, stats need them.
A built-in event (player_connect, player_state...) is the daemon's: a pack may only give it `listeners`
({"event_name": "player_state", "listeners": [...]}), the rest of its default row comes from event/builtin.py.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulsestats.entity.EntityType import EntityType, stored_pack_data    # noqa: E402
from pulsestats.entity.info.info import EntityInfoDefinition             # noqa: E402
from pulsestats.entity import links as link_specs                         # noqa: E402
from pulsestats.Constants import ValueType                                # noqa: E402
from pulsestats.entity.stat.stat import EntityStatDefinition, StatCategory  # noqa: E402
from pulsestats.event.Event import Event                                  # noqa: E402
from pulsestats.event.listeners import parse_listeners                    # noqa: E402
from pulsestats.event.builtin import BUILTIN_EVENTS, BUILTIN_EVENT_NAMES  # noqa: E402
from pulsestats.period.PeriodManager import award_config, parse_award_config  # noqa: E402
from pulsestats.resolvers.Evaluator import Evaluator                     # noqa: E402
from pulsestats.resolvers.ValueResolver import TEMPLATE_TOKEN, is_color_token  # noqa: E402
from pulsestats.resolvers.ValueResolver import operand_expressions as value_expressions  # noqa: E402
from pulsestats.utils.common import valid_target_name, validate_data     # noqa: E402
from pulsestats.utils.packfile import read_pack                         # noqa: E402

BUILTIN_TYPES = {"player": "Players", "server": "Servers"}
BASE_NAMES = {"event", "server", "config", "now", "this", "variables"}  # always available to rule expressions
CONSTANT_NAMES = {"true", "false", "null"}


# =============================================================================================== validation
def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    """json `object_pairs_hook`: a key written twice in one object would silently keep only the last value."""
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def load_pack(path) -> dict:
    """Read a pack file. Raises ValueError for invalid JSON and for a key that appears twice in the same object."""
    # `extends` resolved (#291): next to the file, then in the shipped games/, which a pack made in the panel
    # (packs/, a folder of its own) is usually built on
    folders = tuple(dict.fromkeys((Path(path).resolve().parent, Path(__file__).resolve().parent.parent / "games")))
    return read_pack(path, object_pairs_hook=_reject_duplicate_keys, folders=folders)


def names_used(expression) -> set[str]:
    """Top-level variable names an expression reads (function names and true/false/null excluded)."""
    if not isinstance(expression, str):
        return set()
    found = {n.id for n in ast.walk(ast.parse(expression.strip(), mode="eval")) if isinstance(n, ast.Name)}
    return found - set(Evaluator.FUNCTIONS) - CONSTANT_NAMES


def stat_refs(expression) -> list[tuple]:
    """(base name or None, 'stats'|'infos', key) for things like attacker.stats.kills, this.infos.slot, or stats.kills."""
    if not isinstance(expression, str):
        return []
    refs = []
    for n in ast.walk(ast.parse(expression.strip(), mode="eval")):
        if isinstance(n, ast.Attribute):
            v = n.value
            if isinstance(v, ast.Attribute) and v.attr in ("stats", "infos") and isinstance(v.value, ast.Name):
                refs.append((v.value.id, v.attr, n.attr))
            elif isinstance(v, ast.Name) and v.id in ("stats", "infos"):
                refs.append((None, v.id, n.attr))          # formula style: stats.kills
    return refs


def award_columns(item: dict) -> dict:
    """An award with both columns filled: value_config always, value_expression when the value is one plain expression."""
    config = award_config(item)
    plain = config["value"] if isinstance(config["value"], str) and not config.get("variables") else None
    return {**item, "value_config": config, "value_expression": item.get("value_expression") or plain}


def operand_expressions(value) -> list:
    """A parsed value: the expression itself, or every condition and value of an if/elif/else list (nested ones too)."""
    if not isinstance(value, list):
        return [value]
    out = []
    for condition in value:
        out.append(condition.expression)
        out += operand_expressions(condition.then_expression)
    return out


def rule_expressions(definition: EntityStatDefinition, rule) -> list:
    """Every expression one rule block can evaluate (its variables, conditions, values and plain operands)."""
    out = []
    for value in rule.variables.values():
        out += operand_expressions(value)
    for op in rule.operations:
        out += operand_expressions(op.value if op.rules is None else op.rules)
    return out


def variables_used(expression: str) -> set[str]:
    """The X of every `variables.X` an expression reads."""
    return {n.attr for n in ast.walk(ast.parse(expression.strip(), mode="eval"))
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "variables"}


def config_refs(expression) -> list[str]:
    """Dotted paths an expression reads from `config`: config.ChatTag -> 'ChatTag', config.a.b -> 'a.b'."""
    if not isinstance(expression, str):
        return []
    tree = ast.parse(expression.strip(), mode="eval")
    inner = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}   # skip the inner links of a chain
    refs = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and id(n) not in inner:
            parts, cur = [], n
            while isinstance(cur, ast.Attribute):
                parts.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name) and cur.id == "config":
                refs.append(".".join(reversed(parts)))
    return refs



def notification_keys(bundle: dict) -> list[tuple[str, str]]:
    """(where, key) for every message a rule of the pack names by key: {"key": "notify..."} in a notification."""
    found: list[tuple[str, str]] = []

    def walk(value, where):
        if isinstance(value, dict):
            for name, item in value.items():
                if name == "notification" and isinstance(item, dict):
                    for recipient, message in item.items():
                        if isinstance(message, dict) and isinstance(message.get("key"), str):
                            found.append((f"{where}.notification.{recipient}", message["key"]))
                walk(item, f"{where}.{name}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{where}[{index}]")

    for section, key in (("stats", "stat_key"), ("infos", "info_key"), ("events", "event_name")):
        for item in bundle.get(section) or []:
            if isinstance(item, dict):
                walk(item, f"{section}[{item.get(key)}]")
    return found

def validate_pack(bundle: dict) -> list[str]:
    errors: list[str] = []

    def guard(label, fn):
        try:
            return fn()
        except (ValueError, KeyError, TypeError) as e:
            errors.append(f"{label}: {e}")
            return None

    # ---- entity types -------------------------------------------------------------------------------
    types: dict[str, EntityType] = {code: EntityType(0, code, name) for code, name in BUILTIN_TYPES.items()}
    for item in bundle.get("entity_types") or []:
        label = f"entity_types[{item.get('code')}]"
        def check(item=item):
            validate_data(EntityType.FIELDS, item)
            if "data" in item:
                EntityType.check_data(item["data"])
            types[item["code"]] = EntityType(0, item["code"], item["display_name"], item.get("data"))
        guard(label, check)

    # ---- infos ----------------------------------------------------------------------------------------
    seen = set()
    info_definitions: dict[tuple[str, str], EntityInfoDefinition] = {}
    for item in bundle.get("infos") or []:
        label = f"infos[{item.get('entity_type')}.{item.get('info_key')}]"
        def check(item=item):
            validate_data(EntityInfoDefinition.FIELDS, item)
            if "web_only" in item and not isinstance(item["web_only"], bool):
                raise ValueError("web_only must be a boolean")
            if item["entity_type"] not in types:
                raise ValueError(f"unknown entity type '{item['entity_type']}'")
            key = (item["entity_type"], item["info_key"])
            if key in seen:
                raise ValueError("duplicate")
            seen.add(key)
            info_config = item.get("value_config")
            value_type = info_config["type"] if info_config else item.get("value_type")
            default_value = info_config["initial"] if info_config else item.get("default_value")
            item["value_type"], item["default_value"] = value_type, default_value
            definition = EntityInfoDefinition(0, item["info_key"], item["display_name"], item.get("description"),
                                              value_type, default_value, item.get("is_hidden", False),
                                              value_config=info_config)
            info_definitions[key] = definition
            target = definition.value_entity_type_code          # entity_<type>: the daemon skips it when <type> is missing
            if target is not None and target not in types:
                raise ValueError(f"value_type '{value_type}' names an unknown entity type '{target}'")
        guard(label, check)

    # ---- default entities ------------------------------------------------------------------------------
    seen_entities = set()
    for item in bundle.get("entities") or []:
        label = f"entities[{item.get('entity_type')}.{item.get('target_name')}]"
        def check(item=item):
            unknown = set(item) - {"entity_type", "target_name", "display_name", "data", "infos", "links"}
            if unknown:
                raise ValueError(f"unknown fields {sorted(unknown)}")
            entity_type = item.get("entity_type")
            if entity_type not in types:
                raise ValueError(f"unknown entity type '{entity_type}'")
            target_name = item.get("target_name")
            if valid_target_name(target_name) != target_name:
                raise ValueError("target_name must be a non-empty valid target name (max 128)")
            display_name = item.get("display_name")
            if display_name is not None and (not isinstance(display_name, str) or not 0 < len(display_name) <= 128):
                raise ValueError("display_name must be a non-empty string (max 128)")
            data = item.get("data")
            if data is not None and not isinstance(data, dict):
                raise ValueError("data must be an object")
            if isinstance(data, dict) and "image" in data and not isinstance(data["image"], str):
                raise ValueError("data.image must be a path or a URL")
            if "links" in item and isinstance(data, dict) and "links" in data:
                raise ValueError("links is given twice: as links and as data.links")
            links = entity_data(item).get("links")
            if links is not None:
                link_specs.parse_links(links, "links")
            key = (entity_type, target_name)
            if key in seen_entities:
                raise ValueError("duplicate")
            seen_entities.add(key)
            values = item.get("infos", {})
            if not isinstance(values, dict):
                raise ValueError("infos must be an object")
            for info_key, value in values.items():
                definition = info_definitions.get((entity_type, info_key))
                if definition is None:
                    raise ValueError(f"unknown info '{info_key}' for entity type '{entity_type}'")
                if not definition.check_value(value):
                    raise ValueError(f"info '{info_key}' must be a {definition.value_type_str}")
        guard(label, check)

    # ---- events (first, stats are checked against them) ------------------------------------------------------
    events: dict[str, Event] = {}
    for d in BUILTIN_EVENTS:     # stats may react to the built-in events
        ev = Event(0, d["event_name"], d["event_displayname"], event_data=d["event_data"])
        ev.set_roles({k: types[t] for k, t in d["roles"].items()})
        events[ev.event_name] = ev

    def check_listeners(item, roles):
        for index, listener in enumerate(parse_listeners(item.get("listeners"), item["event_name"])):
            for recipient in listener.notification:
                if recipient != "broadcast" and (recipient not in roles or not roles[recipient].is_player):
                    raise ValueError(f"listeners[{index}]: notification recipient '{recipient}' must be a "
                                     f"player role of the event or 'broadcast'")

    seen_builtin = set()
    for item in bundle.get("events") or []:
        label = f"events[{item.get('event_name')}]"
        def check(item=item):
            if item.get("event_name") in BUILTIN_EVENT_NAMES:       # as EventManager.set_builtin_listeners
                name = item["event_name"]
                extra = sorted(k for k in item if k not in ("event_name", "listeners") and not k.startswith("_"))
                if extra:
                    raise ValueError(f"a built-in event: only its 'listeners' can be set (not {', '.join(extra)})")
                if name in seen_builtin:
                    raise ValueError("duplicate")
                seen_builtin.add(name)
                check_listeners(item, {key: role.entity_type for key, role in events[name].roles.items()})
                return
            validate_data(Event.FIELDS, item)
            name = item["event_name"]
            if name in events:
                raise ValueError("duplicate")
            if item.get("event_override_name") == name:
                raise ValueError("an event cannot override itself")
            roles = {}
            for role_key, type_code in (item.get("roles") or {}).items():
                if type_code not in types:
                    raise ValueError(f"role '{role_key}' uses unknown entity type '{type_code}'")
                roles[role_key] = types[type_code]
            if item.get("event_entity_type") and item["event_entity_type"] not in types:
                raise ValueError(f"unknown event_entity_type '{item['event_entity_type']}'")
            ev = Event(0, name, item["event_displayname"], event_data=item.get("event_data"),
                       event_override_name=item.get("event_override_name"))
            ev.set_roles(roles)
            check_listeners(item, roles)
            events[name] = ev
        guard(label, check)

    # ---- stats ------------------------------------------------------------------------------------------------
    # which stat/info keys exist per entity type (derived stats are not readable from `stats`, they are computed on read)
    avail = {"stats": {}, "infos": {}}
    for it in bundle.get("stats") or []:
        if "formula" not in (it.get("value_config") or {}):
            avail["stats"].setdefault(it.get("entity_type"), set()).add(it.get("stat_key"))
    for it in bundle.get("infos") or []:
        avail["infos"].setdefault(it.get("entity_type"), set()).add(it.get("info_key"))
    # a notification also reads the derived stats, and has a change/delta/old/new variable for every stat of every role
    all_stats: dict[str, set] = {}
    for it in bundle.get("stats") or []:
        all_stats.setdefault(it.get("entity_type"), set()).add(it.get("stat_key"))

    def check_refs(expressions, own_type, roles, where):
        for expression in expressions:
            for base, kind, key in stat_refs(expression):
                type_code = own_type if base in (None, "this") else "server" if base == "server" else (roles[base].entity_type.code if base in roles else None)
                if type_code is not None and key not in avail[kind].get(type_code, set()):
                    raise ValueError(f"{where}: reads {kind[:-1]} '{key}' of '{type_code}', which does not exist in this pack")

    def generated_variables(roles, this_type=None):
        # a notification also has this_<stat>_change/_delta/_old/_new for the entity whose stat changed (`this`)
        typed = [(role_key, role.entity_type.code) for role_key, role in roles.items()]
        if this_type is not None:
            typed.append(("this", this_type))
        return {f"{role_key}_{stat_key}_{suffix}" for role_key, type_code in typed
                for stat_key in all_stats.get(type_code, ()) for suffix in ("change", "delta", "old", "new")}

    config_keys = set((bundle.get("server_config") or {}) if isinstance(bundle.get("server_config"), dict) else ())

    def check_notification_refs(expression, roles, where, this_type=None):
        for base, kind, key in stat_refs(expression):
            type_code = ("server" if base == "server" else this_type if base == "this"
                         else roles[base].entity_type.code if base in roles else None)
            known = (all_stats if kind == "stats" else avail["infos"]).get(type_code, set())
            if type_code is not None and key not in known:
                raise ValueError(f"{where} reads {kind[:-1]} '{key}', which does not exist in this pack")

    def check_notification_enabled(expression, event_name, roles, this_type):
        """`enabled` runs where the message is rendered: `this` is the entity whose stat changed, and `variables` only
        holds the generated ones."""
        where = f"event '{event_name}': notification enabled"
        bad = names_used(expression) - BASE_NAMES - set(roles)
        if bad:
            raise ValueError(f"{where} uses unknown names {sorted(bad)}")
        # the same check a template gets: a config key that does not exist cannot be seen at registration
        # (`enabled` is only checked for syntax there), and at render time it raises, which drops the whole
        # notification and leaves one warning behind - a switch that silently turns the message off forever
        for path in config_refs(expression):
            if path not in config_keys:
                raise ValueError(f"{where} reads config '{path}', which is not in server_config")
        if isinstance(expression, str):
            unknown = variables_used(expression) - generated_variables(roles, this_type)
            if unknown:
                raise ValueError(f"{where} reads unknown variables {sorted(unknown)} (it has <role>_<stat>_change, _delta, _old, _new)")
        check_notification_refs(expression, roles, where, this_type)

    def check_rule_role(rule, event_name, ev, et_code):
        if rule.role == "this":
            # every connected player, on an event that has no player role (EventManager.player_targets)
            if not types[et_code].is_player:
                raise ValueError(f"role 'this' of '{event_name}' only works for player stats and infos, not '{et_code}'")
            player_roles = [k for k, r in ev.roles.items() if r.entity_type.is_player]
            if player_roles:
                raise ValueError(f"role 'this' cannot be used on '{event_name}', it has player roles {player_roles}")
        elif rule.role is None:
            keys = [k for k, r in ev.roles.items() if r.entity_type.code == et_code]
            if len(keys) != 1:
                raise ValueError(f"event '{event_name}' has {len(keys)} '{et_code}' roles ({keys}); add \"role\"")
        else:
            role = ev.roles.get(rule.role)
            if role is None:
                raise ValueError(f"event '{event_name}' has no role '{rule.role}'")
            if role.entity_type.code != et_code:
                raise ValueError(f"role '{rule.role}' of '{event_name}' is a '{role.entity_type.code}', not a '{et_code}'")

    def check_notification(template, event_name, roles, this_type):
        generated = generated_variables(roles, this_type)
        for token in TEMPLATE_TOKEN.findall(template):
            if is_color_token(token):
                continue
            where = f"event '{event_name}': notification placeholder {{{token}}}"
            Evaluator.check_syntax(token)
            bad = names_used(token) - {"event", "variables", "config", "this"} - set(roles)   # no server or now in a template
            if bad:
                raise ValueError(f"{where} uses unknown names {sorted(bad)}")
            for path in config_refs(token):
                if path not in config_keys:
                    raise ValueError(f"{where} reads config '{path}', which is not in server_config")
            check_notification_refs(token, roles, where, this_type)
            unknown = variables_used(token) - generated
            if unknown:
                raise ValueError(f"{where} reads unknown variables {sorted(unknown)} (a template has <role>_<stat>_change, _delta, _old, _new)")

    # ---- event listeners (#497): a config key they read must be the pack's, as for a rule ---------------------
    for item in bundle.get("events") or []:
        if not item.get("listeners") or item.get("event_name") not in events:
            continue
        def check_listener_config(item=item):
            for index, listener in enumerate(parse_listeners(item["listeners"], item["event_name"])):
                expressions = [expression for operand in [*listener.variables.values(), *listener.run]
                               for expression in value_expressions(operand)]
                for condition in (listener.enabled, listener.notification_enabled, *listener.recipient_enabled.values()):
                    if isinstance(condition, str):
                        expressions.append(condition)
                for template in listener.notification.values():
                    expressions += [token for token in TEMPLATE_TOKEN.findall(template) if not is_color_token(token)]
                for expression in expressions:
                    for path in config_refs(expression):
                        if path not in config_keys:
                            raise ValueError(f"listeners[{index}] reads config '{path}', which is not in server_config")
        guard(f"events[{item.get('event_name')}]", check_listener_config)

    seen = set()
    for item in bundle.get("stats") or []:
        label = f"stats[{item.get('entity_type')}.{item.get('stat_key')}]"
        def check(item=item):
            validate_data(EntityStatDefinition.FIELDS, item)
            et_code = item["entity_type"]
            if et_code not in types:
                raise ValueError(f"unknown entity type '{et_code}'")
            key = (et_code, item["stat_key"])
            if key in seen:
                raise ValueError("duplicate")
            seen.add(key)
            d = EntityStatDefinition(0, item["stat_key"], item["display_name"], item.get("description"), item["value_config"],
                                     item.get("is_main", False), item.get("is_leaderboard", False), item.get("is_hidden", False))
            if d.is_derived:
                if d.is_leaderboard:
                    raise ValueError("a derived stat cannot be a leaderboard stat")
                bad = names_used(d.formula) - {"stats", "infos", "config", "this"}
                if bad:
                    raise ValueError(f"formula uses unknown names {sorted(bad)}")
                check_refs([d.formula], et_code, {}, "formula")
                return
            # the stat's own notification (milestones): sent after whatever event changed it, so it reads no role -
            # `this` (the entity whose stat it is), its this_<stat>_old/_new/... variables, config, server, now
            own = d.value_resolver
            if own.notification:
                if "this" in own.notification and not types[et_code].is_player:
                    raise ValueError(f"notification recipient 'this' needs a player stat, not '{et_code}'")
                where = "(the stat's own notification)"
                check_notification_enabled(own.notification_enabled, where, {}, et_code)
                for recipient, notification in own.notification.items():
                    check_notification(notification, where, {}, et_code)
                    check_notification_enabled(own.recipient_enabled.get(recipient, 1), where, {}, et_code)
            for event_name, rules in d.value_resolver.event_rules.items():
                ev = events.get(event_name)
                if ev is None:
                    raise ValueError(f"reacts to unknown event '{event_name}'")
                allowed = BASE_NAMES | set(Evaluator.NAMESPACE_FUNCTIONS) | set(ev.roles)     # a rule may call entity_manager.*
                for rule in rules:
                    check_rule_role(rule, event_name, ev, et_code)
                    for recipient in rule.notification:
                        if recipient == "broadcast":
                            continue
                        if recipient == "this":     # the player whose stat changed
                            if not types[et_code].is_player:
                                raise ValueError(f"notification recipient 'this' of '{event_name}' needs a player stat, not '{et_code}'")
                            continue
                        recipient_role = ev.roles.get(recipient)
                        if recipient_role is None or not recipient_role.entity_type.is_player:
                            raise ValueError(
                                f"notification recipient '{recipient}' must be a player role of '{event_name}', 'this' or 'broadcast'"
                            )
                    check_notification_enabled(rule.notification_enabled, event_name, ev.roles, et_code)
                    for recipient, notification in rule.notification.items():
                        check_notification(notification, event_name, ev.roles, et_code)
                        check_notification_enabled(rule.recipient_enabled.get(recipient, 1), event_name, ev.roles, et_code)
                    used = set().union(*(names_used(e) for e in rule_expressions(d, rule)), set())
                    for limit in (d.min_expression, d.max_expression):
                        used |= names_used(limit)
                    bad = used - allowed
                    if bad:
                        raise ValueError(f"event '{event_name}': unknown names {sorted(bad)} (available: {sorted(allowed)})")
                    check_refs([*rule_expressions(d, rule), d.min_expression, d.max_expression], et_code, ev.roles, f"event '{event_name}'")
        guard(label, check)

    # ---- info rules: same checks as the stat rules, now that every event, stat and info is known --------------
    for (et_code, info_key), d in info_definitions.items():
        def check(et_code=et_code, d=d):
            for event_name, rules in d.value_resolver.event_rules.items():
                ev = events.get(event_name)
                if ev is None:
                    raise ValueError(f"reacts to unknown event '{event_name}'")
                allowed = BASE_NAMES | set(Evaluator.NAMESPACE_FUNCTIONS) | set(ev.roles)     # a rule may call entity_manager.*
                for rule in rules:
                    check_rule_role(rule, event_name, ev, et_code)
                    expressions = rule_expressions(d, rule)
                    bad = set().union(*(names_used(e) for e in expressions), set()) - allowed
                    if bad:
                        raise ValueError(f"event '{event_name}': unknown names {sorted(bad)} (available: {sorted(allowed)})")
                    check_refs(expressions, et_code, ev.roles, f"event '{event_name}'")
        guard(f"infos[{et_code}.{info_key}]", check)

    # ---- period types ---------------------------------------------------------------------------------------
    kinds: dict[str, dict] = {}
    for item in bundle.get("period_types") or []:
        label = f"period_types[{item.get('kind')}]"
        def check(item=item):
            for key in ("kind", "display_name"):
                if not isinstance(item.get(key), str) or not item[key]:
                    raise ValueError(f"'{key}' is required")
            if item["kind"] in kinds:
                raise ValueError("duplicate")
            days, open_e, close_e = item.get("interval_days"), item.get("open_event"), item.get("close_event")
            if days is not None:
                if not isinstance(days, int) or isinstance(days, bool) or days < 1:
                    raise ValueError("interval_days must be an integer >= 1")
                if open_e or close_e:
                    raise ValueError("a fixed-window period has no open/close event")
            else:
                for name in (open_e, close_e):
                    if name not in events:
                        raise ValueError(f"event '{name}' is not defined (a period needs open_event and close_event, or interval_days)")
                role = item.get("scope_role")
                if role is not None and role not in events[open_e].roles:
                    raise ValueError(f"scope_role '{role}' is not a role of '{open_e}'")
            level = item.get("level")
            if level is not None and (not isinstance(level, int) or isinstance(level, bool) or not -2**31 <= level < 2**31):
                raise ValueError("level must be an integer (higher = wider: a period nests in the open period of the nearest higher level)")
            requires = item.get("requires_kind")
            if requires is not None:
                if not isinstance(requires, str) or not requires:
                    raise ValueError("requires_kind must be the kind of another period type")
                if requires == item["kind"]:
                    raise ValueError("a period type cannot require itself")
            kinds[item["kind"]] = item
        guard(label, check)

    # ---- stacked period types (requires_kind, #255): the kind must be in this pack, and the chain must end ----
    # A kind from outside the pack is refused here, unlike in the panel: a pack is the whole schema of a game,
    # so a name that is not in it is a typo rather than something an operator is about to add.
    for kind, item in kinds.items():
        def check(kind=kind, item=item):
            requires, seen = item.get("requires_kind"), [kind]
            while requires:
                if requires not in kinds:
                    raise ValueError(f"requires_kind '{requires}' is not a period type of this pack")
                if requires in seen:
                    raise ValueError("requires_kind loops: " + " needs ".join([*seen, requires]))
                seen.append(requires)
                requires = kinds[requires].get("requires_kind")
        guard(f"period_types[{kind}]", check)

    # ---- breakdowns (EntityType.breakdown_period): the period kind must exist and be scoped to this very type ----
    for code, entity_type in types.items():
        kind = entity_type.breakdown_period
        if kind is None:
            continue
        def check(code=code, kind=kind):
            item = kinds.get(kind)
            if item is None:
                raise ValueError(f"breakdown: unknown period kind '{kind}'")
            role = item.get("scope_role")
            event = events.get(item.get("open_event"))
            scoped = event.roles.get(role) if event is not None and role else None
            if scoped is None or scoped.entity_type.code != code:
                raise ValueError(f"breakdown: '{kind}' periods are not scoped to a '{code}'")
        guard(f"entity_types[{code}]", check)

    # ---- favourites (EntityType.favourite_specs): each one names a group / breakdown that exists, and scores it
    # with columns it has - a typo would otherwise be a favourite that silently never names anybody ----------
    categories: dict[str, dict[str, set[str]]] = {}         # type -> group -> its stat keys
    cumulative: dict[str, set[str]] = {}                    # type -> its stats that add up over a period
    for item in bundle.get("stats") or []:
        config = item.get("value_config") if isinstance(item.get("value_config"), dict) else {}
        try:
            category = StatCategory.parse(config.get("category"), str(item.get("stat_key")))
            value_type = ValueType(config.get("type"))
        except (ValueError, TypeError):
            continue                                        # the stat's own check reports it
        if category is not None:
            categories.setdefault(item.get("entity_type"), {}).setdefault(category.group, set()).add(item["stat_key"])
        if value_type.is_cumulative and "formula" not in config:
            cumulative.setdefault(item.get("entity_type"), set()).add(item["stat_key"])
    for code, entity_type in types.items():
        def check(code=code, entity_type=entity_type):
            for spec in entity_type.favourite_specs or []:
                where = f"favourites.{spec.key}"
                if spec.group is not None:
                    group = categories.get(code, {}).get(spec.group)
                    if group is None:
                        raise ValueError(f"{where}: no stat of '{code}' has a category in group '{spec.group}'")
                    wrong = sorted(set(spec.score or {}) - group)
                    if wrong:
                        raise ValueError(f"{where}: {wrong} are not stats of group '{spec.group}'")
                    continue
                scope = types.get(spec.breakdown)
                if scope is None or not scope.keeps_breakdown or not entity_type.is_player:
                    raise ValueError(f"{where}: '{spec.breakdown}' keeps no breakdown of the players' stats")
                counts = {"periods", "seconds"} if scope.breakdown_period is not None else set()
                wrong = sorted((set(spec.score or {}) | set(spec.multiply or {})) - counts - cumulative.get(code, set()))
                if wrong:
                    raise ValueError(f"{where}: {wrong} are not columns of a breakdown (periods, seconds or a "
                                     f"player stat that adds up)")
        guard(f"entity_types[{code}]", check)

    # ---- links (entity/links.py): what a type's or an entity's page ranks must exist, or it is a block that never
    # shows - a typo in a stat key would otherwise only be noticed as a missing ranking on a page ----------------
    rankable: dict[str, set[str]] = {}                      # type -> its stats a ranking can order (derived too)
    about: dict[tuple[str, str], list[tuple[str, str]]] = {}   # (ranked type, type it is about) -> [(group, target)]
    for item in bundle.get("stats") or []:
        config = item.get("value_config") if isinstance(item.get("value_config"), dict) else {}
        if _is_numeric_type(config.get("type")):
            rankable.setdefault(item.get("entity_type"), set()).add(item.get("stat_key"))
        try:
            category = StatCategory.parse(config.get("category"), str(item.get("stat_key")))
        except (ValueError, TypeError):
            continue
        if category is not None and _is_numeric_type(config.get("type")):
            about.setdefault((item.get("entity_type"), category.entity_type), []).append(
                (category.group, category.target_name))

    # (type, info key) -> its value type: what a link's `info` (#777) must be, an entity of the page's type
    naming: dict[tuple[str, str], str] = {}
    for item in bundle.get("infos") or []:
        if isinstance(item, dict):
            config = item.get("value_config") if isinstance(item.get("value_config"), dict) else {}
            naming[(item.get("entity_type"), item.get("info_key"))] = str(config.get("type") or item.get("value_type"))

    def check_links(code: str, specs: list, target_name: str | None = None) -> None:
        """Each link of a type's (target_name None) or of one entity's page ranks something that exists."""
        for index, spec in enumerate(specs):
            where = f"links[{index}]"
            if spec.entity_type not in types:
                raise ValueError(f"{where}: unknown entity type '{spec.entity_type}'")
            if spec.source == "breakdown":
                if not types[code].keeps_breakdown:
                    raise ValueError(f"{where}: '{code}' keeps no breakdown (data.breakdown), so it has no players to rank")
                # a breakdown kept by event (#776) counts no periods, so it has no times or time played
                counts = {"periods", "seconds"} if types[code].breakdown_period is not None else set()
                columns = counts | cumulative.get(spec.entity_type, set())
                what = "a breakdown column (periods, seconds or a player stat that adds up)"
            else:
                columns = rankable.get(spec.entity_type, set())
                what = f"a numeric stat of '{spec.entity_type}'"
            if spec.info is not None and naming.get((spec.entity_type, spec.info)) != f"entity_{code}":
                raise ValueError(f"{where}: '{spec.entity_type}' has no info '{spec.info}' naming a '{code}' "
                                 f"(entity_{code})")
            if spec.category is not None:
                tagged = [(group, target) for group, target in about.get((spec.entity_type, code), [])
                          if (spec.category is True or group == spec.category)
                          and (target_name is None or target == target_name)]
                # a type's: a base pack (source_default) declares it for the games built on it, which tag the stats
                if not tagged and target_name is not None:
                    group = "" if spec.category is True else f" in group '{spec.category}'"
                    raise ValueError(f"{where}: no stat of '{spec.entity_type}' has a category about "
                                     f"{'this ' + code if target_name else 'a ' + code}{group}")
                continue
            if target_name is not None or not any(mark in spec.stat_key for mark in link_specs.STAT_PLACEHOLDERS):
                key = link_specs.fill_stat_key(spec.stat_key, target_name or "")
                if key not in columns:
                    raise ValueError(f"{where}: '{key}' is not {what}")
            elif not any(_template_matches(spec.stat_key, key) for key in columns):
                raise ValueError(f"{where}: no stat of '{spec.entity_type}' is named like '{spec.stat_key}' ({what})")

    for code, entity_type in types.items():
        if entity_type.data.get("links") is not None:
            guard(f"entity_types[{code}]", lambda code=code, entity_type=entity_type:
                  check_links(code, entity_type.links))
    for item in bundle.get("entities") or []:
        own = link_specs.own_links(entity_data(item)) if isinstance(item, dict) else []
        if own and item.get("entity_type") in types:
            guard(f"entities[{item.get('entity_type')}.{item.get('target_name')}]",
                  lambda item=item, own=own: check_links(item["entity_type"], own, str(item.get("target_name"))))

    # ---- award definitions ---------------------------------------------------------------------------------
    # every numeric value type ranks, a duration (playtime) and a point in time included: the award ranks the
    # period's counters, which are numbers whatever unit the stat is shown in
    numeric = {(it.get("entity_type"), it.get("stat_key")) for it in bundle.get("stats") or []
               if _is_numeric_type((it.get("value_config") or {}).get("type"))
               and "formula" not in (it.get("value_config") or {})}
    seen_awards = set()
    for item in bundle.get("awards") or []:
        label = f"awards[{item.get('period_kind')}.{item.get('award_key')}]"
        def check(item=item):
            if item.get("period_kind") not in kinds:
                raise ValueError(f"unknown period kind '{item.get('period_kind')}'")
            if not isinstance(item.get("award_key"), str) or not item["award_key"].isidentifier():
                raise ValueError("award_key must be an identifier")
            if not isinstance(item.get("display_name"), str) or not item["display_name"]:
                raise ValueError("display_name is required")
            if item.get("entity_type") not in types:
                raise ValueError(f"unknown entity type '{item.get('entity_type')}'")
            expression = item.get("value_expression")
            if (expression is None) == (item.get("value_config") is None):
                raise ValueError("an award needs value_expression or value_config (not both)")
            if expression is not None and (not isinstance(expression, str) or not 0 < len(expression) <= 512):
                raise ValueError("value_expression must be a string (max 512)")
            _value, _variables, names = parse_award_config(award_config(item))
            bad = [n for n in names if (item["entity_type"], n) not in numeric]
            if bad:
                raise ValueError(f"the award reads {sorted(bad)}: not numeric stored stats of '{item['entity_type']}' in this pack")
            if item.get("sort_order", "desc") not in ("asc", "desc"):
                raise ValueError("sort_order must be asc or desc")
            if not isinstance(item.get("top_n", 1), int) or not 1 <= item.get("top_n", 1) <= 255:
                raise ValueError("top_n must be an integer between 1 and 255")
            if not isinstance(item.get("min_value", 1), (int, float)):
                raise ValueError("min_value must be a number")
            key = (item["period_kind"], item["award_key"], item.get("scope_target", ""))
            if key in seen_awards:
                raise ValueError("duplicate")
            seen_awards.add(key)
        guard(label, check)

    # ---- default server config -------------------------------------------------------------------------------
    from pulsestats.server.ServerConfig import ServerConfig
    config = bundle.get("server_config") or {}
    if not isinstance(config, dict):
        errors.append("server_config must be an object {'section.key': value}")
    else:
        from pulsestats.resolvers.Evaluator import check_config_branches
        for key, value in config.items():
            if isinstance(value, list) and ServerConfig.valid_key(key):
                try:
                    check_config_branches(value)        # a formula written as if / elif / else branches
                except ValueError as e:
                    errors.append(f"server_config[{key}]: {e}")
            elif not ServerConfig.valid_key(key) or not isinstance(value, (str, int, float, bool)):
                errors.append(f"server_config[{key}]: key must be dotted identifiers and the value a string, number, "
                              "boolean or if / elif / else branches")
    descriptions = bundle.get("server_config_descriptions") or {}
    if not isinstance(descriptions, dict):
        errors.append("server_config_descriptions must be an object {'section.key': 'what it is for'}")
    else:
        for key, text in descriptions.items():
            if not isinstance(config, dict) or key not in config:
                errors.append(f"server_config_descriptions[{key}]: not a key of server_config")
            elif not isinstance(text, str) or not 0 < len(text) <= 255:
                errors.append(f"server_config_descriptions[{key}]: must be a text of 1 to 255 characters")
    from pulsestats.server.ServerConfig import clean_formula
    for section in ("formulas", "notifications"):
        formulas = bundle.get(section) or {}
        if not isinstance(formulas, dict):
            errors.append(f"{section} must be an object {{'section.key': {{'display_name': ..., 'category': ...}}}}")
            continue
        for key, meta in formulas.items():
            if not isinstance(config, dict) or key not in config:
                errors.append(f"{section}[{key}]: not a key of server_config")
                continue
            try:
                clean_formula(meta)
            except ValueError as e:
                errors.append(f"{section}[{key}]: {e}")
    # every message a rule names ({"key": "notify..."}) is a notification of the pack
    notifications = bundle.get("notifications") if isinstance(bundle.get("notifications"), dict) else {}
    for where, key in notification_keys(bundle):
        if key not in notifications or not isinstance(config, dict) or key not in config:
            errors.append(f"{where}: names the notification '{key}', which the pack's notifications do not have")

    errors.extend(validate_tests(bundle, set(types)))
    return errors


def _template_matches(template: str, stat_key: str) -> bool:
    """Whether a link's `kills_{target_name}` names `stat_key` for some entity: `kills_p90` yes, `kills` no."""
    import re
    pattern = "".join("(.+)" if part in link_specs.STAT_PLACEHOLDERS else re.escape(part)
                      for part in re.split(r"(\{target_name(?:_lower)?\})", template))
    return re.fullmatch(pattern, stat_key) is not None


def _is_numeric_type(raw: object) -> bool:
    try:
        return isinstance(raw, str) and ValueType(raw).is_numeric
    except ValueError:
        return False


TEST_COMPARISONS = ("equals", "at_least", "at_most", "greater_than", "less_than")


def validate_tests(bundle: dict, type_codes: set[str]) -> list[str]:
    """
    The pack's own `tests` section (#146), which tests/test_pack_scenarios.py runs and the defaults import ignores.

        "tests": {"plugins": ["pulsestats_css.sp"], "shared_plugins": [], "config": {"MinPlayers": 0},
                  "scenarios": [{"name": "...", "players": {"A": "Alice"}, "config": {},
                                 "steps": [{"event": "player_death", "data": {...}}, {"push": {...}}],
                                 "expect": [{"entity_type": "player", "target_name": "$A", "stat": "kills",
                                             "equals": 1}, {"notified": "reached 100 kills", "equals": 1}]}]}

    Only its shape and its names are checked here - that the events, stats and infos it names are the pack's -
    because what the values must be is what running it says.
    """
    tests = bundle.get("tests")
    if tests is None:
        return []
    if not isinstance(tests, dict):
        return ["tests must be an object"]
    errors: list[str] = []
    for key in ("plugins", "shared_plugins"):
        plugins = tests.get(key, [])
        if not isinstance(plugins, list) or not all(isinstance(p, str) and p.endswith(".sp") for p in plugins):
            errors.append(f"tests.{key} must be a list of plugin files (\"pulsestats_css.sp\")")
    if not isinstance(tests.get("config", {}), dict):
        errors.append("tests.config must be an object of server config values")

    event_names = {e.get("event_name") for e in bundle.get("events") or []} | set(BUILTIN_EVENT_NAMES)
    stats = {(s.get("entity_type"), s.get("stat_key")) for s in bundle.get("stats") or []}
    infos = {(i.get("entity_type"), i.get("info_key")) for i in bundle.get("infos") or []}
    scenarios = tests.get("scenarios", [])
    if not isinstance(scenarios, list):
        return [*errors, "tests.scenarios must be a list"]
    seen: set[str] = set()
    for index, scenario in enumerate(scenarios):
        label = f"tests.scenarios[{index}]"
        if not isinstance(scenario, dict):
            errors.append(f"{label} must be an object")
            continue
        name = scenario.get("name")
        if not isinstance(name, str) or not name:
            errors.append(f"{label}: name is required")
        elif name in seen:
            errors.append(f"{label}: duplicate name '{name}'")
        else:
            seen.add(name)
            label = f"tests.scenarios[{name}]"
        players = scenario.get("players", {})
        if not isinstance(players, dict) or not all(isinstance(alias, str) and alias.isidentifier()
                                                    and isinstance(nick, str) for alias, nick in players.items()):
            errors.append(f"{label}: players must be {{alias: name}}, the aliases identifiers (used as $alias)")
        if not isinstance(scenario.get("config", {}), dict):
            errors.append(f"{label}: config must be an object")
        for step_index, step in enumerate(scenario.get("steps", [])):
            where = f"{label}.steps[{step_index}]"
            if not isinstance(step, dict) or ("event" in step) == ("push" in step):
                errors.append(f"{where}: a step is {{\"event\": name, \"data\": {{...}}}} or {{\"push\": {{...}}}}")
            elif "event" in step and step["event"] not in event_names:
                errors.append(f"{where}: '{step['event']}' is not an event of this pack")
            elif "event" in step and not isinstance(step.get("data", {}), dict):
                errors.append(f"{where}: data must be an object")
            elif "push" in step and not isinstance(step["push"], dict):
                errors.append(f"{where}: push must be an object")
        expectations = scenario.get("expect", [])
        if not isinstance(expectations, list) or not expectations:
            errors.append(f"{label}: expect must be a non-empty list: a scenario that checks nothing passes always")
            continue
        for expect_index, expectation in enumerate(expectations):
            where = f"{label}.expect[{expect_index}]"
            if not isinstance(expectation, dict):
                errors.append(f"{where} must be an object")
                continue
            if "notified" in expectation:
                # how many chat messages of the scenario hold this text (#146): a milestone said once, a notice not
                # said at all. Nothing else goes with it - it is about what was sent, not about an entity.
                if not isinstance(expectation["notified"], str) or not expectation["notified"]:
                    errors.append(f"{where}: notified is the text a message must contain")
                if set(expectation) - {"notified", "_comment", *TEST_COMPARISONS}:
                    errors.append(f"{where}: a notified expectation has only notified and one comparison")
                if sum(comparison in expectation for comparison in TEST_COMPARISONS) != 1:
                    errors.append(f"{where}: exactly one of {', '.join(TEST_COMPARISONS)}")
                continue
            code = expectation.get("entity_type")
            if code not in type_codes:
                errors.append(f"{where}: unknown entity type '{code}'")
                continue
            if not isinstance(expectation.get("target_name"), str) or not expectation["target_name"]:
                errors.append(f"{where}: target_name is required")
            if ("stat" in expectation) == ("info" in expectation):
                errors.append(f"{where}: name one stat or one info")
            elif "stat" in expectation and (code, expectation["stat"]) not in stats:
                errors.append(f"{where}: '{expectation['stat']}' is not a stat of '{code}' in this pack")
            elif "info" in expectation and (code, expectation["info"]) not in infos:
                errors.append(f"{where}: '{expectation['info']}' is not an info of '{code}' in this pack")
            if sum(comparison in expectation for comparison in TEST_COMPARISONS) != 1:
                errors.append(f"{where}: exactly one of {', '.join(TEST_COMPARISONS)}")
    return errors


# =============================================================================================== writing
def import_pack(store, game_id: int, bundle: dict, prune: bool = False) -> dict:
    """Write a VALIDATED bundle through `store`. Returns counts."""
    type_ids: dict[str, int] = {}
    wanted = dict(BUILTIN_TYPES)
    types_by_code = {t["code"]: t for t in bundle.get("entity_types") or []}
    for code in list(wanted) + [c for c in types_by_code if c not in wanted]:
        t = types_by_code.get(code, {})
        # built-ins always auto-create (EntityManager._ensure_builtin_types does the same for a type that has no
        # defaults row to clone yet); a pack's own data, when given, still wins.
        data = t.get("data") or ({"auto_create": True} if code in wanted else {})
        type_ids[code] = store.upsert_entity_type(game_id, code, t.get("display_name", wanted.get(code, code)),
                                                  stored_pack_data(data))
    keep = {"infos": [], "stats": [], "entities": [], "events": []}

    for i in bundle.get("infos") or []:
        keep["infos"].append(store.upsert_info(game_id, type_ids[i["entity_type"]], i))
    for s in bundle.get("stats") or []:
        keep["stats"].append(store.upsert_stat(game_id, type_ids[s["entity_type"]], s))
    for e in bundle.get("entities") or []:
        keep["entities"].append(store.upsert_entity(game_id, type_ids[e["entity_type"]], e))
    builtin = {d["event_name"]: d for d in BUILTIN_EVENTS}
    for e in bundle.get("events") or []:
        if e["event_name"] in builtin:          # the pack has only its listeners: the row needs the rest of it
            e = {**builtin[e["event_name"]], "listeners": e.get("listeners")}
        et = e.get("event_entity_type")
        event_id = store.upsert_event(game_id, e, type_ids[et] if et else None)
        store.replace_roles(event_id, [(k, type_ids[t]) for k, t in (e.get("roles") or {}).items()])
        keep["events"].append(event_id)

    for p in bundle.get("period_types") or []:
        store.upsert_period_type(game_id, p)
    for a in bundle.get("awards") or []:
        store.upsert_award(game_id, type_ids[a["entity_type"]], award_columns(a))
    descriptions = bundle.get("server_config_descriptions") or {}
    from pulsestats.server.ServerConfig import pack_meta
    formulas = pack_meta(bundle)
    for key, value in (bundle.get("server_config") or {}).items():
        store.upsert_server_config(game_id, key, value, descriptions.get(key), formulas.get(key))

    pruned = {}
    if prune:
        for kind, ids in keep.items():
            pruned[kind] = store.prune(game_id, kind, ids)
    return {"entity_types": len(type_ids), "infos": len(keep["infos"]), "stats": len(keep["stats"]),
            "entities": len(keep["entities"]),
            "events": len(keep["events"]), "period_types": len(bundle.get("period_types") or []),
            "awards": len(bundle.get("awards") or []), "server_config": len(bundle.get("server_config") or {}), "pruned": pruned}


class MemoryStore:
    """Same interface as MysqlStore, in dicts: used for --dry-run and by the tests."""

    def __init__(self):
        self.types, self.infos, self.stats, self.entities, self.events, self.roles = {}, {}, {}, {}, {}, {}
        self.period_types, self.awards, self.server_config = {}, {}, {}
        self.server_config_descriptions = {}
        self.server_config_formulas = {}
        self._n = 0

    def _id(self):
        self._n += 1
        return self._n

    def _up(self, table, key, row):
        existing = table.get(key)
        row = {**row, "id": existing["id"] if existing else self._id()}
        table[key] = row
        return row["id"]

    def upsert_entity_type(self, game_id, code, display_name, data):
        return self._up(self.types, (game_id, code), {"code": code, "display_name": display_name, "data": data})
    def upsert_period_type(self, game_id, d):
        return self._up(self.period_types, (game_id, d["kind"]), {**d})
    def upsert_award(self, game_id, type_id, d):
        return self._up(self.awards, (game_id, d["period_kind"], d["award_key"], d.get("scope_target", "")), {**d, "entity_type_id": type_id})
    def upsert_server_config(self, game_id, key, value, description=None, formula=None):
        self.server_config[(game_id, key)] = value
        if description:
            self.server_config_descriptions[(game_id, key)] = description
        if formula:
            self.server_config_formulas[(game_id, key)] = formula
    def upsert_info(self, game_id, type_id, d):
        return self._up(self.infos, (type_id, d["info_key"]), {**d})
    def upsert_stat(self, game_id, type_id, d):
        return self._up(self.stats, (type_id, d["stat_key"]), {**d})
    def upsert_entity(self, game_id, type_id, d):
        return self._up(self.entities, (type_id, d["target_name"]),
                        {"game_id": game_id, "entity_type_id": type_id, "target_name": d["target_name"],
                         "data": entity_data(d), "infos": d.get("infos", {})})
    def upsert_event(self, game_id, d, type_id):
        return self._up(self.events, (game_id, d["event_name"]), {**d, "event_entity_type_id": type_id})
    def replace_roles(self, event_id, roles):
        self.roles[event_id] = list(roles)
    def prune(self, game_id, kind, keep_ids):
        table = {"infos": self.infos, "stats": self.stats, "entities": self.entities, "events": self.events}[kind]
        drop = [k for k, v in table.items() if v["id"] not in keep_ids]
        for k in drop:
            del table[k]
        return len(drop)


def entity_data(item: dict) -> dict:
    """
    The `data` of a pack's default entity: its own `data` object, with `display_name` as the shorthand.

    A pack used to be able to give a default entity nothing but a name, so an entity whose picture is not what
    one pattern on its type can draw had no way to have one: the hit groups are numbered 0-7 and their pictures
    are called `head.svg` and `chest.svg`, which `{target_name}` cannot produce. `data` is the same object the
    panel and `push entity` already write, so `{"image": "/api/images/hitgroups/svg/head.svg"}` is all it takes.
    """
    data = dict(item.get("data") or {})
    if "display_name" in item:
        data["display_name"] = item["display_name"]
    # the rankings its page shows ("Most P90 kills", entity/links.py): a field of its own, like the name
    if item.get("links") is not None:
        data["links"] = item["links"]
    return data


class MysqlStore:
    """The real thing. `cur` is a dictionary cursor inside ONE transaction (DatabaseHandler.transaction())."""

    def __init__(self, cur):
        self.cur = cur

    def upsert_entity_type(self, game_id, code, display_name, data):
        self.cur.execute(
            "INSERT INTO pulsestats_entity_types_defaults (game_id, code, display_name, data) VALUES (%s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), data = VALUES(data), "
            "id = LAST_INSERT_ID(id)", (game_id, code, display_name, json.dumps(data)))
        return int(self.cur.lastrowid)

    def upsert_period_type(self, game_id, d):
        self.cur.execute(
            "INSERT INTO pulsestats_period_types_defaults (game_id, kind, display_name, open_event, close_event, scope_role, interval_days, level, requires_kind, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), open_event = VALUES(open_event), "
            "close_event = VALUES(close_event), scope_role = VALUES(scope_role), interval_days = VALUES(interval_days), level = VALUES(level), "
            "requires_kind = VALUES(requires_kind), is_active = VALUES(is_active)",
            (game_id, d["kind"], d["display_name"], d.get("open_event"), d.get("close_event"), d.get("scope_role"),
             d.get("interval_days"), d.get("level"), d.get("requires_kind"), int(d.get("is_active", True))))

    def upsert_award(self, game_id, type_id, d):
        self.cur.execute(
            "INSERT INTO pulsestats_award_definitions_defaults (game_id, period_kind, award_key, display_name, description, entity_type_id, "
            "value_expression, value_config, image, sort_order, min_value, top_n, scope_target, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), entity_type_id = VALUES(entity_type_id), "
            "value_expression = VALUES(value_expression), value_config = VALUES(value_config), image = VALUES(image), sort_order = VALUES(sort_order), "
            "min_value = VALUES(min_value), top_n = VALUES(top_n), is_active = VALUES(is_active)",
            (game_id, d["period_kind"], d["award_key"], d["display_name"], d.get("description"), type_id, d["value_expression"],
             json.dumps(d["value_config"]), d.get("image") or None,
             d.get("sort_order", "desc"), d.get("min_value", 1), d.get("top_n", 1), d.get("scope_target", ""), int(d.get("is_active", True))))

    def upsert_server_config(self, game_id, key, value, description=None, formula=None):
        self.cur.execute(
            "INSERT INTO pulsestats_servers_config_defaults (game_id, config_key, config_value, description, formula) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE config_value = VALUES(config_value), description = COALESCE(VALUES(description), description), "
            "formula = COALESCE(VALUES(formula), formula)",
            (game_id, key, json.dumps(value), description or None, json.dumps(formula) if formula else None))

    def upsert_info(self, game_id, type_id, d):
        self.cur.execute(
            "INSERT INTO pulsestats_info_definitions_defaults "
            "(game_id, entity_type_id, info_key, display_name, description, value_type, default_value, value_config, is_hidden, web_only) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), value_type = VALUES(value_type), "
            "default_value = VALUES(default_value), value_config = VALUES(value_config), is_hidden = VALUES(is_hidden), "
            "web_only = VALUES(web_only), id = LAST_INSERT_ID(id)",
            (game_id, type_id, d["info_key"], d["display_name"], d.get("description"), d["value_type"], json.dumps(d["default_value"]),
             json.dumps(d.get("value_config") or {"type": d["value_type"], "initial": d["default_value"]}),
             int(d.get("is_hidden", False)), int(d.get("web_only", False))))
        return int(self.cur.lastrowid)

    def upsert_stat(self, game_id, type_id, d):
        self.cur.execute(
            "INSERT INTO pulsestats_stat_definitions_defaults "
            "(game_id, entity_type_id, stat_key, display_name, description, value_config, is_main, is_leaderboard, is_hidden) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), description = VALUES(description), value_config = VALUES(value_config), "
            "is_main = VALUES(is_main), is_leaderboard = VALUES(is_leaderboard), is_hidden = VALUES(is_hidden), id = LAST_INSERT_ID(id)",
            (game_id, type_id, d["stat_key"], d["display_name"], d.get("description"), json.dumps(d["value_config"]),
             int(d.get("is_main", False)), int(d.get("is_leaderboard", False)), int(d.get("is_hidden", False))))
        return int(self.cur.lastrowid)

    def upsert_entity(self, game_id, type_id, d):
        self.cur.execute(
            "INSERT INTO pulsestats_entities_defaults (game_id, entity_type_id, target_name, data, infos) "
            "VALUES (%s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE data = VALUES(data), infos = VALUES(infos), "
            "id = LAST_INSERT_ID(id)",
            (game_id, type_id, d["target_name"], json.dumps(entity_data(d)), json.dumps(d.get("infos", {}))))
        return int(self.cur.lastrowid)

    def upsert_event(self, game_id, d, type_id):
        self.cur.execute(
            "INSERT INTO pulsestats_event_types_defaults "
            "(game_id, event_name, event_displayname, event_entity_type_id, event_data, event_override_name, description, "
            "dont_save, ignore_min_players, is_active, listeners) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE event_displayname = VALUES(event_displayname), event_entity_type_id = VALUES(event_entity_type_id), "
            "event_data = VALUES(event_data), event_override_name = VALUES(event_override_name), description = VALUES(description), "
            "dont_save = VALUES(dont_save), ignore_min_players = VALUES(ignore_min_players), "
            "is_active = VALUES(is_active), listeners = VALUES(listeners), id = LAST_INSERT_ID(id)",
            (game_id, d["event_name"], d["event_displayname"], type_id,
             json.dumps(d.get("event_data") or {}),
             d.get("event_override_name"), d.get("description"), int(d.get("dont_save", False)),
             int(d.get("ignore_min_players", False)), int(d.get("is_active", True)),
             json.dumps(d["listeners"]) if d.get("listeners") else None))
        return int(self.cur.lastrowid)

    def replace_roles(self, event_id, roles):
        self.cur.execute("DELETE FROM pulsestats_event_roles_defaults WHERE event_type_id = %s", (event_id,))
        if roles:
            self.cur.executemany(
                "INSERT INTO pulsestats_event_roles_defaults (event_type_id, role_key, role_entity_type_id) VALUES (%s, %s, %s)",
                [(event_id, key, type_id) for key, type_id in roles])

    def prune(self, game_id, kind, keep_ids):
        table = {"infos": "pulsestats_info_definitions_defaults", "stats": "pulsestats_stat_definitions_defaults",
                 "entities": "pulsestats_entities_defaults",
                 "events": "pulsestats_event_types_defaults"}[kind]
        self.cur.execute(f"SELECT id FROM {table} WHERE game_id = %s", (game_id,))
        drop = [r["id"] for r in self.cur.fetchall() if r["id"] not in set(keep_ids)]
        for row_id in drop:
            self.cur.execute(f"DELETE FROM {table} WHERE id = %s", (row_id,))
        return len(drop)


# =============================================================================================== command line
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", default="games/css_default.json")
    ap.add_argument("--game", default="css", help="short_name of the game row in pulsestats_games")
    ap.add_argument("--prune", action="store_true", help="delete default stats/infos/entities/events missing from the file")
    ap.add_argument("--dry-run", action="store_true", help="validate and show what would be written, change nothing")
    args = ap.parse_args()

    try:
        bundle = load_pack(args.pack)
    except ValueError as e:                 # json.JSONDecodeError is a ValueError too
        print(f"{args.pack}: {e}")
        return 1
    errors = validate_pack(bundle)
    if errors:
        print(f"{len(errors)} problem(s) in {args.pack}, nothing written:")
        for e in errors:
            print("  -", e)
        return 1
    print(f"{args.pack}: valid")

    if args.dry_run:
        counts = import_pack(MemoryStore(), 0, bundle)
        print("dry run, would write:", counts)
        return 0

    from pulsestats.core.Config import Config, ConfigError
    from pulsestats.core.DatabaseHandler import DatabaseHandler

    try:
        config = Config.from_env()          # PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME
    except ConfigError as e:
        print(f"Configuration error: {e}")
        return 1
    db = DatabaseHandler(config)
    db.apply_schema()                       # makes sure every table (including the *_defaults ones) exists
    row = db.fetch_one("SELECT id FROM pulsestats_games WHERE short_name = %s", (args.game,))
    if row is None:
        print(f"No game with short_name '{args.game}' in pulsestats_games. Insert it first.")
        return 1
    with db.transaction() as cur:
        counts = import_pack(MysqlStore(cur), int(row["id"]), bundle, prune=args.prune)
    print(f"imported into the defaults of game '{args.game}':", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
