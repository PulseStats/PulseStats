"""
api/web/context.py

The state the routes share: the running daemon (`handler`), the panel's SQL (`web_repository`), the WebAPI
settings and the login throttle. One instance is built by `start_api()` and put on `app.state.context`, so a
route reaches everything through `Depends(get_context)` and nothing needs a module-level global.

`Viewer` is who is asking: a signed-in panel user, or the anonymous visitor with the role named by
`WebAPI.AnonymousRole`. `viewer.can("servers.manage")` is the only question the routes ask.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence, TYPE_CHECKING

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.avatar_data import AvatarData
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.security import MIN_PASSWORD_LENGTH, LoginThrottle, generate_password, hash_password
from pulsestats.updater import updates_dir
from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler

logger = logging.getLogger("pulsestats.webapi")

# The environment variable that gives the bootstrap administrator its password (instead of a generated one).
ADMIN_PASSWORD_ENV = "PULSESTATS_WEB_ADMIN_PASSWORD"
ADMIN_PASSWORD_FILE_ENV = "PULSESTATS_WEB_ADMIN_PASSWORD_FILE"


def admin_password_file() -> Path:
    """
    Where a generated first password is written. By default in updates/, the one folder every installation already
    keeps writable by the daemon and across a recreated container (a volume in Docker, /app/updates); the updater
    only ever reads the folders in it that hold a VERSION file.
    """
    return Path(os.environ.get(ADMIN_PASSWORD_FILE_ENV) or updates_dir() / "admin-password.txt")


def _write_private(path: Path, text: str) -> None:
    """`text` in `path`, readable and writable by this user only (0600) from the moment it exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)                     # O_CREAT keeps the mode of a file that is already there
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as out:
        out.write(text)


@dataclass
class Viewer:
    """Who is making the request."""

    username: str
    role_name: str
    granted: list[str] = field(default_factory=list)      # the role's raw permission strings ("*", "servers.*", ...)
    user_id: int | None = None
    session_id: int | None = None
    display_name: str = ""
    email: str | None = None
    steam_id: str | None = None

    @property
    def is_authenticated(self) -> bool:
        return self.user_id is not None

    def can(self, permission: str) -> bool:
        return perms.has_permission(self.granted, permission)

    def to_dict(self) -> dict[str, Any]:
        return {
            "authenticated": self.is_authenticated,
            "id": self.user_id,
            "username": self.username,
            "display_name": self.display_name or self.username,
            "email": self.email,
            "steam_id": self.steam_id,
            "role": self.role_name,
            "granted": list(self.granted),
            # every concrete permission, and "*" itself for a full administrator: the panel's can("*") is how it
            # knows (the Update button of Settings > Version), and the expanded list alone never contained it
            "permissions": perms.expand(self.granted)
            + ([perms.WILDCARD] if perms.has_permission(self.granted, perms.WILDCARD) else []),
        }


ANONYMOUS_USERNAME = "anonymous"
_TOUCH_INTERVAL_SECONDS = 60.0


