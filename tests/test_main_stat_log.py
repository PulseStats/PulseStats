"""
Why a player's main stat is what it is (#363).

Every gameplay change of the stat the server ranks players by (`Server.main_stat`, skill in the shipped packs) is
logged with the event that caused it, so a profile can say where 1,100 points came from: so much from kills, so
much lost to deaths. Other stats are not logged (the periods already count them), and neither is an admin's edit.
Every type's main stat is, not only the players': a weapon's kills, a map's rounds.
"""
import unittest
from datetime import timedelta

from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from pulsestats.utils.common import utcnow
from tests.MemoryWebRepository import MemoryWebRepository
from tests.packs import load_pack, start_pack_server
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase
from tests.WebClient import WebClient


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

    async def test_a_flush_stored_without_an_answer_logs_each_change_once(self):
        await self.game.push_events(death(1, A, B))
        write = self.repo.write_batch

        def lost(batch):
            write(batch)
            raise RuntimeError("Lost connection to MySQL server during query")
        self.repo.write_batch = lost
        with self.assertRaises(RuntimeError):
            await self.server.flush()
        self.repo.write_batch = write
        await self.game.push_events(death(2, A, B))
        await self.server.flush()
        self.assertEqual(len(self.logged(A)), 2)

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


class ChangesOfAPeriodTests(unittest.IsolatedAsyncioTestCase):
    """
    `?period=`: an event's time is the game server's, in whole seconds, and a change's is the daemon's, so the kill
    that ends a round is logged after the round's `ended_at`.
    """

    async def start(self, **round_type):
        pack = load_pack("css_default.json")
        next(row for row in pack["period_types"] if row["kind"] == "round").update(round_type)
        handler, self.repo = await start_pack_server(pack, {"MinPlayers": 0})
        self.addAsyncCleanup(handler.shutdown)
        self.repo.settings.update(Config.flat_defaults())
        app = create_app(handler, admin_password="admin-password-1")
        app.state.context = WebContext(handler, MemoryWebRepository(self.repo))
        self.web = WebClient(app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        self.server = handler.server_manager.servers[1]
        for userid, (target, name) in enumerate(((A, "Alice"), (B, "Bob")), start=1):
            await self.server.player_manager.add_player(target, name, "10.0.0.1", userid)

    async def event(self, name, behind=0, **data):
        """An event as the plugin sends it: GetTime(), on a clock `behind` seconds late."""
        occurred_at = utcnow().replace(microsecond=0) - timedelta(seconds=behind)
        await self.server.event_manager.process_event(name, data, occurred_at=occurred_at)

    async def play(self, behind=0, map_name="de_dust2"):
        """A map: a kill before its round, two during it (the last one ends it), one after it."""
        await self.event("map_start", behind, map=map_name)
        game_map = self.server.period_manager.open["map"].id
        await self.kill(behind)
        await self.event("round_start", behind, map=map_name)
        game_round = self.server.period_manager.open["round"].id
        await self.kill(behind)
        await self.kill(behind)
        await self.event("round_end", behind, map=map_name, team="ct", winner="ct")
        await self.kill(behind)
        await self.event("map_end", behind, map=map_name)
        await self.server.flush()
        return game_map, game_round

    async def kill(self, behind=0):
        await self.event("player_death", behind, attacker=A, victim=B, weapon="ak47")

    async def kills_of(self, period):
        """Alice's kills in the log of `period`, its reasons and its ranking, which must agree."""
        log = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes", period=period,
                                  reason="player_death")).json()
        reasons = {entry["reason"]: entry["changes"] for entry in log["reasons"]}
        ranking = (await self.web.get("/api/servers/test1/entity-types/player/stat-change-ranking", period=period,
                                      reason="player_death")).json()
        ranked = {row["target_name"]: row["changes"] for row in ranking["items"]}
        self.assertEqual((reasons.get("player_death", 0), ranked.get(A, 0)), (log["total"], log["total"]))
        return log["total"]

    async def test_a_map_by_its_name_is_every_time_it_was_played(self):
        """`?period=map:de_dust2`: what was done on de_dust2, every time - not one period of it."""
        await self.start()
        await self.play()
        await self.play(map_name="cs_office")
        await self.play()
        self.assertEqual(await self.kills_of("map:de_dust2"), 8)
        self.assertEqual(await self.kills_of("map:cs_office"), 4)
        self.assertEqual(await self.kills_of("map:de_nuke"), 0)
        scopes = (await self.web.get("/api/servers/test1/periods/scopes", kind="map")).json()["items"]
        self.assertEqual({row["target_name"]: row["periods"] for row in scopes}, {"de_dust2": 2, "cs_office": 1})
        # every reason at once: who gained the most on de_dust2, all its plays together (the periods page links it)
        whole = (await self.web.get("/api/servers/test1/entity-types/player/stat-change-ranking",
                                    period="map:de_dust2")).json()
        self.assertEqual(whole["name"], "Every reason")
        # the 8 kills and what else moved it there (the rounds won): more than the kills alone
        self.assertGreater({row["target_name"]: row["changes"] for row in whole["items"]}[A], 8)
        # the periods page searched by the map: every time de_dust2 was played, and nothing else
        listed = (await self.web.get("/api/servers/test1/periods", kind="map", scope="de_dust2", state="closed")).json()
        self.assertEqual(listed["total"], 2)
        self.assertEqual({row["scope_target_name"] for row in listed["items"]}, {"de_dust2"})
        log = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes", period="map:de_dust2")).json()
        self.assertEqual((log["search"]["period"]["key"], log["search"]["period"]["periods"]), ("map:de_dust2", 2))
        # a kind the server does not have is refused, not read as "nothing"
        refused = await self.web.get(f"/api/servers/test1/players/{A}/stat-changes", period="nope:de_dust2")
        self.assertEqual(refused.status, 400)

    async def test_a_round_has_the_kill_that_ended_it_and_a_map_its_rounds(self):
        await self.start()
        game_map, game_round = await self.play()
        self.assertEqual((await self.kills_of(game_round), await self.kills_of(game_map)), (2, 4))

    async def test_a_game_server_whose_clock_is_late(self):
        await self.start()
        game_map, game_round = await self.play(behind=45)
        self.assertEqual((await self.kills_of(game_round), await self.kills_of(game_map)), (2, 4))

    async def test_a_day_is_the_time_it_was_open(self):
        await self.start()
        day = self.server.period_manager.open["day"].id
        await self.play()
        self.assertEqual(await self.kills_of(day), 4)
        self.repo.periods[day]["ended_at"] = self.repo.stat_changes[0]["changed_at"]
        self.assertEqual(await self.kills_of(day), 0)            # the map is inside it, what came after it is not

    async def test_a_round_that_is_not_inside_its_map_is_the_time_it_was_open(self):
        """The zombie packs' rounds have no level: their changes are stored with the map."""
        await self.start(level=None, scope_role=None)
        _map, game_round = await self.play()
        kills = [row for row in self.repo.stat_changes if row["reason"] == "player_death"]
        self.assertNotIn(game_round, {row["period_id"] for row in kills})
        self.assertGreaterEqual(await self.kills_of(game_round), 2)

    async def test_a_round_from_before_rounds_were_inside_their_map(self):
        await self.start()
        game_map, game_round = await self.play()
        self.repo.periods[game_round]["parent_id"] = self.repo.periods[game_map]["parent_id"]
        for row in self.repo.stat_changes:
            row["period_id"] = game_map
        self.assertGreaterEqual(await self.kills_of(game_round), 2)


if __name__ == "__main__":
    unittest.main()
