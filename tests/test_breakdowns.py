"""
A player's stats on each map (#164): the breakdown a type keeps of its periods (EntityType.breakdown_period).

When a period of the named kind closes, its players' counters are added to their totals on the period's scope
entity, with one more period played and the seconds their sessions overlapped it - in the same write as the
close, once. The readers add the periods still open, so the map being played is there before it ends and is
never counted twice. Then the favourite map, the web API's two tables and the game server's `get entity`.
"""
import copy
import unittest
from datetime import timedelta

from pulsestats.api.web.context import WebContext
from pulsestats.api.web.API import create_app
from pulsestats.core.Config import Config
from pulsestats.entity import breakdown
from pulsestats.entity.EntityType import EntityType, FavouriteSpec
from pulsestats.utils.common import utcnow
from tests.MemoryWebRepository import MemoryWebRepository
from tests.WebClient import WebClient
from tests.test_integration import A, B, C
from tests.test_pack_files import ROOT, imp as tool
from tests.test_periods_awards import PeriodBase, period_type
from tests.test_web_api import ADMIN_PASSWORD


class BreakdownBase(PeriodBase):
    # `map2` opens and closes with every map and is scoped to it too: only `map`, the kind the map type names,
    # may count - a pack that scopes its rounds to the map must not count everything twice
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map"),
                    period_type("map2", "map_start", "map_end", "map")]
    AWARDS = []

    def stat_id(self, key):
        return self.server.entity_manager.player_entity_type.stats[key].id

    def entity_id(self, code, target):
        type_id = self.server.entity_manager.get_entity_type(code=code).id
        return self.repo.entities[(type_id, target)]

    def totals(self, map_name, player, key):
        return self.repo.breakdown_stat_rows.get((self.entity_id("map", map_name), self.entity_id("player", player),
                                              self.stat_id(key)))

    def presence(self, map_name, player):
        return self.repo.breakdown_player_rows.get((self.entity_id("map", map_name), self.entity_id("player", player)))

    def read(self, player):
        """What a reader sees: {map: (periods, kills)} for one player, open periods included."""
        map_type = self.server.entity_manager.get_entity_type(code="map")
        player_id = self.entity_id("player", player)
        presence = self.repo.breakdown_presence(1, "map", map_type.id, utcnow(), [player_id])
        stats = self.repo.breakdown_stats(1, "map", map_type.id, [player_id])
        kills = {row["scope_entity_id"]: row["value"] for row in stats if row["stat_id"] == self.stat_id("kills")}
        return {row["scope_target"]: (row["periods"], kills.get(row["scope_entity_id"], 0.0)) for row in presence}

    async def end_map(self, name="ze_a"):
        await self.c.push_events({"name": "map_end", "data": {"map": name}})


