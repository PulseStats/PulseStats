"""
The web API (pulsestats/api/web): the auth flow, the permission checks, the users/roles guards and the read
routes, against the same in-memory daemon the other tests use (tests/MemoryRepository.py) plus
tests/MemoryWebRepository.py for the panel's own tables. No MySQL, no HTTP server: the ASGI app is driven
directly (tests/WebClient.py).
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path
from unittest import mock

from pulsestats.Constants import BUILTIN_TYPE_IMAGES, COUNTRY_DEFAULT_IMAGE, OFFLINE_PLAYER_TTL_SECONDS
from pulsestats.api.web import permissions as perms
from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.api.web.schemas import WEBSITE_THEMES
from pulsestats.api.web.repository import text_match_clause
from pulsestats.api.web.security import USERNAME_FACTOR, hash_password, needs_rehash, verify_password
from pulsestats.core.Config import Config
from pulsestats.utils.common import utcnow
from tests import PRODUCTION_ITERATIONS
from tests.MemoryWebRepository import MemoryWebRepository
from tests.packs import load_pack
from tests.WebClient import WebClient
from tests.test_integration import A, B, C, IntegrationBase, death
from tests.test_periods_awards import PERIOD_EVENTS, PeriodBase, period_type

ADMIN_PASSWORD = "admin-password-1"


class WebBase(IntegrationBase):
    """A running daemon (one server, the css pack) plus the web API app in front of it."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # a real daemon seeds pulsestats_settings on its first start; Config.from_dict (the tests) does not
        self.repo.settings.update(Config.flat_defaults())
        self.web_repo = MemoryWebRepository(self.repo)
        self.app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        # the real create_app builds its WebRepository from a DatabaseHandler; the tests inject the memory one
        self.app.state.context = WebContext(self.handler, self.web_repo)
        self.web = WebClient(self.app)          # the panel's HTTP client (self.client() is the fake game server)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)

    @property
    def context(self) -> WebContext:
        return self.app.state.context

    async def as_admin(self) -> WebClient:
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)
        return self.web

    async def as_role(self, role_name: str, username: str = "tester", password: str = "tester-password") -> WebClient:
        """A fresh client signed in as a user of `role_name`."""
        role = self.web_repo.get_role_by_name(role_name)
        self.assertIsNotNone(role, f"no role {role_name}")
        self.web_repo.create_user(username, hash_password(password), int(role["id"]), username)
        client = WebClient(self.app)
        response = await client.login(username, password)
        self.assertEqual(response.status, 200, response.text)
        return client


class SecurityTests(IntegrationBase):
    async def test_password_hashing_roundtrip(self):
        stored = hash_password("a-good-password")
        self.assertTrue(verify_password("a-good-password", stored))
        self.assertFalse(verify_password("a-good-passwore", stored))
        self.assertFalse(needs_rehash(stored))
        self.assertGreaterEqual(PRODUCTION_ITERATIONS, 240_000)          # the tests hash with fewer (tests/__init__.py)
        self.assertNotIn("a-good-password", stored)          # the password itself is never stored

    async def test_short_passwords_are_refused(self):
        with self.assertRaises(ValueError):
            hash_password("short")

    async def test_old_hashes_are_marked_for_rehash(self):
        stored = hash_password("a-good-password", iterations=1000)
        self.assertTrue(verify_password("a-good-password", stored))
        self.assertTrue(needs_rehash(stored))

    async def test_permission_wildcards(self):
        self.assertTrue(perms.has_permission(["*"], perms.PERM_USERS_MANAGE))
        self.assertTrue(perms.has_permission(["servers.*"], perms.PERM_SERVERS_MANAGE))
        self.assertFalse(perms.has_permission(["servers.*"], perms.PERM_USERS_MANAGE))
        self.assertFalse(perms.has_permission([], perms.PERM_GAMES_VIEW))
        self.assertEqual(perms.unknown_permissions(["servers.view", "nonsense.view"]), ["nonsense.view"])
        self.assertIn(perms.PERM_SERVERS_MANAGE, perms.expand(["*"]))

    async def test_what_a_group_wildcard_does_not_grant(self):
        """
        A few permissions are shown in a group whose wildcard does not give them. The role editor saves them by name
        with "Everything" (RolesPage.tsx); widening the wildcard instead would hand roles.manage to existing roles.
        """
        self.assertEqual({(group, name) for group, entry in perms.CATALOG.items() for name in entry["permissions"]
                          if not perms.has_permission([f"{group}.*"], name)},
                         {("panel", perms.PERM_HIDDEN_VIEW), ("users", perms.PERM_ROLES_VIEW),
                          ("users", perms.PERM_ROLES_MANAGE), ("users", perms.PERM_AUDIT_VIEW)})

    async def test_every_builtin_role_is_valid(self):
        for name, _description, granted in perms.DEFAULT_ROLES:
            self.assertEqual(perms.unknown_permissions(granted), [], name)
        viewer = dict((name, granted) for name, _d, granted in perms.DEFAULT_ROLES)[perms.VIEWER_ROLE]
        self.assertTrue(perms.has_permission(viewer, perms.PERM_PLAYERS_VIEW))
        self.assertFalse(perms.has_permission(viewer, perms.PERM_PLAYERS_MANAGE))
        self.assertFalse(perms.has_permission(viewer, perms.PERM_HIDDEN_VIEW))
        self.assertFalse(perms.has_permission(viewer, perms.PERM_USERS_VIEW))


class BootstrapTests(WebBase):
    async def test_roles_and_administrator_are_created(self):
        self.assertEqual({role["name"] for role in self.web_repo.list_roles()},
                         {name for name, _d, _p in perms.DEFAULT_ROLES})
        self.assertEqual(self.web_repo.count_users(), 1)
        admin = self.web_repo.get_user_by_username("admin")
        self.assertEqual(admin["role_name"], perms.ADMINISTRATOR_ROLE)
        self.assertTrue(verify_password(ADMIN_PASSWORD, admin["password_hash"]))

    async def test_bootstrap_does_not_create_a_second_administrator(self):
        await self.context.bootstrap(ADMIN_PASSWORD)
        self.assertEqual(self.web_repo.count_users(), 1)

    async def test_a_generated_password_goes_to_a_private_file_never_to_the_logs(self):
        # in Docker stderr is the log (docker logs, Portainer, a log shipper): the password must not be in either
        web_repo = MemoryWebRepository(self.repo)
        context = WebContext(self.handler, web_repo)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "updates" / "admin-password.txt"
            with mock.patch.dict(os.environ, {"PULSESTATS_WEB_ADMIN_PASSWORD_FILE": str(path)}), \
                    mock.patch("sys.stderr") as stderr, self.assertLogs("pulsestats", "INFO") as logs:
                await context.bootstrap(None)
            password = path.read_text(encoding="utf-8").strip()
            self.assertTrue(verify_password(password, web_repo.get_user_by_username("admin")["password_hash"]))
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertFalse(stderr.write.called)
            self.assertNotIn(password, "\n".join(logs.output))
            self.assertIn(str(path), "\n".join(logs.output))

    async def test_a_password_that_cannot_be_written_is_printed_once_rather_than_lost(self):
        web_repo = MemoryWebRepository(self.repo)
        context = WebContext(self.handler, web_repo)
        with tempfile.TemporaryDirectory() as folder:
            blocker = Path(folder) / "a-file"
            blocker.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PULSESTATS_WEB_ADMIN_PASSWORD_FILE": str(blocker / "pw.txt")}), \
                    mock.patch("sys.stderr") as stderr, self.assertLogs("pulsestats", "INFO"):
                await context.bootstrap(None)
        printed = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("password:", printed)
        self.assertEqual(web_repo.count_users(), 1)


class AuthTests(WebBase):
    async def test_anonymous_viewer_gets_the_configured_role(self):
        response = await self.web.get("/api/auth/me")
        self.assertEqual(response.status, 200)
        me = response.json()
        self.assertFalse(me["authenticated"])
        self.assertEqual(me["role"], perms.VIEWER_ROLE)
        self.assertIn(perms.PERM_PLAYERS_VIEW, me["permissions"])
        self.assertNotIn(perms.PERM_SETTINGS_MANAGE, me["permissions"])
        self.assertNotIn(perms.WILDCARD, me["permissions"])

    async def test_an_administrator_is_told_they_are_one(self):
        """The panel shows Settings > Version's Update button on can("*"): /me must say "*" for an administrator."""
        await self.web.login("admin", ADMIN_PASSWORD)
        me = (await self.web.get("/api/auth/me")).json()
        self.assertIn(perms.WILDCARD, me["permissions"])
        self.assertIn(perms.PERM_SETTINGS_MANAGE, me["permissions"])

    async def test_login_and_logout(self):
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)
        self.assertTrue(response.json()["token"])
        self.assertEqual(response.json()["user"]["role"], perms.ADMINISTRATOR_ROLE)

        me = (await self.web.get("/api/auth/me")).json()
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["username"], "admin")

        self.assertEqual((await self.web.post("/api/auth/logout")).status, 200)
        self.assertFalse((await self.web.get("/api/auth/me")).json()["authenticated"])

    async def test_wrong_password_is_401_and_says_nothing_about_the_user(self):
        wrong = await self.web.login("admin", "not-the-password")
        unknown = await self.web.login("nobody", "not-the-password")
        self.assertEqual((wrong.status, unknown.status), (401, 401))
        self.assertEqual(wrong.json()["detail"], unknown.json()["detail"])

    async def test_bearer_token_works_without_the_cookie(self):
        token = (await self.web.login("admin", ADMIN_PASSWORD)).json()["token"]
        other = WebClient(self.app)
        response = await other.request("GET", "/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertTrue(response.json()["authenticated"])

    async def test_the_session_cookie_is_secure_when_the_browser_used_https(self):
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        def secure(response):
            cookie = response.header("set-cookie") or ""
            self.assertIn("pulsestats_session=", cookie)
            return "secure" in cookie.lower().split("; ")

        # the way uvicorn runs it (API.py: proxy_headers, forwarded_allow_ips = WebAPI.TrustedProxies)
        behind_proxy = ProxyHeadersMiddleware(self.app, trusted_hosts=["127.0.0.1"])
        https = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.7"}
        body = {"username": "admin", "password": ADMIN_PASSWORD}
        self.assertTrue(secure(await WebClient(behind_proxy).request("POST", "/api/auth/login", json_body=body,
                                                                     headers=https)))
        # plain HTTP, and a header sent by somebody who is not a trusted proxy: not Secure
        self.assertFalse(secure(await WebClient(behind_proxy).request("POST", "/api/auth/login", json_body=body)))
        stranger = WebClient(behind_proxy, client_ip="198.51.100.4")
        self.assertFalse(secure(await stranger.request("POST", "/api/auth/login", json_body=body, headers=https)))
        # SessionCookieSecure still forces it
        with mock.patch.object(WebContext, "setting", lambda _self, key, default=None:
                               True if key == "SessionCookieSecure" else default):
            self.assertTrue(secure(await WebClient(self.app).request("POST", "/api/auth/login", json_body=body)))

    async def test_login_is_throttled_per_ip(self):
        self.context.throttle.max_attempts = 3
        for _ in range(3):
            await self.web.login("admin", "wrong")
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 429, response.text)

    async def test_disabled_user_cannot_sign_in(self):
        admin = self.web_repo.get_user_by_username("admin")
        self.web_repo.update_user(admin["id"], is_active=False)
        self.assertEqual((await self.web.login("admin", ADMIN_PASSWORD)).status, 403)

    async def test_change_password_signs_other_sessions_out(self):
        client = await self.as_role(perms.ADMINISTRATOR_ROLE, "second", "second-password")
        other = WebClient(self.app)
        await other.login("second", "second-password")

        response = await client.post("/api/auth/password",
                                     {"current_password": "second-password", "new_password": "a-new-password"})
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse((await other.get("/api/auth/me")).json()["authenticated"])   # the other session is gone
        self.assertTrue((await client.get("/api/auth/me")).json()["authenticated"])   # this one still works

    async def test_change_password_needs_the_current_one(self):
        client = await self.as_admin()
        response = await client.post("/api/auth/password",
                                     {"current_password": "wrong", "new_password": "a-new-password"})
        self.assertEqual(response.status, 403)

    async def test_sessions_can_be_listed_and_revoked(self):
        client = await self.as_admin()
        sessions = (await client.get("/api/auth/sessions")).json()["items"]
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0]["current"])
        self.assertEqual((await client.delete(f"/api/auth/sessions/{sessions[0]['id']}")).status, 200)
        self.assertFalse((await client.get("/api/auth/me")).json()["authenticated"])


class PermissionTests(WebBase):
    async def test_anonymous_cannot_reach_a_manage_route(self):
        response = await self.web.put("/api/settings", {"values": {"CleanupTimeDays": 7}})
        self.assertEqual(response.status, 401)

    async def test_a_role_without_the_permission_gets_403_that_names_it(self):
        client = await self.as_role(perms.VIEWER_ROLE)
        response = await client.put("/api/settings", {"values": {"CleanupTimeDays": 7}})
        self.assertEqual(response.status, 403)
        self.assertIn(perms.PERM_SETTINGS_MANAGE, response.json()["detail"])

    async def test_manager_may_configure_a_server_but_not_touch_users(self):
        client = await self.as_role("Manager", "manager", "manager-password")
        config = await client.put("/api/servers/test1/config", {"values": {"MinPlayers": 2}})
        self.assertEqual(config.status, 200, config.text)
        self.assertEqual((await client.get("/api/users")).status, 403)

    async def test_moderator_may_moderate_players_only(self):
        client = await self.as_role("Moderator", "mod", "moderator-password")
        game_client = await self.client_with_player()
        privacy = await client.patch(f"/api/servers/test1/players/{A}/privacy", {"hide_rank": True})
        self.assertEqual(privacy.status, 200, privacy.text)
        self.assertEqual((await client.put("/api/settings", {"values": {"CleanupTimeDays": 7}})).status, 403)
        await game_client.close()

    async def test_hidden_servers_are_invisible_without_hidden_view(self):
        self.server.hidden = True
        self.assertEqual((await self.web.get("/api/servers/test1")).status, 404)
        admin = await self.as_admin()
        self.assertEqual((await admin.get("/api/servers/test1")).status, 200)

    async def test_a_hidden_server_is_not_written_without_hidden_view(self):
        self.web_repo.create_role("Server admin", "", [perms.PERM_PANEL_VIEW, "servers.*"])
        client = await self.as_role("Server admin", "serveradmin", "serveradmin-password")
        self.server.hidden = True
        settings = f"/api/servers/{self.server.id}/settings"
        self.assertEqual((await client.patch(settings, {"hidden": False})).status, 404)
        deleted = await client.request("DELETE", "/api/servers/test1", params={"confirm": "test1"})
        self.assertEqual(deleted.status, 404, deleted.text)
        self.assertTrue(self.server.hidden)
        self.assertIs(self.context.find_server("test1"), self.server)
        manager = await self.as_role("Manager", "manager", "manager-password")
        self.assertEqual((await manager.patch(settings, {"hidden": False})).status, 200)

    async def test_hiding_a_game_hides_its_servers(self):
        game_client = await self.client_with_player()
        manager = await self.as_role("Manager", "manager", "manager-password")
        self.assertEqual((await manager.patch("/api/games/css", {"hidden": True})).status, 200)

        async def seen_by(client):
            get = client.get
            overview = (await get("/api/overview")).json()
            found = await get("/api/players/search", q="Alice")
            return {"list": [row["short_name"] for row in (await get("/api/servers")).json()["items"]],
                    "overview": [row["short_name"] for row in overview["servers"]],
                    "online": overview["totals"]["players_online"],
                    "charts": [row["short_name"] for row in (await get("/api/overview/charts")).json()["servers"]],
                    "health": (await get("/api/health")).json()["servers"],
                    "found": len(found.json()["items"]),
                    "statuses": {(await get(url, **query)).status for url, query in (
                        ("/api/servers", {"game": "css"}), ("/api/players/search", {"q": "Alice", "server": "test1"}),
                        ("/api/servers/test1", {}), ("/api/servers/test1/players", {}),
                        (f"/api/servers/test1/players/{A}", {}), ("/api/servers/test1/awards", {}))}}

        self.assertEqual(await seen_by(WebClient(self.app)), {
            "list": [], "overview": [], "online": 0, "charts": [], "health": 0, "found": 0, "statuses": {404}})
        self.assertEqual(await seen_by(manager), {
            "list": ["test1"], "overview": ["test1"], "online": 1, "charts": ["test1"], "health": 1, "found": 1,
            "statuses": {200}})
        await game_client.close()

    async def client_with_player(self):
        """A fake game server with one connected player, so the player routes have something to show."""
        client = await self.client()
        await client.connect_player(A, "Alice", 1)
        await client.push_events(death(1, A, B))
        await self.server.flush()
        return client


class UsersTests(WebBase):
    async def test_create_update_and_delete_a_user(self):
        admin = await self.as_admin()
        created = await admin.post("/api/users", {"username": "bob", "password": "bob-password-1", "role": "Moderator"})
        self.assertEqual(created.status, 201, created.text)
        user_id = created.json()["id"]
        self.assertEqual(created.json()["role"], "Moderator")

        updated = await admin.patch(f"/api/users/{user_id}", {"role": perms.VIEWER_ROLE, "display_name": "Bob"})
        self.assertEqual(updated.status, 200, updated.text)
        self.assertEqual(updated.json()["role"], perms.VIEWER_ROLE)
        self.assertEqual(updated.json()["display_name"], "Bob")

        self.assertEqual((await admin.delete(f"/api/users/{user_id}")).status, 200)
        self.assertIsNone(self.web_repo.get_user_by_username("bob"))

    async def test_duplicate_username_is_refused(self):
        admin = await self.as_admin()
        body = {"username": "bob", "password": "bob-password-1", "role": perms.VIEWER_ROLE}
        self.assertEqual((await admin.post("/api/users", body)).status, 201)
        self.assertEqual((await admin.post("/api/users", body)).status, 409)

    async def test_unknown_role_is_refused(self):
        admin = await self.as_admin()
        response = await admin.post("/api/users", {"username": "bob", "password": "bob-password-1", "role": "Nope"})
        self.assertEqual(response.status, 400)

    async def test_the_last_administrator_cannot_be_removed_or_demoted(self):
        admin = await self.as_admin()
        me = (await admin.get("/api/auth/me")).json()
        self.assertEqual((await admin.delete(f"/api/users/{me['id']}")).status, 409)       # also: it is themselves

        other = await admin.post("/api/users", {"username": "bob", "password": "bob-password-1",
                                                "role": perms.ADMINISTRATOR_ROLE})
        self.assertEqual(other.status, 201)
        # now there are two: demoting one is allowed, demoting the second is not
        self.assertEqual((await admin.patch(f"/api/users/{other.json()['id']}",
                                            {"role": perms.VIEWER_ROLE})).status, 200)
        self.assertEqual((await admin.patch(f"/api/users/{me['id']}", {"role": perms.VIEWER_ROLE})).status, 409)

    async def test_disabling_a_user_kills_their_sessions(self):
        admin = await self.as_admin()
        victim = await self.as_role("Moderator", "mod", "moderator-password")
        user_id = self.web_repo.get_user_by_username("mod")["id"]
        self.assertEqual((await admin.patch(f"/api/users/{user_id}", {"is_active": False})).status, 200)
        self.assertFalse((await victim.get("/api/auth/me")).json()["authenticated"])


class RolesTests(WebBase):
    async def test_create_a_role_and_use_it(self):
        admin = await self.as_admin()
        created = await admin.post("/api/roles", {
            "name": "Mapper", "description": "Only maps",
            "permissions": [perms.PERM_PANEL_VIEW, perms.PERM_SERVERS_VIEW, "entities.*"],
        })
        self.assertEqual(created.status, 201, created.text)
        self.assertIn(perms.PERM_ENTITIES_MANAGE, created.json()["effective_permissions"])

        client = await self.as_role("Mapper", "mapper", "mapper-password")
        self.assertEqual((await client.get("/api/servers/test1/entity-types")).status, 403)   # no definitions.view
        self.assertEqual((await client.get("/api/servers/test1")).status, 200)

    async def test_unknown_permission_is_refused(self):
        admin = await self.as_admin()
        response = await admin.post("/api/roles", {"name": "Broken", "permissions": ["servers.destroy"]})
        self.assertEqual(response.status, 400)
        self.assertIn("servers.destroy", response.json()["detail"])

    async def test_builtin_roles_are_protected(self):
        admin = await self.as_admin()
        administrator = self.web_repo.get_role_by_name(perms.ADMINISTRATOR_ROLE)
        viewer = self.web_repo.get_role_by_name(perms.VIEWER_ROLE)
        self.assertEqual((await admin.delete(f"/api/roles/{viewer['id']}")).status, 409)
        self.assertEqual((await admin.patch(f"/api/roles/{administrator['id']}",
                                            {"permissions": [perms.PERM_PANEL_VIEW]})).status, 409)
        self.assertEqual((await admin.patch(f"/api/roles/{viewer['id']}", {"name": "Guests"})).status, 409)

    async def test_editing_the_anonymous_role_changes_what_visitors_may_do(self):
        admin = await self.as_admin()
        viewer = self.web_repo.get_role_by_name(perms.VIEWER_ROLE)
        response = await admin.patch(f"/api/roles/{viewer['id']}", {"permissions": [perms.PERM_PANEL_VIEW]})
        self.assertEqual(response.status, 200, response.text)
        anonymous = WebClient(self.app)
        # a visitor without games.view is asked to sign in (401), not told they lack a permission (403)
        self.assertEqual((await anonymous.get("/api/games")).status, 401)

    async def test_a_role_with_users_cannot_be_deleted(self):
        admin = await self.as_admin()
        await admin.post("/api/roles", {"name": "Temp", "permissions": [perms.PERM_PANEL_VIEW]})
        await self.as_role("Temp", "temp", "temp-password")
        role = self.web_repo.get_role_by_name("Temp")
        self.assertEqual((await admin.delete(f"/api/roles/{role['id']}")).status, 409)


class ReadRoutesTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()

    async def test_games_show_the_single_server_directly(self):
        response = await self.web.get("/api/games")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["single_game"], "css")
        game = payload["items"][0]
        self.assertEqual(game["single_server"], "test1")        # one server: the UI goes straight to it
        self.assertEqual(game["servers_count"], 1)
        self.assertEqual(game["servers_online"], 1)
        self.assertEqual(game["players_online"], 2)
        self.assertEqual(game["servers"][0]["short_name"], "test1")

    async def test_server_detail_comes_from_the_daemon(self):
        payload = (await self.web.get("/api/servers/test1")).json()
        self.assertTrue(payload["is_online"])
        self.assertEqual(payload["players_online"], 2)
        codes = {entity_type["code"] for entity_type in payload["entity_types"]}
        self.assertIn("player", codes)
        self.assertIn("server", codes)
        self.assertIn("weapon", codes)                           # from games/css_default.json
        self.assertEqual(payload["short_name"], "test1")
        # the same server by id
        self.assertEqual((await self.web.get(f"/api/servers/{self.server.id}")).json()["short_name"], "test1")

    async def test_entity_types_carry_their_definitions(self):
        listing = (await self.web.get("/api/servers/test1/entity-types")).json()["items"]
        player = next(item for item in listing if item["code"] == "player")
        self.assertTrue(player["is_player"])
        self.assertGreater(player["stats_count"], 0)
        self.assertEqual(player["entities_count"], 2)

        detail = (await self.web.get("/api/servers/test1/entity-types/player")).json()
        stat_keys = {stat["stat_key"] for stat in detail["stats"]}
        self.assertIn("kills", stat_keys)
        self.assertTrue(detail["default_leaderboard_stat"])

    async def test_hidden_stats_are_only_served_with_hidden_view(self):
        definition = self.server.entity_manager.player_entity_type.stats["kills"]
        definition.is_hidden = True
        try:
            public = (await self.web.get("/api/servers/test1/entity-types/player")).json()
            self.assertNotIn("kills", {stat["stat_key"] for stat in public["stats"]})
            admin = await self.as_admin()
            private = (await admin.get("/api/servers/test1/entity-types/player")).json()
            self.assertIn("kills", {stat["stat_key"] for stat in private["stats"]})
        finally:
            definition.is_hidden = False

    async def test_entities_listing_and_sorting_by_a_stat(self):
        response = await self.web.get("/api/servers/test1/entity-types/player/entities", stat="kills")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["items"][0]["target_name"], A)          # Alice has the kills
        self.assertEqual(payload["items"][0]["value"], 2)

    async def test_entities_listing_refuses_an_unknown_stat(self):
        response = await self.web.get("/api/servers/test1/entity-types/player/entities", stat="nonsense")
        self.assertEqual(response.status, 400)

    async def test_leaderboard_uses_the_main_stat_by_default(self):
        response = await self.web.get("/api/servers/test1/entity-types/player/leaderboard")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["stat"]["stat_key"])
        self.assertEqual(payload["items"][0]["rank"], 1)
        self.assertTrue(payload["items"][0]["online"])

    async def test_leaderboard_by_an_explicit_stat(self):
        payload = (await self.web.get("/api/servers/test1/entity-types/player/leaderboard", stat="kills")).json()
        self.assertEqual(payload["stat"]["stat_key"], "kills")
        self.assertEqual([item["target_name"] for item in payload["items"]], [A])
        self.assertEqual(payload["items"][0]["value"], 2)

    async def test_leaderboard_lowest_first(self):
        """?order=asc: the lowest first, for a stored stat and a computed one alike (a header clicked twice)."""
        for key in ("skill", "kpd"):
            with self.subTest(stat=key):
                url = "/api/servers/test1/entity-types/player/leaderboard"
                best = (await self.web.get(url, stat=key)).json()
                worst = (await self.web.get(url, stat=key, order="asc")).json()
                self.assertEqual([item["target_name"] for item in best["items"]], [A, B])
                self.assertEqual([item["target_name"] for item in worst["items"]], [B, A])
        refused = await self.web.get("/api/servers/test1/entity-types/player/leaderboard", order="sideways")
        self.assertEqual(refused.status, 422)

    async def test_entity_detail_of_a_cached_player(self):
        payload = (await self.web.get(f"/api/servers/test1/entities/player/{A}")).json()
        self.assertTrue(payload["cached"])
        self.assertTrue(payload["online"])
        kills = next(stat for stat in payload["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["value"], 2)
        self.assertEqual(payload["rank"]["position"], 1)

    async def test_an_entity_stat_says_what_it_is_about(self):
        """#166: the page groups a type's stats by `category.group`, so the payload has to carry it."""
        payload = (await self.web.get(f"/api/servers/test1/entities/player/{A}")).json()
        by_key = {stat["stat_key"]: stat for stat in payload["stats"]}
        self.assertIn("category", by_key["kills"])                       # present on every stat
        tagged = [stat for stat in payload["stats"] if stat["category"]]
        self.assertTrue(tagged, "the pack tags some player stats")
        for stat in tagged:
            self.assertEqual(set(stat["category"]), {"entity_type", "target_name", "group", "weight"})
        # an untagged stat is null rather than absent: the page puts those in one section of their own
        self.assertIsNone(by_key["kills"]["category"])

    async def test_entity_detail_of_an_entity_that_is_not_a_player(self):
        payload = (await self.web.get("/api/servers/test1/entities/weapon/ak47")).json()
        self.assertEqual(payload["target_name"], "ak47")
        self.assertIn("stats", payload)

    async def test_unknown_entity_and_unknown_type_are_404(self):
        self.assertEqual((await self.web.get("/api/servers/test1/entities/player/404")).status, 404)
        self.assertEqual((await self.web.get("/api/servers/test1/entity-types/nope")).status, 404)
        self.assertEqual((await self.web.get("/api/servers/nope")).status, 404)

    async def test_players_listing_and_profile(self):
        listing = (await self.web.get("/api/servers/test1/players")).json()
        self.assertEqual(listing["total"], 2)
        self.assertTrue(all(player["is_online"] for player in listing["items"]))
        self.assertNotIn("ip", listing["items"][0])                      # not without players.view_sensitive

        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual(profile["profile"]["name"], "Alice")
        self.assertTrue(profile["online"])
        self.assertIn("names", profile)
        self.assertIsNone(profile["profile"]["ip"])

    async def test_sensitive_player_data_needs_the_permission(self):
        admin = await self.as_admin()
        listing = (await admin.get("/api/servers/test1/players")).json()
        self.assertIn("ip", listing["items"][0])
        profile = (await admin.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual(profile["profile"]["ip"], "1.2.3.4")

    async def test_a_hidden_profile_is_404_for_the_public(self):
        await self.game_client.set_player_privacy(A, False, True)
        self.assertEqual((await self.web.get(f"/api/servers/test1/players/{A}")).status, 404)
        admin = await self.as_admin()
        self.assertEqual((await admin.get(f"/api/servers/test1/players/{A}")).status, 200)

    async def test_online_players_come_from_the_player_manager(self):
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual(payload["source"], "daemon")
        self.assertEqual(payload["players_online"], 2)
        self.assertEqual({player["target_name"] for player in payload["items"]}, {A, B})
        self.assertIn("seconds", payload["items"][0])

    async def test_a_bot_is_online_only_when_include_bots_players_counts_it(self):
        """
        Issue #119: a bot with IncludeBotsPlayers off has no player entity and nothing it does is recorded, so
        it is not a player - and the scoreboard said "3 online" over a list of two humans and a bot.
        """
        await self.game_client.connect_player("BOT_Chicken", "Chicken", 3, bot=True)

        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual(payload["players_online"], 2)
        self.assertEqual({player["target_name"] for player in payload["items"]}, {A, B})

        self.server.config.set_overrides({"IncludeBotsPlayers": True})
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual(payload["players_online"], 3)
        self.assertEqual({player["target_name"] for player in payload["items"]}, {A, B, "BOT_Chicken"})
        bot = [player for player in payload["items"] if player["is_bot"]][0]
        self.assertEqual(bot["name"], "Chicken")

    async def test_online_players_carry_their_team_and_the_teams_are_listed_once(self):
        """The overview draws a list per team, which needs each team's name, colour, score and headcount."""
        async def push(**fields):
            reply = await self.game_client.request({"method": "push", "push": fields})
            self.assertTrue(reply["success"], reply)

        # a team is an entity of the pack's `team` type, and `current_team` is what puts a player on one
        await push(type="entity", entity_type="team", target_name="t", display_name="Terrorist",
                   infos={"color": "red"})
        await push(type="entity", entity_type="team", target_name="ct", display_name="Counter-Terrorist",
                   infos={"color": "#3355cc"})
        await push(type="info", entity_type="player", target_name=A, info_key="current_team", value="t")
        await push(type="info", entity_type="player", target_name=B, info_key="current_team", value="ct")
        # the pack defines the score (the plugin's team_score event pushes it), so it starts at the info's own
        # initial value and stays there until a round has actually been counted
        before = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertTrue(all(team["score"] == 0 for team in before["teams"]))

        await push(type="info", entity_type="team", target_name="t", info_key="current_score", value=7)

        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        teams = {team["target_name"]: team for team in payload["teams"]}
        self.assertEqual([team["target_name"] for team in payload["teams"]], ["t", "ct"])   # pack order, not join order
        self.assertEqual((teams["t"]["display_name"], teams["t"]["color"]), ("Terrorist", "red"))
        self.assertEqual((teams["t"]["players_online"], teams["t"]["score"]), (1, 7))
        self.assertEqual(teams["ct"]["color"], "#3355cc")        # a hex colour is passed through untouched
        self.assertEqual(teams["ct"]["score"], 0)                # defined but never pushed: the info's default
        self.assertEqual({player["target_name"]: player["team"]["target_name"] for player in payload["items"]},
                         {A: "t", B: "ct"})

    async def test_an_online_player_carries_the_country_they_are_from(self):
        """
        Issue #124: the daemon places everybody from their address on the connect, and the scoreboard was the
        one place that never said so. The code draws the flag, the name labels it.
        """
        async def push(**fields):
            reply = await self.game_client.request({"method": "push", "push": fields})
            self.assertTrue(reply["success"], reply)

        await push(type="info", entity_type="player", target_name=A, info_key="country", value="FR")
        await push(type="info", entity_type="country", target_name="FR", info_key="name", value="France")

        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        players = {player["target_name"]: player for player in payload["items"]}
        self.assertEqual(players[A]["country"]["code"], "FR")
        self.assertEqual(players[A]["country"]["name"], "France")
        self.assertEqual(players[A]["country"]["entity_type"], "country")
        # issue #135: the flag is a picture, since Windows draws a flag emoji as the two letters
        self.assertEqual(players[A]["country"]["image"], "/api/images/flags/h32/fr.png")
        self.assertIsNone(players[B]["country"])                 # nobody placed Bob: no flag rather than a guess

    async def test_a_country_nobody_named_keeps_its_code_as_its_name(self):
        """A flag with the code as its label beats a flag with no label at all."""
        reply = await self.game_client.request({"method": "push", "push": {
            "type": "info", "entity_type": "player", "target_name": A, "info_key": "country", "value": "JP"}})
        self.assertTrue(reply["success"], reply)

        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        country = [player for player in payload["items"] if player["target_name"] == A][0]["country"]
        self.assertEqual((country["code"], country["name"]), ("JP", "JP"))
        self.assertEqual(country["image"], "/api/images/flags/h32/jp.png")

    async def test_the_teams_are_ordered_by_their_order_info(self):
        """The two sides of a game hold the same two places on the overview, whoever happened to join first."""
        async def push(**fields):
            reply = await self.game_client.request({"method": "push", "push": fields})
            self.assertTrue(reply["success"], reply)

        await push(type="entity", entity_type="team", target_name="t", display_name="Terrorist")
        await push(type="entity", entity_type="team", target_name="ct", display_name="Counter-Terrorist")
        await push(type="info", entity_type="player", target_name=A, info_key="current_team", value="t")
        await push(type="info", entity_type="player", target_name=B, info_key="current_team", value="ct")

        # no pack sets an order: every team is a 0 and the list is the one it always was (the pack's order)
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual([team["target_name"] for team in payload["teams"]], ["t", "ct"])
        self.assertTrue(all(team["order"] == 0 for team in payload["teams"]))

        register = await self.game_client.request({"method": "register", "register": {"type": "info", "info": {
            "entity_type": "team", "info_key": "order", "display_name": "Scoreboard order",
            "value_type": "int", "default_value": 0,
        }}})
        self.assertTrue(register["success"], register)
        await push(type="info", entity_type="team", target_name="ct", info_key="order", value=1)
        await push(type="info", entity_type="team", target_name="t", info_key="order", value=2)

        # the sides in their own order now, not in the order their entities were created
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual([team["target_name"] for team in payload["teams"]], ["ct", "t"])
        self.assertEqual([team["order"] for team in payload["teams"]], [1, 2])
        self.assertEqual({player["target_name"]: player["team"]["order"] for player in payload["items"]},
                         {A: 2, B: 1})

    async def test_a_listed_player_carries_their_picture(self):
        """
        Issue #113: the players page drew initials for everybody. Their picture lives in the entity's `data`
        (the daemon puts their Steam avatar there), and the listing never selected it.
        """
        admin = await self.as_admin()
        saved = await admin.patch(f"/api/servers/test1/entities/player/{A}",
                                 {"image": "https://avatars.steamstatic.com/alice_full.jpg"})
        self.assertEqual(saved.status, 200, saved.text)

        listing = (await self.web.get("/api/servers/test1/players")).json()
        rows = {player["target_name"]: player for player in listing["items"]}
        self.assertEqual(rows[A]["image"], "https://avatars.steamstatic.com/alice_full.jpg")
        self.assertIsNone(rows[B]["image"])                     # nobody has given Bob one: the field is there

        # and the type's own default stands in for a player without one, like every other listing
        player_type = self.server.entity_manager.player_entity_type
        player_type.data["image"] = "/images/players/unknown.png"
        listing = (await self.web.get("/api/servers/test1/players")).json()
        rows = {player["target_name"]: player for player in listing["items"]}
        self.assertEqual(rows[B]["image"], "/images/players/unknown.png")
        self.assertEqual(rows[A]["image"], "https://avatars.steamstatic.com/alice_full.jpg")

    async def test_the_playtime_of_an_online_player_includes_the_session_they_are_in(self):
        """
        The open session's seconds are written when a player disconnects, so a profile read while somebody is
        playing used to say nothing about the hours they are in the middle of - and then jump when they left.
        """
        session = self.server.player_manager.sessions[A]
        session.seconds["active"] = 1200.0                     # twenty minutes in, nothing written yet
        session.state_since = session.connected_at

        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertTrue(profile["online"])
        live = profile["session"]
        self.assertIsNotNone(live)
        self.assertEqual(live["state"], "active")
        self.assertEqual(profile["playtime"]["total"], live["seconds"]["total"])   # nothing closed yet
        # and the row of the sitting they are in carries the live count instead of nothing at all
        current = next(row for row in profile["sessions"] if row["disconnected_at"] is None)
        self.assertEqual(current["seconds"], live["seconds"])

    async def test_a_player_who_left_has_no_live_session(self):
        await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": A}}})
        await self.server.flush()
        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertFalse(profile["online"])
        self.assertIsNone(profile["session"])

    async def test_an_online_row_carries_the_ranked_stat_and_the_game_score(self):
        """
        The online list is a scoreboard: what the server ranks them by, and what the game says they scored -
        the score and the deaths, because a score with nothing beside it does not say how a map went.
        """
        async def push(**fields):
            reply = await self.game_client.request({"method": "push", "push": fields})
            self.assertTrue(reply["success"], reply)

        # the score is a player info the pack defines and the plugin pushes (`player_score`); this registers it
        # the way a plugin would, so the test does not depend on which pack the fixture happens to load
        for info_key, display_name in (("current_score", "Current score"), ("current_deaths", "Current deaths")):
            register = await self.game_client.request({"method": "register", "register": {"type": "info", "info": {
                "entity_type": "player", "info_key": info_key, "display_name": display_name,
                "value_type": "int", "default_value": 0,
            }}})
            self.assertTrue(register["success"], register)
        await push(type="info", entity_type="player", target_name=A, info_key="current_score", value=17)
        await push(type="info", entity_type="player", target_name=A, info_key="current_deaths", value=4)

        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        rows = {player["target_name"]: player for player in payload["items"]}
        self.assertEqual(rows[A]["score"], 17)
        # the other half of the scoreboard line, from the same push
        self.assertEqual(rows[A]["deaths"], 4)
        # defined but never pushed for Bob: the info's own initial value
        self.assertEqual((rows[B]["score"], rows[B]["deaths"]), (0, 0))
        # the stat the server ranks players by, live from memory, with the name to label it
        ranked = self.server.main_stat(self.server.entity_manager.player_entity_type)
        self.assertEqual(rows[A]["main_stat"]["stat_key"], ranked.stat_key)
        self.assertEqual(rows[A]["main_stat"]["display_name"], ranked.display_name)
        self.assertEqual(rows[A]["main_stat"]["value"],
                         self.server.entity_manager.player_entity_type
                         .get_entity_by_targetname(A).get_stat_value(ranked.stat_key))
        self.assertIn("image", rows[A])

    async def test_a_player_on_no_team_has_none_and_the_teams_are_empty(self):
        payload = (await self.web.get("/api/servers/test1/players/online")).json()
        self.assertEqual(payload["teams"], [])
        self.assertTrue(all(player["team"] is None for player in payload["items"]))

    async def test_periods_list_includes_the_open_ones(self):
        # period types are rows, not part of a pack bundle: install one and the events that open/close it
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.repo.period_types.append(period_type("map", "map_start", "map_end", "map"))
        self.server.period_manager.load()
        await self.game_client.push_events({"name": "map_start", "seq": 50, "data": {"map": "ze_test"}})

        payload = (await self.web.get("/api/servers/test1/periods")).json()
        self.assertTrue(any(period["kind"] == "map" for period in payload["open"]), payload)
        self.assertEqual(payload["open"][0]["scope_target_name"], "ze_test")
        self.assertIn("map", [kind["kind"] for kind in payload["kinds"]])

        detail = (await self.web.get(f"/api/servers/test1/periods/{payload['open'][0]['id']}")).json()
        self.assertTrue(detail["is_open"])
        self.assertIn("counters", detail)

    async def test_events_can_be_filtered_by_name(self):
        admin = await self.as_admin()
        payload = (await admin.get("/api/servers/test1/events", event="player_death")).json()
        self.assertEqual(payload["total"], 2)
        self.assertIn("player_death", payload["event_names"])
        self.assertEqual((await admin.get("/api/servers/test1/events", event="nope")).status, 404)

    async def test_events_need_the_permission(self):
        # the raw event log is not public: a visitor is asked to sign in, a signed-in Viewer is refused
        self.assertEqual((await self.web.get("/api/servers/test1/events")).status, 401)
        viewer = await self.as_role(perms.VIEWER_ROLE)
        self.assertEqual((await viewer.get("/api/servers/test1/events")).status, 403)

    async def test_health_is_public(self):
        payload = (await self.web.get("/api/health")).json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["servers_online"], 1)
        self.assertEqual(payload["players_online"], 2)

    async def test_health_does_not_count_a_hidden_server_for_the_public(self):
        self.server.hidden = True
        visitor = (await WebClient(self.app).get("/api/health")).json()
        self.assertEqual((visitor["servers"], visitor["servers_online"], visitor["players_online"]), (0, 0, 0))
        admin = await self.as_admin()
        payload = (await admin.get("/api/health")).json()
        self.assertEqual((payload["servers"], payload["servers_online"], payload["players_online"]), (1, 1, 2))


class WriteRoutesTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.push_events(death(1, A, B))
        await self.server.flush()

    async def test_editing_a_stat_goes_through_the_daemon(self):
        admin = await self.as_admin()
        response = await admin.patch(f"/api/servers/test1/entities/player/{A}",
                                     {"stats": {"kills": 40}, "reason": "corrected after a reset"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.stat("player", A, "kills"), 40)            # the value the game server now sees
        self.assertTrue(any(entry["action"] == "entity.edit" for entry in self.web_repo.audit))

    async def test_editing_an_info_goes_through_the_daemon(self):
        """A team's colour is an info, which is what the panel's Infos tab sends here."""
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/team/entities",
                                   {"target_name": "ct", "display_name": "Counter-Terrorist"})
        self.assertEqual(created.status, 201, created.text)
        response = await admin.patch("/api/servers/test1/entities/team/ct",
                                     {"infos": {"color": "#3355cc"}, "reason": "the panel's own colour"})
        self.assertEqual(response.status, 200, response.text)
        team = self.server.entity_manager.get_entity_type(code="team").get_entity_by_targetname("ct")
        self.assertEqual(team.get_info_value("color"), "#3355cc")
        self.assertTrue(any(entry["action"] == "entity.edit" for entry in self.web_repo.audit))

    async def test_a_picture_set_in_the_panel_is_marked_as_this_admins(self):
        """
        A player's picture is normally Steam's, re-read on every connect. One chosen here has to survive that,
        so it is marked `manual`; clearing it hands it back to Steam.
        """
        admin = await self.as_admin()
        response = await admin.patch(f"/api/servers/test1/entities/player/{A}",
                                     {"image": "/images/players/alice.png"})
        self.assertEqual(response.status, 200, response.text)
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(player.data["image"], "/images/players/alice.png")
        self.assertEqual(player.data["image_source"], "manual")

        cleared = await admin.patch(f"/api/servers/test1/entities/player/{A}", {"image": ""})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertNotIn("image", player.data)
        self.assertNotIn("image_source", player.data)

    async def test_editing_the_name_of_a_player_who_came_back_keeps_the_picture(self):
        """The edit starts from the cached player, who was loaded from the database again in between."""
        admin = await self.as_admin()
        url = f"/api/servers/test1/entities/player/{A}"
        await admin.patch(url, {"image": "/images/players/alice.png"})
        players = self.server.entity_manager.player_entity_type
        players.remove_entity(players.get_entity_by_targetname(A))       # offline for a while
        await self.server.entity_manager.get_or_create_entity(players, A)

        self.assertEqual((await admin.get(url)).json()["image"], "/images/players/alice.png")
        response = await admin.patch(url, {"display_name": "Queen"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.repo.entity_data[players.get_entity_by_targetname(A).id],
                         {"image": "/images/players/alice.png", "image_source": "manual", "display_name": "Queen"})

    async def test_the_avatar_button_says_so_when_there_is_no_steam_key(self):
        """Two ordinary outcomes are answers, not errors: no key, and an account Steam has no picture for."""
        admin = await self.as_admin()
        self.handler.steam_avatars.api_key = ""
        response = await admin.post(f"/api/servers/test1/players/{A}/avatar", {})
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse(response.json()["success"])
        self.assertIn("Steam.WebAPIKey", response.json()["reason"])

        self.handler.steam_avatars.api_key = "key"
        self.handler.steam_avatars._fetch = lambda ids: {}
        nothing = await admin.post(f"/api/servers/test1/players/{A}/avatar", {})
        self.assertFalse(nothing.json()["success"], nothing.text)
        self.assertEqual((await admin.post("/api/servers/test1/players/76561198000000999/avatar", {})).status, 404)

    async def test_the_avatar_button_stores_the_picture_steam_gives(self):
        admin = await self.as_admin()
        self.handler.steam_avatars.api_key = "key"
        self.handler.steam_avatars._fetch = lambda ids: {steam_id: f"https://avatars/{steam_id}.jpg"
                                                         for steam_id in ids}
        with mock.patch("pulsestats.utils.steam.BATCH_WINDOW", 0.05):
            response = await admin.post(f"/api/servers/test1/players/{A}/avatar", {})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image"], f"https://avatars/{A}.jpg")
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.assertEqual(player.data["image_source"], "steam")
        self.assertTrue(any(entry["action"] == "player.avatar" for entry in self.web_repo.audit))

    async def test_editing_an_unknown_info_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.patch(f"/api/servers/test1/entities/player/{A}", {"infos": {"nonsense": "x"}})
        self.assertEqual(response.status, 400)

    async def test_editing_an_unknown_stat_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.patch(f"/api/servers/test1/entities/player/{A}", {"stats": {"nonsense": 1}})
        self.assertEqual(response.status, 400)

    async def test_an_online_player_cannot_be_deleted(self):
        admin = await self.as_admin()
        response = await admin.delete(f"/api/servers/test1/entities/player/{A}")
        self.assertEqual(response.status, 409)

    async def test_an_offline_entity_can_be_deleted(self):
        admin = await self.as_admin()
        response = await admin.delete("/api/servers/test1/entities/weapon/ak47")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(len(self.web_repo.deleted_entities), 1)

    async def player_leaves(self):
        await self.game_client.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": A}}})

    async def test_a_player_takes_the_players_permissions(self):
        """entities.manage alone neither deletes a player nor reads one back through an edit."""
        base = [perms.PERM_PANEL_VIEW, perms.PERM_SERVERS_VIEW]
        self.web_repo.create_role("Mapper", "", [*base, "entities.*"])
        self.web_repo.create_role("Corrector", "", [*base, "entities.*", perms.PERM_PLAYERS_VIEW])
        self.web_repo.create_role("Remover", "", [*base, "entities.*", perms.PERM_PLAYERS_MANAGE])
        self.web_repo.create_role("Privacy", "", [*base, perms.PERM_PLAYERS_MANAGE])
        mapper, corrector, remover, privacy = [await self.as_role(name, name.lower(), f"{name}-password")
                                               for name in ("Mapper", "Corrector", "Remover", "Privacy")]
        await self.player_leaves()
        player, weapon = f"/api/servers/test1/entities/player/{A}", "/api/servers/test1/entities/weapon/ak47"
        edit = {"stats": {"kills": 42}}

        for client, name in ((mapper, perms.PERM_PLAYERS_VIEW), (privacy, perms.PERM_ENTITIES_MANAGE)):
            refused = await client.patch(player, edit)
            self.assertEqual(refused.status, 403, refused.text)
            self.assertIn(name, refused.json()["detail"])
        self.assertEqual((await corrector.patch(player, edit)).status, 200)

        for client in (mapper, corrector):
            refused = await client.delete(player)
            self.assertEqual(refused.status, 403, refused.text)
            self.assertIn(perms.PERM_PLAYERS_MANAGE, refused.json()["detail"])
        self.assertEqual((await privacy.delete(player)).status, 403)
        self.assertEqual((await privacy.delete(weapon)).status, 403)
        self.assertEqual((await WebClient(self.app).delete(player)).status, 401)
        self.assertEqual(self.web_repo.deleted_entities, [])

        self.assertEqual((await remover.delete(player)).status, 200)
        self.assertEqual((await mapper.delete(weapon)).status, 200)

    async def test_the_builtin_roles_delete_players_as_before(self):
        for role, status in (("Moderator", 403), ("Manager", 200)):
            await self.player_leaves()
            client = await self.as_role(role, role.lower(), f"{role}-password")
            deleted = await client.delete(f"/api/servers/test1/entities/player/{A}")
            self.assertEqual(deleted.status, status, f"{role}: {deleted.text}")

    async def test_the_server_entity_cannot_be_deleted(self):
        admin = await self.as_admin()
        response = await admin.delete("/api/servers/test1/entities/server/test1")
        self.assertEqual(response.status, 409)

    async def test_settings_are_validated_before_being_written(self):
        admin = await self.as_admin()
        bad = await admin.put("/api/settings", {"values": {"PulseStats.port": 99999}})
        self.assertEqual(bad.status, 400, bad.text)
        unknown = await admin.put("/api/settings", {"values": {"Nope": 1}})
        self.assertEqual(unknown.status, 400)

        good = await admin.put("/api/settings", {"values": {"CleanupTimeDays": 14}})
        self.assertEqual(good.status, 200, good.text)
        self.assertEqual(self.repo.settings["CleanupTimeDays"], 14)

    async def test_a_steam_key_saved_here_works_without_a_restart(self):
        """
        Settings are read at startup, and the panel said so - except for the Steam ones, where it said the
        opposite: `SteamAvatars` was built once from the config, so saving a Web API key did nothing at all
        until somebody happened to restart the daemon, which is #193's "players are not getting their avatar
        from steam". The daemon adopts those now and the answer says which keys it took.
        """
        admin = await self.as_admin()
        avatars = self.handler.steam_avatars
        self.assertFalse(avatars.enabled)

        response = await admin.put("/api/settings", {"values": {"Steam.WebAPIKey": "a-real-key",
                                                               "Steam.AvatarSize": "medium"}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["applied_now"], ["Steam.AvatarSize", "Steam.WebAPIKey"])
        self.assertTrue(avatars.enabled)
        self.assertEqual((avatars.api_key, avatars.size), ("a-real-key", "medium"))
        self.assertEqual(self.handler.config.get("Steam.WebAPIKey"), "a-real-key")

        # a setting the daemon cannot adopt is still "restart to apply", and says so
        other = await admin.put("/api/settings", {"values": {"CleanupTimeDays": 14}})
        self.assertEqual(other.json()["applied_now"], [])
        self.assertIn("restart", other.json()["note"].lower())

    async def test_a_setting_an_environment_variable_pins_is_not_applied_live(self):
        """The operator said "whatever the database says, use this": the panel reports it, nothing adopts it."""
        admin = await self.as_admin()
        self.handler.config.overrides["Steam.WebAPIKey"] = "from-the-environment"
        response = await admin.put("/api/settings", {"values": {"Steam.WebAPIKey": "from-the-panel"}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["applied_now"], [])
        self.assertEqual(response.json()["overridden_by_environment"], ["Steam.WebAPIKey"])
        self.assertFalse(self.handler.steam_avatars.enabled)

    async def test_server_config_override_applies_immediately(self):
        admin = await self.as_admin()
        response = await admin.put("/api/servers/test1/config", {"values": {"MinPlayers": 5}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.config.get("MinPlayers"), 5)

        removed = await admin.put("/api/servers/test1/config", {"values": {"MinPlayers": None}})
        self.assertEqual(removed.status, 200, removed.text)
        self.assertEqual(self.server.config.get("MinPlayers"), 0)        # back to ServerConfig_Default

    async def test_invalid_config_key_is_refused(self):
        admin = await self.as_admin()
        response = await admin.put("/api/servers/test1/config", {"values": {"not a key": 1}})
        self.assertEqual(response.status, 400)

    async def test_rotating_the_token_invalidates_the_old_one(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/token")
        self.assertEqual(response.status, 200, response.text)
        token = response.json()["token"]
        self.assertIsNone(self.handler.server_manager.authenticate("secret-token"))
        self.assertIs(self.handler.server_manager.authenticate(token), self.server)

    async def test_rotating_the_token_or_disabling_the_server_closes_its_connection(self):
        admin = await self.as_admin()
        game = await self.client()
        response = await admin.post("/api/servers/test1/token")
        self.assertEqual(response.status, 200, response.text)
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await game.recv()                         # the connection made with the old token is gone
        token = response.json()["token"]
        game = await self.client(token=token)
        self.assertTrue(game.hello["success"], game.hello)
        response = await admin.patch("/api/servers/test1/settings", {"disabled": True})
        self.assertEqual(response.status, 200, response.text)
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await game.recv()
        await asyncio.sleep(0.1)                      # the connection's own cleanup
        self.assertFalse(self.server.is_online)

    async def test_schedules_crud(self):
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/schedules", {
            "name": "weekly reset", "entity_type": "player", "action": "reset_stats",
            "stat_keys": ["kills"], "interval_hours": 168,
        })
        self.assertEqual(created.status, 201, created.text)
        schedule_id = created.json()["id"]

        listing = (await admin.get("/api/servers/test1/schedules")).json()
        self.assertEqual(len(listing["items"]), 1)

        updated = await admin.patch(f"/api/servers/test1/schedules/{schedule_id}", {"is_active": False})
        self.assertEqual(updated.status, 200, updated.text)
        self.assertFalse(updated.json()["is_active"])

        self.assertEqual((await admin.delete(f"/api/servers/test1/schedules/{schedule_id}")).status, 200)
        self.assertEqual((await admin.get("/api/servers/test1/schedules")).json()["items"], [])

    async def test_schedule_for_an_unknown_entity_type_is_404(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/schedules", {
            "name": "nope", "entity_type": "dragon", "action": "delete_entities"})
        self.assertEqual(response.status, 404)

    async def test_player_privacy_is_applied_in_memory_too(self):
        admin = await self.as_admin()
        response = await admin.patch(f"/api/servers/test1/players/{A}/privacy",
                                     {"hide_rank": True, "hide_profile": False})
        self.assertEqual(response.status, 200, response.text)
        player = self.server.player_manager.get_player(A)
        self.assertTrue(player.hide_rank)
        visitor = WebClient(self.app)          # self.web is signed in as the administrator, who sees hidden ranks
        leaderboard = (await visitor.get("/api/servers/test1/entity-types/player/leaderboard",
                                         stat="kills")).json()
        self.assertNotIn(A, [item["target_name"] for item in leaderboard["items"]])

    async def test_creating_a_game_and_a_server_returns_the_token_once(self):
        admin = await self.as_admin()
        game = await admin.post("/api/games", {"name": "Team Fortress 2", "short_name": "tf2"})
        self.assertEqual(game.status, 201, game.text)

        server = await admin.post("/api/servers", {"game": "tf2", "name": "TF2 #1", "short_name": "tf1",
                                                   "ip": "203.0.113.10", "port": 27015})
        self.assertEqual(server.status, 201, server.text)
        self.assertTrue(server.json()["token"])
        created = self.handler.server_manager.servers[server.json()["id"]]
        self.assertEqual(created.short_name, "tf1")
        self.assertIs(self.handler.server_manager.authenticate(server.json()["token"]), created)
        # the existing server was not rebuilt by the reload
        self.assertIs(self.handler.server_manager.servers[1], self.server)

    async def test_a_servers_name_is_fixed_or_its_hostname(self):
        admin = await self.as_admin()
        new = {"game": "css", "short_name": "named", "ip": "203.0.113.12", "port": 27015}
        self.assertEqual((await admin.post("/api/servers", new)).status, 400)             # neither
        made = await admin.post("/api/servers", {**new, "name_from_hostname": True})
        self.assertEqual(made.status, 201, made.text)
        self.assertEqual((made.json()["name"], made.json()["name_from_hostname"], made.json()["hostname"]),
                         ("named", True, None))                                          # until it connects
        server = self.handler.server_manager.servers[made.json()["id"]]
        await server.set_hostname("My ZE server")
        settings = "/api/servers/named/settings"
        self.assertEqual((await self.web.get("/api/servers/named")).json()["name"], "My ZE server")
        fixed = (await admin.patch(settings, {"name": "Typed", "name_from_hostname": False})).json()
        self.assertEqual((fixed["name"], fixed["name_from_hostname"], fixed["hostname"]), ("Typed", False, "My ZE server"))
        await server.set_hostname("Another")
        self.assertEqual(server.name, "Typed")
        back = (await admin.patch(settings, {"name_from_hostname": True})).json()
        self.assertEqual(back["name"], "Another")                                        # at once: it is known
        self.assertEqual((await admin.patch(settings, {"name": "Typed", "hidden": False})).json()["name"], "Another")

    async def test_a_server_created_with_a_pack_has_its_schema_at_once(self):
        """#489: the pack is chosen in the New server dialog and loaded with the server, as Load a pack would."""
        admin = await self.as_admin()
        response = await admin.post("/api/servers", {"game": "css", "name": "CS:S #2", "short_name": "packed",
                                                     "ip": "203.0.113.11", "port": 27015, "pack": "css_default.json"})
        self.assertEqual(response.status, 201, response.text)
        result = response.json()["pack_result"]
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(result["pack"], "css_default.json")
        self.assertTrue(result["counts"]["stats"])
        created = self.handler.server_manager.servers[response.json()["id"]]
        self.assertIn("kills", created.entity_manager.player_entity_type.stats)
        # and the game server's half: the zip of the game's plugins, of this daemon's version
        plugins = response.json()["plugins"]
        self.assertEqual(plugins["key"], "css")
        self.assertIn("pulsestats_css", plugins["plugins"])
        self.assertTrue(plugins["url"].endswith("/pulsestats-plugins-css.zip"))
        actions = [entry["action"] for entry in (await admin.get("/api/audit")).json()["items"]]
        self.assertIn("server.apply_pack", actions)

    async def test_a_server_with_a_pack_that_is_not_there_is_not_created(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers", {"game": "css", "name": "nope", "short_name": "nope",
                                                     "ip": "203.0.113.12", "port": 27015, "pack": "nope.json"})
        self.assertEqual(response.status, 404, response.text)
        self.assertIsNone(self.context.find_server("nope"))

    async def test_a_server_without_a_pack_has_no_pack_result(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers", {"game": "css", "name": "bare", "short_name": "bare",
                                                     "ip": "203.0.113.13", "port": 27015})
        self.assertEqual(response.status, 201, response.text)
        self.assertNotIn("pack_result", response.json())
        created = self.handler.server_manager.servers[response.json()["id"]]
        self.assertNotIn("kills", created.entity_manager.player_entity_type.stats)

    async def test_duplicate_server_address_is_refused(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers", {"game": "css", "name": "dup", "short_name": "dup",
                                                     "ip": self.server.ip, "port": self.server.port})
        self.assertEqual(response.status, 409)

    async def test_a_rename_to_a_taken_name_or_address_is_refused(self):
        admin = await self.as_admin()
        await admin.post("/api/games", {"name": "Two", "short_name": "g2"})
        made = await admin.post("/api/servers", {"game": "css", "name": "Two", "short_name": "test2",
                                                 "ip": self.server.ip, "port": self.server.port + 1})
        self.assertEqual(made.status, 201, made.text)
        game, server = "/api/games/css", "/api/servers/test1/settings"
        for path, body in ((game, {"short_name": "g2"}), (server, {"short_name": "test2"}),
                           (server, {"port": self.server.port + 1})):
            refused = await admin.patch(path, body)
            self.assertEqual(refused.status, 409, f"{path} {body}: {refused.text}")
        # its own values are not taken: the panel sends the whole form back
        for path, body in ((game, {"short_name": "css"}),
                           (server, {"short_name": "test1", "ip": self.server.ip, "port": self.server.port})):
            self.assertEqual((await admin.patch(path, body)).status, 200, f"{path} {body}")

    async def test_a_game_with_servers_cannot_be_deleted(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.delete("/api/games/css")).status, 409)

    async def test_audit_log_records_who_did_what(self):
        admin = await self.as_admin()
        await admin.put("/api/settings", {"values": {"CleanupTimeDays": 21}})
        payload = (await admin.get("/api/audit")).json()
        actions = [entry["action"] for entry in payload["items"]]
        self.assertIn("settings.update", actions)
        self.assertIn("auth.login", actions)
        self.assertEqual(payload["items"][0]["username"], "admin")

    async def test_an_update_is_audited_and_installed_once_at_a_time(self):
        admin = await self.as_admin()
        started, finish, installs = threading.Event(), threading.Event(), []

        def install(_log):
            installs.append(1)
            started.set()
            finish.wait(10)
            return "9.9.9"

        with mock.patch("pulsestats.updater.install", install), \
                mock.patch("pulsestats.updater.request_restart", lambda _delay: True):
            first = asyncio.create_task(admin.post("/api/update"))
            await asyncio.to_thread(started.wait, 10)
            second = asyncio.create_task(admin.post("/api/update"))
            await asyncio.wait({second}, timeout=1)
            finish.set()
            self.assertEqual(((await second).status, (await first).status), (409, 200))
        self.assertEqual(len(installs), 1)
        items = (await admin.get("/api/audit", action="update.")).json()["items"]
        self.assertEqual([(item["action"], item["target"], item["username"], item["ip"]) for item in items],
                         [("update.install", "version:9.9.9", "admin", "127.0.0.1")])

    async def test_an_update_that_fails_is_audited_and_does_not_block_the_next(self):
        admin = await self.as_admin()
        with mock.patch("pulsestats.updater.install", side_effect=RuntimeError("no asset")):
            for _ in range(2):
                self.assertEqual((await admin.post("/api/update")).status, 502)
        items = (await admin.get("/api/audit", action="update.")).json()["items"]
        self.assertEqual([(item["action"], item["detail"]) for item in items],
                         [("update.failed", {"error": "no asset"})] * 2)

    async def test_the_audit_log_does_not_keep_a_credential(self):
        admin, key = await self.as_admin(), "Steam.WebAPIKey"
        masked = "************7890"
        saved = await admin.put("/api/settings", {"values": {key: "FIRSTKEY7890", "CleanupTimeDays": 21}})
        self.assertEqual(saved.status, 200, saved.text)
        self.assertEqual(self.web_repo.audit[-1]["detail"], {key: masked, "CleanupTimeDays": 21})

        self.web_repo.repository.settings.pop(key, None)                   # a daemon that has no row for it yet
        created = await admin.post("/api/settings", {"key": key, "value": "SECONDKEY7890"})
        self.assertEqual(created.status, 201, created.text)
        self.assertEqual(self.web_repo.audit[-1]["detail"], {"value": masked})

        # the rows an older version wrote in full are masked when they are read
        self.web_repo.add_audit(None, "old", "settings.update", "settings", {key: "THIRDKEY7890"})
        self.web_repo.add_audit(None, "old", "settings.create", f"setting:{key}", {"value": "FOURTHKEY7890"})
        self.web_repo.add_audit(None, "old", "settings.create", "setting:ServerConfig_Default.x", {"value": "shown"})
        log = await admin.get("/api/audit", action="settings.")
        self.assertEqual([entry["detail"] for entry in log.json()["items"]],
                         [{"value": "shown"}, {"value": masked}, {key: masked}, {"value": masked},
                          {key: masked, "CleanupTimeDays": 21}])

    async def test_audit_needs_the_permission(self):
        client = await self.as_role("Manager", "manager", "manager-password")
        self.assertEqual((await client.get("/api/audit")).status, 403)


