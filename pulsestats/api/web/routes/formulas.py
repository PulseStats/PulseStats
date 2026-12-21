"""
api/web/routes/formulas.py

The Formulas page of a server: the config keys that are formulas (a pack's `formulas`, or one added here), each
with the name it is searched by, its category, its value (a number or an expression worked out in the context of
the rule that reads it, #294), where that value comes from and what reads it.

A formula is a config key, so this is a view of the configuration (servers.manage, like the Configuration page) and
every write is a config override of this server, applied to the running server at once:

* a pack's formula is **edited** (an override) and **reset** (the override removed, back to the pack's value); it is
  never deleted, its pack's rules read it;
* a formula of this server's own is **added**, edited (its value, name, category and description) and **deleted**,
  unless a rule or another formula still reads it;
* **preview** works a value out on a sample event before it is saved; **copy** sends one formula to other servers.
"""
from __future__ import annotations

import copy as copy_module
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import Field

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_server, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes.servers import _check_kind, _is_formula
from pulsestats.api.web.schemas import Body
from pulsestats.event.Event import RESERVED_NAMES
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator, config_formula_names
from pulsestats.server.ServerConfig import FORMULA_FIELDS, ServerConfig, clean_formula

router = APIRouter(prefix="/api/servers", tags=["formulas"])

# `config.skill.player_death.attacker` in a rule, a listener, a message or another formula
_CONFIG_READ = re.compile(r"\bconfig\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)")
_DESCRIPTION_MAX = 255

# what a preview reads when the page sends no sample of its own: a kill between two 1000-point players
SAMPLE: dict[str, Any] = {
    "attacker": {"target_name": "attacker", "current_name": "Alice", "is_bot": False,
                 "stats": {"skill": 1000, "kills": 10, "deaths": 10}, "infos": {}},
    "victim": {"target_name": "victim", "current_name": "Bob", "is_bot": False,
               "stats": {"skill": 1000, "kills": 10, "deaths": 10}, "infos": {}},
    "player": {"target_name": "player", "current_name": "Alice", "is_bot": False,
               "stats": {"skill": 1000}, "infos": {}},
    "weapon": {"target_name": "ak47", "infos": {"multiplier": 1.0}},
    "event": {"headshot": False},
    "server": {"players": 10},
    "variables": {},
}


class FormulaCreateBody(Body):
    key: str = Field(min_length=1, max_length=128, description="The config key: dotted identifiers")
    display_name: str = Field(min_length=1, max_length=FORMULA_FIELDS["display_name"])
    category: str | None = Field(None, max_length=FORMULA_FIELDS["category"])
    description: str | None = Field(None, max_length=_DESCRIPTION_MAX)
    value: str | int | float | bool


class FormulaUpdateBody(Body):
    value: str | int | float | bool | None = None
    display_name: str | None = Field(None, max_length=FORMULA_FIELDS["display_name"])
    category: str | None = Field(None, max_length=FORMULA_FIELDS["category"])
    description: str | None = Field(None, max_length=_DESCRIPTION_MAX)


class FormulaPreviewBody(Body):
    value: str | int | float | bool
    key: str | None = Field(None, max_length=128, description="The formula being edited: config.<key> reads value")
    sample: dict[str, Any] | None = Field(None, description="The context to work it out in (SAMPLE when None)")


class FormulaCopyBody(Body):
    servers: list[str] = Field(min_length=1, max_length=64, description="Short names or ids of the servers")
    overwrite: bool = Field(False, description="Replace a value the other server has set itself")


