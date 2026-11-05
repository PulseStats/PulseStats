"""Small unit tests: utils, definitions, server config, sql splitter."""
import unittest

from pulsestats.Constants import Operation, ValueType
from pulsestats.entity.EntityType import EntityType
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.server.ServerConfig import ServerConfig
from pulsestats.utils.common import (
    deep_merge, flatten_dict, hash_token, is_ip_in_cidr, is_ip_whitelisted, tokens_equal, unflatten_dict, validate_data,
)
from pulsestats.utils.sql import split_sql_statements


class WhitelistTests(unittest.TestCase):
    def test_single_ip_entry_does_not_allow_everybody(self):
        # original bug: an entry without "/" returned True for every address
        self.assertFalse(is_ip_in_cidr("8.8.8.8", "1.2.3.4"))
        self.assertTrue(is_ip_in_cidr("1.2.3.4", "1.2.3.4"))

    def test_cidr_and_ipv6(self):
        self.assertTrue(is_ip_in_cidr("10.1.2.3", "10.0.0.0/8"))
        self.assertFalse(is_ip_in_cidr("11.1.2.3", "10.0.0.0/8"))
        self.assertTrue(is_ip_in_cidr("::ffff:10.1.2.3", "10.0.0.0/8"))
        self.assertTrue(is_ip_in_cidr("2001:db8::1", "2001:db8::/32"))
        self.assertFalse(is_ip_in_cidr("not-an-ip", "10.0.0.0/8"))
        self.assertFalse(is_ip_in_cidr("1.2.3.4", "garbage"))

    def test_loopback_always_allowed_others_need_an_entry(self):
        self.assertTrue(is_ip_whitelisted("127.0.0.1", []))
        self.assertTrue(is_ip_whitelisted("::1", []))
        self.assertFalse(is_ip_whitelisted("8.8.8.8", []))
        self.assertTrue(is_ip_whitelisted("8.8.8.8", ["8.8.8.0/24"]))


class ValidateDataTests(unittest.TestCase):
    FIELDS = {
        "name": {"essential": True, "validator": lambda x: isinstance(x, str), "error_msg": "bad name"},
        "flag": {"essential": False, "validator": lambda x: isinstance(x, bool), "error_msg": "bad flag"},
        "boom": {"essential": False, "validator": lambda x: int(x) > 0, "error_msg": "bad boom"},
    }

    def test_optional_missing_key_is_fine(self):
        validate_data(self.FIELDS, {"name": "x"})   # original bug: validator(None) failed for `flag`

    def test_missing_essential_and_invalid_values(self):
        with self.assertRaises(ValueError):
            validate_data(self.FIELDS, {})
        with self.assertRaisesRegex(ValueError, "bad flag"):
            validate_data(self.FIELDS, {"name": "x", "flag": 1})

    def test_raising_validator_counts_as_invalid(self):
        with self.assertRaisesRegex(ValueError, "bad boom"):
            validate_data(self.FIELDS, {"name": "x", "boom": "abc"})


class MiscUtilTests(unittest.TestCase):
    def test_token_hash(self):
        self.assertEqual(len(hash_token("abc")), 64)
        self.assertTrue(tokens_equal("a", "a"))
        self.assertFalse(tokens_equal("a", "b"))

    def test_dict_helpers(self):
        nested = {"a": {"b": 1, "c": {"d": 2}}, "e": 3}
        self.assertEqual(flatten_dict(nested), {"a.b": 1, "a.c.d": 2, "e": 3})
        self.assertEqual(unflatten_dict(flatten_dict(nested)), nested)
        self.assertEqual(deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"c": 3}}), {"a": {"b": 1, "c": 3}})

    def test_sql_splitter_respects_strings_and_comments(self):
        script = "-- a; comment\nCREATE TABLE t (a VARCHAR(5) DEFAULT 'x;y'); /* ; */ INSERT INTO t VALUES (\"a;b\");\n;"
        self.assertEqual(
            split_sql_statements(script),
            ["CREATE TABLE t (a VARCHAR(5) DEFAULT 'x;y')", 'INSERT INTO t VALUES ("a;b")'],
        )

    def test_the_real_schema_splits_cleanly(self):
        from pathlib import Path
        schema = (Path(__file__).resolve().parent.parent / "schema.sql").read_text(encoding="utf-8")
        statements = split_sql_statements(schema)
        self.assertGreater(len(statements), 10)
        self.assertTrue(all(s.startswith("CREATE TABLE IF NOT EXISTS") for s in statements))


class ValueTypeTests(unittest.TestCase):
    def test_check_and_coerce(self):
        self.assertTrue(ValueType.INT.check(3))
        self.assertFalse(ValueType.INT.check(True))      # bool is not an int stat value
        self.assertFalse(ValueType.INT.check(3.5))
        self.assertEqual(ValueType.INT.coerce(3.9), 3)
        self.assertEqual(ValueType.FLOAT.coerce(2), 2.0)
        self.assertEqual(ValueType.STRING.coerce(5), "5")
        with self.assertRaises(ValueError):
            ValueType.INT.coerce("5")
        with self.assertRaises(ValueError):
            ValueType.INT.coerce(None)

    def test_columns(self):
        self.assertEqual(ValueType.BOOL.column, "value_int")
        self.assertEqual(ValueType.FLOAT.column, "value_real")


