"""
pulsestats/plugin_packages.py

The plugins of each game, as one download (plugin_packages.json): pulsestats_core, the game's own plugin(s) and
pulsestats_commands, zipped per game by tools/package_plugins.py and attached to every release as
`pulsestats-plugins-<key>.zip`. The whole set stays one zip too (`pulsestats-plugins-<version>.zip`).

The asset names carry no version, so `releases/latest/download/pulsestats-plugins-tf2.zip` is always the newest one;
a daemon links the one of its own version (`download_url`), the plugins and the daemon sharing one version.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG = Path(__file__).with_name("plugin_packages.json")


@lru_cache(maxsize=1)
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def packages() -> list[dict[str, Any]]:
    return list(catalog()["packages"])


def always() -> list[str]:
    """The plugins every game's download has: the core, and the player commands."""
    return list(catalog()["always"])


def plugins_of(package: dict[str, Any]) -> list[str]:
    """Every plugin of a game's download, in the order they are listed: the core first, the commands last."""
    first, *rest = always()
    return [first, *package["plugins"], *rest]


def asset_name(key: str) -> str:
    return f"pulsestats-plugins-{key}.zip"


def by_pack(pack: str | None) -> dict[str, Any] | None:
    """The download of the game a pack is for (`tf2.json` -> tf2), or None."""
    if not pack:
        return None
    name = Path(str(pack)).name
    if not name.endswith(".json"):
        name += ".json"
    return next((package for package in packages() if package["pack"] == name), None)


def by_key(key: str | None) -> dict[str, Any] | None:
    """A game's download by its key (`tf2`, `css_ze`...), which is also the short name most games are given."""
    return next((package for package in packages() if key and package["key"] == str(key).lower()), None)


def download_url(key: str, version: str, repository: str) -> str:
    """The game's zip of the release `version` (the plugins of the daemon that runs)."""
    return f"{repository.rstrip('/')}/releases/download/v{version}/{asset_name(key)}"


def describe(package: dict[str, Any], version: str, repository: str) -> dict[str, Any]:
    """What the panel shows to download it: its name, the file, the link, the plugins in it, what it also needs."""
    return {"key": package["key"], "name": package["name"], "file": asset_name(package["key"]),
            "url": download_url(package["key"], version, repository), "plugins": plugins_of(package),
            "pack": package["pack"], "requires": list(package.get("requires") or [])}
