"""
api/web/routes/summary.py

A server on one page, to print or to keep as a PDF: its own numbers and the best of every kind of thing it counts, of
all time or of one period - a day, a week, a map. The page is the panel's (`/servers/{ref}/summary`); this is its data.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from pulsestats.api.web import listings
from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    get_context,
    get_server,
    require,
    restricted_allowed,
    unseen_types,
    web_repository,
)
from pulsestats.api.web.repository import RankingRules, WebRepository
from pulsestats.Constants import SERVER_ENTITY_TYPE
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api/servers", tags=["summary"])

COLUMNS = 6             # the stats of a type's table: more do not fit a printed page
CANDIDATES = 12         # and how many it picks them from: a stat nobody of the table has is no column
SERVER_NUMBERS = 12
CHARTS = 4              # the rankings a type of it draws, each by a stat of its own
CHART_BARS = 8
DIGEST_NUMBERS = 6      # under a line of the Activity tab: the essential


@router.get("/{server_ref}/summary")
async def server_summary(
    period: int | None = Query(None, ge=1, description="Only what this period (a day, a map...) counted; all time by default"),
    top: int = Query(10, ge=1, le=50, description="How many of each type"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    `numbers`, the server's own stats, and `sections`, the first `top` of every entity type that is ranked by a stat,
    with that type's main stats. With `period`, everything is what it GAINED in that period (a formula is computed from
    the gains), and a type nothing moved in is left out. A period only knows the stats it tracks (`period_tracked`). The awards of a period are in `.../periods/{id}`.

    The privacy is the leaderboards': hidden players, stats and types are left out for who may not see them.
    """
    row = None
    if period is not None:
        if not viewer.can(perms.PERM_PERIODS_VIEW):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs {perms.PERM_PERIODS_VIEW}")
        row = await context.run(repository.get_period, period)
        if row is None or int(row["server_id"]) != server.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such period on this server")
        kind = server.period_manager.types.get(row["kind"])

    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    private = not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)
    unseen = {entity_type.code for entity_type in unseen_types(server, viewer)}
    numbers: list[dict[str, Any]] = []
    sections = []
    for entity_type in ser.sorted_types(server, include_hidden, restricted_allowed(viewer)):
        if entity_type.code in unseen or entity_type.is_log:
            continue
        if entity_type.code == SERVER_ENTITY_TYPE:
            numbers = await _server_numbers(context, repository, server, entity_type, period, include_hidden)
            continue
        section = await _section(context, repository, server, entity_type, period, top, include_hidden, private)
        if section is not None:
            sections.append(section)
    return {
        "server": ser.server_summary(server),
        "period": ser.period_row(row, getattr(kind, "display_name", None)) if row is not None else None,
        "generated_at": ser.iso(utcnow()),
        "numbers": numbers,
        "sections": sections,
    }


def _name(row: dict[str, Any]) -> str:
    return row.get("current_name") or (row.get("data") or {}).get("display_name") or row["target_name"]


def _column(definition: Any) -> dict[str, Any]:
    return {"stat_key": definition.stat_key, "display_name": definition.display_name, "type": definition.stat_type.value}


async def _gained(context: WebContext, repository: WebRepository, entity_type: Any, period: int, definitions: list[Any],
                  rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """stat_key -> what each row gained in the period; a formula worked out from the gains of the others."""
    derived = any(definition.is_derived for definition in definitions)
    stored = [definition for definition in (entity_type.stats.values() if derived else definitions)
              if not definition.is_derived]
    gains = await context.run(repository.period_gains_for, [period], [int(row["id"]) for row in rows],
                              [definition.id for definition in stored])
    values = []
    for row in rows:
        entity_id = int(row["id"])
        gained = gains.get(entity_id) or {}
        own = {definition.id: {definition.stat_type.column: gained.get(definition.id, 0.0)} for definition in stored}
        entity = ser.detached_entity(entity_type, entity_id, row["target_name"], row.get("data"), own) if derived else None
        values.append({stat["stat_key"]: stat["value"]
                       for stat in ser.listed_stats(definitions, entity_id, {entity_id: own}, None, entity)})
    return values


async def _server_numbers(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                          period: int | None, include_hidden: bool) -> list[dict[str, Any]]:
    """The server's own stats that are not nothing, the ones its pack leads with first."""
    if server.entity is None:
        return []
    definitions = [definition for definition in entity_type.stats.values() if include_hidden or not definition.is_hidden]
    definitions.sort(key=lambda definition: (not definition.is_main, not definition.is_leaderboard))
    if period is None:
        values = {stat["stat_key"]: stat["value"]
                  for stat in ser.listed_stats(definitions, server.entity.id, {}, None, server.entity)}
    else:
        rows = [{"id": server.entity.id, "target_name": server.entity.target_name, "data": server.entity.data}]
        values = (await _gained(context, repository, entity_type, period, definitions, rows))[0]
    return [{**_column(definition), "value": values[definition.stat_key]} for definition in definitions
            if isinstance(values.get(definition.stat_key), (int, float)) and values[definition.stat_key]][:SERVER_NUMBERS]


async def period_digest(context: WebContext, repository: WebRepository, server: Any, viewer: Viewer, period_id: int,
                        top: int = 5) -> dict[str, Any]:
    """One period in a few lines, for the Activity tab: its row, the server's numbers and the best players of it."""
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    row = await context.run(repository.get_period, period_id)
    kind = server.period_manager.types.get(row["kind"])
    digest = ser.period_row(row, getattr(kind, "display_name", None))
    current = next((one for one in server.period_manager.open.values() if one.id == period_id), None)
    if current is not None:
        digest["players_count"] = len(current.players)
        digest["duration_seconds"] = int((utcnow() - current.started_at).total_seconds())
    elif digest["duration_seconds"] is None and row.get("ended_at") is not None:
        digest["duration_seconds"] = int((row["ended_at"] - row["started_at"]).total_seconds())
    server_type = server.entity.type if server.entity is not None else None
    seen = server_type is not None and ser.type_visible(server_type, include_hidden)
    digest["numbers"] = (await _server_numbers(context, repository, server, server_type, period_id, include_hidden)
                         if seen else [])[:DIGEST_NUMBERS]
    digest["stat"], digest["top"] = None, []
    player_type = server.entity_manager.player_entity_type
    ranked = next((definition for definition in ser.main_stat_definitions(player_type, server, include_hidden)
                   if not definition.is_derived), None)
    if ranked is not None:
        rows, _total = await context.run(repository.period_ranking, [period_id], ranked.id, player_type.id, top, 0,
                                         not viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE),
                                         rules=RankingRules(hide_bots=server.ranking_rules().hide_bots))
        digest["stat"] = _column(ranked)
        digest["top"] = [{"player": {"text": one.get("current_name") or one["target_name"], "entity_type": player_type.code,
                                     "target_name": one["target_name"]}, "value": one["value"]}
                         for one in rows if one.get("value")]
    return digest


