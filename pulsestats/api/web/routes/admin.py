"""
api/web/routes/admin.py

What used to be done with SQL by hand (see docs/guides/games-and-servers.md): the daemon settings, and
creating/editing games and servers.

Two things are worth knowing:

* **Settings are read at startup.** Writing one changes `pulsestats_settings`, and the response says
  `restart_required` so the panel can show it. The in-memory value is updated too where that is safe (it is a
  single source of truth for a running daemon only for things read on every use).
* **A new server needs a token.** It is generated here, returned ONCE and stored as its SHA-256, exactly like
  `POST /api/servers/{ref}/token`. A server that was just created is only served after the daemon reloads its
  servers, which it does for the new row without a restart (`server_manager.fetch_servers`), but it still needs
  its schema: clone the game's defaults or let the plugin register its pack.
"""
from __future__ import annotations

import logging

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats import REPOSITORY_URL, __version__, plugin_packages, updater
from pulsestats.api.web import packs
from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import (
    client_ip,
    get_context,
    get_server,
    get_viewer,
    require,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import (
    GameCreateBody,
    GameUpdateBody,
    ServerCreateBody,
    ServerUpdateBody,
    SettingCreateBody,
    SettingsUpdateBody,
)
from pulsestats.api.web.security import new_server_token
from pulsestats.Constants import PROTOCOL_VERSION
from pulsestats.core.Config import Config

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["admin"])

# Columns of a game / a server that may be set back to NULL. Everything else is NOT NULL in the database, so a
# PATCH that sends it as null is a mistake worth a 400 rather than an IntegrityError. A field that is simply absent
# is left alone (which is why these routes read `exclude_unset`, not `exclude_none`: otherwise there would be no
# way to remove an image once it is set).
_CLEARABLE = ("image", "thumbnail", "main_player_stat")


def _changed_fields(body: Any) -> dict[str, Any]:
    fields = body.model_dump(exclude_unset=True)
    nulls = sorted(key for key, value in fields.items() if value is None and key not in _CLEARABLE)
    if nulls:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "These fields cannot be null: " + ", ".join(nulls))
    return fields


# Settings that would need the listener to be rebuilt: changing them only takes effect on a restart.
# Settings that decide who gets in (the anonymous role, trusted proxies, CORS, sessions), where the daemon listens
# where it logs, or which game servers may connect: only a full administrator ("*") may write them. `settings.manage` alone would
# otherwise be a way to become administrator (e.g. WebAPI.AnonymousRole = "Administrator").
_ADMIN_ONLY_PREFIXES = ("WebAPI.", "Database.", "PulseStats.", "Logging.", "Steam.")

# Settings that are credentials. They are shown as "last four characters only" to everybody but a full
# administrator - a role with settings.view is allowed to read what the daemon does, not to walk away with the
# keys. The masked form is never written back: the panel only sends the fields somebody actually edited.
_SECRET_KEYS = ("Steam.WebAPIKey",)


def _mask(value: Any) -> Any:
    text = str(value or "")
    return f"{'*' * 12}{text[-4:]}" if len(text) > 4 else "*" * len(text)


def masked_audit_detail(target: str, detail: Any) -> Any:
    """
    The detail of an audit entry with the credentials among the settings masked, for everybody: the log says that a
    key was changed, not what it is. Masked when the entry is written, and again when the log is read, for the rows
    an older version wrote in full.
    """
    if not isinstance(detail, dict):
        return detail
    created = target.removeprefix("setting:") in _SECRET_KEYS        # settings.create: {"value": ...}
    return {key: _mask(value) if key in _SECRET_KEYS or (created and key == "value") else value
            for key, value in detail.items()}

# Rows another page edits, with checks this one does not have: the imported themes (#229) are CSS that every
# visitor is served, validated by the Website page's routes. Listed here they would be one JSON blob, editable
# around those checks (a write here is refused anyway: the key is not in Config.DEFAULTS).
_OWN_EDITOR_KEYS = ("Website.CustomThemes",)

_RESTART_KEYS = ("PulseStats.host", "PulseStats.port", "PulseStats.TLS.certfile", "PulseStats.TLS.keyfile",
                 "WebAPI.host", "WebAPI.port", "WebAPI.Enabled", "WebAPI.RootPath",
                 "WebAPI.ImagesPath", "WebAPI.PanelPath")

