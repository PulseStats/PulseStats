"""
api/web/routes/pauses.py

A server's stat pauses (pulsestats_stat_pauses): the periods no stat counts in, which an operator sets on the panel's
"Stat pauses" page. A pause names a period kind (any type of the server: a round, a map, an event, a day, a week),
optionally the entity its periods are about (the map period of `ze_mako_reactor`) and optionally the dates they start
in (a specific day, a specific week: a window is in them when it overlaps them), and optionally a condition: an
expression on the event, read as a stat rule reads it, so only the events it is true for are held.

While a period one matches is open, the events are processed as state only (PeriodManager.holds_event): no stat
rule, no event-log row, no session seconds - and the periods still open and close, so the pause ends with the
period. The daemon's copy is replaced in the same request, so a pause on the map being played holds at once.

    GET     /api/servers/{ref}/stat-pauses           every pause, which one holds now
    POST    /api/servers/{ref}/stat-pauses           add one
    PUT     /api/servers/{ref}/stat-pauses/{id}      replace it
    DELETE  /api/servers/{ref}/stat-pauses/{id}      remove it (what was not counted stays uncounted)

Everything needs `periods.manage`, the permission that closes a period by hand.
"""
from __future__ import annotations

import ast
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_server, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import StatPauseBody
from pulsestats.period.PeriodManager import as_date
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator

router = APIRouter(prefix="/api/servers", tags=["stat pauses"])


def _date(value: Any) -> str | None:
    day = as_date(value)
    return day.isoformat() if day is not None else None


def _payload(server: Any, row: dict[str, Any]) -> dict[str, Any]:
    """One pause as stored, with what only the running server knows: whether it holds now, and why it never could."""
    manager = server.period_manager
    ptype = manager.types.get(row["period_kind"])
    holding = manager.active_pause()
    in_effect = holding is not None and holding[0].id == int(row["id"])
    # an open period it matches, even when another pause is the one named as holding
    matching = [period for period in manager.open.values()
                if any(rule.id == int(row["id"]) and manager.pause_matches(rule, period.kind, period.scope_target,
                                                                           period.started_at)
                       for rule in manager.pause_rules)]
    problem = None
    if ptype is None:
        problem = f"this server has no '{row['period_kind']}' period"
    elif not ptype.is_active:
        problem = f"the '{row['period_kind']}' period is turned off: none of its periods opens"
    elif row.get("scope_target") and not ptype.scope_role:
        problem = f"'{row['period_kind']}' periods are about no entity, so none is about {row['scope_target']}"
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "period_kind": row["period_kind"],
        "period_name": ptype.display_name if ptype is not None else row["period_kind"],
        "scope_target": row.get("scope_target") or None,
        "from_date": _date(row.get("from_date")),
        "to_date": _date(row.get("to_date")),
        "is_active": bool(row["is_active"]),
        "condition": row.get("condition_expr") or None,
        "created_at": ser.iso(row.get("created_at")),
        "in_effect": in_effect or bool(matching),
        "open_period": ({"id": matching[0].id, "kind": matching[0].kind, "scope": matching[0].scope_target,
                         "started_at": ser.iso(matching[0].started_at)} if matching else None),
        "problem": problem,
    }


def _check(server: Any, body: StatPauseBody) -> None:
    ptype = server.period_manager.types.get(body.period_kind)
    if ptype is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"[{server.short_name}] has no '{body.period_kind}' period type")
    if body.scope_target and not ptype.scope_role:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{body.period_kind}' periods are about no entity: leave the entity empty, or pick a "
                            f"period type that is about one (a map)")
    if body.condition:
        try:
            Evaluator.check_syntax(body.condition)
        except EvaluationError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The condition is not a valid expression: {e}") from e
        # it only reads: the managers' functions a rule may call (entity_manager.set_entity_stat) are not given to it
        if any(isinstance(node, ast.Call) and Evaluator.namespace_call(node.func) is not None
               for node in ast.walk(ast.parse(body.condition, mode="eval"))):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "A condition only reads values: it cannot call the server's functions")


async def _reload(context: WebContext, repository: WebRepository, server: Any) -> list[dict[str, Any]]:
    """Hand the daemon the stored list, so memory and the database never disagree; it holds or releases at once."""
    rows = await context.run(repository.list_stat_pauses, server.id)
    server.period_manager.set_pause_rules(rows)
    return rows


async def _row(context: WebContext, repository: WebRepository, server: Any, pause_id: int) -> dict[str, Any]:
    row = await context.run(repository.get_stat_pause, pause_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such stat pause")
    return row


def _fields(body: StatPauseBody) -> dict[str, Any]:
    fields = body.model_dump()
    fields["condition_expr"] = fields.pop("condition")
    return fields


def _audit_detail(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: (value.isoformat() if hasattr(value, "isoformat") else value) for key, value in fields.items()}


@router.get("/{server_ref}/stat-pauses")
async def list_stat_pauses(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Every stat pause of the server, oldest first, and the one holding it now (`holding`, null when none)."""
    rows = await context.run(repository.list_stat_pauses, server.id)
    holding = server.period_manager.active_pause()
    return {
        "items": [_payload(server, row) for row in rows],
        "holding": ({"id": holding[0].id, "name": holding[0].name, "period_kind": holding[1].kind,
                     "period_id": holding[1].id, "scope": holding[1].scope_target}
                    if holding is not None else None),
        "ranking_paused": bool(server.ranking_paused),
    }


@router.post("/{server_ref}/stat-pauses", status_code=status.HTTP_201_CREATED)
async def create_stat_pause(
    body: StatPauseBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add a pause. One that matches a period open right now holds from this request on: what was counted in that
    period before it stays counted.
    """
    _check(server, body)
    fields = _fields(body)
    pause_id = await context.run(repository.create_stat_pause, server.id, **fields)
    await _reload(context, repository, server)
    await context.audit(viewer, "stat_pause.create", f"server:{server.short_name}/{body.name}",
                        _audit_detail(fields), client_ip(request))
    return _payload(server, await _row(context, repository, server, pause_id))


@router.put("/{server_ref}/stat-pauses/{pause_id}")
async def replace_stat_pause(
    pause_id: int,
    body: StatPauseBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await _row(context, repository, server, pause_id)
    _check(server, body)
    fields = _fields(body)
    await context.run(repository.update_stat_pause, pause_id, **fields)
    await _reload(context, repository, server)
    await context.audit(viewer, "stat_pause.update", f"server:{server.short_name}/{row['name']}",
                        _audit_detail(fields), client_ip(request))
    return _payload(server, await _row(context, repository, server, pause_id))


@router.delete("/{server_ref}/stat-pauses/{pause_id}")
async def delete_stat_pause(
    pause_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PERIODS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Remove a pause. A period it was holding counts from now on; what it did not count is not counted back."""
    row = await _row(context, repository, server, pause_id)
    await context.run(repository.delete_stat_pause, pause_id)
    await _reload(context, repository, server)
    await context.audit(viewer, "stat_pause.delete", f"server:{server.short_name}/{row['name']}",
                        {"period_kind": row["period_kind"], "scope_target": row.get("scope_target")},
                        client_ip(request))
    return {"deleted": True}
