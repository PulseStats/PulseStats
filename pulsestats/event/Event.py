"""
event/Event.py

An Event is a TYPE of event ("player_death"): its display name, the ROLES that take part
(attacker, victim, weapon, each one an entity of some type) and the schema of the extra payload
fields: {"headshot": {"type": "bool", "default": false}, "damage": {"type": "int", "required": true}}.

`event_override_name`: a mod's event (e.g. "ze_player_death") that declares event_override_name = "player_death"
REPLACES the game's player_death on this server. While the overriding event is registered and active, a pushed
`player_death` does not fire (no rules, no log). See EventManager.is_overridden().

Timestamps are set where an event happens (EventManager.process_event), not here.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping, TYPE_CHECKING

from pulsestats.Constants import MAX_STRING_LENGTH, ValueType
from pulsestats.utils.common import is_identifier

if TYPE_CHECKING:
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityType import EntityType
    from pulsestats.entity.stat.stat import EntityStatDefinition

# Role names are exposed to expressions next to these objects, so they can't be used as role keys.
RESERVED_NAMES = {"event", "server", "config", "now", "stats", "infos", "this"}

_MAX_STRING_VALUE = MAX_STRING_LENGTH       # a payload string must fit in a string stat
_MAX_PAYLOAD_FIELDS = 64


def _storable_scalar(value: Any) -> bool:
    """
    A field kept by a payload without declared fields. The payload goes to a JSON column in the flush transaction, so
    it must be a value MySQL stores: a refused value would fail every later flush of the server.
    """
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return ValueType.INT.check(value)                         # 64 bits, like an int field
    if isinstance(value, float):
        return ValueType.FLOAT.check(value)                       # finite
    return isinstance(value, str) and len(value) <= _MAX_STRING_VALUE


def check_fields_schema(schema: Any) -> bool:
    """event_data validator: {"field": {"type": "int|float|string|bool", "required": bool, "default": ...}}"""
    if not isinstance(schema, dict) or len(schema) > _MAX_PAYLOAD_FIELDS:
        return False
    for name, spec in schema.items():
        if not is_identifier(name) or name in RESERVED_NAMES or not isinstance(spec, dict):
            return False
        try:
            value_type = ValueType(spec.get("type"))              # ValueError for anything else, a non-string too
            if value_type is ValueType.ENTITY:                     # entity values are for infos only
                return False
            if "default" in spec:
                value_type.coerce(spec["default"])
        except ValueError:
            return False
    return True


@dataclass
class EventRole:
    key: str
    entity_type: EntityType


@dataclass
class StatChange:
    """What an event did to one stat (returned by `trigger` and the `reports` of an event push)."""
    entity: Entity
    stat_key: str
    old_value: Any
    new_value: Any
    role: str | None = None          # the event role of the entity ("attacker", "victim"...)

    def to_dict(self) -> dict[str, Any]:
        definition = self.entity.type.stats.get(self.stat_key)
        return {
            "entity_type": self.entity.type.code,
            "target_name": self.entity.target_name,
            "role": self.role,
            "stat_key": self.stat_key,
            "display_name": definition.display_name if definition is not None else self.stat_key,
            "old": self.old_value,
            "new": self.new_value,
        }


MAX_REPORT_KEYS = 64


class Report:
    """
    What a plugin wants back about one event (`report` of an event push or a trigger), a choice of stats:
        true                       every leaderboard stat that is not hidden
        false or []                none (the plugin only wants to know what happened to the event)
        ["skill", "weapon.kills"]  these stats: "skill" is the skill of every entity type, "weapon.kills" only the weapon's
    Raises ValueError for anything else.
    """

    def __init__(self, report: Any):
        if report is True:
            self._keys: frozenset[str] | None = None
        elif report is False:
            self._keys = frozenset()
        elif (isinstance(report, list) and len(report) <= MAX_REPORT_KEYS
              and all(isinstance(key, str) and 0 < len(key) <= 129 for key in report)):
            self._keys = frozenset(report)
        else:
            raise ValueError(f"'report' must be true, false or a list of at most {MAX_REPORT_KEYS} stat keys")

    def wants(self, type_code: str, definition: EntityStatDefinition) -> bool:
        if self._keys is None:
            return definition.is_leaderboard and not definition.is_hidden
        return definition.stat_key in self._keys or f"{type_code}.{definition.stat_key}" in self._keys

    def changes(self, changes: list[StatChange]) -> list[dict[str, Any]]:
        """
        The changes of these stats that moved: a stat's first value is recorded as a change even when a rule adds 0,
        and a player must not read "+0".
        """
        result = []
        for change in changes:
            definition = change.entity.type.stats.get(change.stat_key)
            if definition is not None and change.old_value != change.new_value and self.wants(change.entity.type.code, definition):
                result.append(change.to_dict())
        return result

    def values(self, participants: Mapping[str, Entity], read_value: Callable[[Entity, str], Any]) -> list[dict[str, Any]]:
        """
        The value after the event of these stats for every participant, moved or not: a plugin shows the other side of a
        kill with it ("Alice (1005) got +5 Skill for killing Bob (1000)" when Bob lost nothing). Derived stats too.
        """
        result = []
        for role, entity in participants.items():
            for key, definition in entity.type.stats.items():
                if self.wants(entity.type.code, definition):
                    result.append({"role": role, "entity_type": entity.type.code, "target_name": entity.target_name,
                                   "stat_key": key, "display_name": definition.display_name,
                                   "value": read_value(entity, key)})
        return result


class Event:
    # Fields Validation
    FIELDS = {
        "event_name": {
            "essential": True,
            "validator": lambda x: is_identifier(x) and x not in RESERVED_NAMES,
            "error_msg": "event_name must be an identifier (letters, digits, underscore, max 64)",
        },
        "event_displayname": {
            "essential": True,
            "validator": lambda x: isinstance(x, str) and 0 < len(x) <= 256,
            "error_msg": "event_displayname must be a non-empty string (max 256)",
        },
        # the entity type the event is mainly about (optional, informational)
        "event_entity_type": {
            "essential": False,
            "validator": lambda x: x is None or is_identifier(x),
            "error_msg": "event_entity_type must be an entity type code",
        },
        # {"attacker": "player", "victim": "player", "weapon": "weapon"}
        "roles": {
            "essential": False,
            "validator": lambda x: isinstance(x, dict) and len(x) <= 16 and all(
                is_identifier(k) and k not in RESERVED_NAMES and is_identifier(v) for k, v in x.items()
            ),
            "error_msg": "roles must be an object {role_key: entity_type_code} (role keys can't be: "
                         + ", ".join(sorted(RESERVED_NAMES)) + ")",
        },
        # optional: an event with only roles is valid
        "event_data": {
            "essential": False,
            "validator": check_fields_schema,
            "error_msg": "event_data must be {field: {type: int|float|string|bool, required?: bool, default?: value}}",
        },
        "event_override_name": {
            "essential": False,
            "validator": lambda x: x is None or is_identifier(x),
            "error_msg": "event_override_name must be an event name",
        },
        "description": {
            "essential": False,
            "validator": lambda x: x is None or (isinstance(x, str) and len(x) <= 255),
            "error_msg": "description must be a string (max 255)",
        },
        "is_active": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_active must be a boolean",
        },
    }

    def __init__(
        self,
        id: int,
        event_name: str,
        event_displayname: str,
        event_entity_type: EntityType | None = None,
        event_data: Mapping[str, Any] | None = None,
        event_override_name: str | None = None,
        description: str | None = None,
        is_active: bool = True,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.id: int = id
        self.event_name: str = event_name
        self.event_displayname: str = event_displayname
        self.event_entity_type: EntityType | None = event_entity_type
        self.event_data: dict[str, Any] = dict(event_data or {})     # payload schema
        self.event_override_name: str | None = event_override_name
        self.event_override: Event | None = None                      # the event THIS one overrides (resolved later)
        self.overridden_by: Event | None = None                       # the event that overrides THIS one (resolved later)
        self.builtin: bool = False                                    # fired by the daemon itself, never pushed by a plugin
        self.description: str | None = description
        self.is_active: bool = is_active
        self.created_at = created_at
        self.updated_at = updated_at
        self.roles: dict[str, EventRole] = {}

    # ----------------------------------------------------------------------------------
    # Roles
    # ----------------------------------------------------------------------------------
    def set_roles(self, roles: Mapping[str, EntityType]) -> None:
        self.roles = {key: EventRole(key, entity_type) for key, entity_type in roles.items()}

    def roles_of_type(self, entity_type: EntityType) -> list[str]:
        return [key for key, role in self.roles.items() if role.entity_type is entity_type]

    def infer_role(self, entity_type: EntityType) -> str | None:
        """
        Which role does a stat of `entity_type` apply to when its rule gives no `role`?
        None = this event has no role of that type; ValueError = ambiguous (e.g. attacker AND
        victim are both players), the stat must say `"role": "attacker"`.
        """
        keys = self.roles_of_type(entity_type)
        if not keys:
            return None
        if len(keys) > 1:
            raise ValueError(
                f"event '{self.event_name}' has several '{entity_type.code}' roles {keys}; "
                f"add \"role\": \"<one of them>\" to the stat's rule"
            )
        return keys[0]

    def persisted_fields(self) -> dict[str, Any]:
        return {
            "event_displayname": self.event_displayname,
            "event_entity_type": self.event_entity_type.code if self.event_entity_type else None,
            "event_data": self.event_data,
            "event_override_name": self.event_override_name,
            "description": self.description,
            "is_active": self.is_active,
            "roles": {key: role.entity_type.code for key, role in self.roles.items()},
        }

    # ----------------------------------------------------------------------------------
    # Payload validation
    # ----------------------------------------------------------------------------------
    def validate_payload(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """
        Check the payload a game server sent for this event and return the cleaned dict that is
        both evaluated by rules (`event.headshot`) and stored in the raw event log.
        Raises ValueError for a bad payload.

        * role values are kept as sent (SteamID string / userid / target name), resolved later;
        * declared fields are type-checked, defaults applied, `required` enforced;
        * when the event declares NO fields we run in "lenient" mode and accept any scalar field
          (handy while prototyping a game pack); declare fields to get strictness.
        """
        if not isinstance(data, Mapping):
            raise ValueError("event data must be an object")

        payload: dict[str, Any] = {}
        for key in self.roles:
            if data.get(key) is not None:
                value = data[key]
                if isinstance(value, bool) or not isinstance(value, (str, int)):
                    raise ValueError(f"role '{key}' must be a string or an integer")
                payload[key] = value

        if self.event_data:
            for name, spec in self.event_data.items():
                value_type = ValueType(spec["type"])
                if data.get(name) is not None:
                    try:
                        value = value_type.coerce(data[name])
                    except ValueError:
                        raise ValueError(f"field '{name}' must be a {value_type.value}") from None
                    if isinstance(value, str) and len(value) > _MAX_STRING_VALUE:
                        raise ValueError(f"field '{name}' is too long (max {_MAX_STRING_VALUE})")
                    payload[name] = value
                elif spec.get("required"):
                    raise ValueError(f"missing required field '{name}'")
                elif "default" in spec:
                    payload[name] = value_type.coerce(spec["default"])
        else:
            for name, value in list(data.items())[:_MAX_PAYLOAD_FIELDS]:
                if name in self.roles or not is_identifier(name) or name in RESERVED_NAMES:
                    continue
                if _storable_scalar(value):
                    payload[name] = value
        return payload

    def __repr__(self) -> str:
        return f"Event(#{self.id} {self.event_name})"
