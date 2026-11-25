"""
api/web/signature.py

A player's stats as one picture they can paste somewhere else (issue #238): a forum signature, a Steam profile,
a clan page.

**SVG and not PNG**, for three reasons. The daemon's dependencies deliberately stay small (mysql-connector,
fastapi, uvicorn, dotenv, geoip2) and rasterising would add Pillow to them for one endpoint; an SVG is text, so
it costs nothing to build and nothing to cache; and it stays sharp on a phone, where a 480px PNG of small type
is the one place a signature is actually unreadable. It is still an *image*: `<img src=".../signature.svg">`
works exactly the way a PNG would.

That last part is also the constraint everything here is shaped by. **An SVG loaded through `<img>` is sealed**:
the browser gives it no network and no script. So

  * the avatar is **embedded**, not linked. `<image href="https://avatars.steamstatic.com/...">` draws nothing
    at all in a sealed document, so the bytes come in as a `data:` URI (api/web/avatar_data.py) and the picture
    is part of the file. A player with no picture, or one that could not be read, keeps the initials on a
    tinted disc - the same fallback the panel's `Thumb` draws;
  * no web font - only families a machine already has, with a stack ending in a generic;
  * no CSS file - the handful of rules are inline;
  * and nothing is interactive, so the link belongs to whoever embeds it (`<a>` around the `<img>`).

**The card is as tall as what it carries** (#245). Four stats is one row and the 150 units every signature was
drawn at; the fifth starts a second row of four and the card grows, and `activity` adds a band of bars for the
player's last days. Nothing shrinks to fit: a figure is the same size on a card with sixteen stats as on one
with two, because the alternative is sixteen figures nobody can read. `card_height` is the one place that
arithmetic lives, and the panel's share card mirrors it so the `width`/`height` of a pasted snippet are the
real ones.

Everything that reaches the markup goes through `_text()`. A player's name is attacker-controlled - people set
it in-game - and this file writes XML that a browser renders, so a name containing `</text><script>` must come
out as characters and not as markup. There is no second line of defence here: escaping IS the defence.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

# The card, in user units. A forum signature lives in a column about 500px wide, so this is 480 - wide enough
# for four stats to keep their own space, narrow enough not to be rescaled by whatever embeds it.
WIDTH = 480
# What is above the stats: the avatar, the name, the server and the rank. Fixed, whatever the card carries.
HEADER = 76
# One row of stats, and the gap between two of them.
ROW_HEIGHT = 46
ROW_GAP = 6
# The footer line: the playtime on the left, "playing now" on the right.
FOOTER = 28
# The chart of their last days, when it is asked for.
ACTIVITY_HEIGHT = 44

# Columns per row. Four of 110 units each is the width a figure and its word can both be read at; a fifth in
# the same row would shrink every figure for everybody, so the FIFTH STAT STARTS A SECOND ROW instead and the
# card grows downwards (#245). That is the whole trick: the old limit of four was a limit of the *layout*,
# and once the layout can wrap there is no reason for the picker to stop at four.
COLUMNS = 4
# Where it does stop. Not "unlimited", because a card is a picture somebody pastes into a forum post and
# sixteen stats is already four rows and a card taller than it is wide; past that the thing being asked for is
# a profile page, which exists and is one click from the signature. Sixteen is also the point where the SVG
# stops being a few hundred bytes, which matters for something a busy thread requests once per reader.
MAX_STATS = 16


def rows_of(count: int) -> int:
    """How many rows `count` stats take, at COLUMNS per row."""
    return max(1, -(-min(count, MAX_STATS) // COLUMNS))


def card_height(stat_count: int, with_activity: bool = False) -> int:
    """
    The card's height for what it has to hold: the header, its rows of stats, the chart, the footer.

    One row and no chart is 150, which is what every signature pasted before #245 was drawn at - so a card
    that nobody has added a stat to is the same picture, to the pixel, as the one in the forum post.
    """
    rows = rows_of(stat_count)
    height = HEADER + rows * ROW_HEIGHT + (rows - 1) * ROW_GAP + FOOTER
    return height + (ACTIVITY_HEIGHT + ROW_GAP if with_activity else 0)


# The height of a card with the default four stats and no chart: what `width`/`height` in a pasted snippet
# say, and what the panel's preview reserves.
HEIGHT = card_height(COLUMNS)

THEMES: dict[str, dict[str, str]] = {
    # The panel's own tokens (web/src/styles.css), so a signature next to the site looks like it came from it.
    "dark": {
        "bg": "#141821",
        "panel": "#1b212c",
        "border": "#232936",
        "text": "#e6e9f0",
        "muted": "#99a1b3",
        "accent": "#4c8dff",
        "online": "#3fb950",
    },
    "light": {
        "bg": "#ffffff",
        "panel": "#f8fafc",
        "border": "#e2e6ee",
        "text": "#1f2430",
        "muted": "#5b6577",
        "accent": "#1f6feb",
        "online": "#1a7f37",
    },
}
DEFAULT_THEME = "dark"

# Only families a machine already has: a sealed SVG cannot fetch a web font, and a missing family silently
# becomes the browser's default serif, which is the one thing a signature must not be.
FONT = "DejaVu Sans, Segoe UI, Helvetica Neue, Arial, sans-serif"
FONT_MONO = "DejaVu Sans Mono, Consolas, Menlo, monospace"


def _text(value: Any) -> str:
    r"""
    One value as XML character data.

    The five XML entities, and then the C0 controls - a name with a raw \x0b in it is not invalid XML by
    accident, it is invalid XML that makes the whole document fail to parse, and a signature that renders as a
    broken-image icon for one player is a bug nobody will report.
    """
    text = "" if value is None else str(value)
    text = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "&apos;"))
    return "".join(character for character in text if character >= " " or character == " ")


def _clip(value: Any, limit: int) -> str:
    """
    `value`, shortened to `limit` characters, escaped.

    Shortened BEFORE escaping, so the limit counts characters a reader sees rather than the entities they
    expand into - and so a cut can never land in the middle of `&amp;` and emit `&am`.
    """
    text = "" if value is None else str(value)
    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return _text(text)


def format_number(value: Any) -> str:
    """
    A stat as a signature shows it: grouped thousands, and a short form past a million.

    `1,234` is read at a glance and `1234567` is not, so six figures and up become `1.2M`. A float keeps one
    decimal only when it has one to keep: a K/D of exactly 2 is "2", not "2.0".
    """
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if not isinstance(value, (int, float)):
        return str(value)
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if isinstance(value, float) and value != int(value):
        return f"{value:,.1f}"
    return f"{int(value):,}"


def format_duration(seconds: Any) -> str:
    """Playtime, in the two units that matter: `312h 40m`, or `18m` for somebody who just arrived."""
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        return "—"
    if total < 60:
        return f"{max(0, total)}s"
    hours, minutes = divmod(total // 60, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def tint_hue(name: str) -> int:
    """
    A stable hue for a name, so the disc behind somebody's initials is always the same colour for them.

    The panel's `tintHue` arithmetic, deliberately: the initials on a signature and the initials on the profile
    it links to are the same person, and two different colours would say they are not.
    """
    total = 0
    for character in name:
        total = (total * 31 + ord(character)) % 360
    return total


def initials(name: str) -> str:
    r"""
    Up to two characters of a name, letters and digits only.

    The panel's `Thumb` fallback, character for character (`[^\p{L}\p{N}]+` to spaces, trim, first two) and
    upper-cased the way its stylesheet upper-cases it, so the disc on a signature and the disc on the profile
    it links to show the same two letters.
    """
    cleaned = "".join(character if character.isalnum() else " " for character in name).strip()
    return cleaned[:2].upper() or "?"


def pick_theme(name: Any) -> dict[str, str]:
    return THEMES.get(str(name or "").lower(), THEMES[DEFAULT_THEME])


def _stat_columns(stats: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """
    (figure, label) per column, in the order the API gave them, capped at what fits.

    Both are RAW here and escaped where they are written. Escaping first would be a bug waiting to happen: the
    label is upper-cased on the way out, and `.upper()` over an escaped string turns `&amp;` into `&AMP;`,
    which is not an entity and takes the whole document with it.
    """
    return [(format_number(stat.get("value")), str(stat.get("display_name") or stat.get("stat_key") or ""))
            for stat in list(stats)[:MAX_STATS]]


def _activity_bars(activity: Sequence[Mapping[str, Any]], top: float,
                   palette: Mapping[str, str]) -> list[str]:
    """
    One bar per day of `activity`, scaled to its own busiest day (#245).

    Scaled to the player and not to some absolute number of hours: the question a signature answers with this
    is "do they still play here", and the shape of twenty minutes a night is the same shape as four hours a
    night. The busiest day's figure is written beside it, which is what makes the scale readable at all - a
    bar chart with no axis and no number is a decoration.

    A day with nothing played is drawn as a one-unit sliver in the muted colour rather than as nothing: a gap
    in a row of bars reads as "the chart is broken", and a flat line reads as "they were not there", which is
    what it means.
    """
    if not activity:
        return []

    top_y = top + 12                                     # under the little caption
    height = ACTIVITY_HEIGHT - 12
    span = (WIDTH - 32) / len(activity)
    width = max(2.0, span - 2)
    busiest = max((float(day.get("seconds") or 0) for day in activity), default=0.0) or 1.0

    parts = [
        f'<text x="16" y="{top + 8}" font-family="{FONT}" font-size="9" fill="{palette["muted"]}" '
        f'letter-spacing="0.06em">LAST {len(activity)} DAYS</text>',
        f'<text x="{WIDTH - 16}" y="{top + 8}" font-family="{FONT_MONO}" font-size="9" '
        f'fill="{palette["muted"]}" text-anchor="end">{_text(format_duration(busiest))} BEST DAY</text>',
    ]
    for index, day in enumerate(activity):
        seconds = max(0.0, float(day.get("seconds") or 0))
        bar = max(1.0, height * (seconds / busiest))
        colour = palette["accent"] if seconds > 0 else palette["border"]
        parts.append(
            f'<rect x="{16 + span * index:.1f}" y="{top_y + height - bar:.1f}" width="{width:.1f}" '
            f'height="{bar:.1f}" rx="1.5" fill="{colour}"/>'
        )
    return parts


def _disc(name: str, hue: int, avatar: str | None, palette: Mapping[str, str]) -> list[str]:
    """
    The round picture, or the initials on a tinted disc when there is none.

    The picture is clipped by a `<clipPath>` rather than drawn into a `<pattern>` fill: a clip is one element,
    needs no id arithmetic for the aspect ratio, and `preserveAspectRatio="xMidYMid slice"` is the SVG spelling
    of CSS `object-fit: cover` - which is what a square box for a square-ish avatar wants. The ring on top is
    what keeps a dark avatar from bleeding into a dark card.
    """
    if not (avatar or "").startswith("data:"):
        return [
            f'<circle cx="42" cy="44" r="22" fill="hsl({hue} 45% 28%)"/>',
            f'<text x="42" y="44" font-family="{FONT}" font-size="17" font-weight="700" fill="#ffffff" '
            f'text-anchor="middle" dominant-baseline="central">{_text(initials(name))}</text>',
        ]
    return [
        '<defs><clipPath id="ps-avatar"><circle cx="42" cy="44" r="22"/></clipPath></defs>',
        f'<image x="20" y="22" width="44" height="44" clip-path="url(#ps-avatar)" '
        f'preserveAspectRatio="xMidYMid slice" href="{_text(avatar)}"/>',
        f'<circle cx="42" cy="44" r="22" fill="none" stroke="{palette["border"]}"/>',
    ]


def render(
    *,
    name: str,
    server_name: str,
    stats: Iterable[Mapping[str, Any]],
    playtime_seconds: Any = None,
    rank: int | None = None,
    rank_label: str | None = None,
    online: bool = False,
    theme: Any = DEFAULT_THEME,
    avatar: str | None = None,
    activity: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """
    The card, as an SVG document.

    The layout is the one the panel's countdown cards use and for the same reason: the figure above, the word
    under it. Somebody glancing at a signature in a forum thread reads the numbers and checks the labels once.

    **The card is as tall as what it carries** (#245). Four stats is one row and the 150 units every signature
    was drawn at; the fifth starts a second row and the card grows, and `activity` adds a band of bars under
    the rows. Nothing is rescaled to fit - a figure is the same size on a card with sixteen stats as on one
    with two, because the alternative is sixteen figures nobody can read.

    `avatar` is a `data:` URI and nothing else. A remote URL would be accepted by the markup and then draw
    nothing, which is the worst of the three outcomes: no picture, no fallback, and no error either. Anything
    that is not a `data:` URI is therefore ignored in favour of the initials.
    """
    palette = pick_theme(theme)
    columns = _stat_columns(list(stats))
    days = list(activity or [])
    height = card_height(len(columns), bool(days))
    hue = tint_hue(name)
    safe_name = _clip(name, 22)
    # the width of ONE cell, the same on every row: a last row of two stats keeps the size of the four above
    # it and is centred, rather than becoming two half-card-wide columns that match nothing
    column_width = (WIDTH - 32) / max(1, min(COLUMNS, len(columns)))

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img" '
        f'aria-label="{safe_name} on {_clip(server_name, 40)}">',
        f'<rect width="{WIDTH}" height="{height}" rx="12" fill="{palette["bg"]}" '
        f'stroke="{palette["border"]}"/>',
        *_disc(name, hue, avatar, palette),
        f'<text x="76" y="38" font-family="{FONT}" font-size="19" font-weight="700" '
        f'fill="{palette["text"]}">{safe_name}</text>',
        f'<text x="76" y="57" font-family="{FONT}" font-size="11" '
        f'fill="{palette["muted"]}">{_clip(server_name, 34)}</text>',
    ]

    # the right-hand corner: the rank, or "online" for somebody playing right now. A hidden rank simply has
    # nothing here - the privacy flag means the position is not public, not that it should read as "unranked".
    if rank is not None:
        parts.append(
            f'<text x="{WIDTH - 16}" y="34" font-family="{FONT_MONO}" font-size="20" font-weight="700" '
            f'fill="{palette["accent"]}" text-anchor="end">#{_text(format_number(rank))}</text>'
        )
        if rank_label:
            parts.append(
                f'<text x="{WIDTH - 16}" y="50" font-family="{FONT}" font-size="10" '
                f'fill="{palette["muted"]}" text-anchor="end" letter-spacing="0.06em">'
                f'{_clip(rank_label.upper(), 16)}</text>'
            )
    if online:
        parts.append(f'<circle cx="{WIDTH - 16}" cy="{height - 14}" r="4" fill="{palette["online"]}"/>')
        parts.append(
            f'<text x="{WIDTH - 26}" y="{height - 10}" font-family="{FONT}" font-size="10" '
            f'fill="{palette["online"]}" text-anchor="end">PLAYING NOW</text>'
        )

    # The rows of stats. One panel per row, four cells in each, and a last row with fewer is centred over the
    # same cell width - so the figures of a card with six stats line up in two tidy blocks instead of being
    # stretched to the full width twice.
    for row_index in range(rows_of(len(columns))):
        row = columns[row_index * COLUMNS:(row_index + 1) * COLUMNS]
        if not row:
            break
        top = HEADER + row_index * (ROW_HEIGHT + ROW_GAP)
        band = column_width * len(row)
        left = 16 + ((WIDTH - 32) - band) / 2
        parts.append(
            f'<rect x="{left:.1f}" y="{top}" width="{band:.1f}" height="{ROW_HEIGHT}" rx="8" '
            f'fill="{palette["panel"]}" stroke="{palette["border"]}"/>'
        )
        for index, (figure, label) in enumerate(row):
            centre = left + column_width * (index + 0.5)
            parts.append(
                f'<text x="{centre:.1f}" y="{top + 20}" font-family="{FONT_MONO}" font-size="17" '
                f'font-weight="700" fill="{palette["text"]}" text-anchor="middle">{_text(figure)}</text>'
            )
            parts.append(
                f'<text x="{centre:.1f}" y="{top + 36}" font-family="{FONT}" font-size="9" '
                f'fill="{palette["muted"]}" text-anchor="middle" letter-spacing="0.06em">'
                f'{_clip(label.upper(), 11)}</text>'
            )
    if not columns:
        # the empty card still has its one band (rows_of(0) is 1), so this writes inside it
        parts.append(
            f'<rect x="16" y="{HEADER}" width="{WIDTH - 32}" height="{ROW_HEIGHT}" rx="8" '
            f'fill="{palette["panel"]}" stroke="{palette["border"]}"/>'
        )
        parts.append(
            f'<text x="{WIDTH / 2}" y="{HEADER + 28}" font-family="{FONT}" font-size="12" '
            f'fill="{palette["muted"]}" text-anchor="middle">No stats to show yet</text>'
        )

    # the chart of their last days, between the stats and the footer line
    if days:
        parts.extend(_activity_bars(
            days, HEADER + rows_of(len(columns)) * (ROW_HEIGHT + ROW_GAP), palette))

    if playtime_seconds is not None:
        parts.append(
            f'<text x="16" y="{height - 10}" font-family="{FONT}" font-size="10" fill="{palette["muted"]}">'
            f'{_text(format_duration(playtime_seconds))} played</text>'
        )
    parts.append("</svg>")
    return "".join(parts)