class ReviewFixesTests(WebBase):
    """Regressions found in the review of the panel (PR #93)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B))
        await self.server.flush()

    async def custom_role(self, name: str, permissions: list[str], username: str) -> WebClient:
        admin = await self.as_admin()
        created = await admin.post("/api/roles", {"name": name, "permissions": permissions})
        self.assertEqual(created.status, 201, created.text)
        return await self.as_role(name, username, f"{username}-password")

    # ---- daemon state ------------------------------------------------------------------------
    async def test_creating_a_game_keeps_the_servers_of_the_other_games(self):
        game = self.server.game
        admin = await self.as_admin()
        self.assertEqual((await admin.post("/api/games", {"name": "Team Fortress 2", "short_name": "tf2"})).status,
                         201)
        # the same Game object, still holding its server: flush_all() walks game.servers
        self.assertIs(self.handler.game_manager.get_game_by_id(game.id), game)
        self.assertIs(game.servers.get(self.server.id), self.server)

    async def test_deleting_an_entity_forgets_it_in_the_open_periods(self):
        from pulsestats.period.PeriodManager import Period
        from pulsestats.utils.common import utcnow

        admin = await self.as_admin()
        weapon = (await admin.get("/api/servers/test1/entities/weapon/ak47")).json()
        weapon_id, other_id = int(weapon["entity_id"]), 999_999
        period = Period(id=4242, kind="review", started_at=utcnow())
        period.counters = {(weapon_id, 1): 3.0, (other_id, 1): 1.0}
        period.dirty = {(weapon_id, 1), (other_id, 1)}
        period.meta = {weapon_id: ("weapon", "ak47"), other_id: ("weapon", "deagle")}
        self.server.period_manager.open["review"] = period
        try:
            response = await admin.delete("/api/servers/test1/entities/weapon/ak47")
            self.assertEqual(response.status, 200, response.text)
            self.assertEqual(list(period.counters), [(other_id, 1)])
            self.assertFalse(any(key[0] == weapon_id for key in period.dirty))
            self.assertNotIn(weapon_id, period.meta)
        finally:
            self.server.period_manager.open.pop("review", None)

    async def test_an_event_that_comes_while_an_entity_is_deleted_does_not_name_it(self):
        from pulsestats.core.Batch import BufferedEvent
        from pulsestats.utils.common import utcnow

        admin = await self.as_admin()
        weapon_id = int((await admin.get("/api/servers/test1/entities/weapon/ak47")).json()["entity_id"])
        original = self.web_repo.delete_entity

        def slow_delete(entity_id):
            self.server.buffer_event(BufferedEvent(self.server.id, 1, 99, {}, utcnow(), {"weapon": weapon_id, "victim": 7}))
            return original(entity_id)
        with mock.patch.object(self.web_repo, "delete_entity", side_effect=slow_delete):
            response = await admin.delete("/api/servers/test1/entities/weapon/ak47")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual([event.participants for event in self.server.event_buffer if event.seq == 99], [{"victim": 7}])

    async def test_editing_an_unknown_entity_is_404_and_creates_nothing(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entities/weapon/typo-gun", {"stats": {"kills": 1}})
        self.assertEqual(response.status, 404, response.text)
        self.assertIsNone(self.web_repo.get_entity_row(
            self.server.entity_manager.get_entity_type(code="weapon").id, "typo-gun"))

    # ---- schedules and config ------------------------------------------------------------------
    async def test_schedule_inputs_that_mysql_would_refuse_are_4xx(self):
        admin = await self.as_admin()
        everything = await admin.post("/api/servers/test1/schedules", {
            "name": "wipe", "entity_type": "player", "action": "delete_entities", "older_than_days": 0})
        self.assertEqual(everything.status, 422, everything.text)
        created = await admin.post("/api/servers/test1/schedules", {
            "name": "weekly", "entity_type": "player", "action": "reset_stats", "interval_hours": 168})
        self.assertEqual(created.status, 201, created.text)
        duplicate = await admin.post("/api/servers/test1/schedules", {
            "name": "weekly", "entity_type": "player", "action": "reset_stats"})
        self.assertEqual(duplicate.status, 409, duplicate.text)
        nulled = await admin.patch(f"/api/servers/test1/schedules/{created.json()['id']}", {"name": None})
        self.assertEqual(nulled.status, 400, nulled.text)

    async def test_a_config_value_of_the_wrong_kind_writes_nothing(self):
        admin = await self.as_admin()
        response = await admin.put("/api/servers/test1/config", {"values": {"MinPlayers": 3, "IncludeBotsPlayers": "false"}})
        self.assertEqual(response.status, 400, response.text)
        self.assertEqual(self.server.config.get("MinPlayers"), 0)         # the first, valid key was not written

    async def test_the_players_listing_carries_playtime_and_activity(self):
        """#296: every row has its playtime, its active days of the last 14 and that as a percentage."""
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/players", sort="last_seen")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["activity_days"], 14)
        for row in response.json()["items"]:
            self.assertGreaterEqual(row["playtime"], 0)
            self.assertTrue(0 <= row["activity"] <= 100)

    async def test_the_players_listing_sorts_by_playtime(self):
        """#315: sort=playtime orders the page by the seconds played, most first."""
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/players", sort="playtime")
        self.assertEqual(response.status, 200, response.text)
        playtimes = [row["playtime"] for row in response.json()["items"]]
        self.assertEqual(playtimes, sorted(playtimes, reverse=True))

    async def test_the_ranking_of_players_can_leave_the_bots_out(self):
        """The server's best player is a person: ?bots=without on the players' leaderboard."""
        admin = await self.as_admin()
        for bots, check in (("without", lambda name: not name.upper().startswith("BOT")),
                            ("only", lambda name: name.upper().startswith("BOT"))):
            reply = await admin.get("/api/servers/test1/entity-types/player/leaderboard", bots=bots)
            self.assertEqual(reply.status, 200, reply.text)
            self.assertTrue(all(check(row["target_name"]) for row in reply.json()["items"]), bots)

    async def test_the_new_players_of_a_window(self):
        """#340: joined_since / joined_before narrow the players to the ones who first joined in that window."""
        admin = await self.as_admin()
        everybody = (await admin.get("/api/servers/test1/players", sort="first_joined")).json()["items"]
        future = (await admin.get("/api/servers/test1/players", joined_since="2999-01-01T00:00:00Z")).json()
        self.assertEqual(future["items"], [])
        past = (await admin.get("/api/servers/test1/players", joined_since="2000-01-01T00:00:00Z")).json()
        self.assertEqual(len(past["items"]), len([row for row in everybody if row.get("first_joined")]))
        before = (await admin.get("/api/servers/test1/players", joined_before="2000-01-01T00:00:00Z")).json()
        self.assertEqual([row for row in before["items"] if row.get("first_joined")], [])

    async def test_go_to_page_opens_the_ranking_where_the_player_is(self):
        """#342: ?around= answers the page of the ranking (no search) that holds one player, and its offset."""
        admin = await self.as_admin()
        ranking = (await admin.get("/api/servers/test1/players", sort="stat", limit=1)).json()
        if ranking["total"] < 2:
            self.skipTest("needs two players")
        everybody = (await admin.get("/api/servers/test1/players", sort="stat", limit=100)).json()["items"]
        last = everybody[-1]
        page = (await admin.get("/api/servers/test1/players", sort="stat", limit=1, around=last["target_name"])).json()
        self.assertEqual(page["offset"], len(everybody) - 1)
        self.assertEqual(page["items"][0]["target_name"], last["target_name"])
        refused = await admin.get("/api/servers/test1/players", sort="stat", search="a", around=last["target_name"])
        self.assertEqual(refused.status, 400, refused.text)
        missing = await admin.get("/api/servers/test1/players", sort="stat", around="nobody")
        self.assertEqual(missing.status, 404, missing.text)

    async def test_the_players_listing_sorts_by_activity(self):
        """#339: sort=activity orders the page by the activity bar, most active first; a profile carries it too."""
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/players", sort="activity")
        self.assertEqual(response.status, 200, response.text)
        items = response.json()["items"]
        activity = [row["activity"] for row in items]
        self.assertEqual(activity, sorted(activity, reverse=True))
        if items:
            profile = (await admin.get(f"/api/servers/test1/players/{items[0]['target_name']}")).json()
            self.assertEqual(profile["activity"], items[0]["activity"])
            self.assertEqual(profile["activity_days"], 14)

    def test_activity_decays_with_the_days_away(self):
        """#315: two days away is still 100%, three 95%, and it never goes below 0."""
        from pulsestats.api.web.routes.players import activity_percent
        now = utcnow()
        self.assertEqual(activity_percent(now - timedelta(days=2), False, now), 100)
        self.assertEqual(activity_percent(now - timedelta(days=3), False, now), 95)
        self.assertEqual(activity_percent(now - timedelta(days=200), False, now), 0)
        self.assertEqual(activity_percent(None, True, now), 100)

    async def test_new_players_per_day(self):
        """#298: ?days= gives one point per day, today last."""
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/charts/new-players", days=30)
        self.assertEqual(response.status, 200, response.text)
        body = response.json()
        self.assertEqual(len(body["points"]), 30)
        self.assertEqual(body["days"], 30)
        self.assertEqual(body["total"], sum(point["players"] for point in body["points"]))
        self.assertEqual((await admin.get("/api/servers/test1/charts/new-players", days=93)).status, 422)

    async def test_every_session_of_a_player_a_page_at_a_time(self):
        """#299: GET .../players/<target>/sessions pages through all of them."""
        admin = await self.as_admin()
        player_type = self.server.entity_manager.player_entity_type
        player = await self.server.entity_manager.get_or_create_entity(player_type, "76561198000000077")
        await self.server.flush()
        response = await admin.get("/api/servers/test1/players/76561198000000077/sessions", limit=2)
        self.assertEqual(response.status, 200, response.text)
        body = response.json()
        self.assertEqual(body["total"], self.web_repo.count_player_sessions(player.id))
        self.assertLessEqual(len(body["items"]), 2)
        self.assertEqual((await admin.get("/api/servers/test1/players/nobody/sessions")).status, 404)

    async def test_the_players_with_or_without_the_bots(self):
        """#300: ?bots=without / only."""
        admin = await self.as_admin()
        player_type = self.server.entity_manager.player_entity_type
        for name in ("BOT_Ann", "76561198000000099"):
            await self.server.entity_manager.get_or_create_entity(player_type, name)
        await self.server.flush()
        names = {}
        for bots in ("with", "without", "only"):
            response = await admin.get("/api/servers/test1/players", bots=bots, sort="last_seen")
            self.assertEqual(response.status, 200, response.text)
            names[bots] = {row["target_name"] for row in response.json()["items"]}
        self.assertTrue(all(name.upper().startswith("BOT") for name in names["only"]))
        self.assertFalse(any(name.upper().startswith("BOT") for name in names["without"]))
        self.assertEqual(names["only"] | names["without"], names["with"])

    async def test_a_config_formula_and_a_number_may_replace_each_other(self):
        """#294: a formula is the number it works out to, so the kind check lets one replace the other."""
        admin = await self.as_admin()
        self.server.config.set_game_default("boss_points", 5)
        formula = "10 if server.players > 10 else 5"
        response = await admin.put("/api/servers/test1/config", {"values": {"boss_points": formula}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.config.get("boss_points"), formula)
        response = await admin.put("/api/servers/test1/config", {"values": {"boss_points": 2}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.config.get("boss_points"), 2)
        response = await admin.put("/api/servers/test1/config", {"values": {"boss_points": "two"}})
        self.assertEqual(response.status, 400, response.text)
        # "5" over a formula stayed text: every rule that added it to a number failed from then on
        self.server.config.set_override("boss_points", formula)
        for text in ("5", " 5.5 ", "true", "False"):
            with self.subTest(text=text):
                response = await admin.put("/api/servers/test1/config", {"values": {"boss_points": text}})
                self.assertEqual(response.status, 400, response.text)
                self.assertIn("is a formula", response.text)
        self.assertEqual(self.server.config.get("boss_points"), formula)
        for value in (5, True, "-5", "config.SkillMode * 2"):
            with self.subTest(value=value):
                self.server.config.set_override("boss_points", formula)
                response = await admin.put("/api/servers/test1/config", {"values": {"boss_points": value}})
                self.assertEqual(response.status, 200, response.text)
                self.assertIs(type(self.server.config.get("boss_points")), type(value))
        # a title with a dash reads as a formula: another title still replaces it
        self.server.config.set_override("title", "Top-Killer")
        response = await admin.put("/api/servers/test1/config", {"values": {"title": "Best player"}})
        self.assertEqual(response.status, 200, response.text)
        # the daemon reads MinPlayers itself and would never work a formula out
        response = await admin.put("/api/servers/test1/config", {"values": {"MinPlayers": formula}})
        self.assertEqual(response.status, 400, response.text)

    async def test_the_config_says_which_keys_hold_or_may_hold_a_formula(self):
        admin = await self.as_admin()
        self.server.config.set_game_default("boss_points", "10 if server.players > 10 else 5")
        self.server.config.set_game_default("wave_points", 5)
        self.server.config.set_group_layer({"boss_points": 20}, {"boss_points": "xmas"})
        rows = {row["key"]: row for row in (await admin.get("/api/servers/test1/config")).json()["items"]}
        self.assertEqual({key: (rows[key]["takes_formula"], rows[key]["is_formula"], rows[key].get("base_is_formula"))
                          for key in ("boss_points", "wave_points", "MinPlayers")},
                         {"boss_points": (True, False, True), "wave_points": (True, False, None),
                          "MinPlayers": (False, False, None)})

    # ---- exposure ------------------------------------------------------------------------------
    async def test_visitors_cannot_read_settings_schedules_or_server_config(self):
        visitor = WebClient(self.app)
        for path in ("/api/settings", "/api/servers/test1/schedules", "/api/servers/test1/config"):
            self.assertEqual((await visitor.get(path)).status, 401, path)

    async def test_a_hidden_profile_is_hidden_from_the_entity_routes_too(self):
        await self.game_client.set_player_privacy(A, False, True)
        visitor = WebClient(self.app)
        self.assertEqual((await visitor.get(f"/api/servers/test1/entities/player/{A}")).status, 404)
        listing = (await visitor.get("/api/servers/test1/entity-types/player/entities")).json()
        self.assertNotIn(A, [item["target_name"] for item in listing["items"]])
        leaderboard = (await visitor.get("/api/servers/test1/entity-types/player/leaderboard", stat="kills")).json()
        self.assertNotIn(A, [item["target_name"] for item in leaderboard["items"]])

    async def test_a_hidden_entity_type_is_404_without_hidden_view(self):
        weapon_type = self.server.entity_manager.get_entity_type(code="weapon")
        weapon_type.data["hidden"] = True
        try:
            visitor = WebClient(self.app)
            self.assertEqual((await visitor.get("/api/servers/test1/entity-types/weapon/entities")).status, 404)
            self.assertEqual((await visitor.get("/api/servers/test1/entities/weapon/ak47")).status, 404)
            admin = await self.as_admin()
            self.assertEqual((await admin.get("/api/servers/test1/entities/weapon/ak47")).status, 200)
        finally:
            weapon_type.data.pop("hidden", None)

    # ---- privilege escalation --------------------------------------------------------------------
    async def test_users_manage_cannot_make_anyone_administrator(self):
        client = await self.custom_role("User admins", ["panel.view", "users.view", "users.manage"], "useradmin")
        me = (await client.get("/api/auth/me")).json()
        users = {user["username"]: user for user in (await client.get("/api/users")).json()["items"]}
        promote = await client.patch(f"/api/users/{users['useradmin']['id']}", {"role": perms.ADMINISTRATOR_ROLE})
        self.assertEqual(promote.status, 403, promote.text)
        reset_admin = await client.patch(f"/api/users/{users['admin']['id']}", {"password": "taken-over-1"})
        self.assertEqual(reset_admin.status, 403, reset_admin.text)
        self.assertEqual(me["role"], "User admins")

    async def test_roles_manage_cannot_grant_what_it_does_not_hold(self):
        client = await self.custom_role("Role admins", ["panel.view", "roles.view", "roles.manage"], "roleadmin")
        roles = {role["name"]: role for role in (await client.get("/api/roles")).json()["items"]}
        widen = await client.patch(f"/api/roles/{roles['Role admins']['id']}", {"permissions": ["*"]})
        self.assertEqual(widen.status, 403, widen.text)
        create = await client.post("/api/roles", {"name": "Sneaky", "permissions": ["users.manage"]})
        self.assertEqual(create.status, 403, create.text)

    async def test_every_permission_but_the_wildcard_cannot_hand_out_the_wildcard(self):
        client = await self.custom_role("Nearly", list(perms.ALL_PERMISSIONS), "nearly")
        me = (await client.get("/api/auth/me")).json()
        administrator = self.web_repo.get_role_by_name(perms.ADMINISTRATOR_ROLE)
        admin = self.web_repo.get_user_by_username("admin")
        for method, path, body in (
                ("PATCH", f"/api/users/{me['id']}", {"role": perms.ADMINISTRATOR_ROLE}),
                ("PATCH", f"/api/users/{admin['id']}", {"password": "taken-over-1"}),
                ("POST", "/api/users", {"username": "bob", "password": "bob-password-1",
                                        "role": perms.ADMINISTRATOR_ROLE}),
                ("POST", "/api/roles", {"name": "Sneaky", "permissions": ["*"]}),
                ("PATCH", f"/api/roles/{administrator['id']}", {"description": "Mine"})):
            response = await client.request(method, path, json_body=body)
            self.assertEqual(response.status, 403, f"{method} {path}: {response.text}")
        # what it holds, it may still hand out
        created = await client.post("/api/roles", {"name": "Servers", "permissions": ["servers.*"]})
        self.assertEqual(created.status, 201, created.text)

    async def test_settings_manage_cannot_change_who_gets_in(self):
        client = await self.custom_role("Settings admins", ["panel.view", "settings.view", "settings.manage"], "settingsadmin")
        response = await client.put("/api/settings", {"values": {"WebAPI.AnonymousRole": perms.ADMINISTRATOR_ROLE}})
        self.assertEqual(response.status, 403, response.text)
        allowed = await client.put("/api/settings", {"values": {"CleanupTimeDays": 30}})
        self.assertEqual(allowed.status, 200, allowed.text)

    # ---- login and CSRF --------------------------------------------------------------------------
    async def test_a_cookie_write_without_the_csrf_header_is_refused(self):
        admin = await self.as_admin()
        admin.csrf_header = False
        response = await admin.put("/api/settings", {"values": {"CleanupTimeDays": 30}})
        self.assertEqual(response.status, 403, response.text)

        token = (await WebClient(self.app).login("admin", ADMIN_PASSWORD)).json()["token"]
        script = WebClient(self.app, csrf_header=False)       # a script with a bearer token is not a browser
        response = await script.request("PUT", "/api/settings", json_body={"values": {"CleanupTimeDays": 30}},
                                        headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status, 200, response.text)

    async def test_x_forwarded_for_does_not_dodge_the_throttle(self):
        self.context.throttle.max_attempts = 3
        for attempt in range(3):
            await self.web.request("POST", "/api/auth/login", json_body={"username": "admin", "password": "wrong"},
                                   headers={"X-Forwarded-For": f"198.51.100.{attempt}"})
        response = await self.web.request("POST", "/api/auth/login",
                                          json_body={"username": "admin", "password": ADMIN_PASSWORD},
                                          headers={"X-Forwarded-For": "198.51.100.200"})
        self.assertEqual(response.status, 429, response.text)

    async def test_the_throttle_also_counts_per_address_and_username(self):
        """Signing in to one's own account clears the address, not what it already guessed at another one."""
        self.context.throttle.max_attempts = 3
        self.web_repo.create_user("mallory", hash_password("mallory-password"),
                                  int(self.web_repo.get_role_by_name(perms.VIEWER_ROLE)["id"]), "mallory")
        client = WebClient(self.app, client_ip="192.0.2.7")
        for _ in range(2):
            await client.login("admin", "wrong")
        self.assertEqual((await client.login("mallory", "mallory-password")).status, 200)
        await client.login("admin", "wrong")
        self.assertEqual((await client.login("admin", ADMIN_PASSWORD)).status, 429)

    async def test_a_name_the_database_finds_loosely_is_not_another_way_in(self):
        """MySQL finds 'admin' for 'admin ': the throttle counts them apart, so only the name itself signs in."""
        exact = self.web_repo.get_user_by_username
        with mock.patch.object(self.web_repo, "get_user_by_username", lambda name: exact(name.rstrip(" ").lower())):
            self.assertEqual((await self.web.login("admin  ", ADMIN_PASSWORD)).status, 401)
            # another case is the same name for the throttle: whether it exists is up to the column's collation
            self.assertEqual((await self.web.login("Admin", ADMIN_PASSWORD)).status, 200)
            self.assertEqual((await self.web.login("admin", ADMIN_PASSWORD)).status, 200)

    async def test_the_current_password_of_a_change_is_throttled(self):
        client = await self.as_role(perms.VIEWER_ROLE)
        self.context.throttle.max_attempts = 3

        async def change(current: str) -> int:
            return (await client.post("/api/auth/password", {"current_password": current,
                                                             "new_password": "a-new-password"})).status

        with self.assertLogs("pulsestats.webapi", "INFO") as logs:
            self.assertEqual([await change("wrong") for _ in range(3)], [403] * 3)
        self.assertIn("wrong current password for 'tester'", logs.output[0])
        self.assertEqual(await change("tester-password"), 429)

    async def test_a_right_current_password_clears_the_wrong_ones(self):
        client = await self.as_role(perms.VIEWER_ROLE)
        self.context.throttle.max_attempts = 3
        body = {"current_password": "wrong", "new_password": "a-new-password"}
        for _ in range(2):
            self.assertEqual((await client.post("/api/auth/password", body)).status, 403)
        changed = await client.post("/api/auth/password", {**body, "current_password": "tester-password"})
        self.assertEqual(changed.status, 200, changed.text)
        for _ in range(3):
            self.assertEqual((await client.post("/api/auth/password", body)).status, 403)

    async def test_nobody_can_lock_the_administrator_out(self):
        """
        Wrong passwords for 'admin' from many addresses: past the username's ceiling, the addresses that failed
        are refused, but the administrator, from an address that did not, still signs in.
        """
        self.context.throttle.max_attempts = 3
        ceiling = 3 * USERNAME_FACTOR
        for attempt in range(ceiling):
            await WebClient(self.app, client_ip=f"192.0.2.{attempt}").login("admin", "wrong")
        refused = await WebClient(self.app, client_ip="192.0.2.0").login("admin", ADMIN_PASSWORD)
        self.assertEqual(refused.status, 429, refused.text)
        response = await WebClient(self.app, client_ip="198.51.100.50").login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)

    async def test_an_ipv6_client_is_counted_by_its_64(self):
        self.context.throttle.max_attempts = 3
        for attempt in range(3):
            await WebClient(self.app, client_ip=f"2001:db8:1:2::{attempt + 1}").login("admin", "wrong")
        response = await WebClient(self.app, client_ip="2001:db8:1:2:ffff::9").login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 429, response.text)
        other = await WebClient(self.app, client_ip="2001:db8:1:3::1").login("admin", ADMIN_PASSWORD)
        self.assertEqual(other.status, 200, other.text)

    async def test_parallel_sign_ins_are_throttled_and_hash_a_few_at_a_time(self):
        """
        A burst of parallel wrong passwords from one address: each is counted when it starts, so only the first
        max_attempts reach the password check, and those check it at most context.login_slots at a time.
        """
        self.context.throttle.max_attempts = 3
        lock, running, checks = threading.Lock(), [0], []

        def slow_check(password, stored):
            with lock:
                running[0] += 1
                checks.append(running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return False

        with mock.patch("pulsestats.api.web.routes.auth.verify_password_or_dummy", slow_check):
            responses = await asyncio.gather(*(self.web.login("admin", "wrong") for _ in range(20)))
        statuses = sorted(response.status for response in responses)
        self.assertEqual(statuses, [401] * 3 + [429] * 17)
        self.assertEqual(len(checks), 3)
        self.assertLessEqual(max(checks), 2)

    async def test_a_refused_role_does_not_count_as_a_guess(self):
        """The right password for a role without panel.view is a 403, and it does not use up the address."""
        self.context.throttle.max_attempts = 1
        role = self.web_repo.create_role("Nothing", "", [])
        self.web_repo.create_user("nobody", hash_password("nobody-password"), int(role), "nobody")
        for _ in range(3):
            self.assertEqual((await self.web.login("nobody", "nobody-password")).status, 403)
        self.assertEqual((await self.web.login("admin", ADMIN_PASSWORD)).status, 200)


class SchemaEditorTests(WebBase):
    """
    Adding an entity type, a stat with its rules, an entity, an event type and a config key from the panel
    (api/web/routes/definitions.py). The point of every test here is that the DAEMON changed, not only a row: a
    stat added through the API has to fire on the next event without a restart.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()

    def type_of(self, code: str):
        return self.server.entity_manager.get_entity_type(code=code)

    async def add_type(self, code: str = "boss", **fields) -> dict:
        admin = await self.as_admin()
        body = {"code": code, "display_name": code.title(), **fields}
        response = await admin.post("/api/servers/test1/entity-types", body)
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    # ---- entity types --------------------------------------------------------------------------
    async def test_an_entity_type_is_created_in_the_running_daemon(self):
        payload = await self.add_type("boss", auto_create=True, image="/img/boss.png")
        self.assertEqual(payload["code"], "boss")
        self.assertEqual(payload["image"], "/img/boss.png")
        entity_type = self.type_of("boss")
        self.assertIsNotNone(entity_type)
        self.assertTrue(entity_type.auto_create)
        self.assertEqual(self.repo.entity_types[(self.server.id, "boss")]["display_name"], "Boss")

    async def test_a_duplicate_entity_type_is_a_409(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types",
                                    {"code": "boss", "display_name": "Bosses"})
        self.assertEqual(response.status, 409, response.text)

    async def test_an_entity_type_is_patched_without_losing_its_other_flags(self):
        await self.add_type("boss", auto_create=True, keep_in_memory=False)
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/boss", {"display_name": "Bosses"})
        self.assertEqual(response.status, 200, response.text)
        entity_type = self.type_of("boss")
        self.assertEqual(entity_type.display_name, "Bosses")
        self.assertTrue(entity_type.auto_create)                 # untouched by a patch that did not mention it
        self.assertFalse(entity_type.keep_in_memory)

    # ---- the stat a type is ranked by ----------------------------------------------------------
    async def test_any_type_can_be_given_the_stat_it_is_ranked_by(self):
        """
        Ranking used to be configurable for players alone (the server's `main_player_stat` column), so a
        leaderboard of weapons or maps fell back to whichever rankable stat happened to come first.
        """
        await self.add_type("boss", auto_create=True)
        admin = await self.as_admin()
        for key in ("defeats", "escapes"):
            created = await admin.post("/api/servers/test1/entity-types/boss/stats", {
                "stat_key": key, "display_name": key.title(),
                "value_config": {"section": "general", "type": "int", "initial": 0}, "is_leaderboard": True,
            })
            self.assertEqual(created.status, 201, created.text)

        # with nothing chosen it is the first rankable stat, which is an arbitrary answer
        default = (await admin.get("/api/servers/test1/entity-types/boss")).json()
        self.assertEqual(default["main_stat"], "defeats")
        self.assertIsNone(default["main_stat_choice"])

        response = await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": "escapes"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["main_stat"], "escapes")
        self.assertEqual(response.json()["main_stat_choice"], "escapes")
        self.assertEqual(self.type_of("boss").main_stat_key, "escapes")
        # and that is what the leaderboard opens on
        board = (await admin.get("/api/servers/test1/entity-types/boss/leaderboard")).json()
        self.assertEqual(board["stat"]["stat_key"], "escapes")

    async def test_the_ranked_stat_can_be_cleared_back_to_the_default(self):
        await self.add_type("boss", auto_create=True)
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/boss/stats", {
            "stat_key": "defeats", "display_name": "Defeats",
            "value_config": {"section": "general", "type": "int", "initial": 0}, "is_leaderboard": True,
        })
        self.assertEqual(created.status, 201, created.text)
        await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": "defeats"})
        response = await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": ""})
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(self.type_of("boss").main_stat_key)
        self.assertEqual(response.json()["main_stat"], "defeats")     # the fallback, not a choice
        self.assertIsNone(response.json()["main_stat_choice"])

    async def test_a_ranked_stat_that_cannot_be_ranked_is_refused(self):
        await self.add_type("boss", auto_create=True)
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/boss/stats", {
            "stat_key": "note", "display_name": "Note",
            "value_config": {"section": "general", "type": "string", "initial": ""}, "is_leaderboard": False,
        })
        self.assertEqual(created.status, 201, created.text)
        unknown = await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": "nonsense"})
        self.assertEqual(unknown.status, 400, unknown.text)
        not_ranked = await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": "note"})
        self.assertEqual(not_ranked.status, 400, not_ranked.text)
        self.assertIn("leaderboard", not_ranked.json()["detail"])
        # a number that is not ranked yet is fine: the chosen stat becomes the main one, and rankable
        await admin.post("/api/servers/test1/entity-types/boss/stats", {
            "stat_key": "wins", "display_name": "Wins", "value_config": {"section": "general", "type": "int", "initial": 0}})
        chosen = await admin.patch("/api/servers/test1/entity-types/boss", {"main_stat": "wins"})
        self.assertEqual(chosen.status, 200, chosen.text)
        self.assertEqual(chosen.json()["main_stat"], "wins")
        self.assertTrue(self.type_of("boss").stats["wins"].is_main)
        self.assertTrue(self.type_of("boss").stats["wins"].is_leaderboard)

    async def test_a_pack_may_name_a_stat_that_does_not_exist_yet(self):
        # a type is created empty and its stats are registered afterwards: "unknown stat" is normal at that
        # moment, and refusing it would make a pack unloadable
        payload = await self.add_type("boss", main_stat="wins")
        self.assertEqual(payload["main_stat_choice"], "wins")
        self.assertIsNone(payload["main_stat"])                       # nothing to rank by yet, so no ranking

    async def test_the_server_type_is_flagged_as_such(self):
        listing = (await (await self.as_admin()).get("/api/servers/test1/entity-types")).json()["items"]
        by_code = {entry["code"]: entry for entry in listing}
        self.assertTrue(by_code["server"]["is_server"])
        self.assertFalse(by_code["player"]["is_server"])
        self.assertFalse(by_code["weapon"]["is_server"])

    async def test_the_builtin_types_keep_auto_create(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/player", {"auto_create": False})
        self.assertEqual(response.status, 400, response.text)
        self.assertTrue(self.type_of("player").auto_create)

    async def test_a_data_object_without_auto_create_keeps_it_on_a_builtin_type(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/player", {"data": {"hidden": False}})
        self.assertEqual(response.status, 200, response.text)
        self.assertTrue(self.type_of("player").auto_create)      # EntityType.auto_create defaults to False

    async def test_the_builtin_types_stay_in_memory(self):
        admin = await self.as_admin()
        for code in ("player", "server"):
            response = await admin.patch(f"/api/servers/test1/entity-types/{code}", {"keep_in_memory": False})
            self.assertEqual(response.status, 400, response.text)
            self.assertTrue(self.type_of(code).keep_in_memory)

    async def test_an_entity_type_held_by_an_info_cannot_be_deleted(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        info = await admin.post("/api/servers/test1/entity-types/player/infos", {
            "info_key": "nemesis", "display_name": "Nemesis", "value_config": {"section": "general", "type": "entity_boss", "initial": ""},
        })
        self.assertEqual(info.status, 201, info.text)
        response = await admin.delete("/api/servers/test1/entity-types/boss")
        self.assertEqual(response.status, 409, response.text)
        self.assertIn("player.nemesis", response.json()["detail"])

    async def test_an_entity_type_ranked_by_an_award_cannot_be_deleted(self):
        await self.add_type("boss")
        self.server.period_manager._award_rows.append(
            {"period_kind": "day", "award_key": "top_boss", "entity_type_code": "boss", "is_active": True})
        admin = await self.as_admin()
        response = await admin.delete("/api/servers/test1/entity-types/boss")
        self.assertEqual(response.status, 409, response.text)    # the RESTRICT would have been a 500
        self.assertIn("day.top_boss", response.json()["detail"])

    async def test_a_builtin_entity_type_cannot_be_deleted(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.delete("/api/servers/test1/entity-types/player")).status, 409)

    async def test_an_entity_type_with_entities_cannot_be_deleted(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/boss/entities", {"target_name": "nemesis"})
        self.assertEqual(created.status, 201, created.text)
        response = await admin.delete("/api/servers/test1/entity-types/boss")
        self.assertEqual(response.status, 409, response.text)
        self.assertIn("entity", response.json()["detail"])
        self.assertIsNotNone(self.type_of("boss"))

    async def test_an_empty_entity_type_is_deleted_with_its_definitions(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/boss/stats", {
            "stat_key": "defeats", "display_name": "Defeats", "value_config": {"section": "general", "type": "int", "initial": 0},
        })
        self.assertEqual(created.status, 201, created.text)
        stat_id = created.json()["id"]

        response = await admin.delete("/api/servers/test1/entity-types/boss")
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(self.type_of("boss"))
        self.assertNotIn((self.server.id, "boss"), self.repo.entity_types)
        self.assertFalse([row for row in self.repo.stat_defs.values() if row["id"] == stat_id])

    async def test_an_entity_type_used_by_an_event_cannot_be_deleted(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        event = await admin.post("/api/servers/test1/event-types", {
            "event_name": "boss_killed", "event_displayname": "Boss killed",
            "roles": {"boss": "boss", "attacker": "player"},
        })
        self.assertEqual(event.status, 201, event.text)
        response = await admin.delete("/api/servers/test1/entity-types/boss")
        self.assertEqual(response.status, 409, response.text)
        self.assertIn("boss_killed", response.json()["detail"])

    # ---- stats and their rules -----------------------------------------------------------------
    async def test_a_stat_added_with_a_rule_fires_on_the_next_event(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "panel_headshots",
            "display_name": "Headshots (added from the panel)",
            "is_leaderboard": True,
            "value_config": {"section": "general",
                "type": "int",
                "initial": 0,
                "events": {"player_death": {"role": "attacker",
                                            "increment": [{"if": "event.headshot", "then": 1}]}},
            },
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["stat_key"], "panel_headshots")

        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B, headshot=True))
        self.assertEqual(self.stat("player", A, "panel_headshots"), 1)

    async def test_an_invalid_rule_is_a_400_and_changes_nothing(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "broken", "display_name": "Broken",
            "value_config": {"section": "general", "type": "int", "initial": 0,
                             "events": {"player_death": {"increment": [{"elif": "1 > 0", "then": 1}]}}},
        })
        self.assertEqual(response.status, 400, response.text)
        self.assertNotIn("broken", self.type_of("player").stats)

    async def test_replacing_a_stat_removes_the_event_it_no_longer_lists(self):
        admin = await self.as_admin()
        await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "panel_headshots", "display_name": "Headshots",
            "value_config": {"section": "general", "type": "int", "initial": 0,
                             "events": {"player_death": {"role": "attacker", "increment": 1}}},
        })
        response = await admin.put("/api/servers/test1/entity-types/player/stats/panel_headshots", {
            "stat_key": "panel_headshots", "display_name": "Head shots",
            "value_config": {"type": "int", "initial": 0},
        })
        self.assertEqual(response.status, 200, response.text)
        definition = self.type_of("player").stats["panel_headshots"]
        self.assertEqual(definition.display_name, "Head shots")
        self.assertEqual(definition.value_resolver.event_rules, {})
        # the event index was rebuilt: nothing reacts to player_death for this stat any more
        reacting = [d.stat_key for d, _rule in self.server.entity_manager.stat_manager.rules_for_event("player_death")]
        self.assertNotIn("panel_headshots", reacting)

    async def test_a_stat_cannot_be_renamed(self):
        admin = await self.as_admin()
        response = await admin.put("/api/servers/test1/entity-types/player/stats/kills", {
            "stat_key": "frags", "display_name": "Frags", "value_config": {"type": "int", "initial": 0},
        })
        self.assertEqual(response.status, 400, response.text)

    async def test_deleting_a_stat_removes_its_values_everywhere(self):
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B))
        await self.server.flush()
        definition = self.type_of("player").stats["kills"]
        self.assertTrue([key for key in self.repo.stat_values if key[1] == definition.id])

        admin = await self.as_admin()
        # a derived stat reading it goes first (css_default's KPD): deleting kills under it is refused
        refused = await admin.delete("/api/servers/test1/entity-types/player/stats/kills")
        self.assertEqual(refused.status, 409, refused.text)
        self.assertEqual((await admin.delete("/api/servers/test1/entity-types/player/stats/kpd")).status, 200)
        response = await admin.delete("/api/servers/test1/entity-types/player/stats/kills")
        self.assertEqual(response.status, 200, response.text)
        self.assertNotIn("kills", self.type_of("player").stats)
        self.assertFalse([key for key in self.repo.stat_values if key[1] == definition.id])
        # the cached player object no longer carries it either: the next flush must not write it back
        player = self.type_of("player").get_entity_by_targetname(A)
        self.assertNotIn("kills", player.stats)

    async def test_the_main_player_stat_cannot_be_deleted_while_it_is_the_main_one(self):
        self.server.main_player_stat = "kills"
        admin = await self.as_admin()
        response = await admin.delete("/api/servers/test1/entity-types/player/stats/kills")
        self.assertEqual(response.status, 409, response.text)
        self.assertIn("kills", self.type_of("player").stats)

    # ---- is this type a log? -------------------------------------------------------------------
    async def test_a_type_is_only_a_log_once_something_says_so(self):
        """
        `is_log` is what makes the website draw a type as a feed of records instead of a listing of named
        things, and a type drawn wrongly as one loses its names, its links and its editing. A type with plain
        infos and no stat - a team, a country - is NOT a log, which is the bug this answers; a record *about*
        another entity is; and a pack's own `is_log` beats both readings.
        """
        admin = await self.as_admin()
        await self.add_type("squad")
        plain = await admin.post("/api/servers/test1/entity-types/squad/infos", {
            "info_key": "color", "display_name": "Colour", "value_config": {"section": "general", "type": "string", "initial": "#fff"},
        })
        self.assertEqual(plain.status, 201, plain.text)
        payload = (await admin.get("/api/servers/test1/entity-types/squad")).json()
        self.assertEqual(payload["stats"], [])
        self.assertFalse(payload["is_log"], payload)              # a thing of its own, not a record about one

        pointer = await admin.post("/api/servers/test1/entity-types/squad/infos", {
            "info_key": "leader", "display_name": "Leader", "value_config": {"section": "general", "type": "entity_player", "initial": ""},
        })
        self.assertEqual(pointer.status, 201, pointer.text)
        payload = (await admin.get("/api/servers/test1/entity-types/squad")).json()
        self.assertTrue(payload["is_log"], payload)               # no stats, and the row is about a player

        said = await admin.patch("/api/servers/test1/entity-types/squad", {"data": {"is_log": False}})
        self.assertEqual(said.status, 200, said.text)
        payload = (await admin.get("/api/servers/test1/entity-types/squad")).json()
        self.assertFalse(payload["is_log"], payload)              # what the pack says wins

    # ---- infos ---------------------------------------------------------------------------------
    async def test_an_info_is_created_and_deleted(self):
        await self.add_type("boss")
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/entity-types/boss/infos", {
            "info_key": "tier", "display_name": "Tier", "value_config": {"section": "general", "type": "string", "initial": "normal"},
        })
        self.assertEqual(created.status, 201, created.text)
        self.assertEqual(self.type_of("boss").infos["tier"].default_value, "normal")

        deleted = await admin.delete("/api/servers/test1/entity-types/boss/infos/tier")
        self.assertEqual(deleted.status, 200, deleted.text)
        self.assertNotIn("tier", self.type_of("boss").infos)

    # ---- entities ------------------------------------------------------------------------------
    async def test_an_entity_is_created_with_its_image_and_starting_values(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/weapon/entities", {
            "target_name": "awp", "display_name": "AWP", "image": "/img/weapons/awp.png",
            "stats": {"kills": 3},
        })
        self.assertEqual(response.status, 201, response.text)
        payload = response.json()
        self.assertEqual(payload["image"], "/img/weapons/awp.png")
        self.assertEqual(payload["name"], "AWP")
        entity = self.type_of("weapon").get_entity_by_targetname("awp")
        self.assertIsNotNone(entity)
        self.assertEqual(entity.get_stat_value("kills"), 3)

    async def test_a_duplicate_entity_is_a_409(self):
        admin = await self.as_admin()
        body = {"target_name": "awp"}
        self.assertEqual((await admin.post("/api/servers/test1/entity-types/weapon/entities", body)).status, 201)
        self.assertEqual((await admin.post("/api/servers/test1/entity-types/weapon/entities", body)).status, 409)

    async def test_a_player_cannot_be_created_by_hand(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/player/entities",
                                    {"target_name": "STEAM_1:0:999"})
        self.assertEqual(response.status, 400, response.text)

    async def test_an_entity_image_is_patched_without_touching_its_stats(self):
        admin = await self.as_admin()
        await admin.post("/api/servers/test1/entity-types/weapon/entities",
                         {"target_name": "awp", "stats": {"kills": 2}})
        response = await admin.patch("/api/servers/test1/entities/weapon/awp",
                                     {"image": "/img/weapons/awp.png", "display_name": "AWP"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image"], "/img/weapons/awp.png")
        entity = self.type_of("weapon").get_entity_by_targetname("awp")
        self.assertEqual(entity.data["image"], "/img/weapons/awp.png")
        self.assertEqual(entity.get_stat_value("kills"), 2)

        cleared = await admin.patch("/api/servers/test1/entities/weapon/awp", {"image": ""})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertNotIn("image", self.type_of("weapon").get_entity_by_targetname("awp").data)

    async def test_an_entity_type_image_is_the_fallback_of_its_entities(self):
        await self.add_type("boss", auto_create=True, image="/img/boss.png")
        admin = await self.as_admin()
        await admin.post("/api/servers/test1/entity-types/boss/entities", {"target_name": "nemesis"})
        response = await admin.get("/api/servers/test1/entities/boss/nemesis")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image"], "/img/boss.png")

    async def test_a_type_image_that_names_the_entity_is_one_picture_per_entity(self):
        await self.add_type("boss", auto_create=True, image="/api/images/bosses/{target_name_lower}.png")
        admin = await self.as_admin()
        await admin.post("/api/servers/test1/entity-types/boss/entities", {"target_name": "Nemesis"})
        await admin.post("/api/servers/test1/entity-types/boss/entities",
                         {"target_name": "Mako", "image": "https://cdn.example/{target_name}.png"})

        one = (await admin.get("/api/servers/test1/entities/boss/Nemesis")).json()
        self.assertEqual(one["image"], "/api/images/bosses/nemesis.png")
        own = (await admin.get("/api/servers/test1/entities/boss/Mako")).json()
        self.assertEqual(own["image"], "https://cdn.example/Mako.png")      # its own image may name it too

        listing = (await admin.get("/api/servers/test1/entity-types/boss/entities")).json()
        images = {row["target_name"]: row["image"] for row in listing["items"]}
        self.assertEqual(images["Nemesis"], "/api/images/bosses/nemesis.png")

        # the type itself has no single picture, and its editor gets what is stored
        detail = (await admin.get("/api/servers/test1/entity-types/boss")).json()
        self.assertIsNone(detail["image"])
        self.assertEqual(detail["image_setting"], "/api/images/bosses/{target_name_lower}.png")

    async def test_a_country_draws_its_flag(self):
        country_type = self.type_of("country")
        self.assertEqual(country_type.data.get("image"), COUNTRY_DEFAULT_IMAGE)
        await self.server.entity_manager.get_or_create_entity("country", "FR")
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/entities/country/FR")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image"], "/api/images/flags/h32/fr.png")

    async def test_the_types_the_daemon_creates_itself_carry_their_icon(self):
        """
        `player`, `server` and `country` are the daemon's, not a pack's, and it used to create them with no
        picture - so "Players" was a blank square in the sidebar, the types listing and its own page on every
        server a pack had not been applied over (#193).
        """
        for code in ("player", "server", "country"):
            with self.subTest(type=code):
                self.assertEqual(self.type_of(code).data.get("type_image"), BUILTIN_TYPE_IMAGES[code])
        admin = await self.as_admin()
        payload = (await admin.get("/api/servers/test1/entity-types/player")).json()
        self.assertEqual(payload["type_image"], BUILTIN_TYPE_IMAGES["player"])
        # the type's own icon, not a default picture for every player: those are two settings
        self.assertIsNone(payload["image"])

    async def test_an_icon_somebody_chose_is_not_replaced_on_the_next_start(self):
        manager = self.server.entity_manager
        player_type = self.type_of("player")
        player_type.data = {**player_type.data, "type_image": "/api/images/uploads/our-logo.png"}
        manager._ensure_builtin_types()
        self.assertEqual(self.type_of("player").data.get("type_image"), "/api/images/uploads/our-logo.png")

    async def test_a_type_says_how_its_pictures_sit_in_their_box(self):
        """
        `data.image_fit` (#196). A map's picture is a 16:9 screenshot and the panel draws an entity's picture
        in a square box, so the whole shot letterboxed into it is a thin band with empty space around it. A
        weapon's 2.67:1 silhouette wants the opposite, which is why this is a setting and not a rule about
        wide pictures.
        """
        admin = await self.as_admin()
        # the pack declares it for the map type; a weapon is a drawing and keeps the letterboxed default
        self.assertEqual(self.type_of("map").image_fit, "cover")
        self.assertEqual(self.type_of("weapon").image_fit, "contain")

        response = await admin.patch("/api/servers/test1/entity-types/map", {"image_fit": "contain"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image_fit"], "contain")
        self.assertEqual(self.type_of("map").image_fit, "contain")

        response = await admin.patch("/api/servers/test1/entity-types/map", {"image_fit": "cover"})
        self.assertEqual(response.json()["image_fit"], "cover")

        # it travels with the picture, so a page that draws one never has to guess
        entity = await self.server.entity_manager.get_or_create_entity("map", "ze_bathroom")
        self.assertIsNotNone(entity)
        detail = (await admin.get("/api/servers/test1/entities/map/ze_bathroom")).json()
        self.assertEqual(detail["image_fit"], "cover")
        listing = (await admin.get("/api/servers/test1/entity-types/map/entities")).json()
        self.assertEqual(listing["items"][0]["image_fit"], "cover")

    async def test_a_picture_fit_survives_an_edit_that_does_not_mention_it(self):
        admin = await self.as_admin()
        await admin.patch("/api/servers/test1/entity-types/map", {"image_fit": "cover"})
        await admin.patch("/api/servers/test1/entity-types/map", {"display_name": "The maps"})
        self.assertEqual(self.type_of("map").image_fit, "cover")
        # ...and back to the default clears the key rather than storing "contain"
        await admin.patch("/api/servers/test1/entity-types/map", {"image_fit": "contain"})
        self.assertNotIn("image_fit", self.type_of("map").data)

    async def test_a_picture_fit_that_means_nothing_is_refused(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/map", {"image_fit": "stretch"})
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("image_fit", response.text)

    async def test_a_pack_registering_a_type_without_an_image_keeps_the_stored_one(self):
        await self.add_type("boss", auto_create=True, image="/img/boss.png")
        manager = self.server.entity_manager
        await manager.manage_entity_type_registry(
            {"code": "boss", "display_name": "Bosses", "data": {"auto_create": True}})
        self.assertEqual(self.type_of("boss").data.get("image"), "/img/boss.png")
        await manager.manage_entity_type_registry(
            {"code": "boss", "display_name": "Bosses", "data": {"auto_create": True, "image": "/img/other.png"}})
        self.assertEqual(self.type_of("boss").data.get("image"), "/img/other.png")    # a pack that names one wins

        # clearing it in the panel is not undone by the same rule: that path is not a pack's
        admin = await self.as_admin()
        cleared = await admin.patch("/api/servers/test1/entity-types/boss", {"image": ""})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertNotIn("image", self.type_of("boss").data)

    async def test_the_images_folder_is_served(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "flags"))
            with open(os.path.join(folder, "flags", "fr.png"), "wb") as file:   # noqa: ASYNC230 (a test fixture)
                file.write(b"\x89PNG fake")
            settings = self.handler.config.get("WebAPI")
            with mock.patch.dict(settings, {"ImagesPath": folder}):
                app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
            client = WebClient(app)
            response = await client.get("/api/images/flags/fr.png")
            # the body itself is not read: WebClient answers a disconnect as soon as the request is sent, and a
            # file response stops streaming on one. The headers say which file it was.
            self.assertEqual(response.status, 200)
            self.assertEqual(response.header("content-type"), "image/png")
            self.assertEqual(response.header("content-length"), "9")
            # opened directly, a picture is a document on the panel's origin: an SVG in it must not run script
            self.assertEqual(response.header("content-security-policy"),
                             "default-src 'none'; style-src 'unsafe-inline'; sandbox")
            self.assertEqual(response.header("x-content-type-options"), "nosniff")
            self.assertEqual((await client.get("/api/images/flags/xx.png")).status, 404)
            self.assertEqual((await client.get("/api/images/../flags/fr.png")).status, 404)

        with mock.patch.dict(settings, {"ImagesPath": ""}):
            app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        self.assertEqual((await WebClient(app).get("/api/images/flags/fr.png")).status, 404)

    # ---- event types ---------------------------------------------------------------------------
    async def test_an_event_type_is_created_and_can_be_pushed(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/event-types", {
            "event_name": "bomb_planted", "event_displayname": "Bomb planted",
            "roles": {"planter": "player"},
            "event_data": {"site": {"type": "string", "default": "A"}},
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["definition"]["roles"], {"planter": "player"})
        event = self.server.event_manager.get_event_by_name("bomb_planted")
        self.assertIsNotNone(event)
        self.assertEqual(event.validate_payload({"planter": A})["site"], "A")

    async def test_an_event_role_of_an_unknown_type_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/event-types", {
            "event_name": "boss_killed", "event_displayname": "Boss killed", "roles": {"boss": "boss"},
        })
        self.assertEqual(response.status, 400, response.text)
        self.assertIsNone(self.server.event_manager.get_event_by_name("boss_killed"))

    async def test_a_builtin_event_cannot_be_created_or_deleted(self):
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/event-types", {
            "event_name": "player_connect", "event_displayname": "Mine now",
        })
        self.assertEqual(created.status, 409, created.text)       # it already exists
        deleted = await admin.delete("/api/servers/test1/event-types/player_connect")
        self.assertEqual(deleted.status, 409, deleted.text)
        self.assertIn("built-in", deleted.json()["detail"])

    async def test_a_put_on_a_builtin_event_saves_its_listeners_only(self):
        """The panel's listeners dialog sends the whole definition back; only `listeners` may change on a built-in."""
        admin = await self.as_admin()
        event = self.server.event_manager.get_event_by_name("player_state")
        listeners = [{"enabled": "event.state == 'afk'", "notification": {"player": "You are AFK"}}]
        body = {"event_name": "player_state", **event.persisted_fields(), "event_displayname": "Renamed",
                "listeners": listeners}
        response = await admin.put("/api/servers/test1/event-types/player_state", body)
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["definition"]["listeners"], listeners)
        self.assertEqual(event.listeners, listeners)
        self.assertNotEqual(event.event_displayname, "Renamed")      # the daemon's part is untouched
        bad = await admin.put("/api/servers/test1/event-types/player_state",
                              {**body, "listeners": [{"notification": {"victim": "x"}}]})
        self.assertEqual(bad.status, 400, bad.text)

    async def test_an_event_with_logged_events_cannot_be_deleted(self):
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B))
        await self.server.flush()
        admin = await self.as_admin()
        response = await admin.delete("/api/servers/test1/event-types/player_death")
        self.assertEqual(response.status, 409, response.text)

    async def test_an_event_fired_since_the_last_flush_cannot_be_deleted(self):
        admin = await self.as_admin()
        created = await admin.post("/api/servers/test1/event-types",
                                   {"event_name": "bomb_planted", "event_displayname": "Bomb planted",
                                    "roles": {"planter": "player"}})
        self.assertEqual(created.status, 201, created.text)
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.push_events({"name": "bomb_planted", "data": {"planter": A}})
        self.assertTrue(self.server.event_buffer)                 # not written yet
        response = await admin.delete("/api/servers/test1/event-types/bomb_planted")
        self.assertEqual(response.status, 409, response.text)
        self.assertIsNotNone(self.server.event_manager.get_event_by_name("bomb_planted"))

    async def test_an_unused_event_is_deleted_and_reports_the_rules_left_behind(self):
        admin = await self.as_admin()
        await admin.post("/api/servers/test1/event-types",
                         {"event_name": "bomb_planted", "event_displayname": "Bomb planted",
                          "roles": {"planter": "player"}})
        await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "plants", "display_name": "Plants",
            "value_config": {"section": "general", "type": "int", "initial": 0,
                             "events": {"bomb_planted": {"role": "planter", "increment": 1}}},
        })
        response = await admin.delete("/api/servers/test1/event-types/bomb_planted")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["orphaned_rules"], ["player.plants"])
        self.assertIsNone(self.server.event_manager.get_event_by_name("bomb_planted"))

    # ---- the editor's helpers ------------------------------------------------------------------
    async def test_the_rule_reference_describes_this_server(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/rule-reference")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["operations"], ["increment", "decrement", "absolute"])
        self.assertIn("min", payload["functions"])
        self.assertIn("green", payload["color_tags"])
        death_event = next(event for event in payload["events"] if event["event_name"] == "player_death")
        self.assertEqual(death_event["roles"].get("attacker"), "player")
        self.assertIn("attacker", death_event["player_roles"])
        player_type = next(t for t in payload["entity_types"] if t["code"] == "player")
        self.assertIn("kills", [stat["stat_key"] for stat in player_type["stats"]])

    async def test_rule_check_validates_without_saving(self):
        admin = await self.as_admin()
        good = await admin.post("/api/servers/test1/rule-check", {"value_config": {
            "type": "int", "initial": 0,
            "events": {"player_death": {"role": "attacker", "increment": 1}},
        }})
        self.assertEqual(good.status, 200, good.text)
        self.assertTrue(good.json()["valid"])
        self.assertEqual(good.json()["events"], ["player_death"])
        self.assertEqual(good.json()["unknown_events"], [])

        bad = await admin.post("/api/servers/test1/rule-check",
                               {"value_config": {"type": "int", "initial": 0,
                                                 "events": {"player_death": {"increment": "1 +"}}}})
        self.assertEqual(bad.status, 200, bad.text)
        self.assertFalse(bad.json()["valid"])
        self.assertTrue(bad.json()["error"])
        self.assertNotIn("preview", self.type_of("player").stats)

    async def test_rule_check_reports_an_event_this_server_does_not_have(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/rule-check", {"value_config": {
            "type": "int", "initial": 0, "events": {"ze_round_end": {"increment": 1}},
        }})
        self.assertTrue(response.json()["valid"])
        self.assertEqual(response.json()["unknown_events"], ["ze_round_end"])

    async def test_the_schema_export_round_trips_a_stat(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/schema")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        player = next(t for t in payload["entity_types"] if t["code"] == "player")
        kills = next(stat for stat in player["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["value_config"], self.type_of("player").stats["kills"].value_config)
        self.assertIn("player_death", [event["event_name"] for event in payload["event_types"]])

    # ---- permissions ---------------------------------------------------------------------------
    async def test_the_schema_editor_needs_definitions_manage(self):
        client = await self.as_role("Moderator", "mod", "mod-password")
        body = {"code": "boss", "display_name": "Bosses"}
        self.assertEqual((await client.post("/api/servers/test1/entity-types", body)).status, 403)
        self.assertEqual((await client.post("/api/servers/test1/entity-types/weapon/entities",
                                            {"target_name": "awp"})).status, 403)
        self.assertEqual((await client.get("/api/servers/test1/rule-reference")).status, 200)

    async def test_a_manager_can_edit_the_schema(self):
        client = await self.as_role("Manager", "manager", "manager-password")
        response = await client.post("/api/servers/test1/entity-types", {"code": "boss", "display_name": "Bosses"})
        self.assertEqual(response.status, 201, response.text)

    # ---- server config -------------------------------------------------------------------------
    async def test_a_new_config_key_can_be_added(self):
        admin = await self.as_admin()
        response = await admin.put("/api/servers/test1/config",
                                   {"values": {"css_zescape.boss_points": 25}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.config.get("css_zescape.boss_points"), 25)
        # and a rule can read it at once (config.* is read on every event)
        self.assertEqual(self.server.config.to_context()["css_zescape"]["boss_points"], 25)

    # ---- games and servers ---------------------------------------------------------------------
    async def test_a_game_and_a_server_keep_their_images(self):
        admin = await self.as_admin()
        game = await admin.post("/api/games", {"name": "Team Fortress 2", "short_name": "tf2",
                                               "image": "/img/tf2.jpg", "thumbnail": "/img/tf2-logo.png"})
        self.assertEqual(game.status, 201, game.text)
        self.assertEqual(game.json()["thumbnail"], "/img/tf2-logo.png")

        updated = await admin.patch("/api/servers/test1/settings", {"image": "/img/test1.jpg"})
        self.assertEqual(updated.status, 200, updated.text)
        self.assertEqual(updated.json()["image"], "/img/test1.jpg")
        self.assertEqual(self.server.image, "/img/test1.jpg")

        cleared = await admin.patch("/api/servers/test1/settings", {"image": None})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertIsNone(self.server.image)

    async def test_a_patch_cannot_null_a_required_column(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/settings", {"name": None})
        self.assertEqual(response.status, 400, response.text)


class AdvancedSearchTests(WebBase):
    """
    The filters the panel's advanced search sends. Every one of them is a WHERE clause, not a filter applied to a
    page after it was read: narrowing a search has to change `total` too, or the pager lies.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        for seq in range(1, 6):
            await self.game_client.push_events(death(seq, A, B))
        await self.server.flush()

    async def test_entities_can_be_narrowed_to_a_value_range(self):
        admin = await self.as_admin()
        path = "/api/servers/test1/entity-types/weapon/entities"
        all_weapons = await admin.get(path, stat="kills")
        self.assertEqual(all_weapons.status, 200, all_weapons.text)
        self.assertEqual(all_weapons.json()["total"], 1)

        matching = await admin.get(path, stat="kills", min_value=5)
        self.assertEqual(matching.json()["total"], 1)
        self.assertEqual(matching.json()["items"][0]["target_name"], "ak47")

        # the count follows the filter: an empty page with total 1 would make the pager offer a page 2
        missing = await admin.get(path, stat="kills", min_value=500)
        self.assertEqual(missing.json()["total"], 0)
        self.assertEqual(missing.json()["items"], [])

    async def test_a_value_range_without_a_stat_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/entity-types/weapon/entities", min_value=1)
        self.assertEqual(response.status, 400, response.text)

    async def test_players_can_be_narrowed_to_who_is_online(self):
        admin = await self.as_admin()
        online = await admin.get("/api/servers/test1/players", online=True)
        self.assertEqual(online.status, 200, online.text)
        self.assertEqual({row["target_name"] for row in online.json()["items"]}, {A, B})

        offline = await admin.get("/api/servers/test1/players", online=False)
        self.assertEqual(offline.json()["total"], 0)

    async def test_players_can_be_narrowed_by_session_count(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.get("/api/servers/test1/players", min_sessions=1)).json()["total"], 2)
        self.assertEqual((await admin.get("/api/servers/test1/players", min_sessions=9)).json()["total"], 0)

    async def test_events_can_be_narrowed_to_a_time_range(self):
        admin = await self.as_admin()
        everything = await admin.get("/api/servers/test1/events")
        self.assertEqual(everything.status, 200, everything.text)
        self.assertTrue(everything.json()["total"])

        future = await admin.get("/api/servers/test1/events", since="2099-01-01T00:00:00Z")
        self.assertEqual(future.json()["total"], 0)
        past = await admin.get("/api/servers/test1/events", until="2000-01-01T00:00:00Z")
        self.assertEqual(past.json()["total"], 0)
        within = await admin.get("/api/servers/test1/events", since="2000-01-01T00:00:00Z")
        self.assertEqual(within.json()["total"], everything.json()["total"])

    async def test_the_audit_log_can_be_narrowed_by_target_and_time(self):
        admin = await self.as_admin()
        await admin.patch(f"/api/servers/test1/entities/player/{A}", {"stats": {"kills": 7}})

        by_target = await admin.get("/api/audit", target="server:test1")
        self.assertEqual(by_target.status, 200, by_target.text)
        self.assertTrue(by_target.json()["items"])
        self.assertTrue(all("server:test1" in entry["target"] for entry in by_target.json()["items"]))

        self.assertEqual((await admin.get("/api/audit", since="2099-01-01T00:00:00Z")).json()["total"], 0)
        self.assertEqual((await admin.get("/api/audit", action="entity.")).json()["items"][0]["action"],
                         "entity.edit")

    async def test_periods_can_be_narrowed_by_state(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/periods", state="closed")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["open"], [])        # "only the closed ones" means the open list too


class ListingStatsTests(WebBase):
    """
    What a listing row carries besides its name: the type's main stats, and which way each one is going.

    The trend is summed from the period counters, so it only exists once a period has recorded a change - which
    is exactly the distinction the panel draws between "no arrow" and "an arrow saying zero".

    A player's window is their last session, not a number of days, so `trend_days` does not apply to them and
    comes back null; `trend` says which window was used. Only one period kind is ever counted, because the kinds
    overlap and summing them all multiplied every figure by however many a pack defined.
    """

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()            # the types were added after start(), like a pack's are
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()

    async def test_players_carry_their_main_stats(self):
        payload = (await self.web.get("/api/servers/test1/players")).json()
        self.assertTrue(payload["stats"], "the listing says which columns it filled")
        alice = next(row for row in payload["items"] if row["target_name"] == A)
        by_key = {stat["stat_key"]: stat for stat in alice["stats"]}
        self.assertIn("kills", by_key)
        self.assertEqual(by_key["kills"]["value"], 2)

    async def test_players_can_be_ranked_by_their_stat(self):
        payload = (await self.web.get("/api/servers/test1/players", sort="stat", stat="kills")).json()
        self.assertEqual(payload["ranked_by"], "kills")
        self.assertEqual(payload["items"][0]["target_name"], A)          # Alice has the kills

    async def test_ranking_by_an_unknown_stat_is_a_400(self):
        response = await self.web.get("/api/servers/test1/players", sort="stat", stat="nonsense")
        self.assertEqual(response.status, 400, response.text)

    async def test_without_a_period_there_is_no_trend(self):
        payload = (await self.web.get("/api/servers/test1/players")).json()
        alice = next(row for row in payload["items"] if row["target_name"] == A)
        kills = next(stat for stat in alice["stats"] if stat["stat_key"] == "kills")
        # no period recorded a change: that is "no arrow", not an arrow saying zero
        self.assertIsNone(kills["trend"])

    async def test_a_closed_period_becomes_the_trend(self):
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(3, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

        payload = (await self.web.get("/api/servers/test1/players", trend_days=30)).json()
        alice = next(row for row in payload["items"] if row["target_name"] == A)
        kills = next(stat for stat in alice["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["trend"], 1.0)                            # one kill during that map
        # a player is measured over their last session: the day window does not apply and says so
        self.assertEqual(payload["trend"]["basis"], "session")
        self.assertEqual(payload["trend"]["period_kind"], "map")
        self.assertIsNone(payload["trend_days"])

    async def test_a_non_player_type_keeps_the_day_window(self):
        admin = await self.as_admin()
        payload = (await admin.get("/api/servers/test1/entity-types/weapon/entities", trend_days=30)).json()
        # a weapon has no sessions: for it "the last 30 days" is the only window there is
        self.assertEqual(payload["trend"]["basis"], "days")
        self.assertEqual(payload["trend_days"], 30)

    async def test_overlapping_period_kinds_are_not_counted_twice(self):
        """
        The bug the panel's arrows were showing: a day period and a map period both record the same kill, so
        summing every kind said "+2" about one kill. Only the finest kind is counted now.
        """
        self.repo.period_types.append(period_type("day", None, None, None, interval_days=1, level=30))
        for entry in self.repo.period_types:
            if entry["kind"] == "map":
                entry["level"] = 10
        self.server.period_manager.load()

        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_b"}})
        await self.game_client.push_events(death(4, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_b"}})
        await self.server.flush()

        payload = (await self.web.get("/api/servers/test1/players")).json()
        alice = next(row for row in payload["items"] if row["target_name"] == A)
        kills = next(stat for stat in alice["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(payload["trend"]["period_kind"], "map")         # the finest nested kind
        self.assertEqual(kills["trend"], 1.0)                            # one kill, counted once

    async def test_entities_and_the_leaderboard_carry_the_same_columns(self):
        admin = await self.as_admin()
        entities = (await admin.get("/api/servers/test1/entity-types/player/entities")).json()
        self.assertTrue(entities["stats"])
        self.assertTrue(all("stats" in row for row in entities["items"]))

        board = (await admin.get("/api/servers/test1/entity-types/player/leaderboard", stat="kills")).json()
        # the ranked stat is the row's own value and trend, never repeated as a column
        self.assertNotIn("kills", {column["stat_key"] for column in board["stats"]})
        self.assertIn("trend", board["items"][0])


class ChartsTests(WebBase):
    """
    The series the website draws. Each one is derived from rows the daemon already writes, so the test plays a
    map and then asks the chart what it sees.
    """

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()            # the types were added after start(), like a pack's are
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)

    async def play_a_map(self, name="ze_a"):
        await self.game_client.push_events({"name": "map_start", "data": {"map": name}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": name}})
        await self.server.flush()

    async def test_players_per_period_counts_who_played(self):
        await self.play_a_map()
        payload = (await self.web.get("/api/servers/test1/charts/players")).json()
        self.assertEqual(payload["kind"], "map")
        self.assertIn("map", {entry["kind"] for entry in payload["kinds"]})
        self.assertEqual(len(payload["points"]), 1)
        self.assertGreaterEqual(payload["points"][0]["players"], 1)

    async def test_players_per_period_by_who_was_on_at_its_start_or_its_end(self):
        """#774: `mode=start` counts the players on the server when the map began, `mode=end` the ones there at its end."""
        await self.play_a_map()
        period = next(row for row in self.repo.periods.values() if row["kind"] == "map")
        begin = utcnow().replace(microsecond=0) - timedelta(hours=2)
        period.update(started_at=begin, ended_at=begin + timedelta(minutes=30))
        mine = [row for row in self.repo.sessions.values() if row["server_id"] == self.server.id]
        alice, bob = (self.server.entity_manager.player_entity_type.get_entity_by_targetname(one).id for one in (A, B))
        for row in mine:
            # Alice was there from before the map until now; Bob left ten minutes into it
            row.update(connected_at=begin - timedelta(hours=1))
            if row["player_id"] == bob:
                row.update(disconnected_at=begin + timedelta(minutes=10))
        self.assertEqual({row["player_id"] for row in mine}, {alice, bob})
        counts = {}
        for mode in ("all", "start", "end"):
            payload = (await self.web.get("/api/servers/test1/charts/players", mode=mode)).json()
            self.assertEqual(payload["mode"], mode)
            counts[mode] = payload["points"][0]["players"]
        self.assertEqual(counts, {"all": 2, "start": 2, "end": 1})
        self.assertEqual((await self.web.get("/api/servers/test1/charts/players")).json()["mode"], "all")
        response = await self.web.get("/api/servers/test1/charts/players", mode="peak")
        self.assertEqual(response.status, 422, response.text)

    async def test_an_unknown_period_kind_is_a_404(self):
        response = await self.web.get("/api/servers/test1/charts/players", kind="fortnight")
        self.assertEqual(response.status, 404, response.text)

    async def test_new_players_fills_every_hour_of_the_window(self):
        payload = (await self.web.get("/api/servers/test1/charts/new-players", hours=6)).json()
        self.assertEqual(len(payload["points"]), 6)                      # the empty hours are zeroes, not gaps
        self.assertEqual(payload["total"], sum(point["players"] for point in payload["points"]))
        self.assertEqual(payload["hours"], 6)

    async def test_the_players_who_just_joined_are_in_the_current_hour(self):
        """#260: Alice and Bob joined in setUp, so the last bar is 2 and the total agrees with the tile."""
        payload = (await self.web.get("/api/servers/test1/charts/new-players")).json()
        self.assertEqual(payload["points"][-1]["players"], 2, payload["points"][-3:])
        self.assertEqual(payload["total"], 2)
        overview = (await self.web.get("/api/overview")).json()
        self.assertEqual(overview["totals"]["new_players_24h"], payload["total"])

    def test_an_hour_is_found_whatever_type_the_driver_answers(self):
        """#260: a DATE_FORMAT string came back as bytes from MySQL and matched no hour: every bar read 0."""
        from datetime import datetime

        from pulsestats.api.web.routes.charts import hour_key, hourly_points
        now = datetime(2026, 11, 28, 10, 53)
        for value in (datetime(2026, 11, 28, 9, 0), "2026-11-28T09:00:00", "2026-11-28 09:00:00",
                      b"2026-11-28T09:00:00", bytearray(b"2026-11-28 09:00:00")):
            self.assertEqual(hour_key(value), "2026-11-28T09:00:00", value)
            points = hourly_points([{"hour": value, "players": 3}], 3, now=now)
            self.assertEqual([point["players"] for point in points], [0, 3, 0], value)
        self.assertIsNone(hour_key(None))
        self.assertIsNone(hour_key("junk"))

    async def test_a_players_history_is_what_the_periods_recorded(self):
        await self.play_a_map()
        payload = (await self.web.get(f"/api/servers/test1/charts/entities/player/{A}")).json()
        self.assertEqual(payload["kind"], "map")
        series = {entry["stat_key"]: entry for entry in payload["series"]}
        self.assertIn("kills", series)
        self.assertEqual(series["kills"]["points"][-1]["gained"], 1.0)

    async def test_a_history_of_somebody_who_is_not_there_is_a_404(self):
        response = await self.web.get("/api/servers/test1/charts/entities/player/STEAM_0:0:999")
        self.assertEqual(response.status, 404, response.text)

    async def test_the_overview_counts_new_players_without_the_charts(self):
        """
        The dashboard's "new players today" tile comes from /api/overview, not from the chart.

        It used to be the sum of the new-players series, which the panel only fetches when the site enables
        charts and the viewer may see them - so with charts off the tile read 0 however many people had joined.
        """
        await self.play_a_map()
        payload = (await self.web.get("/api/overview")).json()
        self.assertEqual(payload["totals"]["new_players_24h"], 2)        # Alice and Bob, both first seen now

    async def test_the_overview_answers_for_every_server(self):
        await self.play_a_map()
        payload = (await self.web.get("/api/overview/charts", hours=3)).json()
        self.assertEqual(len(payload["servers"]), 1)
        server = payload["servers"][0]
        self.assertEqual(server["short_name"], "test1")
        self.assertEqual(server["kind"], "map")
        self.assertEqual(len(server["points"]), 1)
        self.assertEqual(len(server["new_players"]["points"]), 3)


class OperatorOverviewTests(WebBase):
    """
    #224: the landing page's payload stops telling a visitor about the daemon.

    How many entities the cache is holding and which port the game servers connect to are facts about the
    daemon rather than stats - nothing a visitor opened the site for, and the port is infrastructure. Both
    are behind `settings.view` now, the permission the rest of the operator information already needed, and
    the panel's "Entities cached" tile is simply absent for everybody else.
    """

    async def test_an_operator_is_told_both(self):
        admin = await self.as_admin()
        payload = (await admin.get("/api/overview")).json()
        self.assertIn("entities_cached", payload["totals"])
        self.assertIn("protocol_port", payload["daemon"])

    async def test_a_visitor_is_told_neither(self):
        payload = (await self.web.get("/api/overview")).json()
        self.assertNotIn("entities_cached", payload["totals"])
        self.assertEqual(payload["daemon"], {})
        # ...and still everything the page is actually about
        self.assertIn("players_online", payload["totals"])
        self.assertIn("new_players_24h", payload["totals"])
        self.assertEqual(len(payload["servers"]), 1)

    async def test_a_moderator_is_told_neither(self):
        """A role that watches the servers is still not an operator of the daemon."""
        moderator = await self.as_role("Moderator", "mod")
        payload = (await moderator.get("/api/overview")).json()
        self.assertNotIn("entities_cached", payload["totals"])
        self.assertEqual(payload["daemon"], {})


class PeriodAndAwardEditorTests(WebBase):
    """
    Adding, replacing and deleting period types and award definitions from the panel.

    Both used to arrive one way only - a game pack, imported into a game's defaults and cloned into a server -
    so a kind of period or what an award ranks could only be changed in SQL. Every write here also replaces the
    period manager's live copy, which is what the tests check after each one: the edit is in effect, not merely
    stored.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.append(period_type("map", "map_start", "map_end", "map", level=10))
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()            # the type was added after start(), like a pack's is
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        self.admin = await self.as_admin()

    def types(self):
        return self.server.period_manager.types

    # ---- period types ---------------------------------------------------------------------------
    async def test_a_period_type_can_be_added_and_is_live(self):
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "day", "display_name": "Day", "interval_days": 1, "level": 30,
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["interval_days"], 1)
        self.assertEqual(self.types()["day"].level, 30)                      # the running manager has it
        self.assertEqual([row for row in self.repo.period_types if row["kind"] == "day"][0]["level"], 30)

    async def test_the_listing_is_widest_first_and_says_what_is_open(self):
        await self.admin.post("/api/servers/test1/period-types",
                              {"kind": "day", "display_name": "Day", "interval_days": 1, "level": 30})
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        payload = (await self.admin.get("/api/servers/test1/period-types")).json()
        self.assertEqual([entry["kind"] for entry in payload["items"]], ["day", "map"])
        rows = {entry["kind"]: entry for entry in payload["items"]}
        self.assertTrue(rows["map"]["is_open"])
        self.assertFalse(rows["day"]["is_open"])

    async def test_a_type_that_never_opens_is_refused(self):
        """Neither events nor an interval: it would sit in the list doing nothing."""
        response = await self.admin.post("/api/servers/test1/period-types",
                                         {"kind": "never", "display_name": "Never"})
        self.assertEqual(response.status, 422, response.text)
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "both", "display_name": "Both", "interval_days": 1,
            "open_event": "map_start", "close_event": "map_end",
        })
        self.assertEqual(response.status, 422, response.text)

    async def test_an_unknown_event_is_reported_not_refused(self):
        """A pack is installed before the plugin ever connects: its events do not exist yet."""
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "wave", "display_name": "Wave", "open_event": "wave_start", "close_event": "wave_end",
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["unknown_events"], ["wave_start", "wave_end"])

    async def test_a_type_is_replaced_whole_but_never_renamed(self):
        response = await self.admin.put("/api/servers/test1/period-types/map", {
            "kind": "map", "display_name": "The map", "open_event": "map_start", "close_event": "map_end",
            "scope_role": "map", "level": 15, "is_active": False,
        })
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.types()["map"].display_name, "The map")
        self.assertEqual((self.types()["map"].level, self.types()["map"].is_active), (15, False))

        renamed = await self.admin.put("/api/servers/test1/period-types/map", {
            "kind": "rounds", "display_name": "Rounds", "open_event": "map_start", "close_event": "map_end",
        })
        self.assertEqual(renamed.status, 400, renamed.text)

    # ---- stacked period types (requires_kind, #255) ---------------------------------------------
    async def test_a_stacked_type_is_saved_and_says_why_it_is_not_opening(self):
        await self.admin.post("/api/servers/test1/period-types", {
            "kind": "event", "display_name": "Event", "open_event": "map_start", "close_event": "map_end",
            "level": 20,
        })
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "round", "display_name": "Round", "open_event": "round_start", "close_event": "round_over",
            "requires_kind": "event",
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(response.json()["requires_kind"], "event")
        self.assertEqual(response.json()["requirement_problem"], "no 'event' period is open")
        self.assertEqual(self.types()["round"].requires_kind, "event")
        self.assertEqual([row for row in self.repo.period_types
                          if row["kind"] == "round"][0]["requires_kind"], "event")

        rows = {entry["kind"]: entry for entry in
                (await self.admin.get("/api/servers/test1/period-types")).json()["items"]}
        self.assertEqual(rows["event"]["required_by"], ["round"])
        self.assertIsNone(rows["event"]["requirement_problem"])

    async def test_a_kind_that_does_not_exist_yet_is_reported_not_refused(self):
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "round", "display_name": "Round", "open_event": "round_start", "close_event": "round_over",
            "requires_kind": "ceremony",
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertIn("does not have", response.json()["requirement_problem"])

    async def test_a_loop_of_periods_that_need_each_other_is_refused(self):
        await self.admin.post("/api/servers/test1/period-types", {
            "kind": "event", "display_name": "Event", "open_event": "map_start", "close_event": "map_end",
            "requires_kind": "round",
        })
        itself = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "solo", "display_name": "Solo", "interval_days": 1, "requires_kind": "solo",
        })
        self.assertEqual(itself.status, 422, itself.text)
        response = await self.admin.post("/api/servers/test1/period-types", {
            "kind": "round", "display_name": "Round", "open_event": "round_start", "close_event": "round_over",
            "requires_kind": "event",
        })
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("loop", response.json()["detail"])
        self.assertNotIn("round", self.types())

    async def test_closing_a_period_closes_what_is_stacked_on_it(self):
        await self.admin.post("/api/servers/test1/period-types", {
            "kind": "round", "display_name": "Round", "open_event": "round_start", "close_event": "round_over",
            "requires_kind": "map",
        })
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}},
                                           {"name": "round_start", "data": {}})
        self.assertIn("round", self.server.period_manager.open)
        response = await self.admin.post("/api/servers/test1/periods/map/close")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["also_closed"], ["round"])
        self.assertEqual(self.server.period_manager.open, {})

    async def test_deleting_the_kind_something_is_stacked_on_says_what_it_stranded(self):
        await self.admin.post("/api/servers/test1/period-types", {
            "kind": "day", "display_name": "Day", "interval_days": 1, "level": 30,
        })
        await self.admin.post("/api/servers/test1/period-types", {
            "kind": "round", "display_name": "Round", "open_event": "round_start", "close_event": "round_over",
            "requires_kind": "day",
        })
        response = await self.admin.delete("/api/servers/test1/period-types/day")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["stranded_types"], ["round"])
        self.assertEqual(self.types()["round"].requires_kind, "day")        # kept: the kind may come back

    async def test_an_open_period_blocks_the_delete_until_it_is_closed(self):
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        response = await self.admin.delete("/api/servers/test1/period-types/map")
        self.assertEqual(response.status, 409, response.text)

        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()
        # closed, but now it is history: still refused, and the answer says to deactivate it instead
        held = await self.admin.delete("/api/servers/test1/period-types/map")
        self.assertEqual(held.status, 409, held.text)
        self.assertIn("is_active", held.json()["detail"])

    async def test_a_type_with_no_periods_goes_and_takes_its_awards_with_it(self):
        await self.admin.post("/api/servers/test1/period-types",
                              {"kind": "day", "display_name": "Day", "interval_days": 1, "level": 30})
        await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "day", "award_key": "best", "display_name": "Best",
            "entity_type": "player", "value_expression": "kills",
        })
        response = await self.admin.delete("/api/servers/test1/period-types/day")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["deleted_awards"], ["best"])
        self.assertNotIn("day", self.types())
        self.assertEqual([row for row in self.repo.award_defs if row["period_kind"] == "day"], [])

    # ---- award definitions ----------------------------------------------------------------------
    async def test_an_award_can_be_added_and_the_next_period_gives_it(self):
        response = await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "map", "award_key": "sharpest", "display_name": "Sharpest",
            "entity_type": "player", "value_config": {"variables": {"kd": "kills"}, "value": "variables.kd"},
            "top_n": 2, "min_value": 1,
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertTrue(response.json()["usable"])                   # the stats it reads are registered
        definitions = self.server.period_manager.awards["map"]
        self.assertEqual([d.award_key for d in definitions], ["sharpest"])
        self.assertEqual(definitions[0].top_n, 2)

        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()
        given = (await self.web.get("/api/servers/test1/awards")).json()
        self.assertIn("sharpest", {row["award_key"] for row in given["items"]})

    async def test_an_award_naming_a_stat_nothing_registered_is_saved_and_says_why(self):
        """
        A pack's awards routinely name stats a plugin has not registered yet: refresh_awards resolves them
        again on every registration, so "not usable yet" is a state the daemon already has.
        """
        response = await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "map", "award_key": "later", "display_name": "Later",
            "entity_type": "player", "value_expression": "stat_nobody_registered",
        })
        self.assertEqual(response.status, 201, response.text)
        self.assertFalse(response.json()["usable"])
        self.assertIn("stat_nobody_registered", response.json()["problem"])
        self.assertEqual([row["award_key"] for row in self.repo.award_defs if row["period_kind"] == "map"],
                         ["later"])

    async def test_a_value_that_cannot_be_parsed_is_refused(self):
        response = await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "map", "award_key": "broken", "display_name": "Broken",
            "entity_type": "player", "value_expression": "kills +",
        })
        self.assertEqual(response.status, 400, response.text)
        self.assertEqual(self.repo.award_defs, [])

    async def test_an_award_needs_a_period_that_gives_it_and_a_type_that_exists(self):
        for body, where in (
            ({"period_kind": "week", "award_key": "a", "display_name": "A", "entity_type": "player",
              "value_expression": "kills"}, "week"),
            ({"period_kind": "map", "award_key": "a", "display_name": "A", "entity_type": "dragon",
              "value_expression": "kills"}, "dragon"),
        ):
            with self.subTest(missing=where):
                response = await self.admin.post("/api/servers/test1/award-definitions", body)
                self.assertEqual(response.status, 400, response.text)
                self.assertIn(where, response.json()["detail"])

    async def test_sending_exactly_one_of_the_two_value_forms(self):
        for value in ({}, {"value_expression": "kills", "value_config": {"value": "kills"}}):
            with self.subTest(value=value):
                response = await self.admin.post("/api/servers/test1/award-definitions", {
                    "period_kind": "map", "award_key": "a", "display_name": "A", "entity_type": "player", **value,
                })
                self.assertEqual(response.status, 422, response.text)

    async def test_an_award_is_replaced_whole_and_its_identity_cannot_move(self):
        await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "map", "award_key": "sharpest", "display_name": "Sharpest",
            "entity_type": "player", "value_config": {"variables": {"kd": "kills"}, "value": "variables.kd"},
        })
        response = await self.admin.put("/api/servers/test1/award-definitions/map/sharpest", {
            "period_kind": "map", "award_key": "sharpest", "display_name": "Sharpest shooter",
            "entity_type": "player", "value_expression": "kills", "sort_order": "asc", "top_n": 3,
        })
        self.assertEqual(response.status, 200, response.text)
        definition = self.server.period_manager.awards["map"][0]
        self.assertEqual((definition.display_name, definition.sort_order, definition.top_n),
                         ("Sharpest shooter", "asc", 3))
        self.assertEqual(definition.variables, {})           # a PUT that drops a variable really drops it

        moved = await self.admin.put("/api/servers/test1/award-definitions/map/sharpest", {
            "period_kind": "map", "award_key": "other", "display_name": "Other",
            "entity_type": "player", "value_expression": "kills",
        })
        self.assertEqual(moved.status, 400, moved.text)

    async def test_a_scoped_variant_is_its_own_award(self):
        """"" is the award of every period of the kind; a target name replaces it for that scope alone."""
        for scope in ("", "ze_a"):
            response = await self.admin.post("/api/servers/test1/award-definitions", {
                "period_kind": "map", "award_key": "sharpest", "display_name": f"Sharpest {scope or 'anywhere'}",
                "entity_type": "player", "value_expression": "kills", "scope_target": scope,
            })
            self.assertEqual(response.status, 201, response.text)
        listing = (await self.admin.get("/api/servers/test1/award-definitions")).json()
        self.assertEqual(sorted(row["scope_target"] for row in listing["items"]), ["", "ze_a"])

        gone = await self.admin.delete("/api/servers/test1/award-definitions/map/sharpest", scope_target="ze_a")
        self.assertEqual(gone.status, 200, gone.text)
        left = (await self.admin.get("/api/servers/test1/award-definitions")).json()
        self.assertEqual([row["scope_target"] for row in left["items"]], [""])

    async def test_deleting_a_definition_keeps_the_awards_it_gave(self):
        await self.admin.post("/api/servers/test1/award-definitions", {
            "period_kind": "map", "award_key": "sharpest", "display_name": "Sharpest",
            "entity_type": "player", "value_expression": "kills",
        })
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

        response = await self.admin.delete("/api/servers/test1/award-definitions/map/sharpest")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.period_manager.awards.get("map", []), [])
        # who won it is history, and the log still reads it
        given = (await self.web.get("/api/servers/test1/awards")).json()
        self.assertIn("sharpest", {row["award_key"] for row in given["items"]})

    async def test_an_unknown_definition_is_a_404_for_both_writes(self):
        self.assertEqual((await self.admin.delete("/api/servers/test1/award-definitions/map/nope")).status, 404)
        response = await self.admin.put("/api/servers/test1/award-definitions/map/nope", {
            "period_kind": "map", "award_key": "nope", "display_name": "Nope",
            "entity_type": "player", "value_expression": "kills",
        })
        self.assertEqual(response.status, 404, response.text)
        self.assertEqual((await self.admin.put("/api/servers/test1/period-types/nope", {
            "kind": "nope", "display_name": "Nope", "interval_days": 1})).status, 404)
        self.assertEqual((await self.admin.delete("/api/servers/test1/period-types/nope")).status, 404)

    async def test_the_editor_needs_definitions_manage(self):
        """
        Reading the definitions is periods.view, which the public role has; writing them is the schema
        permission, which nobody has without signing in.
        """
        anonymous = WebClient(self.app)                      # self.web is signed in as the admin
        self.assertEqual((await anonymous.get("/api/servers/test1/period-types")).status, 200)
        for response in (
            await anonymous.post("/api/servers/test1/period-types",
                                 {"kind": "day", "display_name": "Day", "interval_days": 1}),
            await anonymous.post("/api/servers/test1/award-definitions",
                                 {"period_kind": "map", "award_key": "a", "display_name": "A",
                                  "entity_type": "player", "value_expression": "kills"}),
        ):
            self.assertIn(response.status, (401, 403), response.text)
        self.assertEqual((self.repo.award_defs, list(self.types())), ([], ["map"]))


class DailyStatsTests(WebBase):
    """
    What an entity gained on each of the last days, read off the daily period's own counters.

    The pack declares a one-day window and a map inside it, the test plays a map, and the day is then asked
    what moved in it - for a player and for the map itself, because a map is an entity with stats too.
    """

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("today", interval_days=1, level=30)]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        # the daemon opens a fixed window on its own tick; nothing ticks in a test, so the day is opened here
        await self.server.period_manager.tick()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

    async def path(self, target, code="player", **params):
        response = await self.web.get(f"/api/servers/test1/entities/{code}/{target}/daily", **params)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_the_daily_kind_is_the_one_day_window_whatever_it_is_called(self):
        """A pack says "a day" with interval_days 1, not by naming the kind "day"."""
        payload = await self.path(A)
        self.assertEqual(payload["daily_kind"]["kind"], "today")
        self.assertEqual(payload["kind"]["kind"], "today")

    async def test_a_day_says_what_the_player_gained_in_it(self):
        payload = await self.path(A)
        self.assertEqual(len(payload["days"]), 1)
        day = payload["days"][0]
        self.assertTrue(day["is_open"])                              # today is still running
        self.assertEqual(day["day"], day["started_at"][:10])
        self.assertEqual(day["stats"]["kills"]["gained"], 1.0)
        # the columns are the stats that actually moved, and the totals are the window's
        self.assertIn("kills", {entry["stat_key"] for entry in payload["stats"]})
        self.assertEqual(payload["totals"]["kills"], 1.0)

    async def test_a_day_reads_like_a_session(self):
        """The main stat, the maps and the time they were playing: what a line of the Sessions tab says."""
        ran = next(row for row in self.repo.periods.values() if row["kind"] == "map")
        ran["started_at"] -= timedelta(minutes=10)
        today = next(row for row in self.repo.periods.values() if row["kind"] == "today")
        today["started_at"] = ran["started_at"] - timedelta(minutes=1)
        for player in [player for (period, player) in self.repo.period_players if period == ran["id"]]:
            self.repo.period_active[(ran["id"], player)] = 300
        payload = await self.path(A)
        player_type = self.server.entity_manager.player_entity_type
        self.assertEqual((payload["main_stat"], payload["stats_type"]), (self.server.main_stat(player_type).stat_key, "player"))
        self.assertLessEqual({one["stat_key"] for one in payload["stats"]}, {one["stat_key"] for one in payload["available"]})
        day = payload["days"][0]
        self.assertEqual((day["seconds"], day["plays"]), (300, 1))
        self.assertEqual([(one["entity_type"], one["target_name"], one["plays"]) for one in day["played"]],
                         [("map", "ze_a", 1)])
        # a map that went past midnight is half in each day
        today["started_at"] = ran["started_at"] + (ran["ended_at"] - ran["started_at"]) / 2
        self.assertAlmostEqual((await self.path(A))["days"][0]["seconds"], 150, delta=1)
        today["started_at"] = ran["started_at"] - timedelta(minutes=1)

        # a map's own page: how long it ran, and not its own name
        day = (await self.path("ze_a", code="map"))["days"][0]
        self.assertAlmostEqual(day["seconds"], 600, delta=5)
        self.assertEqual((day["played"], day["plays"]), ([], 1))

        # a country's days are its players' together
        for target in (A, B):
            player_type.get_entity_by_targetname(target).set_info_value("country", "FR")
        await self.game_client.request({"method": "push", "push": {
            "type": "info", "entity_type": "country", "target_name": "FR", "info_key": "name", "value": "France"}})
        await self.server.flush()
        payload = await self.path("FR", code="country")
        self.assertEqual((payload["stats_type"], payload["days"][0]["seconds"]), ("player", 600))
        self.assertEqual(payload["days"][0]["played"][0]["target_name"], "ze_a")

    async def test_a_day_of_an_entity_that_is_not_a_player(self):
        """"same goes for any entity": a map gains stats in a day exactly as a player does."""
        payload = await self.path("ze_a", code="map")
        self.assertEqual(payload["entity"]["type"], "map")
        self.assertEqual(len(payload["days"]), 1)
        self.assertTrue(payload["days"][0]["stats"])

    async def test_a_day_somebody_played_and_gained_nothing_on_is_still_a_day(self):
        """Bob was killed and gained nothing; leaving his day out would say he was not there."""
        payload = await self.path(B)
        self.assertEqual(len(payload["days"]), 1)

    async def test_another_kind_can_be_asked_for_and_an_unknown_one_is_a_404(self):
        payload = await self.path(A, kind="map")
        self.assertEqual(payload["kind"]["kind"], "map")
        self.assertEqual(payload["daily_kind"]["kind"], "today")     # still says which one is the day
        self.assertEqual(payload["days"][0]["stats"]["kills"]["gained"], 1.0)

        response = await self.web.get(f"/api/servers/test1/entities/player/{A}/daily", kind="fortnight")
        self.assertEqual(response.status, 404, response.text)

    async def test_nobody_has_days_who_is_not_there(self):
        response = await self.web.get("/api/servers/test1/entities/player/STEAM_0:0:999/daily")
        self.assertEqual(response.status, 404, response.text)


class DailyStatsWithoutADayTests(WebBase):
    """A pack with no one-day window: the rows do not exist, and the answer says so instead of guessing."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.append(period_type("map", "map_start", "map_end", "map", level=10))
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)

    async def test_no_daily_period_type_is_an_empty_answer_not_an_error(self):
        payload = (await self.web.get(f"/api/servers/test1/entities/player/{A}/daily")).json()
        self.assertIsNone(payload["daily_kind"])
        self.assertIsNone(payload["kind"])
        self.assertEqual((payload["days"], payload["stats"], payload["totals"]), ([], [], {}))
        self.assertIn("map", {entry["kind"] for entry in payload["kinds"]})


class DailyRankingTests(WebBase):
    """
    The same day read across: everybody's gains on one date, best first - the players page's "Today".

    The day is DailyStatsTests' (Alice killed Bob once on today's period); the questions are the ones a
    ranking asks: who leads, who is left out, and which days can be picked.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in DailyStatsTests.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        await self.server.period_manager.tick()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

    async def ranking(self, client=None, **params):
        response = await (client or self.web).get("/api/servers/test1/players/daily", **params)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    def entity_id(self, target):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).id

    async def test_today_is_offered_and_ranked_by_what_was_gained_on_it(self):
        payload = await self.ranking(stat="kills")
        today = utcnow().strftime("%Y-%m-%d")
        self.assertEqual(payload["daily_kind"]["kind"], "today")
        self.assertEqual(payload["day"], today)                      # the newest day is the default
        self.assertEqual([entry["day"] for entry in payload["days"]], [today])
        self.assertTrue(payload["days"][0]["is_open"])
        self.assertEqual(payload["ranked_by"], "kills")
        self.assertEqual(payload["items"][0]["target_name"], A)
        self.assertEqual(payload["items"][0]["rank"], 1)
        self.assertEqual(payload["items"][0]["value"], 1.0)
        self.assertNotIn(B, [item["target_name"] for item in payload["items"]])   # Bob killed nobody today

    async def test_who_gained_nothing_can_be_shown_too(self):
        names = {}
        for who in ("moved", "all", "unchanged"):
            payload = await self.ranking(stat="kills", who=who)
            names[who] = [(item["target_name"], item["value"]) for item in payload["items"]]
            self.assertEqual(payload["total"], len(names[who]))
        self.assertEqual(names["moved"], [(A, 1.0)])
        self.assertEqual(names["all"][0], (A, 1.0))
        self.assertIn((B, 0.0), names["all"])                        # he played, and killed nobody
        self.assertEqual(names["unchanged"], names["all"][1:])
        self.assertEqual((await self.web.get("/api/servers/test1/players/daily", who="x")).status, 422)

    async def test_a_day_sorts_by_any_column_from_either_end(self):
        names = lambda payload: [item["target_name"] for item in payload["items"]]
        up = await self.ranking(stat="kills", who="all", order="asc")
        self.assertEqual((names(up)[-1], up["order"]), (A, "asc"))
        self.assertEqual(up["items"][0]["value"], 0.0)
        # Bob has been here longer today, and Alice only spectated since
        now = utcnow()
        for target, active in ((A, 5), (B, 50)):
            self.repo.sessions[900 + active] = {
                "id": 900 + active, "server_id": 1, "player_id": self.entity_id(target), "connected_at": now,
                "disconnected_at": now, "last_seen": now, "state": "active", "live_seconds": None,
                "session_seconds": {"total": 100 - active, "active": active}, "session_stats": None}
        for sort, best in (("active_playtime", B), ("playtime", A)):
            for order in ("desc", "asc"):
                with self.subTest(sort=sort, order=order):
                    payload = await self.ranking(stat="kills", who="all", sort=sort, order=order)
                    self.assertEqual(names(payload)[0] == best, order == "desc")
                    values = [item[sort] for item in payload["items"]]
                    self.assertEqual(values, sorted(values, reverse=order == "desc"))
                    self.assertEqual([item["rank"] for item in payload["items"]], [1, 2])
        self.assertEqual(names(await self.ranking(stat="kills", who="all", sort="name")), [B, A])
        self.assertEqual(names(await self.ranking(stat="kills", who="all", sort="playtime", limit=1, offset=1)), [B])
        for sort in ("sessions", "activity", "last_seen", "first_joined"):
            self.assertEqual(len((await self.ranking(stat="kills", who="all", sort=sort))["items"]), 2, sort)
        self.assertEqual((await self.web.get("/api/servers/test1/players/daily", sort="ip")).status, 422)
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(B).set_info_value("country", "FR")
        by_country = await self.ranking(stat="kills", who="all", sort_info="country", order="asc")
        self.assertEqual((names(by_country), by_country["sorted_by_info"]), ([B, A], "country"))
        # a formula ranks by what it comes to over the day's gains
        kpd = await self.ranking(stat="kpd", who="all")
        self.assertEqual((names(kpd), kpd["ranked_by"], kpd["items"][0]["value"]), ([A, B], "kpd", 1.0))
        self.assertEqual(names(await self.ranking(stat="kpd", who="all", order="asc")), [B, A])
        self.assertEqual(names(await self.ranking(stat="kpd")), [A])

    async def test_each_session_says_what_it_gained(self):
        """The Daily tab's table with a visit for a day: the one going on, one that ended, one from before 038."""
        async def sessions():
            response = await self.web.get(f"/api/servers/test1/players/{A}/sessions")
            self.assertEqual(response.status, 200, response.text)
            return response.json()

        live = await sessions()
        self.assertEqual(live["items"][0]["stats"]["kills"], {"gained": 1, "total": 1})
        self.assertFalse(live["items"][0]["estimated"])
        self.assertIn("kills", [column["stat_key"] for column in live["stats"]])
        self.assertEqual(live["totals"]["kills"], 1)
        self.assertEqual(live["main_stat"], "skill")
        self.assertEqual(live["items"][0]["played"], [{"entity_type": "map", "target_name": "ze_a", "name": "ze_a"}])
        # every stat a session can say the gain of can be chosen, not only what moved on this page
        available = [column["stat_key"] for column in live["available"]]
        self.assertLessEqual({column["stat_key"] for column in live["stats"]}, set(available))
        self.assertIn("headshots", available)
        self.assertTrue(next(column for column in live["available"] if column["stat_key"] == "kills")["is_headline"])

        await self.server.player_manager.remove_player(A)
        ended = await sessions()
        self.assertIsNotNone(ended["items"][0]["disconnected_at"])
        self.assertEqual(ended["items"][0]["stats"]["kills"], {"gained": 1, "total": 1})

        await self.server.flush()
        for row in self.repo.sessions.values():
            row["session_stats"] = None
        old = await sessions()
        self.assertTrue(old["items"][0]["estimated"])
        self.assertEqual(old["items"][0]["stats"]["kills"], {"gained": 1.0, "total": None})

    async def test_the_other_columns_are_what_each_player_gained_too(self):
        payload = await self.ranking(stat="kills")
        keys = [column["stat_key"] for column in payload["stats"]]
        for item in payload["items"]:
            self.assertEqual([stat["stat_key"] for stat in item["stats"]], keys)

    async def test_the_table_is_the_all_time_ones_columns(self):
        """The admin's ranking columns, the playtime and the activity too: not a table of its own."""
        all_time = (await self.web.get("/api/servers/test1/players")).json()
        payload = await self.ranking(stat="kills")
        self.assertEqual(payload["columns"], all_time["columns"])
        self.assertEqual(payload["stats"], all_time["stats"])
        self.assertEqual(payload["infos"], all_time["infos"])
        self.assertIn({"kind": "builtin", "key": "active_playtime"}, payload["columns"])
        for key in ("playtime", "active_playtime", "activity", "sessions_count", "infos"):
            self.assertIn(key, payload["items"][0])

    async def test_a_chosen_stat_column_is_what_it_gained_that_day(self):
        admin = await self.as_admin()
        changed = await admin.patch("/api/servers/test1/entity-types/player",
                                    {"ranking_columns": ["@name", "kills", "kpd", "@active_playtime"]})
        self.assertEqual(changed.status, 200, changed.text)
        payload = await self.ranking(stat="kills")
        self.assertEqual([column["stat_key"] for column in payload["stats"]], ["kills", "kpd"])
        self.assertIn({"kind": "builtin", "key": "active_playtime"}, payload["columns"])
        alice = payload["items"][0]
        self.assertEqual(alice["stats"][0]["value"], 1)
        # a formula is worked out from the day's gains: one kill and no death today
        self.assertIsNotNone(alice["stats"][1]["value"])

    async def test_the_playtime_is_that_days_own_and_a_sitting_across_midnight_is_split(self):
        player_id = self.entity_id(A)
        day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        sessions = self.repo.sessions
        # an hour before midnight to an hour after: half of it was today
        sessions[9001] = {"id": 9001, "server_id": self.server.id, "player_id": player_id,
                          "connected_at": day - timedelta(hours=1), "disconnected_at": day + timedelta(hours=1),
                          "last_seen": day + timedelta(hours=1), "state": "active",
                          "session_seconds": {"total": 7200, "active": 3600}}
        # and one of a week ago, which is not today's at all
        sessions[9002] = {"id": 9002, "server_id": self.server.id, "player_id": player_id,
                          "connected_at": day - timedelta(days=7), "disconnected_at": day - timedelta(days=7, hours=-1),
                          "last_seen": day - timedelta(days=7), "state": "active",
                          "session_seconds": {"total": 3600, "active": 3600}}
        self.server.player_manager.sessions.pop(A, None)          # no live sitting: only the closed ones count
        payload = await self.ranking(stat="kills")
        alice = next(item for item in payload["items"] if item["target_name"] == A)
        self.assertEqual((alice["playtime"], alice["active_playtime"], alice["sessions_count"]), (3600, 1800, 1))

    async def test_without_a_stat_it_ranks_by_the_servers_own(self):
        payload = await self.ranking()
        self.assertIsNotNone(payload["ranked_by"])
        self.assertFalse(payload["stat"]["is_derived"])

    async def test_a_hidden_rank_is_left_out_for_visitors_but_not_for_an_admin(self):
        self.repo.players[self.entity_id(A)]["hide_rank"] = True
        visitor = await self.ranking(stat="kills")
        self.assertNotIn(A, [item["target_name"] for item in visitor["items"]])
        admin = await self.ranking(await self.as_admin(), stat="kills")
        self.assertIn(A, [item["target_name"] for item in admin["items"]])

    async def test_a_day_with_no_period_is_a_404_and_a_bad_stat_too(self):
        missing = await self.web.get("/api/servers/test1/players/daily", day="2000-01-01")
        self.assertEqual(missing.status, 404, missing.text)
        unknown = await self.web.get("/api/servers/test1/players/daily", stat="no_such_stat")
        self.assertEqual(unknown.status, 404, unknown.text)

    async def test_a_day_is_a_date_so_two_periods_of_it_are_summed(self):
        """A day closed by hand and opened again is two rows of the same date, and both count."""
        payload = await self.ranking(stat="kills")
        period_id = payload["days"][0]["period_ids"][0]
        first = self.repo.periods[period_id]
        second_id = max(self.repo.periods) + 1
        self.repo.periods[second_id] = {**first, "id": second_id, "ended_at": None}
        stat_id = self.server.entity_manager.player_entity_type.stats["kills"].id
        self.repo.period_stats[(second_id, self.entity_id(A), stat_id)] = 2.0
        payload = await self.ranking(stat="kills")
        self.assertEqual(len(payload["days"]), 1)
        self.assertEqual(payload["days"][0]["period_ids"], sorted([period_id, second_id]))
        self.assertEqual(payload["items"][0]["value"], 3.0)


    async def test_the_summary_of_all_time_and_of_a_day(self):
        async def sheet(client=None, **params):
            response = await (client or self.web).get("/api/servers/test1/summary", **params)
            self.assertEqual(response.status, 200, response.text)
            payload = response.json()
            return payload, {section["entity_type"]: section for section in payload["sections"]}

        whole, sections = await sheet()
        self.assertIsNone(whole["period"])
        names = [item["target_name"] for item in sections["player"]["items"]]
        self.assertIn(A, names)
        self.assertEqual([item["rank"] for item in sections["player"]["items"]], list(range(1, len(names) + 1)))

        day = (await self.ranking())["days"][0]["period_ids"][0]
        today, sections = await sheet(period=day, top=1)
        self.assertEqual((today["period"]["id"], today["period"]["kind"]), (day, "today"))
        self.assertEqual(len(sections["player"]["items"]), 1)
        self.assertEqual(set(sections["player"]["items"][0]["stats"]),
                         {column["stat_key"] for column in sections["player"]["stats"]})
        self.assertEqual((await self.web.get("/api/servers/test1/summary", period=99999)).status, 404)

        self.repo.players[self.entity_id(A)]["hide_rank"] = True
        for params in ({}, {"period": day}):
            _payload, seen = await sheet(**params)
            self.assertNotIn(A, [item["target_name"] for item in seen.get("player", {}).get("items", [])])
        admin = await self.as_admin()
        for params in ({}, {"period": day}):
            _payload, seen = await sheet(admin, **params)
            self.assertIn(A, [item["target_name"] for item in seen["player"]["items"]])


class DailyRankingWithoutADayTests(WebBase):
    """A pack with no one-day window has no day to rank."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.append(period_type("map", "map_start", "map_end", "map", level=10))
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()

    async def test_no_daily_period_type_ranks_nobody_and_says_why(self):
        payload = (await self.web.get("/api/servers/test1/players/daily")).json()
        self.assertIsNone(payload["daily_kind"])
        self.assertEqual((payload["days"], payload["items"], payload["total"]), ([], [], 0))


class AddSettingTests(WebBase):
    """
    `POST /api/settings` creates a row for a setting that has none. It is deliberately narrow: a known key the
    daemon has not seeded, or a new `ServerConfig_Default.*` knob. A typo must not become a row nothing reads.
    """

    async def test_a_new_server_config_default_can_be_added(self):
        admin = await self.as_admin()
        response = await admin.post("/api/settings", {"key": "ServerConfig_Default.boss_points", "value": 25})
        self.assertEqual(response.status, 201, response.text)
        self.assertTrue(response.json()["restart_required"])     # settings are read at startup
        self.assertEqual(self.repo.settings["ServerConfig_Default.boss_points"], 25)

    async def test_an_unknown_key_is_refused(self):
        admin = await self.as_admin()
        response = await admin.post("/api/settings", {"key": "PulseStat.port", "value": 1})
        self.assertEqual(response.status, 400, response.text)
        self.assertNotIn("PulseStat.port", self.repo.settings)

    async def test_a_key_that_already_has_a_row_is_a_409(self):
        admin = await self.as_admin()
        response = await admin.post("/api/settings", {"key": "ServerConfig_Default.MinPlayers", "value": 4})
        self.assertEqual(response.status, 409, response.text)

    async def test_an_invalid_value_writes_nothing(self):
        admin = await self.as_admin()
        response = await admin.post("/api/settings", {"key": "ServerConfig_Default.MinPlayers", "value": "lots"})
        self.assertIn(response.status, (400, 409), response.text)

    async def test_adding_needs_the_permission(self):
        moderator = await self.as_role("Moderator")
        response = await moderator.post("/api/settings", {"key": "ServerConfig_Default.x", "value": 1})
        self.assertEqual(response.status, 403, response.text)

    async def test_a_restricted_prefix_needs_a_full_administrator(self):
        manager = await self.as_role("Manager", "manager", "manager-password")
        response = await manager.post("/api/settings", {"key": "WebAPI.Whatever", "value": 1})
        self.assertIn(response.status, (400, 403), response.text)


class PeriodNestingTests(WebBase):
    """
    The periods page walks the nesting one level at a time: the roots first, then a period's own children.
    Without the roots filter a week, its days and its maps would all be listed at the top AND under each other.
    """

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map"), period_type("day", interval_days=1)]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        for row in self.repo.period_types:
            row["level"] = 30 if row["kind"] == "day" else 10          # a day is wider than a map
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        await self.game_client.push_events(death(None, A, B))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

    async def test_the_roots_leave_out_what_is_inside_something(self):
        everything = (await self.web.get("/api/servers/test1/periods")).json()
        roots = (await self.web.get("/api/servers/test1/periods", roots=True)).json()
        self.assertLessEqual(roots["total"], everything["total"])
        self.assertTrue(all(row.get("parent_id") is None for row in roots["items"]), roots["items"])

    async def test_a_period_says_how_many_are_inside_it(self):
        payload = (await self.web.get("/api/servers/test1/periods")).json()
        self.assertTrue(all("children_count" in row for row in payload["items"]))

    async def test_children_are_fetched_by_parent(self):
        # the nesting itself is PeriodManager's job and has its own tests; these two rows are the shape the
        # page walks, whether a real day period was open when the map started or not
        day = self.repo.insert_period(1, "day", None, utcnow())
        inner = self.repo.insert_period(1, "map", None, utcnow(), parent_id=day)

        roots = (await self.web.get("/api/servers/test1/periods", roots=True)).json()
        listed = {row["id"] for row in roots["items"]}
        self.assertIn(day, listed)
        self.assertNotIn(inner, listed)                  # it is inside the day, not at the top
        self.assertEqual(next(row for row in roots["items"] if row["id"] == day)["children_count"], 1)

        children = (await self.web.get("/api/servers/test1/periods", parent_id=day)).json()
        self.assertEqual([row["id"] for row in children["items"]], [inner])

    async def test_the_kinds_come_widest_first(self):
        kinds = (await self.web.get("/api/servers/test1/periods")).json()["kinds"]
        levels = [entry["level"] for entry in kinds if entry["level"] is not None]
        self.assertEqual(levels, sorted(levels, reverse=True), kinds)

    async def test_the_running_ones_come_widest_first_too(self):
        payload = (await self.web.get("/api/servers/test1/periods")).json()
        order = [entry["kind"] for entry in payload["kinds"]]
        running = [entry["kind"] for entry in payload["open"]]
        self.assertEqual(running, sorted(running, key=order.index), payload["open"])


class AwardShowcaseBase(PeriodBase):
    """The web API on PeriodBase. No test here: a class that inherits tests runs them again."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.settings.update(Config.flat_defaults())
        self.web_repo = MemoryWebRepository(self.repo)
        self.app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        self.app.state.context = WebContext(self.handler, self.web_repo)
        self.web = WebClient(self.app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)

    async def as_admin(self) -> WebClient:
        """These classes build their own client on PeriodBase, so they need WebBase's helper by hand."""
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)
        return self.web


class AwardShowcaseTests(AwardShowcaseBase):
    """The trophy wall: one entry per award, with the podium of the last period that gave it."""

    async def test_every_defined_award_has_an_entry(self):
        payload = (await self.web.get("/api/servers/test1/awards/showcase")).json()
        keys = {entry["award_key"] for entry in payload["items"]}
        self.assertIn("best_killer", keys)
        # an award nobody has won yet is still on the wall, with no winners
        vacant = next(entry for entry in payload["items"] if entry["award_key"] == "best_killer")
        self.assertEqual(vacant["winners"], [])
        self.assertEqual(vacant["times_awarded"], 0)

    async def test_the_podium_is_the_last_period_that_gave_it(self):
        pid = await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        payload = (await self.web.get("/api/servers/test1/awards/showcase")).json()
        entry = next(item for item in payload["items"] if item["award_key"] == "best_killer")
        self.assertEqual([winner["rank"] for winner in entry["winners"]], [1, 2])
        self.assertEqual(entry["winners"][0]["target_name"], A)        # Alice took two of the three kills
        self.assertEqual(entry["period"]["id"], pid)
        self.assertEqual(entry["times_awarded"], 2)


    async def test_a_profile_carries_the_period_kinds_its_trophies_are_grouped_by(self):
        """A player's awards are shown per kind of period, which the award rows alone cannot say."""
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertTrue(profile["awards"], profile)
        self.assertIn("map", [entry["kind"] for entry in profile["period_kinds"]])
        levels = [entry["level"] for entry in profile["period_kinds"] if entry["level"] is not None]
        self.assertEqual(levels, sorted(levels), profile["period_kinds"])
        # the kind each trophy came from is one of them: nothing lands in an unnamed section
        named = {entry["kind"] for entry in profile["period_kinds"]}
        self.assertTrue({award["period_kind"] for award in profile["awards"]} <= named, profile["awards"])

    async def test_the_awards_of_each_period_are_listed_newest_first(self):
        """
        The wall read the way awards are given: one entry per period, named by the map it was played on.

        "Who holds best_killer" is twenty maps collapsed into one name on a busy night; this is what each of
        those maps gave out.
        """
        first = await self.play_a_map("ze_bathroom")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_bathroom"}})
        second = await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})

        # with no ?kind= it answers for the finest period the server has, which is the first kind it lists
        default = (await self.web.get("/api/servers/test1/awards/periods")).json()
        self.assertEqual(default["kind"], default["period_kinds"][0]["kind"])

        payload = (await self.web.get("/api/servers/test1/awards/periods", kind="map")).json()
        self.assertEqual([item["period_id"] for item in payload["items"]], [second, first])
        self.assertEqual([item["scope_target_name"] for item in payload["items"]], ["ze_mako", "ze_bathroom"])

        latest = payload["items"][0]
        self.assertEqual(latest["scope_entity_type"], "map")            # so the panel can link to the map
        best = next(entry for entry in latest["awards"] if entry["award_key"] == "best_killer")
        self.assertEqual([winner["rank"] for winner in best["winners"]], [1, 2])
        self.assertEqual(best["winners"][0]["target_name"], A)          # Alice took two of the three kills
        self.assertEqual(latest["awards_count"], sum(len(entry["winners"]) for entry in latest["awards"]))

    async def test_the_last_awards_of_each_map_rather_than_the_last_awards(self):
        """
        Issue #125: on a rotation "the last periods" and "what each map last gave out" are different lists, and
        only the second answers "what happened on ze_bathroom" - a map that was played twice tonight fills the
        first one twice over and the map before it falls off the end.
        """
        first = await self.play_a_map("ze_bathroom")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_bathroom"}})
        await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})
        again = await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})

        # the last two periods are both ze_mako, and ze_bathroom has no answer in that list
        recent = (await self.web.get("/api/servers/test1/awards/periods", kind="map", limit=2)).json()
        self.assertEqual([item["scope_target_name"] for item in recent["items"]], ["ze_mako", "ze_mako"])
        self.assertFalse(recent["latest_per_scope"])

        payload = (await self.web.get("/api/servers/test1/awards/periods",
                                      kind="map", latest_per_scope="true")).json()
        self.assertTrue(payload["latest_per_scope"])
        # one entry per map, each the last time that map was played, newest map first
        self.assertEqual([item["scope_target_name"] for item in payload["items"]], ["ze_mako", "ze_bathroom"])
        self.assertEqual([item["period_id"] for item in payload["items"]], [again, first])
        best = next(entry for entry in payload["items"][0]["awards"] if entry["award_key"] == "best_killer")
        self.assertEqual(best["winners"][0]["target_name"], A)

    async def test_per_scope_answers_for_the_finest_kind_that_is_about_something(self):
        """A day is about no map: being answered for it would be an empty list, not an answer."""
        await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})

        payload = (await self.web.get("/api/servers/test1/awards/periods", latest_per_scope="true")).json()
        scoped = {entry["kind"] for entry in payload["period_kinds"] if entry["scope_role"]}
        self.assertEqual(scoped, {"map"})                        # the kinds say which of them are about a map
        self.assertEqual(payload["kind"], "map")
        self.assertEqual([item["scope_target_name"] for item in payload["items"]], ["ze_a"])

        # a kind that is about nothing has no per-scope reading: its periods are not about a map to group by
        day = (await self.web.get("/api/servers/test1/awards/periods",
                                  kind="day", latest_per_scope="true")).json()
        self.assertEqual(day["items"], [])

    async def test_only_the_asked_kind_and_only_as_many_periods_as_asked(self):
        for name in ("ze_a", "ze_b"):
            await self.play_a_map(name)
            await self.c.push_events({"name": "map_end", "data": {"map": name}})
        payload = (await self.web.get("/api/servers/test1/awards/periods", kind="map", limit=1)).json()
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["scope_target_name"], "ze_b")    # the newest one
        # a day gave nothing yet: the section is empty rather than showing the map's awards
        day = (await self.web.get("/api/servers/test1/awards/periods", kind="day")).json()
        self.assertEqual(day["items"], [])
        self.assertEqual((await self.web.get("/api/servers/test1/awards/periods", kind="fortnight")).status, 404)

    async def test_one_awards_own_page_is_what_it_is_whose_it_is_and_every_time_it_was_given(self):
        """
        Issue #126: every award endpoint before this one is a list of something else - a page of awards, a page
        of periods, a flat log - and none of them is the page of a trophy, which is "whose is it, and when has
        it been handed out".
        """
        first = await self.play_a_map("ze_bathroom")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_bathroom"}})
        second = await self.play_a_map("ze_mako")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_mako"}})

        payload = (await self.web.get("/api/servers/test1/awards/best_killer/history")).json()
        self.assertEqual(payload["award"]["award_key"], "best_killer")
        self.assertEqual(payload["award"]["period_kind"], "map")
        self.assertTrue(payload["award"]["defined"])
        self.assertEqual(payload["award"]["times_awarded"], 4)       # two maps, a podium of two on each
        self.assertEqual(payload["total"], 2)                        # the pager counts periods, not placings

        # the history: one entry per period that gave it, newest first, with the time it was given
        self.assertEqual([item["period_id"] for item in payload["items"]], [second, first])
        self.assertEqual([item["scope_target_name"] for item in payload["items"]], ["ze_mako", "ze_bathroom"])
        latest = payload["items"][0]
        self.assertEqual(latest["scope_entity_type"], "map")         # so the page can link to the map
        self.assertIsNotNone(latest["ended_at"])                     # when: a period gives its awards as it closes
        self.assertEqual([winner["rank"] for winner in latest["winners"]], [1, 2])
        self.assertEqual(latest["winners"][0]["target_name"], A)     # Alice took two of the three kills

        # whose it is: Alice won both maps, Bob was second on both
        holders = {holder["target_name"]: holder for holder in payload["holders"]}
        self.assertEqual([holder["target_name"] for holder in payload["holders"]], [A, B])
        self.assertEqual((holders[A]["won"], holders[A]["podiums"]), (2, 2))
        self.assertEqual((holders[B]["won"], holders[B]["podiums"]), (0, 2))
        self.assertIsNotNone(holders[A]["last_won"])
        # her best winning value is the best of the values she actually won with
        won_with = [item["winners"][0]["value"] for item in payload["items"]]
        self.assertEqual(holders[A]["best_value"], max(won_with))

    async def test_an_awards_page_pages_its_history_and_can_narrow_its_holders(self):
        for name in ("ze_a", "ze_b", "ze_c"):
            await self.play_a_map(name)
            await self.c.push_events({"name": "map_end", "data": {"map": name}})

        page = (await self.web.get("/api/servers/test1/awards/best_killer/history",
                                   limit=2, offset=0, holders=1)).json()
        self.assertEqual(page["total"], 3)
        self.assertEqual([item["scope_target_name"] for item in page["items"]], ["ze_c", "ze_b"])
        self.assertEqual(len(page["holders"]), 1)                    # only the most decorated one was asked for

        rest = (await self.web.get("/api/servers/test1/awards/best_killer/history",
                                   limit=2, offset=2)).json()
        self.assertEqual([item["scope_target_name"] for item in rest["items"]], ["ze_a"])

    async def test_an_award_that_exists_but_was_never_given_is_an_empty_page_not_a_404(self):
        """A defined award nobody has won is a page saying so: the trophy exists, the cabinet is empty."""
        payload = (await self.web.get("/api/servers/test1/awards/best_killer/history")).json()
        self.assertEqual((payload["items"], payload["holders"]), ([], []))
        self.assertEqual(payload["award"]["times_awarded"], 0)
        self.assertTrue(payload["award"]["defined"])

        unknown = await self.web.get("/api/servers/test1/awards/no_such_award/history")
        self.assertEqual(unknown.status, 404, unknown.text)

    async def test_the_wall_carries_the_period_kinds_finest_first(self):
        """The wall groups awards by the kind of period that gives them, which needs the kinds and their order."""
        payload = (await self.web.get("/api/servers/test1/awards/showcase")).json()
        kinds = payload["period_kinds"]
        self.assertIn("map", [entry["kind"] for entry in kinds])
        levels = [entry["level"] for entry in kinds if entry["level"] is not None]
        self.assertEqual(levels, sorted(levels), kinds)          # finest period first: a map before a week
        # every award says which of them it belongs to, so each one lands in a section
        for entry in payload["items"]:
            self.assertIsNotNone(entry["period_kind"], entry)


