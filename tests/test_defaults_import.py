"""
Tests for tools/import_pack_to_defaults.py and tools/clone_defaults.sql.

The import logic runs against an in-memory store. The clone SQL runs for real against SQLite (plain INSERT ... SELECT with
joins; only `INSERT IGNORE` and the @variables are translated): id re-mapping, idempotency, independent servers.
The MySQL-specific upsert statements of MysqlStore can only be tested on MySQL (the CI job `mysql-integration` does).
"""
import copy
import importlib.util
import json
import sqlite3
import unittest
from pathlib import Path

from pulsestats.utils.sql import split_sql_statements

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)

# a small self-contained pack: types, infos, events (with roles), stats (one derived), periods, awards, server config
MINI = {
    "entity_types": [{"code": "map", "display_name": "Maps", "data": {"auto_create": True}},
                      {"code": "weapon", "display_name": "Weapons", "data": {"auto_create": True}}],
    "infos": [{"entity_type": "weapon", "info_key": "slot", "display_name": "Slot", "value_type": "string", "default_value": "unknown"},
              {"entity_type": "weapon", "info_key": "image", "display_name": "Image", "value_type": "string", "default_value": "", "web_only": True}],
    "entities": [{"entity_type": "weapon", "target_name": "ak47", "display_name": "AK-47",
                  "data": {"image": "/api/images/weapons/light/svg/ak47.svg"},
                  "infos": {"slot": "primary", "image": "ak47.png"}}],
    "events": [
        {"event_name": "player_death", "event_displayname": "Death", "roles": {"attacker": "player", "victim": "player", "weapon": "weapon"},
         "event_data": {"headshot": {"type": "bool", "default": False}}},
        {"event_name": "player_infect", "event_displayname": "Infect", "roles": {"attacker": "player", "victim": "player"}},
        {"event_name": "map_start", "event_displayname": "Map start", "roles": {"map": "map"}},
        {"event_name": "map_end", "event_displayname": "Map end", "roles": {"map": "map"}},
    ],
    "stats": [
        {"entity_type": "player", "stat_key": "kills", "display_name": "Kills", "is_leaderboard": True,
         "value_config": {"type": "int", "initial": 0, "events": {"player_death": {"role": "attacker", "increment": [
             {"if": "attacker.target_name != victim.target_name", "then": 1}, {"else": 0}]}}}},
        {"entity_type": "player", "stat_key": "deaths", "display_name": "Deaths",
         "value_config": {"type": "int", "initial": 0, "events": {"player_death": {"role": "victim", "increment": 1}}}},
        {"entity_type": "player", "stat_key": "infections", "display_name": "Infections",
         "value_config": {"type": "int", "initial": 0, "events": {"player_infect": {"role": "attacker", "increment": 1}}}},
        {"entity_type": "player", "stat_key": "kdr", "display_name": "K/D", "value_config": {"type": "float", "initial": 0.0,
         "formula": "round(stats.kills / max(stats.deaths, 1), 2)"}},
        {"entity_type": "weapon", "stat_key": "kills", "display_name": "Kills",
         "value_config": {"type": "int", "initial": 0, "events": {"player_death": {"increment": 1}}}},
    ],
    "period_types": [
        {"kind": "map", "display_name": "Map session", "open_event": "map_start", "close_event": "map_end", "scope_role": "map", "level": 10},
        {"kind": "week", "display_name": "Week", "interval_days": 7, "level": 40},
    ],
    "awards": [
        {"period_kind": "map", "award_key": "best_killer", "display_name": "Best killer", "entity_type": "player", "value_expression": "kills", "top_n": 3},
        {"period_kind": "map", "award_key": "best_infector", "display_name": "Best infector", "entity_type": "player", "value_expression": "infections * 2"},
        {"period_kind": "map", "award_key": "best_infector", "display_name": "Best infector (mako)", "entity_type": "player",
         "value_expression": "infections", "scope_target": "ze_mako_reactor"},
        {"period_kind": "map", "award_key": "clean_killer", "display_name": "Clean killer", "entity_type": "player",
         "value_config": {"variables": {"kd": "kills / max(deaths, 1)"}, "value": [{"if": "kills >= 3", "then": "variables.kd"}]}},
    ],
    "server_config": {"css_zescape.human_damage_required": 1000, "css_zescape.human_damage_points": 1},
}


def mini():
    return copy.deepcopy(MINI)


