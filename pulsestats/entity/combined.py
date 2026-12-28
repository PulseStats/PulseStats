"""
What the players of one group did together (#162, #381): a country's, a clan's, any grouping sub-type's.

Every stat of the members that adds up, combined the way its meaning allows - summed, the latest of a point in
time, a derived stat computed from the totals - with what that is per member. The website's country and clan
pages read it (api/web/serializers re-exports it), and so does `get group` in game, so `!clan` and `!country`
say exactly what the page says.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pulsestats.Constants import ValueType
from pulsestats.entity.EntityType import EntityType
from pulsestats.entity.stat.stat import EntityStatDefinition

_FORMULA_STAT = re.compile(r"\bstats\.([A-Za-z][A-Za-z0-9_]*)")


def combined_aggregate(definition: EntityStatDefinition) -> str | None:
    """
    How one stat of many players adds up into a value for all of them, or None when it does not.

    * `sum` - a counter or an amount (`int`, `float`, `duration`: ValueType.is_cumulative). Two players' kills
      are the kills of both, two players' hours are both of their hours.
    * `max` - a point in time (`time`): "when was the last time somebody from here played" is the latest one;
      adding timestamps together is a date in the year 3000.
    * `formula` - a derived stat. Its formula is **applied to the totals**, never summed: a ratio summed over
      thirty players is thirty times a ratio, while kills over deaths of the whole country is the country's ratio.
    * None - a `bool` or a `string`: there is no total of a name.
    """
    if definition.is_derived:
        return "formula"
    if definition.stat_type.is_cumulative:
        return "sum"
    if definition.stat_type is ValueType.TIME:
        return "max"
    return None


def combined_inputs(entity_type: EntityType,
                    definitions: Sequence[EntityStatDefinition]) -> list[EntityStatDefinition]:
    """
    The stored stats a combined read of `definitions` needs: the stored ones themselves, plus every stat the
    formula of a derived one reads (`stats.<key>`), so a ratio is computed from both of its totals even when
    only the ratio is a column.
    """
    wanted: dict[str, EntityStatDefinition] = {}
    for definition in definitions:
        if not definition.is_derived:
            if combined_aggregate(definition) is not None:
                wanted[definition.stat_key] = definition
            continue
        for key in _FORMULA_STAT.findall(definition.formula or ""):
            read = entity_type.stats.get(key)
            if read is not None and not read.is_derived and combined_aggregate(read) is not None:
                wanted[key] = read
    return list(wanted.values())


def combined_stats(entity_type: EntityType, definitions: Sequence[EntityStatDefinition], players: int,
                   totals: Mapping[int, Mapping[str, Any]],
                   inputs: Sequence[EntityStatDefinition] = ()) -> list[dict[str, Any]]:
    """
    `definitions` as the players of one country hold them together, from `WebRepository.holders_stat_totals`.

    A player with no row for a stat has its `initial` - the value they have before anything happened to them,
    the same thing a profile shows - so the total is the stored sum plus that for each of them. `average` is what
    one member made of it **above its `initial`**: a pack whose skill starts at 1000 gives every player 1000 they
    did nothing for, and counting it made a group's average skill 1000 and more. So it is the total minus
    `initial` for each member, per member - a member at 1018 counts 18, one with no row 0. That average is what
    reads well for a stat that is a level rather than a count (a skill); it
    is what reads well for a stat that is a level rather than a count (a skill); it is null for a point in time
    and a derived stat, which are not totals. Each value is the stat's own type, so the page formats it the way
    it formats a player's.
    """
    values: dict[str, Any] = {}
    for definition in [*inputs, *(d for d in definitions if not d.is_derived)]:
        if definition.stat_key in values:
            continue
        how = combined_aggregate(definition)
        if how is None:
            continue
        entry = totals.get(definition.id) or {}
        missing = max(int(players) - int(entry.get("valued") or 0), 0)
        real = definition.stat_type.column == "value_real"
        if how == "sum":
            # SUM() of a BIGINT is a DECIMAL to the driver: back to the stat's own type
            stored = entry.get("sum_real" if real else "sum_int") or 0
            total = stored + missing * (definition.initial_value or 0)
            values[definition.stat_key] = float(total) if real else int(total)
        else:
            stored = entry.get("max_real" if real else "max_int")
            candidates = [stored] if stored is not None else []
            if missing:
                candidates.append(definition.initial_value)
            values[definition.stat_key] = (float(max(candidates)) if real else int(max(candidates))) \
                if candidates else None

    context = None
    if any(definition.is_derived for definition in definitions):
        # the country as if it were one player holding every total: what a formula needs to be the country's
        together = entity_type.entity_class(id=0, type=entity_type, target_name="", data={})
        for key, value in values.items():
            if value is not None:
                together.set_stat_value(key, value, mark_dirty=False)
        context = together.to_context()

    combined = []
    for definition in definitions:
        how = combined_aggregate(definition)
        if how is None:
            continue
        value = definition.formula_value(context) if how == "formula" else values.get(definition.stat_key)
        combined.append({
            "stat_key": definition.stat_key,
            "display_name": definition.display_name,
            "description": definition.description,
            "type": definition.stat_type.value,
            "value": value,
            # what one member made of it above the initial: the 1000 every skill starts at is nobody's points
            "average": ((value - players * (definition.initial_value or 0)) / players
                        if how == "sum" and players and value is not None else None),
            "aggregate": how,
            "is_main": definition.is_main,
            "is_leaderboard": definition.is_leaderboard,
            "is_derived": definition.is_derived,
            # the members' type's category it is shown in, as on one member's page (entity/sections.py)
            "section": entity_type.section_of(definition),
        })
    return combined
