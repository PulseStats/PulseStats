"""
entity/sections.py

The **sections** of an entity type: the categories its stats and infos are shown in - a player's *Combat*,
*Weapons*, *Teams*... - on the website (a tab each) and in game (`!stats` opens them as a menu first).

A type's sections are `data.sections`, an object so a pack that `extends` another adds to its parent's:

    "sections": {
        "combat":  {"name": "Combat",  "order": 10},
        "weapons": {"name": "Weapons", "order": 20}
    }

and each stat or info names its own in `value_config.section`. **General** (`general`) is always there: a stat
or info with no section, or one its type does not have, is shown in it (and a pack loaded with such a stat says so).

Not to be confused with `value_config.category` (entity/stat/stat.py StatCategory): that one says what a stat is
ABOUT (the ak47, the zombies) and decides the favourites; a section only says where the stat is shown.

As with the columns and tiles of a type, the pack's sections are kept as `data.pack_sections` and what an admin
does in the panel as `data.sections`, so applying the pack again never undoes it: the admin's are laid over the
pack's, a `null` removing one of the pack's.
"""
from __future__ import annotations

from typing import Any, Mapping

from pulsestats.utils.common import is_identifier

GENERAL = "general"
GENERAL_NAME = "General"
MAX_SECTIONS = 40
NAME_MAX = 64


def parse_sections(raw: Any, where: str = "data.sections", allow_removal: bool = False) -> dict[str, dict[str, Any] | None]:
    """
    `{key: {"name": "Combat", "order": 10}}`, checked; `null` for a key only where an admin removes one of the
    pack's (`allow_removal`). `order` is optional (0); the sections are shown by order, then by name.
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError(f'{where} must be an object {{"combat": {{"name": "Combat", "order": 10}}}}')
    if len(raw) > MAX_SECTIONS:
        raise ValueError(f"{where}: at most {MAX_SECTIONS} sections")
    out: dict[str, dict[str, Any] | None] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not is_identifier(key) or len(key) > 64:
            raise ValueError(f"{where}: {key!r} is not a section key (letters, digits and _)")
        if value is None:
            if not allow_removal:
                raise ValueError(f"{where}.{key}: a section is an object with a name")
            out[key] = None
            continue
        if not isinstance(value, Mapping) or set(value) - {"name", "order"}:
            raise ValueError(f'{where}.{key} must be {{"name": "...", "order": 10}}')
        name = value.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX:
            raise ValueError(f"{where}.{key}.name must be a text of 1 to {NAME_MAX} characters")
        order = value.get("order", 0)
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValueError(f"{where}.{key}.order must be a whole number")
        out[key] = {"name": name.strip(), "order": order}
    return out


def merged_sections(pack: Any, admin: Any) -> list[dict[str, Any]]:
    """
    The type's sections in the order they are shown: the pack's with the admin's laid over them (a `null`
    removing one), and General always among them (first, unless one of the two places it).
    """
    sections: dict[str, dict[str, Any]] = {}
    for raw, removal in ((pack, False), (admin, True)):
        try:
            parsed = parse_sections(raw, allow_removal=removal)
        except ValueError:
            continue                              # check_data refuses it on the way in; never fail a read on it
        for key, value in parsed.items():
            if value is None:
                sections.pop(key, None)
            else:
                sections[key] = value
    if GENERAL not in sections:
        sections[GENERAL] = {"name": GENERAL_NAME, "order": min((s["order"] for s in sections.values()), default=0) - 1}
    ordered = sorted(sections.items(), key=lambda item: (item[1]["order"], item[1]["name"].lower(), item[0]))
    return [{"key": key, "name": value["name"], "order": value["order"]} for key, value in ordered]


def unsectioned(entity_types: Any, main_of: Any = None) -> list[str]:
    """
    "type.key" of every stat and info that names no section its type has: it is shown in General. Said when a
    pack is loaded, so a pack written before sections (or a typo in one) is seen rather than silently lumped.
    `main_of` (Server.main_stat) names each type's main stat, which is in no section.
    """
    found: list[str] = []
    for entity_type in entity_types:
        keys = {section["key"] for section in entity_type.sections}
        main_stat = main_of(entity_type) if main_of is not None else None
        main = getattr(main_stat, "stat_key", None)
        for definitions in (entity_type.stats, entity_type.infos):
            for key, definition in definitions.items():
                if definitions is entity_type.stats and key == main:
                    continue                      # shown above the sections, in none
                section = (getattr(definition, "value_config", None) or {}).get("section")
                if section not in keys:
                    found.append(f"{entity_type.code}.{key}")
    return found


def parse_section_key(raw: Any, where: str) -> str | None:
    """`value_config.section` of a stat or an info: a section key, or None when it has none."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not is_identifier(raw) or len(raw) > 64:
        raise ValueError(f"{where}: 'section' must be a section key such as \"combat\"")
    return raw
