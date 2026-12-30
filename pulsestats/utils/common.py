"""
utils/common.py

Small helpers: data validation, IP whitelist, tokens, JSON and time, dotted dicts, identifiers.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import re
import time
from datetime import datetime, timezone
from collections.abc import Callable, Mapping
from typing import Any


# --------------------------------------------------------------------------------------
# Data validation (used by every `register` request)
# --------------------------------------------------------------------------------------

def validate_data(fields: dict[str, dict], data: Mapping[str, Any]) -> None:
    """
    Validate `data` against a FIELDS description like the ones of the definition classes:

        {"key": {"essential": True, "validator": callable, "error_msg": "..."}}

    A missing essential key is an error; an optional key is only validated when it is present.
    A validator that raises counts as "invalid" and is reported with the field's own error message.
    """
    for key, config in fields.items():
        if key not in data:
            if config.get("essential"):
                raise ValueError(f"Data is missing essential key: '{key}'.")
            continue  # optional + absent -> nothing to validate

        validator: Callable[[Any], bool] | None = config.get("validator")
        if validator is None:
            continue

        try:
            valid = bool(validator(data[key]))
        except Exception:
            valid = False

        if not valid:
            raise ValueError(config.get("error_msg", f"Invalid value for key: '{key}'."))


# --------------------------------------------------------------------------------------
# IP whitelist
# --------------------------------------------------------------------------------------

def is_ip_in_cidr(ip: str, network: str) -> bool:
    """
    True when `ip` is inside `network` ("10.0.0.0/8", IPv4 or IPv6) or equals it ("1.2.3.4").
    A malformed entry or address never matches.
    """
    try:
        address = ipaddress.ip_address(ip)
        # IPv4 connections on a dual-stack socket show up as ::ffff:1.2.3.4
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        # strict=False so "10.0.0.5/8" is accepted; a bare "1.2.3.4" becomes a /32 host.
        return address in ipaddress.ip_network(network, strict=False)
    except ValueError:
        # malformed whitelist entry or malformed address -> never allow
        return False


def is_ip_whitelisted(ip: str, whitelist: list[str]) -> bool:
    """Loopback is always allowed; any other address must match an entry of the whitelist."""
    try:
        address = ipaddress.ip_address(ip)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if address.is_loopback:
            return True
    except ValueError:
        return False
    return any(is_ip_in_cidr(ip, entry) for entry in whitelist)


# --------------------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------------------

def hash_token(token: str) -> str:
    """
    Server tokens are stored HASHED (sha256 hex, 64 chars) in
    `pulsestats_servers.token_hash`.  The panel shows the raw token once when the server
    is created.  If the database leaks, the attacker still cannot connect as your servers.
    Tokens are long random strings, so a fast hash is fine (no need for bcrypt here).
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------
# JSON / time helpers
# --------------------------------------------------------------------------------------

def json_loads_maybe(value: Any, default: Any = None) -> Any:
    """
    mysql.connector returns JSON columns as str/bytes, not as dicts: decode them (`default` for NULL or invalid JSON).
    """
    if value is None:
        return default
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    try:
        if isinstance(value, (bytes, bytearray)):
            value = value.decode("utf-8")       # invalid UTF-8 is a UnicodeDecodeError, a ValueError
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def utcnow() -> datetime:
    """
    Naive UTC datetime. The DB connection is set to time_zone '+00:00' so everything
    is stored in UTC. (datetime.utcnow() is deprecated since Python 3.12.)
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now_ts() -> float:
    return time.time()


def from_unix(ts: float | int | None) -> datetime:
    """Convert the `time` the plugin sends (unix seconds, may be fractional)."""
    if ts is None:
        return utcnow()
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, TypeError, ValueError):     # TypeError: a list or an object, `"time": []`
        return utcnow()


# --------------------------------------------------------------------------------------
# Dict helpers (server config uses dotted keys: "css_zescape.human_damage_points")
# --------------------------------------------------------------------------------------

def flatten_dict(data: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """{"a": {"b": 1}} -> {"a.b": 1}"""
    flat: dict[str, Any] = {}
    for key, value in data.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, Mapping):
            flat.update(flatten_dict(value, full))
        else:
            flat[full] = value
    return flat


def unflatten_dict(flat: Mapping[str, Any]) -> dict[str, Any]:
    """{"a.b": 1} -> {"a": {"b": 1}}"""
    nested: dict[str, Any] = {}
    for dotted, value in flat.items():
        parts = dotted.split(".")
        node = nested
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value
    return nested


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursive merge, used by Config: built-in defaults < database settings < environment."""
    result: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def merge_patch(target: Any, patch: Any) -> Any:
    """
    JSON Merge Patch (RFC 7386), used by the `edit` request: objects are merged recursively, a null value removes the
    key, anything else (numbers, strings, lists) replaces it. Returns a new value; `target` is not modified.
    """
    if not isinstance(patch, Mapping):
        return copy.deepcopy(patch)
    result: dict[str, Any] = copy.deepcopy(dict(target)) if isinstance(target, Mapping) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def check_patch_keys(patch: Mapping[str, Any], allowed: tuple[str, ...] | set[str], what: str) -> None:
    """The top-level keys an `edit` may change; keys that identify the definition can never change."""
    unknown = sorted(k for k in patch if k not in allowed)
    if unknown:
        raise ValueError(f"cannot edit {', '.join(unknown)} of a {what} (editable: {', '.join(sorted(allowed))})")


