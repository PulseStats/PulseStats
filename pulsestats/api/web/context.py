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
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable, Sequence, TYPE_CHECKING

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.security import LoginThrottle, generate_password, hash_password
from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler

logger = logging.getLogger("pulsestats.webapi")

# The environment variable that gives the bootstrap administrator its password (instead of a generated one).
ADMIN_PASSWORD_ENV = "PULSESTATS_WEB_ADMIN_PASSWORD"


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
            "permissions": perms.expand(self.granted),
        }


ANONYMOUS_USERNAME = "anonymous"


class WebContext:
    def __init__(self, handler: PulseStatsHandler, web_repository: WebRepository | None = None):
        self.handler = handler
        self.config = handler.config
        self.settings: dict[str, Any] = dict(self.config.get("WebAPI", {}) or {})
        self.repository = handler.repository                       # the daemon's repository (reused, never duplicated)
        self.web_repository = web_repository
        self.throttle = LoginThrottle(int(self.settings.get("MaxLoginAttemptsPerMinute", 10) or 10))
        self._anonymous_role: tuple[str, list[str]] | None = None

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
    @staticmethod
    async def run(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(function, *args, **kwargs)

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
        one administrator. The password comes from PULSESTATS_WEB_ADMIN_PASSWORD, or one is generated and logged
        once (it cannot be read again: the hash is all that is stored).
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
        password = admin_password or generate_password()
        await self.run(self.web_repository.create_user, username, hash_password(password), int(role["id"]), username)
        if admin_password:
            logger.warning("Panel: administrator '%s' created with the password from %s", username, ADMIN_PASSWORD_ENV)
        else:
            logger.warning("Panel: administrator '%s' created with the password  %s  "
                           "(shown once; change it after signing in)", username, password)

    # ---- sessions -------------------------------------------------------------------------------
    async def viewer_for_token(self, token_hash: str) -> Viewer | None:
        """The signed-in user of a session token, or None when it is unknown, expired or the user is disabled."""
        if self.web_repository is None:
            return None
        row = await self.run(self.web_repository.get_session_user, token_hash)
        if row is None or not row.get("is_active"):
            return None
        await self.run(self.web_repository.touch_session, int(row["session_id"]), utcnow())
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

    def servers(self, include_hidden: bool = False) -> list[Any]:
        servers = [server for server in self.handler.server_manager.servers.values()
                   if include_hidden or not server.hidden]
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
