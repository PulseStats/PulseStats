"""
Constants.py

Values and enums several modules need. This module imports nothing from the project, so every module can import it
without creating an import cycle (keep it that way).
"""
from __future__ import annotations

import math
import re
import time
from enum import Enum
from typing import Any

# --------------------------------------------------------------------------------------
# Network protocol
# --------------------------------------------------------------------------------------

# The game-server plugin sends its protocol version in the handshake. If we ever
# change the wire format we can refuse (or adapt to) old plugins instead of crashing.
PROTOCOL_VERSION: int = 1

# Largest frame accepted from a game server, in bytes.
MAX_PACKET_SIZE: int = 1_000_000

# Most events one push may carry (pulsestats_core sends at most PS_EVENTS_PER_PUSH, see tests/test_plugin_contract.py).
MAX_EVENTS_PER_PUSH: int = 1000

# How many entities one `push entity` may declare. A pack sends its bosses or its shop items in a single
# request on connect, which is tens of them; a thousand would be a mistake, not a pack.
MAX_ENTITIES_PER_PUSH: int = 200

# A connection that never sends its token must not hold a task forever.
HANDSHAKE_TIMEOUT_SECONDS: float = 10.0

# Largest hello frame ({"token": "...", "version": 1}) accepted before a connection has authenticated.
MAX_HELLO_SIZE: int = 4096

# What a page or an announcement everybody reads calls a player who hid their rank or their profile.
HIDDEN_PLAYER_NAME: str = "Hidden player"

# If a game server says nothing (not even a "ping") for this long we drop it.
# The plugin should send {"method": "ping"} every IDLE_TIMEOUT_SECONDS / 3.
IDLE_TIMEOUT_SECONDS: float = 120.0

# --------------------------------------------------------------------------------------
# Built-in entity types. Every game always has these (created automatically).
# --------------------------------------------------------------------------------------
PLAYER_ENTITY_TYPE: str = "player"

# A server is also an entity of this type (target_name = the server's short_name), so events like
# round_end can have stats; the `Server` object stays the connection/infrastructure side.
SERVER_ENTITY_TYPE: str = "server"

# All games must contain the country entity type to specify where the players are from.
COUNTRY_ENTITY_TYPE: str = "country"

# The picture of every country: its flag in pulsestats_images/, which the web API serves under /api/images/
# (WebAPI.ImagesPath). A country is named by its GeoIP ISO code (`FR`) and the files are lower case (`fr.png`).
# It is the country type's default image, which an admin can change like any other type's.
COUNTRY_DEFAULT_IMAGE: str = "/api/images/flags/h32/{target_name_lower}.png"