class InfoListingTests(WebBase):
    """
    A listing of a type whose content is its **infos**, not its stats.

    Chat messages are the case that proves it: the type has no stats at all, so a ranking of them is meaningless
    and the two things worth seeing - who said it and what they said - are both infos. Before this the page
    could only show synthetic ids and a timestamp.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(
            {"name": "chat_message", "data": {"player": A, "chat": "m1", "text": "hello everyone"}},
            {"name": "chat_message", "data": {"player": B, "chat": "m2", "text": "rush B"}},
            {"name": "chat_message", "data": {"player": A, "chat": "m3", "text": "nice shot"}},
        )
        await self.server.flush()

    async def listing(self, **query) -> dict:
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/entity-types/chat/entities", **query)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_the_chat_type_has_nothing_to_rank(self):
        detail = (await (await self.as_admin()).get("/api/servers/test1/entity-types/chat")).json()
        # which is what tells the panel not to offer a ranking at all
        self.assertIsNone(detail["main_stat"])
        self.assertEqual(detail["stats"], [])

    async def test_every_row_carries_the_infos_and_the_columns_are_named(self):
        payload = await self.listing()
        self.assertEqual({column["info_key"] for column in payload["infos"]}, {"text", "player"})
        # the player info says which type it points at, so the panel knows whose page to link to
        player_column = next(column for column in payload["infos"] if column["info_key"] == "player")
        self.assertEqual(player_column["entity_type"], "player")

        said = {}
        for row in payload["items"]:
            values = {info["info_key"]: info["value"] for info in row["infos"]}
            said[values["text"]] = values["player"]
        self.assertEqual(said, {"hello everyone": A, "rush B": B, "nice shot": A})

    async def test_who_said_it_comes_before_what_they_said(self):
        # an entity info names the subject of the row: "Alice / hello everyone", never the other way round
        payload = await self.listing()
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["player", "text"])

    async def test_the_sender_is_shown_by_name_and_linked_by_id(self):
        """
        A chat log whose "Sent by" column reads 76561198000000001 is a chat log nobody can use. The row keeps
        the target name - that is the identity, and what a link needs - and carries the name to print beside it.
        """
        payload = await self.listing()
        for row in payload["items"]:
            sender = next(info for info in row["infos"] if info["info_key"] == "player")
            self.assertIn(sender["value"], (A, B))                     # the SteamID, for the link
            self.assertEqual(sender["display"], "Alice" if sender["value"] == A else "Bob")
        # a plain text info has no entity behind it, so nothing to resolve
        text = next(info for info in payload["items"][0]["infos"] if info["info_key"] == "text")
        self.assertIsNone(text["display"])

    async def test_a_message_is_found_by_its_senders_name(self):
        payload = await self.listing(search="Alice")
        self.assertEqual(payload["total"], 2)                          # Alice sent two of the three
        for row in payload["items"]:
            sender = next(info for info in row["infos"] if info["info_key"] == "player")
            self.assertEqual(sender["value"], A)

    async def test_a_message_is_still_found_by_a_steamid(self):
        payload = await self.listing(search=B)
        self.assertEqual(payload["total"], 1)
        sender = next(info for info in payload["items"][0]["infos"] if info["info_key"] == "player")
        self.assertEqual(sender["value"], B)

    async def test_newest_first(self):
        payload = await self.listing()
        texts = [next(i["value"] for i in row["infos"] if i["info_key"] == "text") for row in payload["items"]]
        self.assertEqual(texts[0], "nice shot")            # the last one sent

    async def test_a_message_is_searched_by_its_own_text(self):
        payload = await self.listing(search="rush")
        self.assertEqual(payload["total"], 1)
        values = {info["info_key"]: info["value"] for info in payload["items"][0]["infos"]}
        self.assertEqual(values["text"], "rush B")

    async def test_a_search_that_matches_nothing_is_empty_rather_than_everything(self):
        self.assertEqual((await self.listing(search="nothing like this"))["total"], 0)

    async def test_only_the_messages_one_player_sent(self):
        payload = await self.listing(info="player", info_value=A)
        self.assertEqual(payload["total"], 2)
        for row in payload["items"]:
            values = {info["info_key"]: info["value"] for info in row["infos"]}
            self.assertEqual(values["player"], A)

    async def test_only_the_messages_of_a_player_found_by_name(self):
        """#270: the advanced search's "sent by" takes the name somebody knows, not only the SteamID."""
        payload = await self.listing(info="player", info_value="Alice")
        self.assertEqual(payload["total"], 2)
        for row in payload["items"]:
            values = {info["info_key"]: info["value"] for info in row["infos"]}
            self.assertEqual(values["player"], A)
        # part of a name, any case, like ?search=
        self.assertEqual((await self.listing(info="player", info_value="bo"))["total"], 1)

    async def test_a_sender_nobody_is_called_matches_nothing(self):
        self.assertEqual((await self.listing(info="player", info_value="Nobody"))["total"], 0)

    async def test_a_steamid_is_still_matched_exactly(self):
        payload = await self.listing(info="player", info_value=B)
        self.assertEqual(payload["total"], 1)

    async def test_go_to_message_opens_the_page_of_the_whole_log_that_holds_it(self):
        """#272: a message found by a search, shown among what was said around it."""
        found = (await self.listing(search="rush"))["items"][0]
        def texts(page):
            return [next(i["value"] for i in row["infos"] if i["info_key"] == "text") for row in page["items"]]
        # newest first: "nice shot", "rush B", "hello everyone" - so at one row a page, it is page 2
        page = await self.listing(around=found["id"], limit=1)
        self.assertEqual((page["offset"], page["around"]), (1, found["id"]))
        self.assertEqual(texts(page), ["rush B"])
        page = await self.listing(around=found["id"], limit=2)
        self.assertEqual(page["offset"], 0)
        self.assertIn("rush B", texts(page))
        # oldest first it is still the second
        page = await self.listing(around=found["id"], limit=1, order="asc")
        self.assertEqual((page["offset"], texts(page)), (1, ["rush B"]))
        # and the whole log is listed, not the search
        self.assertEqual((await self.listing(around=found["id"]))["total"], 3)

    async def test_go_to_message_with_a_search_or_a_stranger_is_refused(self):
        admin = await self.as_admin()
        found = (await self.listing(search="rush"))["items"][0]
        response = await admin.get("/api/servers/test1/entity-types/chat/entities", around=found["id"], search="rush")
        self.assertEqual(response.status, 400, response.text)
        response = await admin.get("/api/servers/test1/entity-types/chat/entities", around=987654)
        self.assertEqual(response.status, 404, response.text)

    async def test_an_info_value_without_an_info_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/entity-types/chat/entities", info_value=A)
        self.assertEqual(response.status, 400, response.text)

    async def test_an_unknown_info_is_a_400(self):
        admin = await self.as_admin()
        response = await admin.get("/api/servers/test1/entity-types/chat/entities", info="nonsense",
                                   info_value="x")
        self.assertEqual(response.status, 400, response.text)