class ValidationTests(unittest.TestCase):
    def test_the_users_css_pack_is_valid(self):
        pack = json.loads((ROOT / "games" / "css_default.json").read_text(encoding="utf-8"))
        self.assertEqual(imp.validate_pack(pack), [])

    def test_the_mini_pack_is_valid(self):
        self.assertEqual(imp.validate_pack(mini()), [])

    def problems(self, mutate):
        bundle = mini()
        mutate(bundle)
        return " | ".join(imp.validate_pack(bundle))

    def stat(self, bundle, entity_type, key):
        return next(s for s in bundle["stats"] if s["entity_type"] == entity_type and s["stat_key"] == key)

    def test_problems_are_reported_before_anything_is_written(self):
        cases = {
            "unknown role": (lambda b: self.stat(b, "player", "kills")["value_config"]["events"]["player_death"].update(role="nobody"), "no role 'nobody'"),
            "typo in a name": (lambda b: self.stat(b, "player", "kills")["value_config"]["events"]["player_death"].update(
                increment=[{"if": "attacker2.target_name != victim.target_name", "then": 1}]), "attacker2"),
            "unknown event": (lambda b: self.stat(b, "player", "deaths")["value_config"]["events"].update(player_dead={"increment": 1}), "unknown event"),
            "ambiguous role": (lambda b: self.stat(b, "player", "deaths")["value_config"]["events"].update(player_death={"increment": 1}), "has 2 'player' roles"),
            "built-in event inside a pack": (lambda b: b["events"].append({"event_name": "player_connect", "event_displayname": "x"}), "built-in"),
            "formula reads a missing stat": (lambda b: self.stat(b, "player", "kdr")["value_config"].update(formula="stats.nope / 2"), "stat 'nope'"),
            "unknown period kind": (lambda b: b["awards"][0].update(period_kind="month"), "unknown period kind"),
            "award reads a non-stat": (lambda b: b["awards"][0].update(value_expression="kills + nope"), "nope"),
            "award reads a derived stat": (lambda b: b["awards"][0].update(value_expression="kdr"), "kdr"),
            "bad sort order": (lambda b: b["awards"][0].update(sort_order="up"), "sort_order"),
            "period with an unknown event": (lambda b: b["period_types"][0].update(close_event="map_finish"), "map_finish"),
            "scope role that is not a role": (lambda b: b["period_types"][0].update(scope_role="town"), "scope_role"),
            "fixed window with events": (lambda b: b["period_types"][1].update(open_event="map_start"), "no open/close"),
            "period stacked on itself": (lambda b: b["period_types"][0].update(requires_kind="map"), "cannot require itself"),
            "period stacked on nothing": (lambda b: b["period_types"][0].update(requires_kind="event"), "not a period type of this pack"),
            "periods stacked in a loop": (lambda b: (b["period_types"][0].update(requires_kind="week"),
                                                     b["period_types"][1].update(requires_kind="map")), "loops"),
            "bad server config key": (lambda b: b["server_config"].update({"bad key": 1}), "server_config"),
            "duplicate award": (lambda b: b["awards"].append(dict(b["awards"][0])), "duplicate"),
        }
        for name, (mutate, expected) in cases.items():
            self.assertIn(expected, self.problems(mutate), name)

    def kills_rule(self, bundle):
        return self.stat(bundle, "player", "kills")["value_config"]["events"]["player_death"]

    def test_variables_and_nested_conditions_are_checked(self):
        cases = {
            "a variable": ({"variables": {"ratio": "attacker2.stats.kills"}}, "attacker2"),
            "a nested then": ({"increment": [{"if": "true", "then": [{"if": "victim.stats.nope > 1", "then": 1}]}]}, "stat 'nope'"),
            "a nested else": ({"increment": [{"if": "true", "then": 1}, {"else": [{"if": "true", "then": "nope.stats.kills"}]}]}, "nope"),
            "a nested condition in a variable": ({"variables": {"x": [{"if": "true", "then": [{"if": "true", "then": "bad_name"}]}]}}, "bad_name"),
        }
        for name, (patch, expected) in cases.items():
            with self.subTest(name):
                bundle = mini()
                self.kills_rule(bundle).update(patch)
                self.assertIn(expected, " | ".join(imp.validate_pack(bundle)))

    def test_notification_placeholders_are_checked(self):
        cases = {
            "{attacker2.current_name}": "attacker2",
            "{attacker.stats.nope}": "stat 'nope'",
            "{attacker.infos.nope}": "info 'nope'",
            "{config.x}": "reads config 'x'",
            "{variables.nope}": "nope",
            "{attacker.stats.kills +}": "Syntax error",
        }
        for template, expected in cases.items():
            with self.subTest(template):
                bundle = mini()
                self.kills_rule(bundle)["notification"] = {"attacker": template}
                self.assertIn(expected, " | ".join(imp.validate_pack(bundle)))

    def test_a_valid_notification_is_accepted(self):
        bundle = mini()
        self.kills_rule(bundle)["notification"] = {"attacker": (
            "{green}{#ff0000}{TeamColor}{config.css_zescape.human_damage_points}{attacker.current_name} "
            "{format_num(attacker.stats.kills)} {attacker.stats.kdr} "
            "{variables.attacker_kills_change} {variables.victim_deaths_old} {event.headshot}")}
        self.assertEqual(imp.validate_pack(bundle), [])

    def test_event_listeners_are_checked(self):
        """#497: what an event does on its own is checked like a rule: its recipients and the config it reads."""
        valid = [{"enabled": "victim", "run": "1",
                  "notification": {"broadcast": "{config.css_zescape.human_damage_points} {event.name}",
                                   "victim": "Got by {attacker.current_name}"}}]
        bundle = mini()
        bundle["events"][2]["listeners"] = [{"notification": {"broadcast": "New map"}}]
        bundle["events"][0]["listeners"] = valid
        self.assertEqual(imp.validate_pack(bundle), [])
        cases = {
            "a recipient that is not a role": ([{"notification": {"nobody": "x"}}], "player role"),
            "a recipient that is not a player": ([{"notification": {"weapon": "x"}}], "player role"),
            "a config key the pack has not": ([{"run": "config.nothing + 1"}], "config 'nothing'"),
            "a shape": ([{"run": "1", "increment": 1}], "events[player_death]"),
        }
        for label, (listeners, expected) in cases.items():
            with self.subTest(label):
                bundle = mini()
                bundle["events"][0]["listeners"] = listeners
                self.assertIn(expected, " | ".join(imp.validate_pack(bundle)))

    def test_a_built_in_event_takes_listeners_and_nothing_else(self):
        """The form docs/guides/rules-actions.md shows, and the one an exported pack has."""
        item = {"event_name": "player_connect", "_comment": "greet them", "listeners": [
            {"enabled": "not event.is_bot and event.rank > 0",
             "notification": {"broadcast": "{event.name} (#{event.rank}) joined", "player": "Hello"}}]}
        bundle = mini()
        bundle["events"].append(item)
        self.assertEqual(imp.validate_pack(bundle), [])
        cases = {
            "another field": ({**item, "description": "mine"}, "only its 'listeners' can be set (not description)"),
            "a role it has not": ({**item, "listeners": [{"notification": {"victim": "x"}}]}, "player role"),
            "a config key the pack has not": ({**item, "listeners": [{"run": "config.nothing"}]}, "config 'nothing'"),
        }
        for label, (changed, expected) in cases.items():
            with self.subTest(label):
                bundle = mini()
                bundle["events"].append(changed)
                self.assertIn(expected, " | ".join(imp.validate_pack(bundle)))
        bundle = mini()
        bundle["events"] += [item, item]
        self.assertIn("events[player_connect]: duplicate", imp.validate_pack(bundle))

    def test_notification_enabled_is_checked(self):
        cases = {
            "evnt.headshot": "evnt",
            "thiss.stats.kills > 1": "thiss",
            "this.stats.nope > 1": "stat 'nope'",
            "variables.nope": "nope",
            "attacker.stats.nope > 1": "stat 'nope'",
        }
        for expression, expected in cases.items():
            for name, notification in (("per recipient", {"attacker": {"message": "x", "enabled": expression}}),
                                       ("whole rule", {"attacker": "x", "enabled": expression})):
                with self.subTest(name, expression=expression):
                    bundle = mini()
                    self.kills_rule(bundle)["notification"] = notification
                    self.assertIn(expected, " | ".join(imp.validate_pack(bundle)))

    def test_a_valid_notification_enabled_is_accepted(self):
        bundle = mini()
        self.kills_rule(bundle)["notification"] = {"enabled": "server.players >= 2", "attacker": {
            "message": "x", "enabled": "event.headshot and attacker.stats.kdr > 1 and variables.attacker_kills_change > 0"}}
        self.assertEqual(imp.validate_pack(bundle), [])

    def this_rule_problems(self, entity_type, event_name, rule):
        bundle = mini()
        bundle["stats"].append({"entity_type": entity_type, "stat_key": "maps_seen", "display_name": "Maps seen",
                                "value_config": {"type": "int", "initial": 0, "events": {event_name: rule}}})
        return " | ".join(imp.validate_pack(bundle))

    def test_a_this_rule_on_an_event_without_player_role_is_accepted(self):
        rule = {"role": "this", "increment": 1, "notification": {
            "this": "{this.name}: {this.stats.kills} kills, {variables.this_maps_seen_new} maps ({map.target_name})",
            "enabled": "this.stats.kills >= 0 and variables.this_maps_seen_change > 0"}}
        self.assertEqual(self.this_rule_problems("player", "map_start", rule), "")

    def test_a_this_rule_is_checked(self):
        cases = {
            "event with player roles": ("player", "player_death", {"role": "this", "increment": 1}, "has player roles"),
            "not a player stat": ("weapon", "map_start", {"role": "this", "increment": 1}, "only works for player"),
            "broadcast": ("player", "map_start", {"role": "this", "increment": 1, "notification": {"broadcast": "x"}},
                          "use the 'this' recipient instead of 'broadcast'"),
            "this recipient of a weapon stat": ("weapon", "player_death", {"increment": 1, "notification": {"this": "x"}},
                                                "needs a player stat"),
            "unknown this variable": ("player", "map_start", {"role": "this", "increment": 1,
                                      "notification": {"this": "{variables.this_nope_new}"}}, "this_nope_new"),
        }
        for name, (entity_type, event_name, rule, expected) in cases.items():
            with self.subTest(name):
                self.assertIn(expected, self.this_rule_problems(entity_type, event_name, rule))

    def info_rule_problems(self, events):
        bundle = mini()
        bundle["infos"].append({"entity_type": "player", "info_key": "flag", "display_name": "Flag",
                                "value_config": {"type": "bool", "initial": False, "events": events}})
        return imp.validate_pack(bundle)

    def test_info_rules_are_checked(self):
        cases = {
            "unknown event": ({"player_dead": {"role": "victim", "absolute": "event.mother"}}, "unknown event"),
            "unknown role": ({"player_infect": {"role": "nobody", "absolute": 1}}, "no role 'nobody'"),
            "ambiguous role": ({"player_infect": {"absolute": 1}}, "has 2 'player' roles"),
            "typo in a name": ({"player_infect": {"role": "victim", "absolute": "attacker2.stats.kills"}}, "attacker2"),
            "missing stat": ({"player_infect": {"role": "victim", "absolute": "victim.stats.nope"}}, "stat 'nope'"),
        }
        for name, (events, expected) in cases.items():
            with self.subTest(name):
                self.assertIn(expected, " | ".join(self.info_rule_problems(events)))

    def test_a_valid_info_rule_is_accepted(self):
        self.assertEqual(self.info_rule_problems({"player_infect": {"role": "victim", "absolute": "event.mother"}}), [])

    def test_every_other_check_of_the_pack(self):
        def rule(b, entity_type, key, event):
            return self.stat(b, entity_type, key)["value_config"]["events"][event]

        new_stat = {"entity_type": "car", "stat_key": "x", "display_name": "X", "value_config": {"type": "int", "initial": 0}}
        cases = {
            # entity types and infos
            "invalid entity type code": (lambda b: b["entity_types"][0].update(code="Bad-Code"), "entity_types[Bad-Code]"),
            "info of an unknown type": (lambda b: b["infos"].append({**b["infos"][0], "entity_type": "car"}), "unknown entity type 'car'"),
            "duplicate info": (lambda b: b["infos"].append(dict(b["infos"][0])), "infos[weapon.slot]: duplicate"),
            "web_only is not a boolean": (lambda b: b["infos"][1].update(web_only="yes"), "web_only must be a boolean"),
            "entity with unknown info": (lambda b: b["entities"][0]["infos"].update(nope="x"), "unknown info 'nope'"),
            "duplicate entity": (lambda b: b["entities"].append(dict(b["entities"][0])), "entities[weapon.ak47]: duplicate"),
            # events
            "duplicate event": (lambda b: b["events"].append(dict(b["events"][2])), "events[map_start]: duplicate"),
            "event overriding itself": (lambda b: b["events"][1].update(event_override_name="player_infect"), "cannot override itself"),
            "role of an unknown type": (lambda b: b["events"][1]["roles"].update(victim="car"), "role 'victim' uses unknown entity type 'car'"),
            "unknown event_entity_type": (lambda b: b["events"][2].update(event_entity_type="car"), "unknown event_entity_type 'car'"),
            # stats
            "stat of an unknown type": (lambda b: b["stats"].append(new_stat), "unknown entity type 'car'"),
            "duplicate stat": (lambda b: b["stats"].append(copy.deepcopy(b["stats"][1])), "stats[player.deaths]: duplicate"),
            "derived leaderboard stat": (lambda b: self.stat(b, "player", "kdr").update(is_leaderboard=True), "cannot be a leaderboard stat"),
            "formula with a bare name": (lambda b: self.stat(b, "player", "kdr")["value_config"].update(formula="kills / 2"),
                                         "formula uses unknown names ['kills']"),
            "role of another type": (lambda b: rule(b, "weapon", "kills", "player_death").update(role="attacker"),
                                     "role 'attacker' of 'player_death' is a 'player', not a 'weapon'"),
            "rule reads a derived stat": (lambda b: rule(b, "player", "deaths", "player_death").update(increment="attacker.stats.kdr"),
                                          "reads stat 'kdr' of 'player'"),
            "rule reads a missing info": (lambda b: rule(b, "player", "deaths", "player_death").update(increment="len(victim.infos.nope)"),
                                          "reads info 'nope' of 'player'"),
            # period types
            "period without a display name": (lambda b: b["period_types"][1].update(display_name=""), "'display_name' is required"),
            "duplicate period kind": (lambda b: b["period_types"].append(dict(b["period_types"][1])), "period_types[week]: duplicate"),
            "interval of zero days": (lambda b: b["period_types"][1].update(interval_days=0), "interval_days must be an integer >= 1"),
            "interval that is a boolean": (lambda b: b["period_types"][1].update(interval_days=True), "interval_days must be an integer >= 1"),
            "level that is a string": (lambda b: b["period_types"][0].update(level="10"), "level must be an integer"),
            "level that is a boolean": (lambda b: b["period_types"][0].update(level=True), "level must be an integer"),
            "level that is a float": (lambda b: b["period_types"][1].update(level=4.5), "level must be an integer"),
            "level too large for INT": (lambda b: b["period_types"][1].update(level=2**31), "level must be an integer"),
            # awards
            "award key with a space": (lambda b: b["awards"][0].update(award_key="best killer"), "award_key must be an identifier"),
            "award without a display name": (lambda b: b["awards"][0].update(display_name=""), "display_name is required"),
            "award of an unknown type": (lambda b: b["awards"][0].update(entity_type="car"), "unknown entity type 'car'"),
            "empty award expression": (lambda b: b["awards"][0].update(value_expression=""), "value_expression must be a string (max 512)"),
            "award expression too long": (lambda b: b["awards"][0].update(value_expression="kills+" * 90 + "kills"), "max 512"),
            "award expression syntax": (lambda b: b["awards"][0].update(value_expression="kills +"), "Syntax error"),
            "award with both forms": (lambda b: b["awards"][0].update(value_config={"value": "kills"}), "value_expression or value_config (not both)"),
            "award with neither form": (lambda b: b["awards"][0].pop("value_expression"), "value_expression or value_config (not both)"),
            "value_config that is a string": (lambda b: b["awards"][3].update(value_config="kills"), "must be an object with 'value'"),
            "value_config without a value": (lambda b: b["awards"][3]["value_config"].pop("value"), "must be an object with 'value'"),
            "value_config with an unknown key": (lambda b: b["awards"][3]["value_config"].update(min=1), "must be an object with 'value'"),
            "value_config condition syntax": (lambda b: b["awards"][3]["value_config"].update(value=[{"if": "kills >", "then": 1}]), "Syntax error"),
            "value_config else first": (lambda b: b["awards"][3]["value_config"].update(value=[{"else": "kills"}]), "no matching `if`"),
            "value_config reads a non-stat": (lambda b: b["awards"][3]["value_config"].update(value=[{"if": "headshots > 1", "then": "kills"}]), "['headshots']"),
            "variable read before it exists": (lambda b: b["awards"][3]["value_config"]["variables"].update(kd="variables.later"), "variables.later"),
            "variable that is not an identifier": (lambda b: b["awards"][3]["value_config"].update(variables={"k d": "kills"}), "must be an identifier"),
            "value_config that reads no stat": (lambda b: b["awards"][3].update(value_config={"value": 5}), "reads no stat"),
            "value_config too long": (lambda b: b["awards"][3]["value_config"].update(value="kills" + " + kills" * 600), "longer than"),
            "award reads a stat of another type": (lambda b: b["awards"][0].update(entity_type="weapon", value_expression="infections"),
                                                   "not numeric stored stats of 'weapon'"),
            "top_n of zero": (lambda b: b["awards"][0].update(top_n=0), "top_n must be an integer between 1 and 255"),
            "top_n too large": (lambda b: b["awards"][0].update(top_n=256), "top_n must be an integer between 1 and 255"),
            "top_n as a string": (lambda b: b["awards"][0].update(top_n="3"), "top_n must be an integer between 1 and 255"),
            "min_value as a string": (lambda b: b["awards"][0].update(min_value="1000"), "min_value must be a number"),
            # server config
            "server config that is a list": (lambda b: b.update(server_config=[1]), "server_config must be an object"),
            "server config value that is a list": (lambda b: b["server_config"].update({"css_zescape.list": [1]}), "server_config[css_zescape.list]"),
        }
        for name, (mutate, expected) in cases.items():
            with self.subTest(name):
                self.assertIn(expected, self.problems(mutate))


