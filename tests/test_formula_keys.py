"""
Config keys that are formulas (the Formulas page): a pack's `formulas` gives a config key a display name and a
category, and the kill's skill of the shipped packs is two of them (skill.player_death.attacker / .victim).
"""
import importlib.util
import itertools
import unittest
from pathlib import Path

from pulsestats.resolvers.Evaluator import Evaluator
from pulsestats.server.ServerConfig import ServerConfig, clean_formula
from pulsestats.utils.common import unflatten_dict
from pulsestats.utils.packfile import merge
from tests.packs import load_pack
from tests.test_pack_actions import PackFilesBase

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)


def old_attacker(att, vic, mult, cap, most, same=False):
    """The attacker's skill of a kill as the rule computed it before it was a formula."""
    if same:
        return 0
    ratio = vic / max(att, 1)
    if cap <= 0:
        return most if int(ratio * 5 * mult) > most else int(ratio * 5 * mult)
    if ratio < 0.7:
        return int(0.7 * 5 * mult)
    if ratio > 1.4:
        return int(1.4 * 5 * mult)
    return int(ratio * 5 * mult)


def old_victim(change, mode, most):
    if change is None:
        raw = 0
    else:
        raw = {1: int(change * 0.75), 2: int(change * 0.5), 3: int(change * 0.25), 4: 0}.get(mode, change)
    return 0 if raw <= 0 else most if raw > most else raw


class KillFormulaTests(unittest.TestCase):
    def test_the_formulas_give_what_the_old_rules_gave(self):
        for name in ("css_default.json", "source_default.json", "tf2.json"):
            config = load_pack(ROOT / "games" / name)["server_config"]
            for att, vic, mult, cap, most, mode, same in itertools.product(
                    (0, 1, 500, 1000, 2500), (0, 400, 1000, 3000), (0.5, 1.0, 1.6), (0, 1.0), (25, 4),
                    (0, 1, 2, 3, 4, 7), (False, True)):
                ctx = {
                    "attacker": {"target_name": "a", "stats": {"skill": att}},
                    "victim": {"target_name": "a" if same else "v", "stats": {"skill": vic}},
                    "weapon": {"infos": {"multiplier": mult}},
                    "config": unflatten_dict({**config, "SkillRatioCap": cap, "SkillMaxChange": most,
                                              "SkillMode": mode}),
                    "variables": {},
                }
                gained = Evaluator.evaluate("config.skill.player_death.attacker", ctx)
                self.assertEqual(gained, old_attacker(att, vic, mult, cap, most, same), (name, att, vic, mult, cap))
                ctx["variables"] = {"attacker_skill_change": gained}
                self.assertEqual(Evaluator.evaluate("config.skill.player_death.victim", ctx),
                                 old_victim(gained, mode, most), (name, gained, mode, most))
                ctx["variables"] = {}
                self.assertEqual(Evaluator.evaluate("config.skill.player_death.victim", ctx), 0)


class KillBasePointsTests(unittest.TestCase):
    def test_the_base_points_and_the_most_a_kill_gives_are_formulas_the_kill_reads(self):
        for name in ("css_default.json", "source_default.json", "tf2.json"):
            bundle = load_pack(ROOT / "games" / name)
            config = bundle["server_config"]
            self.assertEqual(config["skill.kill_base_points"], 5, name)
            self.assertEqual(bundle["formulas"]["skill.kill_base_points"]["display_name"], "Base points for a kill")
            self.assertEqual(bundle["formulas"]["SkillMaxChange"]["display_name"], "Most points one kill can give")
            for cap in (0, 1.0):
                ctx = {
                    "attacker": {"target_name": "a", "stats": {"skill": 1000}},
                    "victim": {"target_name": "v", "stats": {"skill": 1000}},
                    "weapon": {"infos": {"multiplier": 1.0}},
                    "config": unflatten_dict({**config, "SkillRatioCap": cap, "SkillMaxChange": 100,
                                              "skill.kill_base_points": 8}),
                    "variables": {},
                }
                self.assertEqual(Evaluator.evaluate("config.skill.player_death.attacker", ctx), 8, (name, cap))
                ctx["config"]["SkillMaxChange"] = 6
                self.assertEqual(Evaluator.evaluate("config.skill.player_death.attacker", ctx), 6 if cap == 0 else 8)

    def test_the_zombie_packs_do_not_carry_the_kill_formulas_they_do_not_read(self):
        for name in ("css_zombie.json", "css_ze.json"):
            config = load_pack(ROOT / "games" / name)["server_config"]
            for key in ("skill.kill_base_points", "skill.player_death.attacker", "skill.player_death.victim"):
                self.assertNotIn(key, config, (name, key))