class AwardPresentationTests(AwardShowcaseBase):
    """An award's picture, name and description — the only part of one the panel may change."""

    async def test_an_award_can_be_given_a_picture(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/awards/map/best_killer",
                                     {"image": "/img/awards/killer.png", "description": "Most kills that map"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["image"], "/img/awards/killer.png")
        # live: the manager's resolved award carries it, with no restart
        definition = next(d for d in self.pm.awards["map"] if d.award_key == "best_killer")
        self.assertEqual(definition.image, "/img/awards/killer.png")
        # and the wall draws it
        wall = (await self.web.get("/api/servers/test1/awards/showcase")).json()
        entry = next(item for item in wall["items"] if item["award_key"] == "best_killer")
        self.assertEqual(entry["image"], "/img/awards/killer.png")

    async def test_an_empty_image_clears_it(self):
        admin = await self.as_admin()
        await admin.patch("/api/servers/test1/awards/map/best_killer", {"image": "/img/a.png"})
        response = await admin.patch("/api/servers/test1/awards/map/best_killer", {"image": ""})
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(response.json()["image"])
        self.assertIsNone(next(d for d in self.pm.awards["map"] if d.award_key == "best_killer").image)

    async def test_an_unknown_award_is_a_404(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/awards/map/nonsense", {"image": "/img/a.png"})
        self.assertEqual(response.status, 404, response.text)

    async def test_changing_an_award_needs_definitions_manage(self):
        response = await self.web.patch("/api/servers/test1/awards/map/best_killer", {"image": "/img/a.png"})
        self.assertIn(response.status, (401, 403), response.text)


class PeriodAwardWinnerTests(AwardShowcaseBase):
    """
    A period's own page names its winners and shows their faces (#200).

    The page draws the same trophy cards as the awards wall, which need the winner's entity type (their link),
    their display name and their picture. The detail route answered the type and the picture as null for every
    award of a closed period - it never told the serializer what the type ids were - and an open period's
    pending awards were built by hand without a picture at all.
    """

    async def test_a_closed_periods_awards_name_their_winner_and_show_their_face(self):
        period_id = await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})

        detail = (await self.web.get(f"/api/servers/test1/periods/{period_id}")).json()
        self.assertFalse(detail.get("is_open"))
        winners = {award["target_name"]: award for award in detail["awards"]}
        self.assertIn(A, winners, detail["awards"])
        winner = winners[A]
        self.assertEqual(winner["entity_type"], "player")            # without it the card cannot link anywhere
        self.assertEqual(winner["name"], "Alice")                    # the nickname, not the SteamID
        self.assertIn("image", winner)
        self.assertIn("image_fit", winner)

    async def test_an_open_periods_pending_awards_carry_a_picture_too(self):
        await self.play_a_map()                                      # leaves the next map's period open
        detail = (await self.web.get("/api/servers/test1/periods/%d" % self.pm.open["map"].id)).json()
        self.assertTrue(detail["is_open"])
        # the award's own picture as well as the winner's, as a stored award has it
        self.assertTrue(all("award_image" in pending and "description" in pending for pending in detail["pending_awards"]))
        for pending in detail["pending_awards"]:
            self.assertIn("image", pending)
            self.assertIn("image_fit", pending)
            self.assertIsNotNone(pending["name"])

    # Everywhere the page draws a player, it draws their own face (#213). It has two halves and both put a
    # picture beside a name: the trophy cards (`awards`, or `pending_awards` while the period is open) and the
    # per-stat leaderboards (`counters`). The cards got theirs above; the counters never had one - the closed
    # rows were read without the entity's `data`, the live ones were built without a picture, and the panel drew
    # initials whatever came back - so the avatar is checked on every row of both halves, open and closed.
    AVATAR = "https://avatars.steamstatic.com/alice_full.jpg"

    async def give_alice_her_avatar(self):
        admin = await self.as_admin()
        saved = await admin.patch(f"/api/servers/test1/entities/player/{A}", {"image": self.AVATAR})
        self.assertEqual(saved.status, 200, saved.text)

    def assert_faces(self, rows: list[dict]):
        """Alice's rows carry her avatar; the others carry the field, empty, since nobody gave them one."""
        players = [row for row in rows if row["entity_type"] == "player"]
        self.assertIn(A, {row["target_name"] for row in players}, rows)
        for row in players:
            self.assertIn("image_fit", row)
            self.assertEqual(row["image"], self.AVATAR if row["target_name"] == A else None, row)

    async def test_a_closed_periods_counters_and_awards_show_the_players_avatar(self):
        await self.give_alice_her_avatar()
        period_id = await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})

        detail = (await self.web.get(f"/api/servers/test1/periods/{period_id}")).json()
        self.assertFalse(detail.get("is_open"))
        self.assert_faces(detail["counters"])
        self.assert_faces(detail["awards"])

    async def test_an_open_periods_live_counters_and_pending_awards_show_it_too(self):
        await self.give_alice_her_avatar()
        period_id = await self.play_a_map()                          # the map is still being played

        detail = (await self.web.get(f"/api/servers/test1/periods/{period_id}")).json()
        self.assertTrue(detail["is_open"])
        self.assert_faces(detail["counters"])
        self.assert_faces(detail["pending_awards"])

    async def test_the_counters_say_which_type_they_are_of_and_leave_the_server_out(self):
        """Two types with a stat of the same key are told apart, and the server is no row of a ranking of its own."""
        counted = {"type": "int", "initial": 0, "period_tracked": True,
                   "events": {"player_death": {"role": "srv", "increment": 1}}}
        await self.server.apply_schema_bundle({"stats": [
            {"entity_type": "server", "stat_key": key, "display_name": key, "value_config": counted}
            for key in ("kills", "server_only")]})
        period_id = await self.play_a_map()
        url = f"/api/servers/test1/periods/{period_id}"
        for closed in (False, True):
            if closed:
                await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            counters = (await self.web.get(url)).json()["counters"]
            self.assertTrue(counters)
            self.assertNotIn("server", {row["entity_type"] for row in counters})
            for row in counters:
                entity_type = self.server.entity_manager.get_entity_type(code=row["entity_type"])
                self.assertEqual(row["entity_type_name"], entity_type.display_name)
                self.assertEqual(row["value_type"], entity_type.stats[row["stat_key"]].stat_type.value)
            self.assertEqual((await self.web.get(url, stat="server_only")).status, 400)
            asked = (await self.web.get(url, entity_type="server")).json()["counters"]
            self.assertEqual({row["stat_key"] for row in asked}, {"kills", "server_only"})

    async def test_the_best_of_each_stat_leaves_room_for_every_stat(self):
        period_id = await self.play_a_map()
        url = f"/api/servers/test1/periods/{period_id}"
        for closed in (False, True):
            if closed:
                await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            whole = (await self.web.get(url)).json()["counters"]
            best = (await self.web.get(url, per_stat=1)).json()["counters"]
            key = lambda row: (row["entity_type"], row["stat_key"])  # noqa: E731
            self.assertEqual(sorted(map(key, best)), sorted({key(row) for row in whole}))
            for row in best:
                values = [one["value"] for one in whole if key(one) == key(row)]
                self.assertEqual((row["value"], row["stat_count"], row["stat_total"]),
                                 (max(values), len(values), sum(values)))

    async def test_the_scoreboard_has_everybody_who_played(self):
        period_id = await self.play_a_map()
        url = f"/api/servers/test1/periods/{period_id}"
        for closed in (False, True):
            if closed:
                await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            board = (await self.web.get(f"{url}/scoreboard", sort="kills")).json()
            self.assertEqual([row["target_name"] for row in board["items"]], [A, B, C])
            self.assertEqual([row["values"]["kills"] for row in board["items"]], [2, 1, 0])
            self.assertEqual((board["total"], board["best"]["kills"], board["sort"]), (3, 2, "kills"))
            worst = (await self.web.get(f"{url}/scoreboard", sort="kills", order="asc")).json()
            self.assertEqual(worst["items"][0]["target_name"], C)
            detail = (await self.web.get(url)).json()
            self.assertEqual((detail["scope"]["entity_type"], detail["scope"]["name"]), ("map", "ze_a"))
        self.assertEqual((await self.web.get(f"{url}/scoreboard", sort="nope")).status, 400)
        self.assertEqual((await self.web.get("/api/servers/test1/periods/99999/scoreboard")).status, 404)

    async def test_a_map_says_which_periods_are_about_it_and_an_awards_period_has_its_picture(self):
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        about = (await self.web.get("/api/servers/test1/entities/map/ze_a")).json()["scope_kinds"]
        self.assertEqual([one["kind"] for one in about], ["map"])                     # not the day it was played on
        listed = (await self.web.get("/api/servers/test1/periods", kind="map", scope="ze_a")).json()
        self.assertEqual({row["scope_target_name"] for row in listed["items"]}, {"ze_a"})
        self.assertEqual((await self.web.get(f"/api/servers/test1/entities/player/{A}")).json()["scope_kinds"], [])
        given = (await self.web.get("/api/servers/test1/awards/periods", kind="map")).json()["items"][0]
        self.assertEqual((given["scope"]["entity_type"], given["scope"]["target_name"]), ("map", "ze_a"))

    async def test_the_scoreboard_leaves_out_who_hid_their_rank(self):
        period_id = await self.play_a_map()
        alice = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        alice.hide_rank = True
        self.repo.players[alice.id]["hide_rank"] = True
        url = f"/api/servers/test1/periods/{period_id}/scoreboard"
        for closed in (False, True):
            if closed:
                await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            self.assertNotIn(A, [row["target_name"] for row in (await self.web.get(url)).json()["items"]])

    async def _leave_and_forget(self, unique_id):
        """A player leaves the map that is still being played, and the flush drops them from the cache."""
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                         "player": {"unique_id": unique_id}}})
        players = self.server.entity_manager.player_entity_type
        for entity in list(players.entities.values()):
            entity.last_used -= OFFLINE_PLAYER_TTL_SECONDS + 1
        await self.server.flush()
        await self.server.flush()          # the first writes what they owe, the second evicts them
        self.assertNotIn(unique_id, players.entities)

    async def test_a_running_period_names_the_players_who_already_left(self):
        """
        #223: the page of a map still being played read its rows out of memory alone, and an offline player is
        not in memory - so everyone who left mid-map was their SteamID with no face, on the one page where the
        people who just left are exactly who the page is about.
        """
        await self.give_alice_her_avatar()
        period_id = await self.play_a_map()
        await self._leave_and_forget(A)

        detail = (await self.web.get(f"/api/servers/test1/periods/{period_id}")).json()
        self.assertTrue(detail["is_open"])
        self.assert_faces(detail["counters"])
        self.assert_faces(detail["pending_awards"])
        alice = next(row for row in detail["counters"] if row["target_name"] == A)
        self.assertEqual(alice["name"], "Alice")
        self.assertEqual(next(row for row in detail["pending_awards"] if row["target_name"] == A)["name"], "Alice")

    async def test_a_type_default_stands_in_for_a_player_without_one(self):
        """Like every listing: a player with no picture of their own gets the player type's default."""
        player_type = self.server.entity_manager.player_entity_type
        player_type.data["image"] = "/images/players/unknown.png"
        period_id = await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})

        detail = (await self.web.get(f"/api/servers/test1/periods/{period_id}")).json()
        players = [row for row in detail["counters"] if row["entity_type"] == "player"]
        self.assertTrue(players, detail["counters"])
        self.assertTrue(all(row["image"] == "/images/players/unknown.png" for row in players), players)


