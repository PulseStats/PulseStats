"""
entity/info/info.py
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING, Mapping

from pulsestats.entity.sections import parse_section_key
from pulsestats.Constants import ValueType, parse_duration_value
from pulsestats.Constants import MAX_STRING_LENGTH, Operation
from pulsestats.resolvers.ValueResolver import ValueResolver, operand_expressions
from pulsestats.utils.common import is_identifier, parse_column_flag, parse_scoreboard, valid_target_name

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
            "essential": False,
            "validator": _is_valid_value_type,
            "error_msg": "value_type must be int, float, bool, string, or entity_<entity_type_code>",
        },
        "default_value": {
            "essential": False,
            "validator": lambda x: isinstance(x, (str, int, float, bool)),
            "error_msg": "default_value must match value_type (entity defaults must be strings)",
        },
        "is_hidden": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_hidden must be a boolean",
        },
        "value_config": {
            "essential": False,
            "validator": lambda x: isinstance(x, dict) and "type" in x and "initial" in x,
            "error_msg": "value_config must be an object with 'type' and 'initial' keys",
        },
    }

    UPDATABLE = ("display_name", "description", "value_type", "default_value", "value_config", "is_hidden")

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
        value_config: Mapping[str, Any] | None = None,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.id: int = id
        self.info_key: str = info_key
        self.display_name: str = display_name
        self.description: str | None = description
        self.is_hidden: bool = is_hidden
        self.entity_type: EntityType | None = entity_type

        if value_config is None:
            value_config = {"type": value_type, "initial": default_value}
        elif value_config.get("type") != value_type or value_config.get("initial") != default_value:
            raise ValueError("value_config type/initial must match value_type/default_value")
        self.value_config: dict[str, Any] = dict(value_config)
        self.value_type_str: str = value_type
        self.value_type, self.value_entity_type_code = self._check_value_type(value_type)
        self.value_entity_type: EntityType | None = None
        self.default_value: Any = self._check_default(self.value_type, default_value)
        self.value_config["initial"] = self.default_value  # both columns are compared on load: same coerced value
        self.value_resolver = ValueResolver(self.value_config)
        try:
            self.value_resolver.resolve()
        except ValueError as e:
            raise ValueError(f"Invalid value_config for info '{info_key}': {e}") from None
        # the section (category) it is shown in on the website and in game (entity/sections.py)
        parse_section_key(self.value_config.get("section"), f"info '{info_key}'")
        # `value_config.scoreboard`: true or a column number when the online scoreboard shows it, else None
        self.scoreboard: bool | int | None = parse_scoreboard(self.value_config.get("scoreboard"), info_key)
        # `value_config.ranking` (#274): true or a column number when the type's listing and leaderboard show it
        self.ranking: bool | int | None = parse_column_flag(self.value_config.get("ranking"), info_key, "ranking")
        # `value_config.from_stats`: worked out from the entity's own stats (a player's badge from their skill)
        self.from_stats: Any = self._parse_from_stats(self.value_config, info_key)
        self.from_stats_reads_infos: bool = _reads_infos(self.from_stats)

    @staticmethod
    def _parse_from_stats(config: Mapping[str, Any], info_key: str) -> Any:
        """
        `value_config.from_stats`: an operand - a value, an expression, an if / elif / else list - worked out from
        the entity's own `stats.*` and `infos.*` (and `config.*`) when an event involves it or changes one of
        its stats, and they changed since (EntityInfoManager.apply_from_stats). A player's badge is one: the ladder
        of their skill.
        None when the info has none.
        """
        raw = config.get("from_stats")
        if raw is None:
            return None
        try:
            return ValueResolver({}).resolve_this_value(raw)
        except ValueError as e:
            raise ValueError(f"Invalid value_config.from_stats for info '{info_key}': {e}") from None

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

        config = dict(fields["value_config"]) if "value_config" in fields else dict(self.value_config)
        if "value_type" in fields:
            config["type"] = fields["value_type"]
        if "default_value" in fields:
            config["initial"] = fields["default_value"]
        new_type_str = config.get("type")
        new_type, new_entity_type_code = self._check_value_type(new_type_str)
        new_default = self._check_default(new_type, config.get("initial"), new_type_str)
        config["initial"] = new_default
        resolver = ValueResolver(config)
        resolver.resolve()
        scoreboard = parse_scoreboard(config.get("scoreboard"), self.info_key)
        ranking = parse_column_flag(config.get("ranking"), self.info_key, "ranking")
        from_stats = self._parse_from_stats(config, self.info_key)

        for key in ("display_name", "description", "is_hidden"):
            if key in fields:
                setattr(self, key, fields[key])
        self.value_type = new_type
        if new_entity_type_code != self.value_entity_type_code:
            self.value_entity_type = None
        self.value_entity_type_code = new_entity_type_code
        self.value_type_str = new_type_str
        self.default_value = new_default
        self.value_config = config
        self.value_resolver = resolver
        self.scoreboard = scoreboard
        self.ranking = ranking
        self.from_stats = from_stats
        self.from_stats_reads_infos = _reads_infos(from_stats)
        # its default may have changed: the cached entity contexts are stale (#263)
        if self.entity_type is not None:
            self.entity_type.definitions_changed()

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
            "value_config": self.value_config,
            "is_hidden": self.is_hidden,
        }

    def handle_operation(self, operation: Operation | str, current_value: Any, operation_value: Any) -> Any:
        if isinstance(operation, str):
            operation = Operation(operation)
        if self.value_type is ValueType.ENTITY and operation is not Operation.ABSOLUTE:
            raise ValueError(f"Info '{self.info_key}' references an entity, only 'absolute' can change it")
        if self.value_type is ValueType.BOOL:
            return self.value_type.coerce(operation_value)
        if current_value is None:
            current_value = self.default_value
        if self.value_type in (ValueType.DURATION, ValueType.TIME) and isinstance(operation_value, str)                 and operation is not Operation.ABSOLUTE:
            # a length of time is what gets added, the same as for a stat (entity/stat/stat.py)
            operation_value = parse_duration_value(operation_value)
        if operation is Operation.ABSOLUTE:
            result = operation_value
        elif operation is Operation.INCREMENT:
            result = f"{current_value}{operation_value}" if self.value_type is ValueType.STRING else current_value + operation_value
        elif operation is Operation.DECREMENT:
            if self.value_type is ValueType.STRING:
                raise ValueError(f"Cannot decrement info '{self.info_key}'")
            result = current_value - operation_value
        else:
            raise ValueError(f"Unknown operation {operation!r}")
        result = self.value_type.coerce(result) if self.value_type is not ValueType.ENTITY else result
        if self.value_type is ValueType.STRING and len(result) > MAX_STRING_LENGTH:
            raise ValueError(f"Info '{self.info_key}' would be longer than {MAX_STRING_LENGTH} characters")
        return result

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


def _reads_infos(from_stats: Any) -> bool:
    """
    Whether a `from_stats` operand reads the entity's infos: when it does not (a badge reads `stats`), a change of
    one of them - a scoreboard's score on every player_score - is no reason to work it out again. Read from the
    text, as `reads_online_players` is: a false yes costs an evaluation, a false no would cost a stale value.
    """
    return from_stats is not None and any("infos" in expression for expression in operand_expressions(from_stats))