class MemoryImportTests(unittest.TestCase):
    def test_counts_idempotency_and_prune(self):
        store = imp.MemoryStore()
        counts = imp.import_pack(store, 1, mini())
        self.assertEqual((counts["entity_types"], counts["infos"], counts["stats"], counts["entities"], counts["events"]),
                         (4, 2, 5, 1, 4))
        self.assertEqual((counts["period_types"], counts["awards"], counts["server_config"]), (2, 4, 2))
        ids = {k: v["id"] for k, v in store.stats.items()}
        imp.import_pack(store, 1, mini())
        self.assertEqual(ids, {k: v["id"] for k, v in store.stats.items()})
        entity = next(row for row in store.entities.values() if row["target_name"] == "ak47")
        # a pack's entity keeps its own `data` (its picture) with `display_name` as the shorthand on top
        self.assertEqual(entity["data"], {"image": "/api/images/weapons/light/svg/ak47.svg",
                                          "display_name": "AK-47"})
        smaller = mini(); smaller["stats"] = [s for s in smaller["stats"] if s["stat_key"] != "deaths"]
        imp.import_pack(store, 1, smaller)
        self.assertEqual(len(store.stats), 5)
        counts = imp.import_pack(store, 1, smaller, prune=True)
        self.assertEqual((len(store.stats), counts["pruned"]["stats"]), (4, 1))