class AwardHistoryTests(AwardShowcaseBase):
    """
    The wall shows who holds each award *and* who held it before. "Who holds it" alone says nothing about
    whether the same name keeps winning, which is what people scroll an award for.
    """

    async def test_the_wall_can_carry_the_last_few_periods(self):
        first = await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        second = await self.play_a_map("ze_b", kills=((B, C), (B, C), (A, C)))
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_b"}})

        payload = (await self.web.get("/api/servers/test1/awards/showcase", history=5)).json()
        self.assertEqual(payload["history"], 5)
        entry = next(item for item in payload["items"] if item["award_key"] == "best_killer")
        # newest first: Bob took the second map, Alice the first
        self.assertEqual([group["period_id"] for group in entry["history"]], [second, first])
        self.assertEqual(entry["history"][0]["winners"][0]["target_name"], B)
        self.assertEqual(entry["history"][1]["winners"][0]["target_name"], A)
        # and the holder is still the newest period's winner, on its own
        self.assertEqual(entry["winners"], entry["history"][0]["winners"])

    async def test_without_history_only_the_current_period_comes_back(self):
        await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.play_a_map("ze_b")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_b"}})

        payload = (await self.web.get("/api/servers/test1/awards/showcase")).json()
        self.assertEqual(payload["history"], 1)
        entry = next(item for item in payload["items"] if item["award_key"] == "best_killer")
        self.assertEqual(len(entry["history"]), 1)        # unchanged for a caller that never asked

    async def test_the_history_is_capped(self):
        response = await self.web.get("/api/servers/test1/awards/showcase", history=999)
        self.assertEqual(response.status, 422, response.text)


