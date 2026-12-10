"""
The entities loaded while an HLstats import ran are read again afterwards, all in one query (the audit, #666).
"""
import unittest
from types import SimpleNamespace

from pulsestats.api.web.routes.hlstats import _refresh_loaded_meanwhile


class _Entity:
    def __init__(self, entity_id, dirty=()):
        self.id = entity_id
        self.dirty_stats = set(dirty)
        self.values = {}

    def set_stat_value(self, key, value, mark_dirty=True):
        self.values[key] = value


class _Repository:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def load_stat_values_for(self, ids):
        self.calls.append(sorted(ids))
        return {entity_id: rows for entity_id, rows in self.rows.items() if entity_id in ids}


class RefreshLoadedMeanwhileTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_entities_loaded_meanwhile_are_read_in_one_query(self):
        old, alice, bob = _Entity(1), _Entity(2), _Entity(3, dirty={"kills"})
        player_type = SimpleNamespace(stats={"kills": SimpleNamespace(id=10), "deaths": SimpleNamespace(id=11)},
                                      entities={"old": old, "alice": alice, "bob": bob})
        server = SimpleNamespace(entity_manager=SimpleNamespace(
            get_entity_type=lambda code: player_type if code == "player" else None))
        repository = _Repository({
            2: [{"stat_id": 10, "value_int": 5, "value_real": None, "value_text": None},
                {"stat_id": 11, "value_int": 7, "value_real": None, "value_text": None}],
            3: [{"stat_id": 10, "value_int": 9, "value_real": None, "value_text": None}],
        })

        async def run(fn, *args):
            return fn(*args)

        context = SimpleNamespace(repository=repository, run=run)
        refreshed = await _refresh_loaded_meanwhile(context, server, {("player", "old")})
        self.assertEqual(refreshed, 2)
        self.assertEqual(repository.calls, [[2, 3]])                  # one read, the entities there before left out
        self.assertEqual(alice.values, {"kills": 5, "deaths": 7})
        self.assertEqual(bob.values, {})                              # changed since: its own value is kept
        self.assertEqual(old.values, {})

    async def test_nothing_loaded_meanwhile_reads_nothing(self):
        repository = _Repository({})
        server = SimpleNamespace(entity_manager=SimpleNamespace(get_entity_type=lambda code: None))
        context = SimpleNamespace(repository=repository, run=None)
        self.assertEqual(await _refresh_loaded_meanwhile(context, server, set()), 0)
        self.assertEqual(repository.calls, [])


if __name__ == "__main__":
    unittest.main()