# ---- reading ---------------------------------------------------------------------------------------
def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def readers(server: Any) -> dict[str, list[dict[str, Any]]]:
    """
    Config key -> what reads it: a stat's rule on one event (or its formula / min / max), an info's, an event's
    listeners, or another config value (a formula reading a formula). Found by the `config.<key>` it is written
    with, which is how every expression and every message template reads a config value.
    """
    found: dict[str, list[dict[str, Any]]] = {}

    def scan(text: str, reader: dict[str, Any]) -> None:
        for key in sorted(set(_CONFIG_READ.findall(text))):
            entries = found.setdefault(key, [])
            if reader not in entries:
                entries.append(reader)

    for entity_type in server.entity_manager.entity_types.values():
        for kind, definitions in (("stat", entity_type.stats), ("info", entity_type.infos)):
            for definition in definitions.values():
                key = getattr(definition, "stat_key", None) or getattr(definition, "info_key", None)
                config = dict(getattr(definition, "value_config", None) or {})
                base = {"kind": kind, "entity_type": entity_type.code, "key": key,
                        "name": getattr(definition, "display_name", None) or key}
                for event_name, rule in (config.pop("events", None) or {}).items():
                    scan(_text(rule), {**base, "event": event_name})
                scan(_text(config), {**base, "event": None})
    for event in server.event_manager.events.values():
        if event.listeners:
            scan(_text(event.listeners), {"kind": "listener", "event": event.event_name})
    for key, value in server.config.merged().items():
        if isinstance(value, str):
            scan(value, {"kind": "formula", "key": key})
    return found


