"""
Config groups (pulsestats_config_groups, server/ConfigGroups.py): config values that are only in force some of
the time - a Christmas event every year, a weekend happy hour, a one-off tournament.

  * WhenTests       is_on(): the window, a yearly window across the new year, weekdays, a daily range that
                    crosses midnight. No daemon.
  * LayerTests      ServerConfig with a group layer: the strongest layer, gone when the group goes off, and
                    never written into what the server goes back to.
  * ManagerTests    the running daemon: rows -> refresh() -> config.* and `server.config_groups`.
  * ApiTests        the panel's CRUD, its checks, and the Configuration page saying where a value comes from.
"""
import asyncio
import contextlib
import unittest
from datetime import datetime
from unittest import mock

from pulsestats.server.ConfigGroups import check_group, is_on, layer
from pulsestats.server.ServerConfig import ServerConfig
from tests.test_integration import IntegrationBase
from tests.test_web_api import WebBase

# a Wednesday
NOW = datetime(2026, 12, 9, 12, 0, 0)


def group(**fields):
    return {"name": "g", "config_values": {"SkillMode": 2}, "mode": "schedule", "starts_at": None, "ends_at": None,
            "yearly": False, "weekdays": None, "daily_from": None, "daily_until": None, "priority": 0, **fields}


CHRISTMAS = group(name="christmas", yearly=True, starts_at=datetime(2000, 12, 20), ends_at=datetime(2000, 1, 2, 23, 59))


class WhenTests(unittest.TestCase):
    def test_on_and_off_ignore_the_schedule(self):
        self.assertTrue(is_on(group(mode="on"), NOW))
        self.assertFalse(is_on(group(mode="off", starts_at=datetime(2000, 1, 1)), NOW))

    def test_a_window(self):
        tournament = group(starts_at=datetime(2026, 12, 12, 18), ends_at=datetime(2026, 12, 12, 23))
        self.assertFalse(is_on(tournament, datetime(2026, 12, 12, 17, 59)))
        self.assertTrue(is_on(tournament, datetime(2026, 12, 12, 18)))
        self.assertFalse(is_on(tournament, datetime(2026, 12, 12, 23)))         # the end is not part of it

    def test_an_open_ended_window(self):
        self.assertTrue(is_on(group(starts_at=datetime(2026, 1, 1)), NOW))
        self.assertFalse(is_on(group(ends_at=datetime(2026, 1, 1)), NOW))

    def test_a_yearly_window_across_the_new_year_is_on_every_year(self):
        for moment in (datetime(2026, 12, 20), datetime(2026, 12, 31, 23), datetime(2031, 1, 1, 8),
                       datetime(2027, 1, 2, 23, 58)):
            self.assertTrue(is_on(CHRISTMAS, moment), moment)
        for moment in (datetime(2026, 12, 19, 23, 59), datetime(2027, 1, 3), NOW, datetime(2027, 7, 1)):
            self.assertFalse(is_on(CHRISTMAS, moment), moment)

    def test_a_yearly_window_inside_one_year(self):
        halloween = group(yearly=True, starts_at=datetime(2000, 10, 31), ends_at=datetime(2000, 11, 1))
        self.assertTrue(is_on(halloween, datetime(2029, 10, 31, 20)))
        self.assertFalse(is_on(halloween, datetime(2029, 11, 1, 0, 0)))

    def test_weekdays(self):
        weekend = group(weekdays=[5, 6])
        self.assertFalse(is_on(weekend, NOW))                                    # Wednesday
        self.assertTrue(is_on(weekend, datetime(2026, 12, 12, 9)))              # Saturday
        self.assertTrue(is_on(weekend, datetime(2026, 12, 13, 23)))             # Sunday

    def test_a_daily_range(self):
        lunch = group(daily_from="12:00", daily_until="14:00")
        self.assertTrue(is_on(lunch, NOW))
        self.assertFalse(is_on(lunch, datetime(2026, 12, 9, 14, 0)))

    def test_the_small_hours_of_a_range_across_midnight_belong_to_the_day_it_started(self):
        friday_night = group(weekdays=[4], daily_from="20:00", daily_until="02:00")
        self.assertTrue(is_on(friday_night, datetime(2026, 12, 11, 21)))        # Friday evening
        self.assertTrue(is_on(friday_night, datetime(2026, 12, 12, 1, 30)))     # Saturday 01:30: still Friday's
        self.assertFalse(is_on(friday_night, datetime(2026, 12, 12, 2, 0)))
        self.assertFalse(is_on(friday_night, datetime(2026, 12, 11, 1, 30)))    # Friday 01:30 is Thursday's night
        self.assertFalse(is_on(friday_night, datetime(2026, 12, 12, 21)))       # Saturday evening

    def test_every_part_has_to_hold(self):
        december_weekends = group(starts_at=datetime(2026, 12, 1), ends_at=datetime(2027, 1, 1), weekdays=[5, 6])
        self.assertTrue(is_on(december_weekends, datetime(2026, 12, 12, 9)))
        self.assertFalse(is_on(december_weekends, datetime(2027, 1, 2, 9)))     # a Saturday, but January

    def test_what_a_row_must_be(self):
        bad = {
            "a schedule that says nothing": group(),
            "a yearly window with one end": group(yearly=True, starts_at=datetime(2000, 12, 20)),
            "an end before the start": group(starts_at=datetime(2026, 12, 2), ends_at=datetime(2026, 12, 1)),
            "a day that does not exist": group(weekdays=[7]),
            "half a daily range": group(daily_from="20:00"),
            "a time that is not one": group(daily_from="25:00", daily_until="02:00"),
            "an empty daily range": group(daily_from="20:00", daily_until="20:00"),
            "an unknown mode": group(mode="sometimes"),
        }
        for label, row in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                check_group(row)
        check_group(group(mode="on"))
        check_group(CHRISTMAS)

    def test_the_higher_priority_wins_a_key_two_groups_set(self):
        values, sources = layer([group(name="b", priority=5, config_values={"SkillMode": 3, "Extra": 1}),
                                 group(name="a", priority=0, config_values={"SkillMode": 2, "Other": True})])
        self.assertEqual(values, {"SkillMode": 3, "Extra": 1, "Other": True})
        self.assertEqual(sources["SkillMode"], "b")
        self.assertEqual(sources["Other"], "a")


