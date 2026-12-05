"""
One zip of plugins per game, for a release (.github/workflows/release.yml):

    python tools/package_plugins.py <folder of the built .smx> <output folder>

Each game of pulsestats/plugin_packages.json gets `pulsestats-plugins-<key>.zip`: pulsestats_core, the game's own
plugin(s) and pulsestats_commands under `addons/sourcemod/plugins/`, the way they are copied onto a game server, and a
README.txt saying which pack to load and what else the game server needs. A plugin the catalog names that was not
built fails the run: a game's download is never missing its plugin.
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulsestats import REPOSITORY_URL  # noqa: E402
from pulsestats import plugin_packages  # noqa: E402

DOCS = "https://pulsestats.github.io/PulseStats-docs"


def readme(package: dict) -> str:
    plugins = plugin_packages.plugins_of(package)
    lines = [
        f"PulseStats plugins for {package['name']}",
        "",
        "1. Copy the addons folder onto the game server (it merges with the one that is there):",
        *[f"     addons/sourcemod/plugins/{name}.smx" for name in plugins],
        "   pulsestats_commands (!stats, !rank, !top...) is optional: delete it if you do not want the commands.",
        "2. It also needs SourceMod 1.12 or newer and the socket extension:",
        "     https://github.com/srcdslab/sm-ext-socket/releases (the build for your SourceMod version)",
        *[f"   and {requirement}" for requirement in package.get("requires") or []],
        "3. Change the map once, then set the daemon's address and the server's token in",
        "   cfg/sourcemod/pulsestats_core.cfg (sm_pulsestats_host, sm_pulsestats_port, sm_pulsestats_token).",
        f"4. On the website, load the pack {package['pack']} into the server: pick it as Game pack when you add",
        "   the server, or later with Load a pack on the server's page.",
        "",
        f"Install for your game: {DOCS}/game-servers/install-by-game/",
        f"Source: {REPOSITORY_URL}",
        "",
    ]
    return "\r\n".join(lines)         # read on Windows game servers as often as on Linux ones


def build(smx_dir: Path, out_dir: Path) -> list[Path]:
    missing = sorted({name for package in plugin_packages.packages() for name in plugin_packages.plugins_of(package)
                      if not (smx_dir / f"{name}.smx").is_file()})
    if missing:
        raise SystemExit(f"not built: {', '.join(missing)} (in {smx_dir})")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for package in plugin_packages.packages():
        path = out_dir / plugin_packages.asset_name(package["key"])
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in plugin_packages.plugins_of(package):
                archive.write(smx_dir / f"{name}.smx", f"addons/sourcemod/plugins/{name}.smx")
            archive.writestr("README.txt", readme(package))
        written.append(path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("smx_dir", type=Path, help="the compiled plugins (the sourcemod.yml artifact)")
    parser.add_argument("out_dir", type=Path, help="where the zips go (the release's dist/)")
    args = parser.parse_args()
    for path in build(args.smx_dir, args.out_dir):
        print(path)


if __name__ == "__main__":
    main()
