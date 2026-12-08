"""
Staff-only entity types (data.restricted): an admin keeps a type - the chat, say - for the people who run the servers.

A restricted type is seen by a role with `entities.view_restricted` (Moderator, Manager, Administrator) or
`hidden.view`; for everyone else, the public pages included, it is not listed and its URLs are a 404, as for a hidden
type. Applying the pack again (a plugin does on every connect) must not publish it again.
"""
from pulsestats.api.web import permissions as perms
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.WebClient import WebClient

SERVER = "/api/servers/test1"
TYPES = f"{SERVER}/entity-types"


class RestrictedTypeTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B))
        await self.server.flush()
        self.weapon = next(iter(self.server.entity_manager.get_entity_type(code="weapon").entities))

    async def restrict(self, **flags):
        admin = await self.as_admin()
        response = await admin.patch(f"{TYPES}/weapon", flags)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def sees(self, client) -> dict[str, bool]:
        """Whether each way to the weapons answers this client."""
        listed = (await client.get(TYPES)).json()["items"]
        server = (await client.get(SERVER)).json()["entity_types"]
        return {
            "listed": any(item["code"] == "weapon" for item in listed),
            "server": any(item["code"] == "weapon" for item in server),
            "type": (await client.get(f"{TYPES}/weapon")).status == 200,
            "entities": (await client.get(f"{TYPES}/weapon/entities")).status == 200,
            "entity": (await client.get(f"{SERVER}/entities/weapon/{self.weapon}")).status == 200,
        }

    async def test_a_staff_only_type_is_only_for_staff(self):
        everything = {"listed": True, "server": True, "type": True, "entities": True, "entity": True}
        nothing = dict.fromkeys(everything, False)
        visitor = WebClient(self.app)
        self.assertEqual(await self.sees(visitor), everything)

        detail = await self.restrict(restricted=True)
        self.assertTrue(detail["restricted"])
        self.assertFalse(detail["hidden"])
        self.assertEqual(await self.sees(visitor), nothing)
        self.assertEqual(await self.sees(await self.as_role(perms.VIEWER_ROLE, "viewer")), nothing)
        self.assertEqual(await self.sees(await self.as_role("Moderator", "moderator")), everything)
        self.assertEqual(await self.sees(await self.as_role("Manager", "manager")), everything)

        # and back to everyone
        await self.restrict(restricted=False)
        self.assertEqual(await self.sees(visitor), everything)

    async def test_the_permission_is_not_public(self):
        self.assertIn(perms.PERM_ENTITIES_VIEW_RESTRICTED, perms.ALL_PERMISSIONS)
        roles = {name: granted for name, _, granted in perms.DEFAULT_ROLES}
        self.assertFalse(perms.has_permission(roles[perms.VIEWER_ROLE], perms.PERM_ENTITIES_VIEW_RESTRICTED))
        for staff in ("Moderator", "Manager", perms.ADMINISTRATOR_ROLE):
            self.assertTrue(perms.has_permission(roles[staff], perms.PERM_ENTITIES_VIEW_RESTRICTED), staff)

    async def test_applying_the_pack_again_keeps_it_for_staff(self):
        await self.restrict(restricted=True)
        manager = self.server.entity_manager
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons", "data": {"auto_create": True}})
        self.assertTrue(manager.get_entity_type(code="weapon").is_restricted)
        await self.restrict(restricted=False, hidden=True)
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons", "data": {"auto_create": True}})
        self.assertTrue(manager.get_entity_type(code="weapon").is_hidden)
        # a pack that does say who sees it still wins
        await manager.manage_entity_type_registry({"code": "weapon", "display_name": "Weapons",
                                                   "data": {"auto_create": True, "hidden": False}})
        self.assertFalse(manager.get_entity_type(code="weapon").is_hidden)
