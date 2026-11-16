"""
resolvers/ValueResolver.py

Turns the `value_config` of a stat into something that can be evaluated quickly.

"events": {
    "player_death": {
        "increment": [
            {"if": "attacker.stats.kills < 10", "then": 1},
            {"elif": "attacker.stats.kills < 20", "then": 2},
            {"else": 3}
        ]
    }
}
"""
from __future__ import annotations

import logging
import keyword
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from pulsestats.Constants import Operation
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.utils.common import is_identifier

# A notification template: "{green}You have {attacker.stats.skill} points". A token is a color tag or an expression.
TEMPLATE_TOKEN = re.compile(r"\{([^{}]+)\}")
# The tags MultiColors replaces in a notification. Public: the web API serves them to the panel's editor.
COLOR_TAGS = {
    "default", "team", "teamcolor", "green", "lightgreen", "olive", "blue", "red", "yellow", "darkred", "purple",
    "grey", "gray", "grey2", "lime", "lightred", "lightred2", "lightblue", "lightgrey", "darkblue", "darkgrey", "darkgray",
    "bluegrey", "orange", "orchid",
}
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
TRUSTED_PREFIXES = ("config.", "server.", "event.", "variables.") # The prefixes where it is trusted to evaluate color strings from them.


def is_color_token(token: str) -> bool:
    """A token MultiColors replaces: one of its color names, or a #RRGGBB / #RRGGBBAA color."""
    return token.lower() in COLOR_TAGS or _HEX_COLOR.fullmatch(token) is not None


@dataclass
class ConditionContext:
    expression: Any            # the `if` / `elif` expression; None for `else`
    then_expression: Any       # literal number/bool OR an expression string OR a nested list[ConditionContext]
    kind: str = "if"           # "if" | "elif" | "else"


@dataclass
class OperationContext:
    operation: Operation
    rules: list[ConditionContext] | None = None   # set when the operation is an if/elif/else list
    value: Any = None                             # set when the operation is a plain value/expression
    variable: str | None = None                   # stores the evaluated operand in the event's variables scope


@dataclass
class EventValueRule:
    """Everything one stat does for one event."""
    event_name: str
    role: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)
    operations: list[OperationContext] = field(default_factory=list)
    notification: dict[str, str] = field(default_factory=dict)
    notification_enabled: Any = 1
    recipient_enabled: dict[str, Any] = field(default_factory=dict)


