"""
Reading a game pack file of `games/`, with inheritance (#291).

A pack can be built on another one instead of repeating it:

    {
        "extends": "css_default.json",
        "remove": {
            "stats": [{"entity_type": "player", "stat_key": "kills"}],
            "events": ["bomb_planted"],
            "server_config": ["SkillMode"]
        },
        "stats": [{"entity_type": "player", "stat_key": "skill", "display_name": "Points"}],
        ...
    }

How a child is laid over its parent (the parent being resolved first, so a chain works):
  * each list section (`entity_types`, `infos`, `events`, `stats`, `period_types`, `awards`,
    `entities`) is matched item by item on its key (`KEYS` below). A child item whose key the parent has
    CHANGES it: its fields are merged into the parent's item, recursively for objects, a list replacing the
    whole list, a `null` removing the field. `"_replace": true` on the item replaces the parent's item
    instead. A child item the parent does not have is ADDED. Order: the parent's items the child does not list
    come first, in the parent's order, then every item the child lists, in the child's order - so listing a
    parent's item by its key alone (`{"event_name": "round_end"}`) changes nothing in it but places it.
  * `remove` DELETES parent items: per section, a list of keys - a string for the one-field keys, an object
    for the others. For `server_config`, a list of config keys.
  * `server_config`, `server_config_descriptions`, `formulas` and `notifications` are merged key by key; removing a
    `server_config` key removes its description, its formula and its notification too.
  * `_comment` and `tests` are the pack's own and are never inherited.
  * `extends` names a file in the same folder (or, for the panel's packs, in the first of its folders that has it).

What comes out is a plain pack, exactly the bundle a pack without `extends` is, so nothing that reads one
needs to know.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Callable

KEYS: dict[str, tuple[str, ...]] = {
    "entity_types": ("code",),
    "infos": ("entity_type", "info_key"),
    "events": ("event_name",),
    "stats": ("entity_type", "stat_key"),
    "period_types": ("kind",),
    "awards": ("period_kind", "award_key"),
    "entities": ("entity_type", "target_name"),
}
OWN_KEYS = ("_comment", "tests")      # never inherited
EXTENDS, REMOVE, REPLACE = "extends", "remove", "_replace"


class PackInheritanceError(ValueError):
    pass


def item_key(section: str, item: Any) -> tuple:
    if not isinstance(item, dict):
        raise PackInheritanceError(f"{section}: an item must be an object")
    return tuple(item.get(field) for field in KEYS[section])


def _removal_key(section: str, entry: Any) -> tuple:
    fields = KEYS[section]
    if isinstance(entry, str) and len(fields) == 1:
        return (entry,)
    if isinstance(entry, dict):
        return tuple(entry.get(field) for field in fields)
    raise PackInheritanceError(f"remove.{section}: {entry!r} is not a key of {', '.join(fields)}")


def merge_value(parent: Any, child: Any) -> Any:
    """Objects merge recursively (a `null` removes the key), anything else is replaced by the child's."""
    if isinstance(parent, dict) and isinstance(child, dict):
        out = dict(parent)
        for key, value in child.items():
            if value is None:
                out.pop(key, None)
            elif key in out:
                out[key] = merge_value(out[key], value)
            else:
                out[key] = copy.deepcopy(value)
        return out
    return copy.deepcopy(child)


