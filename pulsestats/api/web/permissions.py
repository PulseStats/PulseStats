"""
api/web/permissions.py

What a panel user is allowed to do.

A role owns a list of permission strings (`pulsestats_web_roles.permissions`). A route asks for ONE permission
(`Depends(require(PERM_SERVERS_MANAGE))`) and the check is a plain membership test with two wildcards:

    "*"            everything (the Administrator role)
    "servers.*"    every permission of the "servers" group
    "servers.view" exactly that one

Permissions are grouped and carry a description, so the panel renders its role editor from
`GET /api/roles/permissions` (which returns CATALOG as it is) instead of hardcoding a list.

Naming: `<group>.view` reads, `<group>.manage` writes. `hidden.view` is special: hidden games/servers and hidden
stats/infos are only serialized for someone who has it, so the public pages (the anonymous role) never leak them.
`entities.view_restricted` is the same for an entity type an admin made staff only (`data.restricted`, chat messages
for example): it is not public, and `hidden.view` covers it too.
"""
from __future__ import annotations

from typing import Any, Iterable

# ---- the catalog -------------------------------------------------------------------------------------
# group -> {"label": ..., "permissions": {name: description}}
CATALOG: dict[str, dict[str, Any]] = {
    "panel": {
        "label": "Panel",
        "permissions": {
            "panel.view": "Sign in to the panel at all.",
            "hidden.view": "See hidden games, servers and hidden stats/infos.",
        },
    },
    "games": {
        "label": "Games",
        "permissions": {
            "games.view": "List games and their servers.",
            "games.manage": "Create, edit and delete games.",
        },
    },
    "servers": {
        "label": "Servers",
        "permissions": {
            "servers.view": "See servers and their status (not their configuration: that is servers.manage).",
            "servers.manage": "Create and edit servers, rotate their token, change their configuration.",
        },
    },
    "definitions": {
        "label": "Schema (entity types, stats, infos, events)",
        "permissions": {
            "definitions.view": "See entity types, stat/info definitions and event types.",
            "definitions.manage": "Change entity types, stat/info definitions and event types.",
        },
    },
    "entities": {
        "label": "Entities",
        "permissions": {
            "entities.view": "Browse entities (weapons, maps, teams, countries...) and their values.",
            "entities.view_restricted": "See the entity types an admin made staff only (chat messages, for example).",
            "entities.manage": "Edit an entity's stat/info values (a player's too, with players.view) and delete entities (a player with players.manage).",
        },
    },
    "players": {
        "label": "Players",
        "permissions": {
            "players.view": "Browse players, their profile and their sessions.",
            "players.view_sensitive": "See player IP addresses and the profiles of players who hid theirs.",
            "players.manage": "Change a player's privacy flags, and with entities.manage delete players.",
        },
    },
    "periods": {
        "label": "Periods and awards",
        "permissions": {
            "periods.view": "See periods (maps, days, events...), their counters and the awards they gave.",
            "periods.manage": "Close or abort an open period.",
        },
    },
    "events": {
        "label": "Events",
        "permissions": {
            "events.view": "Read the raw event log of a server.",
        },
    },
    "schedules": {
        "label": "Schedules",
        "permissions": {
            "schedules.view": "See the maintenance schedules of a server.",
            "schedules.manage": "Create, edit, delete and run schedules.",
        },
    },
    "countdowns": {
        "label": "Countdowns",
        "permissions": {
            "countdowns.view": "See what a server is counting down to.",
            "countdowns.manage": "Create, edit and delete countdowns.",
        },
    },
    "settings": {
        "label": "Settings",
        "permissions": {
            "settings.view": "Read the daemon settings.",
            "settings.manage": "Change the daemon settings.",
        },
    },
    "users": {
        "label": "Panel users",
        "permissions": {
            "users.view": "List panel users.",
            "users.manage": "Create, edit and delete panel users.",
            "roles.view": "List roles and their permissions.",
            "roles.manage": "Create, edit and delete roles.",
            "audit.view": "Read the panel audit log.",
        },
    },
}

ALL_PERMISSIONS: tuple[str, ...] = tuple(name for group in CATALOG.values() for name in group["permissions"])

WILDCARD = "*"

# Short names for the routes, so a typo is an ImportError instead of a route that lets everyone through.
PERM_PANEL_VIEW = "panel.view"
PERM_HIDDEN_VIEW = "hidden.view"
PERM_GAMES_VIEW = "games.view"
PERM_GAMES_MANAGE = "games.manage"
PERM_SERVERS_VIEW = "servers.view"
PERM_SERVERS_MANAGE = "servers.manage"
PERM_DEFINITIONS_VIEW = "definitions.view"
PERM_DEFINITIONS_MANAGE = "definitions.manage"
PERM_ENTITIES_VIEW = "entities.view"
PERM_ENTITIES_VIEW_RESTRICTED = "entities.view_restricted"
PERM_ENTITIES_MANAGE = "entities.manage"
PERM_PLAYERS_VIEW = "players.view"
PERM_PLAYERS_VIEW_SENSITIVE = "players.view_sensitive"
PERM_PLAYERS_MANAGE = "players.manage"
PERM_PERIODS_VIEW = "periods.view"
PERM_PERIODS_MANAGE = "periods.manage"
PERM_EVENTS_VIEW = "events.view"
PERM_SCHEDULES_VIEW = "schedules.view"
PERM_SCHEDULES_MANAGE = "schedules.manage"
PERM_COUNTDOWNS_VIEW = "countdowns.view"
PERM_COUNTDOWNS_MANAGE = "countdowns.manage"
PERM_SETTINGS_VIEW = "settings.view"
PERM_SETTINGS_MANAGE = "settings.manage"
PERM_USERS_VIEW = "users.view"
PERM_USERS_MANAGE = "users.manage"
PERM_ROLES_VIEW = "roles.view"
PERM_ROLES_MANAGE = "roles.manage"
PERM_AUDIT_VIEW = "audit.view"

