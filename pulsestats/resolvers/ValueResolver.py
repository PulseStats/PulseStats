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

A value can also be a loop, `{"for": "player in server.online_players", "do": <value>}`: the `do` value is worked
out once per item with `player` bound to it, and the loop gives the sum of what the turns gave (see LoopContext).
"""
from __future__ import annotations

import logging
import keyword
import re
from dataclasses import dataclass, field
from collections.abc import Mapping
from typing import Any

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
# The prefixes whose strings a notification passes on as they are, color tags included: what the operator or the pack
# wrote. Not `event.`: a payload carries what players type (player_connect's name, player_changename's oldname /
# newname, a chat line), and "{event.newname} ..." let a name such as "{red}[ADMIN]" color the line, so its strings
# have their braces neutralised like a role's name (EventManager._format_template_token).
TRUSTED_PREFIXES = ("config.", "server.", "variables.")


class MessageKey(str):
    """
    A notification that names its message instead of carrying it: {"key": "notify.skill.player_death.attacker"}.
    The text is that config key's value - a template, or if / elif / else branches of templates - read when the
    message is sent, so a server changes it on its Notifications page without touching the rule (resolve_message).
    """

    @property
    def key(self) -> str:
        return str(self)


def resolve_message(template: str, context: Mapping[str, Any]) -> str | None:
    """
    The template to render for a notification: itself, or for a MessageKey the text its config key holds in the
    rule's context (`config`), the branch whose condition is true when it is branches. None sends nothing: no
    such key on this server, no branch that applies, or an empty text. A condition that fails raises
    EvaluationError, like a notification's `enabled` does.
    """
    if not isinstance(template, MessageKey):
        return template
    node: Any = context.get("config")
    for part in template.key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    if isinstance(node, str):
        return node or None
    from pulsestats.resolvers.Evaluator import config_branches
    branches = config_branches(node)
    if branches is None:
        return None
    for condition, text in branches:
        if condition is None or (condition if isinstance(condition, bool)
                                 else Evaluator.evaluate_condition(condition, context)):
            return text if isinstance(text, str) and text else None
    return None

# ---- loops ---------------------------------------------------------------------------------------------------
# A loop runs its body once per item, and an event rule runs for every event: the bounds are what keep a pack from
# turning one round_end into a million evaluations. A server holds at most 65 players in CS:S (101 in the games
# SourceMod allows the most for), so 128 items covers "every online player" with room to spare, and two levels
# (players x players, 128 x 128 = 16,384 turns at worst) is the deepest a rule has a reason to go.
MAX_LOOP_ITEMS = 128
MAX_LOOP_DEPTH = 2
# `for <name> in <expression>`: the name is an identifier, the rest is an ordinary expression
_LOOP_HEADER = re.compile(r"\s*([A-Za-z_]\w*)\s+in\s+(.+?)\s*", re.DOTALL)
# What a rule's context already has under these names (EventManager._apply_rules, the formulas, the constants and
# the functions): a loop variable called one of them would hide it for the whole body, so it is refused when the
# stat is registered. A role of the event is refused too, where the event is known (StatManager / EventManager).
RESERVED_LOOP_NAMES = frozenset({
    "event", "server", "config", "now", "stats", "infos", "this", "variables",
    *Evaluator.NAMESPACE_FUNCTIONS, *Evaluator.NAME_CONSTANTS, *Evaluator.FUNCTIONS,
})


def is_color_token(token: str) -> bool:
    """A token MultiColors replaces: one of its color names, or a #RRGGBB / #RRGGBBAA color."""
    return token.lower() in COLOR_TAGS or _HEX_COLOR.fullmatch(token) is not None


@dataclass
class ConditionContext:
    expression: Any            # the `if` / `elif` expression; None for `else`
    then_expression: Any       # literal number/bool OR an expression string OR a nested list[ConditionContext]
    kind: str = "if"           # "if" | "elif" | "else"


@dataclass
class LoopContext:
    """
    `{"for": "player in server.online_players", "do": <value>}`: `do` is worked out once per item of the list,
    with `player` bound to that item, and the loop gives the SUM of what the turns gave.

    A sum because a loop is a value like any other here - an operand, a `then`, a variable - and the values of
    several turns have to become one. Adding them up is the answer that means something for every use: the
    number of players who matched (`"then": 1`), the total of their stats, or how many of them a side effect
    (`entity_manager.set_entity_stat(...)`, true when it changed something) reached. A turn where no branch of
    `do` applied gives nothing, and a loop where no turn gave anything gives no value at all, which leaves the
    stat alone like an `if` with no branch that applies.
    """
    variable: str              # the name the body reads each item under
    iterable: str              # the expression that gives the list
    body: Any                  # any operand: a number, an expression, an if/elif/else list or another loop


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
    # whether an expression of this rule reads `server.online_players`, so the rule's context has to hold the
    # players as they were BEFORE the event (see EventManager._apply_rules)
    reads_online_players: bool = False

    def operands(self) -> list[Any]:
        return [*self.variables.values(), *(operation.rules if operation.rules is not None else operation.value
                                            for operation in self.operations)]

    def loop_variables(self) -> set[str]:
        """The names this rule's loops bind, which must not hide a role of the event."""
        return {loop.variable for operand in self.operands() for loop in operand_loops(operand)}