# ------------------------------------------------------------------------------------------- SQLite round trip
def table(name, cols, uniq):
    return f"CREATE TABLE {name} (id INTEGER PRIMARY KEY AUTOINCREMENT, {cols}, UNIQUE({uniq}))"

DDL = []
for suffix, owner in (("_defaults", "game_id"), ("", "server_id")):
    DDL += [
        table(f"pulsestats_entity_types{suffix}", f"{owner} INT, code TEXT, display_name TEXT, data TEXT", f"{owner}, code"),
        table(f"pulsestats_info_definitions{suffix}", f"{owner} INT, entity_type_id INT, info_key TEXT, display_name TEXT, description TEXT, value_type TEXT, default_value TEXT, value_config TEXT, is_hidden INT, web_only INT", "entity_type_id, info_key"),
        table(f"pulsestats_stat_definitions{suffix}", f"{owner} INT, entity_type_id INT, stat_key TEXT, display_name TEXT, description TEXT, value_config TEXT, is_main INT, is_leaderboard INT, is_hidden INT", "entity_type_id, stat_key"),
        table(f"pulsestats_event_types{suffix}", f"{owner} INT, event_name TEXT, event_displayname TEXT, event_entity_type_id INT, event_data TEXT, event_override_name TEXT, description TEXT, dont_save INT DEFAULT 0, ignore_min_players INT DEFAULT 0, is_active INT, listeners TEXT", f"{owner}, event_name"),
        table(f"pulsestats_event_roles{suffix}", "event_type_id INT, role_key TEXT, role_entity_type_id INT", "event_type_id, role_key"),
        table(f"pulsestats_period_types{suffix}", f"{owner} INT, kind TEXT, display_name TEXT, open_event TEXT, close_event TEXT, scope_role TEXT, interval_days INT, level INT, requires_kind TEXT, is_active INT", f"{owner}, kind"),
        table(f"pulsestats_award_definitions{suffix}", f"{owner} INT, period_kind TEXT, award_key TEXT, display_name TEXT, description TEXT, entity_type_id INT, value_expression TEXT, value_config TEXT, image TEXT, sort_order TEXT, min_value REAL, top_n INT, scope_target TEXT, is_active INT", f"{owner}, period_kind, award_key, scope_target"),
        f"CREATE TABLE pulsestats_servers_config{suffix} ({owner} INT, config_key TEXT, config_value TEXT, PRIMARY KEY ({owner}, config_key))",
    ]
    if suffix == "_defaults":
        DDL.append(table("pulsestats_entities_defaults",
                         "game_id INT, entity_type_id INT, target_name TEXT, data TEXT, infos TEXT",
                         "entity_type_id, target_name"))
    else:
        DDL.append(table("pulsestats_entities", "server_id INT, type_id INT, target_name TEXT, data TEXT",
                         "type_id, target_name"))
