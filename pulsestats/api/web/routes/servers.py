"""
api/web/routes/servers.py

A server's own pages: its live status, its schema (entity types, stat/info definitions, event types), its
configuration and its schedules.

`{server_ref}` accepts the id or the short_name, so `/api/servers/css1` and `/api/servers/3` are the same server.
Everything structural comes from `server.entity_manager` / `server.event_manager` / `server.period_manager`; the
only queries are the entity counts (`entities_count`), the config rows and the schedules.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    client_ip,
    get_context,
    get_entity_type,
    get_server,
    get_viewer,
    require,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web import packs
from pulsestats.api.web.schemas import (
    ApplyPackBody,
    ConfigCopyBody,
    SCHEDULE_REQUIRED,
    ScheduleCreateBody,
    ScheduleUpdateBody,
    ServerConfigUpdateBody,
    check_schedule,
)
from pulsestats.api.web.security import new_server_token
from pulsestats.api.web.serializers import schedule_row
from pulsestats.server.ServerConfig import ServerConfig

router = APIRouter(prefix="/api/servers", tags=["servers"])


@router.get("")
async def list_servers(
    game: str | None = Query(None, description="Only the servers of this game (short_name or id)"),
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_VIEW)),
) -> dict:
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    servers = context.servers(include_hidden)
    if game:
        game_object = context.find_game(game)
        if game_object is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{game}'")
        servers = [server for server in servers if server.game.id == game_object.id]
    return {"items": [ser.server_summary(server) for server in servers]}


@router.get("/{server_ref}")
async def get_server_detail(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    payload = ser.server_detail(server, include_hidden)

    types = {entity_type["id"]: entity_type for entity_type in payload["entity_types"]}
    counts = await context.run(repository.count_entities_by_type, list(types))
    for type_id, count in counts.items():
        if type_id in types:
            types[type_id]["entities_count"] = count

    player_type = server.entity_manager.player_entity_type
    # COUNT(*) over the events and sessions tables: computed at most once a minute per server, not per page view
    payload["totals"] = await context.cached(("server_totals", server.id), 60.0, repository.server_totals, server.id,
                                             player_type.id if player_type else None)
    return payload


@router.get("/{server_ref}/entity-types")
async def list_entity_types(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Every entity type of the server (players, maps, weapons, teams, countries, the server itself...), each with how
    many stats/infos it defines and how many entities it has. This is the menu of the server's pages.
    """
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    types = ser.sorted_types(server, include_hidden)
    counts = await context.run(repository.count_entities_by_type, [entity_type.id for entity_type in types])
    return {"items": [ser.entity_type_summary(entity_type, counts.get(entity_type.id, 0), server)
                      for entity_type in types]}


