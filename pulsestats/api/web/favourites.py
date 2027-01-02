"""
api/web/favourites.py

Everybody's favourites at once: how many players have each weapon, team or map as their favourite, and which players
those are ("only who prefers the AK-47").

A player's own favourites are worked out when their profile is opened (EntityType.favourites, entity/breakdown.py
favourite). Asked of every player of a server that is one heavy query per favourite, so the answer is kept
FAVOURITES_SECONDS and the next one is made while the last is still answered (WebContext.refreshed_async). It is the
same score, so a count and the profiles agree, but for what the last minutes changed. Whoever keeps out of the
rankings (hide_rank, hide_profile) and the bots are in none of it.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import WebContext
from pulsestats.entity import breakdown
from pulsestats.utils.common import utcnow

FAVOURITES_SECONDS = 600.0


@dataclass
class FavouriteHolders:
    """One favourite ("weapon") and who has what as theirs."""
    group: str
    display_name: str | None
    entity_type: str
    players: dict[str, list[int]] = field(default_factory=dict)          # target name -> the ids of its players


def _stat_favourites(server: Any, repository: Any) -> list[tuple[FavouriteHolders, Any]]:
    """The favourites decided by categorised stats, each with the query of who has what."""
    player_type = server.entity_manager.player_entity_type
    found = []
    # nobody's values: only the favourites there are, and the weights each one is scored with
    for row in player_type.favourites(lambda _definition: None):
        weights = [(definition.id, definition.category.target_name, float(row["score"][definition.stat_key]))
                   for definition in player_type.category_groups.get(row["source"]["group"], [])
                   if definition.stat_key in row["score"] and not definition.is_derived
                   and definition.stat_type.is_numeric]
        if weights:
            found.append((FavouriteHolders(row["group"], row["display_name"], row["entity_type"]),
                          functools.partial(repository.favourites_by_stats, weights)))
    return found


def _breakdown_favourites(server: Any, repository: Any) -> list[tuple[FavouriteHolders, Any]]:
    """...and the ones a breakdown decides: the favourite map."""
    player_type = server.entity_manager.player_entity_type
    found = []
    for scope_type, spec in breakdown.favourite_specs(player_type, server.entity_manager):
        row = breakdown.favourite(scope_type, {}, spec, player_type)
        used = {**(spec.multiply or {}), **row["score"]}
        definitions = {key: player_type.stats[key] for key in used if key in player_type.stats}
        if any(definition.is_derived for definition in definitions.values()):
            continue                                                     # a formula has no total to add up
        ids = {**{key: key for key in breakdown.COUNTS}, **{key: one.id for key, one in definitions.items()}}
        score = {ids[key]: weight for key, weight in row["score"].items()}
        multiply = {ids[key]: weight for key, weight in (spec.multiply or {}).items() if key in ids}
        found.append((FavouriteHolders(spec.key, spec.display_name, scope_type.code),
                      functools.partial(repository.favourites_by_breakdown, server.id, scope_type.breakdown_period,
                                        scope_type.id, utcnow(), score, multiply)))
    return found


async def sortable_favourite(context: WebContext, server: Any, entity_type: Any, group: str | None,
                             viewer: Any) -> FavouriteHolders | None:
    """The favourite ?sort_favourite= ranks a type by, None without one: a 400 when none of that name is about it."""
    if not group:
        return None
    if not viewer.can(perms.PERM_PLAYERS_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"?sort_favourite= needs '{perms.PERM_PLAYERS_VIEW}'")
    found = next((one for one in await favourite_holders(context, server)
                  if one.group == group and one.entity_type == entity_type.code), None)
    if found is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{group}' is not a favourite about '{entity_type.code}'")
    return found


async def favourite_holders(context: WebContext, server: Any) -> list[FavouriteHolders]:
    """Every favourite of this server's players, in the order the pack declares them, with who has what."""
    async def make() -> list[FavouriteHolders]:
        found = []
        for holders, query in (*_stat_favourites(server, context.repository),
                               *_breakdown_favourites(server, context.repository)):
            for player_id, target_name in (await context.run(query)).items():
                holders.players.setdefault(target_name, []).append(player_id)
            found.append({"group": holders.group, "holders": holders})
        return [one["holders"] for one in
                breakdown.order_favourites(server.entity_manager.player_entity_type, found)]

    return await context.refreshed_async(("favourite_holders", server.id), FAVOURITES_SECONDS, make)
