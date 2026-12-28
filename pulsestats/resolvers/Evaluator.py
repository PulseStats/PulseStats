"""
resolvers/Evaluator.py

The expression language of the rules (`attacker.stats.kills < 10`, `2 if event.headshot else 1`). Expressions are
parsed with `ast` and walked by hand: only the syntax and the functions listed below exist, names and attributes
starting with "_" are refused, and size guards stop huge powers, products (of nested lists too) and round() digits,
strings and lists past MAX_SEQUENCE_LENGTH (`+`, replace(), concat(), str()...) and expressions nested too deep.
`%` is the modulo of numbers only: string formatting could build a string of any size.

A `config.*` value that is itself an expression is evaluated too, in the rule's context: see `config_formula_names()`.

A division by zero is `0`, not an error: see `_divide()`.
"""
from __future__ import annotations

import ast
import math
import operator
import re
from collections import deque
from contextvars import ContextVar
from functools import lru_cache
from collections.abc import Callable, Mapping
from typing import Any

from pulsestats.Constants import format_duration, parse_duration_value, parse_time_value


class EvaluationError(ValueError):
    """An expression is invalid, or failed on the given context (unknown name, wrong type, size guard...)."""


MAX_EXPRESSION_LENGTH = 512
MAX_POW_EXPONENT = 64
MAX_INT_BITS = 4096
MAX_SEQUENCE_LENGTH = 10_000
MAX_ROUND_DIGITS = 64
# How deep an expression may nest. Compiling and evaluating a node recurse a few Python frames per level, so
# '-' * 450 + 'x' (short enough, and valid) ran out of stack: a RecursionError, which no caller expected. The
# deepest expression of the bundled packs is 8 levels (02/12); 100 still lets a sum of 56 `config.x` terms, all
# that fits in MAX_EXPRESSION_LENGTH, through (each `+` of a chain is one level deeper).
MAX_EXPRESSION_DEPTH = 100
# a config formula may read another one (`config.a` = "config.b * 2"): this deep at most, and never itself
MAX_CONFIG_DEPTH = 8
# ...and one expression works out this many config formulas at most, all levels together. The depth alone does not
# bound the work: `config.a` = "config.b + config.b + ..." (56 reads fit in 512 characters), each of them the same
# again, 8 levels deep, is 56 ** 8 evaluations of a single read, and the event loop never got it back.
MAX_CONFIG_FORMULAS = 64
# the config keys being worked out, in the context of the formula of each: "_" so no expression can read or set it
_CONFIG_STACK = "_config_stack"
# what is left of MAX_CONFIG_FORMULAS in the evaluation running (Evaluator.evaluate sets it, a one-item list
# shared by every level); a ContextVar rather than a context key because the top-level context is the caller's
_CONFIG_BUDGET: ContextVar[list[int] | None] = ContextVar("pulsestats_config_budget", default=None)
# what a failing expression may raise besides EvaluationError, made one: `None > 5`, `0 ** -1`, `int("abc")`,
# and the stack or the memory running out on an expression the guards did not see coming
_RUNTIME_ERRORS = (
    TypeError, ZeroDivisionError, OverflowError, ValueError, KeyError, IndexError, RecursionError, MemoryError,
)


def _floor(x: Any) -> int:
    return math.floor(x)


def _ceil(x: Any) -> int:
    return math.ceil(x)


def _round(number: Any, ndigits: Any = None) -> Any:
    # round(1, -10**9) computes 10 ** 10**9 first
    if isinstance(ndigits, int) and abs(ndigits) > MAX_ROUND_DIGITS:
        raise EvaluationError(f"round() takes at most {MAX_ROUND_DIGITS} digits")
    return round(number, ndigits)


def _replace(x: Any, target: Any, rep: Any) -> str:
    """
    replace(x, target, rep), the size of the result checked BEFORE it is built.

    An empty target is found between every character, as in Python (`replace("ab", "", "-")` is "-a-b-"), so
    each level of replace(replace(..., "", "aaaaaaaaaa"), "", "aaaaaaaaaa") multiplied the length by 11: eight
    of them, some 210 characters, asked for gigabytes and the daemon was killed. Checking the result afterwards
    would be too late: the string is already there.
    """
    if x is None:
        return ""
    text, old, new = str(x), str(target or ""), str(rep or "")
    count = text.count(old) if old else len(text) + 1
    if len(text) + count * (len(new) - len(old)) > MAX_SEQUENCE_LENGTH:
        raise EvaluationError(f"Result of replace() is too large (max {MAX_SEQUENCE_LENGTH} characters)")
    return text.replace(old, new)