class DefinitionTests(unittest.TestCase):
    def stat(self, **config):
        return EntityStatDefinition(1, "k", "K", None, {"type": "int", "initial": 0, **config})

    def test_handle_operation(self):
        s = self.stat()
        self.assertEqual(s.handle_operation(Operation.INCREMENT, None, 1), 1)      # None current -> initial
        self.assertEqual(s.handle_operation("increment", 5, 2.9), 7)              # coerced to int
        self.assertEqual(s.handle_operation(Operation.DECREMENT, 5, 2), 3)
        self.assertEqual(s.handle_operation(Operation.ABSOLUTE, 5, 0), 0)

    def test_string_stat_and_bool_stat(self):
        text = EntityStatDefinition(1, "s", "S", None, {"type": "string", "initial": ""})
        self.assertEqual(text.handle_operation(Operation.INCREMENT, "a", "b"), "ab")
        with self.assertRaises(ValueError):
            text.handle_operation(Operation.DECREMENT, "a", "b")
        flag = EntityStatDefinition(1, "f", "F", None, {"type": "bool", "initial": False})
        self.assertIs(flag.handle_operation(Operation.INCREMENT, False, 1), True)

    def test_limits(self):
        s = self.stat(min=0, max="config.cap")
        self.assertEqual(s.apply_limits(50, {"config": {"cap": 25}}), 25)
        self.assertEqual(s.apply_limits(-4, {"config": {"cap": 25}}), 0)

    def test_invalid_definitions_raise(self):
        for config in ({"type": "nope", "initial": 0}, {"type": "int", "initial": "x"},
                       {"type": "int", "initial": 0, "events": {"e": {"increment": "1 +"}}},
                       {"type": "string", "initial": "", "max": 5},
                       {"type": "int", "initial": 0, "formula": "1", "events": {"e": {"increment": 1}}}):
            with self.assertRaises(ValueError, msg=str(config)):
                EntityStatDefinition(1, "k", "K", None, config)

    def test_update_is_validated_and_atomic(self):
        # original bug: set_attr() always returned False so updating ALWAYS failed
        s = self.stat()
        s.update(display_name="Kills")
        self.assertEqual(s.display_name, "Kills")
        with self.assertRaises(ValueError):
            s.update(value_config={"type": "int", "initial": 0, "events": {"e": {"increment": "1 +"}}})
        self.assertEqual(s.value_config["type"], "int")      # unchanged after the failed update
        with self.assertRaises(ValueError):
            s.update(id=99)                                   # only whitelisted fields

    def test_info_definition(self):
        i = EntityInfoDefinition(1, "slot", "Slot", None, "string", "unknown")
        self.assertEqual(i.default_value, "unknown")
        with self.assertRaises(ValueError):
            EntityInfoDefinition(1, "n", "N", None, "int", "abc")
        i.update(default_value="primary")
        self.assertEqual(i.default_value, "primary")

    def test_entity_info_type_keeps_target_type_tag(self):
        info = EntityInfoDefinition(1, "owner", "Owner", None, "entity_player", "76561198000000001")
        self.assertEqual(info.value_type, ValueType.ENTITY)
        self.assertEqual(info.value_entity_type_code, "player")
        self.assertEqual(info.persisted_fields()["value_type"], "entity_player")
        self.assertTrue(info.check_value("76561198000000001"))
        self.assertFalse(info.check_value(76561198000000001))
        with self.assertRaises(ValueError):
            EntityInfoDefinition(1, "owner", "Owner", None, "entity_", "")
        with self.assertRaises(ValueError):
            EntityInfoDefinition(1, "owner", "Owner", None, "entity_player", 123)

        info.update(value_type="entity_weapon")
        self.assertEqual(info.value_type_str, "entity_weapon")
        self.assertEqual(info.value_entity_type_code, "weapon")
        self.assertIsNone(info.value_entity_type)

    def test_entity_type_creates_and_modifies_stats(self):
        # original bug: add_or_modify_* could never create anything
        t = EntityType(1, "player", "Players")
        t.add_or_modify_entity_stat(id=1, stat_key="kills", display_name="Kills", description=None,
                                    value_config={"type": "int", "initial": 0})
        t.add_or_modify_entity_stat(id=1, stat_key="kills", display_name="Kills!", description=None,
                                    value_config={"type": "int", "initial": 0})
        self.assertEqual(t.stats["kills"].display_name, "Kills!")
        e = t.create_entity(5, "abc")
        self.assertIs(t.get_entity_by_id(5), e)
        self.assertIs(t.create_entity(5, "abc"), e)           # idempotent
        e.set_stat_value("kills", 3)
        self.assertEqual(e.get_stat_value("kills"), 3)
        self.assertEqual(e.get_stat_value("unknown"), None)


class ServerConfigTests(unittest.TestCase):
    def test_layers(self):
        c = ServerConfig({"MinPlayers": 0, "css_zescape": {"human_damage_points": 1}})
        c.add_definition("css_zescape.human_damage_points", 99)    # the ServerConfig_Default settings beat the plugin default
        c.add_definition("plugin_only.key", 7)
        self.assertEqual(c.get("css_zescape.human_damage_points"), 1)
        self.assertEqual(c.get("plugin_only.key"), 7)
        c.set_overrides({"css_zescape.human_damage_points": 5})    # DB override beats everything
        self.assertEqual(c.get("css_zescape.human_damage_points"), 5)
        self.assertEqual(c.to_context()["css_zescape"]["human_damage_points"], 5)
        self.assertEqual(c.get("missing", "dflt"), "dflt")

    def test_invalid_keys_rejected(self):
        c = ServerConfig()
        for key in ("", "a..b", "_x", "a b"):
            with self.assertRaises(ValueError):
                c.add_definition(key, 1)


if __name__ == "__main__":
    unittest.main()
