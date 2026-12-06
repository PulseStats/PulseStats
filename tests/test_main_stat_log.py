"""
Why a player's main stat is what it is (#363).

Every gameplay change of the stat the server ranks players by (`Server.main_stat`, skill in the shipped packs) is
logged with the event that caused it, so a profile can say where 1,100 points came from: so much from kills, so
much lost to deaths. Other stats are not logged (the periods already count them), and neither is an admin's edit.
Every type's main stat is, not only the players': a weapon's kills, a map's rounds.
"""
import unittest
from datetime import timedelta

from tests.test_integration import A, B, death
from tests.test_web_api import WebBase


class MainStatLogTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)

    def logged(self, target):
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(target)
        return [row for row in self.repo.stat_changes if row["entity_id"] == player.id]

    async def test_a_kill_logs_the_skill_it_gave_with_the_event(self):
        await self.game.push_events(death(1, A, B))
        await self.server.flush()
        rows = self.logged(A)
        self.assertEqual([(row["reason"], row["delta"], row["value"]) for row in rows], [("player_death", 5, 1005)])
        skill = self.server.entity_manager.player_entity_type.stats["skill"]
        self.assertEqual(rows[0]["stat_id"], skill.id)
        # kills moved too, but only the main stat has a log
        self.assertEqual({row["stat_id"] for row in rows}, {skill.id})

    async def test_a_plugin_push_says_what_it_was_for(self):
        for reason in ("boss_bonus", None):
            push = {"type": "entity_stat", "entity_type": "player", "target_name": A, "stat_key": "skill",
                    "operation": "increment", "value": 3}
            if reason:
                push["reason"] = reason
            reply = await self.game.request({"method": "push", "push": push})
            self.assertTrue(reply["success"], reply)
        await self.server.flush()
        self.assertEqual([row["reason"] for row in self.logged(A)], ["boss_bonus", "push"])

    async def test_a_failed_flush_keeps_the_log_for_the_next_one(self):
        await self.game.push_events(death(1, A, B))
        write = self.repo.write_batch

        def failing(batch):
            raise RuntimeError("database down")
        self.repo.write_batch = failing
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = write
        await self.server.flush()
        self.assertEqual(len(self.logged(A)), 1)

    async def test_the_profile_says_where_the_points_came_from(self):
        await self.game.push_events(death(1, A, B), death(2, A, B))
        await self.game.request({"method": "push", "push": {
            "type": "entity_stat", "entity_type": "player", "target_name": A, "stat_key": "skill",
            "operation": "decrement", "value": 4, "reason": "penalty"}})
        await self.server.flush()
        payload = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes")).json()
        self.assertEqual(payload["stat"]["stat_key"], "skill")
        self.assertEqual(payload["total"], 3)
        self.assertEqual([item["reason"] for item in payload["items"]], ["penalty", "player_death", "player_death"])
        reasons = {entry["reason"]: entry for entry in payload["reasons"]}
        # the two kills add up to what the skill is now, less the 1000 it started at and the penalty
        skill = self.stat("player", A, "skill")
        self.assertEqual((reasons["player_death"]["total"], reasons["player_death"]["changes"]), (skill - 1000 + 4, 2))
        self.assertEqual(reasons["penalty"]["total"], -4)
        death_name = self.server.event_manager.get_event_by_name("player_death").event_displayname
        self.assertEqual(reasons["player_death"]["name"], death_name)
        only = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes", reason="penalty")).json()
        self.assertEqual(only["total"], 1)

    async def test_every_type_logs_its_own_main_stat(self):
        await self.game.push_events(death(1, A, B))
        await self.server.flush()
        weapon = self.server.entity_manager.get_entity_type(code="weapon")
        main = self.server.main_stat(weapon)
        ak = next(entity for entity in weapon.entities.values()
                  if any(row["entity_id"] == entity.id for row in self.repo.stat_changes))
        rows = [row for row in self.repo.stat_changes if row["entity_id"] == ak.id]
        self.assertEqual({row["stat_id"] for row in rows}, {main.id})
        self.assertEqual(rows[0]["reason"], "player_death")

        payload = (await self.web.get(f"/api/servers/test1/entities/weapon/{ak.target_name}/stat-changes")).json()
        self.assertEqual(payload["stat"]["stat_key"], main.stat_key)
        self.assertEqual(payload["total"], 1)
        self.assertNotIn("player", payload["items"][0])       # its own changes: nobody else's to name
        missing = await self.web.get("/api/servers/test1/entities/weapon/no_such_weapon/stat-changes")
        self.assertEqual(missing.status, 404)

    async def test_a_change_says_the_period_it_happened_in(self):
        """The finest period open then: the map rather than the day (#363)."""
        await self.game.push_events(death(1, A, B))
        await self.server.flush()
        finest = self.server.period_manager.finest_open()
        rows = self.logged(A)
        self.assertEqual(rows[0]["period_id"], finest.id if finest is not None else None)
        payload = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes")).json()
        period = payload["items"][0]["period"]
        if finest is None:
            self.assertIsNone(period)
        else:
            self.assertEqual((period["id"], period["kind"]), (finest.id, finest.kind))

    async def test_a_reason_has_a_leaderboard(self):
        """Who got the most skill from a kill, and who lost the most to them."""
        self.server.config.set_override("SkillMode", 1)       # the victim loses 3/4 of what the killer gains
        await self.game.push_events(death(1, A, B), death(2, A, B), death(3, B, A))
        await self.server.flush()
        url = "/api/servers/test1/entity-types/player/stat-change-ranking"
        payload = (await self.web.get(url, reason="player_death")).json()
        self.assertEqual(payload["name"], self.server.event_manager.get_event_by_name("player_death").event_displayname)
        rows = {row["target_name"]: row for row in payload["items"]}
        self.assertEqual(payload["items"][0]["target_name"], A)        # two kills: the most gained
        self.assertEqual(rows[A]["changes"], 3)                        # two kills, one death
        self.assertGreater(rows[A]["gained"], rows[B]["gained"])
        lost = (await self.web.get(url, reason="player_death", order="lost")).json()
        self.assertEqual(lost["items"][0]["target_name"], B)           # died twice
        none = (await self.web.get(url, reason="nothing_like_it")).json()
        self.assertEqual(none["total"], 0)
        weapon = (await self.web.get("/api/servers/test1/entity-types/weapon/stat-change-ranking",
                                     reason="player_death")).json()
        self.assertGreaterEqual(weapon["total"], 1)                    # the weapon's kills, from the same kills
        bad = await self.web.get(url, reason="player_death", order="nope")
        self.assertEqual(bad.status, 422)
        # #500: within a time
        stamps = sorted(row["changed_at"] for row in self.repo.stat_changes)
        later = (stamps[-1] + timedelta(seconds=1)).isoformat() + "Z"
        self.assertEqual((await self.web.get(url, reason="player_death", since=later)).json()["total"], 0)
        self.assertEqual((await self.web.get(url, reason="player_death", until=later)).json()["total"], payload["total"])

    async def test_the_log_can_be_searched(self):
        """#500: a time range or a period, gains or losses only, the order - and the reasons follow the search."""
        await self.game.push_events(death(1, A, B), death(2, A, B))
        await self.game.request({"method": "push", "push": {
            "type": "entity_stat", "entity_type": "player", "target_name": A, "stat_key": "skill",
            "operation": "decrement", "value": 4, "reason": "penalty"}})
        await self.server.flush()
        url = f"/api/servers/test1/players/{A}/stat-changes"

        gained = (await self.web.get(url, direction="gained")).json()
        self.assertEqual((gained["total"], [entry["reason"] for entry in gained["reasons"]]), (2, ["player_death"]))
        lost = (await self.web.get(url, direction="lost")).json()
        self.assertEqual(([item["delta"] for item in lost["items"]], [entry["reason"] for entry in lost["reasons"]]),
                         ([-4.0], ["penalty"]))
        biggest_loss = (await self.web.get(url, order="lost")).json()
        self.assertEqual(biggest_loss["items"][0]["reason"], "penalty")
        oldest = (await self.web.get(url, order="oldest")).json()
        self.assertEqual(oldest["items"][-1]["reason"], "penalty")

        stamps = sorted(row["changed_at"] for row in self.logged(A))
        later = stamps[-1] + timedelta(seconds=1)
        self.assertEqual((await self.web.get(url, since=later.isoformat() + "Z")).json()["total"], 0)
        window = (await self.web.get(url, since=stamps[0].isoformat() + "Z", until=later.isoformat() + "Z")).json()
        self.assertEqual(window["total"], 3)
        future = (await self.web.get(url, since=later.isoformat() + "Z")).json()
        self.assertEqual(future["reasons"], [])

        # a period is the time it was open
        self.repo.periods[9999] = {"id": 9999, "kind": "map", "server_id": self.server.id,
                                   "started_at": stamps[0], "ended_at": later}
        during = (await self.web.get(url, period=9999)).json()
        self.assertEqual((during["total"], during["search"]["period"]["id"]), (3, 9999))
        self.repo.periods[9999]["started_at"] = later
        self.assertEqual((await self.web.get(url, period=9999)).json()["total"], 0)
        self.assertEqual((await self.web.get(url, period=123456)).status, 404)
        self.assertEqual((await self.web.get(url, direction="sideways")).status, 422)

    async def test_old_rows_go_with_the_cleanup(self):
        await self.game.push_events(death(1, A, B))
        await self.server.flush()
        self.assertEqual(self.repo.cleanup_stat_changes(1), 0)
        logged = len(self.repo.stat_changes)                        # the killer's skill, the weapon's kills...
        self.assertGreaterEqual(logged, 1)
        self.assertEqual(self.repo.cleanup_stat_changes(-1), logged)  # a cutoff in the future: everything is old


if __name__ == "__main__":
    unittest.main()
