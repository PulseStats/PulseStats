"""
The statements core.Repository sends, for the maintenance and flush paths whose cost is the SQL itself (how many
round trips, which rows a DELETE reaches). tools/ci_db_smoke.py checks MySQL accepts them.
"""
import unittest
from contextlib import contextmanager
from datetime import datetime

from pulsestats.core.Batch import BufferedEvent, FlushBatch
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


class EventsTable:
    """A cursor over a pretend pulsestats_events: ids by (server_id, server_seq), and every round trip counted."""

    def __init__(self, stored=()):
        self.ids = dict(stored)                       # (server_id, seq) -> id
        self.next_id = 100
        self.participants: list[tuple] = []
        self.unkeyed: list[int] = []                  # the ids of the events stored without a seq
        self.round_trips: list[str] = []
        self.rowcount, self.lastrowid, self._rows = 0, None, []

    def _insert(self, params):
        server_id, _type, seq = params[:3]
        if seq is not None and (server_id, seq) in self.ids:
            return 0                                  # INSERT IGNORE: a replayed seq is skipped
        self.next_id += 1
        if seq is not None:
            self.ids[(server_id, seq)] = self.next_id
        else:
            self.unkeyed.append(self.next_id)
        self.lastrowid = self.next_id
        return 1

    def execute(self, sql, params=()):
        self.round_trips.append(sql.split()[0])
        if sql.startswith("SELECT"):
            server_id, *seqs = params
            self._rows = [{"id": self.ids[(server_id, seq)], "server_seq": seq}
                          for seq in seqs if (server_id, seq) in self.ids]
        elif "pulsestats_events" in sql:
            self.rowcount = self._insert(params)

    def executemany(self, sql, rows):
        self.round_trips.append("MANY " + sql.split()[2 if sql.startswith("INSERT INTO") else 3])
        if "pulsestats_events" in sql:
            self.rowcount = sum(self._insert(row) for row in rows)
        elif "pulsestats_event_participants" in sql:
            self.participants += rows

    def fetchall(self):
        return self._rows


class TransactionDb:
    def __init__(self, cursor):
        self.cursor = cursor

    @contextmanager
    def transaction(self):
        yield self.cursor


class FlushEventsTests(unittest.TestCase):
    @staticmethod
    def event(seq, **participants):
        return BufferedEvent(server_id=1, event_type_id=7, seq=seq, data={"n": seq}, occurred_at=datetime(2026, 12, 1),
                             participants=participants)

    def test_a_flush_inserts_its_events_and_participants_in_a_few_statements(self):
        """One INSERT per event and one per event's participants was 2N round trips inside the flush transaction."""
        table = EventsTable(stored={(1, 3): 50})      # seq 3 was stored by an earlier flush (a replay)
        batch = FlushBatch(events=[self.event(seq, attacker=1000 + seq, victim=2000 + seq) for seq in range(1, 201)])
        batch.events.append(self.event(5, attacker=1))                   # the same seq twice: the first one counts
        Repository(TransactionDb(table)).write_batch(batch)

        self.assertEqual(table.round_trips, ["SELECT", "MANY pulsestats_events", "SELECT",
                                             "MANY pulsestats_event_participants"])
        self.assertEqual(len(table.ids), 200)
        by_event = {}
        for event_id, role, entity_id in table.participants:
            by_event.setdefault(event_id, {})[role] = entity_id
        self.assertNotIn(50, by_event)                                   # the replay adds nothing to the stored one
        self.assertEqual(len(by_event), 199)
        for seq in (1, 5, 200):
            self.assertEqual(by_event[table.ids[(1, seq)]], {"attacker": 1000 + seq, "victim": 2000 + seq})

    def test_an_event_without_a_seq_is_found_by_its_insert_id(self):
        table = EventsTable()
        batch = FlushBatch(events=[self.event(None, player=9), self.event(None), self.event(4, player=8)])
        Repository(TransactionDb(table)).write_batch(batch)

        self.assertEqual(len(table.unkeyed), 2)
        self.assertIn((table.unkeyed[0], "player", 9), table.participants)      # the first one has the participant
        self.assertEqual(sorted(table.participants), sorted([(table.ids[(1, 4)], "player", 8), (table.unkeyed[0], "player", 9)]))