DDL.append("CREATE TABLE pulsestats_info_values (entity_id INT, info_id INT, info_value TEXT, PRIMARY KEY (entity_id, info_id))")


class SqliteStore:
    """Same interface as MysqlStore, on SQLite (select-then-insert instead of ON DUPLICATE KEY)."""

    def __init__(self, conn):
        self.c = conn

    def _upsert(self, table, key_cols, key_vals, values):
        row = self.c.execute(f"SELECT id FROM {table} WHERE " + " AND ".join(f"{k} = ?" for k in key_cols), key_vals).fetchone()
        if row:
            self.c.execute(f"UPDATE {table} SET " + ", ".join(f"{k} = ?" for k in values) + " WHERE id = ?", [*values.values(), row[0]])
            return row[0]
        cols = {**dict(zip(key_cols, key_vals, strict=True)), **values}
        return self.c.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", list(cols.values())).lastrowid

    def upsert_entity_type(self, game_id, code, display_name, data):
        return self._upsert("pulsestats_entity_types_defaults", ["game_id", "code"], [game_id, code], {"display_name": display_name, "data": json.dumps(data)})

    def upsert_info(self, game_id, type_id, d):
        return self._upsert("pulsestats_info_definitions_defaults", ["entity_type_id", "info_key"], [type_id, d["info_key"]],
                            {"game_id": game_id, "display_name": d["display_name"], "description": d.get("description"), "value_type": d["value_type"],
                             "default_value": json.dumps(d["default_value"]),
                             "value_config": json.dumps(d.get("value_config") or {"type": d["value_type"], "initial": d["default_value"]}),
                             "is_hidden": int(d.get("is_hidden", False)), "web_only": int(d.get("web_only", False))})

    def upsert_stat(self, game_id, type_id, d):
        return self._upsert("pulsestats_stat_definitions_defaults", ["entity_type_id", "stat_key"], [type_id, d["stat_key"]],
                            {"game_id": game_id, "display_name": d["display_name"], "description": d.get("description"), "value_config": json.dumps(d["value_config"]),
                             "is_main": int(d.get("is_main", False)), "is_leaderboard": int(d.get("is_leaderboard", False)), "is_hidden": int(d.get("is_hidden", False))})

    def upsert_entity(self, game_id, type_id, d):
        return self._upsert("pulsestats_entities_defaults", ["entity_type_id", "target_name"], [type_id, d["target_name"]],
                            {"game_id": game_id, "data": json.dumps(imp.entity_data(d)),
                             "infos": json.dumps(d.get("infos", {}))})

    def upsert_event(self, game_id, d, type_id):
        return self._upsert("pulsestats_event_types_defaults", ["game_id", "event_name"], [game_id, d["event_name"]],
                            {"event_displayname": d["event_displayname"], "event_entity_type_id": type_id, "event_data": json.dumps(d.get("event_data") or {}),
                             "event_override_name": d.get("event_override_name"), "description": d.get("description"),
                             "dont_save": int(d.get("dont_save", False)),
                             "ignore_min_players": int(d.get("ignore_min_players", False)),
                             "is_active": int(d.get("is_active", True)),
                             "listeners": json.dumps(d["listeners"]) if d.get("listeners") else None})

    def replace_roles(self, event_id, roles):
        self.c.execute("DELETE FROM pulsestats_event_roles_defaults WHERE event_type_id = ?", (event_id,))
        self.c.executemany("INSERT INTO pulsestats_event_roles_defaults (event_type_id, role_key, role_entity_type_id) VALUES (?, ?, ?)", [(event_id, k, t) for k, t in roles])

    def upsert_period_type(self, game_id, d):
        return self._upsert("pulsestats_period_types_defaults", ["game_id", "kind"], [game_id, d["kind"]],
                            {"display_name": d["display_name"], "open_event": d.get("open_event"), "close_event": d.get("close_event"),
                             "scope_role": d.get("scope_role"), "interval_days": d.get("interval_days"), "level": d.get("level"),
                             "requires_kind": d.get("requires_kind"), "is_active": int(d.get("is_active", True))})

    def upsert_award(self, game_id, type_id, d):
        return self._upsert("pulsestats_award_definitions_defaults", ["game_id", "period_kind", "award_key", "scope_target"],
                            [game_id, d["period_kind"], d["award_key"], d.get("scope_target", "")],
                            {"display_name": d["display_name"], "description": d.get("description"), "entity_type_id": type_id, "value_expression": d["value_expression"],
                             "value_config": json.dumps(d["value_config"]), "image": d.get("image") or None,
                             "sort_order": d.get("sort_order", "desc"), "min_value": d.get("min_value", 1), "top_n": d.get("top_n", 1), "is_active": int(d.get("is_active", True))})

    def upsert_server_config(self, game_id, key, value, description=None, formula=None):
        self.c.execute("INSERT OR REPLACE INTO pulsestats_servers_config_defaults (game_id, config_key, config_value) VALUES (?, ?, ?)", (game_id, key, json.dumps(value)))

    def prune(self, game_id, kind, keep_ids):
        table = {"infos": "pulsestats_info_definitions_defaults", "stats": "pulsestats_stat_definitions_defaults",
                 "entities": "pulsestats_entities_defaults", "events": "pulsestats_event_types_defaults"}[kind]
        ids = [r[0] for r in self.c.execute(f"SELECT id FROM {table} WHERE game_id = ?", (game_id,))]
        drop = [i for i in ids if i not in set(keep_ids)]
        for i in drop:
            self.c.execute(f"DELETE FROM {table} WHERE id = ?", (i,))
        return len(drop)


