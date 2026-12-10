"""
A ranking by a computed stat (a KPD): every player is ranked, and the formula is evaluated for all of them once a
minute, not at every page.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest import mock

from pulsestats.api.web import listings
from pulsestats.api.web import serializers as ser
from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, death
# the module, not the class: a TestCase imported by name is collected (and run) a second time in this file
from tests import test_web_api

BOARD = "/api/servers/test1/entity-types/player/leaderboard"
PLAYERS = "/api/servers/test1/players"


class FormulaRankingTests(test_web_api.WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B), death(2, A, B), death(3, B, A))      # Alice 2.0, Bob 0.5
        await self.server.flush()
        self.players = self.server.entity_manager.player_entity_type

    def add(self, number: int, kills: int = 0, deaths: int = 0) -> str:
        """A player of the database the daemon does not hold, seen `number` minutes ago."""
        name, entity_id = f"7656119900{number:07d}", 1_000_000 + number
        self.repo.entities[(self.players.id, name)] = entity_id
        seen = utcnow() - timedelta(minutes=number)
        self.repo.players[entity_id] = {"current_name": f"player {number}", "current_ip": "", "first_joined": seen,
                                        "last_seen": seen, "hide_rank": False, "hide_profile": False}
        for key, value in (("kills", kills), ("deaths", deaths)):
            if value:
                self.repo.stat_values[(entity_id, self.players.stats[key].id)] = {
                    "value_int": value, "value_real": None, "value_text": None}
        return name

    async def names(self, path: str = BOARD, **params) -> list[str]:
        response = await self.web.get(path, stat="kpd", **params)
        self.assertEqual(response.status, 200, response.text)
        return [row["target_name"] for row in response.json()["items"]]

    async def test_everybody_is_ranked_however_long_ago_they_played(self):
        for number in range(1, 20_001):
            self.add(number)
        best = self.add(20_001, kills=90, deaths=10)
        board = (await self.web.get(BOARD, stat="kpd", limit=2)).json()
        self.assertEqual([(row["rank"], row["target_name"], row["value"]) for row in board["items"]],
                         [(1, best, 9.0), (2, A, 2.0)])
        self.assertEqual(board["total"], 20_003)
        self.assertEqual(await self.names(PLAYERS, sort="stat", limit=2), [best, A])

    async def test_the_formula_is_evaluated_for_everybody_once_a_minute(self):
        for number in range(1, 301):
            self.add(number, kills=number, deaths=1)
        with mock.patch.object(ser, "detached_entity", side_effect=ser.detached_entity) as computed:
            pages = await asyncio.gather(*(self.names(limit=10, offset=offset) for offset in (0, 10, 20)))
            found = await self.names(PLAYERS, sort="stat", limit=10, search="player 29")
            worst = await self.names(limit=10, order="asc")
        ranked = [f"7656119900{number:07d}" for number in range(300, 0, -1)]
        self.assertEqual([name for page in pages for name in page], ranked[:30])
        self.assertEqual(found, ranked[1:11])                                      # 299 to 290, then 29
        self.assertEqual(worst[:2], [B, ranked[-1]])
        self.assertLess(computed.call_count, 300 + 5 * 2 * 10 + 1)                 # everybody once, then their page

    async def test_who_is_in_it_is_never_a_minute_late(self):
        first = self.add(1, kills=50, deaths=10)
        self.assertEqual(await self.names(), [first, A, B])
        newcomer = self.add(2, kills=90, deaths=10)
        board = (await self.web.get(BOARD, stat="kpd")).json()
        self.assertEqual([row["target_name"] for row in board["items"]], [first, A, B, newcomer])
        self.assertEqual((board["items"][-1]["value"], board["total"]), (9.0, 4))
        self.repo.players[1_000_001]["hide_rank"] = True
        self.assertEqual(await self.names(), [A, B, newcomer])
        self.context._cache.clear()                                                # a minute later
        self.assertEqual(await self.names(), [newcomer, A, B])

    async def test_a_ranking_that_failed_is_not_kept(self):
        with mock.patch.object(self.web_repo, "entities_of_type", side_effect=RuntimeError("gone away")), \
                self.assertRaises(RuntimeError):
            await self.names()
        self.assertEqual(await self.names(), [A, B])

    async def test_a_minute_old_ranking_is_answered_while_the_next_is_made(self):
        first = self.add(1, kills=50, deaths=10)
        self.assertEqual(await self.names(), [first, A, B])
        key = next(key for key in self.context._cache if isinstance(key, tuple) and key[0] == "formula_order")
        made, order = self.context._cache[key]
        self.context._cache[key] = (made - 61, order)                              # a minute later
        better = self.add(2, kills=90, deaths=10)
        gate, real = asyncio.Event(), listings.derived_values

        async def held(*args, **kwargs):
            if len(args) > 5:              # the whole ranking being made again, not the values of the page
                await gate.wait()
            return await real(*args, **kwargs)

        with mock.patch.object(listings, "derived_values", held):
            # nobody waits for the next order: the old one answers, the newcomer last as with any newcomer
            self.assertEqual(await asyncio.wait_for(self.names(), 5), [first, A, B, better])
            self.assertEqual(await asyncio.wait_for(self.names(), 5), [first, A, B, better])
            self.assertEqual(len(self.context._refreshing), 1)                     # one computation for both
            gate.set()
            for _ in range(200):
                if not self.context._refreshing:
                    break
                await asyncio.sleep(0.01)
        self.assertEqual(await self.names(), [better, first, A, B])


class FormulaStatKeysTests(test_web_api.WebBase):
    """An entity that is not cached is built for a formula with only the stats it reads, and gives the same value."""

    def test_the_stats_a_formula_reads(self):
        from pulsestats.entity.stat.stat import formula_stat_keys
        self.assertEqual(formula_stat_keys("round(stats.kills / stats.deaths, 2) if stats.deaths else stats.kills"),
                         {"kills", "deaths"})
        self.assertEqual(formula_stat_keys("1 + 2"), frozenset())
        # `stats` read any other way: only every stat will do
        self.assertIsNone(formula_stat_keys("stats['kills']"))
        self.assertIsNone(formula_stat_keys("len(stats)"))
        self.assertIsNone(formula_stat_keys("stats.kills +"))

    async def test_a_detached_entity_gives_the_value_of_the_full_context(self):
        players = self.server.entity_manager.player_entity_type
        kpd = players.stats["kpd"]
        read = kpd.formula_stat_keys
        self.assertEqual(read, {"kills", "deaths"})
        for kills, deaths in ((0, 0), (7, 0), (9, 4), (3, 12)):
            rows = {players.stats["kills"].id: {"value_int": kills, "value_real": None, "value_text": None},
                    players.stats["deaths"].id: {"value_int": deaths, "value_real": None, "value_text": None}}
            full = ser.detached_entity(players, 1, "76561199000000001", "{}", rows)
            light = ser.detached_entity(players, 1, "76561199000000001", "{}", rows, read)
            self.assertEqual(kpd.formula_value(light.to_context(read)), kpd.formula_value(full.to_context()))
            context = light.to_context(read)
            self.assertEqual(set(context["stats"]), {"kills", "deaths"})
            self.assertEqual(set(context) - {"stats"}, set(full.to_context()) - {"stats"})