# A clan is a country for one group of players (#304): a Steam group, the one a player wears the tag of
# (their `cl_clanid`). The plugin sends that id on a connect, the daemon names the clan entity by the group's
# SteamID64 and points the player's `clan` info at it, then asks Steam for the group's name, link and picture.
CLAN_ENTITY_TYPE: str = "clan"
# the player info that holds their clan, and the clan infos the daemon fills in from Steam
PLAYER_CLAN_INFO: str = "clan"
CLAN_NAME_INFO: str = "name"
CLAN_URL_INFO: str = "url"
# ...and what else its Steam group says about it, for the clan's overview: its tag (the abbreviation a member
# wears in game), its headline and how many members Steam counts
CLAN_TAG_INFO: str = "tag"
CLAN_HEADLINE_INFO: str = "headline"
CLAN_MEMBERS_INFO: str = "members"
# The infos clans need to work at all, which the daemon adds itself when a pack did not (EntityManager.
# ensure_builtin_infos): without the player's `clan` info nobody was ever put in a clan - a pack made out of a
# server whose schema predates clans has the clan type and nothing pointing at it.
BUILTIN_INFOS: tuple[dict, ...] = (
    {"entity_type": "player", "info_key": PLAYER_CLAN_INFO, "display_name": "Clan",
     "description": "The Steam group the player wears the tag of", "value_type": "entity_clan", "default_value": "",
     "value_config": {"section": "general"}},
    {"entity_type": "clan", "info_key": CLAN_NAME_INFO, "display_name": "Group name",
     "description": "The name of the clan's Steam group", "value_type": "string", "default_value": "",
     "value_config": {"section": "general"}},
    {"entity_type": "clan", "info_key": CLAN_URL_INFO, "display_name": "Group link",
     "description": "The link to the clan's Steam group", "value_type": "string", "default_value": "",
     "value_config": {"section": "general"}},
    # the one a ranking of clans shows beside the name (#352): the name and the link only repeat it
    {"entity_type": "clan", "info_key": CLAN_TAG_INFO, "display_name": "Tag",
     "description": "The tag its members wear in game", "value_config": {"type": "string", "initial": "", "ranking": 1, "section": "general"}},
    {"entity_type": "clan", "info_key": CLAN_HEADLINE_INFO, "display_name": "Headline",
     "description": "The headline of the clan's Steam group", "value_type": "string", "default_value": "",
     "value_config": {"section": "general"}},
    {"entity_type": "clan", "info_key": CLAN_MEMBERS_INFO, "display_name": "Members on Steam",
     "description": "How many members the Steam group has", "value_type": "int", "default_value": 0,
     "value_config": {"section": "general"}},
)
# The types the daemon creates itself and needs to auto-create (EntityManager._ensure_builtin_types): a connecting
# player, this server, a player's GeoIP country and their Steam group (#304).
BUILTIN_ENTITY_TYPES: dict[str, str] = {
    PLAYER_ENTITY_TYPE: "Players",
    SERVER_ENTITY_TYPE: "Servers",
    COUNTRY_ENTITY_TYPE: "Countries",
    CLAN_ENTITY_TYPE: "Clans",
}

# cl_clanid is a group's 32-bit account id; its SteamID64 is that plus this (universe 1, account type 7: a clan)
STEAM_GROUP_ID64_BASE: int = 103582791429521408

# The icon of each type the DAEMON creates itself (EntityManager._ensure_builtin_types), from
# pulsestats_images/types/, which the web API serves under /api/images/ (WebAPI.ImagesPath).
#
# These three types are not a pack's: a connecting player, this server and a player's GeoIP country all need
# their type to exist whether or not a pack ever registers one, so the daemon makes them - and until now it
# made them with no picture at all, which is why "Players" was a blank square in the panel on every server
# that had not had a pack applied over it (#193). A type's own icon is a separate setting from the default
# image of its entities (`type_image` vs `image`): a pattern that draws every flag draws nothing for
# "Countries", and a figure for "Players" is not anybody's avatar.
#
# Only a type being CREATED gets one. An existing one keeps whatever it has, which may be an admin's own
# choice; migrations/010 gave the older ones theirs, once.
# What the daemon's own group types are a part of (#319, entity/subtype.py): the default `data.subtype` of a
# built-in type that has none yet. Only a default - a pack (games/css_default.json) declares the same, and its
# own wins; nothing in the daemon reads "country" or "clan" to know whose people they are.
BUILTIN_SUBTYPES: dict[str, dict[str, str]] = {
    COUNTRY_ENTITY_TYPE: {"of": PLAYER_ENTITY_TYPE, "rule": "infos.country.target_name == entity.target_name"},
    CLAN_ENTITY_TYPE: {"of": PLAYER_ENTITY_TYPE, "rule": "infos.clan.target_name == entity.target_name"},
}

BUILTIN_TYPE_IMAGES: dict[str, str] = {
    PLAYER_ENTITY_TYPE: "/api/images/types/player.svg",
    SERVER_ENTITY_TYPE: "/api/images/types/server.svg",
    COUNTRY_ENTITY_TYPE: "/api/images/types/country.svg",
    CLAN_ENTITY_TYPE: "/api/images/types/clan.svg",
}

