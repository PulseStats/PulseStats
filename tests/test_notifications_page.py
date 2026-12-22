"""
The Notifications page: a pack's messages are config keys a rule's notification names ({"key": ...}), changed per
server like formulas - a text, or if / elif / else branches of texts - and the next event sends the new one.
"""
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase

BASE = "/api/servers/test1/notifications"
KILL = "notify.skill.player_death.r0.attacker"       # the first rule of the kill's list


class NotificationsPageTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(applied.json()["errors"], [])
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)

    async def messages(self, seq):
        reply = await self.game.push_events(death(seq, A, B))
        self.assertTrue(reply["success"], reply)
        return [item["message"] for report in reply["data"].get("reports") or []
                for item in report.get("notifications") or []]

    async def item(self, key):
        listing = (await self.admin.get(BASE)).json()
        return next((item for item in listing["items"] if item["key"] == key), None)

    async def test_the_packs_messages_are_listed_apart_from_the_formulas(self):
        notifications = {item["key"] for item in (await self.admin.get(BASE)).json()["items"]}
        formulas = {item["key"] for item in (await self.admin.get("/api/servers/test1/formulas")).json()["items"]}
        self.assertIn(KILL, notifications)
        self.assertNotIn(KILL, formulas)
        self.assertIn("skill.player_death.attacker", formulas)
        self.assertFalse(notifications & formulas)
        kill = await self.item(KILL)
        self.assertEqual(kill["kind"], "notification")
        self.assertIn("got", kill["value"])
        self.assertIn("player_death", [reader.get("event") for reader in kill["used_by"]])

    async def test_a_changed_message_is_the_one_the_next_event_sends(self):
        self.assertTrue(any("got" in message for message in await self.messages(1)))
        changed = await self.admin.patch(f"{BASE}/{KILL}", {"value": "{green}Nice kill, {attacker.current_name}!"})
        self.assertEqual(changed.status, 200, changed.text)
        self.assertTrue(changed.json()["modified"])
        self.assertIn("{green}Nice kill, Alice!", await self.messages(2))
        reset = await self.admin.post(f"{BASE}/{KILL}/reset")
        self.assertEqual(reset.status, 200, reset.text)
        self.assertFalse(any("Nice kill" in message for message in await self.messages(3)))

    async def test_messages_by_condition(self):
        branches = [{"if": "event.headshot", "then": "Headshot by {attacker.current_name}!", "label": "Headshot"},
                    {"else": "Kill by {attacker.current_name}"}]
        self.assertEqual((await self.admin.patch(f"{BASE}/{KILL}", {"value": branches})).status, 200)
        self.assertIn("Kill by Alice", await self.messages(1))

    async def test_what_a_message_must_be(self):
        for bad in (5, "{attacker.stats.skill +}", [{"if": "event.headshot +", "then": "x"}],
                    [{"if": "nobody.here", "then": "x"}, {"else": "y"}], "x" * 1025):
            self.assertEqual((await self.admin.patch(f"{BASE}/{KILL}", {"value": bad})).status, 400, bad)
        # a formula is not a notification, nor the other way round
        self.assertEqual((await self.admin.patch(f"{BASE}/skill.player_death.attacker", {"value": "x"})).status, 404)
        self.assertEqual((await self.admin.patch(f"/api/servers/test1/formulas/{KILL}", {"value": 1})).status, 404)

    async def test_a_message_of_the_servers_own_is_added(self):
        created = await self.admin.post(BASE, {"key": "notify.mine.welcome", "display_name": "Welcome",
                                               "category": "Mine", "value": "{olive}Welcome!"})
        self.assertEqual(created.status, 201, created.text)
        self.assertEqual(created.json()["kind"], "notification")
        self.assertEqual(self.server.config.get("notify.mine.welcome"), "{olive}Welcome!")

    async def test_it_needs_servers_manage(self):
        viewer = await self.as_role("Viewer")
        self.assertIn((await viewer.get(BASE)).status, (401, 403))
