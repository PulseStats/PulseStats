"""
The 10 skill points of a won award (player.skill on award_given), in every pack that gives them: an award for doing
badly - most team kills, or the most of an action that costs skill - is shown like any other but pays nothing.
"""
import unittest
from datetime import timedelta

from pulsestats.resolvers.Evaluator import Evaluator
from tests.packs import ALL_PACKS, load_pack, start_pack_server
from tests.test_integration import A, B, FakeGameServer


def skill_events(pack):
    skill = next(s for s in pack["stats"] if s["entity_type"] == "player" and s["stat_key"] == "skill")
    return skill["value_config"]["events"]


PAYING_PACKS = [path for path in ALL_PACKS if "award_given" in skill_events(load_pack(path))]


def fixed_points(pack, value):
    """A rule's fixed points: a number, or a `config.<key>` naming one of the pack's server_config defaults."""
    if isinstance(value, str) and value.startswith("config."):
        value = (pack.get("server_config") or {}).get(value[len("config."):])
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def costly_events(pack):
    """The events that only take skill away: fixed negative points, or the team kill's penalty."""
    return {name for name, rule in skill_events(pack).items()
            if isinstance(rule, dict) and ("decrement" in rule
                                           or (points := fixed_points(pack, rule.get("increment"))) is not None
                                           and points < 0)}


def unflattering_awards(pack):
    """The player awards ranking deaths, suicides, or how often a player did something that costs skill."""
    costly = costly_events(pack)
    stats = {"deaths", "suicides"} | {
        s["stat_key"] for s in pack["stats"] if s["entity_type"] == "player"
        and (events := set((s["value_config"].get("events") or {}))) and events <= costly}
    return {a["award_key"] for a in pack["awards"] if a["entity_type"] == "player" and a.get("value_expression") in stats}


class AwardSkillTests(unittest.IsolatedAsyncioTestCase):
    def test_an_award_for_doing_badly_pays_nothing(self):
        self.assertTrue(PAYING_PACKS)
        for path in PAYING_PACKS:
            pack = load_pack(path)
            condition = skill_events(pack)["award_given"]["increment"][0]["if"]
            unflattering = unflattering_awards(pack)
            self.assertLessEqual({"most_deaths", "most_suicides", "most_teamkills"}, unflattering)
            for award in pack["awards"]:
                with self.subTest(pack=path.name, award=award["award_key"]):
                    event = {"award_rank": 1, "award_key": award["award_key"]}
                    self.assertEqual(bool(Evaluator.evaluate(condition, {"event": event})),
                                     award["award_key"] not in unflattering)

    async def close_the_day(self, name, *events):
        """Alice's skill before the events, after them, and once the day has given its awards; and what she was told."""
        handler, _repo = await start_pack_server(load_pack(name), {"MinPlayers": 0})
        client = None
        try:
            server = handler.server_manager.get_server_by_id(1)
            client = await FakeGameServer.connect(handler.server.bound_port)
            await client.connect_player(A, "Alice", userid=11)
            await client.connect_player(B, "Bob", userid=12)
            skill = lambda: server.entity_manager.player_entity_type.entities[A].get_stat_value("skill")  # noqa: E731
            values = [skill()]
            for seq, (event, data) in enumerate(events, start=1):
                reply = await client.push_events({"name": event, "seq": seq, "data": data})
                self.assertEqual(reply["data"]["errors"], [])
            values.append(skill())
            periods = server.period_manager
            await periods.close_period("day", periods.open["day"].started_at + timedelta(days=1))
            await client.get_entity("player", A)        # what the daemon sent on its own is read before a reply
            values.append(skill())
            told = [n["message"] for notify in client.notified for n in notify.get("notifications") or []]
            return values, [message for message in told if "for receiving the award" in message]
        finally:
            if client is not None:
                await client.close()
            await handler.shutdown()

    async def test_the_top_team_killer_does_not_get_the_penalty_back(self):
        for name in ("css_default.json", "source_default.json", "tf2.json"):
            with self.subTest(pack=name):
                values, told = await self.close_the_day(name, ("team_kill", {"attacker": A, "victim": B, "map": "m"}))
                self.assertEqual(values, [1000, 990, 990])
                self.assertEqual(told, [])

    async def test_a_good_award_still_pays(self):
        values, told = await self.close_the_day("css_default.json", ("planted_the_bomb", {"attacker": A, "map": "m"}))
        self.assertEqual(values, [1000, 1010, 1020])
        self.assertEqual(len(told), 1)


if __name__ == "__main__":
    unittest.main()