class WebContext:
    def __init__(self, handler: PulseStatsHandler, web_repository: WebRepository | None = None):
        self.handler = handler
        self.config = handler.config
        self.settings: dict[str, Any] = dict(self.config.get("WebAPI", {}) or {})
        self.repository = handler.repository                       # the daemon's repository (reused, never duplicated)
        self.web_repository = web_repository
        self.throttle = LoginThrottle(int(self.settings.get("MaxLoginAttemptsPerMinute", 10) or 10))
        self._anonymous_role: tuple[str, list[str]] | None = None
        # The panel's blocking work (SQL, password hashing) runs on its OWN few threads, never on the daemon's
        # default executor: a burst of page loads cannot delay a flush or an entity load. The semaphore keeps the
        # calls in flight at or below the panel's connection pool, which raises instead of waiting when exhausted.
        workers = max(1, int(self.settings.get("DatabasePoolSize", 4) or 4))
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="webapi")
        self._slots = asyncio.Semaphore(workers)
        # Sign-ins checking a password at the same time (routes/auth.py), at most 2 and half the threads: PBKDF2
        # is CPU work, and a burst of logins must leave the other pages, and the daemon, threads to run on.
        self.login_slots = asyncio.Semaphore(max(1, min(2, workers // 2)))
        self._touched: dict[int, float] = {}
        self.users_lock = asyncio.Lock()
        self.update_lock = asyncio.Lock()       # one update is installed at a time (routes/admin.py update_install)
        # pictures as `data:` URIs, for the places a URL cannot be followed - a signature SVG is sealed when a
        # browser loads it through <img>, so an avatar has to be part of the document (#238). One per app, so
        # its cache is shared and a run of signatures for one player is one read or one GET.
        self.avatars = AvatarData(self.settings.get("ImagesPath"))
        self._cache: dict[Any, tuple[float, Any]] = {}        # user changes that check "the last administrator" run one at a time
        self._refreshing: dict[Any, asyncio.Task[Any]] = {}   # refreshed_async(): the computation under way, per key

    # ---- settings ---------------------------------------------------------------------------
    def setting(self, key: str, default: Any = None) -> Any:
        value = self.settings.get(key, default)
        return default if value is None else value

    @property
    def cookie_name(self) -> str:
        return str(self.setting("SessionCookieName", "pulsestats_session"))

    @property
    def session_ttl(self) -> timedelta:
        return timedelta(hours=float(self.setting("SessionTTLHours", 72)))

    def clamp_limit(self, limit: int | None) -> int:
        default = int(self.setting("DefaultPageSize", 50))
        maximum = int(self.setting("MaxPageSize", 500))
        return max(1, min(int(limit or default), maximum))

    # ---- database (the routes never block the event loop) -----------------------------------
    async def run(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        async with self._slots:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(self._executor, functools.partial(function, *args, **kwargs))

    async def cached(self, key: Any, ttl_seconds: float, function: Callable[..., Any], *args: Any) -> Any:
        """
        run(function, *args), reusing the result for `ttl_seconds`: for the public pages' COUNT(*) totals, which
        anonymous visitors could otherwise trigger on the biggest tables at every request.
        """
        return await self.cached_async(key, ttl_seconds, lambda: self.run(function, *args))

    async def cached_async(self, key: Any, ttl_seconds: float, make: Callable[[], Awaitable[Any]]) -> Any:
        """
        cached() for a payload that is several awaits rather than one call (the dashboard's totals, a server's
        "best of" card): `make()` is awaited on a miss and its result reused for `ttl_seconds`.
        """
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < ttl_seconds:
            return hit[1]
        value = await make()
        if len(self._cache) > 1_000:
            self._cache.clear()
        self._cache[key] = (now, value)
        return value

    async def refreshed(self, key: Any, ttl_seconds: float, function: Callable[..., Any], *args: Any) -> Any:
        """cached() kept fresh the way refreshed_async() does: one query nobody should wait for twice (a COUNT(*))."""
        return await self.refreshed_async(key, ttl_seconds, lambda: self.run(function, *args))

    async def refreshed_async(self, key: Any, ttl_seconds: float, make: Callable[[], Awaitable[Any]]) -> Any:
        """
        cached_async() for a payload slow enough that nobody should wait for it twice (a ranking by a formula, which
        computes every player): past `ttl_seconds` the value kept is still answered, and ONE task makes the next
        one meanwhile. Only a reader who finds nothing kept waits, and readers who arrive while it is being made
        wait for that same task; one who leaves does not stop it for the others. A failed make() keeps nothing:
        the next reader tries again.
        """
        hit = self._cache.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl_seconds:
            return hit[1]
        task = self._refreshing.get(key)
        if task is None:
            task = asyncio.create_task(self._refresh(key, make))
            self._refreshing[key] = task
            # read here, so a failure nobody waited for (the stale value was answered) is not "never retrieved"
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
        if hit is not None:
            return hit[1]
        return await asyncio.shield(task)

    async def _refresh(self, key: Any, make: Callable[[], Awaitable[Any]]) -> Any:
        try:
            value = await make()
            if len(self._cache) > 1_000:
                self._cache.clear()
            self._cache[key] = (time.monotonic(), value)
            return value
        except Exception:
            logger.exception("Refreshing %r failed", key)
            raise
        finally:
            self._refreshing.pop(key, None)

    def invalidate(self, key: Any) -> None:
        """Drop a cached() entry because the thing behind it was just written (the website's own settings)."""
        self._cache.pop(key, None)

    def close(self) -> None:
        """The app is shutting down: let the panel's threads finish on their own."""
        for task in list(self._refreshing.values()):
            task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ---- the anonymous viewer ---------------------------------------------------------------
    async def anonymous(self) -> Viewer:
        """
        The visitor who is not signed in. `WebAPI.AnonymousRole` names the role they get (default "Viewer", so the
        public stats pages work without a login); an empty setting gives them nothing and everything needs a login.
        """
        role_name = str(self.setting("AnonymousRole", "") or "")
        granted: list[str] = []
        if role_name and self.web_repository is not None:
            if self._anonymous_role is None or self._anonymous_role[0] != role_name:
                row = await self.run(self.web_repository.get_role_by_name, role_name)
                self._anonymous_role = (role_name, list(row["permissions"]) if row else [])
                if row is None:
                    logger.warning("WebAPI.AnonymousRole '%s' does not exist: visitors get no permission", role_name)
            granted = list(self._anonymous_role[1])
        return Viewer(username=ANONYMOUS_USERNAME, role_name=role_name or "", granted=granted)

    def forget_anonymous_role(self) -> None:
        """Called when a role changed, so the cached anonymous permissions are read again."""
        self._anonymous_role = None

    # ---- audit ------------------------------------------------------------------------------
    async def audit(self, viewer: Viewer, action: str, target: str = "", detail: Any = None, ip: str = "") -> None:
        if self.web_repository is None:
            return
        try:
            await self.run(self.web_repository.add_audit, viewer.user_id, viewer.username, action, target, detail, ip)
        except Exception:
            logger.exception("Could not write the audit entry %s (%s)", action, target)

    # ---- startup ----------------------------------------------------------------------------
    async def bootstrap(self, admin_password: str | None = None) -> None:
        """
        Make sure the panel is usable: the built-in roles exist, expired sessions are gone and there is at least
        one administrator. The password comes from PULSESTATS_WEB_ADMIN_PASSWORD, or one is generated and written to
        a file only the daemon's user can read (admin_password_file()): the hash is all the database stores.
        """
        if self.web_repository is None:
            return
        created_roles = await self.run(self.web_repository.seed_roles, perms.DEFAULT_ROLES)
        if created_roles:
            logger.info("Panel: %d built-in role(s) created", created_roles)
        await self.run(self.web_repository.delete_expired_sessions)

        if await self.run(self.web_repository.count_users):
            return
        role = await self.run(self.web_repository.get_role_by_name, perms.ADMINISTRATOR_ROLE)
        if role is None:
            logger.error("Panel: the %s role is missing, no administrator was created", perms.ADMINISTRATOR_ROLE)
            return
        username = str(self.setting("BootstrapAdminUsername", "admin") or "admin")
        if admin_password and len(admin_password) < MIN_PASSWORD_LENGTH:
            logger.error("Panel: %s is shorter than %d characters, a password is generated instead",
                         ADMIN_PASSWORD_ENV, MIN_PASSWORD_LENGTH)
            admin_password = None
        password = admin_password or generate_password()
        password_hash = await self.run(hash_password, password)
        await self.run(self.web_repository.create_user, username, password_hash, int(role["id"]), username)
        if admin_password:
            logger.warning("Panel: administrator '%s' created with the password from %s", username, ADMIN_PASSWORD_ENV)
        else:
            # Never in the log, nor on stderr: in Docker stderr IS the log (`docker logs`, Portainer, any log driver
            # or shipper keeps it as long as the container exists). A 0600 file the log names instead.
            path = admin_password_file()
            try:
                await self.run(_write_private, path, f"{password}\n")
            except OSError as e:
                # without it nobody could ever sign in: the old way, stderr once, is still better than that
                logger.error("Panel: could not write the generated password to %s (%s): printed once on stderr",
                             path, e)
                print(f"\n  PulseStats panel: administrator '{username}', password: {password}\n"
                      f"  (shown once, change it after signing in)\n", file=sys.stderr, flush=True)
            else:
                logger.warning("Panel: administrator '%s' created with a generated password, written to %s (readable "
                               "by the daemon's user only; set %s to choose it): sign in, change it and delete the "
                               "file", username, path, ADMIN_PASSWORD_ENV)

    # ---- sessions -------------------------------------------------------------------------------
    async def viewer_for_token(self, token_hash: str) -> Viewer | None:
        """The signed-in user of a session token, or None when it is unknown, expired or the user is disabled."""
        if self.web_repository is None:
            return None
        row = await self.run(self.web_repository.get_session_user, token_hash)
        if row is None or not row.get("is_active"):
            return None
        # last_seen is informational ("where am I signed in"): one UPDATE a minute per session is plenty, not one per
        # request (a panel page fires several at once)
        session_id = int(row["session_id"])
        now = time.monotonic()
        if now - self._touched.get(session_id, -_TOUCH_INTERVAL_SECONDS) >= _TOUCH_INTERVAL_SECONDS:
            if len(self._touched) > 10_000:
                self._touched.clear()
            self._touched[session_id] = now
            await self.run(self.web_repository.touch_session, session_id, utcnow())
        return Viewer(
            username=row["username"],
            role_name=row["role_name"],
            granted=list(row["role_permissions"]),
            user_id=int(row["id"]),
            session_id=int(row["session_id"]),
            display_name=row.get("display_name") or row["username"],
            email=row.get("email"),
            steam_id=row.get("steam_id"),
        )

    # ---- daemon objects --------------------------------------------------------------------------
    def games(self, include_hidden: bool = False) -> list[Any]:
        games = [game for game in self.handler.game_manager.games.values() if include_hidden or not game.hidden]
        return sorted(games, key=lambda game: game.name.lower())

    def find_game(self, reference: str) -> Any | None:
        """A game by short_name or by id, so a URL can use either."""
        manager = self.handler.game_manager
        game = manager.get_game_by_short_name(reference)
        if game is None and str(reference).isdigit():
            game = manager.get_game_by_id(int(reference))
        return game

    @staticmethod
    def server_visible(server: Any, include_hidden: bool = False) -> bool:
        """Whether a viewer sees a server: hiding a game hides its servers, whatever their own flag says."""
        return include_hidden or not (server.hidden or server.game.hidden)

    def servers(self, include_hidden: bool = False) -> list[Any]:
        servers = [server for server in self.handler.server_manager.servers.values()
                   if self.server_visible(server, include_hidden)]
        return sorted(servers, key=lambda server: (not server.is_online, server.name.lower()))

    def find_server(self, reference: str) -> Any | None:
        """A server by short_name or by id."""
        for server in self.handler.server_manager.servers.values():
            if server.short_name == reference:
                return server
        if str(reference).isdigit():
            return self.handler.server_manager.servers.get(int(reference))
        return None

    def visible_servers(self, viewer: Viewer) -> Sequence[Any]:
        return self.servers(include_hidden=viewer.can(perms.PERM_HIDDEN_VIEW))