def _milestone_steps(steps: Any) -> list[float] | float:
    """The lines of milestone(): a number is "every multiple of it", a list or a text lists them one by one."""
    if isinstance(steps, (int, float)) and not isinstance(steps, bool):
        return steps
    if isinstance(steps, str):
        # a config value as a server owner writes it: "100, 500, 1000" or "100 500 1000" ("" is none at all).
        # "100, 500" read through `config.` is already a tuple (a config formula); a text gets here when it is
        # typed otherwise, or holds a single number ("1000", every 1000).
        words = steps.replace(",", " ").replace(";", " ").split()
        try:
            values = [float(word) for word in words]
        except ValueError:
            raise EvaluationError(f"milestone(): {steps[:40]!r} is not a list of numbers") from None
        return values[0] if len(values) == 1 else values
    if isinstance(steps, (list, tuple)):
        if not all(isinstance(step, (int, float)) and not isinstance(step, bool) for step in steps):
            raise EvaluationError("milestone(): the steps must be numbers")
        return list(steps)
    if steps is None:
        return []
    raise EvaluationError(f"milestone(): steps must be a number or a list of numbers, not {type(steps).__name__}")


def _whole(value: float) -> Any:
    return int(value) if float(value).is_integer() else value


def _milestone(old: Any, new: Any, steps: Any) -> Any:
    """
    milestone(old, new, steps): the line a value went over, upwards, when it moved from `old` to `new`; 0 when
    it crossed none. `steps` is the list of lines (`(100, 500, 1000)`, `"100, 500, 1000"`) or a number, every
    multiple of which is one (`1000`: 1000, 2000, 3000...). Crossing several at once gives the highest.

    What a milestone announcement asks (`"enabled": "milestone(variables.this_kills_old,
    variables.this_kills_new, config.MilestoneKills)"`): the value reaching a line is the moment, once - the next
    kill starts above it, so it is not announced again. A value that goes back down and climbs over the same
    line again crosses it again; only a stat that never goes down (kills) is announced exactly once a line.
    Going down crosses nothing, and anything that is not a number (a stat never stored) is 0 rather than an error.
    """
    numbers = (int, float)
    if (not isinstance(old, numbers) or not isinstance(new, numbers) or isinstance(old, bool)
            or isinstance(new, bool) or new <= old):
        return 0
    lines = _milestone_steps(steps)
    if isinstance(lines, list):
        crossed = [line for line in lines if old < line <= new]
        return _whole(max(crossed)) if crossed else 0
    if lines <= 0:
        return 0
    reached = math.floor(new / lines) * lines
    return _whole(reached) if old < reached and reached > 0 else 0


def _has_word(text: Any, word: Any) -> bool:
    """
    has_word(text, word): whether `text` says `word`, in any letter case and as a word of its own: "MG" is in "Fun MG
    map", "mg_course" and "MG2", not in "omg". `contains` finds it anywhere, in the case it is written in.
    """
    if text is None or not isinstance(word, str) or not word:
        return False
    return re.search(rf"(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", str(text), re.IGNORECASE) is not None


def _divide(op: Any, left: Any, right: Any) -> Any:
    """
    `/`, `//` and `%` with a zero divisor, which in a stats system is a ratio nobody has played yet.

    `stats.headshots / stats.kills` is the normal shape of a derived stat, and it divides by zero for every
    player with no kill. Raising there made the stat unreadable - the formula failed, the website showed no
    value and the daemon logged it on every read - and asking each pack to write
    `stats.headshots / stats.kills if stats.kills else 0` means every ratio in every pack carries the same
    guard. So a zero divisor gives `0`: a player with no kill has no headshot ratio, and `0` is what a
    leaderboard should sort them by.

    The result keeps the type the operation would have had, so a float formula stays a float. Only numbers
    divide: `'a' / 0` is still the type error it is, rather than 0.
    """
    numbers = (int, float)
    if isinstance(left, numbers) and isinstance(right, numbers) and right == 0:
        return 0.0 if isinstance(left, float) or isinstance(right, float) else 0
    return op(left, right)


