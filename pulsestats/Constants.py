"""
Constants.py  (was an EMPTY file in the original project)

[NEW] This file now holds the small things that several modules need.

Why this matters (original bug): `ValueType` lived inside entity/EntityManager.py and
`Operation` lived inside resolvers/ValueResolver.py.  entity/info/info.py and
entity/stat/stat.py imported `ValueType` from EntityManager.py, while EntityManager.py
imported info/manager.py -> info.py again.  That is a CIRCULAR IMPORT, Python raised
ImportError before the daemon even started.  Shared enums must live in a leaf module that
imports nothing from the project, which is what this file is.
"""
from __future__ import annotations

import math
from enum import Enum
from typing import Any

# --------------------------------------------------------------------------------------
# Network protocol
# --------------------------------------------------------------------------------------

# [NEW] The game-server plugin sends its protocol version in the handshake. If we ever
# change the wire format we can refuse (or adapt to) old plugins instead of crashing.
PROTOCOL_VERSION: int = 1

# [CHANGED] Same 1 MB limit you had in StatsServer.recv_message, just named.
MAX_PACKET_SIZE: int = 1_000_000

# [NEW] A connection that never sends its token must not hold a task forever.
HANDSHAKE_TIMEOUT_SECONDS: float = 10.0

# [NEW] If a game server says nothing (not even a "ping") for this long we drop it.
# The plugin should send {"method": "ping"} every IDLE_TIMEOUT_SECONDS / 3.
IDLE_TIMEOUT_SECONDS: float = 120.0

# --------------------------------------------------------------------------------------
# Built-in entity types. Every game always has these two (created automatically).
# --------------------------------------------------------------------------------------
PLAYER_ENTITY_TYPE: str = "player"

# [NEW] The "is the server an entity?" answer: yes. A server is represented by an entity
# of this type (key = server short_name) so events like round_end / map_start can have
# stats, while the `Server` python object stays the connection/infrastructure object.
SERVER_ENTITY_TYPE: str = "server"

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
    """The four value types a stat/info can have (moved here from EntityManager.py)."""

    INT = "int"
    FLOAT = "float"
    STRING = "string"
    BOOL = "bool"

    def check(self, value: Any) -> bool:
        """True when `value` already is the right python type for this ValueType."""
        # [NOTE] bool is a subclass of int in python, so it has to be excluded explicitly
        # (you already did that in the original check_value(), I kept the idea).
        if self is ValueType.BOOL:
            return isinstance(value, bool)
        if self is ValueType.INT:
            return isinstance(value, int) and not isinstance(value, bool) and INT64_MIN <= value <= INT64_MAX
        if self is ValueType.FLOAT:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and _is_finite(value)
        return isinstance(value, str)

    def coerce(self, value: Any) -> Any:
        """
        [NEW] Convert `value` to this type or raise ValueError.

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
        [NEW] Which typed column of `pulsestats_stat_values` stores this type.
        (The original used one VARCHAR(32) `stat_value` column, which sorts numbers as
        text so '9' > '10000' and leaderboards were wrong.)
        """
        return {
            ValueType.INT: "value_int",
            ValueType.BOOL: "value_int",  # booleans are stored as 0/1
            ValueType.FLOAT: "value_real",
            ValueType.STRING: "value_text",
        }[self]


class Operation(Enum):
    """What a rule does to the current value (moved here from ValueResolver.py)."""

    INCREMENT = "increment"
    DECREMENT = "decrement"
    ABSOLUTE = "absolute"
