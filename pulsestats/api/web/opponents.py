"""
api/web/opponents.py

Who a player's stats were against: the victim of their kills, the player who killed them, the human they
infected, the zombie that infected them.

Nothing here knows that a kill is called `player_death` or that its two sides are `attacker` and `victim`.
A stat already says which event it counts and which role it is counted for (`value_config.events`), and the
event already says which roles take part; a stat's section is therefore whatever its own rules say. The other
side of a stat is the OTHER PLAYER ROLE of the same event: the first two player roles the pack declared are the
pair (a `player_infect` also names the `super` infector, which is about the attacker's infection, not the
victim's), and a role outside that pair is not a counterpart and is left out.

The rule is evaluated exactly as the daemon evaluated it when the event happened (`ValueResolver.evaluate_rule`)
with the event's payload and the participant names, because whether a death was a kill, a headshot or a suicide
is a condition on the event and not just on the role. Only stats whose rules can be worked out from the event
itself qualify: the main stat (skill) is excluded, and so is every derived stat, hidden stat and per-weapon /
per-team / per-class variant (`category`), whose rules may read stats that no longer exist for a past event.

A variant whose rules read only the event itself (`kills_ak47`: `weapon.target_name == 'ak47'`) is still countable,
so it is AVAILABLE: not in the tab by default (a pack has dozens of them), but an admin can add it to the tab's
stats. A variant whose rules read a participant's stats or infos (`kills_as_ct` reads the attacker's team at that
moment) is not: a past event has no snapshot of them, and it would only ever show an empty section.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pulsestats.Constants import Operation
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.utils.common import now_ts

# How many opponents a section names. The rest are still in its total, which is what the shares are of.
MAX_OPPONENTS = 10
# How many stats an admin may list in the tab (data.opponents.stats).
MAX_CHOSEN_STATS = 32


def normalize_settings(raw: Any) -> dict[str, Any]:
    """
    The admin's choice for the Opponents tab of the player profiles (the player type's `data.opponents`), checked
    and stored only where it differs from the default: `{"show": False}` hides the tab, `{"stats": [...]}` lists
    those stats in that order. {} is the default - shown, every stat `plan` finds. Raises ValueError.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("opponents must be an object: {\"show\": bool, \"stats\": [stat keys] | null}")
    unknown = set(raw) - {"show", "stats"}
    if unknown:
        raise ValueError(f"opponents: unknown field(s) {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    if "show" in raw and raw["show"] is not None:
        if not isinstance(raw["show"], bool):
            raise ValueError("opponents.show must be true or false")
        if not raw["show"]:
            out["show"] = False
    stats = raw.get("stats")
    if stats is not None:
        if not isinstance(stats, list) or not all(isinstance(key, str) and key.strip() for key in stats):
            raise ValueError("opponents.stats must be a list of stat keys")
        keys = list(dict.fromkeys(key.strip() for key in stats))
        if len(keys) > MAX_CHOSEN_STATS:
            raise ValueError(f"opponents.stats: at most {MAX_CHOSEN_STATS} stats")
        out["stats"] = keys
    return out


def settings(player_type: Any) -> tuple[bool, list[str] | None]:
    """Whether the profiles show the tab, and the stats it lists in order (None: every one `plan` finds)."""
    raw = (getattr(player_type, "data", None) or {}).get("opponents")
    try:
        choice = normalize_settings(raw)
    except ValueError:
        choice = {}         # a hand-edited value that does not parse: the default rather than a broken tab
    return choice.get("show", True), choice.get("stats")


def chosen(stats: list["OpponentStat"], keys: list[str] | None) -> list["OpponentStat"]:
    """`stats` narrowed to the admin's keys, in the admin's order; the default ones when there is no choice."""
    if keys is None:
        return [stat for stat in stats if stat.default]
    by_key = {stat.definition.stat_key: stat for stat in stats}
    return [by_key[key] for key in keys if key in by_key]


@dataclass
class OpponentRule:
    """One rule of a stat, and the role that is the other player of its event."""

    rule: Any
    role: str
    opponent: str


@dataclass
class OpponentStat:
    """A stat a player can have opponents in, and its rules by event type id."""

    definition: Any
    rules: dict[int, list[OpponentRule]] = field(default_factory=dict)

    @property
    def default(self) -> bool:
        """In the tab when the admin chose nothing: every stat but a per-weapon / per-team variant."""
        return self.definition.category is None


# what a rule reads of a participant at that moment: a past event has no snapshot of it
_READS_STATE = re.compile(r"\b(?:stats|infos)\.")


def _notable(definition: Any, include_hidden: bool) -> bool:
    """A stat whose counterpart is meaningfully another player: neither the main stat nor a derived one."""
    if definition.is_main or definition.is_derived or (definition.is_hidden and not include_hidden):
        return False
    if definition.category is None:
        return True
    # a variant (kills_ak47) is countable when its rules read nothing but the event and its participants' names
    raw = (getattr(definition.value_resolver, "value", None) or {}).get("events")
    return not _READS_STATE.search(json.dumps(raw, default=str))


def plan(server: Any, include_hidden: bool) -> list[OpponentStat]:
    """
    The stats of this server's players that have a counterpart, with the event rule and the role to attribute
    it to. A stat with no such rule is not in the list; the caller never has to know a stat key. The variants
    (`OpponentStat.default` false) are in it too: `chosen` leaves them out unless the admin added them.
    """
    player_type = server.entity_manager.player_entity_type
    out: list[OpponentStat] = []
    for definition in player_type.stats.values():
        if not _notable(definition, include_hidden):
            continue
        found: dict[int, list[OpponentRule]] = {}
        for event_name, rules in definition.value_resolver.event_rules.items():
            event = server.event_manager.get_event_by_name(event_name)
            if event is None:
                continue        # a rule for an event this server does not have (an older pack): it never fired
            player_roles = [key for key, role in event.roles.items() if role.entity_type is player_type]
            if len(player_roles) < 2:
                continue        # one player in the event: there is nobody on the other side
            first, second = player_roles[:2]
            for rule in rules:
                role = rule.role
                if role == "this":
                    continue    # every connected player: no single counterpart
                if role is None:
                    try:
                        role = event.infer_role(player_type)
                    except ValueError:
                        continue    # ambiguous without a `role`: the daemon refused it too
                if role not in (first, second):
                    continue        # a third player role (an infection's `super`): not this event's pair
                found.setdefault(event.id, []).append(
                    OpponentRule(rule=rule, role=role, opponent=second if role == first else first))
        if found:
            out.append(OpponentStat(definition=definition, rules=found))
    return out


def _role_context(found: dict[str, Any]) -> dict[str, Any]:
    """What a rule may read of a participant: its names, and empty stats/infos (a past event has no snapshot)."""
    name = found.get("name") or found.get("target_name") or ""
    return {"target_name": found.get("target_name") or name, "current_name": name, "name": name,
            "is_bot": False, "stats": {}, "infos": {}}


def _contribution(definition: Any, rule: Any, context: dict[str, Any]) -> float:
    """What one rule added to its stat, from the operations it evaluated to."""
    total = 0.0
    for operation, operand in definition.value_resolver.evaluate_rule(rule, context):
        if isinstance(operand, bool):
            operand = int(operand)
        if not isinstance(operand, (int, float)):
            continue
        if operation is Operation.INCREMENT:
            total += operand
        elif operation is Operation.DECREMENT:
            total -= operand
    return total


def _number(value: float) -> int | float:
    """An int when nothing was fractional, so a kill count is not `3.0` in the JSON."""
    return int(value) if float(value).is_integer() else round(value, 4)


def aggregate(server: Any, stats: list[OpponentStat], player_id: int, events: list[dict[str, Any]],
              participants: dict[int, dict[str, dict[str, Any]]],
              limit: int | None = MAX_OPPONENTS) -> list[dict[str, Any]]:
    """
    The top `limit` opponents of each stat over `events` (the player's newest, already bounded), biggest first,
    with the stat's total over the same events; `limit=None` names every opponent. A section with nothing against
    another player is left out: a suicide or a world death is not somebody's kill or somebody's killer. `hidden` says
    an opponent hid their profile: the route names them only to who may see it.

    `events` are rows of `WebRepository.player_events` (id, event_type_id, event_data) and `participants` the
    `WebRepository.event_participants` of those ids.
    """
    config = server.config.to_context()
    by_event_type: dict[int, list[tuple[OpponentStat, OpponentRule]]] = {}
    for stat in stats:
        for event_type_id, rules in stat.rules.items():
            by_event_type.setdefault(int(event_type_id), []).extend((stat, rule) for rule in rules)

    totals: dict[str, float] = {}
    counts: dict[str, dict[int, dict[str, Any]]] = {}
    for event in events:
        event_type_id = int(event["event_type_id"])
        plan_for_event = by_event_type.get(event_type_id)
        if not plan_for_event:
            continue
        event_type = server.event_manager.get_event_by_id(event_type_id)
        if event_type is None:
            continue
        found = participants.get(int(event["id"]), {})
        context: dict[str, Any] = {
            "event": {"name": event_type.event_name, **(event.get("event_data") or {})},
            "server": {}, "config": config, "now": now_ts(), "variables": {},
            # every declared role, null when it did not resolve: `victim and victim.target_name` reads the same
            **{key: (_role_context(found[key]) if key in found else None) for key in event_type.roles},
        }
        for stat, rule in plan_for_event:
            this = found.get(rule.role)
            other = found.get(rule.opponent)
            if this is None or other is None:
                continue        # the event did not have both sides (a world death has no attacker)
            if int(this["entity_id"]) != int(player_id) or int(other["entity_id"]) == int(player_id):
                continue
            # one variables scope per evaluation: rules of different stats must not see each other's
            rule_context = {**context, "this": _role_context(this), "variables": {}}
            try:
                amount = _contribution(stat.definition, rule.rule, rule_context)
            except EvaluationError:
                continue        # a rule that needs a stat or an info of that moment: not countable from a past event
            if amount <= 0:
                continue
            key = stat.definition.stat_key
            totals[key] = totals.get(key, 0.0) + amount
            opponents = counts.setdefault(key, {})
            entry = opponents.setdefault(int(other["entity_id"]),
                                         {"entity_id": int(other["entity_id"]),
                                          "target_name": other.get("target_name") or "",
                                          "name": other.get("name") or other.get("target_name") or "",
                                          "hidden": bool(other.get("hidden")), "count": 0.0})
            entry["count"] += amount

    sections: list[dict[str, Any]] = []
    for stat in stats:
        key = stat.definition.stat_key
        total = totals.get(key, 0.0)
        if total <= 0:
            continue
        ordered = sorted(counts.get(key, {}).values(),
                         key=lambda entry: (-entry["count"], entry["name"].lower(), entry["target_name"]))
        sections.append({
            "stat_key": key,
            "display_name": stat.definition.display_name,
            "description": stat.definition.description,
            "total": _number(total),
            "opponents_count": len(ordered),
            "opponents": [
                {**entry, "rank": index + 1, "count": _number(entry["count"]), "share": entry["count"] / total}
                for index, entry in enumerate(ordered if limit is None else ordered[:limit])
            ],
        })
    return sections
