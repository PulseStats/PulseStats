"""Tests for resolvers/ContextResolver.py: what an expression can read from the objects of an event."""
import unittest

from pulsestats.resolvers.ContextResolver import ContextResolver
from pulsestats.resolvers.Evaluator import EvaluationError


class Viewable:
    """Like an Entity or a Server: exposes a plain dict through to_context()."""

    def __init__(self, view):
        self.view = view

    def to_context(self):
        return dict(self.view)


class Opaque:
    """Any other object: nothing of it may be readable."""

    secret = "hidden"


class ContextResolverTests(unittest.TestCase):
    def test_a_key_is_registered_once_and_cannot_replace_a_context_key(self):
        resolver = ContextResolver({"config": {"x": 1}})
        self.assertTrue(resolver.add_object("attacker", Viewable({"name": "A"})))
        self.assertFalse(resolver.add_object("attacker", Viewable({"name": "B"})))
        self.assertFalse(resolver.add_object("config", {"x": 2}))
        built = resolver.build()
        self.assertEqual(built["attacker"], {"name": "A"})
        self.assertEqual(built["config"], {"x": 1})

    def test_the_context_given_is_not_modified(self):
        base = {"config": {"x": 1}}
        resolver = ContextResolver(base)
        resolver.add_object("attacker", Viewable({}))
        resolver.build()
        self.assertEqual(base, {"config": {"x": 1}})

    def test_views(self):
        self.assertEqual(ContextResolver.to_view(Viewable({"stats": {"kills": 3}})), {"stats": {"kills": 3}})
        mapping = {"a": 1}
        view = ContextResolver.to_view(mapping)
        self.assertEqual(view, mapping)
        self.assertIsNot(view, mapping)                    # a copy
        self.assertEqual(ContextResolver.to_view(5), 5)
        self.assertIsNone(ContextResolver.to_view(None))

    def test_an_object_without_to_context_cannot_be_read_by_an_expression(self):
        resolver = ContextResolver()
        resolver.add_object("thing", Opaque())
        with self.assertRaises(EvaluationError):
            resolver.evaluate_expr("thing.secret")

    def test_get_object_attr(self):
        resolver = ContextResolver()
        resolver.add_object("attacker", Viewable({"name": "A", "_internal": 1}))
        self.assertEqual(resolver.get_object_attr("attacker", "name"), "A")
        self.assertIsNone(resolver.get_object_attr("attacker", "missing"))
        self.assertIsNone(resolver.get_object_attr("attacker", "_internal"))
        self.assertIsNone(resolver.get_object_attr("nobody", "name"))
        self.assertEqual(resolver.get_object_attr(Viewable({"name": "B"}), "name"), "B")     # an object instead of a key
        self.assertIsNone(resolver.get_object_attr(Opaque(), "secret"))
        self.assertIsNone(resolver.get_object_attr(5, "real"))
        self.assertIs(resolver.get_object_by_key("nobody"), None)

    def test_evaluate_expr_reads_the_objects_and_the_context(self):
        resolver = ContextResolver({"config": {"bonus": 2}})
        resolver.add_object("attacker", Viewable({"stats": {"kills": 3}}))
        self.assertEqual(resolver.evaluate_expr("attacker.stats.kills * config.bonus"), 6)
        self.assertEqual(resolver.evaluate_expr(7), 7)
        with self.assertRaises(EvaluationError):
            resolver.evaluate_expr("victim.stats.kills")


if __name__ == "__main__":
    unittest.main()