class LayerTests(unittest.TestCase):
    def test_a_group_is_the_strongest_layer_and_leaves_nothing_behind(self):
        config = ServerConfig({"MinPlayers": 4})
        config.set_game_defaults({"SkillMode": 1})
        config.set_overrides({"SkillMode": 5})
        context = config.to_context()
        config.set_group_layer({"SkillMode": 10, "MinPlayers": 0, "XmasMessage": "Merry"},
                               {"SkillMode": "christmas", "MinPlayers": "christmas", "XmasMessage": "christmas"})
        self.assertEqual(config.get("SkillMode"), 10)                 # over the server's own override
        self.assertEqual(config.get("MinPlayers"), 0)                 # a setting the daemon reads itself too
        self.assertEqual(config.to_context()["XmasMessage"], "Merry")
        self.assertIsNot(config.to_context(), context)                # the cached context was rebuilt
        self.assertEqual(config.source_of("SkillMode"), "group")
        self.assertEqual(config.group_of("SkillMode"), "christmas")
        self.assertEqual(config.base_value("SkillMode"), 5)
        self.assertEqual(config.pack_values()["SkillMode"], 5)        # a pack of the server does not freeze it

        config.set_group_layer({})
        self.assertEqual(config.get("SkillMode"), 5)
        self.assertEqual(config.get("MinPlayers"), 4)
        self.assertNotIn("XmasMessage", config.merged())
        self.assertIsNone(config.group_of("SkillMode"))


