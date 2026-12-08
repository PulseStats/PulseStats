"""
What the awards pages cost: awards are kept forever, so a page that reads all of them gets slower every day. These are
the shapes of the statements WebRepository sends; tools/ci_db_smoke.py checks their answers on MySQL.
"""
from __future__ import annotations

import re
import unittest
from datetime import datetime

from pulsestats.api.web.repository import WebRepository

EDGE = datetime(2026, 12, 1, 20, 0)


class RecordingDb:
    def __init__(self, periods: int = 50, ended: int = 50):
        self.statements: list[tuple[str, tuple]] = []
        self.edge = {"total": 7, "edge": EDGE, "periods": periods, "ended": ended}

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return []

    def fetch_one(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return self.edge


class AwardSqlTests(unittest.TestCase):
    def test_a_search_joins_only_what_its_filters_read(self):
        for search, joined in (({}, set()), ({"award_key": "mvp", "rank": 1, "period_kind": "map"}, set()),
                               ({"type_id": 3}, {"entities e"}), ({"scope": "ze_a"}, {"entities scope"}),
                               ({"winner": "do"}, {"entities e", "players p"}),
                               ({"exclude_hidden_players": True}, {"players p"})):
            db = RecordingDb()
            self.assertEqual(WebRepository(db).count_awards(1, **search), 7)
            (sql, _params), = db.statements
            self.assertEqual(set(re.findall(r"JOIN pulsestats_(\w+ \w+) ON", sql)) - {"periods pe"}, joined, sql)

    def test_the_log_sorts_the_awards_near_its_page(self):
        db = RecordingDb()
        WebRepository(db).list_awards(1, period_kind="map", limit=50, offset=100, with_total=False)
        (edge, edge_params), (page, page_params) = db.statements
        self.assertIn("ORDER BY given.ended_at DESC LIMIT %s", edge)
        self.assertEqual(edge_params, (1, "map", 1, "map", 150))
        chosen = page[page.index("FROM (SELECT a.id"):page.index(") page")]
        self.assertIn("pe.ended_at >= %s ORDER BY", chosen)
        self.assertNotIn("pulsestats_entities", chosen)                 # names are read for the page alone
        self.assertEqual(page_params, (1, "map", EDGE, 50, 100))

    def test_the_log_has_no_bound_it_cannot_trust(self):
        db = RecordingDb(ended=49)                                      # one of those periods has no end
        WebRepository(db).list_awards(1, with_total=False)
        self.assertEqual(db.statements[-1][1], (1, 50, 0))
        for search in ({"sort": "value"}, {"winner": "do"}, {"entity_id": 5}, {"period_id": 9}):
            db = RecordingDb()
            WebRepository(db).list_awards(1, with_total=False, **search)
            self.assertEqual(len(db.statements), 1, search)
        db = RecordingDb(periods=0, ended=0)                            # nothing gave such an award
        self.assertEqual(WebRepository(db).list_awards(1, with_total=False), ([], 0))
        self.assertEqual(len(db.statements), 1)

    def test_winners_are_grouped_by_id_and_named_after(self):
        db = RecordingDb()
        WebRepository(db).award_leaders(1, exclude_hidden_players=False)
        sql = db.statements[-1][0]
        self.assertIn("GROUP BY a.entity_id ORDER BY", sql)
        self.assertNotIn("pulsestats_entities", sql[:sql.index("GROUP BY")])

    def test_the_last_period_of_each_map_is_numbered_in_one_pass(self):
        db = RecordingDb()
        WebRepository(db).award_periods(1, "map", 5, latest_per_scope=True)
        (sql, params), = db.statements
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY pe.scope_entity_id", sql)
        self.assertLess(sql.index("LIMIT %s) page"), sql.index("JOIN pulsestats_awards a ON a.period_id = pe.id"))
        self.assertEqual(params, (1, "map", 5))


if __name__ == "__main__":
    unittest.main()
