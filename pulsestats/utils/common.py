"""
utils/common.py

Every function here is either fixed from your original or new.  Tags used in comments:
  [FIX]     a bug in the original, with the reason
  [NEW]     something that did not exist
  [REMOVED] something I deleted (and why)
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import ipaddress
import json
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping


# --------------------------------------------------------------------------------------
# Data validation (used by every `register` request)
# --------------------------------------------------------------------------------------

def validate_data(fields: dict[str, dict], data: Mapping[str, Any]) -> None:
    """
    Validate `data` against a FIELDS description like the ones in your classes:

        {"key": {"essential": True, "validator": callable, "error_msg": "..."}}

    [FIX] The original called the validator even when an OPTIONAL key was missing.
    `validator(None)` is False for things like `isinstance(x, bool)`, so registering a
    stat without the optional `is_hidden` raised "Invalid value for key".  Optional keys
    are now only validated when they are present.

    [FIX] A validator that raises (e.g. `ValueType(x) in ValueType` raises ValueError for
    an unknown string) is now treated as "invalid" and reported with the field's own
    error message, instead of leaking a confusing traceback.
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
    True when `ip` is inside `network` ("10.0.0.0/8") or equals it ("1.2.3.4").

    [FIX] Original bugs, all of them security relevant:
      * an entry WITHOUT "/" returned True -> a whitelist entry like "1.2.3.4" allowed
        EVERY address;
      * `cidr <= 0` returned True as well;
      * `int(parts[0])` was called on a dotted string -> ValueError on the first real
        entry, and ipv4_to_int() was then called with an int;
      * IPv6 was not supported at all.
    The stdlib `ipaddress` module does all of this correctly, so ipv4_to_int() is gone.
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
    """[NEW] Loopback is always allowed (as in your original); everything else must match."""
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
    [NEW] Server tokens are stored HASHED (sha256 hex, 64 chars) in
    `pulsestats_servers.token_hash`.  The panel shows the raw token once when the server
    is created.  If the database leaks, the attacker still cannot connect as your servers.
    Tokens are long random strings, so a fast hash is fine (no need for bcrypt here).
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    """[NEW] Constant-time comparison (the original used `==` in a linear scan)."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# --------------------------------------------------------------------------------------
# JSON / time helpers
# --------------------------------------------------------------------------------------

def json_loads_maybe(value: Any, default: Any = None) -> Any:
    """
    [NEW] mysql.connector returns JSON columns as str/bytes (not dict).  The original code
    used them as dicts directly (`value_config.get("type")`), which would crash.
    """
    if value is None:
        return default
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def utcnow() -> datetime:
    """
    [NEW] Naive UTC datetime. The DB connection is set to time_zone '+00:00' so everything
    is stored in UTC. (datetime.utcnow() is deprecated since Python 3.12.)
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now_ts() -> float:
    return time.time()


def from_unix(ts: float | int | None) -> datetime:
    """[NEW] Convert the `time` the plugin sends (unix seconds, may be fractional)."""
    if ts is None:
        return utcnow()
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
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
    """[NEW] Used by Config to merge built-in defaults with config.json."""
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

# [REMOVED] tuple_to_dict(): DatabaseHandler now returns dict rows (cursor(dictionary=True)),
#           so converting tuples with a list of column names is no longer needed.
# [REMOVED] ipv4_to_int(): replaced by the `ipaddress` module (see is_ip_in_cidr).


# --------------------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------------------
import re as _re

# [NEW] Codes/keys end up inside expressions (`attacker.stats.kills`) and in SQL columns
# keyed by name, so they must be plain identifiers. They also must NOT start with '_'
# because the Evaluator refuses names/attributes starting with an underscore.
IDENTIFIER_RE = _re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def is_identifier(value: Any) -> bool:
    return isinstance(value, str) and IDENTIFIER_RE.match(value) is not None
