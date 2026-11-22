"""
entity/stat/stat.py
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, TYPE_CHECKING

from pulsestats.Constants import MAX_STRING_LENGTH, Operation, ValueType, parse_duration_value
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.resolvers.ValueResolver import ValueResolver
from pulsestats.utils.common import is_identifier

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType


class EntityStatDefinition:
    # Fields Validation
    FIELDS = {
        "entity_type": {
            "essential": True,
            "validator": is_identifier,
            "error_msg": "entity_type must be an identifier (letters, digits, underscore)",
        },
        "stat_key": {
            "essential": True,
            "validator": is_identifier,
            "error_msg": "stat_key must be an identifier (letters, digits, underscore, max 64)",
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
        "value_config": {
            "essential": True,
            "validator": lambda x: isinstance(x, dict) and "type" in x and "initial" in x,
            "error_msg": "value_config must be an object with 'type' and 'initial' keys",
        },
        "is_main": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_main must be a boolean",
        },
        "is_leaderboard": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_leaderboard must be a boolean",
        },
        "is_hidden": {
            "essential": False,
            "validator": lambda x: isinstance(x, bool),
            "error_msg": "is_hidden must be a boolean",
        },
    }

    UPDATABLE = ("display_name", "description", "value_config", "is_main", "is_leaderboard", "is_hidden")

    def __init__(
        self,
        id: int,
        stat_key: str,
        display_name: str,
        description: str | None,
        value_config: Mapping[str, Any],
        is_main: bool = False,
        is_leaderboard: bool = False,
        is_hidden: bool = False,
        entity_type: EntityType | None = None,  # This can be set later.
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.id: int = id
        self.stat_key: str = stat_key
        self.display_name: str = display_name
        self.description: str | None = description
        self.value_config: dict[str, Any] = dict(value_config)
        self.is_main: bool = is_main
        self.is_leaderboard: bool = is_leaderboard
        self.is_hidden: bool = is_hidden
        self.entity_type: EntityType | None = entity_type

        # Filled by _apply_compiled()
        self.stat_type: ValueType = ValueType.INT
        self.initial_value: Any = None
        self.value_resolver: ValueResolver = ValueResolver(self.value_config)
        self.min_expression: Any = None
        self.max_expression: Any = None
        self.formula: str | None = None

        self._apply_compiled(self._compile(self.value_config))

    # ----------------------------------------------------------------------------------
    # value_config parsing
    # ----------------------------------------------------------------------------------
    def _compile(self, value_config: Mapping[str, Any]) -> tuple:
        raw_type = value_config.get("type")
        try:
            stat_type: ValueType | None = ValueType(raw_type)      # ValueError for anything else, a non-string too
        except ValueError:
            stat_type = None
        if stat_type is None or stat_type is ValueType.ENTITY:      # entity values are for infos only
            allowed = ", ".join(v.value for v in ValueType if v is not ValueType.ENTITY)
            raise ValueError(f"Invalid stat type {raw_type!r} for '{self.stat_key}' (allowed: {allowed})")

        initial = self._check_initial(stat_type, value_config.get("initial"))

        resolver = ValueResolver(value_config)
        resolver.resolve()  # raises ValueError with a precise message on bad rules

        # optional clamps. Numbers or expressions, e.g.
        # "max": "config.css_zescape.zombie_infect_points_max_normal"
        limits: list[Any] = []
        for name in ("min", "max"):
            limit = value_config.get(name)
            if limit is not None:
                if not stat_type.is_numeric:
                    raise ValueError(f"'{name}' only makes sense for a numeric stat (int, float, duration, time)")
                try:
                    Evaluator.check_syntax(limit)
                except EvaluationError as e:
                    raise ValueError(f"'{name}': {e}") from None
            limits.append(limit)

        formula = value_config.get("formula")
        if formula is not None:
            if not isinstance(formula, str):
                raise ValueError("'formula' must be an expression string")
            try:
                Evaluator.check_syntax(formula)
            except EvaluationError as e:
                raise ValueError(f"'formula': {e}") from None
            if resolver.event_rules:
                raise ValueError("A derived stat ('formula') cannot also have 'events'")

        return stat_type, initial, resolver, limits[0], limits[1], formula

    def _apply_compiled(self, compiled: tuple) -> None:
        (
            self.stat_type,
            self.initial_value,
            self.value_resolver,
            self.min_expression,
            self.max_expression,
            self.formula,
        ) = compiled

    @staticmethod
    def _check_initial(stat_type: ValueType, value: Any) -> Any:
        if stat_type in (ValueType.DURATION, ValueType.TIME) and not stat_type.check(value):
            # `"initial": "never"` for a point in time, `"initial": "90 minutes"` for a duration: these types
            # accept what a human writes (Constants.parse_time_value), and an initial is written by a human.
            # It is resolved when the definition is registered, so `"initial": "now"` is that moment.
            try:
                return stat_type.coerce(value)
            except ValueError as e:
                raise ValueError(f"Invalid initial value {value!r} for a {stat_type.value} stat: {e}") from None
        if not stat_type.check(value):
            raise ValueError(f"Invalid initial value {value!r} for a {stat_type.value} stat")
        if stat_type is ValueType.STRING and len(value) > MAX_STRING_LENGTH:
            raise ValueError(f"Initial value is longer than {MAX_STRING_LENGTH} characters")
        return float(value) if stat_type is ValueType.FLOAT else value

    # ----------------------------------------------------------------------------------
    # Modification
    # ----------------------------------------------------------------------------------
    def update(self, **fields: Any) -> None:
        unknown = [k for k in fields if k not in self.UPDATABLE]
        if unknown:
            raise ValueError(f"Cannot update fields: {', '.join(unknown)}")

        compiled = None
        if "value_config" in fields:
            compiled = self._compile(fields["value_config"])

        for key, value in fields.items():
            setattr(self, key, dict(value) if key == "value_config" else value)
        if compiled is not None:
            self._apply_compiled(compiled)

    def set_entity_type(self, entity_type: EntityType) -> None:
        self.entity_type = entity_type

    @property
    def is_derived(self) -> bool:
        return self.formula is not None

    def persisted_fields(self) -> dict[str, Any]:
        """The fields stored in the DB (used to detect "nothing changed" on re-register)."""
        return {
            "display_name": self.display_name,
            "description": self.description,
            "value_config": self.value_config,
            "is_main": self.is_main,
            "is_leaderboard": self.is_leaderboard,
            "is_hidden": self.is_hidden,
        }

    # ----------------------------------------------------------------------------------
    # Applying operations
    # ----------------------------------------------------------------------------------
    def handle_operation(self, operation: Operation | str, current_value: Any, operation_value: Any) -> Any:
        """
        Apply `operation` to `current_value` and return the new value (already coerced to
        the stat's type).
        """
        if isinstance(operation, str):
            operation = Operation(operation)

        if self.stat_type is ValueType.BOOL:
            return ValueType.BOOL.coerce(operation_value)

        if current_value is None:
            current_value = self.initial_value

        if self.stat_type in (ValueType.DURATION, ValueType.TIME) and isinstance(operation_value, str)                 and operation is not Operation.ABSOLUTE:
            # `"increment": "90 minutes"`. What is added to a duration OR to a point in time is a LENGTH of
            # time, so both go through parse_duration_value: "2 hours ago" shifts nothing, it names a moment,
            # and naming a moment is what `absolute` is for (where the type's own coerce() reads it).
            operation_value = parse_duration_value(operation_value)

        if operation is Operation.ABSOLUTE:
            result = operation_value
        elif operation is Operation.INCREMENT:
            if self.stat_type is ValueType.STRING:
                result = f"{current_value}{operation_value}"
            else:
                result = current_value + operation_value
        elif operation is Operation.DECREMENT:
            if self.stat_type is ValueType.STRING:
                raise ValueError(f"Cannot decrement the string stat '{self.stat_key}'")
            result = current_value - operation_value
        else:  # pragma: no cover - the enum has only three members
            raise ValueError(f"Unknown operation {operation!r}")

        result = self.stat_type.coerce(result)
        if self.stat_type is ValueType.STRING and len(result) > MAX_STRING_LENGTH:
            raise ValueError(f"'{self.stat_key}' would be longer than {MAX_STRING_LENGTH} characters")
        return result

    def apply_limits(self, value: Any, context: Mapping[str, Any]) -> Any:
        if not self.stat_type.is_numeric:
            return value
        if self.min_expression is not None:
            low = Evaluator.evaluate(self.min_expression, context)
            if value < low:
                value = low
        if self.max_expression is not None:
            high = Evaluator.evaluate(self.max_expression, context)
            if value > high:
                value = high
        return self.stat_type.coerce(value)

    def compute_formula(self, context: Mapping[str, Any]) -> Any:
        return self.stat_type.coerce(Evaluator.evaluate(self.formula, context))

    def formula_value(self, context: Mapping[str, Any]) -> Any:
        """
        `compute_formula()`, with the stat's `initial` for a formula that cannot be computed.

        A derived stat is read on every profile, listing and leaderboard, so a formula that fails has to give
        a value rather than a hole: `initial` is what the stat is worth before anything happened to it, which
        is what a formula naming a stat an entity has never had is worth too. A zero divisor is not a failure
        any more (see Evaluator._divide()), so what is left here is a real mistake in the formula - an unknown
        name, a string where a number belongs - and the caller logs it.
        """
        try:
            return self.compute_formula(context)
        except (ValueError, TypeError, ArithmeticError):
            return self.initial_value

    def __repr__(self) -> str:
        return f"EntityStatDefinition(#{self.id} {self.stat_key} {self.stat_type.value})"


@dataclass
class EntityStat:
    stat: EntityStatDefinition
    value: Any
    modified_at: datetime | None = None