# The one open-ended family of settings. Everything else is a fixed key the daemon knows (Config.DEFAULTS), but
# `ServerConfig_Default.*` is the fallback every server's configuration reads, and a rule may invent a knob of
# its own (`config.css_zescape.boss_points`) long before any plugin registers a default for it. So a key under
# this prefix may be created; anything else must already be a setting the daemon has, or it is a typo that would
# sit in the table forever being read by nothing.
_OPEN_PREFIX = "ServerConfig_Default."


@router.get("/settings")
async def list_settings(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Every row of `pulsestats_settings` with its description, its default and the value the daemon is actually
    using (an environment variable `PULSESTATS__<Section>__<key>` wins over the database, and the panel shows it).
    """
    rows = await context.run(repository.list_settings)
    defaults = Config.flat_defaults()
    overridden = set(context.config.overrides)
    items = []
    full_admin = perms.has_permission(viewer.granted, perms.WILDCARD)
    for row in rows:
        key = row["setting_key"]
        if key in _OWN_EDITOR_KEYS:
            continue
        secret = key in _SECRET_KEYS and not full_admin
        items.append({
            "key": key,
            "value": _mask(row["setting_value"]) if secret else row["setting_value"],
            "effective_value": (_mask(context.config.get(key, row["setting_value"])) if secret
                                else context.config.get(key, row["setting_value"])),
            "default": defaults.get(key),
            # the daemon's own text first: the row's is the one written when the row was seeded, and goes stale
            # when a newer version says it better; a row added by hand has only its own
            "description": Config.DESCRIPTIONS.get(key) or row["description"],
            "updated_at": ser.iso(row["updated_at"]),
            "from_environment": key in overridden,
            "restart_required": key in _RESTART_KEYS,
        })
    return {"items": items}


@router.put("/settings")
async def update_settings(
    body: SettingsUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Change one or more settings. Only keys that already exist can be written (the daemon seeds every known setting
    on its first start), so a typo is an error instead of a row nobody reads.
    """
    if not body.values:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    known = Config.flat_defaults()
    unknown = [key for key in body.values if key not in known]
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown settings: {', '.join(unknown)}")
    restricted = sorted(key for key in body.values if key.startswith(_ADMIN_ONLY_PREFIXES))
    if restricted and not perms.has_permission(viewer.granted, perms.WILDCARD):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"Only an administrator ('{perms.WILDCARD}') can change: {', '.join(restricted)}")

    # validate the whole change on a copy of the config first: one bad value and nothing is written
    probe = Config(bootstrap=context.config.bootstrap, overrides={**context.config.overrides, **body.values})
    try:
        probe.validate()
    except Exception as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid setting: {error}") from None

    changed, missing = {}, []
    for key, value in body.values.items():
        if await context.run(repository.update_setting, key, value):
            changed[key] = value
        else:
            missing.append(key)
    if missing:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"These settings have no row yet (restart the daemon once): {', '.join(missing)}")

    # A few of them the running daemon can adopt now - the Steam ones, which it had to, because the panel
    # reported a Web API key as live while the avatar lookup was built once at startup (#193).
    applied = context.handler.apply_settings(changed)
    await context.audit(viewer, "settings.update", "settings", masked_audit_detail("settings", changed),
                        client_ip(request))
    pending = sorted(key for key in changed if key not in applied)
    return {
        "success": True,
        "changed": changed,
        "applied_now": applied,
        "restart_required": sorted(key for key in changed if key in _RESTART_KEYS),
        # an environment variable PULSESTATS__<Section>__<key> wins over the database: these writes have no effect
        "overridden_by_environment": sorted(key for key in changed if key in context.config.overrides),
        "note": ("Most settings are read when the daemon starts: restart it to apply them."
                 if pending else "Applied to the running daemon."),
    }


