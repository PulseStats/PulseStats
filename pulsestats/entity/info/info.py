"""
entity/info/info.py
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.utils.common import is_identifier, valid_target_name

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType


def _parse_value_type(value_type: str) -> tuple[ValueType, str | None]:
    if not isinstance(value_type, str):
        raise ValueError(f"Invalid info value type {value_type!r}")
    scalar_types = {value.value for value in ValueType if value is not ValueType.ENTITY}
    if value_type in scalar_types:
        return ValueType(value_type), None
    if value_type.startswith("entity_"):
        entity_type_code = value_type[len("entity_"):]
        if is_identifier(entity_type_code):
            return ValueType.ENTITY, entity_type_code
    raise ValueError(f"Invalid info value type {value_type!r}")


def _is_valid_value_type(value_type: Any) -> bool:
    try:
        _parse_value_type(value_type)
        return True
    except ValueError:
        return False


class EntityInfoDefinition:
    # Fields Validation
    FIELDS = {
        "entity_type": {
            "essential": True,
            "validator": is_identifier,
            "error_msg": "entity_type must be an identifier (letters, digits, underscore)",
        },
        "info_key": {
            "essential": True,
            "validator": is_identifier,
            "error_msg": "info_key must be an identifier (letters, digits, underscore, max 64)",
        },
        "display_name": {
            "essential": True,
            "validator": lambda x: isinstance(x, str) and 0 < len(x) <= 128,
            "error_msg": "display_name must be a non-empty string (max 128)",
        },
        "description": {
            "essential": False,
            "validator": lambda x: x is None or (isinstance(x, str) and len(x) <= 256),
            "error_msg": "description must be a string (max 256)",
        },
        "value_type": {
            "essential": True,
            "validator": _is_valid_value_type,
            "error_msg": "value_type must be int, float, bool, string, or entity_<entity_type_code>",
        },
        "default_value": {
            "essential": True,
            "validator": lambda x: isinstance(x, (str, int, float, bool)),
            "error_msg": "default_value must match value_type (entity defaults must be strings)",
        },
        "is_hidden": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_hidden must be a boolean",
        },
    }

    UPDATABLE = ("display_name", "description", "value_type", "default_value", "is_hidden")

    def __init__(
        self,
        id: int,
        info_key: str,
        display_name: str,
        description: str | None,
        value_type: str,
        default_value: Any,
        is_hidden: bool = False,
        entity_type: EntityType | None = None,  # This can be set later.
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.id: int = id
        self.info_key: str = info_key
        self.display_name: str = display_name
        self.description: str | None = description
        self.is_hidden: bool = is_hidden
        self.entity_type: EntityType | None = entity_type

        self.value_type_str: str = value_type
        self.value_type, self.value_entity_type_code = self._check_value_type(value_type)
        self.value_entity_type: EntityType | None = None
        self.default_value: Any = self._check_default(self.value_type, default_value)

    @staticmethod
    def _check_value_type(value_type: str) -> tuple[ValueType, str | None]:
        return _parse_value_type(value_type)

    def _check_default(self, value_type: ValueType, default: Any, type_label: str | None = None) -> Any:
        type_label = type_label or value_type.value
        if value_type is ValueType.ENTITY:
            # "" = no entity; anything else must be a target name as it is stored (" x " would never match one)
            if not isinstance(default, str) or (default != "" and valid_target_name(default) != default):
                raise ValueError(f"default_value {default!r} of a {type_label} info must be \"\" or a target name")
            return default
        try:
            return value_type.coerce(default)
        except ValueError:
            raise ValueError(f"default_value {default!r} does not match type {type_label}") from None

    def update(self, **fields: Any) -> None:
        unknown = [k for k in fields if k not in self.UPDATABLE]
        if unknown:
            raise ValueError(f"Cannot update fields: {', '.join(unknown)}")

        new_type_str = fields.get("value_type", self.value_type_str)
        new_type, new_entity_type_code = self._check_value_type(new_type_str)
        new_default = self._check_default(new_type, fields.get("default_value", self.default_value), new_type_str)

        for key, value in fields.items():
            if key not in ("value_type", "default_value"):
                setattr(self, key, value)
        self.value_type = new_type
        if new_entity_type_code != self.value_entity_type_code:
            self.value_entity_type = None
        self.value_entity_type_code = new_entity_type_code
        self.value_type_str = new_type_str
        self.default_value = new_default

    def set_entity_type(self, entity_type: EntityType) -> None:
        self.entity_type = entity_type

    def set_value_entity_type(self, entity_type: EntityType | None) -> None:
        if entity_type is not None and entity_type.code != self.value_entity_type_code:
            raise ValueError(
                f"Info value type expects entity '{self.value_entity_type_code}', not '{entity_type.code}'"
            )
        self.value_entity_type = entity_type

    def persisted_fields(self) -> dict[str, Any]:
        return {
            "display_name": self.display_name,
            "description": self.description,
            "value_type": self.value_type_str,
            "default_value": self.default_value,
            "is_hidden": self.is_hidden,
        }

    def check_value(self, val: Any) -> bool:
        return self.value_type.check(val)

    def __repr__(self) -> str:
        return f"EntityInfoDefinition(#{self.id} {self.info_key} {self.value_type_str})"


@dataclass
class EntityInfo:
    info: EntityInfoDefinition
    value: Any

    def set_value(self, new_val: Any) -> bool:
        if not self.info.check_value(new_val):
            return False
        self.value = new_val
        return True