# Which team a player is on, as a game pack writes it: an `entity_<team type>` info on the player. The daemon
# hard-codes no team - a game has whatever sides it has - but it does need to know where to look to time them,
# so the key is a convention rather than a setting. The website reads the same one (api/web/serializers.py).
PLAYER_TEAM_INFO: str = "current_team"

# An offline player leaves the entity cache once everything it changed is written AND nothing used it for this long.
# The delay keeps it while a late event or a connection that is still loading it has a reference to it.
OFFLINE_PLAYER_TTL_SECONDS: float = 60.0

# --------------------------------------------------------------------------------------
# Storage limits. MySQL refuses a value outside them, and one refused value makes the
# whole flush transaction fail (and fail again on every retry), so they are enforced
# before a value is accepted.
# --------------------------------------------------------------------------------------
INT64_MIN: int = -(2**63)            # pulsestats_stat_values.value_int is a BIGINT
INT64_MAX: int = 2**63 - 1
MAX_STRING_LENGTH: int = 255         # pulsestats_stat_values.value_text is a VARCHAR(255)


# --------------------------------------------------------------------------------------
# Durations and points in time
# --------------------------------------------------------------------------------------
# How long a unit of time is, in seconds, for a value written the way a human says it: `2 hours ago`,
# `in 30 minutes`. Both spellings of each unit are here because a pack writes `1 day` and `2 days` alike.
TIME_UNITS: dict[str, int] = {
    "second": 1, "seconds": 1, "sec": 1, "secs": 1, "s": 1,
    "minute": 60, "minutes": 60, "min": 60, "mins": 60, "m": 60,
    "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600, "h": 3600,
    "day": 86400, "days": 86400, "d": 86400,
    "week": 604800, "weeks": 604800, "w": 604800,
}

# `2 hours ago`, `30 minutes ago`, `in 2 days`, `2 days` (the same as `in 2 days`). The number may be decimal
# because `1.5 hours` is a thing a human writes; the result is whole seconds.
_RELATIVE_TIME = re.compile(
    r"^(?:(?P<in>in)\s+)?(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>[a-z]+)(?:\s+(?P<ago>ago))?$"
)

# A TIME written as "right now" / as "no point in time at all".
TIME_NOW_WORDS = frozenset({"now", "today"})
TIME_NEVER_WORDS = frozenset({"never", "none", ""})


def parse_time_value(value: Any, now: float | None = None) -> int:
    """
    A point in time, as a unix timestamp in seconds, from any of the ways one is written.

    | written | means |
    |---|---|
    | `1764547200`, `"1764547200"` | that timestamp |
    | `"now"` | this moment |
    | `"never"`, `"none"`, `null` | `0`: no point in time (what a `last_played` of a map nobody played is worth) |
    | `"2 hours ago"`, `"30 minutes ago"` | this moment minus that long |
    | `"in 2 days"`, `"2 days"` | this moment plus that long |
    | `-7200` | `"2 hours ago"`: a **negative** number is relative to now, which is how a rule writes one |

    A negative number being "ago" is what makes the type work in a rule: an expression yields a number, not a
    sentence, so `"absolute": "-config.MapCooldown"` is the only way to say "that long ago" there. A real
    timestamp is always positive (1970), so nothing ambiguous is given up. `"absolute": "now"` works too -
    `now` is a name the rule context already carries - and goes through here as the number it evaluates to.
    """
    reference = time.time() if now is None else now
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"cannot convert {value!r} to a point in time")
    if isinstance(value, (int, float)):
        if not _is_finite(value):
            raise ValueError(f"cannot convert {value!r} to a point in time")
        # negative: that long ago
        seconds = int(value if value >= 0 else reference + value)
        if not INT64_MIN <= seconds <= INT64_MAX:
            raise ValueError(f"{seconds} does not fit in a 64-bit integer")
        return seconds
    if not isinstance(value, str):
        raise ValueError(f"cannot convert {value!r} to a point in time")

    text = value.strip().lower()
    if text in TIME_NEVER_WORDS:
        return 0
    if text in TIME_NOW_WORDS:
        return int(reference)
    try:
        return parse_time_value(float(text) if "." in text else int(text), reference)
    except ValueError:
        pass
    match = _RELATIVE_TIME.match(text)
    if match is None or match.group("unit") not in TIME_UNITS:
        raise ValueError(
            f"{value!r} is not a point in time (a timestamp, 'now', 'never', '2 hours ago' or 'in 2 days')"
        )
    if match.group("in") and match.group("ago"):
        raise ValueError(f"{value!r} is both 'in' and 'ago'")
    offset = float(match.group("amount")) * TIME_UNITS[match.group("unit")]
    return int(reference - offset if match.group("ago") else reference + offset)


