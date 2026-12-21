"""
A map's bosses (#777): a link narrowed to the entities whose info names the one it is shown on.

`{"entity_type": "boss", "stat_key": "fights_started", "info": "map"}` on the map type is, on each map's page, the
bosses whose `map` info (#775) is that map, the most fought first: a block of its Overview and a tab, the other side
of the column that links a boss to its map.
"""
from __future__ import annotations

import copy
import unittest

from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.core.Config import Config
from pulsestats.entity import links
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.packs import load_pack, start_pack_server
from tests.test_integration import FakeGameServer
from tests.test_pack_files import ROOT, imp as tool
from tests.test_web_api import ADMIN_PASSWORD

BOSSES = {"left": ("ze_test", 3), "right": ("ze_test", 1), "elsewhere": ("ze_other", 5)}


class MapBossesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler, self.repo = await start_pack_server(load_pack("css_ze.json"))
        self.addAsyncCleanup(self.handler.shutdown)
        self.server = self.handler.server_manager.get_server_by_id(1)
        client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.addAsyncCleanup(client.close)
        seq = 0
        for boss, (map_name, fights) in BOSSES.items():
            for _ in range(fights):
                seq += 1
                reply = await client.push_events({"name": "boss_start", "seq": seq, "data": {
                    "boss": boss, "map": map_name, "humans_count": 2, "zombies_count": 1, "max_health": 10}})
                self.assertTrue(reply["success"], reply)
                self.assertEqual(reply["data"]["errors"], [])
        await self.server.flush()
        self.repo.settings.update(Config.flat_defaults())
        app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        app.state.context = WebContext(self.handler, MemoryWebRepository(self.repo))
        self.web = WebClient(app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)

    async def test_a_maps_page_lists_its_bosses(self):
        page = (await self.web.get("/api/servers/test1/entities/map/ze_test")).json()
        tab = next(link for link in page["links"] if link["entity_type"] == "boss")
        self.assertEqual((tab["display_name"], tab["info"], tab["stat_key"]), ("Bosses of ze_test", "map", "fights_started"))

        blocks = (await self.web.get("/api/servers/test1/entities/map/ze_test/links")).json()["items"]
        block = next(one for one in blocks if one["entity_type"] == "boss")
        self.assertEqual([(row["target_name"], row["value"], row["position"]) for row in block["items"]],
                         [("left", 3, 1), ("right", 1, 2)])          # the other map's boss is not one of them

        whole = await self.web.get(f"/api/servers/test1/entities/map/ze_test/links/{tab['key']}")
        self.assertEqual(whole.status, 200, whole.text)
        self.assertEqual([row["target_name"] for row in whole.json()["items"]], ["left", "right"])

        other = (await self.web.get("/api/servers/test1/entities/map/ze_other/links")).json()["items"]
        block = next(one for one in other if one["entity_type"] == "boss")
        self.assertEqual([row["target_name"] for row in block["items"]], ["elsewhere"])

    def test_the_link_needs_an_info_that_names_the_type_it_is_on(self):
        em = self.server.entity_manager
        spec = links.parse_link({"entity_type": "boss", "stat_key": "fights_started", "info": "map"}, "x")
        self.assertEqual(len(links._expand(spec, False, em.get_entity_type(code="map"), "ze_test", "ze_test", em)), 1)
        # on a weapon, a boss's map names no weapon: no ranking rather than every boss
        self.assertEqual(links._expand(spec, False, em.get_entity_type(code="weapon"), "p90", "p90", em), [])
        missing = links.parse_link({"entity_type": "boss", "stat_key": "fights_started", "info": "nope"}, "x")
        self.assertEqual(links._expand(missing, False, em.get_entity_type(code="map"), "ze_test", "ze_test", em), [])


class ShapeTests(unittest.TestCase):
    def test_the_shape_is_checked(self):
        spec = links.parse_link({"entity_type": "boss", "stat_key": "kills", "info": "map"}, "x")
        self.assertEqual(spec.info, "map")
        for bad in ({"source": "breakdown", "stat_key": "kills", "info": "map"},
                    {"entity_type": "boss", "stat_key": "kills", "info": "not an info"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                links.parse_link(bad, "x")

    def test_the_pack_validator_refuses_an_info_that_names_something_else(self):
        bundle = copy.deepcopy(tool.load_pack(ROOT / "games" / "css_ze.json"))
        weapon = next(item for item in bundle["entity_types"] if item["code"] == "weapon")
        weapon.setdefault("data", {})["links"] = [{"entity_type": "boss", "stat_key": "fights_started", "info": "map"}]
        errors = [error for error in tool.validate_pack(bundle) if "links" in error]
        self.assertTrue(any("no info 'map' naming a 'weapon'" in error for error in errors), errors)
        self.assertEqual([error for error in tool.validate_pack(tool.load_pack(ROOT / "games" / "css_ze.json"))], [])
