"""
event/builtin.py

Events every server has by default, fired by the DAEMON (not pushed by the plugin):

    player_connect     {"player": <role>, name, is_bot, rank}
    player_disconnect  {"player": <role>, name, playtime, session_time, afk_time, spec_time, rank, team, team_time}
                       playtime = the seconds spent playing (not AFK, not spectating), session_time = all of them
    player_changename  {"player": <role>, oldname, newname}
    player_team_time   {"player": <role>, team, seconds}           they left a team after `seconds` on it
    period_start       {"srv": <role>, period_*}                       a period opened (PeriodManager)
    period_end         {"srv": <role>, period_*, period_ended_at ...}  a period closed, its awards written
    award_given        {"srv": <role>, "player": <role>, award_*, period_*}  one rank of an award of a closed period
    ranking_pause      {"srv": <role>, paused, seconds}                the ranking was paused / resumed (#753)

`player_alive` is `dont_save` (#265): its rules run, its rows are never written to the event log.

They exist so stats can react to them like to any other event, for example (see games/css.json):

    "connections": "events": {"player_connect":    {"increment": 1}}
    "playtime":        "events": {"player_disconnect": {"increment": "event.session_time"}}   every second
    "active_playtime": "events": {"player_disconnect": {"increment": "event.playtime"}}        not AFK, not spec

`rank` is where the player stands in the server's own leaderboard (`main_player_stat`, the ranking `!top`
shows) at the moment they joined or left, so a greeting can say "welcome back, #42" without the plugin asking
for a leaderboard first. **0 means there is no rank** - a bot nobody counts, or a player type with no rankable
stat - so a notification tests `event.rank` before printing it. See PlayerManager.rank_of().

They are fired from `push player connect/disconnect` (PlayerManager). A connect pushed with `"resumed": true` -
the plugin announcing again the players who were already there, after the daemon restarted or the connection
came back - opens their session without firing `player_connect`: nobody joined, so nothing counts a connection
or greets them twice. A plugin cannot push them as plain
events (that would count every join twice); a mod that wants different behaviour registers its own event
with `event_override_name: "player_connect"` and the built-in one stops firing (see EventManager.is_overridden).

The period events carry the whole period as flat fields (`period_*`, the same names in all three), so a stat rule or a
notification reads `event.period_kind`, `event.award_key` or `event.award_rank` without a lookup. They do not open or
close periods themselves and they ignore MinPlayers (a weekly award at midnight on an empty server still counts).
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
            "rank": {"type": "int", "default": 0},          # 0 = unranked, see the module docstring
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
            "rank": {"type": "int", "default": 0},          # 0 = unranked, see the module docstring
            # the side they finished on, and their seconds on it this session. Every team they were on has its
            # own player_team_time event; this is the last one, for a message that wants it without a lookup.
            "team": {"type": "string", "default": ""},
            "team_time": {"type": "int", "default": 0},
        },
        "description": "Fired by the daemon when a player leaves (or the server connection drops).",
    },
    {
        "event_name": "player_team_time",
        "event_displayname": "Player left a team",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            # the team's target_name, as the pack's own `current_team` info holds it ("humans", "ct", "spec")
            "team": {"type": "string", "default": ""},
            "seconds": {"type": "int", "default": 0},
        },
        "description": "Fired by the daemon when a player leaves a team, or leaves while on one: how long "
                       "they were on it. A session already counts active/afk/spec seconds, and this is the "
                       "same accounting per side of the game, so a pack can keep a stat per team.",
    },
    {
        "event_name": "player_state",
        "event_displayname": "Player stopped being active, AFK or spectating",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            # what they are doing NOW, and what they were doing until this moment
            "state": {"type": "string", "default": "active"},       # active | afk | spec
            "previous": {"type": "string", "default": "active"},
            "seconds": {"type": "int", "default": 0},               # how long the state they just left lasted
        },
        "description": "Fired by the daemon when a player's state changes: active, afk (no input) or spec. "
                       "`seconds` is how long the state they just LEFT lasted, the same accounting "
                       "player_team_time does per side of the game, so a pack keeps its own afk_time.",
    },
    {
        "event_name": "player_alive",
        "event_displayname": "Player spawned or died",
        "event_entity_type": "player",
        "roles": {"player": "player"},
        "event_data": {
            # alive NOW, and what they were until this moment
            "alive": {"type": "bool", "default": False},
            "previous": {"type": "bool", "default": False},
        },
        "description": "Fired by the daemon when a player starts or stops being alive, from what the plugin "
                       "pushes (`player_spawn` / `player_death`). Most rules want `player.is_alive` on a role "
                       "instead; this is for a pack that counts spawns or deaths of its own.",
        # processed like any event, never kept in the log (#265): a spawn and a death per life, about half of
        # what a deathmatch server still stored, and nothing reads the rows back. A pack's rules still see it.
        # Only a server creating it gets this; migrations/017 sets it on the ones that already have it.
        "dont_save": True,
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

# what period_start, period_end and award_given all carry about the period
_PERIOD_FIELDS: dict[str, dict] = {
    "period_id": {"type": "int", "default": 0},
    "period_kind": {"type": "string", "default": ""},            # pulsestats_period_types.kind: "map", "day", "event"
    "period_name": {"type": "string", "default": ""},            # its display_name
    "period_level": {"type": "int", "default": 0},               # 0 when the type has no level
    "period_parent_id": {"type": "int", "default": 0},           # the super period, 0 when there is none
    "period_parent_kind": {"type": "string", "default": ""},
    "period_scope": {"type": "string", "default": ""},           # target_name of the scope entity ("ze_mako_reactor"), "" without one
    "period_scope_type": {"type": "string", "default": ""},      # its entity type code ("map")
    "period_started_at": {"type": "int", "default": 0},          # unix time
}
_PERIOD_END_FIELDS: dict[str, dict] = {
    **_PERIOD_FIELDS,
    "period_ended_at": {"type": "int", "default": 0},
    "period_duration": {"type": "int", "default": 0},            # seconds
}

BUILTIN_EVENTS += [
    {
        "event_name": "period_start",
        "event_displayname": "Period started",
        "roles": {"srv": "server"},
        "event_data": _PERIOD_FIELDS,
        "description": "Fired by the daemon when a period opens.",
    },
    {
        "event_name": "period_end",
        "event_displayname": "Period ended",
        "roles": {"srv": "server"},
        "event_data": {
            **_PERIOD_END_FIELDS,
            "period_participants": {"type": "int", "default": 0},  # entities with a stat change
            "period_players": {"type": "int", "default": 0},       # players who played in it
            # how long its players were playing in it, together: not AFK, not spectating. 0 for a kind no breakdown
            # is kept of (EntityType.breakdown_period): only the map's is counted in the shipped packs
            "period_active_seconds": {"type": "int", "default": 0},
            "period_awards": {"type": "int", "default": 0},        # award ranks given (one award_given each)
            "period_replaced": {"type": "bool", "default": False}, # closed by the next open event (its close event was missed)
            "period_offline": {"type": "bool", "default": False},  # closed because its server went offline
        },
        "description": "Fired by the daemon when a period closes, once its awards are written.",
    },
    {
        "event_name": "award_given",
        "event_displayname": "Award given",
        "roles": {"srv": "server", "player": "player"},
        "event_data": {
            "award_key": {"type": "string", "default": ""},
            "award_name": {"type": "string", "default": ""},       # its display_name
            "award_entity_type": {"type": "string", "default": ""},
            "award_target": {"type": "string", "default": ""},     # target_name of the winner (the SteamID64 for a player)
            "award_rank": {"type": "int", "default": 0},           # 1 = the winner
            "award_value": {"type": "float", "default": 0.0},
            **_PERIOD_END_FIELDS,
        },
        "description": "Fired by the daemon for every rank of an award when its period closes (after period_end). "
                       "`player` is the winner when the award ranks players.",
    },
]

BUILTIN_EVENTS += [
    {
        "event_name": "ranking_pause",
        "event_displayname": "Ranking paused or resumed",
        "roles": {"srv": "server"},
        "event_data": {
            "paused": {"type": "bool", "default": False},            # paused NOW (false: it just resumed)
            "seconds": {"type": "int", "default": 0},                # on a resume, how long the pause lasted
        },
        "description": "Fired by the daemon when the game server pauses the ranking for an event "
                       "(sm_pulsestats_paused) and when it resumes it. Its listeners say so in chat; "
                       "nothing a rule does with it while paused counts.",
    },
]

# fired by PeriodManager; they never open or close a period (a period type bound to them could loop)
PERIOD_EVENT_NAMES: frozenset[str] = frozenset({"period_start", "period_end", "award_given"})

# The ranking pause (#753): sm_pulsestats_paused on the game server stops every stat, the daemon's own events'
# included. These built-ins still count while it is on, because what they carry was earned BEFORE it: the
# seconds of a session, a state or a team span exclude the paused time (PlayerSession), and a period's close and
# its awards are worked out from what was counted before the pause (the event periods close when it starts, the
# calendar windows wait for its end).
RANKING_PAUSE_EVENT = "ranking_pause"
COUNTED_WHILE_PAUSED: frozenset[str] = frozenset({"player_disconnect", "player_state", "player_team_time",
                                                  *PERIOD_EVENT_NAMES})

BUILTIN_EVENT_NAMES: frozenset[str] = frozenset(e["event_name"] for e in BUILTIN_EVENTS)
