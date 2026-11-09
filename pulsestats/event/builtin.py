"""
event/builtin.py

Events every server has by default, fired by the DAEMON (not pushed by the plugin):

    player_connect     {"player": <role>, name, is_bot}
    player_disconnect  {"player": <role>, name, playtime}   playtime = seconds of that session
    player_changename  {"player": <role>, oldname, newname}

They exist so stats can react to them like to any other event, for example (see games/css.json):

    "connections": "events": {"player_connect":    {"increment": 1}}
    "playtime":    "events": {"player_disconnect": {"increment": "event.playtime"}}

They are fired from `push player connect/disconnect` (PlayerManager). A plugin cannot push them as plain
events (that would count every join twice); a mod that wants different behaviour registers its own event
with `event_override_name: "player_connect"` and the built-in one stops firing (see EventManager.is_overridden).
"""
from __future__ import annotations

BUILTIN_EVENTS: list[dict] = [
    {
        "event_name": "player_connect",
        "event_displayname": "Player connected",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            "name": {"type": "string", "default": ""},
            "is_bot": {"type": "bool", "default": False},
        },
        "description": "Fired by the daemon when a player is reported as connected and authorized.",
    },
    {
        "event_name": "player_disconnect",
        "event_displayname": "Player disconnected",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            "name": {"type": "string", "default": ""},
            "playtime": {"type": "int", "default": 0},
            "session_time": {"type": "int", "default": 0},
            "afk_time": {"type": "int", "default": 0},
            "spec_time": {"type": "int", "default": 0},
        },
        "description": "Fired by the daemon when a player leaves (or the server connection drops).",
    },
    {
        "event_name": "player_changename",
        "event_displayname": "Player changed name",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            "oldname": {"type": "string", "default": ""},
            "newname": {"type": "string", "default": ""},
        },
        "description": "Fired by the daemon when a connected player changes their name.",
    },
]

BUILTIN_EVENT_NAMES: frozenset[str] = frozenset(e["event_name"] for e in BUILTIN_EVENTS)
