"""
server/ServerConfig.py

Per-server settings (Disable, MinPlayers, IncludeBots and any game-specific section such as
`css_zescape`). They are used by the daemon AND exposed to rule expressions as `config.*`, e.g.
    "then": "config.css_zescape.zombie_infect_points_normal"
so you tune point values per server without touching the stat definitions.

Fixed: `ServerConfigDefinition.__init__` had no colon/body (SyntaxError), ServerManager's
`set_server_config(id)` was missing `self`, and `manage_server_config_registry` had an empty body.

Layers, strongest first (the answer to "where does this value come from?"):
    1. overrides      rows of `pulsestats_servers_config` (set from your panel, JSON typed)
    2. defaults       config.json -> "ServerConfig_Default"
    3. definitions    defaults a game-server plugin registered with {"method":"register","register":{"type":"config",...}}
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping

from pulsestats.utils.common import flatten_dict, is_identifier, unflatten_dict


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
        self._overrides: dict[str, Any] = {}

    @staticmethod
    def valid_key(key: Any) -> bool:
        return isinstance(key, str) and 0 < len(key) <= 128 and all(is_identifier(p) for p in key.split("."))

    # ---- registry (plugin) -----------------------------------------------------------------
    def add_definition(self, key: str, default_value: Any, description: str | None = None) -> ServerConfigDefinition:
        if not self.valid_key(key):
            raise ValueError(f"Invalid config key {key!r} (use dotted identifiers like 'section.key')")
        if not isinstance(default_value, (str, int, float, bool)):
            raise ValueError(f"Config '{key}' default must be a string, number or boolean")
        definition = ServerConfigDefinition(key, default_value, description)
        self._definitions[key] = definition
        return definition

    # ---- overrides (database) ------------------------------------------------------------------
    def set_overrides(self, overrides: Mapping[str, Any]) -> None:
        self._overrides = {k: v for k, v in overrides.items() if self.valid_key(k)}

    def set_override(self, key: str, value: Any) -> None:
        if not self.valid_key(key):
            raise ValueError(f"Invalid config key {key!r}")
        self._overrides[key] = value

    def clear_override(self, key: str) -> None:
        self._overrides.pop(key, None)

    # ---- reading ----------------------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        if key in self._overrides:
            return self._overrides[key]
        if key in self._defaults:
            return self._defaults[key]
        definition = self._definitions.get(key)
        if definition is not None:
            return definition.default_value
        return default

    def count(self):
        return len(self._definitions)

    def merged(self) -> dict[str, Any]:
        """Flat dict with every key and its effective value."""
        flat = {key: d.default_value for key, d in self._definitions.items()}
        flat.update(self._defaults)
        flat.update(self._overrides)
        return flat

    def to_flat(self) -> dict[str, Any]:
        """Flat {"css_zescape.human_damage_points": 1}: what the handshake sends to the plugin."""
        return self.merged()

    def to_context(self) -> dict[str, Any]:
        """
        Nested {"css_zescape": {"human_damage_points": 1}}: what expressions read (`config.css_zescape.human_damage_points`).
        [FIX] this returned the FLAT dict, so every `config.section.key` expression failed.
        """
        return unflatten_dict(self.merged())