@router.post("/settings", status_code=status.HTTP_201_CREATED)
async def create_setting(
    body: SettingCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add a row for a setting that has none.

    Two kinds of key get one. A **known** setting the daemon has not seeded yet — one added in a newer version,
    where the table was written by an older start — which is otherwise a dead end: `PUT /settings` answers 409
    for it and there is no other way to create the row. And a new **`ServerConfig_Default.*`** knob, the one
    open-ended family: it is the default every server's configuration falls back to, and a rule can read
    `config.<name>` before any plugin registers a default for it.

    Anything else is refused with the reason. A typo like `PulseStat.port` would otherwise become a row that
    nothing ever reads, which is exactly what `PUT /settings` refuses to create for the same reason.
    """
    key = body.key.strip()
    known = Config.flat_defaults()
    if not key or key.endswith(".") or " " in key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A setting key is dotted and has no spaces")
    if key not in known and not key.startswith(_OPEN_PREFIX):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"'{key}' is not a setting this daemon knows. Only a known key that has no row yet, or a new "
            f"'{_OPEN_PREFIX}*' key (the per-server defaults a rule reads as config.*), can be added.",
        )
    if key.startswith(_ADMIN_ONLY_PREFIXES) and not perms.has_permission(viewer.granted, perms.WILDCARD):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"Only an administrator ('{perms.WILDCARD}') can add '{key}'")

    # the same probe a write goes through: one bad value and no row is created
    probe = Config(bootstrap=context.config.bootstrap, overrides={**context.config.overrides, key: body.value})
    try:
        probe.validate()
    except Exception as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid setting: {error}") from None

    description = body.description or Config.DESCRIPTIONS.get(key)
    if not await context.run(repository.create_setting, key, body.value, description):
        raise HTTPException(status.HTTP_409_CONFLICT, f"'{key}' already has a row: edit it instead")

    await context.audit(viewer, "settings.create", f"setting:{key}",
                        masked_audit_detail(f"setting:{key}", {"value": body.value}), client_ip(request))
    return {
        "success": True,
        "key": key,
        "value": body.value,
        # a row that did not exist when the daemon started is a row the daemon has not read
        "restart_required": True,
        "note": "Settings are read when the daemon starts: restart it to apply this one.",
    }


# ======================================================================================
# Games
# ======================================================================================
@router.post("/games", status_code=status.HTTP_201_CREATED)
async def create_game(
    body: GameCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_GAMES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    if context.find_game(body.short_name) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The game '{body.short_name}' already exists")
    game_id = await context.run(repository.create_game, body.name, body.short_name, body.hidden, body.image,
                                body.thumbnail)
    # the daemon picks the new game up at once: the rows are read in a worker thread, the managers are only
    # changed here on the event loop (the flush loop iterates them)
    rows = await context.run(context.handler.repository.load_games)
    context.handler.game_manager.fetch_games(rows)
    await context.audit(viewer, "game.create", f"game:{body.short_name}", body.model_dump(), client_ip(request))
    game = context.handler.game_manager.get_game_by_id(game_id)
    return ser.game(game, include_hidden=True) if game else {"id": game_id}


@router.patch("/games/{game_ref}")
async def update_game(
    game_ref: str,
    body: GameUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_GAMES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    game = context.find_game(game_ref)
    if game is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{game_ref}'")
    fields = _changed_fields(body)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    if "short_name" in fields and context.find_game(fields["short_name"]) not in (None, game):
        raise HTTPException(status.HTTP_409_CONFLICT, f"The game '{fields['short_name']}' already exists")
    await context.run(repository.update_game, game.id, **fields)
    for key, value in fields.items():               # the in-memory game, so the next page load shows the change
        setattr(game, key, value)
    await context.audit(viewer, "game.update", f"game:{game.short_name}", fields, client_ip(request))
    return ser.game(game, include_hidden=True)


@router.delete("/games/{game_ref}")
async def delete_game(
    game_ref: str,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_GAMES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    game = context.find_game(game_ref)
    if game is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{game_ref}'")
    if game.servers:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{game.short_name}' still has {len(game.servers)} server(s): delete them first")
    await context.run(repository.delete_game, game.id)
    context.handler.game_manager.games.pop(game.id, None)
    await context.audit(viewer, "game.delete", f"game:{game.short_name}", ip=client_ip(request))
    return {"success": True}


# ======================================================================================
# Servers
# ======================================================================================
@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def create_server(
    body: ServerCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Add a game server. The response carries the token ONCE: put it in the plugin's `sm_pulsestats_token`. The new
    server starts with only the built-in entity types, so give it a schema before expecting stats: `pack` loads a
    game pack into it right away (#489), as `POST /api/servers/{ref}/apply-pack` would, and the response says what
    went in (`pack_result`). A pack that is not there, or a viewer who may not load one, refuses the whole request
    before anything is created.
    """
    game = context.find_game(str(body.game))
    if game is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{body.game}'")
    if not body.name and not body.name_from_hostname:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Give the server a name, or take it from its hostname (name_from_hostname)")
    if context.find_server(body.short_name) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The server '{body.short_name}' already exists")
    if any(server.ip == body.ip and server.port == body.port
           for server in context.handler.server_manager.servers.values()):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{body.ip}:{body.port} is already registered")
    if body.pack:
        if not viewer.can(perms.PERM_DEFINITIONS_MANAGE):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Loading a pack needs definitions.manage")
        if not packs.exists(body.pack):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No pack '{body.pack}' in games/")

    token, token_hash = new_server_token()
    server_id = await context.run(repository.create_server, game.id, token_hash, body.name or body.short_name, body.short_name,
                                  body.ip, body.port, body.hidden, body.disabled, body.main_player_stat,
                                  body.image, body.thumbnail, body.name_from_hostname)
    await _reload_servers(context)
    await context.audit(viewer, "server.create", f"server:{body.short_name}",
                        {**body.model_dump(), "game": game.short_name}, client_ip(request))
    server = context.handler.server_manager.servers.get(server_id)
    payload = ser.server_summary(server) if server is not None else {"id": server_id}
    payload["token"] = token
    payload["note"] = ("Shown once: set it as sm_pulsestats_token on the game server. Whitelist the server's IP in "
                       "PulseStats.WhitelistedIPs when it is not on this machine.")
    if body.pack and server is not None:
        # the server exists whatever happens now: a pack that fails is reported, and Load a pack can try it again
        try:
            counts, errors = await packs.apply(context, repository, server, body.pack)
        except (OSError, ValueError) as e:
            counts, errors = {}, [str(e)]
        await context.audit(viewer, "server.apply_pack", f"server:{server.short_name}",
                            {"pack": body.pack, "counts": counts, "errors": len(errors)}, client_ip(request))
        payload["pack_result"] = {"success": not errors, "pack": body.pack, "counts": counts, "errors": errors}
    # the game server's half: the zip of this game's plugins, from the release of the daemon that runs
    package = plugin_packages.by_pack(body.pack) or plugin_packages.by_key(game.short_name)
    if package is not None:
        payload["plugins"] = plugin_packages.describe(package, __version__, REPOSITORY_URL)
    return payload


@router.patch("/servers/{server_ref}/settings")
async def update_server(
    body: ServerUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Edit the server row (name - or `name_from_hostname`, to follow the game server's -, address, hidden/disabled, main_player_stat). The in-memory Server is updated too,
    so `main_player_stat` and `disabled` apply without a restart; a changed ip/port only matters for the next
    connection anyway. Disabling a server also closes its live connection (the next handshake is refused).
    """
    fields = _changed_fields(body)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    if fields.get("name_from_hostname", server.name_from_hostname):
        # the name is the hostname's: at once when the game server already said it, else when it connects
        fields.pop("name", None)
        if server.hostname:
            fields["name"] = server.hostname
        if not fields:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "This server's name follows its hostname: turn "
                                                             "name_from_hostname off to give it a fixed one")
    if "main_player_stat" in fields and fields["main_player_stat"]:
        player_type = server.entity_manager.player_entity_type
        definition = player_type.stats.get(fields["main_player_stat"]) if player_type else None
        if (definition is None or not definition.is_leaderboard or definition.is_derived
                or definition.is_hidden):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{fields['main_player_stat']}' is not a leaderboard stat of this server's players")
    if "short_name" in fields and context.find_server(fields["short_name"]) not in (None, server):
        raise HTTPException(status.HTTP_409_CONFLICT, f"The server '{fields['short_name']}' already exists")
    ip, port = fields.get("ip", server.ip), fields.get("port", server.port)
    if any(other is not server and other.ip == ip and other.port == port
           for other in context.handler.server_manager.servers.values()):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{ip}:{port} is already registered")
    await context.run(repository.update_server, server.id, **fields)
    for key, value in fields.items():
        setattr(server, key, value)
    server._main_stat_warned.clear()        # a new choice gets its own warning if it names nothing rankable
    if fields.get("disabled"):
        await context.handler.server_manager.drop_connection(server, "it was disabled")
    await context.audit(viewer, "server.update", f"server:{server.short_name}", fields, client_ip(request))
    return ser.server_summary(server)


@router.delete("/servers/{server_ref}")
async def delete_server(
    request: Request,
    confirm: str = "",
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete a server and ALL its data: players, stats, events, periods, awards, its definitions and settings. It
    cannot be undone, so `confirm` must be the server's short name (the panel has it typed after two warnings).
    Disable it instead (`disabled: true`) to only stop it from counting.

    The server is taken out of the daemon first, so nothing writes to it while its rows go. A failure part way is a
    500 naming what is left: the server stays out of the daemon until it is restarted, and deleting again finishes.
    """
    if confirm != server.short_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Deleting '{server.short_name}' wipes all its data: send confirm={server.short_name}")
    if server.is_online:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "That server is connected right now: stop it (or disable it here) first")
    context.handler.server_manager.remove_server(server)
    try:
        await context.run(repository.delete_server, server.id)
    except Exception as error:
        _logger.exception("Deleting server %s failed part way", server.short_name)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"'{server.short_name}' was only partly deleted ({type(error).__name__}: {error}). "
                            "Delete it again to finish.") from None
    await context.audit(viewer, "server.delete", f"server:{server.short_name}", ip=client_ip(request))
    return {"success": True}


async def _reload_servers(context: WebContext) -> None:
    """
    Read the servers table again and prepare whatever is new (schema, server entity, periods). The new servers are
    built and loaded in a worker thread but registered here, on the event loop, once they are complete.
    """
    manager = context.handler.server_manager
    for server in await context.run(manager.load_new_servers):
        manager.add_server(server)
    await manager.prepare_servers()


@router.get("/health")
async def health(context: WebContext = Depends(get_context), viewer: Viewer = Depends(get_viewer)) -> dict:
    """
    Liveness for a reverse proxy or a monitor: no permission needed, and nothing that identifies the deployment
    beyond what is already public (how many servers are connected). The counts are over the servers the viewer may
    see: a hidden server, and the players on it, are not counted without `hidden.view` (every other route answers
    404 for it, and a total here would tell a visitor it exists).

    `version` and `repository` are here because the website's footer says which daemon it is talking to, and the
    footer is the one part of the site a visitor who is not signed in also sees. Neither is operator information:
    the version is the version of this published source, and the repository is where that source lives.
    """
    servers = list(context.visible_servers(viewer))
    return {
        "status": "ok",
        "version": __version__,
        "repository": REPOSITORY_URL,
        "protocol": PROTOCOL_VERSION,
        "servers": len(servers),
        "servers_online": sum(1 for server in servers if server.is_online),
        "players_online": sum(server.current_players_count for server in servers if server.is_online),
        "authenticated": viewer.is_authenticated,
    }


# --- updates (pulsestats/updater.py) --------------------------------------------------------------------------

@router.get("/update", dependencies=[Depends(require("settings.view"))])
async def update_status(context: WebContext = Depends(get_context), refresh: bool = False) -> dict:
    """The running version and the latest published release (GitHub, cached 15 minutes; `?refresh=1` asks again)."""
    if refresh:
        return await context.run(updater.status)
    return await context.cached(("update_status",), 900.0, updater.status)


@router.post("/update")
async def update_install(request: Request, context: WebContext = Depends(get_context),
                         viewer: Viewer = Depends(require("settings.manage"))) -> dict:
    """
    Install the latest release and restart. Only a full administrator: it runs new code. The release goes to
    `updates/<version>/`, nothing of the installation, the database or the uploads is overwritten (updater.py).
    One at a time: two would share a staging folder and delete each other's files.
    """
    if not perms.has_permission(viewer.granted, perms.WILDCARD):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only an administrator ('{perms.WILDCARD}') can install an update")
    if context.update_lock.locked():
        raise HTTPException(status.HTTP_409_CONFLICT, "An update is already being installed")
    log: list[str] = []
    async with context.update_lock:
        try:
            version = await context.run(updater.install, log)
        except Exception as e:  # noqa: BLE001 - every failure is the operator's to read
            await context.audit(viewer, "update.failed", "update", {"error": str(e)}, client_ip(request))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"The update failed: {e}") from e
        # written before the restart, which this entry explains
        await context.audit(viewer, "update.install", f"version:{version}", {"from": __version__}, client_ip(request))
    restarting = updater.request_restart(2.0)
    return {"version": version, "log": log, "restarting": restarting}