@router.get("/{server_ref}/entity-types/{code}")
async def get_entity_type_detail(
    code: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    entity_type = get_entity_type(server, code, viewer)
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    counts = await context.run(repository.count_entities_by_type, [entity_type.id])
    payload = ser.entity_type_detail(entity_type, counts.get(entity_type.id, 0), include_hidden, server)
    main = server.main_stat(entity_type)
    payload["default_leaderboard_stat"] = main.stat_key if main else None
    return payload


@router.get("/{server_ref}/event-types")
async def list_event_types(
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
) -> dict:
    events = sorted(server.event_manager.events.values(), key=lambda event: event.event_name)
    return {"items": [ser.event_type(event) for event in events]}


# ======================================================================================
# Configuration (pulsestats_servers_config)
# ======================================================================================
@router.get("/{server_ref}/config")
async def get_config(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    # the plugin's settings are operator data (and what the editor edits), not a public stats page
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The effective configuration and where each value comes from: an override row, the
    `ServerConfig_Default.*` settings, or a default a plugin registered.
    """
    overrides = {row["config_key"]: row["config_value"] for row in
                 await context.run(repository.server_config_rows, server.id)}
    merged = server.config.merged()
    defaults = dict(context.config.get("ServerConfig_Default", {}) or {})
    items = []
    for key in sorted(merged):
        source = "override" if key in overrides else ("default" if key in defaults else
                                                      (server.config.source_of(key) or "plugin"))
        items.append({"key": key, "value": merged[key], "source": source,
                      "override": overrides.get(key), "default": defaults.get(key)})
    return {"items": items, "overrides": overrides}


@router.put("/{server_ref}/config")
async def update_config(
    body: ServerConfigUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Set or remove config overrides. A `null` value removes the override (back to the default). The change is
    applied to the running server too, so rules reading `config.*` use it immediately — no restart.
    """
    invalid = [key for key in body.values if not ServerConfig.valid_key(key)]
    if invalid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid config keys: {', '.join(invalid)}")

    # validate everything first: one bad value and nothing is written (no half-applied change)
    merged = server.config.merged()
    for key, value in body.values.items():
        if value is None:
            continue
        if not isinstance(value, (str, int, float, bool)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' must be a string, number or boolean")
        current = merged.get(key)
        if current is not None and not _same_kind(current, value):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{key}' is a {_kind(current)}, not a {_kind(value)} ({value!r})")

    changed: dict[str, Any] = {}
    for key, value in body.values.items():
        if value is None:
            await context.run(repository.delete_server_config, server.id, key)
            server.config.clear_override(key)
        else:
            await context.run(repository.set_server_config, server.id, key, value)
            server.config.set_override(key, value)
        changed[key] = value
    await context.audit(viewer, "server.config", f"server:{server.short_name}", changed, client_ip(request))
    return {"success": True, "changed": changed}


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    return "number" if isinstance(value, (int, float)) else "string"


def _same_kind(current: Any, value: Any) -> bool:
    """A boolean stays a boolean ("false" as a string is truthy), a number a number; int and float mix freely."""
    return _kind(current) == _kind(value)


@router.post("/{server_ref}/config/copy")
async def copy_config(
    body: ConfigCopyBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Copy another server's config overrides onto this one (issue #170).

    Setting up a second server of the same game meant reading one Config page and retyping it into the other,
    which is where a typo in a point value comes from. Only the OVERRIDES are copied - the rows somebody set
    on the source - because the defaults are already shared: copying the merged values would turn every
    inherited default into an override here and freeze it against later changes.

    By default a key this server has already set is left alone, so the copy adds what is missing rather than
    undoing a deliberate local choice; `overwrite` takes the source's value for those too. The running server
    is updated in the same request, like the editor.
    """
    source = context.find_server(body.source)
    if source is None or (source.hidden and not viewer.can(perms.PERM_HIDDEN_VIEW)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No server '{body.source}'")
    if source.id == server.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "that is this server")

    theirs = {row["config_key"]: row["config_value"] for row in
              await context.run(repository.server_config_rows, source.id)}
    mine = {row["config_key"] for row in await context.run(repository.server_config_rows, server.id)}
    if not theirs:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"[{source.short_name}] has no config of its own to copy")

    copied: dict[str, Any] = {}
    skipped: list[str] = []
    for key, value in sorted(theirs.items()):
        if not ServerConfig.valid_key(key):
            continue                                  # a row older than the key rules: not ours to spread
        if key in mine and not body.overwrite:
            skipped.append(key)
            continue
        await context.run(repository.set_server_config, server.id, key, value)
        server.config.set_override(key, value)
        copied[key] = value
    await context.audit(viewer, "server.config.copy", f"server:{server.short_name}",
                        {"from": source.short_name, "copied": sorted(copied), "skipped": skipped},
                        client_ip(request))
    return {"success": True, "source": source.short_name, "copied": copied, "skipped": skipped}


@router.get("/{server_ref}/packs")
async def list_packs(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """The pack files in `games/`, which is what `POST .../apply-pack` can load (issue #170)."""
    return {"items": packs.available()}


@router.post("/{server_ref}/apply-pack")
async def apply_pack(
    body: ApplyPackBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Load a game pack from `games/` into this server (issue #170).

    A new server starts with only the built-in types, and giving it a schema meant either connecting a game
    plugin that registers its own pack or running `tools/clone_defaults.sql` by hand. This is the third way,
    from the panel.

    It REGISTERS rather than replaces, which is exactly what a plugin's own bundle does on every connect: a
    definition that already exists is updated, one that does not is added, and nothing is deleted. So applying
    a pack twice is the same as applying it once, and applying it to a server that already has a schema does
    not throw away stats - the values stay with the definitions.

    What it covers: entity types, infos, stats, events (`apply_schema_bundle`), then the pack's period types,
    award definitions and its named entities, and its `server_config`: those are the GAME's defaults
    (`pulsestats_servers_config_defaults`, read by every server of the game), not this server's overrides -
    writing them as overrides would freeze them (the same reason `config/copy` only copies overrides).
    """
    try:
        bundle = packs.load(body.pack)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No pack '{body.pack}' in games/") from None
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None

    counts, errors = await server.apply_schema_bundle(bundle)
    extra, more_errors = await packs.apply_rest(context, repository, server, bundle)
    counts.update(extra)
    errors += more_errors

    await context.audit(viewer, "server.apply_pack", f"server:{server.short_name}",
                        {"pack": body.pack, "counts": counts, "errors": len(errors)}, client_ip(request))
    return {"success": not errors, "pack": body.pack, "counts": counts, "errors": errors,
            "note": "the pack's server_config is stored as the defaults of the game (every server of it reads "
                    "them); a server's own overrides still win"}


@router.post("/{server_ref}/token")
async def rotate_token(
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Generate a new token for the game server. It is returned ONCE (only its SHA-256 is stored): put it in the
    plugin's `sm_pulsestats_token`. The running connection keeps working until it reconnects.
    """
    token, token_hash = new_server_token()
    await context.run(repository.set_server_token, server.id, token_hash)
    # re-key the manager's token index, so the next handshake accepts the new token (and only it) without a restart
    context.handler.server_manager.set_token_hash(server, token_hash)
    await context.audit(viewer, "server.token", f"server:{server.short_name}", ip=client_ip(request))
    return {"token": token, "note": "Shown once. Set it as sm_pulsestats_token on the game server."}


# ======================================================================================
# Schedules (pulsestats_schedules)
# ======================================================================================
@router.get("/{server_ref}/schedules")
async def list_schedules(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    rows = await context.run(repository.list_schedules, server.id)
    return {"items": [schedule_row(row) for row in rows],
            "check_interval_seconds": context.config.get("ScheduleCheckIntervalSeconds")}


@router.post("/{server_ref}/schedules", status_code=status.HTTP_201_CREATED)
async def create_schedule(
    body: ScheduleCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    get_entity_type(server, body.entity_type)      # 404 for a type this server does not have
    await _assert_schedule_name_free(context, repository, server.id, body.name)
    schedule_id = await context.run(repository.create_schedule, server.id, **body.model_dump())
    await context.audit(viewer, "schedule.create", f"server:{server.short_name}/{body.name}",
                        body.model_dump(), client_ip(request))
    row = await context.run(repository.get_schedule, schedule_id, server.id)
    return schedule_row(row) if row else {"id": schedule_id}


@router.patch("/{server_ref}/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: int,
    body: ScheduleUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_schedule, schedule_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such schedule")
    fields = body.model_dump(exclude_unset=True)
    nulls = [key for key in SCHEDULE_REQUIRED if key in fields and fields[key] is None]
    if nulls:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"These fields cannot be null: {', '.join(nulls)}")
    if fields.get("entity_type"):
        get_entity_type(server, fields["entity_type"])
    if "name" in fields and fields["name"] != row["name"]:
        await _assert_schedule_name_free(context, repository, server.id, fields["name"])
    try:
        check_schedule(fields.get("action", row["action"]), fields.get("older_than_days", row["older_than_days"]))
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    await context.run(repository.update_schedule, schedule_id, **fields)
    await context.audit(viewer, "schedule.update", f"server:{server.short_name}/{row['name']}", fields,
                        client_ip(request))
    updated = await context.run(repository.get_schedule, schedule_id, server.id)
    return schedule_row(updated) if updated else {"id": schedule_id}


async def _assert_schedule_name_free(context: WebContext, repository: WebRepository, server_id: int,
                                     name: str) -> None:
    """uq_schedule_name: a clear 409 instead of the IntegrityError (500) of the INSERT/UPDATE."""
    rows = await context.run(repository.list_schedules, server_id)
    if any(row["name"] == name for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A schedule named '{name}' already exists")


@router.delete("/{server_ref}/schedules/{schedule_id}")
async def delete_schedule(
    schedule_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_schedule, schedule_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such schedule")
    await context.run(repository.delete_schedule, schedule_id)
    await context.audit(viewer, "schedule.delete", f"server:{server.short_name}/{row['name']}", ip=client_ip(request))
    return {"success": True}


@router.post("/{server_ref}/schedules/run")
async def run_due_schedules(
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_MANAGE)),
) -> dict:
    """Run every schedule of this server that is due now, instead of waiting for the next check."""
    await server.schedule_manager.run_due()
    await context.audit(viewer, "schedule.run", f"server:{server.short_name}", ip=client_ip(request))
    return {"success": True}