class PeriodPlayerCountsTests(unittest.TestCase):
    """WebRepository.period_player_counts: the attendance chart's three ways of counting a period (#774)."""

    def test_everybody_who_played_is_counted_from_the_period(self):
        from pulsestats.api.web.repository import WebRepository

        db = RecordingDb()
        WebRepository(db).period_player_counts(4, "map", 30)
        sql, params = db.statements[0]
        self.assertIn("FROM pulsestats_period_players pp WHERE pp.period_id = p.id", sql)
        self.assertEqual(params, (4, "map", 30))

    def test_the_sessions_are_read_once_for_every_point_of_the_graph(self):
        """Counted map by map, each point read every session the server ever had."""
        from pulsestats.api.web.repository import WebRepository

        first, second = datetime(2025, 12, 28, 18), datetime(2025, 12, 28, 19)
        for mode in ("start", "end"):
            db = RecordingDb(fetched=[[{"id": 8, "started_at": second, "ended_at": None, "data": None},
                                       {"id": 7, "started_at": first, "ended_at": second, "data": None}],
                                      [{"id": 7, "players": 12}]])
            rows = WebRepository(db).period_player_counts(4, "map", 30, mode)
            self.assertEqual([(row["id"], row["players"]) for row in rows], [(7, 12), (8, 0)])       # oldest first
            (listed, _params), (sql, params) = db.statements
            self.assertNotIn("pulsestats_player_sessions", listed)
            self.assertEqual(params[-2:], (8, 7))
            if mode == "start":
                self.assertIn("s.connected_at <= p.started_at AND (s.disconnected_at IS NULL "
                              "OR s.disconnected_at > p.started_at)", sql)
                self.assertEqual(params[:-2], (4, first, second))      # nothing that ended before the oldest map began
            else:
                self.assertIn("s.connected_at <= COALESCE(p.ended_at, %s) AND (s.disconnected_at IS NULL "
                              "OR s.disconnected_at >= COALESCE(p.ended_at, %s))", sql)
                now = params[0]                                        # the open map ends "now", the same now each time
                self.assertEqual(params[:-2], (now, now, 4, second, now))

    def test_an_unknown_mode_is_refused(self):
        from pulsestats.api.web.repository import WebRepository

        db = RecordingDb()
        with self.assertRaises(ValueError):
            WebRepository(db).period_player_counts(4, "map", 30, "peak")


class SearchPlayersTests(unittest.TestCase):
    """WebRepository.search_players: the global search box, a public query that has to stay bounded (#410)."""

    def test_a_steam_id_is_one_exact_probe(self):
        from pulsestats.api.web.repository import WebRepository

        db = RecordingDb()
        WebRepository(db).search_players([3, 7], steam64="76561198261281541", limit=10)
        self.assertEqual(len(db.statements), 1)
        sql, params = db.statements[0]
        self.assertIn("e.type_id IN (%s, %s) AND e.target_name = %s", sql)
        self.assertIn("p.hide_profile = 0", sql)
        self.assertNotIn("LIKE", sql)
        self.assertEqual(params, (3, 7, "76561198261281541", 10))

    def test_a_name_is_read_prefix_first_and_contains_only_for_what_is_left(self):
        from pulsestats.api.web.repository import WebRepository

        full = [{"id": n, "data": "{}"} for n in range(5)]
        db = RecordingDb(fetched=[full])
        WebRepository(db).search_players([3], name="do_l", include_hidden=True, limit=5)
        self.assertEqual(len(db.statements), 1)               # the prefixes filled the limit: no scan
        sql, params = db.statements[0]
        self.assertIn("p.current_name LIKE %s ESCAPE '!'", sql)
        self.assertNotIn("hide_profile = 0", sql)
        self.assertEqual(params, ("do_l", 3, "do!_l%", 5))

        db = RecordingDb(fetched=[full[:2]])
        WebRepository(db).search_players([3], name="dol", limit=5)
        self.assertEqual(len(db.statements), 3)
        sql, params = db.statements[1]
        self.assertIn("NOT LIKE %s", sql)
        self.assertIn("ORDER BY p.last_seen DESC", sql)
        self.assertEqual(params, (3, "%dol%", "dol%", 3))     # only the 3 rows the prefixes left room for
        # what is still left, the names they used before (#778): case-blind, and not the ones found already
        sql, params = db.statements[2]
        self.assertIn("pc.changed_key = 'name' AND LOWER(pc.changed_value) LIKE LOWER(%s) ESCAPE '!'", sql)
        self.assertIn("p.current_name NOT LIKE %s", sql)
        self.assertIn("3 AS match_rank", sql)
        self.assertEqual(params, ("%dol%", 3, "%dol%", "%dol%", 3))

    def test_an_address_is_two_index_ranges_read_first(self):
        from pulsestats.api.web.repository import WebRepository

        db = RecordingDb(fetched=[[{"id": 1, "data": "{}", "match_rank": 1}], [{"id": 1, "data": "{}", "match_rank": 0}]])
        rows = WebRepository(db).search_players([3], name="10.0", limit=5, ip="10.0")
        sql, params = db.statements[0]
        self.assertIn("SELECT p2.entity_id FROM pulsestats_players p2 WHERE p2.current_ip LIKE %s", sql)
        self.assertIn("UNION SELECT pc2.player_id FROM pulsestats_player_changes pc2 WHERE pc2.changed_key = 'ip'", sql)
        self.assertEqual(params, ("10.0", "10.0", "10.0%", "10.0%", 3, "10.0%", "10.0%", 5))
        # the names fill what the addresses left, and one player found both ways is one row: the better match
        self.assertEqual(db.statements[1][1][-1], 4)
        self.assertEqual([(row["id"], row["match_rank"]) for row in rows], [(1, 0)])

    def test_a_players_listing_search_reads_the_old_names_and_with_search_ips_the_addresses(self):
        from pulsestats.api.web.repository import WebRepository

        where, params = WebRepository(RecordingDb())._players_filter(
            1, 3, "dol", True, None, None, None, None, None, None, None, None, None, False, None, None)
        self.assertIn("LOWER(pc.changed_value) LIKE LOWER(%s)", where)
        self.assertNotIn("current_ip", where)
        self.assertEqual(params, [1, 3, "%dol%", "%dol%", "%dol%"])
        where, params = WebRepository(RecordingDb())._players_filter(
            1, 3, "10.0", True, None, None, None, None, None, None, None, None, None, False, None, None,
            search_ips=True)
        self.assertIn("p.current_ip LIKE %s", where)
        self.assertIn("pc2.changed_key = 'ip' AND pc2.changed_value LIKE %s", where)
        self.assertEqual(params[-2:], ["10.0%", "10.0%"])

    def test_nothing_to_search_reads_nothing(self):
        from pulsestats.api.web.repository import WebRepository

        db = RecordingDb()
        self.assertEqual(WebRepository(db).search_players([], name="dolly"), [])
        self.assertEqual(WebRepository(db).search_players([3]), [])
        self.assertEqual(db.statements, [])


