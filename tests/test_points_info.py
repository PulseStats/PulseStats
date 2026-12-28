"""
`get points` (the game's !pointsinfo): what each action gives, from the pack's points_list, or from its skill formulas.
"""
from __future__ import annotations

import unittest

from tests.packs import ALL_PACKS, load_pack, start_pack_server
from tests.test_integration import FakeGameServer
from tests.test_ze_scoring import ALICE, BOB, ZeServer


class ZePointsTests(ZeServer):
    async def listed(self):
        reply = await self.client.request({"method": "get", "get": {"type": "points"}})
        self.assertTrue(reply["success"], reply)
        self.answer = reply["data"]
        return {line["label"]: line["value"] for group in self.answer["groups"] for line in group["lines"]}

    async def play(self, name):
        await self.client.request({"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": "current_map",
                                                              "value": name}})
        await self.push("map_start", map=name)

    async def test_the_list_is_what_is_paid(self):
        await self.start(crowd_full_players=8, solo_win_points=15, duo_win_points=10, trio_win_points=5)
        await self.play("ze_test")
        self.entity("map", "ze_test").set_stat_value("worth", 1.0)
        listed = await self.listed()
        self.assertEqual([group["name"] for group in self.answer["groups"]],
                         ["Winning a round", "Bosses", "As a human", "As a zombie", "Points you lose"])
        self.assertEqual((self.answer["map"], self.answer["players"]), ("ze_test", 4))
        self.assertEqual({key: listed[key] for key in ("Round win", "Solo win, on top", "Duo win, on top", "Trio win, on top",
                                                       "Top hitter, a hard boss")},
                         {"Round win": "13", "Solo win, on top": "8", "Duo win, on top": "5", "Trio win, on top": "3",
                          "Top hitter, a hard boss": "4"})
        self.assertNotIn("Zombies win", listed)                                    # 0 on a Normal map: left out
        self.assertNotIn("Killing a zombie", listed)
        before = self.points()[0]
        await self.push("round_top_defender", player=BOB, team="humans", map="ze_test", rank=1)
        self.assertEqual(str(self.points()[0] - before), listed["Top defender #1"])
        await self.push("player_infect", attacker=ALICE, victim=BOB)
        self.assertEqual(self.stat("player", ALICE, "skill"), 1000 + int(listed["Infecting a human"]))

    async def test_it_follows_the_kind_of_map(self):
        await self.start()
        await self.describe(ze_knife="Knife Mode")
        await self.play("ze_knife")
        listed = await self.listed()
        self.assertEqual((listed["Round win"], listed["Zombies win"], listed["Infecting a human"],
                          listed["Killing a zombie with a knife"]), ("3", "1", "2", "2"))
        self.assertNotIn("Top defender #1", listed)

    async def test_a_server_words_and_hides_its_lines(self):
        await self.start()
        self.server.config.set_override("css_zescape.points_list.boss", "")
        self.server.config.set_override("css_zescape.points_list.humans", "Defending: {config.no_such_key.x} | Playing: {1 + 1} a round")
        listed = await self.listed()
        self.assertEqual([group["group"] for group in self.answer["groups"]], ["round", "humans", "zombies", "losses"])
        self.assertEqual(listed["Playing"], "2 a round")
        self.assertNotIn("Defending", listed)                                      # a line that cannot be worked out


class PackPointsTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_list_of_another_pack_of_the_game_is_not_told(self):
        """css_default and css_ze are one game: loading the second gives its config to a server that runs the first."""
        from pulsestats.api.game import points
        ze = {key: value for key, value in load_pack("css_ze.json")["server_config"].items() if key.startswith("css_zescape.")}
        handler, _repo = await start_pack_server(load_pack("css_default.json"), config=ze)
        self.addAsyncCleanup(handler.shutdown)
        server = handler.server_manager.get_server_by_id(1)
        self.assertEqual(points.lists(server), ("", {}))
        self.assertIn("Headshot", [line["label"] for group in points.points(server)["groups"] for line in group["lines"]])
        server.config.set_override("points_list.own", "Something: 5")
        self.assertEqual(points.points(server)["groups"], [{"group": "own", "name": "Own", "lines": [{"label": "Something", "value": "5"}]}])

    async def test_every_pack_has_something_to_say(self):
        for path in ALL_PACKS:
            with self.subTest(pack=path.name):
                handler, _repo = await start_pack_server(load_pack(path))
                client = await FakeGameServer.connect(handler.server.bound_port)
                try:
                    reply = await client.request({"method": "get", "get": {"type": "points"}})
                    self.assertTrue(reply["success"], reply)
                    lines = [line for group in reply["data"]["groups"] for line in group["lines"]]
                    self.assertGreater(len(lines), 3)
                    self.assertFalse([line for line in lines if "{" in line["value"] or not line["label"] or len(line["label"]) > 60])
                finally:
                    await client.close()
                    await handler.shutdown()

    async def test_every_line_of_a_list_works(self):
        """None is dropped for a formula that fails: a 0 is the only reason a shipped line is not shown."""
        from pulsestats.api.game import points
        from pulsestats.resolvers.Evaluator import Evaluator
        for name in ("css_ze.json", "css_zombie.json"):
            handler, _repo = await start_pack_server(load_pack(name))
            server = handler.server_manager.get_server_by_id(1)
            client = await FakeGameServer.connect(handler.server.bound_port)
            await client.push_events({"name": "map_start", "seq": 1, "data": {"map": "ze_test"}})
            await client.close()
            context = {**points._context(server), "map": points.ContextResolver.to_view(
                server.entity_manager.get_entity_type(code="map").get_entity_by_targetname("ze_test"))}
            prefix, listed = points.lists(server)
            self.assertEqual((prefix, len(listed)), {"css_ze.json": ("css_zescape.", 5), "css_zombie.json": ("css_zombie.", 2)}[name])
            for value in listed.values():
                for line in value.split("|"):
                    given = points._GIVEN.search(line.partition(":")[0])
                    fields = points._given(given.group(1)) if given else {}
                    here = {**context, "event": {**context["event"], **fields}, "variables": fields}
                    for token in points._TOKEN.findall(line):
                        with self.subTest(pack=name, line=line.strip()):
                            Evaluator.evaluate(token, here)
            await handler.shutdown()