def parse_duration_value(value: Any) -> int:
    """
    A length of time, in whole seconds.

    `3600`, `"3600"`, `"1 hour"`, `"90 minutes"`, `"1.5 hours"`. A duration cannot run backwards, so a
    negative result is `0`: a stat that decrements more than it holds has no time left on it, it does not owe
    time. `"ago"` and `"in"` are points in time, not lengths, and are refused here.
    """
    if value is None:
        raise ValueError("None is not a valid duration")
    if isinstance(value, bool):
        raise ValueError(f"cannot convert {value!r} to a duration")
    if isinstance(value, (int, float)):
        if not _is_finite(value):
            raise ValueError(f"cannot convert {value!r} to a duration")
        return max(0, min(int(value), INT64_MAX))
    if not isinstance(value, str):
        raise ValueError(f"cannot convert {value!r} to a duration")

    text = value.strip().lower()
    try:
        return parse_duration_value(float(text) if "." in text else int(text))
    except ValueError:
        pass
    match = _RELATIVE_TIME.match(text)
    if match is None or match.group("unit") not in TIME_UNITS or match.group("in") or match.group("ago"):
        raise ValueError(f"{value!r} is not a duration (seconds, or '90 minutes')")
    return max(0, int(float(match.group("amount")) * TIME_UNITS[match.group("unit")]))


def format_duration(seconds: Any) -> str:
    """
    A duration as the website writes it: `3d 4h`, `2h 06m`, `45s`. Used by notification templates
    (`{format_duration(this.stats.humans_time)}`) so a chat message says hours rather than 9742.
    """
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return "0s"
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, rest = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {rest:02d}s"
    return f"{rest}s"


def display_value(value_type: Any, value: Any, now: float | None = None) -> str | None:
    """
    What a game plugin prints for a `duration` or a `time` value - `2h 06m`, `5m 10s ago`, `never` - or None for
    every other type, whose raw value already reads right.

    The plugins have no notion of a value's type: `!stats` showed "Play time | 7" for seven seconds and a
    point in time as a unix timestamp, where the website shows `7s` and `2 hours ago`. The replies a plugin
    renders carry this string next to the number (`display`, `display_values`) so they all read like the site.
    """
    kind = value_type.value if isinstance(value_type, Enum) else value_type
    if kind == "duration":
        return format_duration(value)
    if kind == "time":
        try:
            moment = int(value)
        except (TypeError, ValueError):
            return None
        if moment <= 0:
            return "never"
        ago = int((time.time() if now is None else now) - moment)
        return f"{format_duration(ago)} ago" if ago >= 0 else f"in {format_duration(-ago)}"
    return None


def _is_finite(value: int | float) -> bool:
    """False for inf / nan, and for an int too large to be a float."""
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


