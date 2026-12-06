"""
event/listeners.py

Event listeners (#497): what an event does on its own, without a stat or an info to hang it on.

A stat's rule runs on an event to change THAT stat, and before listeners it was the only place a pack could react to
an event: a broadcast on round_start needed a stat that changed on round_start. A listener belongs to the event
type itself:

    {
        "event_name": "round_start",
        ...
        "listeners": [
            {
                "enabled": "len(server.online_players) >= 2",
                "variables": {"online": "len(server.online_players)"},
                "run": ["entity_manager.set_entity_stat('server', server, 'rounds', 'increment', 1)"],
                "notification": {"broadcast": "{config.ChatTag} Round started with {variables.online} players"}
            }
        ]
    }

* `enabled` (optional): a condition; the listener does nothing when it is false.
* `variables` (optional): worked out in order, read as `variables.<name>` by what follows. Values are the
  same as a stat rule's: an expression, a number, an if/elif/else list, a `for` loop.
* `run` (optional): values worked out for what they DO - the namespace functions (`entity_manager.set_entity_stat`,
  `player_manager.send_notification`...). What they give is thrown away.
* `notification` (optional): the same object as a stat rule's - "broadcast" or a player role of the event, each a
  template, with `enabled` conditions - sent whether or not any stat moved.
* `description` (optional): what it is for, for whoever reads the pack.

What a listener reads is what a rule reads: `event.*` (the payload and `event.name`), the roles (a player role with
its whole session: `player.session.is_afk`, `.session.stats.kills`...), `server`, `config`, `now` - no `this`.
A built-in event (player_state, player_connect...) takes listeners too, and only them: EventManager.set_builtin_listeners.

A listener needs `run` or `notification`. The listeners of an event run in order, after its stat rules, so they read
the values the event left. MinPlayers does not hold them back (they are not stats): a listener that changes a stat
on a quiet server says so in its `enabled`.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pulsestats.resolvers.ValueResolver import ValueResolver, operand_expressions

MAX_LISTENERS = 16
MAX_RUN = 16
MAX_DESCRIPTION = 255
_KEYS = {"enabled", "variables", "run", "notification", "description", "_comment"}


@dataclass
class EventListener:
    enabled: Any = 1
    variables: dict[str, Any] = field(default_factory=dict)
    run: list[Any] = field(default_factory=list)
    notification: dict[str, str] = field(default_factory=dict)
    notification_enabled: Any = 1
    recipient_enabled: dict[str, Any] = field(default_factory=dict)
    reads_online_players: bool = False


# parsing and evaluating a value is ValueResolver's (if/elif/else, loops), whatever owns it
_VALUES = ValueResolver({})


def parse_listeners(raw: Any, event_name: str = "?") -> list[EventListener]:
    """The `listeners` of an event type, checked. Raises ValueError with what is wrong."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_LISTENERS:
        raise ValueError(f"listeners of '{event_name}' must be a list of at most {MAX_LISTENERS} objects")
    return [_parse_one(item, f"listeners[{index}] of '{event_name}'", event_name) for index, item in enumerate(raw)]


def _parse_one(item: Any, where: str, event_name: str) -> EventListener:
    if not isinstance(item, Mapping):
        raise ValueError(f"{where} must be an object")
    unknown = set(item) - _KEYS
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(sorted(map(str, unknown)))} "
                         f"(allowed: enabled, variables, run, notification, description)")
    description = item.get("description")
    if description is not None and (not isinstance(description, str) or len(description) > MAX_DESCRIPTION):
        raise ValueError(f"{where}: description must be a string of at most {MAX_DESCRIPTION} characters")

    listener = EventListener()
    if "enabled" in item:
        listener.enabled = ValueResolver._check_notification_enabled(item["enabled"], event_name)

    raw_variables = item.get("variables") or {}
    if not isinstance(raw_variables, Mapping):
        raise ValueError(f"{where}: variables must be an object {{name: value}}")
    for name, value in raw_variables.items():
        ValueResolver._check_variable_name(name, f"{where}: variable")
        listener.variables[name] = _VALUES._check_operand(value, f"{where}: variable '{name}'")

    run = item.get("run") or []
    if isinstance(run, (str, Mapping)):
        run = [run]
    if not isinstance(run, list) or len(run) > MAX_RUN:
        raise ValueError(f"{where}: run must be a list of at most {MAX_RUN} values")
    listener.run = [_VALUES._check_operand(value, f"{where}: run[{index}]") for index, value in enumerate(run)]

    (listener.notification, listener.notification_enabled,
     listener.recipient_enabled) = ValueResolver.parse_notification(item.get("notification") or {}, event_name)
    if "this" in listener.notification:
        raise ValueError(f"{where}: a listener has no 'this': send to 'broadcast' or to a player role of the event")
    if not listener.run and not listener.notification:
        raise ValueError(f"{where} does nothing: give it a 'run' or a 'notification'")

    operands = [*listener.variables.values(), *listener.run]
    listener.reads_online_players = any(
        "online_players" in expression for operand in operands for expression in operand_expressions(operand)
    ) or "online_players" in str(listener.enabled)
    return listener


def check_listeners(value: Any) -> bool:
    """Event.FIELDS validator: the shape only (the roles a notification names are checked where they are known)."""
    try:
        parse_listeners(value)
    except ValueError:
        return False
    return True


def evaluate(value: Any, context: Mapping[str, Any]) -> tuple[bool, Any]:
    """A value parse_listeners() checked: (True, result), or (False, None) when no if/elif branch applies."""
    return _VALUES.evaluate_operand(value, context)