def operand_loops(operand: Any) -> list[LoopContext]:
    """Every loop of a parsed operand, nested ones included."""
    if isinstance(operand, LoopContext):
        return [operand, *operand_loops(operand.body)]
    if isinstance(operand, list):
        return [loop for condition in operand for loop in operand_loops(condition.then_expression)]
    return []


def operand_expressions(operand: Any) -> list[str]:
    """Every expression string of a parsed operand: conditions, values and the lists loops go through."""
    if isinstance(operand, str):
        return [operand]
    if isinstance(operand, LoopContext):
        return [operand.iterable, *operand_expressions(operand.body)]
    if isinstance(operand, list):
        out: list[str] = []
        for condition in operand:
            if isinstance(condition.expression, str):
                out.append(condition.expression)
            out += operand_expressions(condition.then_expression)
        return out
    return []


def _loop_depth(operand: Any) -> int:
    if isinstance(operand, LoopContext):
        return 1 + _loop_depth(operand.body)
    if isinstance(operand, list):
        return max((_loop_depth(condition.then_expression) for condition in operand), default=0)
    return 0


class ValueResolver:
    def __init__(self, value: Mapping[str, Any]) -> None:
        self.logger = logging.getLogger(self.__class__.__name__)
        self.resolved: bool = False
        self.value: Mapping[str, Any] = value
        self.event_rules: dict[str, list[EventValueRule]] = {}
        # `value_config.notification`: the stat's own, sent whatever event changed it (EventManager.
        # _queue_stat_notifications). Its recipients are `this` and `broadcast` only: no event's roles are known.
        self.notification: dict[str, str] = {}
        self.notification_enabled: Any = 1
        self.recipient_enabled: dict[str, Any] = {}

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
        self.notification, self.notification_enabled, self.recipient_enabled = self.parse_stat_notification(
            self.value.get("notification"))
        self.resolved = True

    @classmethod
    def parse_stat_notification(cls, notification: Any) -> tuple[dict[str, str], Any, dict[str, Any]]:
        """
        A stat's own `notification`, beside its `events`: the same object a rule has, sent after ANY event that
        changed the stat. A milestone is the reason for it - "Alice just reached 1,000 kills" is about the value,
        whichever rule moved it:

            "notification": {"enabled": "milestone(variables.this_kills_old, variables.this_kills_new, 100)",
                             "broadcast": "{this.current_name} reached {variables.this_kills_new} kills"}

        Its recipients are `this` (the player whose stat it is) and `broadcast`: the roles are those of an
        event, and this one is not tied to one.
        """
        if notification is None:
            return {}, 1, {}
        parsed, enabled, recipient_enabled = cls.parse_notification(notification, "any event")
        for recipient in parsed:
            if recipient not in ("this", "broadcast"):
                raise ValueError(f"The stat's own 'notification' is sent whatever event changed it, so its recipients "
                                 f"are 'this' and 'broadcast', not '{recipient}'")
        return parsed, enabled, recipient_enabled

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

        parsed_notifications, notification_enabled, recipient_enabled = self.parse_notification(
            spec.get("notification", {}), event_name, role)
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
        rule.reads_online_players = any(
            "online_players" in expression for operand in rule.operands() for expression in operand_expressions(operand)
        )
        return rule

    @classmethod
    def parse_notification(cls, notification: Any, event_name: str,
                           role: str | None = None) -> tuple[dict[str, str], Any, dict[str, Any]]:
        """
        A `notification` object: {recipient: template | {"message", "enabled"}, "enabled": condition}. Returns the
        templates, the condition of the whole object and each recipient's own. Shared by the stat rules and the
        event listeners (#497).
        """
        notification_enabled: Any = 1
        parsed_notifications: dict[str, str] = {}
        recipient_enabled: dict[str, Any] = {}
        if not isinstance(notification, Mapping) or len(notification) > 18:
            raise ValueError(f"'notification' of event '{event_name}' must map recipients to templates")
        for recipient, config in notification.items():
            if recipient == "enabled":
                notification_enabled = cls._check_notification_enabled(config, event_name)
                continue
            if role == "this" and recipient == "broadcast":
                raise ValueError(f"Event '{event_name}': a 'role': 'this' rule runs once per player, use the 'this' recipient instead of 'broadcast'")
            if recipient != "broadcast" and not is_identifier(recipient):
                raise ValueError(f"Invalid notification recipient '{recipient}' in event '{event_name}'")
            enabled: Any = 1
            if isinstance(config, str):
                message = config
            elif (isinstance(config, Mapping) and "key" in config and set(config).issubset({"key", "enabled"})
                  and isinstance(config.get("key"), str)):
                # a message of the Notifications page: the config key holding its text (or texts by condition)
                if not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", config["key"]):
                    raise ValueError(f"'notification' for '{recipient}' in event '{event_name}': "
                                     f"'{config['key']}' is not a config key")
                message = MessageKey(config["key"])
                if "enabled" in config:
                    enabled = cls._check_notification_enabled(config["enabled"], event_name)
            elif isinstance(config, Mapping) and set(config).issubset({"message", "enabled"}) and isinstance(config.get("message"), str):
                message = config["message"]
                if "enabled" in config:
                    enabled = cls._check_notification_enabled(config["enabled"], event_name)
            else:
                raise ValueError(f"'notification' for '{recipient}' in event '{event_name}' needs a message string")
            if len(message) > 1024:
                raise ValueError(f"'notification' for '{recipient}' in event '{event_name}' exceeds 1024 characters")
            parsed_notifications[recipient] = message
            recipient_enabled[recipient] = enabled
        return parsed_notifications, notification_enabled, recipient_enabled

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
        if isinstance(value, (list, Mapping)):
            return self.resolve_this_value(value)
        raise ValueError(f"{where}: unsupported value type {type(value).__name__}")

    def resolve_this_value(self, value: Any) -> Any:
        if isinstance(value, (bool, int, float, str)):
            return self._check_operand(value, "value")

        if isinstance(value, Mapping):
            if "for" in value:
                return self._parse_loop(value)
            raise ValueError(
                "An object here must be a loop, {\"for\": \"<name> in <list>\", \"do\": <value>}; "
                "conditions are a list: [{\"if\": ..., \"then\": ...}]"
            )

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

    def _parse_loop(self, value: Mapping[str, Any]) -> LoopContext:
        if set(value) != {"for", "do"}:
            raise ValueError(
                f"A loop is exactly {{\"for\": \"<name> in <list>\", \"do\": <value>}}, not {sorted(value)}"
            )
        header = value["for"]
        match = _LOOP_HEADER.fullmatch(header) if isinstance(header, str) else None
        if match is None:
            raise ValueError(f"'for' must read '<name> in <list expression>', not {header!r}")
        name, iterable = match.groups()
        self._check_variable_name(name, f"'for {name}'")
        if name in RESERVED_LOOP_NAMES:
            raise ValueError(f"'for {name}': '{name}' is already a name of the rule's context, call the loop "
                             f"variable something else")
        try:
            Evaluator.check_syntax(iterable)
        except EvaluationError as e:
            raise ValueError(f"'for {name} in ...': {e}") from None
        body = self._check_operand(value["do"], f"'do' of 'for {name}'")
        if any(inner.variable == name for inner in operand_loops(body)):
            raise ValueError(f"'for {name}': a loop inside it is called '{name}' as well, which would hide this one")
        if 1 + _loop_depth(body) > MAX_LOOP_DEPTH:
            raise ValueError(f"'for {name}': loops nest at most {MAX_LOOP_DEPTH} deep")
        return LoopContext(variable=name, iterable=iterable, body=body)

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
        if isinstance(value, LoopContext):
            return self._evaluate_loop(value, context)
        return True, Evaluator.evaluate(value, context)

    def _evaluate_loop(self, loop: LoopContext, context: Mapping[str, Any]) -> tuple[bool, Any]:
        """See LoopContext: the sum of what the turns gave, or (False, None) when none gave anything."""
        if loop.variable in context:
            # a role of the event the registration could not check (the event came later), or a name a
            # caller put in the context: hiding it for the body would make it read something else silently
            raise EvaluationError(f"'for {loop.variable}': '{loop.variable}' is already in this rule's context "
                                  f"(a role of the event?), call the loop variable something else")
        items = Evaluator.evaluate(loop.iterable, context)
        if not isinstance(items, (list, tuple)):
            raise EvaluationError(f"'for {loop.variable} in {loop.iterable}' needs a list, "
                                  f"not a {type(items).__name__}")
        if len(items) > MAX_LOOP_ITEMS:
            raise EvaluationError(f"'for {loop.variable} in {loop.iterable}' has {len(items)} items, "
                                  f"a loop goes through at most {MAX_LOOP_ITEMS}")
        matched_any, total = False, 0
        for item in items:
            # a new dict per turn: the variable exists only inside the body, and the `variables` scope is still
            # the rule's own (the same object), so nothing the loop binds outlives it
            matched, value = self._value(loop.body, {**context, loop.variable: item})
            if not matched:
                continue
            if not isinstance(value, (int, float)):      # bool is an int: a side effect that worked counts 1
                raise EvaluationError(f"'for {loop.variable}' adds up what each turn gives, and one gave "
                                      f"{value!r}: give a number (`... or 0` for a value that can be null)")
            total += value
            matched_any = True
        return (True, total) if matched_any else (False, None)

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
            matched, value = self._value(expression, context)
            if not matched:
                continue
            variables[name] = value

        for op in rule.operations:
            if op.rules is None:
                matched, value = self._value(op.value, context)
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
