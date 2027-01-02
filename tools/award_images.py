#!/usr/bin/env python3
"""
The pictures of the awards the packs give: pulsestats_images/awards/<award_key>.svg, one medal per award.

    python tools/award_images.py            draw them again, and name them in games/*.json where an award has none
    python tools/award_images.py --check    say what is missing or out of date (exit 1)

A medal says three things: the FRAME is how long it took (a map's has laurels, a day's is a plain round medal, a week's
is a crowned star, a round's a shield), the COLOUR is what kind of thing it is for (a rifle, a blade, healing, a shame),
and the SYMBOL is the thing itself, with the weapon's name on a ribbon.

Two files hold what is drawn: award_images/awards.json, award key -> [symbol, colour, ribbon], and
award_images/icons.json, the symbols. They are from https://game-icons.net (CC BY 3.0, see pulsestats_images/README.md):
a new one is its path there, 512 x 512. To draw a new award, add its line and run this.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pulsestats.utils.packfile import read_pack                                      # noqa: E402

GAMES = ROOT / "games"
OUT = ROOT / "pulsestats_images" / "awards"
DATA = Path(__file__).resolve().parent / "award_images"
URL = "/api/images/awards/{key}.svg"

# the disc behind the symbol: its light, its colour, its shade
COLOURS = {
    "rifle": ("#6ea8ff", "#2459c9", "#0e2a6e"), "sniper": ("#5eead4", "#0f8a7e", "#064741"),
    "pistol": ("#fcd34d", "#c77a08", "#6b3a04"), "smg": ("#c4a4ff", "#7036dd", "#351172"),
    "shotgun": ("#fdba74", "#cf5410", "#6e2606"), "heavy": ("#fca5a5", "#b82020", "#5c0c0c"),
    "blade": ("#cbd5e1", "#52627a", "#1f2a3b"), "axe": ("#fda4af", "#a81c44", "#530a20"),
    "blunt": ("#e7c8a0", "#8d5a28", "#452708"), "fist": ("#fecaa0", "#b4552b", "#58230d"),
    "bow": ("#a7f3a0", "#2a8a3a", "#0e4419"), "boom": ("#ffc27a", "#dd4a12", "#6f1d04"),
    "fire": ("#ffe07a", "#f07810", "#8c2605"), "tox": ("#d9f99d", "#5d9211", "#29470a"),
    "heal": ("#a7f3d0", "#0b9a66", "#044a32"), "energy": ("#a5f3fc", "#0a8fb8", "#063f58"),
    "build": ("#bcd3ea", "#3b6a94", "#162f47"), "beast": ("#e3e29a", "#7b7a1d", "#3a390a"),
    "glory": ("#ffe58a", "#c98a06", "#694203"), "gold": ("#fff3b0", "#e0a80c", "#835a02"),
    "red": ("#ff9a9a", "#cc1f2f", "#630713"), "team": ("#93c5fd", "#2f5fd0", "#14296b"),
    "shame": ("#c9ccd6", "#5b606e", "#272a33"), "time": ("#ddd0ff", "#5b4bc4", "#271c68"),
    "map": ("#9ff0d8", "#14806a", "#073e34"),
}
GOLD = '<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff3bf"/>' \
       '<stop offset=".35" stop-color="#f3c13a"/><stop offset=".62" stop-color="#b97a0c"/>' \
       '<stop offset="1" stop-color="#ffe187"/></linearGradient>'

_LEAF = '<path d="M0 0C-9-3-12-11-9-18-1-15 3-8 0 0Z"/>'


def _laurels() -> str:
    """Two branches around the medal, what is won on a map."""
    left = "".join(
        f'<g transform="rotate({angle} 64 62) translate(64 {62 + 55}) rotate({tilt}) scale(.95)">{_LEAF}</g>'
        for angle, tilt in ((22, 62), (40, 60), (58, 58), (76, 56), (94, 54), (112, 52), (130, 50)))
    return f'<g fill="url(#g)" stroke="#6b4304" stroke-width=".8">{left}' \
           f'<g transform="translate(128 0) scale(-1 1)">{left}</g></g>'


def _star(points: int, outer: float, inner: float, cx: float = 64, cy: float = 64) -> str:
    from math import cos, pi, sin
    out = []
    for index in range(points * 2):
        radius, angle = (outer if index % 2 == 0 else inner), pi * index / points - pi / 2
        out.append(f"{cx + radius * cos(angle):.1f} {cy + radius * sin(angle):.1f}")
    return f'<path d="M{"L".join(out)}Z"/>'


def _frame(kind: str) -> tuple[str, str, float, float]:
    """(behind the disc, the disc, its centre's y, its radius) of a kind of period."""
    edge = 'fill="url(#g)" stroke="#6b4304" stroke-width="1.2" stroke-linejoin="round"'
    if kind == "week":
        crown = '<path d="M46 19 43 3l11 7L64 0l10 10 11-7-3 16Z"/>'
        return f'<g {edge}>{_star(16, 61, 52, 64, 67)}{crown}</g>', "circle", 67, 45
    if kind == "map":
        return f'{_laurels()}<circle cx="64" cy="60" r="47" {edge}/>', "circle", 60, 42
    if kind == "round":
        return f'<path d="M64 3 115 17V62C115 92 94 113 64 125 34 113 13 92 13 62V17Z" {edge}/>', "shield", 61, 44
    return f'<circle cx="64" cy="64" r="59" {edge}/>' \
           f'<circle cx="64" cy="64" r="55.5" fill="none" stroke="#7a4e06" stroke-width="1.6" stroke-dasharray="1.5 4.31"/>', \
           "circle", 64, 51


def draw(key: str, name: str, kind: str, symbol: str, colour: str, ribbon: str, icons: dict[str, str]) -> str:
    light, middle, dark = COLOURS[colour]
    frame, shape, cy, radius = _frame(kind)
    disc = (f'<circle cx="64" cy="{cy}" r="{radius}" fill="url(#d)" stroke="#000" stroke-opacity=".45" stroke-width="2"/>'
            if shape == "circle" else
            '<path d="M64 11 107 23V62C107 88 89 106 64 117 39 106 21 88 21 62V23Z" fill="url(#d)" stroke="#000" '
            'stroke-opacity=".45" stroke-width="2"/>')
    gloss = f'<ellipse cx="64" cy="{cy - radius * .46:.1f}" rx="{radius * .74:.1f}" ry="{radius * .42:.1f}" fill="url(#s)"/>'
    # a symbol over a ribbon stands a little higher and smaller than one alone
    size = radius * (1.18 if ribbon else 1.4)
    top = cy - size / 2 - (radius * .17 if ribbon else 0)
    at = f"translate({64 - size / 2:.1f} {top:.1f}) scale({size / 512:.4f})"
    mark = (f'<g transform="translate(0 2)" opacity=".5"><g transform="{at}">{icons[symbol]}</g></g>'
            f'<g transform="{at}" fill="url(#m)">{icons[symbol]}</g>')
    banner = ""
    if ribbon:
        y = cy + radius * .42
        # squeezed only when it is too long for the ribbon: a font is as wide as it is drawn
        long = ' textLength="90" lengthAdjust="spacingAndGlyphs"' if len(ribbon) > 9 else ""
        banner = (f'<path d="M6 {y + 6:.1f}H24V{y + 26:.1f}H6L13 {y + 16:.1f}ZM122 {y + 6:.1f}H104V{y + 26:.1f}H122L115 {y + 16:.1f}Z" '
                  f'fill="{dark}" stroke="#000" stroke-opacity=".4"/>'
                  f'<rect x="13" y="{y:.1f}" width="102" height="21" rx="2.5" fill="url(#r)" stroke="#6b4304" stroke-width="1"/>'
                  f'<text x="64" y="{y + 15.4:.1f}" text-anchor="middle"{long} '
                  f'font-family="Arial,Helvetica,sans-serif" font-weight="700" font-size="13.5" fill="#2a1a02">'
                  f'{escape(ribbon)}</text>')
    title = escape(name)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="{title}"><title>{title}</title>'
            f'<desc>Symbol: {symbol}, game-icons.net, CC BY 3.0</desc><defs>{GOLD}'
            f'<radialGradient id="d" cx=".42" cy=".3" r=".85"><stop offset="0" stop-color="{light}"/>'
            f'<stop offset=".42" stop-color="{middle}"/><stop offset="1" stop-color="{dark}"/></radialGradient>'
            f'<linearGradient id="m" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/>'
            f'<stop offset="1" stop-color="#dfe5f0"/></linearGradient>'
            f'<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".38"/>'
            f'<stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
            f'<linearGradient id="r" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff0b8"/>'
            f'<stop offset="1" stop-color="#e2ab2b"/></linearGradient></defs>'
            f'{frame}{disc}{gloss}{mark}{banner}</svg>\n')


