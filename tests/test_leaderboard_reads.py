"""
A ranking reads 50 rows, not the whole player table (17/12/2026):

* the page is read in the order of idx_leaderboard_int/_real - ties by v.entity_id, STRAIGHT_JOIN from the values -
  in the website's ranking and in the game's `!top`, except with a filter that keeps few entities (the bots only, an
  info, a stat), which the optimizer finds faster from the filter;
* the total, a COUNT(*) of every ranked row, is kept a minute: by the route for the website, by
  Repository.stat_ranked_count for `!rank` and the end-of-session summary, and never shown below a rank.

tools/ci_db_smoke.py runs the same statements on MySQL and checks their rows against the values sorted by hand, page
by page and in both orders.
"""
import unittest
from datetime import datetime
from unittest import mock

from pulsestats.Constants import ValueType
from pulsestats.api.web.repository import InfoFilter, RankingSearch, WebRepository, info_filter_clause
from pulsestats.core import Repository as repository_module
from pulsestats.core.Repository import RankingRules, Repository
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase


class RecordingDb:
    def __init__(self, total=7):
        self.statements: list[str] = []
        self.total = total

    def fetch_one(self, sql, params=()):
        self.statements.append(sql)
        return {"total": self.total}

    def fetch_all(self, sql, params=()):
        self.statements.append(sql)
        return []


class LeaderboardSqlTests(unittest.TestCase):
    def test_the_page_is_read_from_the_values_index(self):
        db = RecordingDb()
        for descending in (True, False):
            for bots in (None, False):
                WebRepository(db).leaderboard(5, "value_int", descending=descending, bots=bots)
                rows = db.statements[-1]
                self.assertTrue(rows.startswith("SELECT STRAIGHT_JOIN "), rows)
                self.assertTrue(rows.endswith(f"ORDER BY v.value_int {'DESC' if descending else 'ASC'}, v.entity_id "
                                              "LIMIT %s OFFSET %s"), rows)
        Repository(db).get_leaderboard(5, ValueType.INT, 50)
        self.assertTrue(db.statements[-1].startswith("SELECT STRAIGHT_JOIN "), db.statements[-1])

    def test_a_narrowing_filter_is_left_to_the_optimizer(self):
        """20 players of a country among 139k: 37 ms from the filter, 336 ms from the index (17/12/2026)."""
        db = RecordingDb()
        stat_filter = (6, "value_int", ">=", 50)
        for narrowed in (dict(bots=True), dict(info_id=4, info_value="LU"), dict(stat_filter=stat_filter)):
            for descending in (True, False):
                with self.subTest(**narrowed, descending=descending):
                    WebRepository(db).leaderboard(5, "value_int", descending=descending, **narrowed)
                    self.assertTrue(db.statements[-1].startswith("SELECT e.id, "), db.statements[-1])
                    self.assertIn(", v.entity_id LIMIT %s OFFSET %s", db.statements[-1])
        for narrowed in (dict(info_filter=(4, "LU")), dict(stat_filter=stat_filter)):
            with self.subTest(**narrowed):
                Repository(db).get_leaderboard(5, ValueType.INT, 10, **narrowed)
                self.assertTrue(db.statements[-1].startswith("SELECT e.target_name, "), db.statements[-1])
        WebRepository(db).leaderboard(5, "value_int", bots=False, rules=RankingRules(hide_bots=True))
        self.assertTrue(db.statements[-1].startswith("SELECT STRAIGHT_JOIN "), db.statements[-1])

    def test_an_info_filter_is_a_lookup_per_row_with_every_text_a_parameter(self):
        for op, values, numeric, expected, params in (
            ("has", ("50%",), False, "LIKE LOWER(%s) ESCAPE", [4, "", "%50"]),
            ("lacks", ("VIP",), False, "NOT LIKE LOWER(%s)", [4, "", "%VIP%"]),
            ("is", ("a", "b"), False, "IN (LOWER(%s), LOWER(%s))", [4, "", "a", "b"]),
            ("max", (30.0,), True, "+ 0) <= %s", [4, "", 30.0]),
            ("empty", (), True, "IN ('', '0', '0.0')", [4, ""]),
        ):
            with self.subTest(op=op):
                clause, given = info_filter_clause(InfoFilter(4, op, values, "", numeric))
                self.assertIn(expected, clause)
                self.assertEqual(clause.count("%s"), len(given))
                self.assertEqual(given[:2], params[:2])
                self.assertTrue(str(given[-1]).startswith(str(params[-1])), given)
        self.assertEqual(info_filter_clause(InfoFilter(4, "is", (), "")), ("1 = 0", []))      # a name nobody has
        db = RecordingDb()
        WebRepository(db).list_entities(3, info_filters=[InfoFilter(4, "is", ("x",), "")])
        self.assertTrue(all("fv.info_id = %s" in statement for statement in db.statements))

    def test_a_search_is_one_more_read_for_the_places(self):
        db = RecordingDb()
        db.fetch_all = lambda sql, params=(): (db.statements.append(sql), self.assertEqual(sql.count("%s"), len(params)),
                                               [{"id": 7, "data": "{}"}] if "ranked.place" not in sql
                                               else [{"entity_id": 7, "place": 3}])[2]
        searched = RankingSearch(search="mako", search_info_ids=(4,), min_value=2, info_filters=(InfoFilter(5, "is", ("x",), ""),))
        rows, _total = WebRepository(db).leaderboard(5, "value_int", searched=searched)
        self.assertEqual(rows[0]["place"], 3)
        self.assertEqual(len(db.statements), 3)                                # the total, the page, their places
        self.assertTrue(db.statements[1].startswith("SELECT e.id, "))           # left to the optimizer, as every filter
        self.assertNotIn("LIKE", db.statements[2])                             # ...in the whole ranking

    def test_a_total_given_is_not_counted_again(self):
        db = RecordingDb()
        self.assertEqual(WebRepository(db).leaderboard(5, "value_int", total=42), ([], 42))
        self.assertEqual(len(db.statements), 1)
        self.assertEqual(WebRepository(db).leaderboard(5, "value_int"), ([], 7))
        self.assertTrue(db.statements[1].startswith("SELECT COUNT(*) AS total FROM "), db.statements[1])
        self.assertEqual(WebRepository(db).leaderboard_total(5, "value_int"), 7)


