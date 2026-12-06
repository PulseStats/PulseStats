"""
Copy the game pictures of HLstatsX:CE (web/hlstatsimg/games) into pulsestats_images/games/, one folder per game.

    git clone --depth 1 https://github.com/NomisCZ/hlstatsx-community-edition.git
    python pulsestats_images/tools/import_hlstats_images.py hlstatsx-community-edition/web/hlstatsimg

For every game PulseStats has a pack for, it copies what a pack's entity types can name:

    games/<game>/weapons/<name>.png   the kill icons, keyed like the pack's weapon entities
    games/<game>/maps/<name>.jpg      map screenshots, keyed by map name
    games/<game>/roles/<name>.png     the classes / characters
    games/<game>/game.png             the game's icon

Names are made what a pack's target names are: lower case, without the "#" in front of some files, and without
GoldenEye: Source's "#ge_" and Insurgency's "weapon_". Everything is converted to one format per kind (PNG for icons, JPEG for screenshots), because a
type's default image is one pattern (`/api/images/games/tf2/weapons/{target_name_lower}.png`) and cannot guess an
extension. Left 4 Dead 2 also gets the Left 4 Dead pictures it has none of its own for (its pack extends l4d's).

Needs Pillow. Run it again after the source changes: it overwrites what it wrote and leaves the rest alone.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from PIL import Image

# pulsestats folder -> HLstatsX:CE folder (and the extra folders it falls back to, in order)
GAMES: dict[str, tuple[str, ...]] = {
    "aoc": ("aoc",), "bg2": ("bg2",), "csgo": ("csgo",), "csp": ("csp",), "css": ("css",),
    "dinodday": ("dinodday",), "dods": ("dods",), "dystopia": ("dystopia",), "ff": ("ff",), "fof": ("fof",),
    "ges": ("ges",), "hidden": ("hidden",), "hl2ctf": ("hl2ctf", "hl2mp"), "hl2mp": ("hl2mp",),
    "insmod": ("insmod",), "l4d": ("l4d",), "l4d2": ("l4d2", "l4d"), "nd": ("nd",), "nts": ("nts",),
    "pvkii": ("pvkii",), "sgtls": ("sgtls",), "tf2": ("tf",), "zps": ("zps",),
}
KINDS = {"weapons": "png", "roles": "png", "maps": "jpg"}
# what some games' file names have in front of the target names their packs use
PREFIXES: dict[str, tuple[str, ...]] = {"ges": ("#ge_",), "insmod": ("weapon_",)}
SUFFIXES = {".png", ".gif", ".jpg", ".jpeg"}


def key_of(path: Path, game: str) -> str:
    name = path.stem.lower().strip()
    for prefix in (*PREFIXES.get(game, ()), "#"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name


def convert(source: Path, target: Path, fmt: str) -> None:
    with Image.open(source) as image:
        image.load()
        if fmt == "jpg":
            if image.mode in ("RGBA", "LA", "P"):
                image = image.convert("RGBA")
                background = Image.new("RGB", image.size, (0, 0, 0))
                background.paste(image, mask=image.getchannel("A"))
                image = background
            image.convert("RGB").save(target, "JPEG", quality=88, optimize=True)
        else:
            image.convert("RGBA").save(target, "PNG", optimize=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("hlstatsimg", type=Path, help="HLstatsX:CE's web/hlstatsimg folder")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "games")
    args = parser.parse_args()
    source_games = args.hlstatsimg / "games"
    if not source_games.is_dir():
        print(f"{source_games} is not a folder", file=sys.stderr)
        return 1

    for game, sources in GAMES.items():
        written: dict[str, int] = {}
        for kind, fmt in KINDS.items():
            seen: set[str] = set()
            for source in sources:
                folder = source_games / source / kind
                if not folder.is_dir():
                    continue
                for path in sorted(folder.iterdir()):
                    if path.suffix.lower() not in SUFFIXES:
                        continue
                    key = key_of(path, source)
                    if key in seen:
                        continue            # the game's own picture wins over the one it falls back to
                    seen.add(key)
                    target = args.out / game / kind / f"{key}.{fmt}"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    convert(path, target, fmt)
            written[kind] = len(seen)
        icon = source_games / sources[0] / "game.png"
        if icon.is_file():
            (args.out / game).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(icon, args.out / game / "game.png")
        print(game, written, "icon" if icon.is_file() else "no icon")
    return 0


if __name__ == "__main__":
    sys.exit(main())