class AwardLogFilterTests(AwardShowcaseBase):
    """
    The award log's filters. They are SQL, so `total` and the pager follow them - a page the browser then sieves
    would report a count that disagrees with what it shows.
    """

    async def test_the_log_carries_what_there_is_to_filter_by(self):
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        payload = (await self.web.get("/api/servers/test1/awards")).json()
        self.assertTrue(payload["items"])
        # the controls the page builds itself from: the awards, the kinds that define one, the maps won on
        self.assertIn("best_killer", {entry["award_key"] for entry in payload["definitions"]})
        self.assertIn("map", {entry["kind"] for entry in payload["period_kinds"]})
        self.assertIn("ze_a", {entry["target_name"] for entry in payload["scopes"]})
        # not every award is won by a player: the row says whose page to link to
        self.assertTrue(all("entity_type" in row for row in payload["items"]))

    async def test_each_filter_narrows_the_total_too(self):
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        everything = (await self.web.get("/api/servers/test1/awards")).json()

        first = (await self.web.get("/api/servers/test1/awards", rank=1)).json()
        self.assertTrue(first["items"])
        self.assertTrue(all(row["rank"] == 1 for row in first["items"]))
        self.assertEqual(first["total"], len(first["items"]))
        self.assertLess(first["total"], everything["total"])            # the runners-up are gone

        on_map = (await self.web.get("/api/servers/test1/awards", scope="ze_a")).json()
        self.assertEqual(on_map["total"], everything["total"])          # everything was won there
        self.assertEqual((await self.web.get("/api/servers/test1/awards", scope="ze_nowhere")).json()["total"], 0)

        by_kind = (await self.web.get("/api/servers/test1/awards", period_kind="map")).json()
        self.assertEqual(by_kind["total"], everything["total"])
        self.assertEqual((await self.web.get("/api/servers/test1/awards", period_kind="week")).json()["total"], 0)

    async def test_a_winner_is_found_by_name_or_steamid(self):
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        by_name = (await self.web.get("/api/servers/test1/awards", winner="Alice")).json()
        self.assertTrue(by_name["items"])
        self.assertTrue(all(row["target_name"] == A for row in by_name["items"]))
        by_id = (await self.web.get("/api/servers/test1/awards", winner=A)).json()
        self.assertEqual(by_id["total"], by_name["total"])
        self.assertEqual((await self.web.get("/api/servers/test1/awards", winner="nobody")).json()["total"], 0)


class WebsiteSettingsTests(WebBase):
    """
    `Website.*` is the one family of settings read on every request rather than at startup, so a notice or a
    theme is live the moment it is saved. Reading is public; writing needs settings.manage.
    """

    async def test_a_visitor_gets_the_defaults(self):
        response = await self.web.get("/api/website")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["title"], "PulseStats")
        self.assertEqual(payload["theme"], "pulse")        # the shipped default theme
        self.assertEqual(payload["message"], "")

    async def test_saving_is_live_for_the_next_visitor(self):
        admin = await self.as_admin()
        saved = await admin.put("/api/website", {"title": "ZE Stats", "message": "Back on Monday",
                                                 "message_tone": "warn"})
        self.assertEqual(saved.status, 200, saved.text)
        # a fresh anonymous client, no restart in between
        visitor = WebClient(self.app)
        payload = (await visitor.get("/api/website")).json()
        self.assertEqual(payload["title"], "ZE Stats")
        self.assertEqual(payload["message"], "Back on Monday")
        self.assertEqual(payload["message_tone"], "warn")

    async def test_the_logo_and_the_tab_icon_are_part_of_it(self):
        admin = await self.as_admin()
        saved = await admin.put("/api/website", {"logo": "/images/logo.png", "icon": "favicon.png"})
        self.assertEqual(saved.status, 200, saved.text)
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual(payload["logo"], "/images/logo.png")
        self.assertEqual(payload["icon"], "favicon.png")       # the panel resolves a bare path from the root

    async def test_a_bad_accent_is_refused(self):
        admin = await self.as_admin()
        response = await admin.put("/api/website", {"accent": "blue"})
        self.assertEqual(response.status, 400, response.text)

    async def test_an_empty_accent_is_allowed(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {"accent": ""})).status, 200)

    async def test_the_games_page_folds_its_servers_only_when_asked(self):
        self.assertIs((await self.web.get("/api/website")).json()["fold_game_servers"], False)
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {"fold_game_servers": True})).status, 200)
        self.assertIs((await WebClient(self.app).get("/api/website")).json()["fold_game_servers"], True)

    async def test_the_operator_arranges_the_sections_of_the_pages(self):
        """Website.PageSections: the order of the dashboard's and a server page's sections, each shown/folded/hidden."""
        self.assertEqual((await self.web.get("/api/website")).json()["page_sections"], {})     # the panel's defaults
        admin = await self.as_admin()
        sections = {"dashboard": [{"id": "servers", "mode": "shown"}, {"id": "today", "mode": "folded"}],
                    "server": [{"id": "online", "mode": "shown"}, {"id": "totals", "mode": "hidden"}]}
        saved = await admin.put("/api/website", {"page_sections": sections})
        self.assertEqual(saved.status, 200, saved.text)
        self.assertEqual((await WebClient(self.app).get("/api/website")).json()["page_sections"], sections)
        for bad in ({"other": []}, {"server": [{"id": "online", "mode": "sideways"}]},
                    {"server": [{"id": "online", "mode": "shown"}, {"id": "online", "mode": "hidden"}]}):
            with self.subTest(bad=bad):
                self.assertEqual((await admin.put("/api/website", {"page_sections": bad})).status, 400)

    async def test_a_bad_theme_is_refused(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {"theme": "neon"})).status, 422)

    async def test_every_panel_theme_can_be_the_default(self):
        """The themes the panel ships (#217): each one is a default an operator may pick, and so is system."""
        admin = await self.as_admin()
        for theme in (*WEBSITE_THEMES, "system"):
            with self.subTest(theme=theme):
                saved = await admin.put("/api/website", {"theme": theme})
                self.assertEqual(saved.status, 200, saved.text)
                self.assertEqual((await WebClient(self.app).get("/api/website")).json()["theme"], theme)

    async def test_a_theme_is_not_forced_until_the_operator_says_so(self):
        payload = (await self.web.get("/api/website")).json()
        self.assertIs(payload["theme_forced"], False)

    async def test_a_forced_theme_is_what_every_visitor_is_told(self):
        """
        Forcing is a flag beside the default, not a second theme: the panel hides the visitor's picker and
        ignores their stored choice when it reads `theme_forced`, so a visitor who is not signed in has to get it.
        """
        admin = await self.as_admin()
        saved = await admin.put("/api/website", {"theme": "sandstone", "theme_forced": True})
        self.assertEqual(saved.status, 200, saved.text)
        self.assertIn("Website.ThemeForced", saved.json()["changed"])
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual((payload["theme"], payload["theme_forced"]), ("sandstone", True))
        # and turning it off leaves the default where it was
        await admin.put("/api/website", {"theme_forced": False})
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual((payload["theme"], payload["theme_forced"]), ("sandstone", False))

    async def test_forcing_needs_a_yes_or_a_no(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {"theme_forced": "please"})).status, 422)

    async def test_a_stored_theme_the_panel_no_longer_has_reads_as_system(self):
        """
        A row the API did not write - by hand, or kept from a panel that had a theme this one dropped - must not
        reach the panel as an id the stylesheet has no block for, and forcing it would force nothing.
        """
        self.web_repo.update_setting("Website.Theme", "neon")
        self.web_repo.update_setting("Website.ThemeForced", True)
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual((payload["theme"], payload["theme_forced"]), ("system", False))

    async def test_writing_needs_the_permission(self):
        viewer = await self.as_role("Viewer")
        self.assertEqual((await viewer.put("/api/website", {"title": "Mine"})).status, 403)

    async def test_nothing_to_change_is_a_400(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {})).status, 400)


class ChartPerPlayerTests(WebBase):
    """A history chart has to answer for every player, not only the one who happens to be cached."""

    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map")]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend(dict(entry) for entry in self.PERIOD_TYPES)
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        # both of them do something, so both have period counters
        await self.game_client.push_events(death(1, A, B), death(2, B, A))
        await self.game_client.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        await self.server.flush()

    async def test_both_players_have_a_history(self):
        for target in (A, B):
            response = await self.web.get(f"/api/servers/test1/charts/entities/player/{target}")
            self.assertEqual(response.status, 200, f"{target}: {response.text}")
            series = {entry["stat_key"]: entry for entry in response.json()["series"]}
            drawn = {key: entry["points"] for key, entry in series.items() if entry["points"]}
            self.assertTrue(drawn, f"{target} has no points at all: {response.text}")

    async def test_a_player_who_is_not_cached_still_has_one(self):
        # the one real difference between "my own player" and everyone else: mine is in memory, theirs is not
        await self.server.flush()
        self.server.entity_manager.player_entity_type.entities.clear()
        response = await self.web.get(f"/api/servers/test1/charts/entities/player/{B}")
        self.assertEqual(response.status, 200, response.text)
        series = {entry["stat_key"]: entry["points"] for entry in response.json()["series"]}
        self.assertTrue(any(points for points in series.values()), response.text)

    async def test_the_kind_follows_where_this_entity_has_rows(self):
        """
        A server defines several period kinds; a given player may only ever have been counted under one. The
        chart picks the kind that has their rows rather than the server's finest kind, which is what made a
        profile draw empty charts for everybody but the player whose history happened to sit under it.
        """
        player_type = self.server.entity_manager.player_entity_type
        entity_id = self.repo.entities[(player_type.id, A)]
        kills = player_type.stats["kills"]

        # their history sits under a kind that is not the finest one the server defines
        self.repo.period_types.append(period_type("week"))
        self.server.period_manager.load()
        week = self.repo.insert_period(1, "week", None, utcnow())
        self.repo.periods[week]["ended_at"] = utcnow()
        self.repo.period_stats[(week, entity_id, kills.id)] = 7.0

        payload = (await self.web.get(f"/api/servers/test1/charts/entities/player/{A}")).json()
        self.assertIn(payload["kind"], payload["available_kinds"])
        self.assertTrue(any(entry["points"] for entry in payload["series"]), payload)


class ImageUploadTests(WebBase):
    """Uploading a picture instead of hosting it somewhere (#170)."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.images = tempfile.mkdtemp()
        self.context.settings["ImagesPath"] = self.images
        await self.as_admin()

    async def upload(self, name, payload, prefix=""):
        import base64
        return await self.web.post("/api/images-manage/upload",
                                   {"name": name, "data": prefix + base64.b64encode(payload).decode()})

    async def test_a_png_lands_in_uploads_and_answers_the_path_to_paste(self):
        response = await self.upload("ak47.png", self.PNG)
        self.assertEqual(response.status, 201, response.text)
        body = response.json()
        self.assertEqual(body["path"], "/api/images-manage/uploads/ak47.png".replace("-manage", ""))
        self.assertEqual((Path(self.images) / "uploads" / "ak47.png").read_bytes(), self.PNG)

    async def test_a_data_url_is_accepted_because_that_is_what_the_browser_gives(self):
        response = await self.upload("x.png", self.PNG, prefix="data:image/png;base64,")
        self.assertEqual(response.status, 201, response.text)

    async def test_a_file_that_is_not_what_it_claims_is_refused(self):
        response = await self.upload("evil.png", b"GIF89a-not-a-png")
        self.assertEqual(response.status, 400)
        self.assertIn("not really", response.text)

    async def test_an_svg_with_a_script_is_refused(self):
        bad = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        response = await self.upload("x.svg", bad)
        self.assertEqual(response.status, 400)
        self.assertIn("script", response.text)
        # and one with an event handler, which is the same problem without the tag
        handler = b'<svg xmlns="http://www.w3.org/2000/svg"><rect onload="alert(1)"/></svg>'
        self.assertEqual((await self.upload("y.svg", handler)).status, 400)

    async def test_a_plain_svg_is_accepted(self):
        good = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8"/></svg>'
        self.assertEqual((await self.upload("ok.svg", good)).status, 201)

    async def test_a_script_is_refused_however_it_is_spelled(self):
        """Every one of these got past the old byte pattern, and each one runs in a browser."""
        svg = 'xmlns="http://www.w3.org/2000/svg"'
        payloads = {
            "prefixed": f'<svg {svg} xmlns:s="http://www.w3.org/2000/svg"><s:script>alert(1)</s:script></svg>',
            "xhtml": f'<svg {svg} xmlns:h="http://www.w3.org/1999/xhtml"><h:script>alert(1)</h:script></svg>',
            "entity": '<!DOCTYPE svg [<!ENTITY e "&#60;script&#62;alert(1)&#60;/script&#62;">]>'
                      f'<svg {svg}>&e;</svg>',
            "encoded href": f'<svg {svg}><a href="&#106;avascript:alert(1)"><rect width="1" height="1"/></a></svg>',
            "xlink href": f'<svg {svg} xmlns:x="http://www.w3.org/1999/xlink">'
                          '<a x:href=" java\tscript:alert(1)"><rect width="1" height="1"/></a></svg>',
            "handler": f'<svg {svg}><rect width="1" height="1" ONLOAD = "alert(1)"/></svg>',
            "namespaced handler": f'<svg {svg} xmlns:e="http://www.w3.org/2001/xml-events">'
                                  '<rect e:onclick="alert(1)"/></svg>',
            "animation": f'<svg {svg}><a href="#x"><set attributeName="href" to="javascript:alert(1)"/></a></svg>',
            "foreign object": f'<svg {svg}><foreignObject><div xmlns="http://www.w3.org/1999/xhtml"/>'
                              '</foreignObject></svg>',
            "remote picture": f'<svg {svg}><image href="https://tracker.example/a.png"/></svg>',
            "stylesheet": f'<?xml-stylesheet href="x.xsl" type="text/xsl"?><svg {svg}/>',
            "not xml": f'<svg {svg}><rect></svg>',
        }
        for label, payload in payloads.items():
            with self.subTest(label):
                response = await self.upload(f"{label.replace(' ', '-')}.svg", payload.encode())
                self.assertEqual(response.status, 400, response.text)
        self.assertFalse(any((Path(self.images) / "uploads").glob("*.svg")), "a refused SVG was written")

    async def test_the_shipped_svgs_and_an_editor_s_drawing_are_accepted(self):
        """The check is a list of what is allowed: every SVG the repository ships has to stay on it."""
        shipped = sorted((Path(__file__).resolve().parent.parent / "pulsestats_images").rglob("*.svg"))  # noqa: ASYNC240
        self.assertTrue(shipped)
        for one in shipped:
            with self.subTest(str(one)):
                response = await self.upload(one.name, one.read_bytes())
                self.assertEqual(response.status, 201, response.text)
        inkscape = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
                    b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
                    b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
                    b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                    b'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
                    b'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
                    b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" viewBox="0 0 8 8">'
                    b'<sodipodi:namedview inkscape:zoom="1"/><metadata><rdf:RDF/></metadata>'
                    b'<defs><linearGradient id="g"><stop offset="0"/></linearGradient></defs>'
                    b'<g inkscape:label="Layer 1" style="fill:url(#g)"><use xlink:href="#g"/>'
                    b'<image href="data:image/png;base64,iVBORw0KGgo="/></g></svg>')
        self.assertEqual((await self.upload("inkscape.svg", inkscape)).status, 201)

    async def test_an_extension_that_is_not_a_picture_is_refused(self):
        self.assertEqual((await self.upload("rules.json", b"{}")).status, 400)

    async def test_a_name_cannot_walk_out_of_the_folder(self):
        response = await self.upload("../../escaped.png", self.PNG)
        self.assertEqual(response.status, 201, response.text)
        self.assertTrue((Path(self.images) / "uploads" / "escaped.png").is_file())
        self.assertFalse((Path(self.images).parent / "escaped.png").is_file())

    async def test_a_second_file_of_the_same_name_does_not_replace_the_first(self):
        await self.upload("same.png", self.PNG)
        second = await self.upload("same.png", self.PNG + b"\x01")
        self.assertEqual(second.json()["name"], "same-2.png")

    async def test_listing_and_deleting(self):
        await self.upload("one.png", self.PNG)
        items = (await self.web.get("/api/images-manage/uploads")).json()["items"]
        self.assertEqual([item["name"] for item in items], ["one.png"])
        self.assertEqual((await self.web.delete("/api/images-manage/uploads/one.png")).status, 200)
        self.assertEqual((await self.web.get("/api/images-manage/uploads")).json()["items"], [])
        self.assertEqual((await self.web.delete("/api/images-manage/uploads/one.png")).status, 404)

    async def test_deleting_cannot_reach_outside_uploads(self):
        victim = Path(self.images) / "precious.png"
        victim.write_bytes(self.PNG)
        response = await self.web.delete("/api/images-manage/uploads/..%2Fprecious.png")
        self.assertIn(response.status, (400, 404))
        self.assertTrue(victim.is_file(), "a file outside uploads/ was deleted")

    async def test_the_site_s_own_logo_can_be_uploaded_by_whoever_may_change_it(self):
        """The website's logo is a `Website.*` setting, so settings.manage is the role that must be able to
        put the file somewhere - it would have been a 403 (#196)."""
        import base64
        role = self.web_repo.get_role_by_name("Viewer")
        self.web_repo.update_role(int(role["id"]), permissions=["panel.view", "settings.view", "settings.manage"])
        client = await self.as_role("Viewer", username="webmaster")
        response = await client.post("/api/images-manage/upload",
                                     {"name": "logo.png", "data": base64.b64encode(self.PNG).decode()})
        self.assertEqual(response.status, 201, response.text)

    async def test_it_needs_the_permission(self):
        self.web.logout()
        self.assertIn((await self.web.get("/api/images-manage/uploads")).status, (401, 403))
        viewer = await self.as_role("Viewer")
        self.assertIn((await viewer.get("/api/images-manage/uploads")).status, (401, 403))

    async def test_a_jpeg_as_the_cropper_produces_it_is_accepted(self):
        """
        The crop dialog hands back a canvas export, which for a screenshot is a JPEG whatever the original was
        - so the name it sends carries .jpg and the bytes are a JPEG (#196). Both halves have to line up: the
        endpoint checks a file is really what its extension claims.
        """
        jpeg = bytes([0xFF, 0xD8, 0xFF]) + bytes(64)
        response = await self.upload("ze_bathroom-crop.jpg", jpeg, prefix="data:image/jpeg;base64,")
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual((Path(self.images) / "uploads" / "ze_bathroom-crop.jpg").read_bytes(), jpeg)

    async def test_a_crop_whose_name_does_not_match_its_bytes_is_still_refused(self):
        # the cropper picks the extension from the format it encoded; a mismatch means a bug there, not a file
        # the endpoint should trust
        response = await self.upload("ze_bathroom-crop.png", bytes([0xFF, 0xD8, 0xFF]) + bytes(64))
        self.assertEqual(response.status, 400)
        self.assertIn("not really", response.text)

    async def test_anybody_who_manages_something_with_a_picture_may_upload(self):
        # a picture lands on a server banner as readily as on a weapon: entities.manage is not the only key
        import base64
        manager = await self.as_role("Manager", username="manager")
        response = await manager.post("/api/images-manage/upload",
                                      {"name": "banner.png", "data": base64.b64encode(self.PNG).decode()})
        self.assertEqual(response.status, 201, response.text)

    async def test_no_images_folder_configured_says_so(self):
        self.context.settings["ImagesPath"] = ""
        self.assertEqual((await self.upload("x.png", self.PNG)).status, 409)


class ServerConfigCopyTests(WebBase):
    """Copying one server's config overrides onto another (#170)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        created = await self.admin.post("/api/servers", {"game": "css", "name": "CS:S #2", "short_name": "test2",
                                                         "ip": "203.0.113.20", "port": 27016})
        self.assertEqual(created.status, 201, created.text)
        self.other = self.handler.server_manager.servers[created.json()["id"]]

    async def copy(self, **body):
        return await self.admin.post("/api/servers/test2/config/copy", {"source": "test1", **body})

    async def test_it_copies_the_overrides_and_applies_them_to_the_running_server(self):
        self.assertEqual((await self.admin.put("/api/servers/test1/config",
                                               {"values": {"MinPlayers": 4}})).status, 200)
        response = await self.copy()
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["copied"]["MinPlayers"], 4)
        rows = {row["config_key"]: row["config_value"]
                for row in self.web_repo.server_config_rows(self.other.id)}
        self.assertEqual(rows["MinPlayers"], 4)
        self.assertEqual(self.other.config.get("MinPlayers"), 4)

    async def test_a_key_this_server_already_set_is_left_alone_unless_overwrite(self):
        await self.admin.put("/api/servers/test1/config", {"values": {"MinPlayers": 4}})
        await self.admin.put("/api/servers/test2/config", {"values": {"MinPlayers": 9}})

        kept = await self.copy()
        self.assertIn("MinPlayers", kept.json()["skipped"])
        self.assertNotIn("MinPlayers", kept.json()["copied"])
        self.assertEqual(self.other.config.get("MinPlayers"), 9)

        forced = await self.copy(overwrite=True)
        self.assertEqual(forced.json()["copied"]["MinPlayers"], 4)
        self.assertEqual(forced.json()["skipped"], [])
        self.assertEqual(self.other.config.get("MinPlayers"), 4)

    async def test_a_source_with_nothing_of_its_own_says_so(self):
        # test2 was just created: it has no overrides, so there is nothing to copy FROM it
        response = await self.admin.post("/api/servers/test1/config/copy", {"source": "test2"})
        self.assertEqual(response.status, 409, response.text)

    async def test_copying_from_itself_or_from_nowhere_is_refused(self):
        await self.admin.put("/api/servers/test1/config", {"values": {"MinPlayers": 4}})
        self.assertEqual((await self.admin.post("/api/servers/test1/config/copy",
                                                {"source": "test1"})).status, 400)
        self.assertEqual((await self.copy(source="nope")).status, 404)

    async def test_it_needs_servers_manage(self):
        viewer = await self.as_role("Viewer")
        self.assertIn((await viewer.post("/api/servers/test2/config/copy", {"source": "test1"})).status, (401, 403))


class ApplyPackTests(WebBase):
    """Loading a game pack from games/ into a server, from the panel (#170)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()

    async def test_the_packs_in_games_are_listed_with_what_they_hold(self):
        response = await self.admin.get("/api/servers/test1/packs")
        self.assertEqual(response.status, 200, response.text)
        items = {item["pack"]: item for item in response.json()["items"]}
        self.assertIn("css_default.json", items)
        # the packs that ship here carry no `game` key, so the picker names them after the file
        self.assertEqual(items["css_default.json"]["display_name"], "Css default")
        self.assertTrue(items["css_default.json"]["counts"]["entity_types"])
        self.assertTrue(items["css_default.json"]["counts"]["entities"])

    async def test_applying_a_pack_registers_its_schema_periods_awards_and_entities(self):
        response = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(response.status, 200, response.text)
        body = response.json()
        self.assertEqual(body["errors"], [])
        self.assertTrue(body["counts"]["entity_types"])
        self.assertTrue(body["counts"]["period_types"])
        self.assertTrue(body["counts"]["awards"])
        self.assertIsNotNone(self.server.entity_manager.get_entity_type(code="weapon"))

    async def test_applying_it_twice_does_what_applying_it_once_did(self):
        first = (await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})).json()
        second = (await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})).json()
        self.assertEqual(second["errors"], [])
        self.assertEqual(second["counts"], first["counts"])

    async def test_the_packs_server_config_becomes_the_games_defaults(self):
        """The values the pack's rules read (config.SkillMode...) reach the server: before, every skill rule failed."""
        # the test server starts with overrides of its own (IntegrationBase): drop them to see the game's layer
        self.repo.server_config[self.server.id] = {}
        self.server.config.set_overrides({})
        body = (await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})).json()
        self.assertEqual(body["errors"], [])
        self.assertTrue(body["counts"]["server_config"])
        game_id = self.server.game.id
        # whatever the pack ships (ab172cb moved it from 4 to 0): the point is that it arrives, not its value
        shipped = load_pack("css_default.json")["server_config"]["SkillMode"]
        self.assertEqual(self.repo.game_config_defaults[game_id]["SkillMode"], shipped)
        self.assertEqual(self.server.config.get("SkillMode"), shipped)
        self.assertEqual(self.server.config.to_context()["ChatTag"], "{green}[PulseStats]{default}")
        # stored for the game, not as an override of this server
        self.assertEqual(self.repo.server_config[self.server.id], {})
        config = (await self.admin.get("/api/servers/test1/config")).json()
        sources = {item["key"]: item["source"] for item in config["items"]}
        self.assertEqual(sources["SkillMode"], "game")

    async def test_each_config_key_says_what_it_is_for(self):
        """#499: the pack's descriptions, a plugin's, and the daemon's own for its switches."""
        self.server.config.add_definition("mine.knob", 1, "A knob of my plugin.")
        await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        shipped = load_pack("css_default.json")["server_config_descriptions"]
        self.assertEqual(self.repo.game_config_descriptions[self.server.game.id]["SkillMode"], shipped["SkillMode"])
        config = (await self.admin.get("/api/servers/test1/config")).json()
        described = {item["key"]: item["description"] for item in config["items"]}
        self.assertEqual(described["SkillMode"], shipped["SkillMode"])
        self.assertEqual(described["mine.knob"], "A knob of my plugin.")
        self.assertEqual(described["MinPlayers"], Config.DESCRIPTIONS["ServerConfig_Default.MinPlayers"])

    async def test_the_games_config_descriptions_are_read_when_the_server_connects(self):
        self.repo.game_config_defaults[self.server.game.id] = {"SkillMaxChange": 30}
        self.repo.game_config_descriptions[self.server.game.id] = {"SkillMaxChange": "The most a kill gives."}
        await self.client()
        self.assertEqual(self.server.config.description_of("SkillMaxChange"), "The most a kill gives.")

    async def test_a_key_added_from_the_panel_says_what_it_is_for(self):
        put = await self.admin.put("/api/servers/test1/config",
                                   {"values": {"mine.boss_points": 5},
                                    "descriptions": {"mine.boss_points": "  Points for the boss: 0 turns it off.  "}})
        self.assertEqual(put.status, 200, put.text)
        self.assertEqual(self.repo.server_config_descriptions[self.server.id]["mine.boss_points"],
                         "Points for the boss: 0 turns it off.")
        described = {item["key"]: item["description"]
                     for item in (await self.admin.get("/api/servers/test1/config")).json()["items"]}
        self.assertEqual(described["mine.boss_points"], "Points for the boss: 0 turns it off.")
        # read again when the server connects
        self.server.config.set_overrides({})
        await self.client()
        self.assertEqual(self.server.config.description_of("mine.boss_points"), "Points for the boss: 0 turns it off.")
        # changed alone, then cleared
        await self.admin.put("/api/servers/test1/config", {"descriptions": {"mine.boss_points": "Boss points."}})
        self.assertEqual(self.server.config.description_of("mine.boss_points"), "Boss points.")
        await self.admin.put("/api/servers/test1/config", {"descriptions": {"mine.boss_points": None}})
        self.assertIsNone(self.server.config.description_of("mine.boss_points"))
        self.assertNotIn("mine.boss_points", self.repo.server_config_descriptions[self.server.id])

    async def test_only_a_key_of_the_servers_own_can_be_described(self):
        response = await self.admin.put("/api/servers/test1/config", {"descriptions": {"nobody.has_it": "x"}})
        self.assertEqual(response.status, 400, response.text)
        too_long = await self.admin.put("/api/servers/test1/config",
                                        {"values": {"mine.knob": 1}, "descriptions": {"mine.knob": "x" * 256}})
        self.assertEqual(too_long.status, 400, too_long.text)
        self.assertNotIn("mine.knob", self.repo.server_config.get(self.server.id, {}))

    async def test_removing_a_key_drops_its_description(self):
        await self.admin.put("/api/servers/test1/config",
                             {"values": {"mine.knob": 1}, "descriptions": {"mine.knob": "A knob."}})
        await self.admin.put("/api/servers/test1/config", {"values": {"mine.knob": None}})
        self.assertIsNone(self.server.config.description_of("mine.knob"))
        self.assertNotIn("mine.knob", self.repo.server_config_descriptions.get(self.server.id, {}))

    async def test_a_game_whose_pack_came_without_descriptions_gets_the_shipped_ones(self):
        """A pack applied before #499 stored no descriptions: SkillMode still says what each value does."""
        self.repo.game_config_defaults[self.server.game.id] = {"SkillMode": 0}
        self.repo.game_config_descriptions[self.server.game.id] = {}
        await self.client()
        shipped = load_pack("css_default.json")["server_config_descriptions"]["SkillMode"]
        config = (await self.admin.get("/api/servers/test1/config")).json()
        described = {item["key"]: item["description"] for item in config["items"]}
        self.assertEqual(described["SkillMode"], shipped)
        self.assertIn("SkillMode", self.server.config.pack_descriptions())

    async def test_a_server_override_still_wins_over_the_games_default(self):
        await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        response = await self.admin.put("/api/servers/test1/config", {"values": {"SkillMode": 2}})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(self.server.config.get("SkillMode"), 2)

    async def test_the_games_defaults_are_read_again_when_the_server_connects(self):
        self.repo.server_config[self.server.id] = {}
        self.repo.game_config_defaults[self.server.game.id] = {"SkillMaxChange": 30}
        await self.client()
        self.assertEqual(self.server.config.get("SkillMaxChange"), 30)

    async def test_an_entity_keeps_a_picture_somebody_set_by_hand(self):
        await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        weapon = self.server.entity_manager.get_entity_type(code="weapon")
        entity = await self.server.entity_manager.get_or_create_entity(weapon, "ak47")
        entity.data = {**entity.data, "image": "/api/images/uploads/mine.png"}
        await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(entity.data["image"], "/api/images/uploads/mine.png")

    async def test_a_pack_that_is_not_there_or_is_not_a_pack_is_refused(self):
        self.assertEqual((await self.admin.post("/api/servers/test1/apply-pack",
                                                {"pack": "nothing.json"})).status, 404)
        self.assertEqual((await self.admin.post("/api/servers/test1/apply-pack",
                                                {"pack": "schema.sql"})).status, 400)

    async def test_the_bare_name_the_list_shows_is_the_same_pack(self):
        """{"pack": "css_default"} - how a script names it - used to be a 400 (only css_default.json worked)."""
        response = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["errors"], [])
        self.assertEqual((await self.admin.post("/api/servers/test1/apply-pack",
                                                {"pack": "nothing"})).status, 404)

    async def test_a_pack_name_cannot_read_a_file_outside_games(self):
        response = await self.admin.post("/api/servers/test1/apply-pack",
                                         {"pack": "../tools/clone_defaults.json"})
        self.assertEqual(response.status, 404)

    async def test_it_needs_definitions_manage(self):
        viewer = await self.as_role("Viewer")
        self.assertIn((await viewer.post("/api/servers/test1/apply-pack",
                                         {"pack": "css_default.json"})).status, (401, 403))