class ValueResolver:
    def __init__(self, value: Mapping[str, Any]) -> None:
        self.logger = logging.getLogger(self.__class__.__name__)
        self.resolved: bool = False
        self.value: Mapping[str, Any] = value
        self.event_rules: dict[str, list[EventValueRule]] = {}

    # ----------------------------------------------------------------------------------
    # Parsing / validation (runs once, when the stat is registered)
    # ----------------------------------------------------------------------------------
    def resolve(self) -> None:
        events = self.value.get("events") or {}
        if not isinstance(events, Mapping):
            raise ValueError("'events' must be an object: {event_name: {operation: ...}}")

        self.event_rules = {}
        for event_name, spec in events.items():
            blocks = spec if isinstance(spec, list) else [spec]
            if not blocks:
                raise ValueError(f"Event '{event_name}' has an empty list of rules")
            rules = [self._parse_event(str(event_name), block) for block in blocks]
            variables: set[str] = set()
            for rule in rules:
                names = [*rule.variables, *(operation.variable for operation in rule.operations if operation.variable)]
                for name in names:
                    if name in variables:
                        raise ValueError(f"Duplicate variable '{name}' in event '{event_name}'")
                    variables.add(name)
            self.event_rules[str(event_name)] = rules
        self.resolved = True

    def _parse_event(self, event_name: str, spec: Any) -> EventValueRule:
        if not isinstance(spec, Mapping):
            raise ValueError(f"Event '{event_name}' must be an object with operations")

        role = spec.get("role")
        if role is not None and (not isinstance(role, str) or not role):
            raise ValueError(f"'role' of event '{event_name}' must be a non-empty string")

        raw_variables = spec.get("variables", {})
        if not isinstance(raw_variables, Mapping):
            raise ValueError(f"'variables' of event '{event_name}' must be an object")
        variables = {}
        for name, value in raw_variables.items():
            self._check_variable_name(name, f"variable in event '{event_name}'")
            variables[name] = self._check_operand(value, f"variable '{name}'")

        notification = spec.get("notification", {})
        notification_enabled: Any = 1
        parsed_notifications: dict[str, str] = {}
        recipient_enabled: dict[str, Any] = {}
        if not isinstance(notification, Mapping) or len(notification) > 18:
            raise ValueError(f"'notification' of event '{event_name}' must map recipients to templates")
        for recipient, config in notification.items():
            if recipient == "enabled":
                notification_enabled = self._check_notification_enabled(config, event_name)
                continue
            if role == "this" and recipient == "broadcast":
                raise ValueError(f"Event '{event_name}': a 'role': 'this' rule runs once per player, use the 'this' recipient instead of 'broadcast'")
            if recipient != "broadcast" and not is_identifier(recipient):
                raise ValueError(f"Invalid notification recipient '{recipient}' in event '{event_name}'")
            enabled: Any = 1
            if isinstance(config, str):
                message = config
            elif isinstance(config, Mapping) and set(config).issubset({"message", "enabled"}) and isinstance(config.get("message"), str):
                message = config["message"]
                if "enabled" in config:
                    enabled = self._check_notification_enabled(config["enabled"], event_name)
            else:
                raise ValueError(f"'notification' for '{recipient}' in event '{event_name}' needs a message string")
            if len(message) > 1024:
                raise ValueError(f"'notification' for '{recipient}' in event '{event_name}' exceeds 1024 characters")
            parsed_notifications[recipient] = message
            recipient_enabled[recipient] = enabled
        rule = EventValueRule(
            event_name=event_name,
            role=role,
            variables=variables,
            notification=parsed_notifications,
            notification_enabled=notification_enabled,
            recipient_enabled=recipient_enabled,
        )
        for key, raw in spec.items():
            if key in ("role", "variables", "notification"):
                continue
            try:
                operation = Operation(key)
            except ValueError:
                allowed = ", ".join(o.value for o in Operation)
                raise ValueError(
                    f"Unknown operation '{key}' in event '{event_name}' (allowed: {allowed}, role)"
                ) from None

            variable = None
            if isinstance(raw, Mapping) and ("variable" in raw or "value" in raw):
                if set(raw) != {"variable", "value"}:
                    raise ValueError(f"'{key}' variable wrapper must contain exactly 'variable' and 'value'")
                variable = raw["variable"]
                self._check_variable_name(variable, f"'{key}' variable")
                raw = raw["value"]

            resolved = self.resolve_this_value(raw)
            if isinstance(resolved, list):
                rule.operations.append(OperationContext(operation, rules=resolved, variable=variable))
            else:
                rule.operations.append(OperationContext(operation, value=resolved, variable=variable))

        if not rule.operations:
            raise ValueError(f"Event '{event_name}' has no operation (increment/decrement/absolute)")
        return rule

    @staticmethod
    def _check_notification_enabled(value: Any, event_name: str) -> Any:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str) and value.strip():
            try:
                Evaluator.check_syntax(value)
            except EvaluationError as e:
                raise ValueError(f"'notification.enabled' of event '{event_name}': {e}") from None
            return value
        raise ValueError(f"'notification.enabled' of event '{event_name}' must be a boolean, number or expression")

    @staticmethod
    def _check_variable_name(name: Any, where: str) -> None:
        if (
            not isinstance(name, str)
            or not name.isidentifier()
            or name.startswith("_")
            or keyword.iskeyword(name)
        ):
            raise ValueError(f"{where}: name must be a non-keyword identifier not starting with '_'")

    def _check_operand(self, value: Any, where: str) -> Any:
        """A `then`/`else`/plain value must be a number, a bool, an expression string, or a nested list."""
        if value is None:
            raise ValueError(f"{where}: value cannot be null")
        if isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            if not value.strip():
                raise ValueError(f"{where}: expression cannot be empty")
            try:
                Evaluator.check_syntax(value)
            except EvaluationError as e:
                raise ValueError(f"{where}: {e}") from None
            return value
        if isinstance(value, list):
            return self.resolve_this_value(value)
        raise ValueError(f"{where}: unsupported value type {type(value).__name__}")

    def resolve_this_value(self, value: Any) -> Any:
        if isinstance(value, (bool, int, float, str)):
            return self._check_operand(value, "value")

        if isinstance(value, Mapping):
            raise ValueError("Only list type is supported for if conditions.")

        if not isinstance(value, list):
            raise ValueError(f"Unsupported value type {type(value).__name__}")
        if not value:
            raise ValueError("Condition list cannot be empty")

        conditions: list[ConditionContext] = []
        seen_else = False

        for index, item in enumerate(value):
            where = f"condition #{index + 1}"
            if not isinstance(item, Mapping):
                raise ValueError(f"{where}: must be an object like {{\"if\": ..., \"then\": ...}}")
            if seen_else:
                raise ValueError(f"{where}: nothing may follow `else`")

            keys = [k for k in ("if", "elif", "elseif", "else") if k in item]
            if len(keys) != 1:
                raise ValueError(f"{where}: needs exactly one of if / elif / elseif / else")
            key = keys[0]

            # ---- else -----------------------------------------------------------------
            if key == "else":
                if not conditions:
                    raise ValueError("Found `else` with no matching `if` statement")
                conditions.append(
                    ConditionContext(None, self._check_operand(item["else"], where + " (else)"), "else")
                )
                seen_else = True
                continue

            # ---- if / elif / elseif ---------------------------------------------------
            if "then" not in item:
                raise ValueError(f"{where}: no 'then' key found in the {key} branch")

            if key == "if" and conditions:
                raise ValueError(f"{where}: only one `if` per list, use `elif` for the others")
            if key != "if" and not conditions:
                raise ValueError(f"Found `{key}` with no matching `if` statement")

            expression = item[key]
            if isinstance(expression, bool):
                pass  # {"if": true, "then": 1} is allowed
            elif isinstance(expression, str) and expression.strip():
                try:
                    Evaluator.check_syntax(expression)
                except EvaluationError as e:
                    raise ValueError(f"{where}: {e}") from None
            else:
                raise ValueError(f"{where}: the `{key}` condition must be a non-empty string")

            conditions.append(
                ConditionContext(
                    expression=expression,
                    then_expression=self._check_operand(item["then"], where + " (then)"),
                    kind="if" if key == "if" else "elif",
                )
            )

        return conditions

    # ----------------------------------------------------------------------------------
    # Evaluation (runs for every event)
    # ----------------------------------------------------------------------------------
    def get_event_rules(self, event_name: str) -> list[EventValueRule]:
        return self.event_rules.get(event_name, [])

    def evaluate_rules(self, rules: list[ConditionContext], context: Mapping[str, Any]) -> tuple[bool, Any]:
        for rule in rules:
            if rule.kind == "else" or Evaluator.evaluate_condition(rule.expression, context):
                return self._value(rule.then_expression, context)
        return False, None

    def _value(self, value: Any, context: Mapping[str, Any]) -> tuple[bool, Any]:
        if isinstance(value, list):
            return self.evaluate_rules(value, context)
        return True, Evaluator.evaluate(value, context)

    def evaluate_operand(self, value: Any, context: Mapping[str, Any]) -> tuple[bool, Any]:
        """A value from resolve_this_value(): (True, result), or (False, None) when no if/elif branch applies."""
        return self._value(value, context)

    def evaluate_rule(self, rule: EventValueRule, context: Mapping[str, Any]) -> list[tuple[Operation, Any]]:
        if not self.resolved:
            raise RuntimeError("ValueResolver.resolve() must be called before evaluate()")

        results: list[tuple[Operation, Any]] = []
        variables = context.get("variables")
        if rule.variables and not isinstance(variables, dict):
            raise EvaluationError("Variable declarations require a mutable 'variables' context")
        for name, expression in rule.variables.items():
            if name in variables:
                raise EvaluationError(f"Duplicate variable '{name}' in event context")
            if isinstance(expression, list):
                matched, value = self.evaluate_rules(expression, context)
                if not matched:
                    continue
            else:
                value = Evaluator.evaluate(expression, context)
            variables[name] = value

        for op in rule.operations:
            if op.rules is None:
                matched, value = True, Evaluator.evaluate(op.value, context)
            else:
                matched, value = self.evaluate_rules(op.rules, context)
            if not matched:
                continue
            if op.variable is not None:
                if not isinstance(variables, dict):
                    raise EvaluationError("Variable declarations require a mutable 'variables' context")
                if op.variable in variables:
                    raise EvaluationError(f"Duplicate variable '{op.variable}' in event context")
                variables[op.variable] = value
            results.append((op.operation, value))
        return results

    def evaluate(self, context: Mapping[str, Any], event_name: str) -> list[tuple[Operation, Any]]:
        """Evaluate every rule block of `event_name` (convenience for tests / single-role stats)."""
        evaluation_context = dict(context)
        evaluation_context.setdefault("variables", {})
        results: list[tuple[Operation, Any]] = []
        for rule in self.event_rules.get(event_name, []):
            results.extend(self.evaluate_rule(rule, evaluation_context))
        return results
