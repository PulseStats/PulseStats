"""
entity/stat/stat.py
"""
from __future__ import annotations

import ast
import functools
import logging
from dataclasses import dataclass
from datetime import datetime
from collections.abc import Mapping
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import MAX_STRING_LENGTH, Operation, ValueType, parse_duration_value
from pulsestats.resolvers.Evaluator import Evaluator, EvaluationError
from pulsestats.entity.sections import parse_section_key
from pulsestats.resolvers.ValueResolver import ValueResolver
from pulsestats.utils.common import is_identifier, parse_scoreboard, valid_target_name

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType


@dataclass(frozen=True)
class StatCategory:
    """
    What a stat is ABOUT: the entity of another type it counts for.

    A pack has many stats on `player` that are each really about one `team`, one `weapon` or one `map`:
    `infections` is about the zombies, `humans_time` about the humans, `damage_weapon_ak47` about the ak47.
    Tagging each one says so, and that is all the daemon needs to answer "which is this player's favourite?"
    without a line of code knowing that a team or a weapon exists.

    `group` is what the stat is comparable WITHIN. It defaults to the category's entity type, which is the
    whole answer for the usual case - every `damage_weapon_*` is one weapon's damage, in the same unit, so the
    biggest one is the favourite weapon. It has to be settable because a pack can count the same type two ways
    at once: `humans_time` / `zombies_time` are seconds and `defending` / `infections` are counts, both about
    `team`, and adding seconds to counts would rank nothing. Two groups, two favourites, one per question.

    `weight` scales a stat inside its group, for a group that deliberately mixes stats of different worth
    (a kill counting for more than an assist). It is 1 unless a pack says otherwise.
    """

    entity_type: str
    target_name: str
    group: str
    weight: float = 1.0

    @staticmethod
    def parse(raw: Any, stat_key: str) -> StatCategory | None:
        """
        `value_config.category`, as a pack writes it:

            "category": "team:zombies"
            "category": {"entity_type": "team", "target_name": "humans", "group": "playtime", "weight": 1}

        None when there is none. Raises ValueError with a precise message on anything else, like every other
        part of a value_config, so a typo is refused when the stat is registered.
        """
        if raw is None:
            return None
        if isinstance(raw, str):
            entity_type, _, target_name = raw.partition(":")
            raw = {"entity_type": entity_type, "target_name": target_name}
        if not isinstance(raw, Mapping):
            raise ValueError(f"'category' of '{stat_key}' must be \"<type>:<entity>\" or an object")
        unknown = set(raw) - {"entity_type", "target_name", "group", "weight"}
        if unknown:
            raise ValueError(f"'category' of '{stat_key}' has unknown keys: {', '.join(sorted(unknown))}")

        entity_type = raw.get("entity_type")
        if not is_identifier(entity_type):
            raise ValueError(f"'category.entity_type' of '{stat_key}' must be an entity type code")
        target_name = raw.get("target_name")
        if not isinstance(target_name, str) or valid_target_name(target_name) != target_name:
            raise ValueError(f"'category.target_name' of '{stat_key}' must be the target name of an entity")

        group = raw.get("group", entity_type)
        if not is_identifier(group):
            raise ValueError(f"'category.group' of '{stat_key}' must be an identifier")
        weight = raw.get("weight", 1.0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not -1e9 < weight < 1e9:
            raise ValueError(f"'category.weight' of '{stat_key}' must be a number")
        return StatCategory(entity_type, target_name, group, float(weight))

    def to_json(self) -> dict[str, Any]:
        return {"entity_type": self.entity_type, "target_name": self.target_name,
                "group": self.group, "weight": self.weight}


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
        self.category: StatCategory | None = None
        self.period_tracked: bool | None = None     # value_config.period_tracked; None = decided by tracked_in_periods
        # `value_config.scoreboard`: true or a column number when the online scoreboard shows it, else None
        self.scoreboard: bool | int | None = None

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
            if resolver.notification:
                # nothing changes a derived stat: it is worked out when read, so there is no moment to send it
                raise ValueError("A derived stat ('formula') cannot have a 'notification': it never changes, it is computed")

        # the section (category) it is shown in on the website and in game (entity/sections.py)
        parse_section_key(value_config.get("section"), f"stat '{self.stat_key}'")
        category = StatCategory.parse(value_config.get("category"), self.stat_key)
        if category is not None and not stat_type.is_numeric:
            # the favourite is the biggest total in the group: a string or a bool has no biggest
            raise ValueError(f"'category' only makes sense for a numeric stat, not a {stat_type.value} one")

        # Whether the periods keep this stat (PeriodManager.tracks): true, false, or absent for "the stats that
        # matter" (tracked_in_periods). Nothing counts a derived stat, so saying a period should is a mistake.
        period_tracked = value_config.get("period_tracked")
        if period_tracked is not None and not isinstance(period_tracked, bool):
            raise ValueError(f"'period_tracked' of '{self.stat_key}' must be true, false or absent")
        if period_tracked and formula is not None:
            raise ValueError("A derived stat ('formula') is never counted in a period: 'period_tracked' cannot be true")

        scoreboard = parse_scoreboard(value_config.get("scoreboard"), self.stat_key)

        return stat_type, initial, resolver, limits[0], limits[1], formula, category, period_tracked, scoreboard

    def _apply_compiled(self, compiled: tuple) -> None:
        (
            self.stat_type,
            self.initial_value,
            self.value_resolver,
            self.min_expression,
            self.max_expression,
            self.formula,
            self.category,
            self.period_tracked,
            self.scoreboard,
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
        # the initial value or whether it is derived may have changed: the cached entity contexts are stale (#263)
        if self.entity_type is not None:
            self.entity_type.definitions_changed()

    def set_entity_type(self, entity_type: EntityType) -> None:
        self.entity_type = entity_type

    @property
    def is_derived(self) -> bool:
        return self.formula is not None

    @property
    def formula_stat_keys(self) -> frozenset[str] | None:
        """
        The stats the formula reads (`stats.kills`, `stats.deaths`), or None when it reads `stats` some other way
        (`stats['kills']`, a function given the whole `stats`) or cannot be parsed: then only every stat will do.
        """
        return formula_stat_keys(self.formula) if self.formula is not None else None

    @property
    def tracked_in_periods(self) -> bool:
        """
        Whether the periods keep what this stat gains, as far as the stat itself says (`value_config.period_tracked`).

        Without the key it is the stats that matter: the main ones and the ones that can be ranked - what the
        leaderboards, the daily ranking and the charts read by default. Every other stat is opted in by
        `"period_tracked": true`; a ranked one can opt out with `false`. PeriodManager.tracks() adds the stats an
        award reads, whatever this says: an award ranks the period's counters, so it always has them.
        """
        if self.is_derived:
            return False
        if self.period_tracked is not None:
            return self.period_tracked
        return self.is_main or self.is_leaderboard

    @property
    def counts_whole_visits(self) -> bool:
        """
        Whether it is a time only added up when a player leaves (`playtime`, `active_playtime`): the whole visit at
        once. A visit spans several maps, so a breakdown cannot say which one it belongs to - the period open at that
        moment got all of it - and has its own time played instead (entity/breakdown.py COUNTS).
        """
        return self.stat_type is ValueType.DURATION and set(self.value_resolver.event_rules) == {"player_disconnect"}

    @property
    def can_be_ranked(self) -> bool:
        """A number, a duration or a time: what a leaderboard can order (not a text, a yes/no or an entity)."""
        return self.stat_type in (ValueType.INT, ValueType.FLOAT, ValueType.DURATION, ValueType.TIME)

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



@functools.lru_cache(maxsize=256)
def formula_stat_keys(formula: str) -> frozenset[str] | None:
    """EntityStatDefinition.formula_stat_keys, once per formula text."""
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except (SyntaxError, ValueError):
        return None
    keys: set[str] = set()
    read_as_attribute: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "stats":
            keys.add(node.attr)
            read_as_attribute.add(id(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "stats" and id(node) not in read_as_attribute:
            return None
    return frozenset(keys)


@dataclass
class EntityStat:
    stat: EntityStatDefinition
    value: Any
    modified_at: datetime | None = None