def _size(value: Any) -> int:
    """What a string or a list/tuple holds: its characters, or its items each counted with what it holds (at least 1)."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, (list, tuple)):
        return sum(max(1, _size(item)) for item in value)
    return 1


def _guard_nested(items: Any) -> Any:
    """
    `items`, a list or tuple just built, unless the lists in it hold more than MAX_SEQUENCE_LENGTH. The length of an
    expression bounds one level; a rule's variables put the list of one in the next, and `[v, v, ...]` a few times
    over takes no memory but is walked item by item by str() or a comparison.
    """
    size = 0
    for item in items:
        if isinstance(item, (list, tuple)):
            size += _size(item)
            if size > MAX_SEQUENCE_LENGTH:
                raise EvaluationError(f"A list is too large (max {MAX_SEQUENCE_LENGTH} items)")
    return items


@lru_cache(maxsize=2048)
def _parse(expression: str) -> ast.expr:
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise EvaluationError(f"Expression is longer than {MAX_EXPRESSION_LENGTH} characters")
    try:
        tree = ast.parse(expression.strip(), mode="eval").body
    except SyntaxError as e:
        raise EvaluationError(f"Syntax error in expression {expression!r}: {e.msg}") from None
    except (RecursionError, MemoryError):
        # the parser's own limits, on nesting no expression has a reason for
        raise EvaluationError(f"Expression is nested too deep: {expression[:40]!r}...") from None
    # whether a config formula can be reached from it, i.e. whether Evaluator.evaluate needs a budget for them
    tree._ps_reads_config = any(                          # type: ignore[attr-defined]
        _node_config_key(node) is not None
        for node in ast.walk(tree) if isinstance(node, (ast.Attribute, ast.Subscript))
    )
    return tree


class Evaluator:
    BIN_OPS = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        # a zero divisor is 0 rather than an error, see _divide()
        ast.Div: lambda a, b: _divide(operator.truediv, a, b),
        ast.FloorDiv: lambda a, b: _divide(operator.floordiv, a, b),
        ast.Mod: lambda a, b: _divide(operator.mod, a, b),
        ast.Pow: operator.pow,
        ast.BitAnd: operator.and_,
        ast.BitOr: operator.or_,
    }

    UNARY_OPS = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
        ast.Not: operator.not_,
    }

    COMP_OPS = {
        ast.Eq: operator.eq,
        ast.NotEq: operator.ne,
        ast.Lt: operator.lt,
        ast.LtE: operator.le,
        ast.Gt: operator.gt,
        ast.GtE: operator.ge,
        ast.In: lambda a, b: a in b,
        ast.NotIn: lambda a, b: a not in b,
        # `x is None` / `x is not None`
        ast.Is: operator.is_,
        ast.IsNot: operator.is_not,
    }

    FUNCTIONS = {
        "min": min,
        "max": max,
        "abs": abs,
        "int": int,
        "float": float,
        "str": str,
        "bool": bool,
        "len": len,
        "round": _round,
        "floor": _floor,
        "ceil": _ceil,
        "format_num": lambda x: f"{x:,}",
        # String Functions
        "to_upper": lambda x: str(x).upper() if x is not None else "",
        "to_lower": lambda x: str(x).lower() if x is not None else "",
        "startswith": lambda x, prefix: str(x).startswith(str(prefix)) if x is not None and prefix is not None else False,
        "endswith": lambda x, suffix: str(x).endswith(str(suffix)) if x is not None and suffix is not None else False,
        "contains": lambda x, sub: str(sub) in str(x) if x is not None and sub is not None else False,
        # (every string a function returns is held to MAX_SEQUENCE_LENGTH too, see _build: concat(), str()...)
        "has_word": _has_word,
        "replace": _replace,
        "concat": lambda *args: "".join(str(arg) for arg in args if arg is not None),
        # Durations and points in time (ValueType.DURATION / ValueType.TIME). `format_duration` is what a chat
        # message wants - `{format_duration(this.stats.humans_time)}` says "3h 12m" rather than 11520 - and
        # `duration` / `timestamp` read the way a human writes one: `duration('90 minutes')`, `timestamp('2 hours ago')`.
        "format_duration": format_duration,
        "duration": parse_duration_value,
        "timestamp": parse_time_value,
        # milestone(old, new, steps): the line a value went over, 0 when none - a milestone announcement's enabled
        "milestone": _milestone,
    }

    NAME_CONSTANTS = {"true": True, "false": False, "null": None}

    # ----------------------------------------------------------------------------------
    # Namespaces: the server's own managers, callable from a rule
    # ----------------------------------------------------------------------------------
    # A rule changes the stat it belongs to, and nothing else. That is the right default and it is also a wall:
    # a chain infection cannot give the player who started it anything, a player event cannot touch the map's
    # counters, and a pack that needs either had to ask for a daemon change.
    #
    # These are the way through it. `entity_manager.set_entity_stat('player', '7656...', 'skill', 'increment', 10)`
    # in a rule does what it says. Which functions exist is fixed HERE, by name, so a mistake is caught when the
    # stat is registered rather than on the event; the functions themselves are bound per server
    # (Server.namespaces) and reach an expression through its context.
    #
    # That last part is the safety: only the context of an EVENT RULE carries them. A formula is read on every
    # page, a `min` / `max` on every change and a notification template after the fact - none of those contexts
    # has the namespace in it, so none of them can call one, whatever a pack writes.
    NAMESPACE_FUNCTIONS: dict[str, frozenset[str]] = {
        "entity_manager": frozenset({
            "set_entity_stat", "set_entity_info", "get_entity_stat", "get_entity_info", "entity_exists",
            "highest_reached", "highest_earned", "entity_rank",
        }),
        "player_manager": frozenset({"is_online", "players_online", "send_notification"}),
    }

    ALLOWED_NODES: tuple[type, ...] = (
        ast.Constant, ast.Name, ast.Load, ast.Attribute, ast.Subscript,
        ast.UnaryOp, ast.UAdd, ast.USub, ast.Not,
        ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
        ast.BitAnd, ast.BitOr,
        ast.BoolOp, ast.And, ast.Or,
        ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
        ast.In, ast.NotIn, ast.Is, ast.IsNot,
        ast.IfExp, ast.Call, ast.List, ast.Tuple,
    )

    # ----------------------------------------------------------------------------------
    # Public API
    # ----------------------------------------------------------------------------------
    @staticmethod
    def namespace_call(func: ast.expr) -> tuple[str, str] | None:
        """(namespace, function) when `func` names one of NAMESPACE_FUNCTIONS, else None."""
        if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name):
            return None
        namespace = func.value.id
        if func.attr in Evaluator.NAMESPACE_FUNCTIONS.get(namespace, ()):
            return namespace, func.attr
        return None

    @staticmethod
    def callable_names() -> list[str]:
        """Everything an expression may call, as the error messages and the panel's help list it."""
        return sorted(Evaluator.FUNCTIONS) + sorted(
            f"{namespace}.{function}"
            for namespace, functions in Evaluator.NAMESPACE_FUNCTIONS.items() for function in functions
        )

    @staticmethod
    def evaluate(expression: Any, context: Mapping[str, Any] | None = None) -> Any:
        """
        Evaluate `expression` against `context` (a nested dict, see ContextResolver).
        """
        if isinstance(expression, (bool, int, float)):
            return expression
        if not isinstance(expression, str):
            raise EvaluationError(f"Unsupported expression type: {type(expression).__name__}")

        tree = _parse(expression)
        # only an expression that reads `config` can reach a config formula: the others skip the ContextVar
        budget = _CONFIG_BUDGET.set([MAX_CONFIG_FORMULAS]) if tree._ps_reads_config else None  # type: ignore[attr-defined]
        try:
            return Evaluator._eval_node(tree, context or {})
        except EvaluationError:
            raise
        except _RUNTIME_ERRORS as e:
            # one consistent error type, which every caller handles as "this rule / this value failed": a
            # RecursionError or a MemoryError used to go past them and abort the whole push batch
            raise EvaluationError(f"Error evaluating {expression!r}: {str(e) or type(e).__name__}") from e
        finally:
            if budget is not None:
                _CONFIG_BUDGET.reset(budget)

    @staticmethod
    def evaluate_condition(expression: Any, context: Mapping[str, Any] | None = None) -> bool:
        return bool(Evaluator.evaluate(expression, context))

    @staticmethod
    def check_syntax(expression: Any) -> None:
        """
        Validate an expression WITHOUT evaluating it. ValueResolver calls this when a
        stat is registered, so a typo is reported to the plugin at registration time
        instead of silently failing on every event.
        """
        if isinstance(expression, (bool, int, float)):
            return
        if not isinstance(expression, str):
            raise EvaluationError(f"Unsupported expression type: {type(expression).__name__}")

        tree = _parse(expression)
        # ast.walk's order (breadth first), with the depth of each node
        todo: deque[tuple[ast.AST, int]] = deque([(tree, 1)])
        while todo:
            node, depth = todo.popleft()
            if depth > MAX_EXPRESSION_DEPTH:
                raise EvaluationError(f"Expression is nested more than {MAX_EXPRESSION_DEPTH} deep: {expression[:40]!r}...")
            todo.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
            if not isinstance(node, Evaluator.ALLOWED_NODES):
                raise EvaluationError(
                    f"Unsupported syntax '{type(node).__name__}' in expression {expression!r}"
                )
            if isinstance(node, ast.Name) and node.id.startswith("_"):
                raise EvaluationError(f"Names starting with '_' are not allowed: {node.id}")
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                raise EvaluationError(f"Attributes starting with '_' are not allowed: {node.attr}")
            if isinstance(node, ast.Call):
                named = isinstance(node.func, ast.Name) and node.func.id in Evaluator.FUNCTIONS
                if node.keywords or not (named or Evaluator.namespace_call(node.func) is not None):
                    raise EvaluationError(f"Only these functions can be called: {Evaluator.callable_names()}")
            if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, str, bool, type(None))):
                raise EvaluationError(f"Unsupported literal in expression {expression!r}")

    # ----------------------------------------------------------------------------------
    # Internals
    # ----------------------------------------------------------------------------------
    @staticmethod
    def _eval_node(node: ast.expr, context: Mapping[str, Any]) -> Any:
        """
        The value of one parsed node: its compiled form (_compiled), called with `context`.

        A node is compiled once into nested closures and the closure is kept on it, so an expression is no longer
        walked node by node, type check by type check, on every evaluation. The checks and the errors are the
        ones the walk made, in the same order: they are raised when the node is evaluated, not when it is
        compiled, so an unsupported branch that is never reached still costs nothing (the GunGame report, 28/11).
        """
        compiled = node.__dict__.get("_ps_fn")
        if compiled is None:
            compiled = _compile(node)
        return compiled(context)

    @staticmethod
    def _config_value(node: ast.Attribute | ast.Subscript, value: str, context: Mapping[str, Any]) -> Any:
        """
        A string read under `config`: the value of the expression it is when it is one (#294), else the string.

        `"increment": "config.boss_points"` with `"boss_points": "10 if server.current_map.infos.level > 1 else 5"`
        in the server config gives 10 or 5, worked out in the rule's own context, so a per-server value can depend
        on the map, the event or the players like the rule itself can. A config formula may read another one.
        """
        key = _node_config_key(node)
        if key is None:
            return value
        names = config_formula_names(value)
        if names is None or not all(name in context or name in Evaluator.NAME_CONSTANTS for name in names):
            return value
        inner = Evaluator._enter_config(key, context)
        try:
            return Evaluator._eval_node(_parse(value), inner)
        except EvaluationError as e:
            if context.get(_CONFIG_STACK):
                raise
            raise EvaluationError(f"config.{key} ({value!r}): {e}") from None
        except _RUNTIME_ERRORS as e:
            raise EvaluationError(f"config.{key} ({value!r}): {str(e) or type(e).__name__}") from e

    @staticmethod
    def _config_branches(node: ast.Attribute | ast.Subscript, value: list, context: Mapping[str, Any]) -> Any:
        """
        A list read under `config` that is if / elif / else branches, written like a rule's (#294):

            [{"if": "attacker.target_name == victim.target_name", "then": 0},
             {"elif": "config.SkillRatioCap <= 0", "then": "min(..., config.SkillMaxChange)"},
             {"else": "int(...)"}]

        The `then` of the first branch whose condition is true (or the `else`) is the value: a number as it is, an
        expression worked out in the rule's context. Any other list is a list.
        """
        key = _node_config_key(node)
        branches = config_branches(value)
        if key is None or branches is None:
            return value
        inner = Evaluator._enter_config(key, context)
        at = "else"
        try:
            for condition, then in branches:
                at = "else" if condition is None else condition
                if condition is None or (condition if isinstance(condition, bool) else
                                         Evaluator._eval_node(_parse(condition), inner)):
                    if isinstance(then, str) and config_formula_names(then) is not None:
                        return Evaluator._eval_node(_parse(then), inner)
                    return then
        except EvaluationError as e:
            if context.get(_CONFIG_STACK):
                raise
            raise EvaluationError(f"config.{key} (the branch {at!r}): {e}") from None
        except _RUNTIME_ERRORS as e:
            raise EvaluationError(f"config.{key} (the branch {at!r}): {str(e) or type(e).__name__}") from e
        raise EvaluationError(f"config.{key}: no branch applies and there is no else")

    @staticmethod
    def _enter_config(key: str, context: Mapping[str, Any]) -> Mapping[str, Any]:
        """The context a config formula is worked out in, once the loop, depth and budget guards let it through."""
        stack: tuple[str, ...] = context.get(_CONFIG_STACK, ())
        if key in stack:
            raise EvaluationError(f"config.{key} reads itself: {' -> '.join(f'config.{k}' for k in (*stack, key))}")
        if len(stack) >= MAX_CONFIG_DEPTH:
            raise EvaluationError(f"config.{key}: config formulas read each other at most {MAX_CONFIG_DEPTH} deep")
        budget = _CONFIG_BUDGET.get()
        if budget is not None:
            if budget[0] <= 0:
                raise EvaluationError(f"config.{key}: one expression works out at most {MAX_CONFIG_FORMULAS} config formulas")
            budget[0] -= 1
        return {**context, _CONFIG_STACK: (*stack, key)}

    @staticmethod
    def _guard_binop(op_type: type, left: Any, right: Any) -> None:
        """Resource guards (see the limits at the top of this file)."""
        if op_type is ast.Pow:
            if isinstance(right, (int, float)) and not isinstance(right, bool) and abs(right) > MAX_POW_EXPONENT:
                raise EvaluationError(f"Exponent is too large (max {MAX_POW_EXPONENT})")
            if (
                isinstance(left, int) and isinstance(right, int)
                and right > 0 and left.bit_length() * right > MAX_INT_BITS
            ):
                raise EvaluationError("Result of ** is too large")
        if op_type is ast.Mult:
            # a rule's variables chain products of products, which the length of one expression does not bound
            if type(left) is int and type(right) is int:
                if left.bit_length() + right.bit_length() > MAX_INT_BITS:
                    raise EvaluationError("Result of * is too large")
                return
            # "ab" * 10**9 would allocate gigabytes; [[0] * 10000] * 10000 passes a len() check (1 * 10000) but its str() is 300 MB
            for seq, num in ((left, right), (right, left)):
                if (
                    isinstance(seq, (str, list, tuple))
                    and isinstance(num, int)
                    and _size(seq) * max(num, 0) > MAX_SEQUENCE_LENGTH
                ):
                    raise EvaluationError("Result of * is too large")
        if (
            op_type is ast.Add
            and isinstance(left, (str, list, tuple)) and isinstance(right, (str, list, tuple))
            and _size(left) + _size(right) > MAX_SEQUENCE_LENGTH
        ):
            # the same bound as `*`: text is built with + and concat(), and neither may outgrow it
            raise EvaluationError("Result of + is too large")
        if op_type is ast.Mod and isinstance(left, str):
            # '%0*d' % (10**9, 1) is a 1 GB string; text is built with + and str()
            raise EvaluationError("% is the modulo of numbers, string formatting is not supported")