# What the public pages need: every read permission except the panel-administration ones, the hidden flag, player
# IPs and the raw event log (`events.view` is a debugging tool over the biggest table, not something a visitor reads).
# The daemon settings (whitelisted IPs, TLS paths, the bootstrap username) and the maintenance schedules are
# operator information, not stats: they are not public either. A countdown IS for readers - that is the whole
# point of putting one on the overview - so `countdowns.view` stays in the public set.
_NOT_PUBLIC = (PERM_HIDDEN_VIEW, PERM_PLAYERS_VIEW_SENSITIVE, PERM_EVENTS_VIEW, PERM_USERS_VIEW, PERM_ROLES_VIEW,
               PERM_AUDIT_VIEW, PERM_SETTINGS_VIEW, PERM_SCHEDULES_VIEW)
_PUBLIC_READ = tuple(name for name in ALL_PERMISSIONS if name.endswith(".view") and name not in _NOT_PUBLIC)

# ---- the built-in roles ------------------------------------------------------------------------------
# Seeded on the first start (WebRepository.seed_roles) with is_system = 1: editable, not deletable.
# "Administrator" always keeps "*" (the API refuses to take it away, so the panel cannot lock itself out).
ADMINISTRATOR_ROLE = "Administrator"
VIEWER_ROLE = "Viewer"
DEFAULT_ROLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        ADMINISTRATOR_ROLE,
        "Full access to everything, including panel users and settings.",
        (WILDCARD,),
    ),
    (
        "Manager",
        "Runs the servers: schema, entities, players, schedules, countdowns and server configuration, but not panel users.",
        (PERM_PANEL_VIEW, PERM_HIDDEN_VIEW, "games.*", "servers.*", "definitions.*", "entities.*", "players.*",
         "periods.*", PERM_EVENTS_VIEW, "schedules.*", "countdowns.*", PERM_SETTINGS_VIEW),
    ),
    (
        "Moderator",
        "Watches the servers and moderates players; changes nothing else.",
        (PERM_PANEL_VIEW, *_PUBLIC_READ, PERM_PLAYERS_VIEW_SENSITIVE, PERM_PLAYERS_MANAGE, PERM_EVENTS_VIEW,
         PERM_ENTITIES_VIEW_RESTRICTED),
    ),
    (
        VIEWER_ROLE,
        "Read-only. This is also the role of visitors who are not signed in (WebAPI.AnonymousRole).",
        (PERM_PANEL_VIEW, *_PUBLIC_READ),
    ),
)


# ---- checking ---------------------------------------------------------------------------------------
def normalize(permissions: Iterable[Any]) -> list[str]:
    """Keep the strings that mean something ("*", "<group>.*", a known permission), without duplicates."""
    known = set(ALL_PERMISSIONS)
    groups = {f"{group}.*" for group in CATALOG}
    kept: dict[str, None] = {}
    for permission in permissions:
        if not isinstance(permission, str):
            continue
        permission = permission.strip()
        if permission == WILDCARD or permission in known or permission in groups:
            kept[permission] = None
    return list(kept)


def unknown_permissions(permissions: Iterable[Any]) -> list[str]:
    """What `normalize` would drop, so the API can answer with a precise error instead of ignoring a typo."""
    granted = set(normalize(permissions))
    return [str(permission) for permission in permissions if str(permission).strip() not in granted]


def has_permission(granted: Iterable[str], permission: str) -> bool:
    granted = set(granted)
    if WILDCARD in granted or permission in granted:
        return True
    group = permission.split(".", 1)[0]
    return f"{group}.*" in granted


def expand(granted: Iterable[str]) -> list[str]:
    """Every concrete permission a role grants (the panel uses it to show/hide what it renders)."""
    granted = set(granted)
    return [permission for permission in ALL_PERMISSIONS if has_permission(granted, permission)]


def covers(granted: Iterable[str], wanted: Iterable[str]) -> bool:
    """
    True when `granted` includes every permission `wanted` grants. A viewer may only hand out (to a role or, by a
    role change, to a user) what they hold themselves, and may only manage a user whose role they cover: otherwise
    `users.manage` or `roles.manage` alone would be a way to become Administrator.

    "*" is more than the sum of the catalog (the `WebAPI.*` settings, installing an update), so only "*" covers it.
    """
    granted, wanted = set(granted), set(wanted)
    if WILDCARD in wanted and WILDCARD not in granted:
        return False
    return all(has_permission(granted, permission) for permission in expand(wanted))