class FormulaConfigTests(unittest.TestCase):
    def test_what_a_formula_is(self):
        self.assertEqual(clean_formula({"display_name": " Kill ", "category": "Player"}),
                         {"display_name": "Kill", "category": "Player"})
        self.assertIsNone(clean_formula(None))
        for bad in ("Kill", {"category": "Player"}, {"display_name": ""}, {"display_name": "x" * 129},
                    {"display_name": "Kill", "colour": "red"}, {"display_name": "Kill", "category": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_formula(bad)

    def test_the_layers(self):
        config = ServerConfig()
        config.set_game_defaults({"skill.kill": 5, "ChatTag": "x", "skill.broken": 1},
                                 formulas={"skill.kill": {"display_name": "Kill", "category": "Player"},
                                           "skill.broken": {"nope": 1}, "skill.gone": {"display_name": "Gone"}})
        self.assertEqual(config.formula_of("skill.kill"), {"display_name": "Kill", "category": "Player"})
        self.assertIsNone(config.formula_of("ChatTag"))
        self.assertIsNone(config.formula_of("skill.broken"))        # a broken formula is a plain key
        self.assertIsNone(config.formula_of("skill.gone"))          # no value: no formula
        config.set_overrides({"skill.kill": 7, "my.bonus": "2 if event.headshot else 1"},
                             formulas={"my.bonus": {"display_name": "Bonus"}})
        self.assertEqual(config.formula_keys(), ["my.bonus", "skill.kill"])
        self.assertEqual(config.formula_of("my.bonus"), {"display_name": "Bonus"})
        self.assertTrue(config.is_game_key("skill.kill"))
        self.assertFalse(config.is_game_key("my.bonus"))
        self.assertEqual(config.game_value("skill.kill"), 5)
        self.assertEqual(config.pack_formulas(), {"skill.kill": {"display_name": "Kill", "category": "Player"},
                                                  "my.bonus": {"display_name": "Bonus"}})
        config.clear_override("my.bonus")
        self.assertEqual(config.formula_keys(), ["skill.kill"])

    def test_a_setting_is_never_a_formula(self):
        config = ServerConfig({"MinPlayers": 0})
        config.set_game_defaults({"MinPlayers": 2}, formulas={"MinPlayers": {"display_name": "Min"}})
        self.assertIsNone(config.formula_of("MinPlayers"))

    def test_an_older_game_has_the_shipped_packs_formulas(self):
        """A game whose pack was applied before the formulas came still lists the keys it has."""
        config = ServerConfig()
        config.set_game_defaults({"skill.planted_the_bomb": 10})
        self.assertEqual(config.formula_of("skill.planted_the_bomb")["category"], "Player")


class PackFormulaTests(unittest.TestCase):
    def test_a_child_inherits_the_formulas_and_removing_the_key_removes_its_formula(self):
        parent = {"server_config": {"a": 1, "b": 2}, "formulas": {"a": {"display_name": "A"}, "b": {"display_name": "B"}}}
        child = {"remove": {"server_config": ["b"]}, "server_config": {"c": 3}, "formulas": {"c": {"display_name": "C"}}}
        merged = merge(parent, child)
        self.assertEqual(merged["formulas"], {"a": {"display_name": "A"}, "c": {"display_name": "C"}})

    def test_a_formula_must_be_a_key_of_the_pack_and_well_formed(self):
        bundle = load_pack(ROOT / "games" / "source_default.json")
        bundle["formulas"] = {**bundle["formulas"], "nope": {"display_name": "Nope"},
                              "SkillMode": {"category": "Player"}}
        errors = imp.validate_pack(bundle)
        self.assertIn("formulas[nope]: not a key of server_config", errors)
        self.assertIn("formulas[SkillMode]: a formula needs a display_name", errors)

    def test_every_amount_of_points_of_the_shipped_packs_is_a_formula(self):
        for path in sorted((ROOT / "games").glob("*.json")):
            bundle = load_pack(path)
            for key in bundle.get("server_config") or {}:
                if key.startswith(("skill.", "team_points.")) or key.endswith("_points"):
                    with self.subTest(pack=path.name, key=key):
                        meta = (bundle.get("formulas") or {}).get(key)
                        self.assertIsNotNone(meta)
                        self.assertTrue(meta.get("category"))

    def test_the_import_stores_them(self):
        store = imp.MemoryStore()
        imp.import_pack(store, 1, load_pack(ROOT / "games" / "css_default.json"))
        self.assertEqual(store.server_config_formulas[(1, "skill.player_death.attacker")]["display_name"],
                         "Points for a kill")


class PackApplyFormulaTests(PackFilesBase):
    async def test_applying_a_pack_makes_its_formulas_and_a_generated_pack_carries_them(self):
        applied = await self.admin.post("/api/servers/test1/apply-pack", {"pack": "css_default.json"})
        self.assertEqual(applied.json()["errors"], [])
        self.assertEqual(self.server.config.formula_of("skill.player_death.attacker"),
                         {"display_name": "Points for a kill", "category": "Player"})
        game_id = self.server.game.id
        self.assertEqual(self.repo.game_config_formulas[game_id]["skill.cts_win"]["category"], "Round")
        content = (await self.admin.post("/api/servers/test1/packs/generate", {})).json()["content"]
        self.assertEqual(content["formulas"]["skill.player_death.attacker"]["display_name"], "Points for a kill")
        self.assertEqual(content["formulas"]["team_points.planted_the_bomb"]["category"], "Team")