class FavouritesAndCategoriesFromThePanelTests(WebBase):
    """
    Deciding what a profile's favourites are, and what a stat is about, from the panel (#199).

    Both have been the daemon's for a while and neither had a form: `data.favourites` could only be written by
    replacing a type's whole `data` object in the JSON tab, and `value_config.category` only through the rule
    editor's JSON. These are the writes the two new editors make - what matters is that the running daemon
    changes, not that a row was stored, because a favourite is computed on every read from the live definitions.
    """

    def players(self):
        return self.server.entity_manager.player_entity_type

    async def patch_type(self, data: dict, code: str = "player"):
        admin = await self.as_admin()
        return await admin.patch(f"/api/servers/test1/entity-types/{code}", {"data": data})

    # ---- how the favourites are counted ------------------------------------------------------
    async def test_the_favourites_of_a_type_can_be_rewritten(self):
        players = self.players()
        before = [spec.key for spec in players.favourite_specs or []]
        self.assertIn("weapon", before)                      # the shipped pack declares them

        data = {**players.data, "favourites": {
            "gun": {"group": "weapon", "display_name": "Weapon of choice"},
            "side": {"group": "playtime", "score": {"ct_time": 1, "t_time": 2}},
        }}
        response = await self.patch_type(data)
        self.assertEqual(response.status, 200, response.text)

        specs = {spec.key: spec for spec in self.players().favourite_specs}
        self.assertEqual(list(specs), ["gun", "side"])        # in the order they were written
        self.assertEqual(specs["gun"].display_name, "Weapon of choice")
        self.assertEqual(specs["side"].score, {"ct_time": 1.0, "t_time": 2.0})

    async def test_removing_them_goes_back_to_every_group(self):
        """No favourites declared is not 'no favourites': it is the default, every category group."""
        data = {key: value for key, value in self.players().data.items() if key != "favourites"}
        response = await self.patch_type(data)
        self.assertEqual(response.status, 200, response.text)
        self.assertIsNone(self.players().favourite_specs)

    async def test_saving_them_leaves_the_rest_of_the_type_as_it_is(self):
        """The editor sends the favourites alone: the whole `data` as its page read it undid what was saved since."""
        admin = await self.as_admin()
        path = "/api/servers/test1/entity-types/player"
        await admin.patch(path, {"ranking_columns": ["deaths"]})
        others = {key: value for key, value in self.players().data.items() if key != "favourites"}
        for sent, stored in (({"gun": {"group": "weapon"}}, ["gun"]), ({}, None)):       # {}: none declared
            response = await admin.patch(path, {"favourites": sent})
            self.assertEqual(response.status, 200, response.text)
            specs = self.players().favourite_specs
            self.assertEqual(specs and [spec.key for spec in specs], stored)
            self.assertEqual({key: value for key, value in self.players().data.items() if key != "favourites"}, others)
        response = await admin.patch(path, {"favourites": {"weapon": {}}})
        self.assertEqual(response.status, 400, response.text)

    async def test_a_favourite_that_cannot_be_one_is_refused_with_the_reason(self):
        for favourites, expected in (
            ({"weapon": {}}, "exactly one of group"),
            ({"weapon": {"group": "weapon", "breakdown": "map"}}, "exactly one of group"),
            ({"bad name": {"group": "weapon"}}, "identifier"),
            ({"weapon": {"group": "weapon", "score": {"kills": "lots"}}}, "finite number"),
            ({}, "must be an object"),
        ):
            response = await self.patch_type({**self.players().data, "favourites": favourites})
            self.assertEqual(response.status, 400, f"{favourites}: {response.text}")
            self.assertIn(expected, response.text, favourites)
        # and the live type kept what it had
        self.assertIn("weapon", [spec.key for spec in self.players().favourite_specs])

    async def test_changing_them_needs_the_permission(self):
        response = await self.web.patch("/api/servers/test1/entity-types/player",
                                        {"data": {"favourites": {"gun": {"group": "weapon"}}}})
        self.assertIn(response.status, (401, 403), response.text)

    # ---- what a stat is about ------------------------------------------------------------------
    async def test_a_stat_can_be_tagged_with_what_it_is_about(self):
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "nemesis_kills", "display_name": "Nemesis kills",
            "value_config": {"section": "general", "type": "int", "initial": 0,
                             "category": {"entity_type": "team", "target_name": "nemesis", "weight": 2}},
        })
        self.assertEqual(response.status, 201, response.text)
        category = self.players().stats["nemesis_kills"].category
        self.assertEqual((category.entity_type, category.target_name), ("team", "nemesis"))
        self.assertEqual(category.group, "team")              # absent: it defaults to the type it is about
        self.assertEqual(category.weight, 2.0)
        # and the stat is in that group, which is what a favourite is computed from
        self.assertIn("nemesis_kills", [d.stat_key for d in self.players().category_groups["team"]])
        self.assertEqual(response.json()["category"]["group"], "team")

    async def test_a_group_of_its_own_separates_two_ways_of_counting(self):
        """Seconds and counts about the same type are two questions: naming a group is how a pack says so."""
        admin = await self.as_admin()
        for key, category in (("side_time", {"entity_type": "team", "target_name": "ct", "group": "playtime"}),
                              ("side_kills", {"entity_type": "team", "target_name": "ct"})):
            created = await admin.post("/api/servers/test1/entity-types/player/stats", {
                "stat_key": key, "display_name": key,
                "value_config": {"section": "general", "type": "int", "initial": 0, "category": category}})
            self.assertEqual(created.status, 201, created.text)
        groups = self.players().category_groups
        self.assertIn("side_time", [d.stat_key for d in groups["playtime"]])
        self.assertIn("side_kills", [d.stat_key for d in groups["team"]])

    async def test_a_category_that_cannot_be_one_is_refused(self):
        admin = await self.as_admin()
        for category, expected in (
            ({"entity_type": "team", "target_name": "ct", "group": ""}, "group"),
            ({"entity_type": "", "target_name": "ct"}, "entity_type"),
            ({"entity_type": "team", "target_name": "ct", "weight": "heavy"}, "weight"),
            ({"entity_type": "team", "target_name": "ct", "nonsense": 1}, "unknown keys"),
        ):
            response = await admin.post("/api/servers/test1/entity-types/player/stats", {
                "stat_key": "tagged", "display_name": "Tagged",
                "value_config": {"section": "general", "type": "int", "initial": 0, "category": category}})
            self.assertEqual(response.status, 400, f"{category}: {response.text}")
            self.assertIn(expected, response.text, category)

    async def test_only_a_numeric_stat_can_be_about_something(self):
        """A favourite is the biggest total in a group, and text has no biggest - the form says so too."""
        admin = await self.as_admin()
        response = await admin.post("/api/servers/test1/entity-types/player/stats", {
            "stat_key": "last_weapon", "display_name": "Last weapon",
            "value_config": {"section": "general", "type": "string", "initial": "",
                             "category": {"entity_type": "weapon", "target_name": "ak47"}}})
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("numeric", response.text)


class PlayerChatHistoryTests(WebBase):
    """
    A player's profile says where the logs about them are (#202).

    A chat message is already an entity of a log type with an info naming who sent it, so the type's own
    listing can be narrowed to one player (`?info=player&info_value=<id>`). Nothing said so on the profile, so
    "what has this player said" meant going to the Chat type and filtering it by hand. The profile now names
    the log types that point at a player, the way it already names the breakdowns it has sections for - derived
    from the schema, so any pack that logs something per player gets the section.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        self.admin = await self.as_admin()

    async def said(self, target, text, seq):
        """What the pack's chat event does: a chat entity with the player who sent it and the text."""
        response = await self.admin.post("/api/servers/test1/entity-types/chat/entities", {
            "target_name": f"msg{seq}", "infos": {"player": target, "text": text}})
        self.assertEqual(response.status, 201, response.text)
        await self.server.flush()                             # the listing is a query, not memory

    async def profile(self, target=A):
        return (await self.admin.get(f"/api/servers/test1/players/{target}")).json()

    async def test_the_profile_names_the_log_that_is_about_the_player(self):
        payload = await self.profile()
        logs = {entry["entity_type"]: entry for entry in payload["logs"]}
        self.assertIn("chat", logs, payload["logs"])
        self.assertEqual(logs["chat"]["info_key"], "player")      # which info points at the player
        self.assertEqual(logs["chat"]["display_name"], "Chat messages")
        self.assertIn("image", logs["chat"])

    async def test_the_section_reads_the_listing_narrowed_to_them(self):
        await self.said(A, "hello everyone", 1)
        await self.said(B, "hi alice", 2)
        await self.said(A, "nice map", 3)

        payload = (await self.admin.get("/api/servers/test1/entity-types/chat/entities",
                                        info="player", info_value=A)).json()
        self.assertEqual(payload["total"], 2)
        said = []
        for row in payload["items"]:
            text = next(info for info in row["infos"] if info["info_key"] == "text")
            said.append(text["value"])
        self.assertEqual(sorted(said), ["hello everyone", "nice map"])
        # and the columns the section draws come with it, "who" before "what"
        self.assertEqual([column["info_key"] for column in payload["infos"]][:1], ["player"])

    async def test_a_type_that_is_not_a_log_is_not_a_section(self):
        """Weapons have a player's kills in them and are not a log of anything: only is_log types are listed."""
        codes = {entry["entity_type"] for entry in (await self.profile())["logs"]}
        self.assertNotIn("weapon", codes)
        self.assertNotIn("map", codes)
        self.assertNotIn("player", codes)

    async def test_the_section_follows_the_permission_that_reads_the_log(self):
        """
        It opens the chat log, so it is offered to exactly whoever may read that log.

        A Viewer may - `entities.view` is a public read on this panel, which is why the Chat type has a public
        listing at all - so the section is theirs too. A role without it is not shown a section it would be
        refused when it opened.
        """
        viewer = await self.as_role(perms.VIEWER_ROLE, username="reader", password="viewer-password")
        payload = (await viewer.get(f"/api/servers/test1/players/{A}")).json()
        self.assertIn("chat", {entry["entity_type"] for entry in payload["logs"]})

        role_id = self.web_repo.create_role("No logs", "players but no entities",
                                            [perms.PERM_PANEL_VIEW, perms.PERM_SERVERS_VIEW,
                                             perms.PERM_GAMES_VIEW, perms.PERM_PLAYERS_VIEW])
        self.web_repo.create_user("nologs", hash_password("nologs-password"), int(role_id), "nologs")
        client = WebClient(self.app)
        self.assertEqual((await client.login("nologs", "nologs-password")).status, 200)
        response = await client.get(f"/api/servers/test1/players/{A}")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["logs"], [], response.text)


class PlayerChatSearchTests(WebBase):
    """
    A player's chat history can be searched (#216).

    `?text=` is the search of the messages themselves: their text infos only, case-insensitive, with what was
    typed taken literally, read as a phrase, as every word or as the whole message (`?text_match=`), and
    narrowed by date with the listing's own `created_since`/`created_before`. It is the same listing as the
    history, so it pages and counts the same way and is refused to the same people.
    """

    CHAT = "/api/servers/test1/entity-types/chat/entities"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        self.admin = await self.as_admin()

    async def said(self, target, text, seq, created_at=None):
        response = await self.admin.post(self.CHAT, {"target_name": f"msg{seq}",
                                                     "infos": {"player": target, "text": text}})
        self.assertEqual(response.status, 201, response.text)
        await self.server.flush()
        if created_at is not None:
            chat = self.server.entity_manager.get_entity_type(code="chat")
            self.repo.entity_created_at[self.repo.entities[(chat.id, f"msg{seq}")]] = created_at

    async def search(self, client=None, **params):
        response = await (client or self.admin).get(self.CHAT, info="player", info_value=A, **params)
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        texts = [next(info["value"] for info in row["infos"] if info["info_key"] == "text")
                 for row in payload["items"]]
        return payload, texts

    async def test_the_text_narrows_their_history_case_insensitively(self):
        await self.said(A, "Nice MAP everyone", 1)
        await self.said(A, "gg", 2)
        await self.said(B, "nice map indeed", 3)            # somebody else's line is never theirs
        payload, texts = await self.search(text="nice map")
        self.assertEqual(texts, ["Nice MAP everyone"])
        self.assertEqual(payload["total"], 1)

    async def test_it_searches_what_was_said_not_who_said_it(self):
        """On a history narrowed to Alice, her own name is in every row: ?search= would match them all."""
        await self.said(A, "hello", 1)
        await self.said(A, "bye", 2)
        everything, _ = await self.search(search="Alice")
        self.assertEqual(everything["total"], 2)
        payload, _ = await self.search(text="Alice")
        self.assertEqual(payload["total"], 0)

    async def test_wildcards_are_taken_literally(self):
        await self.said(A, "100% sure", 1)
        await self.said(A, "1000 points", 2)
        await self.said(A, "x_x", 3)
        self.assertEqual((await self.search(text="100%"))[1], ["100% sure"])
        self.assertEqual((await self.search(text="%"))[1], ["100% sure"])
        self.assertEqual((await self.search(text="_"))[1], ["x_x"])

    async def test_the_match_modes(self):
        await self.said(A, "nice map", 1)
        await self.said(A, "this map is nice", 2)
        await self.said(A, "nice", 3)
        self.assertEqual(sorted((await self.search(text="nice map"))[1]), ["nice map"])
        self.assertEqual(sorted((await self.search(text="map nice", text_match="words"))[1]),
                         ["nice map", "this map is nice"])
        self.assertEqual((await self.search(text="NICE", text_match="exact"))[1], ["nice"])

    async def test_a_date_range_narrows_it(self):
        now = utcnow()
        await self.said(A, "last month", 1, created_at=now - timedelta(days=30))
        await self.said(A, "last week", 2, created_at=now - timedelta(days=7))
        await self.said(A, "today", 3, created_at=now)
        since = (now - timedelta(days=10)).isoformat() + "Z"
        before = (now - timedelta(days=1)).isoformat() + "Z"
        self.assertEqual((await self.search(created_since=since, created_before=before))[1], ["last week"])
        self.assertEqual(sorted((await self.search(text="last", created_since=since))[1]), ["last week"])

    async def test_it_pages_like_the_history(self):
        for seq in range(5):
            await self.said(A, f"round {seq}", seq)
        await self.said(A, "something else", 9)
        payload, texts = await self.search(text="round", limit=2, offset=2)
        self.assertEqual(payload["total"], 5)
        self.assertEqual(texts, ["round 2", "round 1"])              # newest first, the third and fourth

    async def test_bad_searches_are_refused(self):
        response = await self.admin.get(self.CHAT, text="x", text_match="regex")
        self.assertEqual(response.status, 422, response.text)
        response = await self.admin.get(self.CHAT, text="a b c d e f g h i", text_match="words")
        self.assertEqual(response.status, 400, response.text)
        response = await self.admin.get(self.CHAT, text="x" * 129)
        self.assertEqual(response.status, 422, response.text)
        # blank is no search at all, not a search for nothing
        await self.said(A, "hello", 1)
        self.assertEqual((await self.search(text="   "))[0]["total"], 1)

    async def test_it_is_refused_to_whoever_may_not_read_the_log(self):
        await self.said(A, "hello", 1)
        viewer = await self.as_role(perms.VIEWER_ROLE, username="reader", password="viewer-password")
        self.assertEqual((await self.search(client=viewer, text="hello"))[1], ["hello"])

        role_id = self.web_repo.create_role("No logs", "players but no entities",
                                            [perms.PERM_PANEL_VIEW, perms.PERM_SERVERS_VIEW,
                                             perms.PERM_GAMES_VIEW, perms.PERM_PLAYERS_VIEW])
        self.web_repo.create_user("nologs", hash_password("nologs-password"), int(role_id), "nologs")
        client = WebClient(self.app)
        self.assertEqual((await client.login("nologs", "nologs-password")).status, 200)
        response = await client.get(self.CHAT, info="player", info_value=A, text="hello")
        self.assertEqual(response.status, 403, response.text)

    def test_the_sql_takes_what_was_typed_literally(self):
        """The statement the repository builds: lowered on both sides, wildcards escaped, nothing inlined."""
        sql, params = text_match_clause("col", "100%_!", "contains")
        self.assertEqual(sql, "(LOWER(col) LIKE LOWER(%s) ESCAPE '!')")
        self.assertEqual(params, ["%100!%!_!!%"])
        sql, params = text_match_clause("col", "nice map", "words")
        self.assertEqual(sql.count("LIKE"), 2)
        self.assertEqual(params, ["%nice%", "%map%"])
        sql, params = text_match_clause("col", "gg", "exact")
        self.assertEqual((sql, params), ("LOWER(col) = LOWER(%s)", ["gg"]))
        with self.assertRaises(ValueError):
            text_match_clause("col", "gg", "regex")


class PlayerCompareTests(WebBase):
    """GET .../players/compare: two to four players side by side, and what they did to each other."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.connect_player(C, "Carol", 3)
        await self.game_client.push_events(death(1, A, B), death(2, A, B), death(3, B, A), death(4, A, C))
        await self.server.flush()

    async def compare(self, *players, client=None):
        return await (client or WebClient(self.app)).get("/api/servers/test1/players/compare",
                                                         players=",".join(players))

    async def test_two_players_side_by_side(self):
        response = await self.compare(A, B)
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual([player["name"] for player in payload["players"]], ["Alice", "Bob"])
        kills = next(stat for stat in payload["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["values"], [3, 1])
        self.assertEqual(kills["best"], [A])                  # the highest leads, as the leaderboards order it
        # the stat the server ranks by leads the list, and every player has a position by it
        self.assertEqual(payload["stats"][0]["stat_key"], payload["ranked_by"]["stat_key"])
        self.assertTrue(all(player["rank"]["position"] for player in payload["players"]))
        for player in payload["players"]:
            self.assertIn("total", player["playtime"])
            self.assertEqual(player["awards_total"], 0)

    async def test_a_tie_leads_nobody(self):
        payload = (await self.compare(A, B)).json()
        connections = next(stat for stat in payload["stats"] if stat["stat_key"] == "connections")
        self.assertEqual(len(set(connections["values"])), 1)
        self.assertEqual(connections["best"], [])

    async def test_what_they_did_to_each_other(self):
        payload = (await self.compare(A, B)).json()
        duels = {entry["event_name"]: entry for entry in payload["head_to_head"]["events"]}
        self.assertEqual({(count["attacker"], count["victim"]): count["times"]
                          for count in duels["player_death"]["counts"]}, {(A, B): 2, (B, A): 1})
        self.assertFalse(payload["head_to_head"]["capped"])
        # Alice's kill of Carol is not between these two
        three = (await self.compare(A, B, C)).json()
        counts = {(count["attacker"], count["victim"]): count["times"]
                  for entry in three["head_to_head"]["events"] if entry["event_name"] == "player_death"
                  for count in entry["counts"]}
        self.assertEqual(counts, {(A, B): 2, (B, A): 1, (A, C): 1})

    async def test_the_head_to_head_read_is_bounded(self):
        """#410: each player's events are read newest first and at most scan_max of them; capped says so."""
        player_type = self.server.entity_manager.player_entity_type
        ids = [int(self.web_repo.get_entity_row(player_type.id, name)["id"]) for name in (A, B)]
        kill = self.server.event_manager.get_event_by_name("player_death").id
        rows, capped = self.web_repo.head_to_head(self.server.id, ids, [kill], "attacker", "victim", scan_max=2)
        self.assertTrue(capped)
        # Alice's two newest events are her kill of Carol and Bob's kill of her: her two of Bob are older
        self.assertEqual([(row["attacker_id"], row["victim_id"], row["times"]) for row in rows], [(ids[1], ids[0], 1)])

    async def test_how_many_players_and_which(self):
        self.assertEqual((await self.compare(A)).status, 400)
        self.assertEqual((await self.compare(A, A)).status, 400)
        self.assertEqual((await self.compare(A, B, C, "BOT_1", "BOT_2")).status, 400)
        self.assertEqual((await self.compare(A, "76561190000000404")).status, 404)

    async def test_a_hidden_profile_is_404_as_on_the_profile(self):
        await self.game_client.set_player_privacy(B, False, True)
        response = await self.compare(A, B)
        self.assertEqual(response.status, 404)
        self.assertEqual(response.status, (await WebClient(self.app).get(f"/api/servers/test1/players/{B}")).status)
        admin = await self.as_admin()
        self.assertEqual((await self.compare(A, B, client=admin)).status, 200)

    async def test_a_hidden_rank_shows_the_stats_but_no_position(self):
        await self.game_client.set_player_privacy(B, True, False)
        payload = (await self.compare(A, B)).json()
        bob = payload["players"][1]
        self.assertIsNone(bob["rank"]["position"])
        self.assertIsNotNone(payload["players"][0]["rank"]["position"])
        kills = next(stat for stat in payload["stats"] if stat["stat_key"] == "kills")
        self.assertEqual(kills["values"][1], 1)


class PlayerOpponentsTests(WebBase):
    """GET .../players/{name}/opponents: who a player's kills, deaths and headshots were against."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.connect_player(C, "Carol", 3)
        await self.game_client.push_events(
            death(1, A, B), death(2, A, B, headshot=True), death(3, B, A),
            death(4, A, C, headshot=True), death(5, A, A),
        )
        await self.server.flush()

    async def opponents(self, player=A, client=None, **params):
        return await (client or WebClient(self.app)).get(
            f"/api/servers/test1/players/{player}/opponents", **params)

    async def test_kills_deaths_and_headshots_name_their_opponents(self):
        response = await self.opponents()
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        sections = {section["stat_key"]: section for section in payload["sections"]}
        # derived, single-player and hidden stats are not sections; the suicide is nobody's kill or killer
        self.assertEqual(list(sections), ["kills", "deaths", "headshots"])

        kills = sections["kills"]
        self.assertEqual(kills["display_name"], "Kills")
        self.assertEqual(kills["total"], 3)
        self.assertEqual([(one["name"], one["rank"], one["count"]) for one in kills["opponents"]],
                         [("Bob", 1, 2), ("Carol", 2, 1)])
        self.assertAlmostEqual(kills["opponents"][0]["share"], 2 / 3)
        self.assertAlmostEqual(kills["opponents"][1]["share"], 1 / 3)

        deaths = sections["deaths"]
        self.assertEqual(deaths["total"], 1)
        self.assertEqual([(one["name"], one["count"], one["share"]) for one in deaths["opponents"]],
                         [("Bob", 1, 1.0)])

        headshots = sections["headshots"]
        self.assertEqual(headshots["total"], 2)
        # a tie is ordered by name, not by whichever event happened to be read last
        self.assertEqual([(one["name"], one["count"]) for one in headshots["opponents"]], [("Bob", 1), ("Carol", 1)])

    async def test_opponents_carry_rank_and_the_servers_main_stat(self):
        player_type = self.server.entity_manager.player_entity_type
        main = self.server.main_stat(player_type)
        bob_id = int(self.web_repo.get_entity_row(player_type.id, B)["id"])
        carol_id = int(self.web_repo.get_entity_row(player_type.id, C)["id"])
        self.repo.stat_values[(bob_id, main.id)] = {main.stat_type.column: 1500}
        self.repo.stat_values[(carol_id, main.id)] = {main.stat_type.column: 900}
        payload = (await self.opponents(**{"all": True})).json()
        self.assertEqual(payload["main_stat"], {"stat_key": main.stat_key, "display_name": main.display_name,
                                                "type": main.stat_type.value})
        kills = next(section for section in payload["sections"] if section["stat_key"] == "kills")
        self.assertEqual([(one["name"], one["rank"], one["count"], one["main_stat_value"])
                          for one in kills["opponents"]],
                         [("Bob", 1, 2, 1500), ("Carol", 2, 1, 900)])

    async def test_opponents_carry_their_picture(self):
        player_type = self.server.entity_manager.player_entity_type
        bob_id = int(self.web_repo.get_entity_row(player_type.id, B)["id"])
        self.repo.set_entity_data(bob_id, {"image": "/images/players/bob.png"})
        previous = player_type.data.get("image")
        player_type.data["image"] = "/images/players/{target_name_lower}.png"
        try:
            payload = (await self.opponents()).json()
        finally:
            if previous is None:
                player_type.data.pop("image", None)
            else:
                player_type.data["image"] = previous
        kills = next(section for section in payload["sections"] if section["stat_key"] == "kills")
        by_name = {one["name"]: one for one in kills["opponents"]}
        # the opponent's own picture wins; without one the player type's default fills in their target name
        self.assertEqual(by_name["Bob"]["image"], "/images/players/bob.png")
        self.assertEqual(by_name["Carol"]["image"], f"/images/players/{C.lower()}.png")

    async def test_the_limit_only_truncates_the_named_opponents(self):
        payload = (await self.opponents(limit=1)).json()
        kills = next(section for section in payload["sections"] if section["stat_key"] == "kills")
        self.assertEqual(kills["total"], 3)
        self.assertEqual(kills["opponents_count"], 2)
        self.assertEqual([(one["name"], one["count"]) for one in kills["opponents"]], [("Bob", 2)])

    async def test_all_names_every_opponent_and_stat_picks_one_section(self):
        payload = (await self.opponents(limit=1, stat="kills", **{"all": True})).json()
        self.assertEqual([section["stat_key"] for section in payload["sections"]], ["kills"])
        kills = payload["sections"][0]
        self.assertEqual(kills["opponents_count"], 2)
        self.assertEqual([(one["name"], one["count"]) for one in kills["opponents"]],
                         [("Bob", 2), ("Carol", 1)])
        # an unknown stat names no section rather than falling back to all of them
        self.assertEqual((await self.opponents(stat="nonsense")).json()["sections"], [])

    async def test_an_admin_picks_the_stats_of_the_tab_and_their_order(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/player",
                                     {"opponents": {"stats": ["deaths", "kills", "nonsense"]}})
        self.assertEqual(response.status, 200, response.text)
        payload = (await self.opponents()).json()
        # their order, the ones they left out gone, and a key the rules do not know simply missing
        self.assertEqual([section["stat_key"] for section in payload["sections"]], ["deaths", "kills"])
        self.assertEqual(payload["settings"], {"show": True, "stats": ["deaths", "kills", "nonsense"]})
        self.assertIn("headshots", [one["stat_key"] for one in payload["available"]])
        # {} goes back to every stat
        await admin.patch("/api/servers/test1/entity-types/player", {"opponents": {}})
        self.assertNotIn("opponents", self.server.entity_manager.player_entity_type.data)
        self.assertIn("headshots", [section["stat_key"] for section in (await self.opponents()).json()["sections"]])

    async def test_a_per_weapon_stat_is_available_and_shown_once_added(self):
        payload = (await self.opponents()).json()
        available = {one["stat_key"]: one for one in payload["available"]}
        # a variant whose rules read only the event is offered, not shown by default
        self.assertIn("kills_ak47", available)
        self.assertFalse(available["kills_ak47"]["default"])
        self.assertEqual(available["kills_ak47"]["group"], "weapon")
        self.assertTrue(available["kills"]["default"])
        self.assertNotIn("kills_ak47", [section["stat_key"] for section in payload["sections"]])
        # one that reads the attacker's team at that moment cannot be worked out from a past event
        self.assertNotIn("kills_as_ct", available)

        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/player",
                                     {"opponents": {"stats": ["kills_ak47", "kills"]}})
        self.assertEqual(response.status, 200, response.text)
        try:
            payload = (await self.opponents()).json()
            self.assertEqual([section["stat_key"] for section in payload["sections"]], ["kills_ak47", "kills"])
            ak47 = payload["sections"][0]
            # every kill of the fixture was with the AK-47 (death()'s default weapon)
            self.assertEqual([(one["name"], one["count"]) for one in ak47["opponents"]], [("Bob", 2), ("Carol", 1)])
            one = (await self.opponents(stat="kills_ak47", **{"all": True})).json()
            self.assertEqual([section["stat_key"] for section in one["sections"]], ["kills_ak47"])
        finally:
            await admin.patch("/api/servers/test1/entity-types/player", {"opponents": None})

    async def test_an_admin_hides_the_tab(self):
        admin = await self.as_admin()
        response = await admin.patch("/api/servers/test1/entity-types/player", {"opponents": {"show": False}})
        self.assertEqual(response.status, 200, response.text)
        try:
            payload = (await self.opponents()).json()
            self.assertTrue(payload["hidden"])
            self.assertEqual(payload["sections"], [])
            profile = (await WebClient(self.app).get(f"/api/servers/test1/players/{A}")).json()
            self.assertFalse(profile["opponents_tab"])
        finally:
            await admin.patch("/api/servers/test1/entity-types/player", {"opponents": None})
        profile = (await WebClient(self.app).get(f"/api/servers/test1/players/{A}")).json()
        self.assertTrue(profile["opponents_tab"])

    async def test_a_malformed_choice_is_refused(self):
        admin = await self.as_admin()
        for bad in ({"show": "no"}, {"stats": "kills"}, {"colour": "red"}):
            response = await admin.patch("/api/servers/test1/entity-types/player", {"opponents": bad})
            self.assertEqual(response.status, 400, (bad, response.text))

    async def test_hidden_stats_need_the_permission_and_hidden_profiles_are_404(self):
        definition = self.server.entity_manager.player_entity_type.stats["kills"]
        definition.is_hidden = True
        try:
            public = (await self.opponents()).json()
            self.assertNotIn("kills", [section["stat_key"] for section in public["sections"]])
            admin = await self.as_admin()
            seen = (await self.opponents(client=admin)).json()
            self.assertIn("kills", [section["stat_key"] for section in seen["sections"]])
        finally:
            definition.is_hidden = False

        await self.game_client.set_player_privacy(B, False, True)
        self.assertEqual((await self.opponents(player=B)).status, 404)
        admin = await self.as_admin()
        self.assertEqual((await self.opponents(player=B, client=admin)).status, 200)
        self.assertEqual((await self.opponents(player="76561190000000404")).status, 404)

    async def test_the_players_event_read_is_newest_first_bounded_and_typed(self):
        player_type = self.server.entity_manager.player_entity_type
        alice = int(self.web_repo.get_entity_row(player_type.id, A)["id"])
        death_type = self.server.event_manager.get_event_by_name("player_death").id
        rows, capped = self.web_repo.player_events(self.server.id, alice, [death_type], scan_max=2)
        self.assertTrue(capped)                           # Alice took part in five deaths, two were read
        self.assertEqual([row["event_type_id"] for row in rows], [death_type, death_type])
        self.assertGreater(rows[0]["id"], rows[1]["id"])  # newest first
        self.assertEqual(len(rows), 2)
        # the type filter is part of the bounded read: a different type sees none of these
        self.assertEqual(self.web_repo.player_events(self.server.id, alice, [death_type + 999])[0], [])
