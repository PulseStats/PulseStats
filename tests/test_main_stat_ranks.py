"""
The main stat of a type is the one it is ranked by, and a type has one.

Before, the players' `kills` was flagged main while they were ranked by skill, a map had one rankable stat out of
fourteen and a hit group none. Now: one main stat per type (making one main takes it from the other), a main stat
is always rankable, and the panel's "Ranked by" makes the chosen stat the main one.
"""
import unittest

from tests.packs import ALL_PACKS, load_pack
from tests.test_integration import IntegrationBase


class MainStatTests(IntegrationBase):
    """css_default is loaded."""

    def stats(self, code):
        return self.server.entity_manager.get_entity_type(code=code).stats

    def main_of(self, code):
        return [d.stat_key for d in self.stats(code).values() if d.is_main]

    async def test_the_shipped_pack_ranks_each_type_by_its_main_stat(self):
        for code, key in (("player", "skill"), ("weapon", "kills"), ("map", "played"), ("hitgroup", "hits_count"),
                          ("team", "team_points")):
            with self.subTest(type=code):
                entity_type = self.server.entity_manager.get_entity_type(code=code)
                self.assertEqual(self.main_of(code), [key])
                self.assertEqual(self.server.main_stat(entity_type).stat_key, key)

    async def test_every_map_stat_can_be_ranked(self):
        unranked = [d.stat_key for d in self.stats("map").values()
                    if not d.is_derived and d.stat_type.value != "time" and not d.is_leaderboard]
        self.assertEqual(unranked, [])

    async def test_a_new_main_stat_takes_it_from_the_old_one_and_is_rankable(self):
        manager = self.server.entity_manager.stat_manager
        await manager.edit_stat("map", "rounds", {"is_main": True, "is_leaderboard": False})
        self.assertEqual(self.main_of("map"), ["rounds"])
        self.assertTrue(self.stats("map")["rounds"].is_leaderboard)
        map_type = self.server.entity_manager.get_entity_type(code="map")
        self.assertEqual(self.server.main_stat(map_type).stat_key, "rounds")

    async def test_ranked_by_makes_the_stat_main(self):
        manager = self.server.entity_manager.stat_manager
        hitgroup = self.server.entity_manager.get_entity_type(code="hitgroup")
        weapon = self.server.entity_manager.get_entity_type(code="weapon")
        await manager.set_main_stat(weapon, "kills")
        self.assertEqual(self.main_of("weapon"), ["kills"])
        self.assertEqual(self.server.main_stat(hitgroup).stat_key, "hits_count")

    async def test_the_ranking_choice_follows_a_new_main_stat(self):
        em = self.server.entity_manager
        map_type = em.get_entity_type(code="map")
        await em.register_entity_type("map", map_type.display_name, {**map_type.data, "main_stat": "played"})
        await em.stat_manager.edit_stat("map", "kills", {"is_main": True})
        map_type = em.get_entity_type(code="map")
        self.assertEqual(map_type.main_stat_key, "kills")
        self.assertEqual(self.server.main_stat(map_type).stat_key, "kills")


class EveryPackTests(unittest.TestCase):
    def test_one_main_stat_per_type_and_it_is_rankable(self):
        for path in ALL_PACKS:
            pack = load_pack(path)
            by_type = {}
            for stat in pack.get("stats", []):
                if stat:
                    by_type.setdefault(stat["entity_type"], []).append(stat)
            for code, stats in by_type.items():
                if code == "server":
                    continue
                mains = [s["stat_key"] for s in stats if s.get("is_main")]
                with self.subTest(pack=path.name, type=code):
                    self.assertLessEqual(len(mains), 1, mains)
                    if code in ("player", "weapon", "map", "hitgroup"):
                        self.assertEqual(len(mains), 1)
                    for stat in stats:
                        if stat.get("is_main"):
                            self.assertTrue(stat.get("is_leaderboard"))
                            self.assertNotIn("formula", stat.get("value_config", {}))
                    if code == "player" and any(s["stat_key"] == "skill" for s in stats):
                        self.assertEqual(mains, ["skill"])


if __name__ == "__main__":
    unittest.main()
