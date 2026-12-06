"""#291: a pack can extend another one, and the result is a plain pack."""
import json
import tempfile
import unittest
from pathlib import Path

from pulsestats.utils.packfile import PackInheritanceError, merge, read_pack

PARENT = {
    "_comment": "parent",
    "entity_types": [{"code": "player", "display_name": "Players", "data": {"a": 1, "b": {"c": 2, "d": 3}}}],
    "events": [{"event_name": "e1"}, {"event_name": "e2"}, {"event_name": "e3"}],
    "stats": [{"entity_type": "player", "stat_key": "kills", "value_config": {"rules": [1, 2]}},
              {"entity_type": "player", "stat_key": "skill", "display_name": "Skill", "is_main": True}],
    "server_config": {"A": 1, "B": 2},
    "tests": {"plugins": ["parent.sp"]},
}


class MergeTests(unittest.TestCase):
    def test_change_add_remove(self):
        child = {
            "extends": "p.json",
            "remove": {"events": ["e2"], "stats": [{"entity_type": "player", "stat_key": "kills"}],
                       "server_config": ["B"]},
            "entity_types": [{"code": "player", "data": {"b": {"d": None, "e": 4}}}],
            "stats": [{"entity_type": "player", "stat_key": "skill", "display_name": "Points", "is_main": None},
                      {"entity_type": "player", "stat_key": "infections"}],
            "server_config": {"C": 3},
        }
        out = merge(PARENT, child)
        self.assertNotIn("extends", out)
        self.assertNotIn("remove", out)
        self.assertNotIn("tests", out)
        self.assertNotIn("_comment", out)
        self.assertEqual(out["entity_types"][0]["data"], {"a": 1, "b": {"c": 2, "e": 4}})
        self.assertEqual(out["entity_types"][0]["display_name"], "Players")
        self.assertEqual([e["event_name"] for e in out["events"]], ["e1", "e3"])
        self.assertEqual(out["stats"], [{"entity_type": "player", "stat_key": "skill", "display_name": "Points"},
                                        {"entity_type": "player", "stat_key": "infections"}])
        self.assertEqual(out["server_config"], {"A": 1, "C": 3})

    def test_config_descriptions_merge_and_go_with_their_key(self):
        parent = {"server_config": {"A": 1, "B": 2}, "server_config_descriptions": {"A": "a", "B": "b"}}
        child = {"extends": "p.json", "remove": {"server_config": ["B"]},
                 "server_config": {"C": 3}, "server_config_descriptions": {"A": "new a", "C": "c"}}
        out = merge(parent, child)
        self.assertEqual(out["server_config"], {"A": 1, "C": 3})
        self.assertEqual(out["server_config_descriptions"], {"A": "new a", "C": "c"})

    def test_lists_are_replaced_and_replace_replaces(self):
        child = {"extends": "p.json", "stats": [
            {"entity_type": "player", "stat_key": "kills", "value_config": {"rules": [9]}},
            {"entity_type": "player", "stat_key": "skill", "_replace": True}]}
        out = merge(PARENT, child)
        self.assertEqual(out["stats"][0]["value_config"], {"rules": [9]})
        self.assertEqual(out["stats"][1], {"entity_type": "player", "stat_key": "skill"})

    def test_a_listed_key_places_the_item(self):
        out = merge(PARENT, {"extends": "p.json", "events": [{"event_name": "e1"}]})
        self.assertEqual([e["event_name"] for e in out["events"]], ["e2", "e3", "e1"])

    def test_removing_what_the_parent_has_not_is_an_error(self):
        with self.assertRaises(PackInheritanceError):
            merge(PARENT, {"extends": "p.json", "remove": {"events": ["nope"]}})
        with self.assertRaises(PackInheritanceError):
            merge(PARENT, {"extends": "p.json", "remove": {"nope": []}})

    def test_the_parent_is_not_modified(self):
        before = json.dumps(PARENT)
        merge(PARENT, {"extends": "p.json", "entity_types": [{"code": "player", "data": {"a": 5}}]})
        self.assertEqual(json.dumps(PARENT), before)


class FileTests(unittest.TestCase):
    def write(self, folder, name, data):
        (Path(folder) / name).write_text(json.dumps(data), encoding="utf-8")

    def test_a_chain_resolves(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "a.json", PARENT)
            self.write(d, "b.json", {"extends": "a.json", "server_config": {"B": 5}})
            self.write(d, "c.json", {"extends": "b.json", "remove": {"server_config": ["A"]}})
            self.assertEqual(read_pack(Path(d) / "c.json")["server_config"], {"B": 5})

    def test_a_circle_and_a_missing_parent_are_errors(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "a.json", {"extends": "b.json"})
            self.write(d, "b.json", {"extends": "a.json"})
            self.write(d, "c.json", {"extends": "nope.json"})
            for name in ("a.json", "c.json"):
                with self.assertRaises(PackInheritanceError):
                    read_pack(Path(d) / name)

    def test_a_parent_is_found_in_the_first_folder_that_has_it(self):
        # the panel's own packs (packs/) are built on the shipped ones (games/), and a custom copy wins
        with tempfile.TemporaryDirectory() as custom, tempfile.TemporaryDirectory() as shipped:
            self.write(shipped, "base.json", {"server_config": {"A": 1}})
            self.write(custom, "kid.json", {"extends": "base.json", "server_config": {"B": 2}})
            folders = (Path(custom), Path(shipped))
            self.assertEqual(read_pack(Path(custom) / "kid.json", folders=folders)["server_config"], {"A": 1, "B": 2})
            with self.assertRaises(PackInheritanceError):
                read_pack(Path(custom) / "kid.json")                   # next to it only: not there
            self.write(custom, "base.json", {"server_config": {"A": 3}})
            self.assertEqual(read_pack(Path(custom) / "kid.json", folders=folders)["server_config"], {"A": 3, "B": 2})

    def test_the_shipped_children_extend_the_default_pack(self):
        games = Path(__file__).resolve().parent.parent / "games"
        for name in ("css_ze.json", "css_zombie.json"):
            raw = json.loads((games / name).read_text(encoding="utf-8"))
            self.assertEqual(raw["extends"], "css_default.json", name)
            self.assertNotIn("extends", read_pack(games / name))


if __name__ == "__main__":
    unittest.main()