def _item(server: Any, key: str, own: dict[str, Any], used: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    meta = server.config.formula_of(key) or {}
    value = server.config.get(key)
    is_pack = server.config.is_game_key(key)
    item = {
        "key": key,
        "display_name": meta.get("display_name") or key,
        "category": meta.get("category") or "",
        "description": server.config.description_of(key),
        "value": value,
        "is_expression": _is_formula(value),
        "own": own.get(key),
        "pack": server.config.game_value(key) if is_pack else None,
        "is_pack": is_pack,
        # its own value, and not the pack's: an override that says what the pack says changes nothing
        "modified": is_pack and key in own and own[key] != server.config.game_value(key),
        "used_by": used.get(key, []),
    }
    group = server.config.group_of(key)
    if group is not None:
        item.update(group=group, base=server.config.base_value(key))
    return item


async def _own_rows(context: WebContext, repository: WebRepository, server: Any) -> dict[str, Any]:
    return {row["config_key"]: row["config_value"] for row in await context.run(repository.server_config_rows, server.id)}


@router.get("/{server_ref}/formulas")
async def list_formulas(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Every formula of the server with its value, where the value comes from and what reads it, and the categories."""
    own = await _own_rows(context, repository, server)
    used = readers(server)
    items = [_item(server, key, own, used) for key in server.config.formula_keys()]
    items.sort(key=lambda item: (item["category"].lower(), item["display_name"].lower(), item["key"]))
    categories = sorted({item["category"] for item in items if item["category"]}, key=str.lower)
    return {"items": items, "categories": categories, "sample": SAMPLE}


# ---- checking a value --------------------------------------------------------------------------------
def _known_names(server: Any) -> set[str]:
    names = set(RESERVED_NAMES) | set(Evaluator.NAME_CONSTANTS)
    for event in server.event_manager.events.values():
        names.update(event.roles)
    return names


def _check_value(server: Any, key: str, value: Any) -> None:
    """A number, a boolean, or an expression every name of which some rule has (a typo is refused here)."""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' is a number, true / false or an expression")
    try:
        Evaluator.check_syntax(value)
    except EvaluationError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}': {e}") from None
    names = config_formula_names(value)
    if names is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}': {value!r} is not an expression (a word alone is text): write a number, "
                            "true / false, or something to work out such as 2 if event.headshot else 1")
    unknown = sorted(names - _known_names(server))
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}' reads {', '.join(unknown)}, which no event of this server has")


def _clean_text(text: str | None) -> str | None:
    return (text or "").strip() or None


def _meta(display_name: str | None, category: str | None) -> dict[str, str]:
    try:
        meta = clean_formula({"display_name": display_name, **({"category": category} if _clean_text(category) else {})})
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    assert meta is not None
    return meta


@router.post("/{server_ref}/formulas/preview")
async def preview_formula(
    body: FormulaPreviewBody,
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
) -> dict:
    """
    What a value works out to on a sample event, before it is saved: `{"value": 7}` or `{"error": "..."}`. The
    sample is the page's (SAMPLE by default) with this server's config, the value standing in for its own key, so a
    formula that reads another one is worked out as the rule would.
    """
    sample = copy_module.deepcopy(body.sample if body.sample is not None else SAMPLE)
    for reserved in ("config", *Evaluator.NAMESPACE_FUNCTIONS):
        sample.pop(reserved, None)
    config = copy_module.deepcopy(server.config.to_context())
    if body.key:
        if not ServerConfig.valid_key(body.key):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid config key {body.key!r}")
        section = config
        *parents, last = body.key.split(".")
        for part in parents:
            if not isinstance(section.get(part), dict):
                section[part] = {}
            section = section[part]
        section[last] = body.value
    context = {**sample, "config": config}
    if not isinstance(body.value, str):
        return {"value": body.value}
    try:
        return {"value": Evaluator.evaluate(body.value, context)}
    except Exception as e:                         # noqa: BLE001 - whatever it is, it is the answer
        return {"error": str(e) or type(e).__name__}


# ---- writing -------------------------------------------------------------------------------------------
def _formula_or_404(server: Any, key: str) -> dict[str, str]:
    meta = server.config.formula_of(key)
    if meta is None or key not in server.config.merged():
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No formula '{key}'")
    return meta


@router.post("/{server_ref}/formulas", status_code=status.HTTP_201_CREATED)
async def create_formula(
    body: FormulaCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """A formula of this server's own: a new config key with its name and category. A rule reads it as config.<key>."""
    key = body.key.strip()
    if not ServerConfig.valid_key(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Invalid key {key!r}: dotted identifiers, like points.boss_kill")
    if key in server.config.merged():
        raise HTTPException(status.HTTP_409_CONFLICT, f"This server already has '{key}'")
    if server.config.is_setting(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' is one of the daemon's own settings")
    _check_value(server, key, body.value)
    meta = _meta(body.display_name, body.category)
    description = _clean_text(body.description)
    await context.run(repository.set_server_config, server.id, key, body.value, description, meta)
    server.config.set_override(key, body.value)
    server.config.set_override_description(key, description)
    server.config.set_override_formula(key, meta)
    await context.audit(viewer, "server.formula.create", f"server:{server.short_name}/{key}",
                        {"value": body.value, **meta}, client_ip(request))
    own = await _own_rows(context, repository, server)
    return _item(server, key, own, readers(server))


@router.patch("/{server_ref}/formulas/{key}")
async def update_formula(
    key: str,
    body: FormulaUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Change a formula. Its value, for any formula: an override of this server (a pack's formula then reads
    *modified*, and Reset takes it back). Its name, category and description only for a formula of this server's
    own: a pack's come from its pack.
    """
    meta = _formula_or_404(server, key)
    fields = body.model_dump(exclude_unset=True)
    renaming = {"display_name", "category", "description"} & set(fields)
    if renaming and server.config.is_game_key(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}' is its pack's: its name, category and description come from the pack")
    if "value" in fields:
        if body.value is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "a value is required: Reset takes a pack's back")
        _check_value(server, key, body.value)
        _check_kind(server, key, server.config.get(key), body.value)
    changed: dict[str, Any] = {}
    if "value" in fields:
        await context.run(repository.set_server_config, server.id, key, body.value)
        server.config.set_override(key, body.value)
        changed["value"] = body.value
    if {"display_name", "category"} & set(fields):
        new_meta = _meta(fields.get("display_name", meta.get("display_name")),
                         fields.get("category", meta.get("category")))
        await context.run(repository.set_server_config_formula, server.id, key, new_meta)
        server.config.set_override_formula(key, new_meta)
        changed.update(new_meta)
    if "description" in fields:
        description = _clean_text(body.description)
        await context.run(repository.set_server_config_description, server.id, key, description)
        server.config.set_override_description(key, description)
        changed["description"] = description
    await context.audit(viewer, "server.formula.update", f"server:{server.short_name}/{key}", changed,
                        client_ip(request))
    own = await _own_rows(context, repository, server)
    return _item(server, key, own, readers(server))


@router.post("/{server_ref}/formulas/{key}/reset")
async def reset_formula(
    key: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """A pack's formula back to its pack's value: this server's override of it is removed."""
    _formula_or_404(server, key)
    if not server.config.is_game_key(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' is this server's own: there is no pack value")
    own = await _own_rows(context, repository, server)
    if key not in own:
        raise HTTPException(status.HTTP_409_CONFLICT, f"'{key}' already has its pack's value")
    await context.run(repository.delete_server_config, server.id, key)
    server.config.clear_override(key)
    await context.audit(viewer, "server.formula.reset", f"server:{server.short_name}/{key}",
                        {"was": own[key], "pack": server.config.game_value(key)}, client_ip(request))
    own.pop(key, None)
    return _item(server, key, own, readers(server))


@router.delete("/{server_ref}/formulas/{key}")
async def delete_formula(
    key: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """A formula of this server's own, unless something still reads it (a rule would fail on every event)."""
    _formula_or_404(server, key)
    if server.config.is_game_key(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}' is its pack's and its rules read it: reset it instead")
    used = [reader for reader in readers(server).get(key, [])
            if not (reader["kind"] == "formula" and reader["key"] == key)]
    if used:
        names = ", ".join(_reader_label(reader) for reader in used[:5])
        raise HTTPException(status.HTTP_409_CONFLICT, f"'{key}' is still read by {names}: change those first")
    value = server.config.get(key)
    await context.run(repository.delete_server_config, server.id, key)
    server.config.clear_override(key)
    await context.audit(viewer, "server.formula.delete", f"server:{server.short_name}/{key}", {"value": value},
                        client_ip(request))
    return {"success": True, "key": key}


def _reader_label(reader: dict[str, Any]) -> str:
    if reader["kind"] == "formula":
        return f"the formula {reader['key']}"
    if reader["kind"] == "listener":
        return f"the listeners of {reader['event']}"
    where = f" on {reader['event']}" if reader.get("event") else ""
    return f"the {reader['kind']} {reader['entity_type']}.{reader['key']}{where}"


@router.post("/{server_ref}/formulas/{key}/copy")
async def copy_formula(
    key: str,
    body: FormulaCopyBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    This server's value of one formula onto other servers, as their own override (with its name, category and
    description when it is one of this server's own). A server that already set it keeps its value unless
    `overwrite`. Each is applied to the running server at once.
    """
    meta = _formula_or_404(server, key)
    value = server.config.get(key)
    own_formula = not server.config.is_game_key(key)
    description = server.config.description_of(key) if own_formula else None
    copied: list[str] = []
    kept: list[str] = []
    for reference in dict.fromkeys(body.servers):
        target = context.find_server(reference)
        if target is None or not context.server_visible(target, viewer.can(perms.PERM_HIDDEN_VIEW)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No server '{reference}'")
        if target.id == server.id:
            continue
        theirs = await _own_rows(context, repository, target)
        if key in theirs and not body.overwrite:
            kept.append(target.short_name)
            continue
        if key in target.config.merged():
            _check_kind(target, key, target.config.get(key), value)
        await context.run(repository.set_server_config, target.id, key, value, description,
                          meta if own_formula else None)
        target.config.set_override(key, value)
        if own_formula:
            target.config.set_override_description(key, description)
            target.config.set_override_formula(key, meta)
        copied.append(target.short_name)
    await context.audit(viewer, "server.formula.copy", f"server:{server.short_name}/{key}",
                        {"value": value, "copied": copied, "kept": kept}, client_ip(request))
    return {"success": True, "copied": copied, "kept": kept}