class RankedCountTests(unittest.TestCase):
    def test_kept_a_minute_by_stat_and_rules(self):
        db = RecordingDb()
        repository = Repository(db)
        rules = RankingRules(hide_bots=True, active_since=datetime(2026, 12, 1, 10, 0, 5))
        same_minute = RankingRules(hide_bots=True, active_since=datetime(2026, 12, 1, 10, 0, 50))
        self.assertEqual(repository.stat_ranked_count(5, ValueType.INT, True, rules), 7)
        db.total = 8
        self.assertEqual(repository.stat_ranked_count(5, ValueType.INT, True, same_minute), 7)
        self.assertEqual(len(db.statements), 1)
        for other in ((6, ValueType.INT, True, rules), (5, ValueType.FLOAT, True, rules),
                      (5, ValueType.INT, False, rules), (5, ValueType.INT, True, RankingRules())):
            self.assertEqual(repository.stat_ranked_count(*other), 8)
        self.assertEqual(len(db.statements), 5)
        with mock.patch.object(repository_module, "RANKED_COUNT_SECONDS", 0.0):
            self.assertEqual(repository.stat_ranked_count(5, ValueType.INT, True, rules), 8)
        self.assertEqual(len(db.statements), 6)


class LeaderboardTotalTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, B, A))
        await self.server.flush()

    async def test_the_total_is_counted_once_a_minute_and_never_below_the_rows(self):
        url = "/api/servers/test1/entity-types/player/leaderboard"
        with mock.patch.object(self.web_repo, "leaderboard_total", wraps=self.web_repo.leaderboard_total) as counted:
            first = (await self.web.get(url, stat="kills")).json()
            again = (await self.web.get(url, stat="kills", order="asc")).json()
            self.assertEqual(counted.call_count, 1)
            self.assertEqual((first["total"], again["total"]), (2, 2))
            await self.web.get(url, stat="deaths")                   # another ranking: its own total
            self.assertEqual(counted.call_count, 2)
        self.context._cache.clear()
        with mock.patch.object(self.web_repo, "leaderboard_total", return_value=1):     # kept from before a join
            self.assertEqual((await self.web.get(url, stat="kills")).json()["total"], 2)
