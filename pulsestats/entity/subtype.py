"""
Sub-types (#319): an entity type that is a part of another one, by a rule over the other one's infos.

A country is a sub-type of the players: each country is the players whose `country` info names it. A clan is the
same over the `clan` info, and a pack can make any other the same way - a map's mode (Normal, Nemesis, Knife)
is the maps whose `type` info holds it. Before, the daemon knew country and clan by name; now a type says it in
its `data`, and everything that reads "the people of a country" (its members, what they did together, its
ranking, `get group` in game) reads that instead:

    "subtype": {"of": "player", "rule": "infos.country.target_name == entity.target_name"}

The rule is one comparison of a member's info with either

* `entity.target_name` - a **grouping** sub-type: every entity of the sub-type (FR, DE) is a group of members,
  the ones whose info holds its target name. Its own entities can still have their own stats and infos;
* a quoted constant (`infos.type == 'Nemesis'`) - a **filter** sub-type: the members whose info holds that value
  are the sub-type, "the Nemesis maps", which are maps all the same (read as the super type, narrowed).

...or (#329) of a member's **stat** with a constant, by any of `== != > >= < <=`: `stats.rounds >= 50` is the
maps played a lot, a filter sub-type like the one above (a stat never names a group, so it never groups).

`infos.<key>` and `infos.<key>.target_name` are the same thing: an info that points at an entity stores its target
name. Either side of `==` may come first. Only this one form is accepted, because it is what the database can
answer in one query over the info values: a rule that cannot be is refused when the type is saved, never
silently ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pulsestats.utils.common import is_identifier

_INFO = r"infos\.([A-Za-z_][A-Za-z0-9_]*)(?:\.target_name)?"
_OTHER = r"entity\.target_name|'([^'\\]*)'|\"([^\"\\]*)\""
_LEFT = re.compile(rf"^\s*{_INFO}\s*==\s*(?:{_OTHER})\s*$")
_RIGHT = re.compile(rf"^\s*(?:{_OTHER})\s*==\s*{_INFO}\s*$")

_STAT = r"stats\.([A-Za-z_][A-Za-z0-9_]*)"
_OP = r"(==|!=|>=|<=|>|<)"
_CONSTANT = r"(-?\d+(?:\.\d+)?)|'([^'\\]*)'|\"([^\"\\]*)\""
_STAT_LEFT = re.compile(rf"^\s*{_STAT}\s*{_OP}\s*(?:{_CONSTANT})\s*$")
_STAT_RIGHT = re.compile(rf"^\s*(?:{_CONSTANT})\s*{_OP}\s*{_STAT}\s*$")
_FLIPPED = {"==": "==", "!=": "!=", ">": "<", ">=": "<=", "<": ">", "<=": ">="}
_COMPARE = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b,
            ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}

RULE_HELP = ("data.subtype.rule must compare a member's info with the entity or a quoted value, or a member's "
             "stat with a value: \"infos.<key>.target_name == entity.target_name\", \"infos.<key> == 'Value'\" or "
             "\"stats.<key> >= 50\"")


@dataclass(frozen=True)
class Subtype:
    """A parsed `data.subtype`: whose part it is (`of`), and which info of the members decides it."""

    of: str
    info_key: str
    #: None for a grouping sub-type (the info holds the group's target name), else the value the info must hold
    value: str | None
    rule: str
    #: "info", or "stat" (#329): then `info_key` is the stat's key, and the stat is compared by `op`
    source: str = "info"
    op: str = "=="

    @property
    def key(self) -> str:
        """The info or the stat the rule reads."""
        return self.info_key

    def compare(self, held: Any) -> bool:
        """Whether a member's value of the rule's info or stat matches it."""
        if self.value is None or held is None:
            return False
        if self.source == "info":
            return isinstance(held, str) and held.strip() == self.value
        try:
            return _COMPARE[self.op](float(held), float(self.value))
        except (TypeError, ValueError):
            return self.op in ("==", "!=") and _COMPARE[self.op](str(held), self.value)

    @property
    def groups(self) -> bool:
        """Each of its entities is a group of members (a country), rather than it being one filter (a mode)."""
        return self.value is None

    def holds(self, member: Any, group: str | None = None) -> bool:
        """Whether `member` (an entity of the super type) belongs to it - to `group` for a grouping one."""
        if self.source == "stat":
            return self.compare(member.get_stat_value(self.info_key))
        wanted = group if self.groups else self.value
        if wanted is None:
            return False
        held = member.get_info_value(self.info_key)
        return isinstance(held, str) and held.strip() == wanted

    def to_json(self) -> dict[str, Any]:
        return {"of": self.of, "rule": self.rule, "info_key": self.info_key, "value": self.value,
                "groups": self.groups, "source": self.source, "op": self.op}


def parse_subtype(config: Any) -> Subtype:
    """`data.subtype` as a Subtype, or ValueError saying what is wrong with it."""
    if not isinstance(config, dict) or set(config) - {"of", "rule"}:
        raise ValueError('data.subtype must be {"of": "<entity type>", "rule": "<rule>"}')
    of, rule = config.get("of"), config.get("rule")
    if not isinstance(of, str) or not is_identifier(of):
        raise ValueError("data.subtype.of must be the code of the entity type it is a part of")
    if not isinstance(rule, str):
        raise ValueError(RULE_HELP)
    stat = _STAT_LEFT.match(rule)
    if stat is not None:
        key, op, number, single, double = stat.groups()
        return _stat_subtype(of, rule, key, op, number, single, double)
    stat = _STAT_RIGHT.match(rule)
    if stat is not None:
        number, single, double, op, key = stat.groups()
        return _stat_subtype(of, rule, key, _FLIPPED[op], number, single, double)
    match = _LEFT.match(rule)
    if match is not None:
        key, single, double = match.group(1), match.group(2), match.group(3)
    else:
        match = _RIGHT.match(rule)
        if match is None:
            raise ValueError(RULE_HELP)
        single, double, key = match.group(1), match.group(2), match.group(3)
    value = single if single is not None else double
    if value is not None and not value.strip():
        raise ValueError("data.subtype.rule compares with an empty value: nothing would ever match it")
    return Subtype(of=of, info_key=key, value=value.strip() if value is not None else None, rule=rule.strip())


def _stat_subtype(of: str, rule: str, key: str, op: str, number: str | None, single: str | None,
                  double: str | None) -> Subtype:
    """A filter sub-type by a stat (#329): a number compares by any operator, a quoted text only by == and !=."""
    if number is not None:
        value = number
    else:
        value = (single if single is not None else double or "").strip()
        if not value:
            raise ValueError("data.subtype.rule compares with an empty value: nothing would ever match it")
        if op not in ("==", "!="):
            raise ValueError("data.subtype.rule compares a stat with a text: only == and != can do that")
    return Subtype(of=of, info_key=key, value=value, rule=rule.strip(), source="stat", op=op)
