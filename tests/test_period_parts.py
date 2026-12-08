"""
#535: a round is level 5, inside the map's 10, and still not "the finest period" - it is a part of the map.

`is_part` / `wholes` are what the finest-period lookups (in-game `get period`, a listing's trend, the overview's
last day) go through, so a pack whose rounds nest inside its maps keeps counting over the map.
"""
import unittest
from types import SimpleNamespace

from pulsestats.api.web.listings import trend_kind
from pulsestats.period.PeriodManager import PeriodType, is_part, wholes


def ptype(kind, level, open_event=None, scope_role=None, interval_days=None):
    return PeriodType(kind=kind, display_name=kind, open_event=open_event, close_event=open_event and kind + "_end",
                      scope_role=scope_role, interval_days=interval_days, level=level)


MAP = ptype("map", 10, "map_start", "map")
ROUND = ptype("round", 5, "round_start", "map")
DAY = ptype("day", 30, interval_days=1)
WEEK = ptype("week", 40, interval_days=7)


class PartTests(unittest.TestCase):
    def test_a_round_of_the_map_is_a_part_of_it(self):
        types = [MAP, ROUND, DAY, WEEK]
        self.assertTrue(is_part(ROUND, types))
        self.assertEqual([t.kind for t in wholes(types)], ["map", "day", "week"])

    def test_the_map_and_fixed_windows_are_not_parts(self):
        types = [MAP, ROUND, DAY, WEEK]
        self.assertFalse(is_part(MAP, types))
        self.assertFalse(is_part(DAY, types))           # a day inside a week tiles the timeline: it is not a part

    def test_a_finer_kind_about_something_else_is_not_a_part(self):
        unscoped = ptype("round", 5, "round_start")
        self.assertFalse(is_part(unscoped, [MAP, unscoped]))
        other = ptype("life", 5, "spawn", "player")
        self.assertFalse(is_part(other, [MAP, other]))

    def test_a_round_alone_is_kept(self):
        self.assertEqual(wholes([ROUND]), [ROUND])

    def test_the_trend_is_counted_over_the_map_not_its_rounds(self):
        server = SimpleNamespace(period_manager=SimpleNamespace(types={t.kind: t for t in (MAP, ROUND, DAY, WEEK)}))
        self.assertEqual(trend_kind(server), "map")


if __name__ == "__main__":
    unittest.main()
