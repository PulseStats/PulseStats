"""
Staff-only entity types (data.restricted): an admin keeps a type - the chat, say - for the people who run the servers.

A restricted type is seen by a role with `entities.view_restricted` (Moderator, Manager, Administrator) or
`hidden.view`; for everyone else, the public pages included, it is not listed and its URLs are a 404, as for a hidden
type. Applying the pack again (a plugin does on every connect) must not publish it again.

Hidden stats are the other half: the period pages and the ranking by default must not carry one.
"""
from pulsestats.api.web import permissions as perms
from tests import test_web_api
from tests.test_integration import A, B, C, death
from tests.test_periods_awards import award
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

    async def test_a_filter_subtype_is_seen_by_whoever_sees_both_types(self):
        """It lists its super type's entities: neither a way around that type's flag nor around its own."""
        manager = self.server.entity_manager
        await manager.register_entity_type("used", "Used weapons",
                                           {"subtype": {"of": "weapon", "rule": "stats.kills >= 1"}})
        visitor, moderator = WebClient(self.app), await self.as_role("Moderator", "moderator")

        async def answers(client):
            listed = (await client.get(TYPES)).json()["items"]
            return [any(item["code"] == "used" for item in listed),
                    (await client.get(f"{TYPES}/used/entities")).status,
                    (await client.get(f"{TYPES}/used/leaderboard")).status]

        self.assertEqual(await answers(visitor), [True, 200, 200])
        await self.restrict(restricted=True)
        self.assertEqual(await answers(visitor), [False, 404, 404])
        self.assertEqual(await answers(moderator), [True, 200, 200])

        await self.restrict(restricted=False)
        admin = await self.as_admin()
        self.assertEqual((await admin.patch(f"{TYPES}/used", {"restricted": True})).status, 200)
        for page in ("entities", "leaderboard"):
            self.assertEqual((await visitor.get(f"{TYPES}/weapon/{page}", subtype="used")).status, 400, page)
            self.assertEqual((await visitor.get(f"{TYPES}/weapon/{page}")).status, 200, page)
            self.assertEqual((await moderator.get(f"{TYPES}/weapon/{page}", subtype="used")).status, 200, page)

    async def test_a_staff_only_group_is_no_filter_of_the_players(self):
        admin = await self.as_admin()
        visitor, moderator = WebClient(self.app), await self.as_role("Moderator", "moderator")
        for page in ("players", "players/daily"):
            self.assertEqual((await visitor.get(f"{SERVER}/{page}", clan="1")).status, 200, page)
        self.assertEqual((await admin.patch(f"{TYPES}/clan", {"restricted": True})).status, 200)
        for page in ("players", "players/daily"):
            for asked in ({"clan": "1"}, {"group_type": "clan", "group": "1"}):
                self.assertEqual((await visitor.get(f"{SERVER}/{page}", **asked)).status, 400, page)
                self.assertEqual((await moderator.get(f"{SERVER}/{page}", **asked)).status, 200, page)
            self.assertEqual((await visitor.get(f"{SERVER}/{page}", country="FR")).status, 200, page)

    async def test_the_event_log_leaves_out_a_role_of_a_hidden_type(self):
        """events.view reads the log, not what only hidden.view may see."""
        moderator, manager = await self.as_role("Moderator", "moderator"), await self.as_role("Manager", "manager")
        logs = (f"{SERVER}/events", f"{SERVER}/players/{A}/events")
        await self.restrict(hidden=True)
        for log in logs:
            for client, seen in ((moderator, False), (manager, True)):
                kill = next(row for row in (await client.get(log)).json()["items"] if "attacker" in row["participants"])
                self.assertEqual("weapon" in kill["participants"], seen, log)
                self.assertEqual("weapon" in kill["data"], seen, log)
                self.assertEqual(kill["participants"]["attacker"]["target_name"], A)
        asked = {"entity_type": "weapon", "target_name": self.weapon}
        self.assertEqual((await moderator.get(logs[0], **asked)).status, 404)
        self.assertEqual((await manager.get(logs[0], **asked)).status, 200)


SECRET_NAME = "Nobody's business rifle"
# the routes that need a query to say anything
QUERIES = {"/players/compare": {"players": f"{A},{B}"}, "/players/search": {"q": "Ali"},
           "/awards/periods": {"kind": "map"}, "/awards/latest": {}, "/stat-change-ranking": {"reason": "player_death"}}