class ValueType(Enum):
    """Storage types used by stats and infos; entity infos add their target type as a tag."""

    INT = "int"
    FLOAT = "float"
    STRING = "string"
    BOOL = "bool"
    ENTITY = "entity"

    # A length of time in seconds, which `increment` adds to: how long a player was a human
    # (`humans_time` in games/css_ze.json). Stored as an int, shown as `3d 4h`.
    DURATION = "duration"

    # A point in time as a unix timestamp: when a map was last played (`last_played`). `absolute` sets it
    # (`"absolute": "now"`), and a negative number means that long ago - see parse_time_value().
    TIME = "time"

    def check(self, value: Any) -> bool:
        """True when `value` already is the right python type for this ValueType."""
        # bool is a subclass of int in python, so it has to be excluded explicitly
        if self is ValueType.BOOL:
            return isinstance(value, bool)
        if self in (ValueType.INT, ValueType.DURATION, ValueType.TIME):
            # a duration and a point in time are whole seconds; what else they ACCEPT is coerce()'s business
            return isinstance(value, int) and not isinstance(value, bool) and INT64_MIN <= value <= INT64_MAX
        if self is ValueType.FLOAT:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and _is_finite(value)
        return isinstance(value, str)

    @property
    def is_numeric(self) -> bool:
        """
        The value is a number: it sorts as one, it clamps with `min` / `max`, and a leaderboard can rank it.

        A duration and a point in time are seconds, so they are numbers here - `max` on a duration is a cap in
        seconds and the longest-played leaderboard is the duration sorted descending.
        """
        return self in (ValueType.INT, ValueType.FLOAT, ValueType.DURATION, ValueType.TIME)

    @property
    def is_cumulative(self) -> bool:
        """
        The value adds up over a window, which is what a period records a *change* of and an award ranks.

        A duration does (an hour this map plus an hour the next is two hours); a point in time does not - the
        difference between two timestamps is not something anybody "gained", so TIME is out, and a period that
        tried to award "most last_played" would be ranking clocks.
        """
        return self in (ValueType.INT, ValueType.FLOAT, ValueType.DURATION)

    def coerce(self, value: Any) -> Any:
        """
        Convert `value` to this type or raise ValueError.

        Rules can return floats for int stats (e.g. `damage / 10`).  We truncate toward
        zero like int() does.  Strings are never converted implicitly to numbers.
        Ints must fit in 64 bits and floats must be finite (see the storage limits above).
        """
        if value is None:
            raise ValueError("None is not a valid stat/info value")
        if self is ValueType.BOOL:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            raise ValueError(f"cannot convert {value!r} to bool")
        if self is ValueType.INT:
            if isinstance(value, (bool, int, float)):
                if isinstance(value, float) and not _is_finite(value):
                    raise ValueError(f"cannot convert {value!r} to int")
                result = int(value)
                if not INT64_MIN <= result <= INT64_MAX:
                    raise ValueError(f"{result} does not fit in a 64-bit integer")
                return result
            raise ValueError(f"cannot convert {value!r} to int")
        if self is ValueType.FLOAT:
            if isinstance(value, (bool, int, float)):
                if not _is_finite(value):
                    raise ValueError(f"{value!r} is not a finite number")
                return float(value)
            raise ValueError(f"cannot convert {value!r} to float")
        if self is ValueType.DURATION:
            return parse_duration_value(value)
        if self is ValueType.TIME:
            return parse_time_value(value)
        # STRING
        if isinstance(value, (str, int, float, bool)):
            return str(value)
        raise ValueError(f"cannot convert {value!r} to string")

    @property
    def column(self) -> str:
        """
        Which typed column of `pulsestats_stat_values` stores this type (numbers go to numeric
        columns, so leaderboards sort them as numbers, not as text).
        """
        return {
            ValueType.INT: "value_int",
            ValueType.BOOL: "value_int",  # booleans are stored as 0/1
            ValueType.FLOAT: "value_real",
            ValueType.STRING: "value_text",
            ValueType.ENTITY: "value_text",  # entity target_name is stored as text
            ValueType.DURATION: "value_int",  # whole seconds
            ValueType.TIME: "value_int",      # a unix timestamp in seconds
        }[self]


class Operation(Enum):
    """What a rule does to the current value (moved here from ValueResolver.py)."""

    INCREMENT = "increment"
    DECREMENT = "decrement"
    ABSOLUTE = "absolute"
