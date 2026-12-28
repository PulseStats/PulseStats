"""
The rows of pulsestats_events are read by id, newest first: a flush must store its events in the order they happened,
the daemon's own (a connection, no seq) among the plugin's.
"""
import unittest

from pulsestats.core.Batch import BufferedEvent
from pulsestats.core.Repository import _write_events
from pulsestats.utils.common import utcnow


class EventsTable:
    """A cursor over a table that numbers its rows as they come and refuses a (server_id, server_seq) twice."""

    def __init__(self):
        self.rows, self.participants, self.found = [], [], []

    def execute(self, sql, params):
        if sql.startswith("SELECT"):
            self.found = [{"id": number, "server_seq": row[2]} for number, row in enumerate(self.rows, 1)
                          if row[0] == params[0] and row[2] in params[1:]]
        else:
            self.rows.append(params)
            self.rowcount, self.lastrowid = 1, len(self.rows)

    def executemany(self, sql, rows):
        (self.participants if "event_participants" in sql else self.rows).extend(rows)

    def fetchall(self):
        return self.found


def event(seq, name):
    return BufferedEvent(1, 5, seq, {"is": name}, utcnow(), {"player": seq or 100})


class EventOrderTests(unittest.TestCase):
    def test_a_flush_keeps_the_order_and_everybodys_participants(self):
        table = EventsTable()
        _write_events(table, [event(None, "join"), event(1, "kill"), event(2, "kill"), event(None, "leave"),
                              event(3, "kill"), event(3, "replayed"), event(None, "join")])
        self.assertEqual([(row[2], row[3]) for row in table.rows],
                         [(None, '{"is": "join"}'), (1, '{"is": "kill"}'), (2, '{"is": "kill"}'),
                          (None, '{"is": "leave"}'), (3, '{"is": "kill"}'), (None, '{"is": "join"}')])
        self.assertEqual(sorted(table.participants), [(1, "player", 100), (2, "player", 1), (3, "player", 2),
                                                      (4, "player", 100), (5, "player", 3), (6, "player", 100)])

    def test_what_is_stored_already_is_not_stored_again(self):
        table = EventsTable()
        _write_events(table, [event(1, "kill")])
        _write_events(table, [event(1, "kill"), event(None, "leave"), event(2, "kill")])
        self.assertEqual([row[2] for row in table.rows], [1, None, 2])


if __name__ == "__main__":
    unittest.main()
