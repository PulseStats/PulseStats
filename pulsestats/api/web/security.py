"""
api/web/security.py

Passwords, session tokens and the login throttle of the panel. Standard library only (hashlib/hmac/secrets):
the daemon's requirements stay as they are, nothing has to be installed to run the API.

* Passwords: PBKDF2-HMAC-SHA256, stored as `pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>`. The format carries
  its own iteration count, so raising ITERATIONS later keeps old hashes verifiable (`needs_rehash` says when to
  re-save one after a successful login).
* Sessions: `secrets.token_urlsafe(32)` given to the browser once; only its SHA-256 is stored, exactly like a game
  server's token (`utils.common.hash_token`). An opaque token means a logout or a disabled user takes effect
  immediately, which a self-contained JWT cannot do.
* LoginThrottle: a few wrong passwords from one IP, or for one username, and it is ignored for a minute (same idea
  as core/StatsServer.py's auth throttle).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from pulsestats.utils.common import hash_token

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 240_000
SALT_BYTES = 16
SESSION_TOKEN_BYTES = 32
MIN_PASSWORD_LENGTH = 8


# ---- passwords -------------------------------------------------------------------------------------
def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"The password must be at least {MIN_PASSWORD_LENGTH} characters long")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{ALGORITHM}${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: Any, stored: Any) -> bool:
    """Constant-time comparison; False for anything that is not a hash this module wrote."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    try:
        algorithm, raw_iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != ALGORITHM:
            return False
        iterations = int(raw_iterations)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


def needs_rehash(stored: Any) -> bool:
    """True when the hash was written with fewer iterations than we use now (re-save it after a login)."""
    if not isinstance(stored, str):
        return True
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != ALGORITHM:
        return True
    try:
        return int(parts[1]) < ITERATIONS
    except ValueError:
        return True


# Checked when the username does not exist, so an unknown user costs the same PBKDF2 work as a wrong password:
# the response time does not tell which usernames exist.
_DUMMY_HASH = f"{ALGORITHM}${ITERATIONS}${'00' * SALT_BYTES}${'00' * 32}"


def verify_password_or_dummy(password: Any, stored: Any) -> bool:
    """verify_password(), doing the same work against a dummy hash when there is no stored one."""
    if not isinstance(stored, str):
        verify_password(password, _DUMMY_HASH)
        return False
    return verify_password(password, stored)


def generate_password(length: int = 18) -> str:
    """For the bootstrap administrator when no password was given."""
    return secrets.token_urlsafe(length)[:length]


# ---- session and server tokens ----------------------------------------------------------------------
def new_session_token() -> tuple[str, str]:
    """(token for the browser, sha256 hex to store)."""
    token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    return token, hash_token(token)


def new_server_token() -> tuple[str, str]:
    """(token for the game server's config, sha256 hex for pulsestats_servers.token_hash)."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


# ---- login throttle ---------------------------------------------------------------------------------
class LoginThrottle:
    """
    Failed logins per key in a sliding window of `window_seconds`. The login route counts two keys: the client IP
    and the username (`"user:<name>"`), so spreading attempts over many addresses does not help against one account.
    """

    # past this many keys, the ones with no recent failure are dropped (a flood of distinct keys must not grow memory)
    PRUNE_ABOVE = 10_000

    def __init__(self, max_attempts: int = 10, window_seconds: float = 60.0):
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = float(window_seconds)
        self._failures: dict[str, list[float]] = {}

    def is_blocked(self, *keys: str) -> bool:
        return any(len(self._recent(key)) >= self.max_attempts for key in keys)

    def note_failure(self, *keys: str) -> None:
        if len(self._failures) > self.PRUNE_ABOVE:
            self._prune()
        for key in keys:
            self._recent(key).append(time.monotonic())

    def reset(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)

    def _prune(self) -> None:
        now = time.monotonic()
        self._failures = {key: moments for key, moments in self._failures.items()
                          if moments and now - moments[-1] < self.window_seconds}

    def _recent(self, ip: str) -> list[float]:
        now = time.monotonic()
        recent = [moment for moment in self._failures.get(ip, []) if now - moment < self.window_seconds]
        if recent:
            self._failures[ip] = recent
        else:
            self._failures.pop(ip, None)
            recent = self._failures.setdefault(ip, [])
        return recent
