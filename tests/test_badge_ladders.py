"""
The badge ladders as the website makes them (api/web/routes/badges.py): each is about one stat, and a player wears the
highest badge they have reached on every one of them. The playtime badges are one like any other.
"""
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.packs import load_pack

URL = "/api/servers/test1/badge-ladders"
KILLS = {"name": "Kill badges", "stat": "kills",
         "badges": [{"name": "Hunter", "needed": 100}, {"name": "Rookie", "needed": 1}, {"name": "Slayer", "needed": 500}]}


class BadgeLadderTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        manager = self.server.entity_manager
        for item in load_pack("css_default.json")["entities"]:
            if item["entity_type"] in ("badge", "playtime_badge"):
                await manager.declare_entity(manager.get_entity_type(code=item["entity_type"]), item["target_name"],
                                             {"display_name": item["display_name"], **item["data"]})
                await manager.edit_values(item["entity_type"], item["target_name"], {}, item["infos"], {})
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        self.admin = await self.as_admin()

    async def ladders(self):
        payload = (await self.web.get(URL)).json()
        return {item["code"]: item for item in payload["items"]}

    def worn(self, target, key):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).get_info_value(key)

    async def create(self, **changes):
        response = await self.admin.post(URL, {**KILLS, **changes})
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    async def test_the_packs_two_are_ladders_like_any_other(self):
        ladders = await self.ladders()
        self.assertEqual({code: (item["stat"], len(item["badges"]), item["from_pack"]) for code, item in ladders.items()},
                         {"badge": ("skill", 12, True), "playtime_badge": ("active_playtime", 9, True)})
        self.assertEqual(ladders["playtime_badge"]["stat_type"], "duration")

    async def test_a_new_ladder_never_takes_the_place_of_another(self):
        created = await self.create()
        self.assertEqual((created["code"], created["badge_name"], created["from_pack"]), ("kill_badges", "Kill badge", False))
        self.assertEqual([(badge["name"], badge["needed"], badge["order"]) for badge in created["badges"]],
                         [("Rookie", 1, 1), ("Hunter", 100, 2), ("Slayer", 500, 3)])          # lowest first
        self.assertTrue(all(badge["image"] for badge in created["badges"]))
        skill = self.worn(A, "badge")
        await self.game.push_events(death(1, A, B))
        self.assertEqual((self.worn(A, "badge"), self.worn(A, "kill_badges")), (skill, "rookie"))
        self.assertEqual(self.worn(B, "kill_badges"), "")
        self.assertTrue(skill)
        # told to everybody, like the packs' own
        await self.game.request({"method": "ping"})
        told = [line["message"] for notify in self.game.notified for line in notify["notifications"]]
        self.assertTrue(any("just earned the" in line and "Rookie" in line and "kill badge" in line and "(1 kills)" in line
                            for line in told), told)
        # on the profile, the overview and in game, beside the others
        await self.server.flush()
        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual({badge["entity_type"]: badge["name"] for badge in profile["badges"]},
                         {"badge": "Recruit", "kill_badges": "Rookie"})
        overview = (await self.web.get("/api/servers/test1")).json()["badges"]
        self.assertEqual([ladder["entity_type"] for ladder in overview["ladders"]], ["badge", "playtime_badge", "kill_badges"])
        reply = await self.game.request({"method": "get", "get": {"type": "badge", "target_name": A}})
        self.assertEqual([ladder["info_key"] for ladder in reply["data"]["ladders"]], ["badge", "playtime_badge", "kill_badges"])
        self.assertEqual((await self.ladders())["kill_badges"]["badges"][0]["players"], 1)

    async def test_an_edit_is_the_whole_ladder(self):
        created = await self.create()
        await self.game.push_events(death(1, A, B))
        rookie, hunter, _slayer = created["badges"]
        response = await self.admin.put(f"{URL}/kill_badges", {
            "name": "Kills", "stat": "kills", "announce": False,
            "badges": [{"target_name": hunter["target_name"], "name": "Big hunter", "needed": 1},
                       {"name": "Legend", "needed": 1000}]})
        self.assertEqual(response.status, 200, response.text)
        after = response.json()
        self.assertEqual((after["display_name"], after["badge_name"], after["announced"]), ("Kills", "Kills", False))
        self.assertEqual([(badge["target_name"], badge["name"], badge["needed"]) for badge in after["badges"]],
                         [("hunter", "Big hunter", 1), ("legend", "Legend", 1000)])
        self.assertEqual(after["badges"][0]["image"], hunter["image"])                       # it kept its picture
        await self.server.entity_manager.info_manager.refresh_ladders()
        self.assertEqual(self.worn(A, "kill_badges"), "hunter")                              # Rookie is gone
        self.assertNotEqual(rookie["target_name"], "hunter")

    async def test_the_playtime_badges_are_edited_the_same_way(self):
        badges = [{key: badge[key] for key in ("target_name", "name", "needed")}
                  for badge in (await self.ladders())["playtime_badge"]["badges"]][:3]
        badges[0]["needed"] = 60
        response = await self.admin.put(f"{URL}/playtime_badge",
                                        {"name": "Playtime badges", "stat": "active_playtime", "badges": badges})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual([badge["needed"] for badge in response.json()["badges"]], [60, 36000, 90000])
        self.assertTrue(response.json()["announced"])                                        # the pack's own message
        # ...and can climb another stat, a number instead of a time
        response = await self.admin.put(f"{URL}/playtime_badge", {"name": "Headshots", "stat": "headshots", "badges": badges})
        self.assertEqual((response.json()["stat"], response.json()["stat_type"]), ("headshots", "int"))

    async def test_a_deleted_ladder_leaves_nothing_behind(self):
        await self.create()
        await self.game.push_events(death(1, A, B))
        response = await self.admin.delete(f"{URL}/kill_badges")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(list(await self.ladders()), ["badge", "playtime_badge"])
        manager = self.server.entity_manager
        self.assertIsNone(manager.get_entity_type(code="kill_badges"))
        self.assertNotIn("kill_badges", manager.player_entity_type.infos)
        await self.game.push_events(death(2, A, B))
        await self.server.flush()
        self.assertEqual(self.worn(A, "badge"), "recruit")
        self.assertEqual((await self.create())["code"], "kill_badges")                       # and the name is free again

    async def test_what_cannot_be_a_ladder_is_refused(self):
        two = [{"name": "One", "needed": 5}, {"name": "Two", "needed": 5}]
        for changes in ({"stat": "kpd"}, {"stat": "nope"}, {"badges": two}, {"badges": [{"name": "Half", "needed": 1.5}]},
                        {"badges": [{"name": "Old", "needed": 1, "target_name": "recruit"}]}):
            response = await self.admin.post(URL, {**KILLS, **changes})
            self.assertEqual(response.status, 400, (changes, response.text))
        self.assertEqual((await self.admin.post(URL, {**KILLS, "badges": []})).status, 422)
        self.assertEqual((await self.admin.post(URL, {**KILLS, "name": "badges"})).status, 409)
        moderator = await self.as_role("Moderator")
        self.assertEqual((await moderator.post(URL, KILLS)).status, 403)
        await self.as_admin()
        self.assertEqual((await self.admin.delete(f"{URL}/weapon")).status, 404)
        self.assertEqual(list(await self.ladders()), ["badge", "playtime_badge"])
