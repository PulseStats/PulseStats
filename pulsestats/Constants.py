"""
Constants.py

Values and enums several modules need. This module imports nothing from the project, so every module can import it
without creating an import cycle (keep it that way).
"""
from __future__ import annotations

import math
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

    def check(self, value: Any) -> bool:
        """True when `value` already is the right python type for this ValueType."""
        # bool is a subclass of int in python, so it has to be excluded explicitly
        if self is ValueType.BOOL:
            return isinstance(value, bool)
        if self is ValueType.INT:
            return isinstance(value, int) and not isinstance(value, bool) and INT64_MIN <= value <= INT64_MAX
        if self is ValueType.FLOAT:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and _is_finite(value)
        return isinstance(value, str)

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
        }[self]


class Operation(Enum):
    """What a rule does to the current value (moved here from ValueResolver.py)."""

    INCREMENT = "increment"
    DECREMENT = "decrement"
    ABSOLUTE = "absolute"
