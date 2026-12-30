"""Small unit tests: utils, definitions, server config, sql splitter."""
import time
import unittest
from datetime import datetime

from pulsestats.Constants import (
    Operation,
    ValueType,
    display_value,
    format_duration,
    parse_duration_value,
    parse_time_value,
)
from pulsestats.entity.EntityType import EntityType
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.server.ServerConfig import ServerConfig
from pulsestats.utils.common import (
    check_patch_keys, deep_merge, flatten_dict, from_unix, hash_token, is_identifier, is_ip_in_cidr, is_ip_whitelisted,
    json_loads_maybe, merge_patch, steam_account_id, steam_ids, unflatten_dict, utcnow,
    valid_target_name, validate_data,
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

    def test_sql_splitter_quotes_escapes_and_comment_styles(self):
        script = (
            "INSERT INTO t VALUES ('a;b', `c;d`);\n"
            "# a hash comment; with a semicolon\n"
            "INSERT INTO t VALUES ('it''s;', 'back\\'slash;', \"dq\\\";\");\n"
            "/* a block\n comment; */ ;;\n"
            "UPDATE t SET a = 1"                        # the last statement needs no semicolon
        )
        self.assertEqual(split_sql_statements(script), [
            "INSERT INTO t VALUES ('a;b', `c;d`)",
            "INSERT INTO t VALUES ('it''s;', 'back\\'slash;', \"dq\\\";\")",
            "UPDATE t SET a = 1",
        ])
        self.assertEqual(split_sql_statements(""), [])
        self.assertEqual(split_sql_statements("-- only a comment"), [])


class IdentifierAndTargetNameTests(unittest.TestCase):
    def test_identifiers(self):
        for good in ("kills", "a", "K2", "a_b", "a" * 64):
            self.assertTrue(is_identifier(good), good)
        for bad in ("", "_x", "2a", "a-b", "a b", "a.b", "é", "a" * 65, None, 5, ["a"], "\nkills", "kills\r"):
            self.assertFalse(is_identifier(bad), repr(bad))

    def test_a_final_newline_is_not_part_of_an_identifier(self):
        # `$` matches before a final "\n": "kills\n" used to pass, as a stat key, an event name, an entity type...
        from pulsestats.core.DatabaseHandler import DatabaseError, _check_identifier
        from pulsestats.event.Event import Event
        self.assertFalse(is_identifier("kills\n"))
        self.assertFalse(Event.FIELDS["event_name"]["validator"]("player_death\n"))
        self.assertEqual(_check_identifier("pulsestats_servers"), "pulsestats_servers")
        for bad in ("pulsestats_servers\n", "a b", "a;b", ""):
            with self.assertRaises(DatabaseError, msg=repr(bad)):
                _check_identifier(bad)

    def test_target_names(self):
        self.assertEqual(valid_target_name(" 76561198000000000 "), "76561198000000000")
        self.assertEqual(valid_target_name(76561198000000000), "76561198000000000")     # a SteamID64 sent as a number
        self.assertEqual(valid_target_name("BOT_12"), "BOT_12")
        self.assertEqual(valid_target_name("x" * 128), "x" * 128)
        for bad in (None, True, False, 1.5, ["a"], "", "   ", "x" * 129, "a\tb", "a\x00b", "line\nbreak"):
            self.assertIsNone(valid_target_name(bad), repr(bad))


class JsonAndTimeTests(unittest.TestCase):
    def test_json_columns(self):
        self.assertIsNone(json_loads_maybe(None))
        self.assertEqual(json_loads_maybe(None, {}), {})
        self.assertEqual(json_loads_maybe({"a": 1}), {"a": 1})           # already decoded by the driver
        self.assertEqual(json_loads_maybe([1]), [1])
        self.assertEqual(json_loads_maybe(5), 5)
        self.assertIs(json_loads_maybe(False), False)
        self.assertEqual(json_loads_maybe('{"a": [1, 2]}'), {"a": [1, 2]})
        self.assertEqual(json_loads_maybe(b'"text"'), "text")
        self.assertIs(json_loads_maybe(bytearray(b"true")), True)
        self.assertEqual(json_loads_maybe("not json", "D"), "D")
        self.assertEqual(json_loads_maybe("", "D"), "D")

    def test_invalid_utf8_is_invalid_json_not_an_exception(self):
        # used to raise UnicodeDecodeError: the decode was outside the try
        self.assertEqual(json_loads_maybe(b"\xff\xfe", "D"), "D")
        self.assertEqual(json_loads_maybe(bytearray(b'"\xc3"'), "D"), "D")

    def test_from_unix(self):
        self.assertEqual(from_unix(0), datetime(1970, 1, 1))
        self.assertEqual(from_unix(1.5), datetime(1970, 1, 1, 0, 0, 1, 500000))
        self.assertEqual(from_unix("86400"), datetime(1970, 1, 2))      # a number sent as a string
        self.assertIsNone(from_unix(0).tzinfo)                           # naive UTC, like the database
        # no time, or one that is not a date: now
        for bad in (None, "soon", float("nan"), float("inf"), 1e20):
            before = utcnow()
            got = from_unix(bad)
            self.assertTrue(before <= got <= utcnow(), repr(bad))


class DictHelperTests(unittest.TestCase):
    def test_merge_patch_follows_rfc_7386(self):
        # the examples of RFC 7386, appendix A
        cases = [
            ({"a": "b"}, {"a": "c"}, {"a": "c"}),
            ({"a": "b"}, {"b": "c"}, {"a": "b", "b": "c"}),
            ({"a": "b"}, {"a": None}, {}),
            ({"a": "b", "b": "c"}, {"a": None}, {"b": "c"}),
            ({"a": ["b"]}, {"a": "c"}, {"a": "c"}),
            ({"a": "c"}, {"a": ["b"]}, {"a": ["b"]}),
            ({"a": {"b": "c"}}, {"a": {"b": "d", "c": None}}, {"a": {"b": "d"}}),
            ({"a": [{"b": "c"}]}, {"a": [1]}, {"a": [1]}),
            (["a", "b"], ["c", "d"], ["c", "d"]),
            ({"a": "b"}, ["c"], ["c"]),
            ({"a": "foo"}, None, None),
            ({"a": "foo"}, "bar", "bar"),
            ({"e": None}, {"a": 1}, {"e": None, "a": 1}),
            ([1, 2], {"a": "b", "c": None}, {"a": "b"}),
            ({}, {"a": {"bb": {"ccc": None}}}, {"a": {"bb": {}}}),
        ]
        for target, patch, expected in cases:
            with self.subTest(target=target, patch=patch):
                self.assertEqual(merge_patch(target, patch), expected)

    def test_merge_patch_changes_neither_argument(self):
        target, patch = {"a": {"b": [1]}}, {"a": {"c": [2]}}
        result = merge_patch(target, patch)
        result["a"]["b"].append(9)
        result["a"]["c"].append(9)
        self.assertEqual((target, patch), ({"a": {"b": [1]}}, {"a": {"c": [2]}}))

    def test_check_patch_keys(self):
        check_patch_keys({"display_name": "x"}, ("display_name", "description"), "stat")
        with self.assertRaisesRegex(ValueError, r"^cannot edit a, stat_key of a stat \(editable: description, display_name\)$"):
            check_patch_keys({"stat_key": 1, "a": 2, "display_name": 3}, ("display_name", "description"), "stat")

    def test_deep_merge(self):
        base, override = {"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3}, "c": 4}
        self.assertEqual(deep_merge(base, override), {"a": {"x": 1, "y": 3}, "b": 1, "c": 4})
        self.assertEqual(base, {"a": {"x": 1, "y": 2}, "b": 1})                 # unchanged
        self.assertEqual(deep_merge({"a": {"x": 1}}, {"a": 5}), {"a": 5})       # a value replaces a section
        self.assertEqual(deep_merge({"a": 5}, {"a": {"x": 1}}), {"a": {"x": 1}})

    def test_flatten_with_a_prefix_and_unflatten_over_a_value(self):
        self.assertEqual(flatten_dict({"a": {"b": {"c": 1}}, "d": 2}, "p"), {"p.a.b.c": 1, "p.d": 2})
        self.assertEqual(unflatten_dict({"a": 1, "a.b": 2}), {"a": {"b": 2}})    # a section replaces a value

    def test_validate_data_without_a_validator_only_needs_the_key(self):
        fields = {"name": {"essential": True}}
        validate_data(fields, {"name": object()})
        with self.assertRaisesRegex(ValueError, "missing essential key: 'name'"):
            validate_data(fields, {})

    def test_a_malformed_address_is_not_whitelisted(self):
        self.assertFalse(is_ip_whitelisted("not-an-ip", ["0.0.0.0/0"]))
        self.assertTrue(is_ip_whitelisted("::ffff:127.0.0.1", []))             # IPv4 loopback on a dual-stack socket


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
        # both are whole seconds, so both sort as numbers in the leaderboards
        self.assertEqual(ValueType.DURATION.column, "value_int")
        self.assertEqual(ValueType.TIME.column, "value_int")

    def test_numeric_and_cumulative(self):
        for value_type in (ValueType.INT, ValueType.FLOAT, ValueType.DURATION, ValueType.TIME):
            self.assertTrue(value_type.is_numeric, value_type)
        for value_type in (ValueType.STRING, ValueType.BOOL, ValueType.ENTITY):
            self.assertFalse(value_type.is_numeric, value_type)
        # a duration adds up over a window; a point in time is a clock nobody "gained"
        self.assertTrue(ValueType.DURATION.is_cumulative)
        self.assertFalse(ValueType.TIME.is_cumulative)


class DurationAndTimeTests(unittest.TestCase):
    NOW = 1_000_000

    def test_a_duration_is_whole_seconds_however_it_is_written(self):
        self.assertEqual(parse_duration_value(3600), 3600)
        self.assertEqual(parse_duration_value("3600"), 3600)
        self.assertEqual(parse_duration_value("1 hour"), 3600)
        self.assertEqual(parse_duration_value("90 minutes"), 5400)
        self.assertEqual(parse_duration_value("1.5 hours"), 5400)
        self.assertEqual(parse_duration_value("2d"), 172800)
        self.assertEqual(parse_duration_value(90.9), 90)

    def test_a_duration_never_runs_backwards(self):
        # a stat that decrements more than it holds has no time left on it, it does not owe time
        self.assertEqual(parse_duration_value(-5), 0)
        self.assertEqual(ValueType.DURATION.coerce(-5), 0)

    def test_a_duration_is_not_a_point_in_time(self):
        for bad in ("2 hours ago", "in 2 days", "now", "never", None, True, "soon", ""):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                parse_duration_value(bad)

    def test_a_point_in_time_from_every_way_one_is_written(self):
        self.assertEqual(parse_time_value(1_764_547_200, self.NOW), 1_764_547_200)
        self.assertEqual(parse_time_value("1764547200", self.NOW), 1_764_547_200)
        self.assertEqual(parse_time_value("now", self.NOW), self.NOW)
        self.assertEqual(parse_time_value("2 hours ago", self.NOW), self.NOW - 7200)
        self.assertEqual(parse_time_value("30 minutes ago", self.NOW), self.NOW - 1800)
        self.assertEqual(parse_time_value("in 2 days", self.NOW), self.NOW + 172800)
        self.assertEqual(parse_time_value("2 days", self.NOW), self.NOW + 172800)

    def test_a_negative_number_is_that_long_ago(self):
        """What a rule can say, since an expression yields a number rather than a sentence."""
        self.assertEqual(parse_time_value(-7200, self.NOW), self.NOW - 7200)
        self.assertEqual(ValueType.TIME.coerce(0), 0)

    def test_never_is_zero_rather_than_1970(self):
        for nothing in (None, "never", "none", "", "  "):
            with self.subTest(value=nothing):
                self.assertEqual(parse_time_value(nothing, self.NOW), 0)

    def test_a_point_in_time_refuses_what_is_not_one(self):
        for bad in (True, "in 2 hours ago", "soon", "2 parsecs", [1]):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                parse_time_value(bad, self.NOW)

    def test_format_duration_reads_as_time_not_as_a_count(self):
        self.assertEqual(format_duration(45), "45s")
        self.assertEqual(format_duration(130), "2m 10s")
        self.assertEqual(format_duration(9742), "2h 42m")
        self.assertEqual(format_duration(300000), "3d 11h")
        self.assertEqual(format_duration(-5), "0s")
        self.assertEqual(format_duration(None), "0s")


    def test_display_value_prints_durations_and_points_in_time_only(self):
        self.assertEqual(display_value(ValueType.DURATION, 130), "2m 10s")
        self.assertEqual(display_value("duration", 7), "7s")
        self.assertEqual(display_value(ValueType.TIME, 0), "never")
        self.assertEqual(display_value(ValueType.TIME, 1000, now=1130), "2m 10s ago")
        self.assertEqual(display_value(ValueType.TIME, 1130, now=1000), "in 2m 10s")
        self.assertIsNone(display_value(ValueType.INT, 7))
        self.assertIsNone(display_value(ValueType.TIME, "soon"))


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

    def test_a_duration_stat_adds_up_and_stops_at_zero(self):
        played = EntityStatDefinition(1, "playtime", "Play time", None, {"type": "duration", "initial": 0})
        self.assertEqual(played.handle_operation(Operation.INCREMENT, 3540, 60), 3600)
        self.assertEqual(played.handle_operation(Operation.INCREMENT, 0, "90 minutes"), 5400)
        self.assertEqual(played.handle_operation(Operation.DECREMENT, 30, 60), 0)   # never negative
        self.assertEqual(played.apply_limits(5, {}), 5)                             # numeric, so min/max work
        capped = EntityStatDefinition(1, "p", "P", None, {"type": "duration", "initial": 0, "max": 60})
        self.assertEqual(capped.apply_limits(90, {}), 60)

    def test_a_time_stat_is_set_absolutely_and_accepts_what_a_human_writes(self):
        last = EntityStatDefinition(1, "last_played", "Last played", None,
                                    {"type": "time", "initial": "never", "events": {"map_end": {"absolute": "now"}}})
        self.assertEqual(last.initial_value, 0)                                     # "never" is 0, not 1970
        self.assertEqual(last.handle_operation(Operation.ABSOLUTE, 0, 1_764_547_200), 1_764_547_200)
        # a rule yields a number, so a negative one is "that long ago"
        shifted = last.handle_operation(Operation.ABSOLUTE, 0, -3600)
        self.assertGreater(shifted, 0)
        self.assertAlmostEqual(shifted, int(time.time()) - 3600, delta=5)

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


class LogTypeTests(unittest.TestCase):
    """
    Which types the website browses as a **log** (newest first, the content in the columns) and which as a
    listing of named things. Reading it wrong costs a type its names, its links and its editing, so the rule
    lives on EntityType and not in the browser.
    """
    def chat(self) -> EntityType:
        """A log: no stats, and an info that names whose record the row is."""
        entity_type = EntityType(1, "chat", "Chat messages")
        entity_type.add_or_modify_entity_info(id=1, info_key="text", display_name="Text", description=None,
                                              value_type="string", default_value="")
        entity_type.add_or_modify_entity_info(id=2, info_key="player", display_name="Sent by", description=None,
                                              value_type="entity_player", default_value="")
        return entity_type

    def team(self) -> EntityType:
        """Not a log: plain infos and no stat yet, which is what used to be mistaken for one."""
        entity_type = EntityType(2, "team", "Teams")
        entity_type.add_or_modify_entity_info(id=3, info_key="color", display_name="Team Color", description=None,
                                              value_type="string", default_value="#FFFFFF")
        entity_type.add_or_modify_entity_info(id=4, info_key="order", display_name="Order", description=None,
                                              value_type="int", default_value=0)
        return entity_type

    def test_a_record_about_another_entity_is_a_log(self):
        self.assertTrue(self.chat().is_log)

    def test_a_type_with_no_stats_is_not_a_log_on_its_own(self):
        # original bug: teams and countries were drawn as a chat log - no name, no link, nothing to click
        self.assertFalse(self.team().is_log)

    def test_a_stat_settles_it(self):
        entity_type = self.chat()
        entity_type.add_or_modify_entity_stat(id=1, stat_key="length", display_name="Length", description=None,
                                              value_config={"type": "int", "initial": 0})
        self.assertFalse(entity_type.is_log)

    def test_a_pack_can_say_so_either_way(self):
        team = self.team()
        team.data["is_log"] = True
        self.assertTrue(team.is_log)
        chat = self.chat()
        chat.data["is_log"] = False
        self.assertFalse(chat.is_log)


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


class SteamIdTests(unittest.TestCase):
    """
    A player's target_name is their SteamID64; the three other spellings are derived, never stored. A SourceMod
    config wants STEAM_0:..., a plugin or an API wants [U:1:...], and converting by hand is error-prone busywork.
    """

    def test_a_real_steamid_converts_to_every_spelling(self):
        self.assertEqual(steam_ids("76561198261281541"), {
            "steam64": "76561198261281541",
            "steam32": "STEAM_0:1:150507906",
            "steam3": "[U:1:301015813]",
            "account_id": "301015813",
        })

    def test_the_parity_bit_is_the_account_ids_own(self):
        # an even account id puts 0 in the Y slot, an odd one puts 1: the halves must round-trip
        even = steam_ids(76561197960265728 + 4)
        self.assertEqual(even["steam32"], "STEAM_0:0:2")
        odd = steam_ids(76561197960265728 + 5)
        self.assertEqual(odd["steam32"], "STEAM_0:1:2")

    def test_the_first_digit_is_the_one_the_games_servers_write(self):
        for game in ("css", "tf2", "dods", "hl2mp", ""):
            self.assertEqual(steam_ids("76561198261281541", game)["steam32"], "STEAM_0:1:150507906", game)
        for game in ("csgo", "l4d", "l4d2", "nd"):
            self.assertEqual(steam_ids("76561198261281541", game)["steam32"], "STEAM_1:1:150507906", game)

    def test_a_number_is_as_good_as_a_string(self):
        self.assertEqual(steam_ids(76561198261281541), steam_ids("76561198261281541"))

    def test_anything_that_is_not_a_steamid_is_none(self):
        # a bot, a weapon, a map, a number below the public-universe base, junk: never a negative account id
        for value in ("BOT_Jerry", "ak47", "ze_mako", "", "123", "76561197960265728", None, True, 12.5,
                      "7656119826128154x", " "):
            self.assertIsNone(steam_ids(value), value)
            self.assertIsNone(steam_account_id(value), value)

    def test_surrounding_space_is_tolerated(self):
        self.assertEqual(steam_account_id("  76561198261281541  "), 301015813)


class ImagePatternTests(unittest.TestCase):
    """api/web/serializers.image_for: a stored image that names its entity."""

    def test_the_target_name_fills_the_pattern_in_every_case(self):
        from pulsestats.api.web.serializers import image_for
        self.assertEqual(image_for("/f/{target_name_lower}.png", "FR"), "/f/fr.png")
        self.assertEqual(image_for("/f/{target_name_upper}.png", "fr"), "/f/FR.png")
        self.assertEqual(image_for("https://x/{target_name}/{target_name}.png", "Mako"), "https://x/Mako/Mako.png")

    def test_a_plain_image_is_left_alone_and_nothing_is_no_picture(self):
        from pulsestats.api.web.serializers import image_for
        self.assertEqual(image_for("/img/boss.png", "x"), "/img/boss.png")
        self.assertEqual(image_for("/img/boss.png"), "/img/boss.png")
        self.assertIsNone(image_for("/f/{target_name}.png"))       # nobody to fill it with
        self.assertIsNone(image_for(""))
        self.assertIsNone(image_for(None, "x"))
        self.assertEqual(image_for("/f/{other}.png", "x"), "/f/{other}.png")   # not a placeholder of ours

    def test_the_name_stays_one_path_segment(self):
        from pulsestats.api.web.serializers import image_for
        self.assertEqual(image_for("/f/{target_name}.png", "../../etc/passwd"), "/f/..%2F..%2Fetc%2Fpasswd.png")
        self.assertEqual(image_for("/f/{target_name}.png", "STEAM_1:0:1?x"), "/f/STEAM_1%3A0%3A1%3Fx.png")


class TypeImageTests(unittest.TestCase):
    """
    A type's own icon is its own setting, separate from the default picture of its entities: a pattern that
    draws every weapon draws nothing for "Weapons", and an icon for "Weapons" is not a weapon (#149).
    """

    def summary(self, **data):
        from pulsestats.api.web.serializers import entity_type_summary
        return entity_type_summary(EntityType(1, "weapon", "Weapons", data))

    def test_the_two_pictures_are_separate(self):
        payload = self.summary(image="/api/images/weapons/light/svg/{target_name_lower}.svg",
                               type_image="/api/images/icons/weapons.svg")
        self.assertIsNone(payload["image"])                        # one picture per entity, none for the type
        self.assertEqual(payload["type_image"], "/api/images/icons/weapons.svg")
        self.assertEqual(payload["image_setting"], "/api/images/weapons/light/svg/{target_name_lower}.svg")
        self.assertEqual(payload["type_image_setting"], "/api/images/icons/weapons.svg")

    def test_a_type_that_set_only_a_default_keeps_the_icon_it_had(self):
        # what the panel drew before there was a field for it: the entities' default, when it IS one picture
        payload = self.summary(image="/img/weapon.png")
        self.assertEqual(payload["type_image"], "/img/weapon.png")
        self.assertIsNone(payload["type_image_setting"])

    def test_a_type_with_neither_has_no_picture(self):
        payload = self.summary()
        self.assertIsNone(payload["image"])
        self.assertIsNone(payload["type_image"])
