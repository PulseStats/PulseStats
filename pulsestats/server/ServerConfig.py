"""
server/ServerConfig.py

Per-server settings (Disable, MinPlayers, bot handling and any game-specific section such as
`css_zescape`). They are used by the daemon AND exposed to rule expressions as `config.*`, e.g.
    "then": "config.css_zescape.zombie_infect_points_normal"
so you tune point values per server without touching the stat definitions.

Layers, strongest first (the answer to "where does this value come from?"):
    0. groups         the config groups that are on right now (server/ConfigGroups.py: a Christmas event, a
                      weekend happy hour), on top of everything so they apply on a server that tuned the same key
    1. overrides      rows of `pulsestats_servers_config` (set from your panel, JSON typed)
    2. defaults       the ServerConfig_Default.* settings (table pulsestats_settings)
    3. definitions    defaults a game-server plugin registered with {"method":"register","register":{"type":"config",...}}
"""
from __future__ import annotations

import functools
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from pulsestats.Constants import ValueType
from pulsestats.core.Config import Config
from pulsestats.utils.common import flatten_dict, is_identifier, unflatten_dict

# the packs that ship with the code (games/): server/ServerConfig.py -> server -> pulsestats -> the root
SHIPPED_PACKS_DIR = Path(__file__).resolve().parent.parent.parent / "games"


@functools.cache
def shipped_descriptions(folder: Path = SHIPPED_PACKS_DIR) -> dict[str, str]:
    """
    key -> what it is for, from the `server_config_descriptions` of every shipped pack. A game's description is
    stored only when a pack is applied, so a game whose pack was applied before #499 (or whose defaults came from
    clone_defaults.sql) had none: SkillMode was a number nobody could read. The shipped packs agree on every key
    they share, so one map serves every game.
    """
    found: dict[str, str] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        descriptions = bundle.get("server_config_descriptions") if isinstance(bundle, dict) else None
        if isinstance(descriptions, dict):
            for key, text in descriptions.items():
                if isinstance(key, str) and isinstance(text, str) and text.strip():
                    found.setdefault(key, text.strip())
    return found


def pack_meta(bundle: Any) -> dict[str, Any]:
    """
    key -> its {display_name, category} of a pack: its `formulas` and its `notifications`, the latter marked
    {"kind": "notification"} - the one shape every reader of a pack stores (the `formula` column of the config).
    """
    if not isinstance(bundle, dict):
        return {}
    out: dict[str, Any] = {}
    formulas = bundle.get("formulas")
    if isinstance(formulas, dict):
        out.update(formulas)
    notifications = bundle.get("notifications")
    if isinstance(notifications, dict):
        for key, meta in notifications.items():
            out[key] = {**meta, "kind": NOTIFICATION} if isinstance(meta, dict) else meta
    return out


@functools.cache
def shipped_formulas(folder: Path = SHIPPED_PACKS_DIR) -> dict[str, dict[str, str]]:
    """key -> {display_name, category} of the `formulas` of every shipped pack, like shipped_descriptions."""
    found: dict[str, dict[str, str]] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        formulas = pack_meta(bundle)
        if formulas:
            for key, meta in formulas.items():
                try:
                    cleaned = clean_formula(meta)
                except ValueError:
                    continue
                if isinstance(key, str) and cleaned:
                    found.setdefault(key, cleaned)
    return found


FORMULA_FIELDS = {"display_name": 128, "category": 64}
# what a key with a {display_name, category} is: a formula (no "kind", every key before notifications) or a message
NOTIFICATION = "notification"
KINDS = ("formula", NOTIFICATION)


def kind_of(meta: Any) -> str:
    """"notification" for a notification's meta, else "formula"."""
    return NOTIFICATION if isinstance(meta, dict) and meta.get("kind") == NOTIFICATION else "formula"


def clean_formula(meta: Any) -> dict[str, str] | None:
    """
    What makes a config key a **formula** (the Formulas page): `{"display_name": "Points for a kill", "category":
    "Player"}`, the name it is searched by and the group it is listed in. None (or {}) is a plain config key. The
    value itself stays the key's config value: a number, or an expression worked out in the rule's context (#294).
    """
    if meta is None:
        return None
    if not isinstance(meta, dict):
        raise ValueError("a formula is an object {display_name, category}")
    unknown = set(meta) - set(FORMULA_FIELDS) - {"kind"}
    if unknown:
        raise ValueError(f"a formula has no {', '.join(sorted(unknown))} (only {', '.join(FORMULA_FIELDS)})")
    out: dict[str, str] = {}
    # a NOTIFICATION is kept the same way (the Notifications page): a config key whose value is a chat message, or
    # if / elif / else branches of messages, that a rule's notification names ({"key": "notify..."})
    kind = meta.get("kind")
    if kind is not None and kind not in KINDS:
        raise ValueError(f"a formula's kind is one of {', '.join(KINDS)}")
    if kind == NOTIFICATION:
        out["kind"] = NOTIFICATION
    for field, limit in FORMULA_FIELDS.items():
        value = meta.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
            raise ValueError(f"a formula's {field} is a text of 1 to {limit} characters")
        out[field] = value.strip()
    if "display_name" not in out:
        raise ValueError("a formula needs a display_name")
    return out