_NOT_CONFIG = ""          # what a node that is no `config` read remembers: no config key is the empty string


def _node_config_key(node: ast.expr) -> str | None:
    """
    _config_key, worked out once per node and kept on it.

    Every string read through `.x` or `[...]` comes here - `event.weapon`, `attacker.infos.team` - not only the
    config, and walking the chain back to its root on each of them was ~2 % of the daemon's own time after #294
    (the GunGame report, 28/11). A parsed expression's nodes live as long as `_parse`'s cache keeps them and
    never change, so the answer for a node is the same on every evaluation.
    """
    cached = getattr(node, "_ps_config_key", None)
    if cached is None:
        cached = _config_key(node) or _NOT_CONFIG
        node._ps_config_key = cached            # type: ignore[union-attr]
    return cached or None


def _config_key(node: ast.expr) -> str | None:
    """"a.b" for `config.a.b` / `config["a"].b`, None for anything that is not read straight out of `config`."""
    parts: list[str] = []
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node, ast.Attribute):
            parts.append(node.attr)
        elif isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            parts.append(node.slice.value)
        else:
            return None
        node = node.value
    if isinstance(node, ast.Name) and node.id == "config" and parts:
        return ".".join(reversed(parts))
    return None


@lru_cache(maxsize=1024)
def config_formula_names(text: str) -> frozenset[str] | None:
    """
    The names a config string reads when it is an expression, None when it is text.

    A config value has no type that says "formula", and most strings in a config are text: `ChatTag` is
    `"{green}[PulseStats]{default}"`, `MainPlayerStat` is `"skill"`. So a string is a formula when it is valid
    expression syntax and more than a lone name or literal (`"skill"` stays the word skill). Evaluator then also
    wants every name it reads to be in the context it is read from (`server`, `event`, `this`...), so
    `"Top-Killer"` is a title and not `Top - Killer`.
    """
    try:
        Evaluator.check_syntax(text)
        tree = _parse(text)
    except EvaluationError:
        return None
    if isinstance(tree, (ast.Name, ast.Constant)):
        return None
    called = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    return frozenset(node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and id(node) not in called)


