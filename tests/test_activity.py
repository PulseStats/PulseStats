"""
The Activity tab (api/web/activity.py): the event log of a server told as sentences, by what each pack says of its events.
"""
from __future__ import annotations

import unittest
from datetime import timedelta

from pulsestats.api.web import activity
from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer

ADMIN_PASSWORD = "a-long-test-password"
ALICE, BOB, CARL = (f"7656119800000000{n}" for n in range(1, 4))


class ActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler, self.repo = await start_pack_server(load_pack("css_ze.json"))
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.game = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(self.game.close)
        for userid, (steam, name) in enumerate(((ALICE, "Alice"), (BOB, "Bob"), (CARL, "Carl")), start=11):
            await self.game.connect_player(steam, name, userid=userid)
        self.repo.settings.update(Config.flat_defaults())
        app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        app.state.context = WebContext(self.handler, MemoryWebRepository(self.repo))
        self.web = WebClient(app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        self.seq = 0

    async def push(self, name, **data):
        self.seq += 1
        reply = await self.game.push_events({"name": name, "seq": self.seq, "data": data})
        self.assertEqual(reply["data"]["errors"], [], name)

    async def told(self, **query):
        await self.server.flush()
        response = await self.web.get("/api/servers/test1/activity-log", **query)
        self.assertEqual(response.status, 200, response.text)
        self.page = response.json()
        return ["".join(part["text"] for part in item["parts"]) for item in self.page["items"]]

    async def test_it_tells_what_happened_newest_first(self):
        await self.push("map_start", map="ze_test")
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90", headshot=True)
        await self.push("player_death", victim=ALICE, weapon="p90")
        await self.push("player_infect", attacker=ALICE, victim=CARL, mother=False)
        await self.push("player_infect", victim=ALICE, mother=True)
        await self.push("map_nominated", player=BOB, map="ze_mako")
        await self.push("next_map", map="ze_mako")
        await self.push("round_end", winner="humans", map="ze_test", duration=300)
        self.assertEqual((await self.told())[:8], [
            "Round won by humans", "The next map is ze_mako", "Bob nominated ze_mako", "Alice became the Mother Zombie",
            "Alice infected Carl", "Alice died", "Bob killed Alice with p90 (headshot)", "The map changed to ze_test"])
        self.assertIn("Alice joined", await self.told(group="joins"))
        self.assertEqual(await self.told(group="nominations"), ["Bob nominated ze_mako"])
        self.assertEqual(self.page["items"][0]["parts"], [
            {"text": "Bob", "entity_type": "player", "target_name": BOB, "image": None}, {"text": " nominated "},
            {"text": "ze_mako", "entity_type": "map", "target_name": "ze_mako",
             "image": "/api/images/games/css/maps/ze_mako.jpg"}])
        self.assertLessEqual({"joins", "kills", "infections", "maps", "nominations", "rounds", "bosses"}, set(self.page["groups"]))

    async def test_the_servers_page_links_to_its_next_map(self):
        await self.push("next_map", map="ze_mako")
        page = (await self.web.get("/api/servers/test1")).json()
        info = next(one for one in page["entity"]["infos"] if one["info_key"] == "next_map")
        self.assertEqual((info["value"], info["entity_type"]), ("ze_mako", "map"))

    async def test_a_search_by_player_map_or_weapon(self):
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="ak47")
        await self.push("player_death", attacker=CARL, victim=ALICE, weapon="p90")
        await self.push("map_nominated", player=BOB, map="ze_mako")
        self.assertEqual(await self.told(q="mako"), ["Bob nominated ze_mako"])
        self.assertEqual(await self.told(q="bob"), ["Bob nominated ze_mako", "Bob killed Alice with ak47",
                                                    "Bob killed Alice with p90", "Bob joined"])
        self.assertEqual(await self.told(q=CARL, group="kills"), ["Carl killed Alice with p90"])
        self.assertEqual(await self.told(q="bob p90"), ["Bob killed Alice with p90"])      # both of them
        self.assertEqual(await self.told(q="nobody"), [])
        self.assertEqual(await self.told(q="z%o"), [])                                     # what was typed, no pattern

    async def test_the_advanced_search(self):
        for name, killer in (("ze_a", BOB), ("ze_b", CARL)):
            await self.push("map_start", map=name)
            await self.push("round_start", map=name)
            await self.push("player_death", attacker=killer, victim=ALICE, weapon="p90")
            await self.push("round_end", winner="humans", map=name, duration=60)
            await self.push("map_end", map=name)
            # a map a minute: the periods are kept to the second
            for row in [*self.repo.periods.values()]:
                row["started_at"] -= timedelta(minutes=1)
                row["ended_at"] = row["ended_at"] and row["ended_at"] - timedelta(minutes=1)
            await self.server.flush()
            for row in self.repo.events:
                row["occurred_at"] -= timedelta(minutes=1)
        await self.push("player_death", attacker=ALICE, victim=BOB, weapon="p90")
        kills = {"group": "kills"}
        self.assertEqual(await self.told(**kills, period="map:ze_a"), ["Bob killed Alice with p90"])
        self.assertEqual(await self.told(**kills, period="map:ze_nowhere"), [])
        rounds = sorted(one["id"] for one in self.repo.periods.values() if one["kind"] == "round")
        self.assertEqual(await self.told(**kills, period=str(rounds[1])), ["Carl killed Alice with p90"])
        self.assertEqual(await self.told(by="bob"), ["Bob killed Alice with p90", "Bob joined"])
        self.assertEqual(await self.told(to="bob"), ["Alice killed Bob with p90"])
        self.assertEqual(await self.told(by="carl", to="alice", q="p90"), ["Carl killed Alice with p90"])
        self.assertEqual(await self.told(event="round_end", period="map:ze_b"), ["Round won by humans"])
        self.assertIn({"event": "round_end", "display_name": "Round end", "group": "rounds"},
                      [{**one, "display_name": "Round end"} for one in self.page["events"]])
        self.assertEqual((await self.web.get("/api/servers/test1/activity-log", period="999999")).status, 404)
        self.assertEqual((await self.web.get("/api/servers/test1/activity-log", period="nokind:x")).status, 400)

    async def test_a_hidden_player_is_not_found(self):
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        await self.server.flush()
        bob = self.server.entity_manager.player_entity_type.get_entity_by_targetname(BOB)
        self.repo.players[bob.id]["hide_profile"] = True
        for asked in ("bob", BOB):
            self.assertEqual(await self.told(q=asked), [])
        self.assertEqual(await self.told(q="alice", group="kills"), ["Hidden player killed Alice with p90"])

    async def more(self, index=0):
        item = self.page["items"][index]
        response = await self.web.get(f"/api/servers/test1/activity-log/{item['id']}")
        self.assertEqual(response.status, 200, response.text)
        return item, response.json()

    async def test_view_more_of_a_boss_fight(self):
        await self.push("map_start", map="ze_test")
        base = {"boss": "Bahamut", "map": "ze_test", "humans_count": 2, "zombies_count": 1}
        end = {"max_health": 5000, "dealt": 5000, "hitters": 2, "duration": 65}
        await self.push("boss_start", **base, max_health=5000)
        await self.push("boss_dead", **base, **end, team="humans")
        for rank, (one, hits) in enumerate(((BOB, 40), (CARL, 10)), 1):
            await self.push("boss_fight_end", attacker=one, **base, **end, rank=rank, hits=hits, share=hits / 50)
        self.assertEqual(await self.told(group="bosses"), ["The humans took down Bahamut", "The fight against Bahamut began"])
        item, more = await self.more()
        self.assertTrue(item["more"])
        self.assertEqual({fact["label"]: "".join(part["text"] for part in fact["parts"]) for fact in more["facts"]},
                         {"Lasted": "1m 05s", "Health": "5000", "Damage dealt": "5000", "Players who hit it": "2",
                          "Humans": "2", "Zombies": "1", "Map": "ze_test"})
        self.assertEqual(["".join(part["text"] for part in line) for line in more["list"]],
                         ["Bob 40 hits (80% of the damage)", "Carl 10 hits (20% of the damage)"])
        self.assertIsNone(more["period"])

    async def test_view_more_of_a_map_and_a_round(self):
        await self.push("map_start", map="ze_test")
        await self.push("round_start", map="ze_test")
        await self.push("player_infect", attacker=ALICE, victim=CARL, mother=False)
        await self.push("round_end", winner="zombies", map="ze_test", duration=300)
        await self.push("map_end", map="ze_test")
        self.assertEqual((await self.told())[:5], ["ze_test ended", "Round won by zombies", "Alice infected Carl",
                                                   "A new round began", "The map changed to ze_test"])
        for index, kind in ((0, "map"), (1, "round"), (3, "round"), (4, "map")):
            _item, more = await self.more(index)
            self.assertEqual(more["period"]["kind"], kind)
            self.assertEqual([(one["player"]["text"], one["value"] > 0) for one in more["period"]["top"]], [("Alice", True)])
        self.assertEqual(more["period"]["scope_target_name"], "ze_test")
        self.assertIn("rounds_played", {one["stat_key"] for one in more["period"]["numbers"]})
        self.assertFalse(self.page["items"][2]["more"])
        await self.push("map_nominated", player=BOB, map="ze_mako")
        await self.push("map_nominated", player=CARL, map="ze_vip", vip=True)
        await self.told(group="nominations")
        self.assertEqual([item["more"] for item in self.page["items"]], [True, False])     # "Reserved to: VIP", nothing
        self.assertEqual((await self.web.get("/api/servers/test1/activity-log/999999")).status, 404)

    async def test_a_suicide_is_no_kill(self):
        await self.push("player_death", attacker=ALICE, victim=ALICE, weapon="p90")
        self.assertEqual(await self.told(group="kills"), ["Alice died"])

    async def test_a_hidden_profile_is_not_named(self):
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        bob = self.server.entity_manager.player_entity_type.get_entity_by_targetname(BOB)
        await self.server.flush()
        self.repo.players[bob.id]["hide_profile"] = True
        said = await self.told(group="kills")
        self.assertEqual(said, ["Hidden player killed Alice with p90"])
        self.assertNotIn(BOB, str(self.page))
        self.assertIsNone(self.renamed({"hidden": True}))              # the names of a rename would say who
        self.assertEqual(self.renamed({})[-1], {"text": "Old Bob"})

    def renamed(self, extra):
        event = self.server.event_manager.get_event_by_name("player_changename")
        row = {"event_type_id": event.id, "event_data": {"oldname": "Old Bob", "newname": "Bob"},
               "participants": {"player": {"entity_id": 1, "target_name": BOB, "name": "Bob", **extra}}}
        return activity.tell(self.server, row, activity.sentences(self.server)["player_changename"][1], set(), False)

    async def test_a_maps_summary_has_the_servers_numbers(self):
        """The Export page (routes/summary.py): the packs track the server's own stats in the periods."""
        await self.push("map_start", map="ze_test")
        await self.push("map_nominated", player=BOB, map="ze_mako")
        await self.server.flush()
        period = self.server.period_manager.open["map"].id
        payload = (await self.web.get("/api/servers/test1/summary", period=period)).json()
        self.assertEqual({one["stat_key"]: one["value"] for one in payload["numbers"]}["nominations"], 1)
        # its charts: the best by each stat, by that stat's own ranking
        for one, times in ((ALICE, 1), (CARL, 2)):
            for _ in range(times):
                await self.push("player_infect", attacker=one, victim=BOB, mother=False)
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        await self.server.flush()
        for params in ({}, {"period": period}):
            payload = (await self.web.get("/api/servers/test1/summary", **params)).json()
            charts = {chart["stat_key"]: chart["items"] for section in payload["sections"] if section["entity_type"] == "player"
                      for chart in section["charts"]}
            self.assertEqual([(one["name"], one["value"]) for one in charts["infections"]], [("Carl", 2), ("Alice", 1)])

    async def test_a_profile_leads_with_what_the_game_is_about(self):
        """Skill first, then the zombie game's stats: not the first ranked ones of the pack, a weapon's kills each."""
        page = (await self.web.get(f"/api/servers/test1/players/{ALICE}")).json()
        self.assertEqual([tile["key"] for tile in page["tiles"]],
                         ["skill", "infections", "zombie_kills", "deaths", "survive_rate", "playtime", "active_playtime",
                          "activity", "last_seen"])

    async def test_the_pack_chooses_the_filters_and_the_banners(self):
        await self.push("map_start", map="ze_test")
        await self.told()
        shown = ["infections", "bosses", "kills", "rounds", "maps", "nominations", "joins"]
        self.assertEqual([one for one in self.page["groups"] if one != "objectives"], shown)
        self.assertEqual(self.page["group_tabs"][1], {"group": "bosses", "name": "Bosses", "icon": "boss"})
        self.assertEqual([item["event"] for item in self.page["items"] if item["banner"]], ["map_start"])
        self.server.config.set_override("activity_groups", "joins: Who came, players | nothing: Nothing, map | maps")
        self.server.config.set_override("activity_banners", "")
        await self.told()
        self.assertEqual(self.page["group_tabs"][:3], [
            {"group": "joins", "name": "Who came", "icon": "players"}, {"group": "maps", "name": "Maps", "icon": "maps"},
            {"group": "bosses", "name": "Bosses", "icon": "bosses"}])                 # what it does not name comes after
        self.assertFalse(any(item["banner"] for item in self.page["items"]))

    async def test_the_pack_chooses_what_the_overview_notifies_of(self):
        await self.push("map_start", map="ze_test")
        await self.push("player_infect", victim=ALICE, mother=True)
        await self.push("map_nominated", player=BOB, map="ze_mako")
        everything = await self.told()
        self.assertGreaterEqual(len(everything), 3)
        self.assertEqual(await self.told(notify="true"), everything)                # every kind, by default
        self.assertTrue(self.page["notifies"])
        self.server.config.set_override("activity_notify", "map_start, map_nominated")
        self.assertEqual(await self.told(notify="true"), ["Bob nominated ze_mako", "The map changed to ze_test"])
        self.server.config.set_override("activity_notify", "player_infect, nothing_like_it")
        self.assertEqual(await self.told(notify="true"), ["Alice became the Mother Zombie"])
        self.server.config.set_override("activity_notify", "")
        self.assertEqual((await self.told(notify="true"), self.page["notifies"]), ([], False))
        self.assertGreater(len(await self.told()), 2)                               # the tab still tells everything

    async def test_every_pack_words_the_joins_itself(self):
        for pack in ("css_default.json", "source_default.json", "css_zombie.json", "css_ze.json"):
            config = load_pack(pack)["server_config"]
            for key, sentence in activity.DEFAULTS.items():
                self.assertEqual(config[key], sentence, (pack, key))
            for name, more in activity.MORE_DEFAULTS.items():
                self.assertEqual(config[activity.MORE + name], more, (pack, name))
            groups = {key.split(".")[1] for key in config if key.startswith(activity.PREFIX)}
            named = {one.partition(":")[0].strip() for one in config[activity.GROUPS].split("|")}
            self.assertLessEqual(groups, named, pack)

    async def test_a_server_words_or_hides_an_event(self):
        await self.push("player_death", attacker=BOB, victim=ALICE, weapon="p90")
        self.server.config.set_override("activity.kills.player_death", "{attacker} got {victim}")
        self.assertEqual(await self.told(group="kills"), ["Bob got Alice"])
        self.server.config.set_override("activity.kills.player_death", "")
        self.assertEqual(await self.told(group="kills"), [])
        self.server.config.set_override("activity.kills.player_death", "{no_such_name.x} || {victim} is down")
        self.assertEqual(await self.told(group="kills"), ["Alice is down"])


if __name__ == "__main__":
    unittest.main()
