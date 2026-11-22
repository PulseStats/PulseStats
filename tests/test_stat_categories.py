"""
Stat categories: a stat says which entity of another type it is about, and the daemon answers which one an
entity prefers (its favourite team, its favourite weapon) without knowing what a team or a weapon is.

See pulsestats/entity/stat/stat.py (StatCategory) and EntityType.favourites().
"""
import unittest

from pulsestats.entity.EntityType import EntityType
from pulsestats.entity.stat.stat import EntityStatDefinition, StatCategory


def stat(key, category=None, value_type="int", **extra):
    config = {"type": value_type, "initial": 0, **extra}
    if category is not None:
        config["category"] = category
    return EntityStatDefinition(0, key, key.title(), None, config)


class ParsingTests(unittest.TestCase):
    def test_the_short_form_is_type_colon_entity(self):
        parsed = stat("infections", "team:zombies").category
        self.assertEqual(parsed, StatCategory("team", "zombies", "team", 1.0))

    def test_the_group_defaults_to_the_entity_type(self):
        """Every `damage_weapon_*` is one weapon's damage in the same unit: the type IS the question."""
        self.assertEqual(stat("damage_weapon_ak47", "weapon:ak47").category.group, "weapon")

    def test_the_long_form_names_a_group_and_a_weight(self):
        parsed = stat("humans_time", {"entity_type": "team", "target_name": "humans",
                                      "group": "playtime", "weight": 2}).category
        self.assertEqual(parsed, StatCategory("team", "humans", "playtime", 2.0))

    def test_no_category_is_no_category(self):
        self.assertIsNone(stat("kills").category)

    def test_a_category_is_refused_when_it_cannot_be_one(self):
        for bad in (
            {"entity_type": "team"},                                  # no entity
            {"entity_type": "team", "target_name": " zombies"},       # not a target name as it is stored
            {"entity_type": "1 team", "target_name": "zombies"},      # not a type code
            {"entity_type": "team", "target_name": "z", "group": "a b"},
            {"entity_type": "team", "target_name": "z", "weight": "heavy"},
            {"entity_type": "team", "target_name": "z", "nope": 1},
            5,
            [],
        ):
            with self.subTest(category=bad), self.assertRaises(ValueError):
                stat("x", bad)

    def test_only_a_numeric_stat_can_be_categorised(self):
        # the favourite is the biggest total in a group, and a string or a bool has no biggest
        for value_type, initial in (("string", ""), ("bool", False)):
            with self.subTest(type=value_type), self.assertRaisesRegex(ValueError, "numeric"):
                stat("x", "team:zombies", value_type=value_type, initial=initial)
        for value_type in ("int", "float", "duration", "time"):
            with self.subTest(type=value_type):
                self.assertIsNotNone(stat("x", "team:zombies", value_type=value_type).category)


class FavouriteTests(unittest.TestCase):
    def setUp(self):
        self.type = EntityType(1, "player", "Player")
        self.definitions = {
            # two questions about the same entity type, in their own groups: seconds and counts do not add up
            "humans_time": stat("humans_time", {"entity_type": "team", "target_name": "humans",
                                                "group": "playtime"}, value_type="duration"),
            "zombies_time": stat("zombies_time", {"entity_type": "team", "target_name": "zombies",
                                                  "group": "playtime"}, value_type="duration"),
            "infections": stat("infections", {"entity_type": "team", "target_name": "zombies",
                                              "group": "deeds"}),
            "defending": stat("defending", {"entity_type": "team", "target_name": "humans",
                                            "group": "deeds"}),
            "damage_weapon_ak47": stat("damage_weapon_ak47", "weapon:ak47"),
            "damage_weapon_awp": stat("damage_weapon_awp", "weapon:awp"),
            "kills": stat("kills"),
        }
        for key, definition in self.definitions.items():
            self.type.stats[key] = definition

    def favourites(self, **values):
        return {row["group"]: row for row in self.type.favourites(lambda d: values.get(d.stat_key, 0))}

    def test_a_group_per_question_and_the_biggest_total_wins(self):
        rows = self.favourites(humans_time=100, zombies_time=400, infections=3, defending=9,
                               damage_weapon_ak47=1200, damage_weapon_awp=300)
        self.assertEqual(rows["playtime"]["target_name"], "zombies")
        self.assertEqual(rows["playtime"]["entity_type"], "team")
        self.assertEqual(rows["deeds"]["target_name"], "humans")
        self.assertEqual(rows["weapon"]["target_name"], "ak47")
        # and it says where the answer came from
        self.assertEqual(rows["playtime"]["stat_keys"], ["zombies_time"])

    def test_stats_about_the_same_entity_add_up_within_their_group(self):
        self.type.stats["zombie_kills"] = stat("zombie_kills", {"entity_type": "team",
                                                                "target_name": "zombies", "group": "deeds"})
        rows = self.favourites(infections=3, zombie_kills=8, defending=9)
        self.assertEqual(rows["deeds"]["target_name"], "zombies")
        self.assertEqual(rows["deeds"]["value"], 11)
        self.assertEqual(sorted(rows["deeds"]["stat_keys"]), ["infections", "zombie_kills"])

    def test_a_weight_scales_a_stat_inside_its_group(self):
        self.type.stats["infections"] = stat("infections", {"entity_type": "team", "target_name": "zombies",
                                                            "group": "deeds", "weight": 5})
        rows = self.favourites(infections=3, defending=9)
        self.assertEqual(rows["deeds"]["target_name"], "zombies")     # 15 beats 9
        self.assertEqual(rows["deeds"]["value"], 15)

    def test_nothing_played_is_no_favourite_rather_than_the_first_entity(self):
        rows = self.favourites()
        for row in rows.values():
            self.assertIsNone(row["target_name"], row["group"])
            self.assertIsNone(row["value"], row["group"])
        # the ranking is still there, so a page can show that everything is at zero
        self.assertEqual([entry["target_name"] for entry in rows["weapon"]["ranking"]], ["ak47", "awp"])

    def test_the_ranking_is_every_candidate_best_first(self):
        rows = self.favourites(damage_weapon_ak47=10, damage_weapon_awp=70)
        self.assertEqual([(e["target_name"], e["value"]) for e in rows["weapon"]["ranking"]],
                         [("awp", 70.0), ("ak47", 10.0)])

    def test_an_uncategorised_stat_is_in_no_group(self):
        self.assertNotIn("kills", [key for group in self.type.category_groups.values()
                                   for key in (d.stat_key for d in group)])

    def test_a_type_with_no_category_computes_nothing(self):
        plain = EntityType(2, "map", "Map")
        plain.stats["played"] = stat("played")
        self.assertFalse(plain.favourites_available)
        self.assertEqual(plain.favourites(lambda d: 1), [])
        self.assertTrue(self.type.favourites_available)


if __name__ == "__main__":
    unittest.main()
