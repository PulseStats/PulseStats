"""
api/web/listings.py

The one thing a listing does that a serializer cannot: read the values of a whole page in one go.

A page of players or of entities shows the type's main stats as columns, each with the direction it has been
moving. Both of those are queries - `stat_values_for` and `stat_trends` - and both are per page, never per row,
which is the whole reason this lives in its own function instead of inside the loop that builds the rows.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Sequence

from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import WebContext
from pulsestats.api.web.repository import WebRepository
from pulsestats.utils.common import utcnow


async def attach_stats(context: WebContext, repository: WebRepository, server: Any, entity_type: Any,
                        definitions: Sequence[Any], rows: Sequence[Any], items: Sequence[dict[str, Any]], trend_days: int) -> None:
    """
    Fill `stats` on every row of a listing, in two queries for the whole page: the stored values, and how much
    each stat moved over the last `trend_days` (`WebRepository.stat_trends`).

    A cached entity answers from memory instead of from the page's query, which is why the cached object is
    looked up per row. When one of the columns is a derived stat, the page reads every stored stat of the type
    rather than only the columns: a formula is computed from the others, so the ones it names have to be there.
    """
    if not definitions:
        for item in items:
            item["stats"] = []
        return
    derived = any(definition.is_derived for definition in definitions)
    wanted = entity_type.stats.values() if derived else definitions
    stat_ids = [definition.id for definition in wanted if not definition.is_derived]
    entity_ids = [int(row["id"]) for row in rows]
    stat_rows = await context.run(repository.stat_values_for, entity_ids, stat_ids)
    trends = await context.run(repository.stat_trends, server.id, entity_ids,
                               [definition.id for definition in definitions if not definition.is_derived],
                               utcnow() - timedelta(days=trend_days))
    for row, item in zip(rows, items, strict=False):
        entity_id = int(row["id"])
        entity = entity_type.get_entity_by_targetname(str(row["target_name"]))
        if entity is None and derived:
            entity = ser.detached_entity(entity_type, entity_id, row["target_name"], row.get("data"),
                                         stat_rows.get(entity_id) or {})
        item["stats"] = ser.listed_stats(definitions, entity_id, stat_rows, trends, entity)


def stat_columns(definitions: Sequence[Any]) -> list[dict[str, Any]]:
    """What the listing's `stats` columns are, so the page can render a header without guessing."""
    return [{"stat_key": definition.stat_key, "display_name": definition.display_name,
             "type": definition.stat_type.value, "is_main": definition.is_main,
             "is_derived": definition.is_derived} for definition in definitions]
