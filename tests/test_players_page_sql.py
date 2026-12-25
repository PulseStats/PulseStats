"""
The two statements behind every page of players, whose cost is their shape: what is read for the page, and what would
be read for every player of the server. tools/ci_db_smoke.py checks MySQL accepts them.
"""
import unittest

from pulsestats.api.web.repository import WebRepository


class RecordingDb:
    def __init__(self):
        self.statements: list[tuple[str, tuple]] = []

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return []

    def fetch_one(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return {"total": 0}


class PlayersPageSqlTests(unittest.TestCase):
    def test_the_page_is_chosen_before_its_sessions_are_counted(self):
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, search="do", sort_stat_id=9, sort_column="value_int", limit=50, offset=100)
        sql, params = db.statements[-1]
        chosen = sql[sql.index("FROM (SELECT e.id"):sql.index(") page")]
        self.assertIn("LIMIT %s OFFSET %s", chosen)
        self.assertNotIn("pulsestats_player_sessions", chosen)
        self.assertIn("COUNT(*) FROM pulsestats_player_sessions", sql.replace(chosen, ""))
        # the search is three: the current name, the SteamID and the names used before (#778)
        # the filters and the page are the inner query's; the order is asked again for the page itself
        self.assertEqual(params, (9, 1, 3, "%do%", "%do%", "%do%", 50, 100, 9))
        self.assertTrue(sql.endswith("ORDER BY sv.value_int IS NULL, sv.value_int DESC, e.id"), sql)

    def test_the_trend_is_read_from_the_latest_sessions_on(self):
        """Without the join order MySQL may start from pulsestats_period_stats: minutes for a page of regulars."""
        db = RecordingDb()
        WebRepository(db).session_stat_trends(1, [10, 11], [5], "map")
        sql, params = db.statements[-1]
        self.assertTrue(sql.startswith("SELECT STRAIGHT_JOIN "), sql)
        order = [sql.index(table) for table in (") latest", "pulsestats_player_sessions s ", "pulsestats_periods p ",
                                                "pulsestats_period_stats ps ")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(params, (1, 10, 11, "map", 5))


if __name__ == "__main__":
    unittest.main()
