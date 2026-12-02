"""
tools/version.py - the one PulseStats version, in every place that carries it.

    python tools/version.py            print it (and fail if the copies disagree)
    python tools/version.py 1.2.0      set it everywhere

The daemon (pulsestats/__init__.py), the website (web/package.json and its lock file) and the plugins
(sourcemod/scripting/include/pulsestats.inc, PULSESTATS_VERSION) share one version. Then commit and tag `v1.2.0`:
.github/workflows/release.yml builds and publishes the release.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# file -> (pattern with the version as group 2, how many times it must be there)
PLACES = {
    "pulsestats/__init__.py": (r'(__version__ = ")([^"]+)(")', 1),
    "web/package.json": (r'(\n  "version": ")([^"]+)(")', 1),
    "web/package-lock.json": (r'(\n  "version": "|"packages": \{\n    "": \{\n      "name": "[^"]+",\n      "version": ")([^"]+)(")', 2),
    "sourcemod/scripting/include/pulsestats.inc": (r'(#define PULSESTATS_VERSION ")([^"]+)(")', 1),
}


def versions() -> dict[str, list[str]]:
    return {name: [m.group(2) for m in re.finditer(pattern, (ROOT / name).read_text(encoding="utf-8"))]
            for name, (pattern, _) in PLACES.items()}


def main(argv: list[str]) -> int:
    if argv:
        new = argv[0].lstrip("v")
        if not re.fullmatch(r"\d+\.\d+\.\d+", new):
            print(f"not a version: {argv[0]} (X.Y.Z)", file=sys.stderr)
            return 2
        for name, (pattern, _) in PLACES.items():
            path = ROOT / name
            text = path.read_text(encoding="utf-8")
            path.write_text(re.sub(pattern, lambda m: m.group(1) + new + m.group(3), text), encoding="utf-8", newline="")
    found = versions()
    flat = {v for values in found.values() for v in values}
    wrong = [name for name, values in found.items() if len(values) != PLACES[name][1]]
    if len(flat) != 1 or wrong:
        print(f"the versions disagree: {found}", file=sys.stderr)
        return 1
    print(flat.pop())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
