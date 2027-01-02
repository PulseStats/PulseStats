"""
A map's "times played" goes up only when MinPlayers is reached while the map is on: at its map_start, or later, once.
The breakdown of its players (the times each of them played it) counts the same maps.
"""
from datetime import timedelta

from tests.test_breakdowns import BreakdownBase
from tests.test_integration import A, B, C
from tests.packs import load_pack


class TimesPlayedTests(BreakdownBase):
    def minimum(self, players):
        self.repo.server_config.setdefault(1, {})["MinPlayers"] = players
        self.server.config.set_overrides(self.repo.server_config[1])

    async def leave(self, player):
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "disconnect", "player": {"unique_id": player}}})

    async def start_map(self, name="ze_a"):
        await self.c.push_events({"name": "map_start", "data": {"map": name}})

    def played(self, name="ze_a"):
        return self.stat("map", name, "played")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for player in (A, B, C):
            if self.server.player_manager.find(player) is not None:
                await self.leave(player)
        self.minimum(2)

    async def test_a_map_that_never_has_the_players_is_not_played(self):
        await self.start_map()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.server.flush()
        self.assertEqual(self.read(A)["ze_a"][0], 0)
        await self.end_map()
        self.assertFalse(self.played())
        self.assertEqual(self.presence("ze_a", A)["periods"], 0)
        await self.c.connect_player(B, "Bob", userid=12)       # too late: that map is over
        self.assertFalse(self.played())

    async def test_it_counts_once_when_the_minimum_is_reached(self):
        await self.start_map()
        await self.c.connect_player(A, "Alice", userid=11)
        self.assertFalse(self.played())
        await self.c.connect_player(B, "Bob", userid=12)
        self.assertEqual(self.played(), 1)
        await self.leave(B)
        await self.c.connect_player(B, "Bob", userid=13)       # reached again: the same map
        self.assertEqual(self.played(), 1)
        await self.server.flush()
        self.assertEqual(self.read(A)["ze_a"][0], 1)
        await self.end_map()
        self.assertEqual(self.presence("ze_a", A)["periods"], 1)

    async def test_a_map_started_with_enough_players_counts_at_once(self):
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        await self.start_map()
        self.assertEqual(self.played(), 1)

    async def test_a_player_coming_back_from_afk_can_be_the_one(self):
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        await self.server.player_manager.set_state(B, state="afk")
        await self.start_map()
        self.assertFalse(self.played())
        await self.server.player_manager.set_state(B, state="active")
        self.assertEqual(self.played(), 1)

    async def test_a_minimum_lowered_during_the_map_counts_it(self):
        await self.start_map()
        self.minimum(0)
        await self.server.notify_counting()
        self.assertEqual(self.played(), 1)

    async def test_a_ranking_pause_keeps_it_waiting(self):
        await self.start_map()
        self.server.stats_held = True
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        self.assertFalse(self.played())
        self.server.stats_held = False
        await self.server.notify_counting()
        self.assertEqual(self.played(), 1)

    async def test_the_event_is_logged_once(self):
        await self.start_map()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        await self.server.flush()
        type_id = self.server.event_manager.get_event_by_name("map_start").id
        self.assertEqual(len([e for e in self.repo.events if e["event_type_id"] == type_id]), 1)

    async def test_it_still_waits_after_a_restart(self):
        await self.start_map()
        await self.server.flush()
        handler = await self.make_handler(self.repo)
        restarted = handler.server_manager.get_server_by_id(1)
        self.assertEqual(restarted.period_manager.open["map"].uncounted["map"], "ze_a")
        self.minimum(0)
        restarted.config.set_overrides(self.repo.server_config[1])
        await restarted.notify_counting()
        entity = restarted.entity_manager.get_entity_type(code="map").get_entity_by_targetname("ze_a")
        self.assertEqual(entity.get_stat_value("played"), 1)
        await restarted.flush()
        self.assertIsNone(self.repo.periods[restarted.period_manager.open["map"].id]["data"])

    async def test_an_exempt_event_counts_every_map_started(self):
        self.server.event_manager.get_event_by_name("map_start").ignore_min_players = True
        await self.start_map()
        self.assertEqual(self.played(), 1)
        await self.c.connect_player(A, "Alice", userid=11)
        await self.end_map()
        self.assertEqual(self.presence("ze_a", A)["periods"], 1)


class TimePlayedTests(BreakdownBase):
    """A map's "time played" (css_default): the length of each of its periods, added when the map ends."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        pack = load_pack("css_default.json")
        wanted = {("map", "time_played"), ("server", "map_time_played")}
        await self.server.apply_schema_bundle({"stats": [
            stat for stat in pack["stats"] if (stat["entity_type"], stat["stat_key"]) in wanted]})

    async def play(self, name, seconds):
        await self.c.push_events({"name": "map_start", "data": {"map": name}})
        started = self.server.period_manager.open["map"].started_at
        await self.server.period_manager.close_period("map", started + timedelta(seconds=seconds))

    async def test_every_session_of_a_map_adds_its_length(self):
        await self.play("ze_a", 1800)               # three players online: it is the map's time, not theirs
        await self.play("ze_b", 50)
        await self.play("ze_a", 600)
        self.assertEqual(self.stat("map", "ze_a", "time_played"), 2400)
        self.assertEqual(self.stat("map", "ze_b", "time_played"), 50)
        self.assertEqual(self.stat("server", self.server.short_name, "map_time_played"), 2450)

    async def test_it_counts_the_sessions_times_played_counts(self):
        """MinPlayers never reached: nothing. Reached late: the whole session, as it is one more "times played"."""
        self.repo.server_config.setdefault(1, {})["MinPlayers"] = 4
        self.server.config.set_overrides(self.repo.server_config[1])
        await self.play("ze_a", 1800)
        self.assertFalse(self.stat("map", "ze_a", "played"))
        self.assertFalse(self.stat("map", "ze_a", "time_played"))
        self.assertFalse(self.stat("server", self.server.short_name, "map_time_played"))

        await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}})
        started = self.server.period_manager.open["map"].started_at
        await self.c.connect_player("76561198000000099", "Dave", userid=14)
        await self.server.period_manager.close_period("map", started + timedelta(seconds=600))
        self.assertEqual(self.stat("map", "ze_a", "played"), 1)
        self.assertEqual(self.stat("map", "ze_a", "time_played"), 600)
