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
* **copy** sends one formula to other servers.
"""
from __future__ import annotations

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
from pulsestats.resolvers.Evaluator import (
    EvaluationError, Evaluator, check_config_branches, config_branches, config_formula_names, config_value_names,
    ternary_to_branches,
)
from pulsestats.resolvers.ValueResolver import TEMPLATE_TOKEN, is_color_token
from pulsestats.server.ServerConfig import FORMULA_FIELDS, NOTIFICATION, ServerConfig, clean_formula, kind_of

router = APIRouter(prefix="/api/servers", tags=["formulas"])

# `config.skill.player_death.attacker` in a rule, a listener, a message or another formula
_CONFIG_READ = re.compile(r"\bconfig\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)")
_DESCRIPTION_MAX = 255
# a rule's notification naming its message: {"key": "notify.skill.player_death.attacker"}
_MESSAGE_KEY = re.compile(r'"key": "([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"')



class FormulaCreateBody(Body):
    key: str = Field(min_length=1, max_length=128, description="The config key: dotted identifiers")
    display_name: str = Field(min_length=1, max_length=FORMULA_FIELDS["display_name"])
    category: str | None = Field(None, max_length=FORMULA_FIELDS["category"])
    description: str | None = Field(None, max_length=_DESCRIPTION_MAX)
    value: str | int | float | bool | list[dict[str, Any]]


class FormulaUpdateBody(Body):
    value: str | int | float | bool | list[dict[str, Any]] | None = None
    display_name: str | None = Field(None, max_length=FORMULA_FIELDS["display_name"])
    category: str | None = Field(None, max_length=FORMULA_FIELDS["category"])
    description: str | None = Field(None, max_length=_DESCRIPTION_MAX)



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
        # `config.<key>` in an expression or a template, and a notification's {"key": "<key>"} (the Notifications page)
        for key in sorted(set(_CONFIG_READ.findall(text)) | set(_MESSAGE_KEY.findall(text))):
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
        if isinstance(value, (str, list)):
            scan(value if isinstance(value, str) else _text(value), {"kind": "formula", "key": key})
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
        "kind": kind_of(meta),
        "is_expression": _is_formula(value) and kind_of(meta) != NOTIFICATION,
        # if / elif / else branches: [{"if": ..., "then": ...}, {"elif": ...}, {"else": ...}]
        "is_branches": isinstance(value, list) and config_value_names(value) is not None,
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


# ---- checking a value --------------------------------------------------------------------------------
def _known_names(server: Any) -> set[str]:
    names = set(RESERVED_NAMES) | set(Evaluator.NAME_CONSTANTS)
    for event in server.event_manager.events.values():
        names.update(event.roles)
    return names


def _check_message(server: Any, key: str, value: Any) -> None:
    """
    A notification's value: a chat message (a template: "{olive}{attacker.current_name}{default} got..."), or if /
    elif / else branches of messages. Each {token} that is not a color tag must parse, and the names the
    conditions read must be ones some event has.
    """
    texts: list[Any]
    if isinstance(value, list):
        try:
            check_config_branches(value, text=True)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}': {e}") from None
        _check_names(server, key, config_value_names(value) or frozenset())
        texts = [then for _condition, then in (config_branches(value) or [])]
    elif isinstance(value, str):
        if len(value) > 1024:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}': a message is at most 1024 characters")
        texts = [value]
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' is a message: a text, or branches of texts")
    for text in texts:
        for token in TEMPLATE_TOKEN.findall(text if isinstance(text, str) else ""):
            if is_color_token(token):
                continue
            try:
                Evaluator.check_syntax(token)
            except EvaluationError as e:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}': {{{token}}} {e}") from None


def _check_value(server: Any, key: str, value: Any, kind: str = "formula") -> None:
    if kind == NOTIFICATION:
        _check_message(server, key, value)
        return
    """
    A number, a boolean, an expression, or if / elif / else branches of them; every name it reads is one some rule
    has (a typo is refused here).
    """
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return
    if isinstance(value, list):
        try:
            check_config_branches(value)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}': {e}") from None
        _check_names(server, key, config_value_names(value) or frozenset())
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
    _check_names(server, key, names)


def _check_names(server: Any, key: str, names: frozenset[str]) -> None:
    unknown = sorted(names - _known_names(server))
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}' reads {', '.join(unknown)}, which no event of this server has")


def _clean_text(text: str | None) -> str | None:
    return (text or "").strip() or None


def _meta(display_name: str | None, category: str | None, kind: str = "formula") -> dict[str, str]:
    try:
        meta = clean_formula({"display_name": display_name, **({"category": category} if _clean_text(category) else {}),
                              **({"kind": NOTIFICATION} if kind == NOTIFICATION else {})})
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    assert meta is not None
    return meta




# ---- writing -------------------------------------------------------------------------------------------
def _formula_or_404(server: Any, key: str, kind: str = "formula") -> dict[str, str]:
    meta = server.config.formula_of(key)
    if meta is None or key not in server.config.merged() or kind_of(meta) != kind:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {'notification' if kind == NOTIFICATION else 'formula'} '{key}'")
    return meta


def _reader_label(reader: dict[str, Any]) -> str:
    if reader["kind"] == "formula":
        return f"the formula {reader['key']}"
    if reader["kind"] == "listener":
        return f"the listeners of {reader['event']}"
    where = f" on {reader['event']}" if reader.get("event") else ""
    return f"the {reader['kind']} {reader['entity_type']}.{reader['key']}{where}"




def _register(path: str, kind: str) -> None:
    """The routes of one kind of named config key: the formulas (/formulas) or the notifications (/notifications)."""
    @router.get(f"/{{server_ref}}/{path}")
    async def list_formulas(
        context: WebContext = Depends(get_context),
        server: Any = Depends(get_server),
        viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
        repository: WebRepository = Depends(web_repository),
    ) -> dict:
        """Every formula of the server with its value, where the value comes from and what reads it, and the categories."""
        own = await _own_rows(context, repository, server)
        used = readers(server)
        items = [_item(server, key, own, used) for key in server.config.formula_keys()
                 if kind_of(server.config.formula_of(key)) == kind]
        items.sort(key=lambda item: (item["category"].lower(), item["display_name"].lower(), item["key"]))
        categories = sorted({item["category"] for item in items if item["category"]}, key=str.lower)
        return {"items": items, "categories": categories}


    @router.post(f"/{{server_ref}}/{path}", status_code=status.HTTP_201_CREATED)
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
        # a one-line `a if b else c` is kept as the if / elif / else branches it is
        if kind != NOTIFICATION:
            body.value = ternary_to_branches(body.value) or body.value
        _check_value(server, key, body.value, kind)
        meta = _meta(body.display_name, body.category, kind)
        description = _clean_text(body.description)
        await context.run(repository.set_server_config, server.id, key, body.value, description, meta)
        server.config.set_override(key, body.value)
        server.config.set_override_description(key, description)
        server.config.set_override_formula(key, meta)
        await context.audit(viewer, "server.formula.create", f"server:{server.short_name}/{key}",
                            {"value": body.value, **meta}, client_ip(request))
        own = await _own_rows(context, repository, server)
        return _item(server, key, own, readers(server))


    @router.patch(f"/{{server_ref}}/{path}/{{key}}")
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
        meta = _formula_or_404(server, key, kind)
        fields = body.model_dump(exclude_unset=True)
        renaming = {"display_name", "category", "description"} & set(fields)
        if renaming and server.config.is_game_key(key):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{key}' is its pack's: its name, category and description come from the pack")
        if "value" in fields:
            if body.value is None:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "a value is required: Reset takes a pack's back")
            # a one-line `a if b else c` is kept as the if / elif / else branches it is
            if kind != NOTIFICATION:
                body.value = ternary_to_branches(body.value) or body.value
            _check_value(server, key, body.value, kind)
            _check_kind(server, key, server.config.get(key), body.value)
        changed: dict[str, Any] = {}
        if "value" in fields:
            await context.run(repository.set_server_config, server.id, key, body.value)
            server.config.set_override(key, body.value)
            changed["value"] = body.value
        if {"display_name", "category"} & set(fields):
            new_meta = _meta(fields.get("display_name", meta.get("display_name")),
                             fields.get("category", meta.get("category")), kind)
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


    @router.post(f"/{{server_ref}}/{path}/{{key}}/reset")
    async def reset_formula(
        key: str,
        request: Request,
        context: WebContext = Depends(get_context),
        server: Any = Depends(get_server),
        viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
        repository: WebRepository = Depends(web_repository),
    ) -> dict:
        """A pack's formula back to its pack's value: this server's override of it is removed."""
        _formula_or_404(server, key, kind)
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


    @router.delete(f"/{{server_ref}}/{path}/{{key}}")
    async def delete_formula(
        key: str,
        request: Request,
        context: WebContext = Depends(get_context),
        server: Any = Depends(get_server),
        viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
        repository: WebRepository = Depends(web_repository),
    ) -> dict:
        """A formula of this server's own, unless something still reads it (a rule would fail on every event)."""
        _formula_or_404(server, key, kind)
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


    @router.post(f"/{{server_ref}}/{path}/{{key}}/copy")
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
        meta = _formula_or_404(server, key, kind)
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



_register("formulas", "formula")
_register("notifications", NOTIFICATION)
