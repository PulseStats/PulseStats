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
* LoginThrottle: a few wrong passwords from one address, or from one address for one username, and it is ignored
  for a minute (same idea as core/StatsServer.py's auth throttle). A username is never locked for everybody.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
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
# The username alone may collect this many times MaxLoginAttemptsPerMinute before it is refused anything, and even
# then only to the addresses that already failed for it (LoginThrottle). Ten: one person mistyping never gets near
# it, a guesser spread over many addresses does.
USERNAME_FACTOR = 10


def throttle_address(ip: str) -> str:
    """
    The part of a client address the throttle counts: an IPv4 address as it is, an IPv6 one by its /64 (what one
    subscriber is given, so walking through the addresses of a /64 does not reset the count).
    """
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


class LoginAttempt:
    """One sign-in in progress, already counted by the throttle. Say how it ended: failed(), succeeded(), or release()."""

    def __init__(self, throttle: LoginThrottle, keys: tuple[str, ...], moment: float):
        self._throttle = throttle
        self.keys = keys
        self._moment = moment
        self._settled = False

    def failed(self) -> None:
        """A wrong password (or a disabled account): the count taken at the start stays, as the failure."""
        self._settled = True
        self._throttle._keep(self.keys, self._moment)

    def succeeded(self) -> None:
        self._settled = True
        self._throttle.reset(*self.keys)

    def release(self) -> None:
        """Neither (an error, or a right password the panel still refuses): the count is taken back."""
        if not self._settled:
            self._settled = True
            self._throttle._forget(self.keys, self._moment)


class LoginThrottle:
    """
    Failed logins in a sliding window of `window_seconds`, on three keys:

    * the client address (`throttle_address`), `max_attempts`: over it, that address is refused;
    * the address and the username together, `max_attempts` too: signing in to one's own account clears the
      address, it does not buy more guesses at somebody else's;
    * the username alone, `max_attempts * USERNAME_FACTOR`: over it, only the addresses that already failed for
      that username are refused, so a guesser spread over many addresses gets one try per address per window. It
      is never a lock on the account itself: anybody can type wrong passwords for 'admin', and the administrator,
      from an address that has not failed, must still get in.

    An attempt is counted when it STARTS (`begin`), not when the password check says no. The check is a slow
    PBKDF2 off the event loop: counted afterwards, a burst of parallel requests would all pass a test made before
    any of them failed. The attempt then says how it ended (LoginAttempt).
    """

    # past this many keys, the ones with no recent failure are dropped (a flood of distinct keys must not grow memory)
    PRUNE_ABOVE = 10_000

    def __init__(self, max_attempts: int = 10, window_seconds: float = 60.0):
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = float(window_seconds)
        self._failures: dict[str, list[float]] = {}

    @staticmethod
    def keys(ip: str, username: str) -> tuple[str, str, str]:
        address = throttle_address(ip)
        name = str(username or "").lower()
        return f"ip:{address}", f"pair:{address}|{name}", f"user:{name}"

    def is_blocked(self, ip: str, username: str) -> bool:
        address_key, pair_key, user_key = self.keys(ip, username)
        pair = len(self._recent(pair_key))
        if len(self._recent(address_key)) >= self.max_attempts or pair >= self.max_attempts:
            return True
        return pair > 0 and len(self._recent(user_key)) >= self.max_attempts * USERNAME_FACTOR

    def begin(self, ip: str, username: str) -> LoginAttempt | None:
        """The attempt, counted from now on; None when this address may not try this username right now."""
        if self.is_blocked(ip, username):
            return None
        keys = self.keys(ip, username)
        moment = time.monotonic()
        self.note_failure(*keys, moment=moment)
        return LoginAttempt(self, keys, moment)

    def note_failure(self, *keys: str, moment: float | None = None) -> None:
        if len(self._failures) > self.PRUNE_ABOVE:
            self._prune()
        moment = time.monotonic() if moment is None else moment
        for key in keys:
            self._recent(key).append(moment)

    def reset(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)

    def _keep(self, keys: tuple[str, ...], moment: float) -> None:
        # a success on the same username meanwhile may have reset the key: the failure is put back
        for key in keys:
            recent = self._recent(key)
            if moment not in recent:
                recent.append(moment)

    def _forget(self, keys: tuple[str, ...], moment: float) -> None:
        for key in keys:
            recent = self._failures.get(key)
            if recent and moment in recent:
                recent.remove(moment)

    def _prune(self) -> None:
        now = time.monotonic()
        self._failures = {key: moments for key, moments in self._failures.items()
                          if moments and now - max(moments) < self.window_seconds}

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        recent = [moment for moment in self._failures.get(key, []) if now - moment < self.window_seconds]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
            recent = self._failures.setdefault(key, [])
        return recent