def merge(parent: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    """`child` (a pack that `extends`) laid over `parent` (a resolved pack)."""
    removals = child.get(REMOVE) or {}
    if not isinstance(removals, dict):
        raise PackInheritanceError("remove must be an object {section: [keys]}")
    unknown = set(removals) - set(KEYS) - {"server_config"}
    if unknown:
        raise PackInheritanceError(f"remove: unknown section(s) {', '.join(sorted(unknown))}")

    out: dict[str, Any] = {key: copy.deepcopy(value) for key, value in parent.items() if key not in OWN_KEYS}
    for key, value in child.items():
        if key in (EXTENDS, REMOVE) or key in KEYS or key in ("server_config", "server_config_descriptions", "formulas",
                                                                "notifications"):
            continue
        out[key] = copy.deepcopy(value)     # _comment, tests, anything else: the child's own

    for section in KEYS:
        items = [copy.deepcopy(item) for item in parent.get(section) or []]
        gone = {_removal_key(section, entry) for entry in removals.get(section) or []}
        existing = {item_key(section, item) for item in items}
        missing = gone - existing
        if missing:
            raise PackInheritanceError(f"remove.{section}: the parent has no {sorted(missing, key=str)}")
        items = [item for item in items if item_key(section, item) not in gone]
        inherited = {item_key(section, item): item for item in items}
        listed = child.get(section) or []
        keys = [item_key(section, item) for item in listed]
        if len(set(keys)) != len(keys):
            raise PackInheritanceError(f"{section}: the same key is listed twice")
        mentioned = set(keys)
        items = [item for item in items if item_key(section, item) not in mentioned]
        for key, item in zip(keys, listed, strict=True):
            own = {k: copy.deepcopy(v) for k, v in item.items() if k != REPLACE}
            if key in inherited and not item.get(REPLACE):
                own = merge_value(inherited[key], item)
            items.append(own)
        if section in parent or section in child:
            out[section] = items

    if "server_config" in parent or "server_config" in child or "server_config" in removals:
        config = dict(parent.get("server_config") or {})
        for key in removals.get("server_config") or []:
            if key not in config:
                raise PackInheritanceError(f"remove.server_config: the parent has no '{key}'")
            config.pop(key)
        config.update(child.get("server_config") or {})
        out["server_config"] = config
    if "server_config_descriptions" in parent or "server_config_descriptions" in child:
        descriptions = dict(parent.get("server_config_descriptions") or {})
        for key in removals.get("server_config") or []:
            descriptions.pop(key, None)
        descriptions.update(child.get("server_config_descriptions") or {})
        out["server_config_descriptions"] = descriptions
    for section in ("formulas", "notifications"):
        if section in parent or section in child:
            merged = dict(parent.get(section) or {})
            for key in removals.get("server_config") or []:
                merged.pop(key, None)
            merged.update(child.get(section) or {})
            out[section] = merged
    return out


def resolve(bundle: dict[str, Any], load_parent: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """The plain pack `bundle` stands for. `load_parent(name)` returns the RESOLVED parent."""
    parent_name = bundle.get(EXTENDS)
    if parent_name is None:
        if REMOVE in bundle:
            raise PackInheritanceError("remove is only for a pack that extends another one")
        return bundle
    if not isinstance(parent_name, str) or not parent_name:
        raise PackInheritanceError("extends must be the file name of another pack")
    return merge(load_parent(parent_name), bundle)


def read_pack(path: str | Path, object_pairs_hook: Callable | None = None,
              _seen: tuple[Path, ...] = (), folders: tuple[Path, ...] | None = None) -> dict[str, Any]:
    """
    A pack file, parsed and resolved. `extends` is looked up next to it, or in the first of `folders` that has it
    (the panel's own packs extend the shipped ones: api/web/packs.py); a cycle is an error.
    """
    path = Path(path).resolve()
    if path in _seen:
        raise PackInheritanceError("extends goes round in a circle: " + " -> ".join(p.name for p in (*_seen, path)))
    bundle = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=object_pairs_hook)
    if not isinstance(bundle, dict):
        raise PackInheritanceError(f"{path.name} is not an object")

    def load_parent(name: str) -> dict[str, Any]:
        where = folders or (path.parent,)
        parent = next((folder / Path(name).name for folder in where if (folder / Path(name).name).is_file()), None)
        if parent is None:
            raise PackInheritanceError(f"{path.name} extends {name}, which is not in "
                                       + " or ".join(f"{folder.name}/" for folder in where))
        return read_pack(parent, object_pairs_hook, (*_seen, path), folders)

    return resolve(bundle, load_parent)
