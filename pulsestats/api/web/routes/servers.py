"""
api/web/routes/servers.py

A server's own pages: its live status, its schema (entity types, stat/info definitions, event types), its
configuration, its schedules and its countdowns.

`{server_ref}` accepts the id or the short_name, so `/api/servers/css1` and `/api/servers/3` are the same server.
Everything structural comes from `server.entity_manager` / `server.event_manager` / `server.period_manager`; the
only queries are the entity counts (`entities_count`), the config rows and the schedules.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import countdowns as cd
from pulsestats.api.web import listings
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
    restricted_allowed,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.player.PlayerManager import UNVALIDATED_MODES
from pulsestats.api.web import packs
from pulsestats.api.web.schemas import (
    ApplyPackBody,
    PackGenerateBody,
    COUNTDOWN_REQUIRED,
    CONFIG_GROUP_REQUIRED,
    ConfigCopyBody,
    ConfigGroupCreateBody,
    ConfigGroupUpdateBody,
    CountdownCreateBody,
    CountdownUpdateBody,
    SCHEDULE_REQUIRED,
    ScheduleActionBody,
    ScheduleCreateBody,
    ScheduleUpdateBody,
    ServerConfigUpdateBody,
    check_countdown,
    check_schedule,
)
from pulsestats.api.web.security import new_server_token
from pulsestats.api.web.serializers import config_group_row, countdown_row, countdown_target, schedule_row
from pulsestats.entity.sections import unsectioned
from pulsestats.resolvers.Evaluator import config_value_names
from pulsestats.server.ConfigGroups import CONFIG_GROUP_CHECK_SECONDS, check_group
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
        if game_object is None or (game_object.hidden and not include_hidden):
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
    payload = ser.server_detail(server, include_hidden, restricted_allowed(viewer))

    types = {entity_type["id"]: entity_type for entity_type in payload["entity_types"]}
    counts = await listings.type_counts(context, repository, server,
                                        [one for one in server.entity_manager.entity_types.values() if one.id in types])
    for type_id, count in counts.items():
        if type_id in types:
            types[type_id]["entities_count"] = count

    player_type = server.entity_manager.player_entity_type
    # COUNT(*) over the events and sessions tables: computed once a minute per server, not per page view, and in
    # the background once there is one to answer with (seconds on millions of events)
    payload["totals"] = await context.refreshed(("server_totals", server.id), 60.0, repository.server_totals, server.id,
                                                player_type.id if player_type else None)
    if server.entity is not None:
        # the infos that name an entity (the next map) say which, so the page links to it
        await listings.name_entity_infos(context, repository, server, server.entity.type,
                                         payload["entity"].get("infos") or [],
                                         viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE))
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
    types = ser.sorted_types(server, include_hidden, restricted_allowed(viewer))
    counts = await listings.type_counts(context, repository, server, types)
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
    counts = await listings.type_counts(context, repository, server, [entity_type])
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
    `ServerConfig_Default.*` settings, or a default a plugin registered. Each key says what it is for when
    something does (#499): its game's pack, the plugin that registered it, or the daemon for its own switches.
    """
    overrides = {row["config_key"]: row["config_value"] for row in
                 await context.run(repository.server_config_rows, server.id)}
    merged = server.config.merged()
    defaults = dict(context.config.get("ServerConfig_Default", {}) or {})
    items = []
    for key in sorted(merged):
        source = "override" if key in overrides else ("default" if key in defaults else
                                                      (server.config.source_of(key) or "plugin"))
        group = server.config.group_of(key)
        if group is not None:
            # a config group that is on sets it now: what the server goes back to is `base`
            source = "group"
        takes_formula = not server.config.is_setting(key)
        item = {"key": key, "value": merged[key], "source": source,
                "override": overrides.get(key), "default": defaults.get(key),
                "description": server.config.description_of(key),
                "takes_formula": takes_formula, "is_formula": takes_formula and _is_formula(merged[key]),
                # a formula is edited on the Formulas page, under this name, and not listed with the config values
                "formula_name": (server.config.formula_of(key) or {}).get("display_name")}
        if group is not None:
            base = server.config.base_value(key)
            item.update(group=group, base=base, base_is_formula=takes_formula and _is_formula(base))
        items.append(item)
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

    `descriptions` says what a key of this server's own is for (the panel's "Add a key"): it is stored with the
    override, so a key that has none here, or loses it in this request, cannot be described.
    """
    invalid = [key for key in {**body.values, **body.descriptions} if not ServerConfig.valid_key(key)]
    if invalid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid config keys: {', '.join(invalid)}")

    # validate everything first: one bad value and nothing is written (no half-applied change)
    merged = server.config.merged()
    for key, value in body.values.items():
        if value is None:
            continue
        if not isinstance(value, (str, int, float, bool)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{key}' must be a string, number or boolean")
        _check_kind(server, key, merged.get(key), value)
        if key == "UnvalidatedPlayers" and (isinstance(value, bool) or value not in UNVALIDATED_MODES):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "'UnvalidatedPlayers' is 0, 1, 2 or 3")

    owned = {row["config_key"] for row in await context.run(repository.server_config_rows, server.id)}
    owned = (owned | {key for key, value in body.values.items() if value is not None}) - \
        {key for key, value in body.values.items() if value is None}
    for key, text in body.descriptions.items():
        if key not in owned:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{key}' has no value of this server's own to describe: set one first")
        if text is not None and (not isinstance(text, str) or len(text.strip()) > 255):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"the description of '{key}' is over 255 characters")
    descriptions = {key: (text or "").strip() or None for key, text in body.descriptions.items()}

    changed: dict[str, Any] = {}
    for key, value in body.values.items():
        if value is None:
            await context.run(repository.delete_server_config, server.id, key)
            server.config.clear_override(key)
        else:
            await context.run(repository.set_server_config, server.id, key, value, descriptions.get(key))
            server.config.set_override(key, value)
        changed[key] = value
    for key, text in descriptions.items():
        await context.run(repository.set_server_config_description, server.id, key, text)
        server.config.set_override_description(key, text)
    # MinPlayers / IncludeBots* decide whether the game plugins bother sending their point events (#254):
    # the running server has the new value now, so its plugin hears about it now too.
    await server.notify_counting()
    audited = {**changed, **({"descriptions": descriptions} if descriptions else {})}
    await context.audit(viewer, "server.config", f"server:{server.short_name}", audited, client_ip(request))
    return {"success": True, "changed": changed, "descriptions": descriptions}


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    return "number" if isinstance(value, (int, float)) else "string"


def _is_formula(value: Any) -> bool:
    """An expression, or if / elif / else branches: a value worked out on each event, not the value itself."""
    return config_value_names(value) is not None


def _is_number_or_boolean_text(value: Any) -> bool:
    """`"5"` or `"true"`: text that was meant as the value itself."""
    if not isinstance(value, str):
        return False
    try:
        float(value)
    except ValueError:
        return value.strip().lower() in ("true", "false")
    return True


def _check_kind(server: Any, key: str, current: Any, value: Any) -> None:
    """
    A boolean stays a boolean ("false" as a string is truthy), a number a number; int and float mix freely.

    A config formula (#294, `"10 if server.current_map.infos.level > 1 else 5"`) is the number or the boolean it
    works out to, so either may replace the other - except in a setting the daemon reads itself (`MinPlayers`...),
    which is never evaluated, so it keeps its kind. Text may replace a formula too (`"Top-Killer"` reads as one), but
    not `"5"`: it stays text, and a rule that adds it to a number fails on every event.
    """
    if current is None:
        return
    if not server.config.is_setting(key) and (_is_formula(current) or _is_formula(value)):
        if not _is_formula(value) and _is_number_or_boolean_text(value):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{key}' is a formula: {value!r} is text, send the number or the boolean itself")
        return
    if _kind(current) != _kind(value):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{key}' is a {_kind(current)}, not a {_kind(value)} ({value!r})")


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
    if source is None or not context.server_visible(source, viewer.can(perms.PERM_HIDDEN_VIEW)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No server '{body.source}'")
    if source.id == server.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "that is this server")

    their_rows = await context.run(repository.server_config_rows, source.id)
    theirs = {row["config_key"]: row["config_value"] for row in their_rows}
    # what a key is for travels with it
    their_descriptions = {row["config_key"]: row.get("description") for row in their_rows if row.get("description")}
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
        await context.run(repository.set_server_config, server.id, key, value, their_descriptions.get(key))
        server.config.set_override(key, value)
        if their_descriptions.get(key):
            server.config.set_override_description(key, their_descriptions[key])
        copied[key] = value
    await server.notify_counting()                        # the copy may have changed MinPlayers too (#254)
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
        counts, errors = await packs.apply(context, repository, server, body.pack)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No pack '{body.pack}' in games/") from None
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None

    await context.audit(viewer, "server.apply_pack", f"server:{server.short_name}",
                        {"pack": body.pack, "counts": counts, "errors": len(errors)}, client_ip(request))
    # a stat or info with no category of its type is shown in General: said, not refused (entity/sections.py)
    loose = unsectioned(server.entity_manager.entity_types.values(), server.main_stat)
    warnings = [f"{len(loose)} stat(s) / info(s) have no category of their type and are shown in General: "
                f"{', '.join(loose[:12])}{' ...' if len(loose) > 12 else ''}"] if loose else []
    return {"success": not errors, "pack": body.pack, "counts": counts, "errors": errors, "warnings": warnings,
            "note": "the pack's server_config is stored as the defaults of the game (every server of it reads "
                    "them); a server's own overrides still win"}


@router.post("/{server_ref}/packs/generate")
async def generate_pack(
    body: PackGenerateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    A game pack made of everything this server has (#293): its schema, periods, awards, the entities of
    `entity_types` and the config its rules read (see `packs.generate`). Answered as JSON, which the panel offers
    as a download; with a `name` it is also saved with the custom packs, where *Load a pack* gives it to another
    server.
    """
    try:
        content = await packs.generate(context, repository, server, body.entity_types, body.description)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    answer: dict[str, Any] = {"success": True, "pack": None, "content": content, "counts": packs.counts_of(content),
                              "entity_types": packs.default_entity_types(server) if body.entity_types is None
                              else body.entity_types}
    if body.name:
        try:
            if body.overwrite and packs.exists(body.name):
                written = packs.save(body.name, content)
            else:
                written = packs.create(body.name, content)
        except packs.PackExists as e:
            raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
        except (OSError, ValueError) as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        answer.update(pack=written["pack"], problems=written["problems"], broken_children=written["broken_children"])
    else:
        answer["problems"] = packs.problems_of(content)
    await context.audit(viewer, "server.generate_pack", f"server:{server.short_name}",
                        {"pack": answer["pack"], "counts": answer["counts"]}, client_ip(request))
    return answer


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
    plugin's `sm_pulsestats_token`. A game server connected with the old token is disconnected: a leaked token
    must not keep its connection, and the plugin gets back in once it has the new one.
    """
    token, token_hash = new_server_token()
    await context.run(repository.set_server_token, server.id, token_hash)
    # re-key the manager's token index, so the next handshake accepts the new token (and only it) without a restart
    context.handler.server_manager.set_token_hash(server, token_hash)
    await context.handler.server_manager.drop_connection(server, "its token was replaced")
    await context.audit(viewer, "server.token", f"server:{server.short_name}", ip=client_ip(request))
    return {"token": token, "note": "Shown once. Set it as sm_pulsestats_token on the game server."}


# ======================================================================================
# Config groups (pulsestats_config_groups, server/ConfigGroups.py)
# ======================================================================================
@router.get("/{server_ref}/config-groups")
async def list_config_groups(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """The server's config groups, each saying whether it is on right now, and how often that is checked."""
    rows = await context.run(repository.list_config_groups, server.id)
    active = set(server.config_groups.names())
    return {"items": [config_group_row(row, row["name"] in active) for row in rows],
            "active": sorted(active), "check_interval_seconds": CONFIG_GROUP_CHECK_SECONDS}


def _check_group_values(server: Any, values: dict[str, Any]) -> None:
    """
    The keys a group sets are config keys, and a key the server already has keeps its kind (a boolean stays a
    boolean), exactly like the editor's own check: a group that turns `MinPlayers` into "ten" would break the
    server the moment it came on, which is the moment nobody is watching.
    """
    invalid = [key for key in values if not ServerConfig.valid_key(key)]
    if invalid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid config keys: {', '.join(invalid)}")
    for key, value in values.items():
        _check_kind(server, key, server.config.base_value(key), value)


async def _assert_group_name_free(context: WebContext, repository: WebRepository, server_id: int, name: str) -> None:
    rows = await context.run(repository.list_config_groups, server_id)
    if any(row["name"] == name for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A config group named '{name}' already exists")


async def _group_answer(context: WebContext, repository: WebRepository, server: Any, group_id: int) -> dict:
    """Apply what was just written to the running server, then answer with the row as it is now."""
    await server.config_groups.reload()
    row = await context.run(repository.get_config_group, group_id, server.id)
    return config_group_row(row, row["name"] in server.config_groups.names()) if row else {"id": group_id}


@router.post("/{server_ref}/config-groups", status_code=status.HTTP_201_CREATED)
async def create_config_group(
    body: ConfigGroupCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    fields = body.model_dump()
    try:
        check_group(fields)
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    _check_group_values(server, body.config_values)
    await _assert_group_name_free(context, repository, server.id, body.name)
    group_id = await context.run(repository.create_config_group, server.id, **fields)
    await context.audit(viewer, "config_group.create", f"server:{server.short_name}/{body.name}",
                        body.model_dump(mode="json"), client_ip(request))
    return await _group_answer(context, repository, server, group_id)


@router.patch("/{server_ref}/config-groups/{group_id}")
async def update_config_group(
    group_id: int,
    body: ConfigGroupUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_config_group, group_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such config group")
    fields = body.model_dump(exclude_unset=True)
    nulls = [key for key in CONFIG_GROUP_REQUIRED if key in fields and fields[key] is None]
    if nulls:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"These fields cannot be null: {', '.join(nulls)}")
    try:
        check_group({**row, **fields})
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    if "config_values" in fields:
        _check_group_values(server, fields["config_values"])
    if "name" in fields and fields["name"] != row["name"]:
        await _assert_group_name_free(context, repository, server.id, fields["name"])
    await context.run(repository.update_config_group, group_id, **fields)
    await context.audit(viewer, "config_group.update", f"server:{server.short_name}/{row['name']}",
                        body.model_dump(mode="json", exclude_unset=True), client_ip(request))
    return await _group_answer(context, repository, server, group_id)


@router.delete("/{server_ref}/config-groups/{group_id}")
async def delete_config_group(
    group_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_config_group, group_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such config group")
    await context.run(repository.delete_config_group, group_id)
    await server.config_groups.reload()              # its values go with it, now
    await context.audit(viewer, "config_group.delete", f"server:{server.short_name}/{row['name']}",
                        ip=client_ip(request))
    return {"success": True}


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


@router.post("/{server_ref}/schedules/action")
async def run_schedule_action(
    body: ScheduleActionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SCHEDULES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Run one of the actions a schedule can do, once and now, with no schedule (#252): drop the stale weapons
    after a pack change, clear one player's per-map totals, reset a stat for everybody.

    It is `ScheduleManager.run_action`, the code a schedule runs, under the same lock. What a schedule would
    silently skip is a mistake to report here: a type, a stat or an entity this server does not have is a 404
    or a 400 rather than "0 rows". The answer says how many rows it touched.
    """
    entity_type = get_entity_type(server, body.entity_type)      # 404 for a type this server does not have
    stat_keys = None
    if body.action == "reset_stats" and body.stat_keys:
        stat_keys = list(dict.fromkeys(key.strip() for key in body.stat_keys if key.strip())) or None
        unknown = [key for key in stat_keys or [] if key not in entity_type.stats]
        if unknown:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Not stats of '{entity_type.code}': {', '.join(unknown)}")
        derived = [key for key in stat_keys or [] if entity_type.stats[key].is_derived]
        if derived:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Computed from other stats, nothing stored to reset: {', '.join(derived)}")
    target_name = (body.target_name or "").strip() or None
    if body.action == "delete_entities":
        target_name = None                       # it picks its entities by age, never by name
    elif target_name is not None and entity_type.get_entity_by_targetname(target_name) is None:
        if await context.run(repository.get_entity_row, entity_type.id, target_name) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                f"'{entity_type.code}' has no entity '{target_name}'")
    try:
        result = await server.schedule_manager.run_action(
            body.action, entity_type.code, target_name, stat_keys,
            body.older_than_days if body.action == "delete_entities" else None)
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    await context.audit(viewer, "schedule.action", f"server:{server.short_name}/{entity_type.code}",
                        result, client_ip(request))
    return result


# ======================================================================================
# Countdowns (pulsestats_countdowns, #232)
#
# "What is this server counting down to", on its overview page. The deadline is never stored: a countdown reads
# one that already exists - a schedule's next run, the end of the open period of a kind, or a date somebody
# typed - and api/web/countdowns.py does that arithmetic. That is why these routes look up the target before
# serializing: a row whose schedule was deleted has to say "unknown", not draw a clock at zero.
# ======================================================================================
async def _countdown_entity(context: WebContext, repository: WebRepository, server: Any,
                            code: str, target_name: str) -> dict | None:
    """
    The entity a countdown is about, or None when it no longer exists.

    The cached object when the daemon holds it, the stored row otherwise: what a countdown points at is usually
    NOT running - the map they are going to play on Friday is not the map running now - so the database is the
    normal answer here rather than the fallback.
    """
    entity_type = server.entity_manager.get_entity_type(code=code)
    if entity_type is None:
        return None
    cached = entity_type.get_entity_by_targetname(target_name)
    if cached is not None:
        return countdown_target(entity_type, cached.target_name, cached.data)
    row = await context.run(repository.get_entity_row, entity_type.id, target_name)
    if row is None:
        return None
    return countdown_target(entity_type, str(row["target_name"]), row.get("data"))


async def _countdown_payload(context: WebContext, repository: WebRepository, server: Any, row: Any,
                             schedules: dict[int, Any]) -> dict:
    """One countdown with its deadline resolved and its target named."""
    schedule = schedules.get(int(row["schedule_id"])) if row.get("schedule_id") is not None else None
    period_kind = row.get("period_kind")
    period_type = server.period_manager.types.get(period_kind) if period_kind else None
    period = server.period_manager.open.get(period_kind) if period_kind else None
    resolved = cd.resolve(row, schedule=schedule, period=period,
                          interval_days=getattr(period_type, "interval_days", None))

    source_name = None
    if row.get("source") == "schedule":
        source_name = schedule["name"] if schedule else None
    elif row.get("source") == "period":
        source_name = getattr(period_type, "display_name", None) or period_kind

    target = None
    if row.get("entity_type") and row.get("target_name"):
        target = await _countdown_entity(context, repository, server,
                                         str(row["entity_type"]), str(row["target_name"]))
    return countdown_row(row, resolved, target, source_name, getattr(period, "id", None))


async def _countdown_schedules(context: WebContext, repository: WebRepository, server: Any) -> dict[int, Any]:
    """id -> schedule row, so a page of countdowns reads every next run from one query."""
    return {int(row["id"]): row for row in await context.run(repository.list_schedules, server.id)}


@router.get("/{server_ref}/countdowns")
async def list_countdowns(
    shown: bool = Query(False, description="Only the ones to show on the overview (active and not hidden)"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_COUNTDOWNS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    What this server is counting down to, soonest first.

    `?shown=true` is what the overview asks for: the ones an operator both kept and chose to show. An editor
    (`countdowns.manage`) can ask for all of them; for anybody else it is forced on, because `show_on_overview`
    off means "not for readers" and a reader who drops the parameter must not get the draft nobody switched on
    yet. Either way the deadline is resolved here and now - a schedule that ran a minute ago moves its
    countdown without anything being written.

    The order is by how close each one is, because that is the only order a reader wants; the ones with nothing
    to count (`state` "unknown", a deleted schedule) go last, where they are an operator's problem rather than
    the first thing on the page.
    """
    only_shown = shown or not viewer.can(perms.PERM_COUNTDOWNS_MANAGE)
    rows = await context.run(repository.list_countdowns, server.id, only_shown)
    schedules = await _countdown_schedules(context, repository, server)
    items = [await _countdown_payload(context, repository, server, row, schedules) for row in rows]
    items.sort(key=lambda item: (item["ends_at"] is None, item["ends_at"] or "", item["name"]))
    return {"items": items}


async def _check_countdown_targets(context: WebContext, repository: WebRepository, server: Any,
                                   fields: dict) -> None:
    """A countdown must point at something that exists: a schedule of this server, a kind it declares, an entity."""
    if fields.get("schedule_id") is not None:
        schedule = await context.run(repository.get_schedule, int(fields["schedule_id"]), server.id)
        if schedule is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such schedule on this server")
    if fields.get("period_kind") and fields["period_kind"] not in server.period_manager.types:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"'{fields['period_kind']}' is not a period type of this server")
    if fields.get("entity_type") and fields.get("target_name"):
        entity_type = get_entity_type(server, fields["entity_type"])      # 404 for a type this server lacks
        found = await _countdown_entity(context, repository, server,
                                        str(fields["entity_type"]), str(fields["target_name"]))
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                f"No {entity_type.code} '{fields['target_name']}' on this server")


async def _assert_countdown_name_free(context: WebContext, repository: WebRepository, server_id: int,
                                      name: str) -> None:
    """uq_countdown_name: a clear 409 instead of the IntegrityError (500) of the INSERT/UPDATE."""
    rows = await context.run(repository.list_countdowns, server_id)
    if any(row["name"] == name for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A countdown named '{name}' already exists")


@router.post("/{server_ref}/countdowns", status_code=status.HTTP_201_CREATED)
async def create_countdown(
    body: CountdownCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_COUNTDOWNS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    fields = body.model_dump()
    await _check_countdown_targets(context, repository, server, fields)
    await _assert_countdown_name_free(context, repository, server.id, body.name)
    countdown_id = await context.run(repository.create_countdown, server.id, **fields)
    await context.audit(viewer, "countdown.create", f"server:{server.short_name}/{body.name}",
                        {**fields, "ends_at": ser.iso(fields.get("ends_at"))}, client_ip(request))
    row = await context.run(repository.get_countdown, countdown_id, server.id)
    schedules = await _countdown_schedules(context, repository, server)
    return await _countdown_payload(context, repository, server, row, schedules) if row else {"id": countdown_id}


@router.patch("/{server_ref}/countdowns/{countdown_id}")
async def update_countdown(
    countdown_id: int,
    body: CountdownUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_COUNTDOWNS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_countdown, countdown_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such countdown")
    fields = body.model_dump(exclude_unset=True)
    nulls = [key for key in COUNTDOWN_REQUIRED if key in fields and fields[key] is None]
    if nulls:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"These fields cannot be null: {', '.join(nulls)}")
    # the source and what it points at are checked TOGETHER against the row as it will be, not as it is: a PATCH
    # that only changes `source` to "period" is the one that has to be told it has no period_kind
    merged = {**row, **fields}
    try:
        check_countdown(merged.get("source"), merged.get("schedule_id"), merged.get("period_kind"),
                        merged.get("ends_at"))
    except ValueError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    if bool(merged.get("entity_type")) != bool(merged.get("target_name")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "entity_type and target_name name one entity together: give both or neither")
    await _check_countdown_targets(context, repository, server, fields)
    if "name" in fields and fields["name"] != row["name"]:
        await _assert_countdown_name_free(context, repository, server.id, fields["name"])
    await context.run(repository.update_countdown, countdown_id, **fields)
    await context.audit(viewer, "countdown.update", f"server:{server.short_name}/{row['name']}",
                        {**fields, "ends_at": ser.iso(fields["ends_at"])} if "ends_at" in fields else fields,
                        client_ip(request))
    updated = await context.run(repository.get_countdown, countdown_id, server.id)
    schedules = await _countdown_schedules(context, repository, server)
    if updated is None:
        return {"id": countdown_id}
    return await _countdown_payload(context, repository, server, updated, schedules)


@router.delete("/{server_ref}/countdowns/{countdown_id}")
async def delete_countdown(
    countdown_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_COUNTDOWNS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Deleting a countdown deletes a reading, never the schedule, period or entity it was reading."""
    row = await context.run(repository.get_countdown, countdown_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such countdown")
    await context.run(repository.delete_countdown, countdown_id)
    await context.audit(viewer, "countdown.delete", f"server:{server.short_name}/{row['name']}",
                        ip=client_ip(request))
    return {"success": True}