class RollUpTests(BreakdownBase):
    async def test_a_closed_map_is_added_to_its_players_totals(self):
        await self.play_a_map("ze_a", kills=((A, C), (A, C), (B, C)))
        await self.end_map()
        self.assertEqual(self.totals("ze_a", A, "kills"), 2.0)
        self.assertEqual(self.totals("ze_a", B, "kills"), 1.0)
        self.assertEqual(self.totals("ze_a", C, "deaths"), 3.0)
        self.assertIsNone(self.totals("ze_a", C, "kills"))                # nothing gained is not a row
        for player in (A, B, C):                                          # online when it opened: they played it
            self.assertEqual(self.presence("ze_a", player)["periods"], 1)

    async def test_every_map_has_its_own_totals_and_a_map_played_again_adds_up(self):
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.end_map("ze_a")
        await self.play_a_map("ze_b", kills=((A, C), (A, B)))
        await self.end_map("ze_b")
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.end_map("ze_a")
        self.assertEqual(self.totals("ze_a", A, "kills"), 2.0)
        self.assertEqual(self.totals("ze_b", A, "kills"), 2.0)
        self.assertEqual(self.presence("ze_a", A)["periods"], 2)
        self.assertEqual(self.presence("ze_b", A)["periods"], 1)
        self.assertEqual(self.stat("player", A, "kills"), 4)             # the player's own stat is untouched

    async def test_the_map_being_played_is_read_live_and_never_twice(self):
        await self.play_a_map("ze_a", kills=((A, C), (A, C)))
        await self.server.flush()                                         # the open period's rows are written
        self.assertEqual(self.read(A), {"ze_a": (1, 2.0)})
        await self.end_map()
        self.assertEqual(self.read(A), {"ze_a": (1, 2.0)})               # moved to the totals, not added to them
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.server.flush()
        self.assertEqual(self.read(A), {"ze_a": (2, 3.0)})               # the totals plus the one being played

    async def test_a_close_written_again_is_not_counted_again(self):
        pid = await self.play_a_map("ze_a", kills=((A, C),))
        await self.end_map()
        period = self.repo.periods[pid]
        player_type_id = self.server.entity_manager.player_entity_type.id
        # the commit reached the database but its answer did not reach the daemon, which writes it again
        self.repo.close_period(pid, period["ended_at"], period["data"], [], [], [], [], player_type_id)
        self.assertEqual(self.totals("ze_a", A, "kills"), 1.0)
        self.assertEqual(self.presence("ze_a", A)["periods"], 1)

    async def test_a_failed_close_is_counted_once_when_it_is_retried(self):
        pid = await self.play_a_map("ze_a", kills=((A, C),))
        good = self.repo.close_period
        self.repo.close_period = lambda *args: (_ for _ in ()).throw(RuntimeError("database restarted"))
        with self.assertLogs("PeriodManager"):
            await self.end_map()
        self.repo.close_period = good
        await self.pm.tick()
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])
        self.assertEqual(self.totals("ze_a", A, "kills"), 1.0)

    async def test_the_time_played_is_the_time_they_were_playing(self):
        """Not AFK, not spectating; and only what was played on that map."""
        sessions = self.server.player_manager.sessions
        await self.play_a_map("ze_a", kills=((A, C),))

        def passes(player, active=0, afk=0, spec=0):
            session = sessions[player]
            session.connected_at -= active + afk + spec
            session.seconds["afk"] += afk
            session.seconds["spec"] += spec

        passes(A, active=600, afk=300)
        passes(B, active=100, spec=800)
        await self.server.player_manager.heartbeat()
        await self.server.flush()
        live = {row["player_id"]: row["seconds"] for row in self.repo.breakdown_presence(
            1, "map", self.server.entity_manager.get_entity_type(code="map").id, utcnow())}
        self.assertAlmostEqual(live[self.entity_id("player", A)], 600, delta=5)          # the map being played
        passes(A, active=50)
        passes(C, active=70)
        await self.server.player_manager.remove_player(C)                                # left before the map ended
        await self.end_map()
        for player, seconds in ((A, 650), (B, 100), (C, 70)):
            self.assertAlmostEqual(self.presence("ze_a", player)["seconds"], seconds, delta=5)

        passes(A, active=1000)                                                           # between two maps: no map's
        await self.play_a_map("ze_b", kills=())
        passes(A, active=30)
        await self.end_map("ze_b")
        self.assertAlmostEqual(self.presence("ze_b", A)["seconds"], 30, delta=5)
        self.assertAlmostEqual(self.presence("ze_a", A)["seconds"], 650, delta=5)

    async def test_a_map_resumed_after_a_restart_keeps_the_time_played_before_it(self):
        pid = await self.play_a_map("ze_a", kills=((A, C),))
        self.server.player_manager.sessions[A].connected_at -= 400
        self.pm.count_active()
        await self.server.flush()
        row = {"id": pid, "kind": "map", "started_at": utcnow(), "scope_entity_id": self.entity_id("map", "ze_a"),
               "scope_target": "ze_a"}
        self.assertAlmostEqual(self.pm._load_period(row).active[self.entity_id("player", A)], 400, delta=5)

    async def test_a_period_from_before_the_time_was_kept_reads_the_sessions_inside_it(self):
        pid = await self.play_a_map("ze_a", kills=((A, C),))
        await self.server.flush()
        self.repo.period_active.clear()
        self.pm.open["map"].active.clear()
        now = utcnow()
        started = now - timedelta(minutes=10)
        self.repo.periods[pid]["started_at"] = started
        self.pm.open["map"].started_at = started
        sessions = {row["player_id"]: row for row in self.repo.sessions.values()}
        sessions[self.entity_id("player", A)]["connected_at"] = now - timedelta(minutes=5)    # joined mid-map
        sessions[self.entity_id("player", B)]["connected_at"] = now - timedelta(hours=1)      # there before it
        await self.end_map()
        self.assertAlmostEqual(self.presence("ze_a", A)["seconds"], 300, delta=5)
        self.assertAlmostEqual(self.presence("ze_a", B)["seconds"], 600, delta=5)

    async def test_a_type_without_a_breakdown_keeps_nothing(self):
        map_type = self.server.entity_manager.get_entity_type(code="map")
        await self.server.entity_manager.register_entity_type("map", "Maps", {"auto_create": True})
        self.assertIsNone(map_type.breakdown_period)
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.end_map()
        self.assertEqual(self.repo.breakdown_stat_rows, {})
        self.assertEqual(self.repo.breakdown_player_rows, {})


