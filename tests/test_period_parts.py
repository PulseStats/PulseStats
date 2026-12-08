"""
#535: a round is level 5, inside the map's 10, and still not "the finest period" - it is a part of the map.

`is_part` / `wholes` are what the finest-period lookups (in-game `get period`, a listing's trend, the overview's
last day) go through, so a pack whose rounds nest inside its maps keeps counting over the map.
"""
import unittest
from types import SimpleNamespace

from pulsestats.api.web.API import create_app
from pulsestats.api.web.context import WebContext
from pulsestats.api.web.listings import trend_kind
from pulsestats.api.web.serializers import period_kinds
from pulsestats.core.Config import Config
from pulsestats.period.PeriodManager import PeriodType, is_part, wholes
from tests.MemoryWebRepository import MemoryWebRepository
from tests.packs import load_pack, start_pack_server
from tests.test_integration import A, B
from tests.WebClient import WebClient


def ptype(kind, level, open_event=None, scope_role=None, interval_days=None):
    return PeriodType(kind=kind, display_name=kind, open_event=open_event, close_event=open_event and kind + "_end",
                      scope_role=scope_role, interval_days=interval_days, level=level)


MAP = ptype("map", 10, "map_start", "map")
ROUND = ptype("round", 5, "round_start", "map")
DAY = ptype("day", 30, interval_days=1)
WEEK = ptype("week", 40, interval_days=7)


class PartTests(unittest.TestCase):
    def test_a_round_of_the_map_is_a_part_of_it(self):
        types = [MAP, ROUND, DAY, WEEK]
        self.assertTrue(is_part(ROUND, types))
        self.assertEqual([t.kind for t in wholes(types)], ["map", "day", "week"])

    def test_the_map_and_fixed_windows_are_not_parts(self):
        types = [MAP, ROUND, DAY, WEEK]
        self.assertFalse(is_part(MAP, types))
        self.assertFalse(is_part(DAY, types))           # a day inside a week tiles the timeline: it is not a part

    def test_a_finer_kind_about_something_else_is_not_a_part(self):
        unscoped = ptype("round", 5, "round_start")
        self.assertFalse(is_part(unscoped, [MAP, unscoped]))
        other = ptype("life", 5, "spawn", "player")
        self.assertFalse(is_part(other, [MAP, other]))

    def test_a_round_alone_is_kept(self):
        self.assertEqual(wholes([ROUND]), [ROUND])

    def test_the_trend_is_counted_over_the_map_not_its_rounds(self):
        server = SimpleNamespace(period_manager=SimpleNamespace(types={t.kind: t for t in (MAP, ROUND, DAY, WEEK)}))
        self.assertEqual(trend_kind(server), "map")

    def test_a_part_is_listed_after_its_whole(self):
        def listed(*types):
            return [entry["kind"] for entry in period_kinds(
                SimpleNamespace(period_manager=SimpleNamespace(types={t.kind: t for t in types})))]
        half = ptype("half", 7, "half_start", "map")
        unnested = ptype("event", None, "event_start")
        self.assertEqual(listed(WEEK, ROUND, unnested, half, DAY, MAP), ["map", "round", "half", "day", "week", "event"])
        self.assertEqual(listed(DAY, ROUND), ["round", "day"])


class RoundsOfAMapTests(unittest.IsolatedAsyncioTestCase):
    """The website on the css_default pack, whose rounds are level 5 inside the map's 10."""

    async def asyncSetUp(self):
        handler, repo = await start_pack_server(load_pack("css_default.json"), {"MinPlayers": 0})
        self.addAsyncCleanup(handler.shutdown)
        repo.settings.update(Config.flat_defaults())
        app = create_app(handler, admin_password="admin-password-1")
        app.state.context = WebContext(handler, MemoryWebRepository(repo))
        self.web = WebClient(app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        self.server = handler.server_manager.servers[1]
        for userid, (target, name) in enumerate(((A, "Alice"), (B, "Bob")), start=1):
            await self.server.player_manager.add_player(target, name, "10.0.0.1", userid)

    async def event(self, name, **data):
        await self.server.event_manager.process_event(name, data)

    async def kill(self):
        await self.event("player_death", attacker=A, victim=B, weapon="ak47")

    async def test_the_default_kind_is_the_map(self):
        for name in ("de_dust2", "de_nuke"):
            await self.event("map_start", map=name)
            for _ in range(2):
                await self.event("round_start", map=name)
                await self.kill()
                await self.event("round_end", map=name, team="ct", winner="ct")
            await self.event("map_end", map=name)
        await self.server.flush()
        for path in ("charts/players", f"charts/entities/player/{A}", "awards/periods"):
            payload = (await self.web.get(f"/api/servers/test1/{path}")).json()
            self.assertEqual(payload["kind"], "map", path)
        overview = (await self.web.get("/api/overview/charts")).json()
        self.assertEqual([server["kind"] for server in overview["servers"]], ["map"])

    async def test_a_change_made_during_a_round_names_the_map(self):
        await self.event("map_start", map="de_dust2")
        await self.event("round_start", map="de_dust2")
        await self.kill()
        await self.server.flush()
        current = self.server.period_manager.open["map"]
        payload = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes")).json()
        self.assertEqual([(item["period"]["id"], item["period"]["kind"]) for item in payload["items"]],
                         [(current.id, "map")])

    async def test_a_round_outside_any_map_names_itself(self):
        await self.event("round_start", map="de_dust2")
        await self.kill()
        await self.server.flush()
        payload = (await self.web.get(f"/api/servers/test1/players/{A}/stat-changes")).json()
        self.assertEqual([item["period"]["kind"] for item in payload["items"]], ["round"])


if __name__ == "__main__":
    unittest.main()