async def _section(context: WebContext, repository: WebRepository, server: Any, entity_type: Any, period: int | None,
                   top: int, include_hidden: bool, private: bool) -> dict[str, Any] | None:
    """The first of one type, None when nothing of it is ranked or, in a period, moved."""
    # the main stat, the ones of the type's own table (the pack's or the admin's), then its other main ones
    main = ser.main_stat_definitions(entity_type, server, include_hidden, limit=CANDIDATES)
    definitions = list(dict.fromkeys([*main[:1], *ser.listing_columns(entity_type, server, include_hidden)[0], *main]))
    ranked = next((definition for definition in definitions if not definition.is_derived), None)
    if ranked is None:
        return None
    hide = private and entity_type.is_player
    if period is None:
        rules = server.ranking_rules() if entity_type.is_player else None
        rows, total = await context.run(repository.leaderboard, ranked.id, ranked.stat_type.column, top, 0, hide,
                                        rules=rules)
    else:
        rules = RankingRules(hide_bots=server.ranking_rules().hide_bots) if entity_type.is_player else None
        rows, total = await context.run(repository.period_ranking, [period], ranked.id, entity_type.id, top, 0, hide,
                                        rules=rules)
    rows = [row for row in rows if row.get("value")]
    if not rows:
        return None
    if period is None:
        items: list[dict[str, Any]] = [{} for _row in rows]
        await listings.attach_stats(context, repository, server, entity_type, definitions, rows, items, 7)
        values = [{stat["stat_key"]: stat["value"] for stat in item["stats"]} for item in items]
    else:
        values = await _gained(context, repository, entity_type, period, definitions, rows)
    definitions = [definition for definition in definitions
                   if definition is ranked or any(stats.get(definition.stat_key) for stats in values)][:COLUMNS]
    # the players, and what is played or fought (what keeps a breakdown: the maps, the bosses), are drawn as well
    charts = []
    for definition in definitions if entity_type.is_player or entity_type.keeps_breakdown else ():
        if len(charts) == CHARTS or definition.is_derived or not definition.stat_type.is_cumulative:
            continue
        # by its own ranking: the ten best by skill are not the ten who infected the most
        if period is None:
            best, _total = await context.run(repository.leaderboard, definition.id, definition.stat_type.column,
                                             CHART_BARS, 0, hide, rules=rules, total=0)
        else:
            best, _total = await context.run(repository.period_ranking, [period], definition.id, entity_type.id,
                                             CHART_BARS, 0, hide, rules=rules)
        bars = [{"target_name": row["target_name"], "name": _name(row), "value": row["value"]}
                for row in best if (row.get("value") or 0) > 0]
        if len(bars) > 1:
            charts.append({**_column(definition), "items": bars})
    return {
        "entity_type": entity_type.code,
        "display_name": entity_type.display_name,
        "charts": charts,
        "ranked_by": ranked.stat_key,
        "total": total,
        "stats": [_column(definition) for definition in definitions],
        "items": [{
            "rank": index,
            "target_name": row["target_name"],
            "name": _name(row),
            "stats": {definition.stat_key: stats.get(definition.stat_key) for definition in definitions},
        } for index, (row, stats) in enumerate(zip(rows, values, strict=True), start=1)],
    }