class CloneTests(unittest.TestCase):
    CLONE = [s for s in split_sql_statements((ROOT / "tools" / "clone_defaults.sql").read_text(encoding="utf-8")) if not s.startswith("SET @")]

    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        for statement in DDL:
            self.c.execute(statement)
        self.c.create_function("JSON_SET_JSON", 3, self.json_set_json)
        imp.import_pack(SqliteStore(self.c), 1, mini())

    @staticmethod
    def json_set_json(data, path, value):
        """MySQL's JSON_SET of a JSON value: SQLite's own would store the list JSON_EXTRACT gives as a text."""
        value = json.loads(value) if value[:1] in "[{" else value        # a text comes without its quotes
        return json.dumps({**json.loads(data), path.removeprefix("$."): value})

    def clone(self, server_id, game_id=1):
        for statement in self.CLONE:
            sql = statement.replace("INSERT IGNORE", "INSERT OR IGNORE").replace("@srv", ":srv").replace("@game", ":game")
            sql = sql.replace("CONCAT('$.', di.info_key)", "'$.' || di.info_key").replace("JSON_SET(", "JSON_SET_JSON(")
            self.c.execute(sql, {"srv": server_id, "game": game_id})

    def count(self, table, server_id):
        return self.c.execute(f"SELECT COUNT(*) FROM {table} WHERE server_id = ?", (server_id,)).fetchone()[0]

    def test_clone_copies_everything_with_remapped_ids(self):
        self.clone(10)
        self.assertEqual([self.count(t, 10) for t in ("pulsestats_entity_types", "pulsestats_info_definitions", "pulsestats_stat_definitions", "pulsestats_event_types")], [4, 2, 5, 4])
        self.assertEqual(self.count("pulsestats_entities", 10), 1)
        self.assertEqual([self.count(t, 10) for t in ("pulsestats_period_types", "pulsestats_award_definitions")], [2, 4])
        bad = self.c.execute("""SELECT COUNT(*) FROM pulsestats_stat_definitions s JOIN pulsestats_entity_types t ON t.id = s.entity_type_id
                                WHERE s.server_id = 10 AND t.server_id != 10""").fetchone()[0]
        self.assertEqual(bad, 0)
        roles = dict(self.c.execute("""SELECT r.role_key, t.code FROM pulsestats_event_roles r
            JOIN pulsestats_event_types e ON e.id = r.event_type_id AND e.server_id = 10 AND e.event_name = 'player_death'
            JOIN pulsestats_entity_types t ON t.id = r.role_entity_type_id AND t.server_id = 10""").fetchall())
        self.assertEqual(roles, {"attacker": "player", "victim": "player", "weapon": "weapon"})
        entity = self.c.execute("""SELECT e.target_name, json_extract(e.data, '$.display_name'), i.info_value
            FROM pulsestats_entities e JOIN pulsestats_info_values i ON i.entity_id = e.id
            JOIN pulsestats_info_definitions d ON d.id = i.info_id
            WHERE e.server_id = 10 AND d.info_key = 'slot'""").fetchone()
        self.assertEqual(entity, ("ak47", "AK-47", "primary"))
        # awards point at THIS server's entity type, with the scoped (per-map) variant kept
        awards = self.c.execute("""SELECT a.award_key, a.scope_target, t.code, t.server_id FROM pulsestats_award_definitions a
                                   JOIN pulsestats_entity_types t ON t.id = a.entity_type_id WHERE a.server_id = 10 ORDER BY a.award_key, a.scope_target""").fetchall()
        self.assertEqual(awards, [("best_infector", "", "player", 10), ("best_infector", "ze_mako_reactor", "player", 10), ("best_killer", "", "player", 10),
                                  ("clean_killer", "", "player", 10)])
        configs = {key: (expression, json.loads(config)) for key, expression, config in self.c.execute(
            "SELECT award_key, value_expression, value_config FROM pulsestats_award_definitions WHERE server_id = 10 AND scope_target = ''")}
        self.assertEqual(configs["best_killer"], ("kills", {"value": "kills"}))                  # the plain form gets its value_config
        self.assertEqual(configs["clean_killer"], (None, MINI["awards"][3]["value_config"]))      # no plain expression to show
        # the daemon reads the game's config defaults itself: a row here would be an override hiding a later pack's value
        self.assertEqual(self.count("pulsestats_servers_config", 10), 0)
        web = {r[0] for r in self.c.execute("SELECT info_key FROM pulsestats_info_definitions WHERE server_id = 10 AND web_only = 1")}
        self.assertEqual(web, {"image"})

    def test_running_it_again_only_adds_what_is_missing_and_keeps_server_edits(self):
        self.clone(10)
        self.c.execute("INSERT INTO pulsestats_servers_config VALUES (10, 'css_zescape.human_damage_required', '500')")
        self.c.execute("DELETE FROM pulsestats_award_definitions WHERE server_id = 10 AND award_key = 'best_killer'")
        self.clone(10)
        self.assertEqual(self.count("pulsestats_award_definitions", 10), 4)                       # restored, nothing duplicated
        value = self.c.execute("SELECT config_value FROM pulsestats_servers_config WHERE server_id = 10 AND config_key = 'css_zescape.human_damage_required'").fetchone()[0]
        self.assertEqual(value, "500")                                                              # the server's own edit survived

    def test_the_listeners_of_a_built_in_event_reach_the_server(self):
        listeners = [{"notification": {"player": "Hello"}}]
        pack = mini()
        pack["events"].append({"event_name": "player_connect", "listeners": listeners})
        imp.import_pack(SqliteStore(self.c), 1, pack)

        def event(server_id):
            name, data, listeners = self.c.execute(
                "SELECT event_displayname, event_data, listeners FROM pulsestats_event_types "
                "WHERE server_id = ? AND event_name = 'player_connect'", (server_id,)).fetchone()
            roles = self.c.execute(
                "SELECT r.role_key, t.code FROM pulsestats_event_roles r JOIN pulsestats_event_types e ON e.id = r.event_type_id "
                "JOIN pulsestats_entity_types t ON t.id = r.role_entity_type_id "
                "WHERE e.server_id = ? AND e.event_name = 'player_connect'", (server_id,)).fetchall()
            return name, sorted(json.loads(data)), json.loads(listeners), roles

        self.clone(10)                                  # before the daemon ever started it: the whole row, as the daemon's
        expected = ("Player connected", ["is_bot", "name", "rank"], listeners, [("player", "player")])
        self.assertEqual(event(10), expected)
        # after it: the daemon has made its own row, without listeners
        self.clone(20)
        self.c.execute("UPDATE pulsestats_event_types SET listeners = NULL WHERE server_id = 20 AND event_name = 'player_connect'")
        self.clone(20)
        self.assertEqual(event(20), expected)

    def levels(self, server_id):
        return dict(self.c.execute("SELECT kind, level FROM pulsestats_period_types WHERE server_id = ?", (server_id,)).fetchall())

    def test_levels_are_cloned_and_a_missing_level_is_filled_in(self):
        self.clone(10)
        self.assertEqual(self.levels(10), {"map": 10, "week": 40})
        # a server cloned before levels existed (NULL), and a server that set its own level
        self.c.execute("UPDATE pulsestats_period_types SET level = NULL WHERE server_id = 10 AND kind = 'map'")
        self.c.execute("UPDATE pulsestats_period_types SET level = 45 WHERE server_id = 10 AND kind = 'week'")
        self.clone(10)
        self.assertEqual(self.levels(10), {"map": 10, "week": 45})

    def requirements(self, server_id):
        return dict(self.c.execute("SELECT kind, requires_kind FROM pulsestats_period_types WHERE server_id = ?",
                                   (server_id,)).fetchall())

    def test_a_stacked_period_type_is_cloned_and_filled_in(self):
        """requires_kind (#255) travels with the type, and a clone from before it existed gets the pack's."""
        self.c.execute("UPDATE pulsestats_period_types_defaults SET requires_kind = 'week' "
                       "WHERE game_id = 1 AND kind = 'map'")
        self.clone(10)
        self.assertEqual(self.requirements(10), {"map": "week", "week": None})
        self.c.execute("UPDATE pulsestats_period_types SET requires_kind = NULL WHERE server_id = 10 AND kind = 'map'")
        self.clone(10)
        self.assertEqual(self.requirements(10)["map"], "week")

    def test_a_pack_without_levels_still_clones(self):
        pack = mini()
        for ptype in pack["period_types"]:
            del ptype["level"]
        imp.import_pack(SqliteStore(self.c), 2, pack)
        self.clone(20, game_id=2)
        self.assertEqual(self.levels(20), {"map": None, "week": None})

    def test_servers_and_games_are_independent(self):
        ze = mini()
        ze["stats"] = [s for s in ze["stats"] if not (s["entity_type"] == "player" and s["stat_key"] in ("kills", "kdr"))]
        ze["awards"] = [a for a in ze["awards"] if a["award_key"] not in ("best_killer", "clean_killer")]
        self.assertEqual(imp.validate_pack(ze), [])
        imp.import_pack(SqliteStore(self.c), 2, ze)
        self.clone(10, game_id=1)
        self.clone(20, game_id=2)
        has_kills = lambda srv: self.c.execute("""SELECT COUNT(*) FROM pulsestats_stat_definitions s JOIN pulsestats_entity_types t ON t.id = s.entity_type_id
                                                  WHERE s.server_id = ? AND t.code = 'player' AND s.stat_key = 'kills'""", (srv,)).fetchone()[0]
        self.assertEqual((has_kills(10), has_kills(20)), (1, 0))
        self.assertEqual((self.count("pulsestats_award_definitions", 10), self.count("pulsestats_award_definitions", 20)), (4, 2))

    def type_data(self, server_id, code):
        return json.loads(self.c.execute("SELECT data FROM pulsestats_entity_types WHERE server_id = ? AND code = ?",
                                         (server_id, code)).fetchone()[0])

    def test_the_packs_choices_of_a_type_stay_the_packs(self):
        """What "Load a pack" stores: the pack's tiles under pack_overview_tiles, overview_tiles is an admin's choice."""
        chosen = {"favourites": {"map": {"breakdown": "map"}}, "dashboard": ["kills"]}
        defaults = {"overview_tiles": ["kills", "@rank"], "ranking_columns": ["@rank", "kills"], "main_stat": "kills"}
        pack = mini()
        pack["entity_types"].append({"code": "player", "display_name": "Players",
                                     "data": {"auto_create": True, **defaults, **chosen}})
        imp.import_pack(SqliteStore(self.c), 1, pack)
        stored = {"auto_create": True, **{f"pack_{key}": value for key, value in defaults.items()}, **chosen}
        self.clone(10)
        self.assertEqual(self.type_data(10, "player"), stored)
        # the daemon made `player` before the clone, and an admin has chosen the columns and the tiles of another server
        mine = {"auto_create": True, "ranking_columns": ["@name"], "overview_tiles": ["@rank"], "main_stat": "deaths"}
        for server_id, data in ((20, {"auto_create": True}), (30, mine)):
            self.c.execute("INSERT INTO pulsestats_entity_types (server_id, code, display_name, data) VALUES (?, 'player', 'Players', ?)",
                           (server_id, json.dumps(data)))
            self.clone(server_id)
            self.assertEqual(self.type_data(server_id, "player"), {**stored, **data})
        # cloned before the two were kept apart: still the pack's values, for the next load of the pack to move
        self.c.execute("INSERT INTO pulsestats_entity_types (server_id, code, display_name, data) VALUES (40, 'player', 'Players', ?)",
                       (json.dumps({"auto_create": True, **defaults}),))
        self.clone(40)
        self.assertEqual(self.type_data(40, "player"), {"auto_create": True, **defaults, **chosen})


if __name__ == "__main__":
    unittest.main()
