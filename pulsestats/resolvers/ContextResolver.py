"""
resolvers/ContextResolver.py

A ContextResolver collects named objects ("attacker", "victim", "event", "server",
"config") and turns them into the nested dict the Evaluator reads from.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from pulsestats.resolvers.Evaluator import Evaluator


class LazyView(Mapping):
    """
    An entity's context, built the first time an expression reads it.

    `server.online_players` is in every rule's and every notification's context, and most of them never read it:
    building the context of every online player (every stat of each) on every `player_hurt` would be paid by every
    event for the few rules that loop. A view costs nothing until a loop or a subscript opens it, and then reads
    like the dict it builds. A rule context that DOES read it loads every view before its first rule runs
    (EventManager._apply_rules), so a loop sees the values from before the event like everything else.
    """
    __slots__ = ("_build", "_data")

    def __init__(self, build: Callable[[], dict[str, Any]]) -> None:
        self._build = build
        self._data: dict[str, Any] | None = None

    def load(self) -> dict[str, Any]:
        if self._data is None:
            self._data = self._build()
        return self._data

    def __getitem__(self, key: str) -> Any:
        return self.load()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.load())

    def __len__(self) -> int:
        return len(self.load())

    def __repr__(self) -> str:
        return repr(self.load())


def load_online_players(context: Mapping[str, Any]) -> None:
    """Build every `server.online_players` view of a rule context now, before a rule changes anything."""
    server = context.get("server")
    for view in (server.get("online_players") or []) if isinstance(server, Mapping) else []:
        if isinstance(view, LazyView):
            view.load()


class ContextResolver:
    def __init__(self, context: Mapping[str, Any] | None = None) -> None:
        self.context: dict[str, Any] = dict(context or {})
        self.objects: dict[str, Any] = {}

    def add_object(self, key: str, obj: Any) -> bool:
        """Register an object under `key`. Returns False when the key is already taken."""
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