class UnseenTypeSweepTests(test_web_api.AwardShowcaseTests):
    """
    Every GET route of the API, asked by a visitor while one type is not for them: whatever a route is about, an entity
    of that type is not in its answer. A route added later is swept too.
    """
    AWARDS = [*test_web_api.AwardShowcaseTests.AWARDS,
              {**award("best_weapon", "kills", top=2), "entity_type_code": "weapon"}]

    as_role = WebBase.as_role

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.closed = await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        self.open = await self.play_a_map("ze_b")
        weapons = self.server.entity_manager.get_entity_type(code="weapon")
        self.weapon = next(iter(weapons.entities))
        admin = await self.as_admin()
        renamed = await admin.patch(f"{SERVER}/entities/weapon/{self.weapon}", {"display_name": SECRET_NAME})
        self.assertEqual(renamed.status, 200, renamed.text)
        await self.server.flush()
        self.visitor = WebClient(self.app)

    async def hide(self, **flags):
        response = await (await self.as_admin()).patch(f"{TYPES}/weapon", flags)
        self.assertEqual(response.status, 200, response.text)

    def urls(self):
        """The URL of every GET route, its path parameters filled in with what this server has."""
        for path, operations in sorted(self.app.openapi()["paths"].items()):
            if "get" not in operations:
                continue
            for code, target in (("player", A), ("weapon", self.weapon), ("map", "ze_a")):
                for period in (self.closed, self.open):
                    for award_key in ("best_killer", "best_weapon"):
                        values = {"server_ref": "test1", "game_ref": "css", "code": code, "target_name": target,
                                  "period_id": period, "award_key": award_key, "group": "weapon"}
                        url = path
                        for name, value in values.items():
                            url = url.replace("{%s}" % name, str(value))
                        if "{" not in url:
                            yield url

    async def naming_it(self, client) -> set[str]:
        """The URLs whose answer names the weapon."""
        found = set()
        for url in dict.fromkeys(self.urls()):
            query = next((query for end, query in QUERIES.items() if url.endswith(end)), {})
            answer = await client.get(url, **query)
            if SECRET_NAME in answer.text or f'"target_name":"{self.weapon}","name"' in answer.text:
                found.add(url)
        return found

    async def test_no_public_route_names_an_entity_of_a_type_that_is_not_public(self):
        public = await self.naming_it(self.visitor)
        for page in (f"periods/{self.open}", f"periods/{self.closed}", "awards", "awards/leaders", "awards/showcase",
                     "awards/periods", "awards/best_weapon/history", f"players/{A}", "entity-types/weapon/entities"):
            self.assertIn(f"{SERVER}/{page}", public)
        for flag in ("restricted", "hidden"):
            with self.subTest(flag=flag):
                await self.hide(**{flag: True})
                self.assertEqual(await self.naming_it(self.visitor), set())
                staff = await self.as_role("Moderator" if flag == "restricted" else "Manager", flag)
                self.assertLessEqual(public, await self.naming_it(staff))
                await self.hide(**{flag: False})

    async def test_no_public_route_names_a_player_who_hid_their_profile(self):
        hidden = await (await self.as_admin()).patch(f"{SERVER}/players/{A}/privacy",
                                                     {"hide_rank": True, "hide_profile": True})
        self.assertEqual(hidden.status, 200, hidden.text)
        found = set()
        for url in dict.fromkeys(self.urls()):
            if A not in url:                                    # a 404 repeats what was asked for
                query = next((query for end, query in QUERIES.items() if url.endswith(end)), {})
                answer = await self.visitor.get(url, **{key: value.replace(A, C) for key, value in query.items()})
                if "Alice" in answer.text or A in answer.text:
                    found.add(url)
        # who is on the server right now is the game's own scoreboard, which the server shows to everybody
        self.assertEqual(found, {f"{SERVER}/players/online"})

    async def test_the_award_pages_count_without_it(self):
        async def totals(client):
            get = lambda page, **query: client.get(f"{SERVER}/{page}", **query)
            periods = (await get("awards/periods", kind="map")).json()["items"]
            log = (await get("awards")).json()
            return {"log": log["total"], "leaders": (await get("awards/leaders")).json()["total"],
                    "period": [entry["awards_count"] for entry in periods],
                    "filters": "best_weapon" in {entry["award_key"] for entry in log["definitions"]},
                    "types": "weapon" in {entry["code"] for entry in log["entity_types"]},
                    "definitions": (await get("award-definitions")).json()["total"],
                    "log of the type": (await get("awards", entity_type="weapon")).status,
                    "leaders of the type": (await get("awards/leaders", entity_type="weapon")).status,
                    "its counters": (await get(f"periods/{self.closed}", entity_type="weapon")).status,
                    "its history": (await get("awards/best_weapon/history")).status}

        before = await totals(self.visitor)
        won = (await self.visitor.get(f"{SERVER}/awards", entity_type="weapon")).json()["total"]
        self.assertGreater(won, 0)
        await self.hide(restricted=True)
        self.assertEqual(await totals(self.visitor), {
            "log": before["log"] - won, "leaders": before["leaders"] - won, "period": [before["period"][0] - won],
            "filters": False, "types": False, "definitions": before["definitions"] - 1, "log of the type": 400,
            "leaders of the type": 400, "its counters": 400, "its history": 404})
        self.assertEqual(await totals(await self.as_role("Moderator")), before)

    async def test_an_award_whose_definition_was_deleted_stays_hidden(self):
        self.pm.remove_award_definition("map", "best_weapon", "")
        history = f"{SERVER}/awards/best_weapon/history"
        self.assertEqual((await self.visitor.get(history)).status, 200)
        await self.hide(restricted=True)
        self.assertEqual((await self.visitor.get(history)).status, 404)
        self.assertNotIn("best_weapon", (await self.visitor.get(f"{SERVER}/awards/showcase")).text)

    async def test_a_hidden_stat_is_in_no_period(self):
        manager = await self.as_role("Manager")
        self.server.entity_manager.player_entity_type.stats["deaths"].is_hidden = True
        for period in (self.open, self.closed):
            page = f"{SERVER}/periods/{period}"
            keys = {row["stat_key"] for row in (await self.visitor.get(page)).json()["counters"]}
            self.assertNotIn("deaths", keys)
            self.assertIn("kills", keys)
            self.assertEqual((await self.visitor.get(page, stat="deaths")).status, 400)
            counters = (await manager.get(page, stat="deaths")).json()["counters"]
            self.assertEqual([(row["target_name"], row["value"]) for row in counters], [(C, 3.0)])


# unittest would run every test of the fixture's own class again here
for _name in [name for name in dir(test_web_api.AwardShowcaseTests) if name.startswith("test_")]:
    setattr(UnseenTypeSweepTests, _name, None)
