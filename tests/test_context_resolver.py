"""Tests for resolvers/ContextResolver.py: what an expression can read from the objects of an event."""
import unittest

from pulsestats.resolvers.ContextResolver import ContextResolver
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator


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
            Evaluator.evaluate("thing.secret", resolver.build())

    def test_an_expression_reads_the_objects_and_the_context(self):
        resolver = ContextResolver({"config": {"bonus": 2}})
        resolver.add_object("attacker", Viewable({"stats": {"kills": 3}}))
        self.assertEqual(Evaluator.evaluate("attacker.stats.kills * config.bonus", resolver.build()), 6)
        with self.assertRaises(EvaluationError):
            Evaluator.evaluate("victim.stats.kills", resolver.build())


if __name__ == "__main__":
    unittest.main()