if __name__ == "__main__":
    unittest.main()


class HeadToHeadTests(unittest.TestCase):
    """WebRepository.head_to_head: a public page's read of the events, so it has to stay bounded (#410)."""

    class Db(RecordingDb):
        def fetch_one(self, sql, params=()):
            self.statements.append((sql, tuple(params)))
            return {"scanned": 3}

    def test_each_pair_is_read_from_one_players_newest_events_only(self):
        from pulsestats.api.web.repository import WebRepository

        db = self.Db()
        rows, capped = WebRepository(db).head_to_head(1, [10, 20, 30], [5], "attacker", "victim", scan_max=2)
        self.assertEqual(rows, [])
        self.assertTrue(capped)                              # 3 events kept for a player, 2 read
        reads = [(sql, params) for sql, params in db.statements if "GROUP BY" in sql]
        self.assertEqual(len(reads), 2)                      # three players: from the first, then the second
        for sql, params in reads:
            # the participant index, by one entity, newest first and LIMITed: never the whole events table
            self.assertIn("FROM (SELECT DISTINCT event_id FROM pulsestats_event_participants WHERE entity_id = %s "
                          "ORDER BY event_id DESC LIMIT %s) mine", sql)
            self.assertEqual(params[1], 2)
            self.assertIn("JOIN pulsestats_events ev ON ev.id = mine.event_id", sql)
        self.assertEqual(reads[0][1][0], 10)
        self.assertEqual(reads[1][1][0], 20)

    def test_fewer_than_two_players_or_no_event_type_reads_nothing(self):
        from pulsestats.api.web.repository import WebRepository

        db = self.Db()
        self.assertEqual(WebRepository(db).head_to_head(1, [10], [5], "attacker", "victim"), ([], False))
        self.assertEqual(WebRepository(db).head_to_head(1, [10, 20], [], "attacker", "victim"), ([], False))
        self.assertEqual(db.statements, [])


class PlayerEventsTests(unittest.TestCase):
    """WebRepository.player_events: the bounded read behind the opponents tab (#410)."""

    class Db(RecordingDb):
        def fetch_one(self, sql, params=()):
            self.statements.append((sql, tuple(params)))
            return {"scanned": 3}

    def test_read_is_bounded_and_typed_for_one_player(self):
        from pulsestats.api.web.repository import WebRepository

        db = self.Db()
        rows, capped = WebRepository(db).player_events(1, 10, [5, 6], scan_max=2)
        self.assertEqual(rows, [])
        self.assertTrue(capped)                              # 3 kept for the player, 2 read
        sql, params = db.statements[0]
        self.assertIn("FROM pulsestats_event_participants p", sql)
        self.assertIn("p.entity_id = %s", sql)
        self.assertIn("e.server_id = %s", sql)
        self.assertIn("e.event_type_id IN (%s, %s)", sql)
        self.assertIn("ORDER BY p.event_id DESC LIMIT %s", sql)
        self.assertEqual(params, (10, 1, 5, 6, 2))
        count_sql, count_params = db.statements[1]
        self.assertIn("COUNT(*) AS scanned", count_sql)
        self.assertEqual(count_params, (10, 1, 5, 6, 3))

    def test_no_event_types_reads_nothing(self):
        from pulsestats.api.web.repository import WebRepository

        db = self.Db()
        self.assertEqual(WebRepository(db).player_events(1, 10, []), ([], False))
        self.assertEqual(db.statements, [])
