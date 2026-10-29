"""
resolvers/ContextResolver.py

A ContextResolver collects named objects ("attacker", "victim", "event", "server",
"config") and turns them into the nested dict the Evaluator reads from.
"""
from __future__ import annotations

from typing import Any, Mapping

from pulsestats.resolvers.Evaluator import Evaluator


class ContextResolver:
    def __init__(self, context: Mapping[str, Any] | None = None) -> None:
        self.context: dict[str, Any] = dict(context or {})
        self.objects: dict[str, Any] = {}

    def add_object(self, key: str, obj: Any) -> bool:
        """Register an object under `key`. Returns False when the key is already taken
        (same behaviour as your original, but the caller can now see it)."""
        if key in self.objects or key in self.context:
            return False
        self.objects[key] = obj
        return True

    def get_object_by_key(self, key: str) -> Any:
        return self.objects.get(key)

    @staticmethod
    def to_view(obj: Any) -> Any:
        """
        Convert an object to something the Evaluator is allowed to walk.
        Entities/servers implement `to_context()` and return a plain dict; dicts are
        copied; primitives pass through.  Arbitrary objects are NEVER exposed.
        """
        to_context = getattr(obj, "to_context", None)
        if callable(to_context):
            return to_context()
        if isinstance(obj, Mapping):
            return dict(obj)
        return obj

    def get_object_attr(self, obj: str | Any, attr: str) -> Any:
        if isinstance(obj, str):
            obj = self.get_object_by_key(obj)
        if obj is None or attr.startswith("_"):
            return None
        view = self.to_view(obj)
        if isinstance(view, Mapping):
            return view.get(attr)
        return None

    def build(self) -> dict[str, Any]:
        """The final nested dict handed to Evaluator.evaluate()."""
        built: dict[str, Any] = dict(self.context)
        for key, obj in self.objects.items():
            built[key] = self.to_view(obj)
        return built

    def evaluate_expr(self, expression: Any) -> Any:
        return Evaluator.evaluate(expression, self.build())
