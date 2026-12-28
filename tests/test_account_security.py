"""
Who may touch an account, a role or a session, and what a sign-in gives away: checks that no other test holds, so a
change that loses one of them fails here.
"""
import unittest
from unittest import mock

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import security
from pulsestats.api.web.security import hash_password
from pulsestats.Constants import PROTOCOL_VERSION
from tests.test_integration import IntegrationBase
from tests.test_web_api import ADMIN_PASSWORD, WebBase
from tests.WebClient import WebClient

PASSWORD = "somebody-password"


class AccountTests(WebBase):
    async def signed_in(self, username, *permissions):
        """A client signed in as a new user whose role grants just that."""
        role_id = self.web_repo.create_role(f"Role of {username}", "", ["panel.view", *permissions])
        self.web_repo.create_user(username, hash_password(PASSWORD), role_id, username)
        client = WebClient(self.app)
        self.assertEqual((await client.login(username, PASSWORD)).status, 200)
        return client

    async def is_signed_in(self, client):
        return (await client.get("/api/auth/me")).json()["authenticated"]

    def user_id(self, username):
        return self.web_repo.get_user_by_username(username)["id"]

    # ---- more than one's own role ------------------------------------------------------------------
    async def test_who_manages_users_cannot_create_or_delete_an_administrator(self):
        manager = await self.signed_in("manager", "users.view", "users.manage")
        created = await manager.post("/api/users", {"username": "mine", "password": PASSWORD,
                                                    "role": perms.ADMINISTRATOR_ROLE})
        self.assertEqual(created.status, 403, created.text)
        self.web_repo.create_user("second", hash_password(PASSWORD),         # not the last one: that is refused anyway
                                  self.web_repo.get_role_by_name(perms.ADMINISTRATOR_ROLE)["id"], "second")
        deleted = await manager.delete(f"/api/users/{self.user_id('second')}")
        self.assertEqual(deleted.status, 403, deleted.text)
        self.assertIsNotNone(self.web_repo.get_user_by_username("second"))

    async def test_who_manages_roles_cannot_edit_or_delete_one_that_grants_more(self):
        manager = await self.signed_in("manager", "roles.view", "roles.manage")
        more = self.web_repo.create_role("More", "", ["users.manage"])
        for response in (await manager.patch(f"/api/roles/{more}", {"permissions": []}),
                         await manager.delete(f"/api/roles/{more}")):
            self.assertEqual(response.status, 403, response.text)
        self.assertEqual(self.web_repo.get_role(more)["permissions"], ["users.manage"])

    # ---- sessions ----------------------------------------------------------------------------------
    async def test_a_disabled_account_is_signed_out_for_good(self):
        admin, somebody = await self.as_admin(), await self.signed_in("somebody")
        self.assertTrue(await self.is_signed_in(somebody))
        path = f"/api/users/{self.user_id('somebody')}"
        self.assertEqual((await admin.patch(path, {"is_active": False})).status, 200)
        self.assertFalse(await self.is_signed_in(somebody))
        self.assertEqual((await admin.patch(path, {"is_active": True})).status, 200)
        self.assertFalse(await self.is_signed_in(somebody))                    # the old session does not come back

    async def test_an_account_disabled_in_the_database_is_signed_out_too(self):
        somebody = await self.signed_in("somebody")
        self.web_repo.users[self.user_id("somebody")]["is_active"] = 0
        self.assertFalse(await self.is_signed_in(somebody))

    async def test_a_password_set_by_an_administrator_signs_the_account_out(self):
        admin, somebody = await self.as_admin(), await self.signed_in("somebody")
        reset = await admin.patch(f"/api/users/{self.user_id('somebody')}", {"password": "another-password"})
        self.assertEqual(reset.status, 200, reset.text)
        self.assertFalse(await self.is_signed_in(somebody))

    async def test_nobody_revokes_the_session_of_somebody_else(self):
        admin, somebody = await self.as_admin(), await self.signed_in("somebody")
        theirs = (await admin.get("/api/auth/sessions")).json()["items"][0]["id"]
        self.assertEqual((await somebody.delete(f"/api/auth/sessions/{theirs}")).status, 404)
        self.assertTrue(await self.is_signed_in(admin))

    # ---- the sign-in -------------------------------------------------------------------------------
    async def test_a_script_of_the_page_cannot_read_the_session_cookie(self):
        response = await WebClient(self.app).login("admin", ADMIN_PASSWORD)
        cookie = [part.strip().lower() for part in (response.header("set-cookie") or "").split(";")]
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)

    async def test_an_unknown_name_costs_as_much_as_a_wrong_password(self):
        with mock.patch.object(security.hashlib, "pbkdf2_hmac", wraps=security.hashlib.pbkdf2_hmac) as hashed:
            for username in ("admin", "nobody-by-that-name"):
                hashed.reset_mock()
                self.assertEqual((await WebClient(self.app).login(username, "wrong-password")).status, 401)
                self.assertEqual([call.args[3] for call in hashed.call_args_list], [security.ITERATIONS], username)


class ProtocolVersionTests(IntegrationBase):
    async def test_a_plugin_of_another_protocol_is_refused(self):
        client = await self.client(handshake=False)
        await client.send({"token": "secret-token", "version": PROTOCOL_VERSION + 1})
        hello = await client.recv()
        self.assertFalse(hello["success"])
        self.assertIn("protocol version", hello["error"])
        self.assertFalse(self.server.is_online)


if __name__ == "__main__":
    unittest.main()