@dataclass
class ServerConfigDefinition:
    key: str                      # dotted: "css_zescape.human_damage_points"
    default_value: Any
    description: str | None = None


class ServerConfig:
    def __init__(self, defaults: Mapping[str, Any] | None = None):
        self.logger = logging.getLogger(self.__class__.__name__)
        self._defaults: dict[str, Any] = flatten_dict(defaults or {})
        self._definitions: dict[str, ServerConfigDefinition] = {}
        # the game's defaults (pulsestats_servers_config_defaults: a pack's server_config). Since the game plugins
        # stopped registering their pack (#83) nothing else gives a server the values its pack's rules read
        # (config.SkillMode...), and every rule that read one failed with "Key 'SkillMode' not found".
        self._game_defaults: dict[str, Any] = {}
        # what each of the game's defaults is for (a pack's server_config_descriptions, #499)
        self._game_descriptions: dict[str, str] = {}
        # the game's keys that are formulas, with their name and category (a pack's `formulas`)
        self._game_formulas: dict[str, dict[str, str]] = {}
        self._overrides: dict[str, Any] = {}
        # what this server's own keys are for, given when one was added from the panel
        self._override_descriptions: dict[str, str] = {}
        # this server's own formulas (added on the Formulas page) and its renames of the game's ones
        self._override_formulas: dict[str, dict[str, str]] = {}
        # the values of the config groups that are on now, and which group each key came from (ConfigGroups)
        self._groups: dict[str, Any] = {}
        self._group_sources: dict[str, str] = {}
        # to_context() is read by every rule of every event and changes only when one of the layers does (#263):
        # built once, then handed out until a setter below drops it
        self._context: dict[str, Any] | None = None
        # generation_of(): {key: [its last effective value, how many times it changed]}, for the keys somebody asked
        self._generations: dict[str, list[Any]] = {}

    def _changed(self) -> None:
        self._context = None
        for key in self._generations:
            self._observe(key)

    def _observe(self, key: str) -> int:
        entry = self._generations.setdefault(key, [(type(self.get(key)), self.get(key)), 0])
        value = (type(self.get(key)), self.get(key))       # True and 1 are different values here
        if value != entry[0]:
            entry[0], entry[1] = value, entry[1] + 1
        return entry[1]

    def generation_of(self, key: str) -> int:
        """
        How many times the effective value of `key` changed since it was first asked about: a value that goes
        1 -> 3 -> 1 has another generation than before, which comparing the values alone would not see (#737: an
        id offered under one value of UnvalidatedPlayers is not taken under the next one).
        """
        return self._observe(key)

    @staticmethod
    def valid_key(key: Any) -> bool:
        return isinstance(key, str) and 0 < len(key) <= 128 and all(is_identifier(p) for p in key.split("."))

    # ---- registry (plugin) -----------------------------------------------------------------
    def add_definition(self, key: str, default_value: Any, description: str | None = None) -> ServerConfigDefinition:
        if not self.valid_key(key):
            raise ValueError(f"Invalid config key {key!r} (use dotted identifiers like 'section.key')")
        if not isinstance(default_value, (str, int, float, bool)):
            raise ValueError(f"Config '{key}' default must be a string, number or boolean")
        # the defaults are sent in the handshake: an int over 64 bits or a non-finite float is not something the
        # plugin can read (json.dumps writes inf as `Infinity`, which is not JSON)
        if isinstance(default_value, int) and not isinstance(default_value, bool) and not ValueType.INT.check(default_value):
            raise ValueError(f"Config '{key}' default does not fit in a 64-bit integer")
        if isinstance(default_value, float) and not ValueType.FLOAT.check(default_value):
            raise ValueError(f"Config '{key}' default must be a finite number")
        definition = ServerConfigDefinition(key, default_value, description)
        self._definitions[key] = definition
        self._changed()
        return definition

    # ---- game defaults (database) ---------------------------------------------------------------
    def set_game_defaults(self, values: Mapping[str, Any], descriptions: Mapping[str, str] | None = None,
                          formulas: Mapping[str, Any] | None = None) -> None:
        self._game_defaults = {k: v for k, v in values.items() if self.valid_key(k)}
        self._game_descriptions = {k: str(v) for k, v in (descriptions or {}).items() if self.valid_key(k) and v}
        self._game_formulas = _formulas(formulas, self._game_defaults)
        self._changed()

    def set_game_default(self, key: str, value: Any, description: str | None = None,
                         formula: Mapping[str, Any] | None = None) -> None:
        if not self.valid_key(key):
            raise ValueError(f"Invalid config key {key!r}")
        self._game_defaults[key] = value
        if description:
            self._game_descriptions[key] = description
        if formula:
            self._game_formulas[key] = clean_formula(dict(formula)) or {}
        self._changed()

    def description_of(self, key: str) -> str | None:
        """
        What `key` is for (#499): the one this server gave its own key, else the game's (a pack's
        `server_config_descriptions`), else the one a plugin
        registered with it, else the shipped packs' one for the key, else the daemon's own for a
        `ServerConfig_Default.*` setting.
        """
        if self._override_descriptions.get(key):
            return self._override_descriptions[key]
        if self._game_descriptions.get(key):
            return self._game_descriptions[key]
        definition = self._definitions.get(key)
        if definition is not None and definition.description:
            return definition.description
        return shipped_descriptions().get(key) or Config.DESCRIPTIONS.get(f"ServerConfig_Default.{key}")

    def pack_descriptions(self) -> dict[str, str]:
        """The descriptions of `pack_values()`, for a pack's `server_config_descriptions`."""
        return {key: text for key in self.pack_values() if (text := self.description_of(key))}

    # ---- formulas (the Formulas page) ------------------------------------------------------------
    def formula_of(self, key: str) -> dict[str, str] | None:
        """
        {display_name, category} when `key` is a formula: this server's own (or its rename of the game's), else the
        game's (a pack's `formulas`), else the shipped packs' one for the key. None for a plain config key.
        """
        if self.is_setting(key):
            return None
        for layer in (self._override_formulas, self._game_formulas):
            if key in layer:
                return dict(layer[key])
        if key in self._game_defaults or key in self._overrides:
            shipped = shipped_formulas().get(key)
            return dict(shipped) if shipped else None
        return None

    def formula_keys(self) -> list[str]:
        """Every key of this server that is a formula, sorted."""
        merged = self.merged()
        return sorted(key for key in {*self._game_defaults, *self._overrides}
                      if key in merged and self.formula_of(key) is not None)

    def is_game_key(self, key: str) -> bool:
        """Whether the game (its pack) has `key`: a formula of the pack is reset, never deleted."""
        return key in self._game_defaults

    def game_value(self, key: str) -> Any:
        """The game's (the pack's) value of `key`, None when the game has none."""
        return self._game_defaults.get(key)

    def pack_formulas(self) -> dict[str, dict[str, str]]:
        """The formulas of `pack_values()`, for a pack's `formulas`."""
        return {key: meta for key in self.pack_values() if (meta := self.formula_of(key))}

    def set_override_formula(self, key: str, formula: Mapping[str, Any] | None) -> None:
        """Make one of this server's keys a formula (or rename the game's), or None for no formula of its own."""
        cleaned = clean_formula(dict(formula)) if formula else None
        if cleaned:
            self._override_formulas[key] = cleaned
        else:
            self._override_formulas.pop(key, None)

    def is_setting(self, key: str) -> bool:
        """
        Whether `key` is one of the ServerConfig_Default.* settings, which the daemon reads itself (`get()`) rather
        than through an expression: a config formula (#294) there would never be worked out.
        """
        return key in self._defaults or key == "IncludeBots"

    def pack_values(self) -> dict[str, Any]:
        """
        What a pack of this server carries as its `server_config` (#293): the game's defaults and this server's own
        overrides, the values its rules read. Not the daemon's settings (`is_setting`), which are a deployment's,
        nor what a plugin registers, which the plugin says again on every connect.
        """
        values = {**self._game_defaults, **self._overrides}
        return {key: value for key, value in values.items() if not self.is_setting(key)}

    def source_of(self, key: str) -> str:
        """Where the effective value of `key` comes from: group, override, default, game or plugin (empty: nowhere)."""
        if key in self._groups:
            return "group"
        if key in self._overrides:
            return "override"
        if key in self._defaults:
            return "default"
        if key in self._game_defaults:
            return "game"
        return "plugin" if key in self._definitions else ""

    # ---- config groups (ConfigGroupManager.refresh) ---------------------------------------------
    def set_group_layer(self, values: Mapping[str, Any], sources: Mapping[str, str] | None = None) -> None:
        """The values of the groups that are on now, replacing the previous ones: a group that went off is gone."""
        self._groups = {k: v for k, v in values.items() if self.valid_key(k)}
        self._group_sources = {k: str(v) for k, v in (sources or {}).items() if k in self._groups}
        self._changed()

    def group_values(self) -> dict[str, Any]:
        return dict(self._groups)

    def group_of(self, key: str) -> str | None:
        """The config group the effective value of `key` comes from right now, or None."""
        return self._group_sources.get(key) if key in self._groups else None

    # ---- overrides (database) ------------------------------------------------------------------
    def set_overrides(self, overrides: Mapping[str, Any], descriptions: Mapping[str, str] | None = None,
                      formulas: Mapping[str, Any] | None = None) -> None:
        self._overrides = {k: v for k, v in overrides.items() if self.valid_key(k)}
        self._override_descriptions = {k: str(v) for k, v in (descriptions or {}).items() if k in self._overrides and v}
        self._override_formulas = _formulas(formulas, self._overrides)
        self._changed()

    def set_override_description(self, key: str, description: str | None) -> None:
        if description:
            self._override_descriptions[key] = description
        else:
            self._override_descriptions.pop(key, None)

    def set_override(self, key: str, value: Any) -> None:
        if not self.valid_key(key):
            raise ValueError(f"Invalid config key {key!r}")
        self._overrides[key] = value
        self._changed()

    def clear_override(self, key: str) -> None:
        self._overrides.pop(key, None)
        self._override_descriptions.pop(key, None)
        self._override_formulas.pop(key, None)
        self._changed()

    # ---- reading ----------------------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        if key in self._groups:
            return self._groups[key]
        if key in ("IncludeBotsPlayers", "IncludeBotsInvoled") and "IncludeBots" in self._groups:
            return self._groups["IncludeBots"]
        if key in self._overrides:
            return self._overrides[key]
        if key in ("IncludeBotsPlayers", "IncludeBotsInvoled") and "IncludeBots" in self._overrides:
            return self._overrides["IncludeBots"]
        if key in self._defaults:
            return self._defaults[key]
        if key in self._game_defaults:
            return self._game_defaults[key]
        definition = self._definitions.get(key)
        if definition is not None:
            return definition.default_value
        return default

    def count(self):
        return len(self._definitions)

    def merged(self) -> dict[str, Any]:
        """Flat dict with every key and its effective value."""
        flat = {key: d.default_value for key, d in self._definitions.items()}
        flat.update(self._game_defaults)
        flat.update(self._defaults)
        flat.update(self._overrides)
        if "IncludeBots" in self._overrides:
            for key in ("IncludeBotsPlayers", "IncludeBotsInvoled"):
                if key not in self._overrides:
                    flat[key] = self._overrides["IncludeBots"]
        flat.update(self._groups)
        if "IncludeBots" in self._groups:
            for key in ("IncludeBotsPlayers", "IncludeBotsInvoled"):
                if key not in self._groups:
                    flat[key] = self._groups["IncludeBots"]
        return flat

    def base_value(self, key: str) -> Any:
        """The value of `key` without the config groups: what the server goes back to when they are off."""
        groups, self._groups = self._groups, {}
        try:
            return self.merged().get(key)
        finally:
            self._groups = groups

    def to_flat(self) -> dict[str, Any]:
        """Flat {"css_zescape.human_damage_points": 1}: what the handshake sends to the plugin."""
        return self.merged()

    def to_context(self) -> dict[str, Any]:
        """
        Nested {"css_zescape": {"human_damage_points": 1}}: what expressions read (`config.css_zescape.human_damage_points`).

        Built once and kept until a layer changes (#263): every event read it, and merging four layers and
        unflattening them on each one was paid for a value that changes when somebody edits the config. The dict
        is shared, so it is **read-only**: expressions only read it, and a caller that needs to change it copies it.
        """
        if self._context is None:
            self._context = unflatten_dict(self.merged())
        return self._context


def _formulas(formulas: Mapping[str, Any] | None, keys: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """The valid formulas of `keys` (one that is not a formula, or is broken, is a plain config key)."""
    out: dict[str, dict[str, str]] = {}
    for key, meta in (formulas or {}).items():
        if key not in keys:
            continue
        try:
            cleaned = clean_formula(meta)
        except ValueError:
            continue
        if cleaned:
            out[key] = cleaned
    return out