def pictures() -> tuple[dict[str, str], list[str]]:
    """(file name -> its svg, the awards nothing says how to draw) of every pack's awards."""
    drawn = json.loads((DATA / "awards.json").read_text(encoding="utf-8"))
    icons = json.loads((DATA / "icons.json").read_text(encoding="utf-8"))
    files: dict[str, str] = {}
    missing = []
    for path in sorted(GAMES.glob("*.json")):
        for award in read_pack(path).get("awards") or []:
            key = award["award_key"]
            if f"{key}.svg" in files:
                continue
            if key not in drawn:
                missing.append(f"{path.stem}: {key}")
                continue
            symbol, colour, *ribbon = drawn[key]
            files[f"{key}.svg"] = draw(key, award["display_name"], award["period_kind"], symbol, colour,
                                       ribbon[0] if ribbon else "", icons)
    return files, missing


_KEY = re.compile(r'^(?P<lead>[ \t]*|.*?[{,][ \t]*)"award_key": "(?P<key>[^"]+)",?', re.M)


def name_in_pack(text: str, pack: dict) -> str:
    """The pack's text with an `image` after the key of every award that is its own and has none."""
    own = {award["award_key"] for award in pack.get("awards") or [] if "display_name" in award and "image" not in award}
    start = text.find('"awards": [', text.find('"period_types"') if '"period_types"' in text else 0)
    if not own or start < 0:
        return text

    def add(match: re.Match[str]) -> str:
        if match["key"] not in own:
            return match[0]
        own.discard(match["key"])
        image = f'"image": "{URL.format(key=match["key"])}",'
        line = match[0] if match[0].endswith(",") else match[0] + ","
        return f'{line}\n{match["lead"]}{image}' if not match["lead"].strip() else f"{line} {image}"

    return text[:start] + _KEY.sub(add, text[start:])


def main() -> int:
    parser = argparse.ArgumentParser(description="Draw the pictures of the packs' awards.")
    parser.add_argument("--check", action="store_true", help="only say what is missing or out of date (exit 1)")
    check = parser.parse_args().check
    files, problems = pictures()
    problems = [f"nothing says how to draw {one} (tools/award_images/awards.json)" for one in problems]
    OUT.mkdir(parents=True, exist_ok=True)
    for name, svg in files.items():
        path = OUT / name
        if path.exists() and path.read_text(encoding="utf-8") == svg:
            continue
        if check:
            problems.append(f"{path.relative_to(ROOT)} is out of date")
        else:
            path.write_text(svg, encoding="utf-8", newline="\n")
    for path in OUT.glob("*.svg"):
        if path.name not in files:
            if check:
                problems.append(f"{path.relative_to(ROOT)} is no award's")
            else:
                path.unlink()
    for path in sorted(GAMES.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        named = name_in_pack(text, json.loads(text))
        if named != text:
            if check:
                problems.append(f"games/{path.name} has awards without a picture")
            else:
                path.write_text(named, encoding="utf-8", newline="\n")
    print("\n".join(problems) or f"{len(files)} award pictures")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
