"""
The statements core.Repository sends, for the maintenance and flush paths whose cost is the SQL itself (how many
round trips, which rows a DELETE reaches). tools/ci_db_smoke.py checks MySQL accepts them.
"""
import unittest

from pulsestats.core.Repository import Repository


class RecordingDb:
    """Answers fetch_all/execute from queued results and keeps every statement it was sent."""

    def __init__(self, fetched=(), executed=()):
        self.statements: list[tuple[str, tuple]] = []
        self.fetched, self.executed = list(fetched), list(executed)

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return self.fetched.pop(0) if self.fetched else []

    def execute(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return self.executed.pop(0) if self.executed else 0


class PeriodCleanupTests(unittest.TestCase):
    def test_expired_periods_are_picked_first_and_their_rows_deleted_by_key(self):
        """
        DELETE ... WHERE period_id IN (SELECT ...) LIMIT scanned and locked the whole child table on MySQL. The
        expired ids are read a few at a time (a cursor on the id) and each table's rows deleted by those ids.
        """
        db = RecordingDb(fetched=[[{"id": 3}, {"id": 7}], [{"id": 9}]],
                         executed=[2, 1, 0, 0,          # periods 3 and 7: two batches of stats, no infos, no players
                                   1, 0, 0])            # period 9
        deleted = Repository(db).cleanup_period_details(90, batch_size=2, periods_per_batch=2)

        self.assertEqual(deleted, 4)
        self.assertFalse(any("IN (SELECT" in sql for sql, _ in db.statements))
        selects = [(sql, params) for sql, params in db.statements if sql.startswith("SELECT")]
        self.assertEqual([params[1:] for _, params in selects], [(0, 2), (7, 2)])    # the cursor moves on
        deletes = [(sql.split()[2], params) for sql, params in db.statements if sql.startswith("DELETE")]
        self.assertEqual(deletes, [
            ("pulsestats_period_stats", (3, 7, 2)), ("pulsestats_period_stats", (3, 7, 2)),
            ("pulsestats_period_infos", (3, 7, 2)), ("pulsestats_period_players", (3, 7, 2)),
            ("pulsestats_period_stats", (9, 2)), ("pulsestats_period_infos", (9, 2)),
            ("pulsestats_period_players", (9, 2)),
        ])

    def test_nothing_expired_is_one_small_select(self):
        db = RecordingDb()
        self.assertEqual(Repository(db).cleanup_period_details(90), 0)
        self.assertEqual(len(db.statements), 1)
        self.assertEqual(Repository(db).cleanup_period_details(0), 0)                 # 0 keeps everything
        self.assertEqual(len(db.statements), 1)


if __name__ == "__main__":
    unittest.main()