class ManagerTests(IntegrationBase):
    def add(self, **fields):
        group_id = len(self.repo.config_groups) + 1
        self.repo.config_groups[group_id] = {"id": group_id, "server_id": 1, **group(**fields)}
        return group_id

    async def test_a_group_comes_on_and_goes_off_with_its_schedule(self):
        base = self.server.config.get("SkillMode")
        self.add(name="christmas", yearly=True, starts_at=datetime(2000, 12, 20), ends_at=datetime(2000, 1, 3),
                 config_values={"SkillMode": 99, "XmasMessage": "Merry Christmas"})
        await self.server.config_groups.load()

        self.assertTrue(await self.server.config_groups.refresh(datetime(2026, 12, 24, 20)))
        self.assertEqual(self.server.config.get("SkillMode"), 99)
        self.assertEqual(self.server.config.to_context()["XmasMessage"], "Merry Christmas")
        self.assertEqual(self.server.to_context()["config_groups"], ["christmas"])
        self.assertFalse(await self.server.config_groups.refresh(datetime(2026, 12, 25)))   # nothing changed

        self.assertTrue(await self.server.config_groups.refresh(datetime(2027, 1, 3, 0, 1)))
        self.assertEqual(self.server.config.get("SkillMode"), base)
        self.assertEqual(self.server.to_context()["config_groups"], [])

    async def test_an_expression_can_ask_which_groups_are_on(self):
        self.add(name="happy_hour", mode="on", config_values={"HappyHour": True})
        await self.server.config_groups.reload()
        from pulsestats.resolvers.Evaluator import Evaluator
        evaluator = Evaluator()
        context = {"server": self.server.to_context(), "config": self.server.config.to_context()}
        self.assertTrue(evaluator.evaluate('"happy_hour" in server.config_groups and config.HappyHour', context))

    async def test_a_row_written_by_hand_that_is_not_valid_is_skipped(self):
        self.add(name="broken")                                   # a schedule with no schedule
        self.add(name="fine", mode="on", config_values={"SkillMode": 7})
        await self.server.config_groups.reload()
        self.assertEqual(self.server.config_groups.names(), ["fine"])

    async def check_until(self, names):
        """The daemon's own loop, checking every few milliseconds, until these groups are the ones on."""
        with mock.patch("pulsestats.core.PulseStatsHandler.CONFIG_GROUP_CHECK_SECONDS", 0.005):
            loop = asyncio.create_task(self.handler._config_group_loop())
            for _ in range(500):
                await asyncio.sleep(0.01)
                if self.server.config_groups.names() == names:
                    break
            loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop
        self.assertEqual(self.server.config_groups.names(), names)

    async def test_a_row_written_in_sql_is_picked_up_without_a_restart(self):
        base = self.server.config.get("SkillMode")
        group_id = self.add(name="by_hand", mode="on", config_values={"SkillMode": 7})
        await self.check_until(["by_hand"])
        self.assertEqual(self.server.config.get("SkillMode"), 7)
        del self.repo.config_groups[group_id]
        await self.check_until([])
        self.assertEqual(self.server.config.get("SkillMode"), base)

    async def test_the_groups_already_loaded_follow_their_schedule_while_the_database_is_away(self):
        self.add(name="evening", daily_from="20:00", daily_until="22:00")
        await self.server.config_groups.reload(datetime(2026, 12, 9, 21))
        self.assertEqual(self.server.config_groups.names(), ["evening"])
        with mock.patch.object(self.repo, "load_config_groups", side_effect=RuntimeError("database down")):
            with self.assertLogs("ConfigGroupManager", "WARNING"):
                self.assertFalse(await self.server.config_groups.check(datetime(2026, 12, 9, 21, 30)))
                self.assertTrue(await self.server.config_groups.check(datetime(2026, 12, 9, 22)))
        self.assertEqual(self.server.config_groups.names(), [])

    async def test_a_row_that_is_not_valid_is_logged_once(self):
        self.add(name="broken")
        with self.assertLogs("ConfigGroupManager", "WARNING") as logs:
            for _ in range(3):
                await self.server.config_groups.check()
        self.assertEqual(len(logs.output), 1, logs.output)


class ApiTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()

    async def test_create_list_update_delete(self):
        response = await self.admin.post("/api/servers/test1/config-groups", {
            "name": "weekend", "description": "Double points on the weekend",
            "config_values": {"SkillMode": 2, "WeekendMessage": "Double points!"},
            "mode": "on"})
        self.assertEqual(response.status, 201, response.text)
        created = response.json()
        self.assertTrue(created["active"])
        self.assertEqual(self.server.config.get("SkillMode"), 2)           # the running server has it now

        config = (await self.admin.get("/api/servers/test1/config")).json()
        item = {entry["key"]: entry for entry in config["items"]}["SkillMode"]
        self.assertEqual((item["source"], item["group"]), ("group", "weekend"))

        listed = (await self.admin.get("/api/servers/test1/config-groups")).json()
        self.assertEqual(listed["active"], ["weekend"])
        self.assertEqual([row["name"] for row in listed["items"]], ["weekend"])

        response = await self.admin.patch(f"/api/servers/test1/config-groups/{created['id']}", {
            "mode": "schedule", "weekdays": [5, 6]})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["weekdays"], [5, 6])

        response = await self.admin.patch(f"/api/servers/test1/config-groups/{created['id']}", {"mode": "off"})
        self.assertFalse(response.json()["active"])
        self.assertNotIn("WeekendMessage", self.server.config.merged())

        response = await self.admin.delete(f"/api/servers/test1/config-groups/{created['id']}")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual((await self.admin.get("/api/servers/test1/config-groups")).json()["items"], [])

    async def test_what_is_refused(self):
        base = {"name": "x", "config_values": {"SkillMode": 2}, "mode": "on"}
        cases = {
            "a schedule that says nothing": ({**base, "mode": "schedule"}, 400),
            "a key that is not one": ({**base, "config_values": {"no spaces": 1}}, 400),
            "a boolean for a number": ({**base, "config_values": {"SkillMode": True}}, 400),
            "nothing to set": ({**base, "config_values": {}}, 422),
            "a time that is not one": ({**base, "mode": "schedule", "daily_from": "8pm", "daily_until": "23:00"}, 422),
        }
        for label, (body, expected) in cases.items():
            with self.subTest(label):
                response = await self.admin.post("/api/servers/test1/config-groups", body)
                self.assertEqual(response.status, expected, response.text)
        self.assertEqual((await self.admin.post("/api/servers/test1/config-groups", base)).status, 201)
        self.assertEqual((await self.admin.post("/api/servers/test1/config-groups", base)).status, 409)

    async def test_a_number_over_a_formula_is_a_number(self):
        """"5" over a formula stayed text, and the rules that read the key failed while the group was on."""
        self.server.config.set_game_default("boss_points", "10 if server.players > 10 else 5")
        body = {"name": "xmas", "config_values": {"boss_points": "5"}, "mode": "on"}
        response = await self.admin.post("/api/servers/test1/config-groups", body)
        self.assertEqual(response.status, 400, response.text)
        self.assertIn("is a formula", response.text)
        response = await self.admin.post("/api/servers/test1/config-groups", {**body, "config_values": {"boss_points": 5}})
        self.assertEqual(response.status, 201, response.text)
        self.assertEqual(self.server.config.get("boss_points"), 5)

    async def test_an_override_is_removed_while_a_group_sets_its_key(self):
        await self.admin.put("/api/servers/test1/config", {"values": {"SkillMode": 4}})
        await self.admin.post("/api/servers/test1/config-groups",
                              {"name": "xmas", "config_values": {"SkillMode": 2}, "mode": "on"})
        rows = {row["key"]: row for row in (await self.admin.get("/api/servers/test1/config")).json()["items"]}
        self.assertEqual((rows["SkillMode"]["source"], rows["SkillMode"]["override"]), ("group", 4))
        response = await self.admin.put("/api/servers/test1/config", {"values": {"SkillMode": None}})
        self.assertEqual(response.status, 200, response.text)
        rows = {row["key"]: row for row in (await self.admin.get("/api/servers/test1/config")).json()["items"]}
        self.assertEqual((rows["SkillMode"]["value"], rows["SkillMode"]["override"]), (2, None))
        self.assertNotEqual(rows["SkillMode"]["base"], 4)

    async def test_it_is_for_whoever_manages_the_server(self):
        viewer = await self.as_role("Viewer")
        self.assertEqual((await viewer.get("/api/servers/test1/config-groups")).status, 403)


if __name__ == "__main__":
    unittest.main()
