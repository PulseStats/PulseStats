"""
The game packs as the tests see them (#146): every file of games/, loaded the way the daemon gets it, and a server
running one of them.

A test about "the packs" goes through `ALL_PACKS` instead of naming css_default / css_ze / css_zombie, so a pack
added to games/ is tested the day it is added. What one pack promises - the plugins it is the schema of, and what
its rules do with a game - is in that pack's own `tests` section (docs/guides/game-packs.md: "A pack's own tests"), read by
tests/test_pack_scenarios.py and tests/test_plugin_contract.py.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pulsestats.core.Config import Config
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from pulsestats.utils.packfile import read_pack
from tests.MemoryRepository import MemoryRepository

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / "games"
ALL_PACKS: list[Path] = sorted(GAMES.glob("*.json"))


def load_pack(name: str | Path) -> dict[str, Any]:
    """A pack of games/ by file name (or path), parsed."""
    path = name if isinstance(name, Path) else GAMES / name
    return read_pack(path)


def pack_tests(pack: dict[str, Any]) -> dict[str, Any]:
    """The pack's `tests` section, or an empty one."""
    tests = pack.get("tests")
    return tests if isinstance(tests, dict) else {}


def plugin_packs() -> dict[str, tuple[str, ...]]:
    """
    plugin file -> the packs it can be run with, its own pack first (#225).

    Read from the packs: `tests.plugins` names the plugins a pack is THE schema of, `tests.shared_plugins` the
    ones it serves as well (pulsestats_zombie is the zombie half of a ZE server). Before, this was a dict in
    test_plugin_contract.py that every new pack had to be added to by hand.
    """
    own: dict[str, list[str]] = {}
    shared: dict[str, list[str]] = {}
    for path in ALL_PACKS:
        tests = pack_tests(load_pack(path))
        for plugin in tests.get("plugins") or []:
            own.setdefault(plugin, []).append(path.name)
        for plugin in tests.get("shared_plugins") or []:
            shared.setdefault(plugin, []).append(path.name)
    return {plugin: tuple(own.get(plugin, [])) + tuple(shared.get(plugin, []))
            for plugin in sorted(set(own) | set(shared))}


async def start_pack_server(pack: dict[str, Any], config: dict[str, Any] | None = None,
                            repo: MemoryRepository | None = None,
                            with_pack_config: bool = True) -> tuple[PulseStatsHandler, MemoryRepository]:
    """
    A daemon on a free port with server 1 running `pack`, as a clone of the defaults gives it: the pack's
    server_config (plus `config` on top; only `config` without `with_pack_config`) as the server's config rows,
    its period types and awards, its schema, and the entities it seeds (the hitgroups are not auto_create). The
    caller shuts the handler down.
    """
    repo = repo or MemoryRepository()
    repo.server_config[1] = {**((pack.get("server_config") or {}) if with_pack_config else {}), **(config or {})}
    if with_pack_config:
        from pulsestats.server.ServerConfig import pack_meta
        repo.server_config_formulas[1] = {key: meta for key, meta in pack_meta(pack).items()
                                          if key in repo.server_config[1]}
    for row in pack.get("period_types", []):
        repo.period_types.append({"server_id": 1, "open_event": None, "close_event": None, "scope_role": None,
                                  "interval_days": None, "is_active": True, "level": None, **row})
    for row in pack.get("awards", []):
        repo.award_defs.append({"server_id": 1, "description": None, "sort_order": "desc", "min_value": 0,
                                "top_n": 1, "scope_target": "", "is_active": True, "image": None,
                                "entity_type_code": row["entity_type"],
                                **{k: v for k, v in row.items() if k != "entity_type"}})
    handler = PulseStatsHandler(Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}}),
                                repository=repo)
    await handler.start()
    for server in handler.server_manager.servers.values():
        await server.apply_schema_bundle(pack)
        entity_manager = server.entity_manager
        for item in pack.get("entities", []):
            await entity_manager.declare_entity(entity_manager.get_entity_type(code=item["entity_type"]),
                                                item["target_name"])
    return handler, repo
