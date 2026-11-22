"""
Values MySQL would refuse must never reach a flush: one refused row fails the whole transaction, and the flush retries the
same row forever (nothing of that server is saved any more). Limits: BIGINT ints, finite floats, VARCHAR(255) strings.
"""
import math
import unittest

from pulsestats.Constants import INT64_MAX, INT64_MIN, MAX_STRING_LENGTH, Operation, ValueType
from pulsestats.entity.stat.stat import EntityStatDefinition
from tests.test_integration import IntegrationBase, death, A, B

INF, NAN = float("inf"), float("nan")


def stat(value_type, initial, **extra):
    return EntityStatDefinition(1, "s", "S", None, {"type": value_type, "initial": initial, **extra})


class ValueTypeLimitTests(unittest.TestCase):
    def test_int_must_fit_in_64_bits(self):
        self.assertEqual(ValueType.INT.coerce(INT64_MAX), INT64_MAX)
        self.assertEqual(ValueType.INT.coerce(INT64_MIN), INT64_MIN)
        for value in (INT64_MAX + 1, INT64_MIN - 1, 2**70, 1e30):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ValueType.INT.coerce(value)

    def test_inf_and_nan_raise_value_error_not_overflow_error(self):
        # int(float("inf")) raises OverflowError, which the rule engine did not catch
        for value_type in (ValueType.INT, ValueType.FLOAT):
            for value in (INF, -INF, NAN):
                with self.subTest(type=value_type, value=value), self.assertRaises(ValueError):
                    value_type.coerce(value)

    def test_float_from_a_huge_int(self):
        with self.assertRaises(ValueError):
            ValueType.FLOAT.coerce(10**400)        # float() itself raises OverflowError here
        self.assertEqual(ValueType.FLOAT.coerce(2**70), float(2**70))

    def test_check_refuses_what_cannot_be_stored(self):
        self.assertFalse(ValueType.INT.check(INT64_MAX + 1))
        self.assertFalse(ValueType.FLOAT.check(NAN))
        self.assertFalse(ValueType.FLOAT.check(10**400))
        self.assertTrue(ValueType.FLOAT.check(1.5))
        self.assertTrue(ValueType.INT.check(-5))


class StatLimitTests(unittest.TestCase):
    def test_initial_value_is_checked(self):
        for value_type, initial in (("int", 2**63), ("float", INF), ("float", NAN), ("string", "x" * (MAX_STRING_LENGTH + 1))):
            with self.subTest(type=value_type, initial=initial), self.assertRaises(ValueError):
                stat(value_type, initial)

    def test_an_int_stat_cannot_overflow(self):
        definition = stat("int", 0)
        self.assertEqual(definition.handle_operation(Operation.INCREMENT, INT64_MAX - 1, 1), INT64_MAX)
        with self.assertRaises(ValueError):
            definition.handle_operation(Operation.INCREMENT, INT64_MAX, 1)
        with self.assertRaises(ValueError):
            definition.handle_operation(Operation.ABSOLUTE, 0, INF)

    def test_a_string_stat_cannot_grow_past_the_column(self):
        definition = stat("string", "")
        value = ""
        for _ in range(MAX_STRING_LENGTH):
            value = definition.handle_operation(Operation.INCREMENT, value, "x")
        self.assertEqual(len(value), MAX_STRING_LENGTH)
        with self.assertRaises(ValueError):
            definition.handle_operation(Operation.INCREMENT, value, "x")

    def test_a_formula_that_overflows_reads_as_the_stats_initial(self):
        from pulsestats.entity.EntityType import EntityType
        from pulsestats.entity.stat.manager import EntityStatManager
        entity_type = EntityType(1, "player", "Players")
        entity_type.add_or_modify_entity_stat(id=1, stat_key="k", display_name="K", description=None,
                                              value_config={"type": "int", "initial": INT64_MAX})
        entity_type.add_or_modify_entity_stat(id=2, stat_key="double", display_name="D", description=None,
                                              value_config={"type": "int", "initial": 0, "formula": "stats.k * 2"})
        entity = entity_type.create_entity(1, "76561198000000001")
        # a derived stat is read on every profile and every listing, so a formula that cannot be computed has
        # to give a value rather than a hole: `initial` is what the stat is worth before anything happened
        self.assertEqual(EntityStatManager(None).read_value(entity, "double"), 0)


class RuleEngineLimitTests(IntegrationBase):
    async def register(self, c, stat_key, value_type, initial, increment):
        reply = await c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": stat_key, "display_name": stat_key,
            "value_config": {"type": value_type, "initial": initial, "events": {"player_death": {"role": "attacker", "increment": increment}}}}}})
        self.assertTrue(reply["success"], reply)

    async def test_an_infinite_value_skips_the_stat_not_the_batch(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        await self.register(c, "boom", "int", 0, 'float("inf")')
        reply = await c.push_events(death(1, A, B), death(2, A, B))
        self.assertTrue(reply["success"], reply)                  # was "Internal server error" for the whole batch
        self.assertEqual(reply["data"]["processed"], 2)
        self.assertEqual(self.stat("player", A, "kills"), 2)      # the other stats of the same events still count
        self.assertEqual(self.stat("player", A, "boom"), 0)

    async def test_values_that_would_poison_the_flush_never_reach_it(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        await self.register(c, "huge", "int", INT64_MAX - 1, 1)
        await self.register(c, "real", "float", 0.0, "1e308 * 10")
        await self.register(c, "text", "string", "x" * (MAX_STRING_LENGTH - 1), '"y"')
        await c.push_events(*(death(seq, A, B) for seq in range(1, 4)))
        await self.server.flush()
        alice = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A).id
        stored = {stat_id: row for (entity_id, stat_id), row in self.repo.stat_values.items() if entity_id == alice}
        types = self.server.entity_manager.player_entity_type.stats
        self.assertEqual(stored[types["huge"].id]["value_int"], INT64_MAX)       # stopped at the limit
        self.assertNotIn(types["real"].id, stored)                                 # inf was never accepted
        self.assertEqual(len(stored[types["text"].id]["value_text"]), MAX_STRING_LENGTH)
        for row in stored.values():
            for value in (row.get("value_int"), row.get("value_real")):
                if value is not None:
                    self.assertTrue(math.isfinite(value) and INT64_MIN <= value <= INT64_MAX)


if __name__ == "__main__":
    unittest.main()