# --------------------------------------------------------------------------------------
# Identifiers and target names
# --------------------------------------------------------------------------------------
# Codes/keys end up inside expressions (`attacker.stats.kills`) and in SQL columns
# keyed by name, so they must be plain identifiers. They also must NOT start with '_'
# because the Evaluator refuses names/attributes starting with an underscore.
IDENTIFIER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

MAX_TARGET_NAME = 128          # pulsestats_entities.target_name is a VARCHAR(128)


def is_identifier(value: Any) -> bool:
    # fullmatch: with match(), `$` also matches before a final "\n", so "kills\n" passed
    return isinstance(value, str) and IDENTIFIER_RE.fullmatch(value) is not None


class VersionedDict(dict):
    """
    A dict that counts its changes (#263): `version` moves on every write, so a cache built from it can tell it
    is stale by comparing one int instead of rebuilding or diffing what it read.

    Every mutating method of dict is covered. Reading costs exactly what a dict read costs.
    """
    __slots__ = ("version",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.version = 0

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        self.version += 1

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(key)
        self.version += 1

    def pop(self, *args: Any) -> Any:
        self.version += 1
        return super().pop(*args)

    def popitem(self) -> Any:
        self.version += 1
        return super().popitem()

    def clear(self) -> None:
        super().clear()
        self.version += 1

    def update(self, *args: Any, **kwargs: Any) -> None:
        super().update(*args, **kwargs)
        self.version += 1

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self.version += 1
        return super().setdefault(key, default)

    def __ior__(self, other: Any) -> VersionedDict:
        self.update(other)
        return self


def parse_column_flag(raw: Any, key: str, flag: str) -> bool | int | None:
    """
    A `value_config` flag that makes a value a column of some table: `true`, or a column number from 1.

    `true` shows it, a number from 1 shows it at that place (1 is the first column), and `false` or nothing
    leaves it out - None here. `scoreboard` (the online scoreboard) and `ranking` (an info's place in its type's
    listing and leaderboard, #274) are both read with it.
    """
    if raw is None or raw is False:
        return None
    if raw is True:
        return True
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    raise ValueError(f"'{flag}' of '{key}' must be true, false or a column number from 1")


def parse_scoreboard(raw: Any, key: str) -> bool | int | None:
    """
    `value_config.scoreboard` of a stat or an info: whether the website's online scoreboard shows it as a column.

    `true` shows it, a number from 1 shows it at that place (1 is the first column), and `false` or nothing
    leaves it out - None here. It lives in the value_config, like a stat's `category`, because it is something
    the pack says about how a value is presented, and the value_config is what packs, the definitions API and
    the panel's editor already carry whole: no column and no migration for a presentation choice.
    """
    if raw is None or raw is False:
        return None
    if raw is True:
        return True
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    raise ValueError(f"'scoreboard' of '{key}' must be true, false or a column number from 1")


def valid_target_name(name: Any) -> str | None:
    """An entity's target_name (a SteamID64 may come as a number), stripped; None when it cannot name an entity."""
    if isinstance(name, bool) or not isinstance(name, (str, int)):
        return None
    name = str(name).strip()
    if not name or len(name) > MAX_TARGET_NAME or any(ord(c) < 32 for c in name):
        return None
    return name


def is_bot_id(unique_id: Any) -> bool:
    """
    Whether a player id belongs to a bot: SourceMod's auth id for one is "BOT".

    Here rather than in player/PlayerManager.py because a Player entity answers `is_bot` from its target_name
    too (an expression reads `player.is_bot`), and the entity must not import the session manager that imports
    it. PlayerManager re-exports it, so `from pulsestats.player.PlayerManager import is_bot_id` still works.
    """
    return isinstance(unique_id, str) and unique_id.upper().startswith("BOT")


# A client Steam has not validated, on a server whose UnvalidatedPlayers is 2 (#737): the core names them in an event
# by `ANON_<userid>`, so the event still counts for the validated players it names. Never a player entity, never a
# session: the daemon gives a rule a stand-in to read instead (PlayerManager.anonymous_standin).
ANONYMOUS_ID_PREFIX = "ANON_"


def is_anonymous_id(unique_id: Any) -> bool:
    """Whether a player id is the stand-in of an unvalidated client (`ANON_<userid>`), not anybody's id."""
    return isinstance(unique_id, str) and unique_id.strip().upper().startswith(ANONYMOUS_ID_PREFIX)


# ======================================================================================
# SteamIDs
# ======================================================================================
# A player's target_name is their SteamID64. The same account has three other spellings people
# actually use - a SourceMod config wants STEAM_0:... (or STEAM_1:..., by the game), a plugin or an
# API wants [U:1:...] or the bare account id - and converting between them by hand is exactly the
# kind of arithmetic nobody should do twice. Bots have no SteamID, so every function here answers None for one.
STEAM64_BASE = 76561197960265728       # the first SteamID64 of the public universe

# The games whose servers write a Steam2 id as STEAM_1:... The others write STEAM_0:... for the same
# account: SourceMod's gamedata sets UseInvalidUniverseInSteam2IDs on their engines (core.games/engine.*.txt).
STEAM_1_GAMES = frozenset({"csgo", "l4d", "l4d2", "nd"})


def steam_account_id(target_name: Any) -> int | None:
    """
    The 32-bit account id inside a SteamID64, or None when `target_name` is not one.

    Anything that is not a plausible SteamID64 - a bot's "BOT_Jerry", a weapon's "ak47", a number
    below the public-universe base - is None rather than a nonsensical negative id.
    """
    text = str(target_name).strip() if isinstance(target_name, (str, int)) and not isinstance(target_name, bool) else ""
    if not text.isdigit():
        return None
    value = int(text)
    if value <= STEAM64_BASE:
        return None
    account_id = value - STEAM64_BASE
    return account_id if account_id < 2**32 else None


# The spellings parse_steam_id() reads: STEAM_X:Y:Z, [U:1:N] (brackets optional), a profile URL with the SteamID64
_STEAM2 = re.compile(r"^STEAM_[0-5]:([01]):(\d{1,10})$", re.IGNORECASE)
_STEAM3 = re.compile(r"^\[?U:1:(\d{1,10})\]?$", re.IGNORECASE)
_STEAM_PROFILE = re.compile(r"^(?:https?://)?(?:www\.)?steamcommunity\.com/profiles/(\d{17})/?(?:[?#].*)?$",
                            re.IGNORECASE)


def parse_steam_id(text: Any) -> str | None:
    """
    The SteamID64 of whatever spelling of a SteamID somebody pasted, or None when `text` is not one: the
    reverse of steam_ids(), for a search box (the global player search).

      STEAM_1:1:150507906, STEAM_0:1:150507906, [U:1:301015813], U:1:301015813,
      76561198261281541, https://steamcommunity.com/profiles/76561198261281541  ->  "76561198261281541"

    A bare account id (301015813) is deliberately NOT read as one: a player called "1337" would otherwise be
    looked up as an account. A vanity URL (/id/name) is not either - resolving it needs the Steam Web API.
    """
    if not isinstance(text, str):
        return None
    value = text.strip()
    profile = _STEAM_PROFILE.match(value)
    if profile:
        value = profile.group(1)
    if value.isdigit():
        return str(int(value)) if steam_account_id(value) is not None else None
    steam2 = _STEAM2.match(value)
    if steam2:
        account_id = int(steam2.group(2)) * 2 + int(steam2.group(1))
    else:
        steam3 = _STEAM3.match(value)
        if not steam3:
            return None
        account_id = int(steam3.group(1))
    if not 0 < account_id < 2**32:
        return None
    return str(STEAM64_BASE + account_id)


def search_steam64(text: Any) -> str | None:
    """
    The SteamID64 a player search may also mean: any spelling parse_steam_id() reads, and a bare account id too
    (`301015813`, the number a Steam3 id holds and some tools print alone). Unlike parse_steam_id() it is an
    **extra** match, never the only one: a search for "1337" still finds the player called 1337, and also the
    account 1337 when there is one. None when the text is no SteamID at all.
    """
    steam64 = parse_steam_id(text)
    if steam64 is not None or not isinstance(text, str):
        return steam64
    value = text.strip()
    if value.isdigit() and len(value) <= 10 and 0 < int(value) < 2**32:
        return str(STEAM64_BASE + int(value))
    return None


def steam_ids(target_name: Any, game: str = "") -> dict[str, str] | None:
    """
    Every spelling of one SteamID: `{"steam64", "steam32", "steam3", "account_id"}`, or None for a
    target name that is not a SteamID64.

      76561198261281541 -> STEAM_0:1:150507906, [U:1:301015813], 301015813

    `steam32` is the `STEAM_X:Y:Z` text as the servers of `game` (its short name) write it: X is 1 on the
    STEAM_1_GAMES, 0 on the others; `steam3` is the `[U:1:N]` form. Both are derived, never stored: the
    SteamID64 is the identity.
    """
    account_id = steam_account_id(target_name)
    if account_id is None:
        return None
    return {
        "steam64": str(int(str(target_name).strip())),
        "steam32": f"STEAM_{int(game in STEAM_1_GAMES)}:{account_id % 2}:{account_id // 2}",
        "steam3": f"[U:1:{account_id}]",
        "account_id": str(account_id),
    }
