"""
Team kills: a teammate killed is sent as `team_kill` instead of `player_death` (PulseStats_IsTeamKill in
pulsestats_game.inc), so no rule of a kill rewards it, and the shipped packs take TeamKillPenalty away for it.
"""
import unittest

from tests.packs import ALL_PACKS, load_pack, start_pack_server
from tests.test_event_reports import ReportBase, reported
from tests.test_integration import A, B, FakeGameServer


def team_kill(seq, attacker=A, victim=B, weapon="ak47"):
    return {"name": "team_kill", "seq": seq, "data": {"attacker": attacker, "victim": victim, "weapon": weapon}}


class TeamKillTests(ReportBase):
    async def test_a_team_kill_costs_the_killer_and_rewards_nothing(self):
        await self.c.push_events(team_kill(1))
        self.assertEqual(self.stat("player", A, "skill"), 990)          # TeamKillPenalty 10
        self.assertEqual(self.stat("player", B, "skill"), 1000)         # the teammate loses nothing
        self.assertEqual(self.stat("player", A, "teamkills"), 1)
        self.assertEqual(self.stat("player", A, "kills"), 0)
        self.assertEqual(self.stat("player", A, "headshots"), 0)
        self.assertEqual(self.stat("player", B, "deaths"), 1)

    async def test_both_are_told(self):
        reply = await self.c.push_events(team_kill(1))
        messages = {n["recipient"]: n["message"] for n in reported(reply)[1]["notifications"]}
        self.assertEqual(messages["attacker"], "{green}[PulseStats]{default} You lost {red}10 point(s){default} for "
                                               "killing your teammate {lightgreen}Bob{default} (990).")
        self.assertEqual(messages["victim"], "{green}[PulseStats]{default} Your teammate {lightgreen}Alice{default} "
                                             "killed you and lost {red}10 point(s){default} for it.")

    async def test_the_penalty_is_a_setting(self):
        self.server.config.set_override("TeamKillPenalty", 3)
        await self.c.push_events(team_kill(1))
        self.assertEqual(self.stat("player", A, "skill"), 997)

    async def test_below_min_players_it_counts_nothing(self):
        self.server.config.set_override("MinPlayers", 5)
        await self.c.push_events(team_kill(1))
        self.assertEqual(self.stat("player", A, "skill"), 1000)


class ClassDeathTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_team_kill_is_a_death_of_the_class(self):
        handler, _repo = await start_pack_server(load_pack("tf2.json"), {"MinPlayers": 0})
        client = await FakeGameServer.connect(handler.server.bound_port)
        try:
            await client.connect_player(A, "Alice")
            await client.connect_player(B, "Bob")
            await client.request({"method": "push", "push": {
                "type": "info", "entity_type": "player", "target_name": B, "info_key": "current_class", "value": "scout"}})
            await client.push_events(team_kill(1, weapon="scattergun"))
            players = handler.server_manager.get_server_by_id(1).entity_manager.player_entity_type.entities
            self.assertEqual([players[B].get_stat_value(key) for key in ("deaths", "deaths_as_scout", "deaths_as_spy")],
                             [1, 1, 0])
        finally:
            await client.close()
            await handler.shutdown()


class EveryPackTests(unittest.TestCase):
    def test_every_death_stat_counts_a_team_kill(self):
        """`deaths` counts both events, so a stat that splits it up (deaths_as_<class>) has the same rule for both."""
        for path in ALL_PACKS:
            for stat in load_pack(path)["stats"]:
                events = stat["value_config"].get("events") or {}
                death = events.get("player_death")
                if stat["entity_type"] == "player" and stat["stat_key"].startswith("deaths") and death:
                    with self.subTest(pack=path.name, stat=stat["stat_key"]):
                        self.assertEqual(events.get("team_kill"), death)


    def test_every_source_pack_has_it(self):
        """The packs built on css_default or source_default inherit the event, the penalty and the stat."""
        for name in ("css_default", "source_default", "tf2", "csgo", "dods", "l4d2", "hl2mp", "insmod"):
            with self.subTest(pack=name):
                pack = load_pack(name + ".json")
                self.assertIn("team_kill", [e["event_name"] for e in pack["events"]])
                self.assertIn("TeamKillPenalty", pack["server_config"])
                skill = next(s for s in pack["stats"] if s["entity_type"] == "player" and s["stat_key"] == "skill")
                self.assertIn("team_kill", skill["value_config"]["events"])


if __name__ == "__main__":
    unittest.main()