class FavouriteMapTests(BreakdownBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name in ("ze_a", "ze_b", "ze_a"):
            await self.play_a_map(name, kills=((A, C),))
            await self.end_map(name)
        for row in self.repo.breakdown_player_rows.values():
            row["seconds"] = 600 * row["periods"]

    async def test_the_game_server_gets_the_favourite_map(self):
        reply = await self.c.get_entity("player", A)
        self.assertTrue(reply["success"], reply)
        favourite = reply["data"]["favourites"]["map"]
        self.assertTrue(favourite["label"])                           # what !stats writes before it
        self.assertEqual((favourite["target_name"], favourite["value"]), ("ze_a", 1200.0))

    async def test_get_entity_answers_one_map_and_by_default_the_one_being_played(self):
        await self.play_a_map("ze_b", kills=((A, C), (A, B)))
        await self.server.flush()
        reply = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "player",
                                                                "target_name": A, "breakdown": "map"}})
        self.assertTrue(reply["success"], reply)
        played = reply["data"]["breakdown"]
        self.assertEqual((played["target_name"], played["periods"], played["stats"]["kills"]), ("ze_b", 2, 3))
        self.assertEqual(played["display_names"]["periods"], "Times played")
        reply = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "player",
                                                                "target_name": A, "breakdown": "map",
                                                                "breakdown_target": "ze_a"}})
        self.assertEqual(reply["data"]["breakdown"]["periods"], 2)

    async def test_get_entity_refuses_a_type_without_a_breakdown(self):
        reply = await self.c.request({"method": "get", "get": {"type": "entity", "entity_type": "player",
                                                                "target_name": A, "breakdown": "weapon"}})
        self.assertFalse(reply["success"])

    async def test_somebody_who_never_played_has_no_favourite_map(self):
        await self.c.connect_player("76561198000000009", "Newcomer", 9)
        reply = await self.c.get_entity("player", "76561198000000009")
        self.assertIsNone(reply["data"]["favourites"]["map"]["target_name"])


class DataTests(BreakdownBase):
    def test_the_shape_is_checked(self):
        EntityType.check_data({"breakdown": {"period": "map"}})
        for bad in ({"breakdown": "map"}, {"breakdown": {"period": "map", "extra": 1}}, {"breakdown": {}},
                    {"breakdown": {"period": "not a kind"}}):
            with self.assertRaises(ValueError):
                EntityType.check_data(bad)

    async def test_a_plugin_cannot_register_a_broken_one(self):
        with self.assertRaises(ValueError):
            await self.server.entity_manager.register_entity_type("map", "Maps", {"breakdown": "map"})