BRANCH_KEYS = ("if", "elif", "elseif", "else")
# what a branch may say besides its condition and value: a name for the Formulas page's Normal mode
_BRANCH_EXTRA = {"then", "label"}


def config_branches(value: Any) -> list[tuple[str | bool | None, Any]] | None:
    """
    A config value that is if / elif / else branches as (condition, value) pairs, the else's condition None; None
    when it is not branches at all (any other list, or anything else). See check_config_branches() for what makes
    them right.
    """
    if not isinstance(value, list) or not value:
        return None
    pairs: list[tuple[str | bool | None, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            return None
        keys = [key for key in BRANCH_KEYS if key in item]
        if len(keys) != 1:
            return None
        if keys[0] == "else":
            pairs.append((None, item["else"]))
        else:
            pairs.append((item[keys[0]], item.get("then")))
    return pairs


def check_config_branches(value: list, text: bool = False) -> None:
    """
    Raise ValueError saying what is wrong with if / elif / else branches: the shape a rule's `increment` has.
    `text`: the branches of a notification, whose values are chat messages (templates), not expressions.
    """
    if not isinstance(value, list) or not value:
        raise ValueError("branches are a list: an if, any elif, and an else")
    for index, item in enumerate(value):
        where = f"branch {index + 1}"
        if not isinstance(item, dict):
            raise ValueError(f"{where}: an object such as {{\"if\": \"event.headshot\", \"then\": 2}}")
        keys = [key for key in BRANCH_KEYS if key in item]
        if len(keys) != 1:
            raise ValueError(f"{where}: needs exactly one of if / elif / else")
        kind = keys[0]
        unknown = set(item) - {kind, *_BRANCH_EXTRA}
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
        if "label" in item and not (isinstance(item["label"], str) and len(item["label"]) <= 128):
            raise ValueError(f"{where}: a label is text of at most 128 characters")
        if kind == "else":
            if index != len(value) - 1:
                raise ValueError(f"{where}: the else is the last branch")
            if "then" in item:
                raise ValueError(f"{where}: an else has its value as \"else\", not \"then\"")
            _check_branch_value(item["else"], f"{where} (else)", text)
            continue
        if kind == "if" and index:
            raise ValueError(f"{where}: only the first branch is an if, the others are elif")
        if kind != "if" and not index:
            raise ValueError(f"{where}: the first branch is an if")
        if "then" not in item:
            raise ValueError(f"{where}: no 'then'")
        condition = item[kind]
        if not isinstance(condition, bool):
            if not isinstance(condition, str) or not condition.strip():
                raise ValueError(f"{where}: the condition is an expression, such as event.headshot")
            try:
                Evaluator.check_syntax(condition)
            except EvaluationError as e:
                raise ValueError(f"{where}: {e}") from None
        _check_branch_value(item["then"], f"{where} (then)", text)
    if "else" not in value[-1] and not text:
        raise ValueError("the last branch is an else: what the value is when no condition is true")


def _check_branch_value(value: Any, where: str, text: bool = False) -> None:
    if text:
        # a message: any text a chat line can be (an empty one sends nothing)
        if not isinstance(value, str) or len(value) > 1024:
            raise ValueError(f"{where}: a message of at most 1024 characters")
        return
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: a number, true / false or an expression")
    try:
        Evaluator.check_syntax(value)
    except EvaluationError as e:
        raise ValueError(f"{where}: {e}") from None


def _plain(node: ast.expr, source: str) -> Any:
    """A branch's value: a number literal as the number (so Normal mode edits it), anything else as its text."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float)) and not isinstance(node.operand.value, bool)):
        return -node.operand.value
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    return ast.get_source_segment(source, node)


def ternary_to_branches(value: Any) -> list[dict[str, Any]] | None:
    """
    A config formula written on one line, `a if c1 else b if c2 else d`, as the if / elif / else branches it is:

        [{"if": "c1", "then": a}, {"elif": "c2", "then": b}, {"else": d}]

    Only the top level is split (a conditional inside a call stays where it is); None when the value is not a
    one-line conditional. The branches work out to the same value on every event.
    """
    if not isinstance(value, str):
        return None
    source = value.strip()
    try:
        node = ast.parse(source, mode="eval").body
    except SyntaxError:
        return None
    if not isinstance(node, ast.IfExp):
        return None
    branches: list[dict[str, Any]] = []
    while isinstance(node, ast.IfExp):
        branches.append({"if" if not branches else "elif": ast.get_source_segment(source, node.test),
                         "then": _plain(node.body, source)})
        node = node.orelse
    branches.append({"else": _plain(node, source)})
    try:
        check_config_branches(branches)
    except ValueError:
        return None
    return branches


def config_value_names(value: Any) -> frozenset[str] | None:
    """
    The names a config value reads when it is worked out (an expression, or if / elif / else branches), None when
    it is the value itself (a number, text, any other list).
    """
    if isinstance(value, str):
        return config_formula_names(value)
    branches = config_branches(value)
    if branches is None:
        return None
    names: set[str] = set()
    for condition, then in branches:
        for text in (condition, then):
            if isinstance(text, str):
                found = config_formula_names(text)
                if found is None and text is condition:
                    # a lone name as a condition (`event`) still reads it
                    try:
                        tree = _parse(text)
                    except EvaluationError:
                        continue
                    if isinstance(tree, ast.Name):
                        names.add(tree.id)
                names.update(found or ())
    return frozenset(names)


# --------------------------------------------------------------------------------------
# The compiled form of a node (Evaluator._eval_node)
# --------------------------------------------------------------------------------------
def _raiser(message: str) -> Callable[[Mapping[str, Any]], Any]:
    def fail(_context: Mapping[str, Any]) -> Any:
        raise EvaluationError(message)
    return fail


def _is_mapping(value: Any) -> bool:
    """isinstance(value, Mapping), with the plain dict every context is made of answered without the ABC check."""
    return type(value) is dict or isinstance(value, Mapping)


def _compile(node: ast.expr) -> Callable[[Mapping[str, Any]], Any]:
    """The closure that evaluates `node`, kept on it (see Evaluator._eval_node)."""
    compiled = _build(node)
    node._ps_fn = compiled                  # type: ignore[attr-defined]
    return compiled


def _child(node: ast.expr) -> Callable[[Mapping[str, Any]], Any]:
    compiled = node.__dict__.get("_ps_fn")
    return compiled if compiled is not None else _compile(node)


def _build(node: ast.expr) -> Callable[[Mapping[str, Any]], Any]:  # noqa: C901 - one branch per node type
    # ---- literals ---------------------------------------------------------------
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float, str, bool, type(None))):
            return _raiser("Unsupported literal")
        constant = node.value
        return lambda _context: constant

    # ---- variables: `attacker` ---------------------------------------------------
    if isinstance(node, ast.Name):
        name = node.id
        if name.startswith("_"):
            return _raiser(f"Names starting with '_' are not allowed: {name}")

        def variable(context: Mapping[str, Any]) -> Any:
            if name in context:
                return context[name]
            if name in Evaluator.NAME_CONSTANTS:
                return Evaluator.NAME_CONSTANTS[name]
            raise EvaluationError(f"Undefined variable key: {name}")
        return variable

    if isinstance(node, ast.Attribute):
        attr = node.attr
        if attr.startswith("_"):
            return _raiser(f"Attributes starting with '_' are not allowed: {attr}")
        base_of = _child(node.value)
        is_config = _node_config_key(node) is not None

        def attribute(context: Mapping[str, Any]) -> Any:
            base = base_of(context)
            if _is_mapping(base):
                if attr in base:
                    value = base[attr]
                    if is_config and isinstance(value, str):
                        return Evaluator._config_value(node, value, context)
                    if is_config and isinstance(value, list):
                        return Evaluator._config_branches(node, value, context)
                    return value
                raise EvaluationError(f"Key '{attr}' not found")
            raise EvaluationError(f"Cannot read '.{attr}' of a {type(base).__name__}")
        return attribute

    # ---- subscript: `event.weapons[0]`, `config["x"]` ----------------------------
    if isinstance(node, ast.Subscript):
        base_of, index_of = _child(node.value), _child(node.slice)
        is_config = _node_config_key(node) is not None

        def subscript(context: Mapping[str, Any]) -> Any:
            base = base_of(context)
            index = index_of(context)
            if _is_mapping(base):
                if index in base:
                    value = base[index]
                    if is_config and isinstance(value, str):
                        return Evaluator._config_value(node, value, context)
                    if is_config and isinstance(value, list):
                        return Evaluator._config_branches(node, value, context)
                    return value
                raise EvaluationError(f"Key {index!r} not found")
            if isinstance(base, (list, tuple, str)) and isinstance(index, int) and not isinstance(index, bool):
                return base[index]
            raise EvaluationError("Unsupported subscript")
        return subscript

    # ---- unary: -x, not y ---------------------------------------------------------
    if isinstance(node, ast.UnaryOp):
        op_type = type(node.op)
        if op_type not in Evaluator.UNARY_OPS:
            return _raiser(f"Unsupported unary operator: {op_type.__name__}")
        unary, operand_of = Evaluator.UNARY_OPS[op_type], _child(node.operand)
        return lambda context: unary(operand_of(context))

    # ---- binary: + - * / // % ** & | ------------------------------------------------
    if isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type not in Evaluator.BIN_OPS:
            return _raiser(f"Unsupported binary operator: {op_type.__name__}")
        binary, left_of, right_of = Evaluator.BIN_OPS[op_type], _child(node.left), _child(node.right)
        guard = Evaluator._guard_binop

        def binop(context: Mapping[str, Any]) -> Any:
            left = left_of(context)
            right = right_of(context)
            guard(op_type, left, right)
            return binary(left, right)
        return binop

    # ---- boolean: and / or (short-circuit like python) -----------------------------
    if isinstance(node, ast.BoolOp):
        operands = [_child(value) for value in node.values]
        if isinstance(node.op, ast.And):
            def conjunction(context: Mapping[str, Any]) -> Any:
                last: Any = True
                for operand in operands:
                    last = operand(context)
                    if not last:
                        return last
                return last
            return conjunction

        def disjunction(context: Mapping[str, Any]) -> Any:     # Or, the only other BoolOp
            last: Any = False
            for operand in operands:
                last = operand(context)
                if last:
                    return last
            return last
        return disjunction

    # ---- comparisons (chained: 1 < x <= 10) -----------------------------------------
    if isinstance(node, ast.Compare):
        left_of = _child(node.left)
        steps = [(Evaluator.COMP_OPS.get(type(op)), type(op).__name__, _child(comparator))
                 for op, comparator in zip(node.ops, node.comparators, strict=True)]
        if len(steps) == 1:
            compare, op_name, right_of = steps[0]

            def comparison(context: Mapping[str, Any]) -> Any:
                left = left_of(context)
                if compare is None:
                    raise EvaluationError(f"Unsupported comparison operator: {op_name}")
                return True if compare(left, right_of(context)) else False
            return comparison

        def chained(context: Mapping[str, Any]) -> Any:
            left = left_of(context)
            for compare, op_name, right_of in steps:
                if compare is None:
                    raise EvaluationError(f"Unsupported comparison operator: {op_name}")
                right = right_of(context)
                if not compare(left, right):
                    return False
                left = right
            return True
        return chained

    # ---- ternary: `2 if event.headshot else 1` -----------------------------------
    if isinstance(node, ast.IfExp):
        test_of, body_of, orelse_of = _child(node.test), _child(node.body), _child(node.orelse)
        return lambda context: body_of(context) if test_of(context) else orelse_of(context)

    # ---- whitelisted function calls: min(a, b), floor(x / 10) -------------------
    # ...and the namespace functions, which come from the context rather than from this class: see
    # NAMESPACE_FUNCTIONS. A context that does not carry one cannot call it, which is what keeps a formula
    # or a notification template from having side effects.
    if isinstance(node, ast.Call):
        named = isinstance(node.func, ast.Name) and node.func.id in Evaluator.FUNCTIONS
        namespaced = Evaluator.namespace_call(node.func)
        if node.keywords or not (named or namespaced is not None):
            return _raiser(f"Only these functions can be called: {Evaluator.callable_names()}")
        arguments = [_child(arg) for arg in node.args]
        if named:
            function_name = node.func.id                               # type: ignore[union-attr]

            def call(context: Mapping[str, Any]) -> Any:
                result = Evaluator.FUNCTIONS[function_name](*[arg(context) for arg in arguments])
                # concat(), str(), to_upper()... of what the guards let through stay within it too, so no chain
                # of them grows a string past MAX_SEQUENCE_LENGTH (replace() checks before it builds, _replace)
                if type(result) is str and len(result) > MAX_SEQUENCE_LENGTH:
                    raise EvaluationError(f"Result of {function_name}() is too large (max {MAX_SEQUENCE_LENGTH} characters)")
                return result
            return call
        namespace, function = namespaced                               # type: ignore[misc]

        def namespace_call(context: Mapping[str, Any]) -> Any:
            args = [arg(context) for arg in arguments]
            bound = context.get(namespace)
            bound = bound.get(function) if isinstance(bound, Mapping) else None
            if not callable(bound):
                raise EvaluationError(
                    f"'{namespace}.{function}' cannot be called here: it changes the server, so only a stat "
                    f"or info rule of an event may call it"
                )
            return bound(*args)
        return namespace_call

    # ---- list / tuple literals so `x in ("a", "b")` works --------------------------
    if isinstance(node, (ast.List, ast.Tuple)):
        elements = [_child(element) for element in node.elts]
        kind = list if isinstance(node, ast.List) else tuple
        if all(isinstance(element, ast.Constant) for element in node.elts):
            return lambda context: kind([element(context) for element in elements])      # nothing nested to check
        return lambda context: _guard_nested(kind([element(context) for element in elements]))

    return _raiser(f"Unsupported expression node: {type(node).__name__}")