class BreakdownWebTests(BreakdownBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.settings.update(Config.flat_defaults())
        self.web_repo = MemoryWebRepository(self.repo)
        self.app = create_app(self.handler, admin_password=ADMIN_PASSWORD)
        self.app.state.context = WebContext(self.handler, self.web_repo)
        self.web = WebClient(self.app)
        await self.web.startup()
        self.addAsyncCleanup(self.web.shutdown)
        for name, kills in (("ze_a", ((A, C), (A, C), (B, C))), ("ze_b", ((B, C),)), ("ze_a", ((B, A),))):
            await self.play_a_map(name, kills=kills)
            await self.end_map(name)
        for row in self.repo.breakdown_player_rows.values():
            row["seconds"] = 600 * row["periods"]

    async def test_a_players_table_has_a_row_per_map(self):
        response = await self.web.get(f"/api/servers/test1/players/{A}/breakdowns/map")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual([column["stat_key"] for column in payload["columns"]][:2], ["periods", "seconds"])
        self.assertIn("kills", {column["stat_key"] for column in payload["columns"]})
        rows = {row["target_name"]: row for row in payload["items"]}
        self.assertEqual(set(rows), {"ze_a", "ze_b"})                    # everybody was there for both maps
        self.assertEqual((rows["ze_a"]["periods"], rows["ze_a"]["values"]["kills"]), (2, 2))
        self.assertEqual(rows["ze_a"]["values"]["deaths"], 1)
        self.assertNotIn("kills", rows["ze_b"]["values"])                # nothing gained there
        self.assertEqual(payload["favourite"]["target_name"], "ze_a")

    async def test_a_map_opens_to_every_time_the_player_played_it(self):
        url = f"/api/servers/test1/players/{A}/breakdowns/map/ze_a/periods"
        payload = (await self.web.get(url)).json()
        self.assertEqual(payload["total"], 2)
        latest, first = payload["items"]
        self.assertGreater(latest["id"], first["id"])                                # the last one first
        self.assertEqual((first["values"]["kills"], first["values"]["periods"]), (2, 1))
        self.assertEqual((latest["values"].get("kills", 0), latest["values"]["deaths"]), (0, 1))
        self.assertFalse(latest["is_open"])
        self.assertEqual([one["id"] for one in (await self.web.get(url, limit=1, offset=1)).json()["items"]], [first["id"]])
        await self.play_a_map("ze_a", kills=((A, C),))                                # the one being played
        await self.server.flush()
        live = (await self.web.get(url)).json()["items"][0]
        self.assertTrue(live["is_open"])
        self.assertEqual(live["values"]["kills"], 1)

    async def test_those_periods_are_refused_as_the_table_is(self):
        base = f"/api/servers/test1/players/{A}/breakdowns"
        self.assertEqual((await self.web.get(f"{base}/map/nowhere/periods")).status, 404)
        self.assertEqual((await self.web.get(f"{base}/weapon/ak47/periods")).status, 404)
        self.repo.players[self.entity_id("player", A)]["hide_profile"] = True
        self.assertEqual((await self.web.get(f"{base}/map/ze_a/periods")).status, 404)

    async def test_a_maps_players_are_ranked_by_any_column(self):
        response = await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="kills")
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual([(row["target_name"], row["value"]) for row in payload["items"]],
                         [(A, 2), (B, 2), (C, 0)])                   # a tie: the older player first
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["items"][0]["values"]["periods"], 2)
        response = await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="deaths", order="desc")
        self.assertEqual(response.json()["items"][0]["target_name"], C)

    async def test_a_maps_players_have_their_picture(self):
        """The map's Players tab drew names only, while every other list of players shows their avatar."""
        player_type = self.server.entity_manager.player_entity_type
        avatar = "https://avatars.steamstatic.com/alice_full.jpg"
        self.repo.entity_data[self.repo.entities[(player_type.id, A)]] = {"image": avatar}
        payload = (await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="kills")).json()
        images = {row["target_name"]: row["image"] for row in payload["items"]}
        self.assertEqual(images[A], avatar)
        self.assertIn(B, images)                     # no avatar of their own: the type's default, or nothing

    async def test_the_length_of_a_whole_visit_is_no_column(self):
        """All of it went to the map a player left on, next to the breakdown's own time played there."""
        _counts, errors = await self.server.apply_schema_bundle({"stats": [
            {"entity_type": "player", "stat_key": key, "display_name": key, "is_leaderboard": True,
             "value_config": {"type": kind, "initial": 0, "period_tracked": True, "events": {event: {"increment": by}}}}
            for key, kind, event, by in (("whole_visit", "duration", "player_disconnect", "event.playtime"),
                                         ("on_team", "duration", "player_team_time", "event.seconds"),
                                         ("times_left", "int", "player_disconnect", 1))]})
        self.assertEqual(errors, [])
        player_type = self.server.entity_manager.player_entity_type
        payload = (await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="seconds")).json()
        columns = {column["stat_key"] for column in payload["columns"]}
        self.assertNotIn("whole_visit", columns)
        self.assertLessEqual({"seconds", "on_team", "times_left"}, columns)
        response = await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="whole_visit")
        self.assertEqual(response.status, 400)
        # totals written before are not shown either, and a favourite scored by one goes by the time played
        presence = [{"scope_entity_id": 1, "scope_target": "ze_a", "player_id": 1, "periods": 1, "seconds": 60}]
        rows = breakdown.describe(player_type, presence, [
            {"scope_entity_id": 1, "stat_id": self.stat_id("whole_visit"), "value": 9000}])
        self.assertNotIn("whole_visit", rows[1]["values"])
        map_type = self.server.entity_manager.get_entity_type(code="map")
        best = breakdown.favourite(map_type, rows, FavouriteSpec("map", breakdown="map", score={"whole_visit": 1}), player_type)
        self.assertEqual((best["target_name"], best["score"]), ("ze_a", {"seconds": 1.0}))

    async def test_an_unknown_column_or_type_is_refused(self):
        response = await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="nope")
        self.assertEqual(response.status, 400)
        response = await self.web.get(f"/api/servers/test1/players/{A}/breakdowns/weapon")
        self.assertEqual(response.status, 404)

    async def test_the_profile_has_the_favourite_map_and_the_sections(self):
        payload = (await self.web.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual(payload["breakdowns"], [{"entity_type": "map", "display_name": "Maps", "period": "map"}])
        favourite = next(row for row in payload["favourites"] if row["group"] == "map")
        self.assertEqual((favourite["target_name"], favourite["entity_type_display_name"]), ("ze_a", "Maps"))
        payload = (await self.web.get(f"/api/servers/test1/entities/player/{A}")).json()
        self.assertIn("map", {row["group"] for row in payload["favourites"]})
        payload = (await self.web.get("/api/servers/test1/entities/map/ze_a")).json()
        self.assertEqual(payload["breakdown"], {"period": "map"})

    async def test_a_groups_players_are_added_up_and_only_the_stats_of_the_score_are_read(self):
        """A country of thousands read every stat of every member on every map to name its favourite map."""
        player_type = self.server.entity_manager.player_entity_type
        spec = FavouriteSpec("map", breakdown="map", multiply={"kills": 1.0})
        wanted = breakdown.favourite_stat_ids(player_type, spec)
        self.assertEqual(wanted, [self.stat_id("kills")])
        members = [self.entity_id("player", player) for player in (A, B)]
        map_type = self.server.entity_manager.get_entity_type(code="map")
        presence, stats = breakdown.read_players(self.repo, 1, map_type.id, "map", members, utcnow(), wanted)
        self.assertEqual({row["scope_target"]: row["periods"] for row in presence},
                         {name: sum(self.read(player).get(name, (0, 0))[0] for player in (A, B))
                          for name in {*self.read(A), *self.read(B)}})
        self.assertEqual({(row["scope_entity_id"], row["stat_id"]): row["value"] for row in stats},
                         {(self.entity_id("map", name), self.stat_id("kills")): kills
                          for name, kills in (("ze_a", 4.0), ("ze_b", 1.0))})

    async def test_a_hidden_profile_is_hidden_here_too(self):
        await self.c.set_player_privacy(B, hide_rank=False, hide_profile=True)
        response = await self.web.get(f"/api/servers/test1/players/{B}/breakdowns/map")
        self.assertEqual(response.status, 404)
        payload = (await self.web.get("/api/servers/test1/entities/map/ze_a/players", sort="kills")).json()
        self.assertNotIn(B, [row["target_name"] for row in payload["items"]])
        admin = await self.as_admin()
        payload = (await admin.get("/api/servers/test1/entities/map/ze_a/players", sort="kills")).json()
        self.assertIn(B, [row["target_name"] for row in payload["items"]])

    async def test_the_panel_refuses_a_breakdown_of_a_period_that_does_not_exist(self):
        admin = await self.as_admin()
        response = await admin.request("PATCH", "/api/servers/test1/entity-types/weapon",
                                       json_body={"data": {"auto_create": True, "breakdown": {"period": "week"}}})
        self.assertEqual(response.status, 400, response.text)

    async def as_admin(self) -> WebClient:
        response = await self.web.login("admin", ADMIN_PASSWORD)
        self.assertEqual(response.status, 200, response.text)
        return self.web


class PackTests(unittest.TestCase):
    """tools/import_pack_to_defaults.py checks a breakdown before it reaches a server."""

    def validate(self, map_data, period_types):
        bundle = copy.deepcopy(tool.load_pack(ROOT / "games" / "css_default.json"))
        next(t for t in bundle["entity_types"] if t["code"] == "map")["data"] = map_data
        bundle["period_types"] = period_types
        bundle["awards"] = []
        return [error for error in tool.validate_pack(bundle) if "breakdown" in error]

    def test_the_shipped_pack_is_valid(self):
        self.assertEqual(self.validate({"auto_create": True, "breakdown": {"period": "map"}},
                                       [{"kind": "map", "display_name": "Map", "open_event": "map_start",
                                         "close_event": "map_end", "scope_role": "map"}]), [])

    def test_a_period_that_is_missing_or_not_about_the_type_is_refused(self):
        self.assertTrue(self.validate({"breakdown": {"period": "nope"}}, []))
        self.assertTrue(self.validate({"breakdown": {"period": "week"}},
                                      [{"kind": "week", "display_name": "Week", "interval_days": 7}]))
        self.assertTrue(self.validate({"breakdown": "map"}, []))


RATIO = {"stats": [{"entity_type": "player", "stat_key": "kd", "display_name": "K/D",
                    "value_config": {"type": "float", "initial": 0, "formula": "stats.kills / stats.deaths"}}]}


class DerivedPerScopeTests(BreakdownBase):
    """#182 (1): a derived stat is computed per map, from that map's totals."""

    async def register_ratio(self):
        counts, errors = await self.server.apply_schema_bundle(RATIO)
        self.assertEqual(errors, [])
        return self.server.entity_manager.player_entity_type

    def values(self, player_type, player, map_name=None):
        from pulsestats.entity import breakdown
        map_type = self.server.entity_manager.get_entity_type(code="map")
        rows = breakdown.describe(player_type, *breakdown.read_player(
            self.repo, 1, map_type.id, "map", self.entity_id("player", player), utcnow()))
        by_map = {row["scope_target"]: row["values"] for row in rows.values()}
        return by_map[map_name] if map_name else by_map

    async def test_a_ratio_is_each_maps_own(self):
        player_type = await self.register_ratio()
        # on ze_a Alice kills twice and dies once; on ze_b she kills once and dies twice
        await self.play_a_map("ze_a", kills=((A, C), (A, C), (C, A)))
        await self.end_map("ze_a")
        await self.play_a_map("ze_b", kills=((A, C), (C, A), (C, A)))
        await self.end_map("ze_b")
        values = self.values(player_type, A)
        self.assertEqual(values["ze_a"]["kills"], 2)
        self.assertEqual(values["ze_a"]["deaths"], 1)
        self.assertEqual(values["ze_a"]["kd"], 2.0)                   # 2 / 1 on that map
        self.assertEqual(values["ze_b"]["kd"], 0.5)                   # 1 / 2 on that one
        # the formula over the whole history would be 3 / 3: a ratio per map is not the player's ratio
        self.assertNotEqual(values["ze_a"]["kd"], values["ze_b"]["kd"])

    async def test_it_is_a_column_marked_derived_and_comes_after_the_stored_ones(self):
        from pulsestats.entity import breakdown
        player_type = await self.register_ratio()
        columns = breakdown.stat_columns(player_type)
        by_key = {column["stat_key"]: column for column in columns}
        self.assertTrue(by_key["kd"]["is_derived"])
        self.assertFalse(by_key["kills"]["is_derived"])
        self.assertEqual(columns[0]["stat_key"], "periods")           # the breakdown's own counts stay first
        derived = [index for index, column in enumerate(columns) if column["is_derived"]]
        stored = [index for index, column in enumerate(columns) if not column["is_derived"]]
        self.assertGreater(min(derived), max(stored))                 # every derived column is after them

    async def test_a_map_with_no_deaths_reads_the_initial_rather_than_failing(self):
        player_type = await self.register_ratio()
        await self.play_a_map("ze_a", kills=((A, C),))                # Alice never dies there
        await self.end_map("ze_a")
        values = self.values(player_type, A, "ze_a")
        self.assertNotIn("deaths", values)                            # no total: nothing to show
        # deaths reads its initial (0), and a zero divisor is 0 rather than an error (Evaluator._divide), so
        # the column is a number on a map where the formula has nothing to work with
        self.assertEqual(values["kd"], 0.0)

    async def test_the_live_map_is_included(self):
        player_type = await self.register_ratio()
        await self.play_a_map("ze_a", kills=((A, C), (A, C), (C, A)))
        await self.server.flush()                                     # still open
        self.assertEqual(self.values(player_type, A, "ze_a")["kd"], 2.0)


class ResetBreakdownsTests(BreakdownBase):
    """#182 (2): the reset_breakdowns schedule clears the totals reset_stats cannot reach."""

    def schedule(self, entity_type="player", target_name=None):
        schedule_id = len(self.repo.schedules) + 1
        self.repo.schedules[schedule_id] = {
            "id": schedule_id, "server_id": 1, "name": f"reset-{schedule_id}",
            "entity_type": entity_type, "action": "reset_breakdowns", "target_name": target_name,
            "stat_keys": None, "older_than_days": 28, "interval_hours": 24, "is_active": 1, "last_run_at": None,
        }

    async def test_it_clears_one_players_totals_on_every_map(self):
        await self.play_a_map("ze_a", kills=((A, C), (B, C)))
        await self.end_map("ze_a")
        await self.play_a_map("ze_b", kills=((A, C),))
        await self.end_map("ze_b")
        self.schedule(target_name=A)
        await self.server.schedule_manager.run_due()
        self.assertEqual(self.read(A), {})                             # nothing left for Alice
        self.assertEqual(self.totals("ze_a", B, "kills"), 1.0)         # Bob is untouched
        self.assertEqual(self.stat("player", A, "kills"), 2)           # her own stats are untouched

    async def test_it_clears_every_player_when_no_target_is_named(self):
        await self.play_a_map("ze_a", kills=((A, C), (B, C)))
        await self.end_map("ze_a")
        self.schedule()
        await self.server.schedule_manager.run_due()
        self.assertEqual(self.repo.breakdown_stat_rows, {})
        self.assertEqual(self.repo.breakdown_player_rows, {})

    async def test_the_map_side_clears_what_everybody_did_on_one_map(self):
        await self.play_a_map("ze_a", kills=((A, C), (B, C)))
        await self.end_map("ze_a")
        await self.play_a_map("ze_b", kills=((A, C),))
        await self.end_map("ze_b")
        self.schedule(entity_type="map", target_name="ze_a")           # the type that KEEPS the breakdown
        await self.server.schedule_manager.run_due()
        self.assertIsNone(self.totals("ze_a", A, "kills"))
        self.assertIsNone(self.totals("ze_a", B, "kills"))
        self.assertEqual(self.totals("ze_b", A, "kills"), 1.0)         # the other map stands

    async def test_an_open_map_cannot_put_back_what_was_reset(self):
        await self.play_a_map("ze_a", kills=((A, C), (A, C)))
        await self.end_map("ze_a")
        await self.play_a_map("ze_a", kills=((A, C),))                 # a second one, still open
        await self.server.flush()                                     # its rows are written
        self.schedule(target_name=A)
        await self.server.schedule_manager.run_due()
        # the counters are gone, but she is still on the map she is playing: a reset is about the numbers
        self.assertEqual(self.read(A), {"ze_a": (1, 0.0)})
        await self.end_map("ze_a")                                     # the close must not resurrect the counters
        self.assertIsNone(self.totals("ze_a", A, "kills"))
        # the map she was on when the reset ran counts as one played, with nothing under it
        self.assertEqual(self.presence("ze_a", A)["periods"], 1)
        self.assertEqual(self.read(A), {"ze_a": (1, 0.0)})

    async def test_an_unknown_target_does_nothing(self):
        await self.play_a_map("ze_a", kills=((A, C),))
        await self.end_map("ze_a")
        self.schedule(target_name="nobody")
        await self.server.schedule_manager.run_due()
        self.assertEqual(self.totals("ze_a", A, "kills"), 1.0)
