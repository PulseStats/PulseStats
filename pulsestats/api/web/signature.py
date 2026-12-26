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

# The card with the player's favourites (their team, weapon, map...) on it is wider: the stats are a list on the left,
# a label and its figure on a line, and the favourites a panel of pictures on the right.
WIDE = 680
FAVOURITES_WIDTH = 236
LIST_ROW = 24                                # one stat of the list
FAVOURITE_ROW = 40                           # one favourite: its picture, what it is and its name
MAX_FAVOURITES = 6
ONE_COLUMN = 6                               # more stats than this are listed in two columns


def list_rows(stat_count: int) -> int:
    """How many lines the list of a wide card has: two columns of them past ONE_COLUMN stats."""
    count = min(stat_count, MAX_STATS)
    return max(1, count if count <= ONE_COLUMN else -(-count // 2))


def wide_body(stat_count: int, favourites: int) -> int:
    """The height of a wide card's two panels: what the longer of them needs."""
    return max(list_rows(stat_count) * LIST_ROW, min(favourites, MAX_FAVOURITES) * FAVOURITE_ROW) + 12


def rows_of(count: int) -> int:
    """How many rows `count` stats take, at COLUMNS per row."""
    return max(1, -(-min(count, MAX_STATS) // COLUMNS))


def card_height(stat_count: int, with_activity: bool = False, favourites: int = 0) -> int:
    """
    The card's height for what it has to hold: the header, its rows of stats, the chart, the footer.

    One row and no chart is 150, which is what every signature pasted before #245 was drawn at - so a card
    that nobody has added a stat to is the same picture, to the pixel, as the one in the forum post.
    """
    rows = rows_of(stat_count)
    height = HEADER + FOOTER + (wide_body(stat_count, favourites) if favourites
                                else rows * ROW_HEIGHT + (rows - 1) * ROW_GAP)
    return height + (ACTIVITY_HEIGHT + ROW_GAP if with_activity else 0)


# The height of a card with the default four stats and no chart: what `width`/`height` in a pasted snippet
# say, and what the panel's preview reserves.
HEIGHT = card_height(COLUMNS)

THEMES: dict[str, dict[str, str]] = {
    # The website's own themes (web/src/site/themes.ts, their tokens in web/src/styles.css), so a signature pasted
    # next to the site, or chosen to match it, is drawn in the same colours. `glow` is the second colour of the
    # card's light and of its bars; `track` the empty part of a bar.
    "pulse": {"bg": "#070b17", "bg2": "#111a36", "panel": "#0c1326", "border": "#1c2747", "text": "#e6edff",
              "muted": "#96a5c9", "accent": "#9085e9", "glow": "#22d3ee", "track": "#1c2747",
              "online": "#34d399", "warn": "#fbbf24", "danger": "#fb7185"},
    "aurora": {"bg": "#0a0614", "bg2": "#1d1038", "panel": "#140d2c", "border": "#2b2252", "text": "#f1edff",
               "muted": "#ada6d6", "accent": "#9085e9", "glow": "#ff4d8d", "track": "#2b2252",
               "online": "#34d399", "warn": "#fbbf24", "danger": "#ff4d8d"},
    "dark": {"bg": "#141821", "bg2": "#1b2232", "panel": "#1b212c", "border": "#232936", "text": "#e6e9f0",
             "muted": "#99a1b3", "accent": "#4c8dff", "glow": "#7aa7ff", "track": "#232936",
             "online": "#3fb950", "warn": "#d29922", "danger": "#f85149"},
    "light": {"bg": "#ffffff", "bg2": "#eef3fb", "panel": "#f8fafc", "border": "#e2e6ee", "text": "#1f2430",
              "muted": "#5b6577", "accent": "#1f6feb", "glow": "#54aeff", "track": "#e2e6ee",
              "online": "#1a7f37", "warn": "#9a6700", "danger": "#cf222e"},
    "nebula": {"bg": "#0c0a1c", "bg2": "#1e1740", "panel": "#15122b", "border": "#29244a", "text": "#ece9fc",
               "muted": "#a59fc9", "accent": "#a78bfa", "glow": "#f472b6", "track": "#29244a",
               "online": "#34d399", "warn": "#fbbf24", "danger": "#fb7185"},
    "sandstone": {"bg": "#fffcf6", "bg2": "#f3ede2", "panel": "#fbf6ec", "border": "#e6dccb", "text": "#2a2118",
                  "muted": "#6b5c4b", "accent": "#b0441c", "glow": "#d97706", "track": "#e6dccb",
                  "online": "#2d6a2f", "warn": "#8f5a00", "danger": "#b42318"},
    "armory": {"bg": "#11161b", "bg2": "#1d2630", "panel": "#182029", "border": "#2a3542", "text": "#e3e7eb",
               "muted": "#9aa7b4", "accent": "#e2aa4e", "glow": "#f08a3c", "track": "#2a3542",
               "online": "#5ccf86", "warn": "#f08a3c", "danger": "#ff7a6b"},
    "horizon": {"bg": "#0b0f17", "bg2": "#18213a", "panel": "#121826", "border": "#222b3d", "text": "#eef1f8",
                "muted": "#9ca7bf", "accent": "#93a4ff", "glow": "#4ade80", "track": "#222b3d",
                "online": "#4ade80", "warn": "#fbbf24", "danger": "#fb7185"},
}
# what each is called in the panel's picker, in the website's order
THEME_LABELS = {"pulse": "Pulse", "aurora": "Aurora", "dark": "Dark", "light": "Light", "nebula": "Nebula",
                "sandstone": "Sandstone", "armory": "Armory", "horizon": "Horizon"}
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
    return [(str(stat["figure"]) if stat.get("figure") is not None else format_number(stat.get("value")),
             str(stat.get("display_name") or stat.get("stat_key") or ""))
            for stat in list(stats)[:MAX_STATS]]


def _bar_colour(stat: Mapping[str, Any], palette: Mapping[str, str]) -> str:
    """
    A cell's bar in the colour the Players ranking draws it: under the bar's `low` percentage red, under its `high`
    yellow, else the accent (api/web/bars.py public_spec).
    """
    percent = float(stat.get("bar") or 0)
    low, high = stat.get("bar_low"), stat.get("bar_high")
    if isinstance(low, (int, float)) and percent < low:
        return palette["danger"]
    if isinstance(high, (int, float)) and percent < high:
        return palette["warn"]
    return "url(#ps-bar)"


def _activity_bars(activity: Sequence[Mapping[str, Any]], top: float,
                   palette: Mapping[str, str], card_width: int = WIDTH) -> list[str]:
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
    span = (card_width - 32) / len(activity)
    width = max(2.0, span - 2)
    busiest = max((float(day.get("seconds") or 0) for day in activity), default=0.0) or 1.0

    parts = [
        f'<text x="16" y="{top + 8}" font-family="{FONT}" font-size="9" fill="{palette["muted"]}" '
        f'letter-spacing="0.06em">LAST {len(activity)} DAYS</text>',
        f'<text x="{card_width - 16}" y="{top + 8}" font-family="{FONT_MONO}" font-size="9" '
        f'fill="{palette["muted"]}" text-anchor="end">{_text(format_duration(busiest))} BEST DAY</text>',
    ]
    for index, day in enumerate(activity):
        seconds = max(0.0, float(day.get("seconds") or 0))
        bar = max(1.0, height * (seconds / busiest))
        colour = "url(#ps-day)" if seconds > 0 else palette["track"]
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
            '<circle cx="42" cy="44" r="23" fill="none" stroke="url(#ps-ring)" stroke-width="2"/>',
            f'<circle cx="42" cy="44" r="21" fill="hsl({hue} 45% 28%)"/>',
            f'<text x="42" y="44" font-family="{FONT}" font-size="17" font-weight="700" fill="#ffffff" '
            f'text-anchor="middle" dominant-baseline="central">{_text(initials(name))}</text>',
        ]
    return [
        '<defs><clipPath id="ps-avatar"><circle cx="42" cy="44" r="22"/></clipPath></defs>',
        f'<image x="20" y="22" width="44" height="44" clip-path="url(#ps-avatar)" '
        f'preserveAspectRatio="xMidYMid slice" href="{_text(avatar)}"/>',
        '<circle cx="42" cy="44" r="23" fill="none" stroke="url(#ps-ring)" stroke-width="2"/>',
    ]


def _panel(x: float, top: float, width: float, height: float, palette: Mapping[str, str]) -> str:
    return (f'<rect x="{x:.1f}" y="{top}" width="{width:.1f}" height="{height}" rx="10" '
            f'fill="{palette["panel"]}" fill-opacity="0.85" stroke="{palette["border"]}"/>')


def _stat_list(cells: Sequence[Mapping[str, Any]], columns: Sequence[tuple[str, str]], top: int, width: int, height: int,
               palette: Mapping[str, str]) -> list[str]:
    """
    The stats of a wide card as a list, the label on the left and its figure on the right: one column of up to
    ONE_COLUMN, else two. The lines share the panel's height, so a short list is not a clump at its top. A stat with a
    bar draws it under its line.
    """
    parts = [_panel(16, top, width, height, palette)]
    if not columns:
        return [*parts, f'<text x="{16 + width / 2}" y="{top + height / 2 + 4}" font-family="{FONT}" font-size="12" '
                        f'fill="{palette["muted"]}" text-anchor="middle">No stats to show yet</text>']
    lines = list_rows(len(columns))
    split = 1 if len(columns) <= ONE_COLUMN else 2
    line_height = (height - 12) / lines
    column_width = (width - 24 - (split - 1) * 24) / split
    for index, (figure, label) in enumerate(columns):
        column, line = divmod(index, lines)
        left = 28 + column * (column_width + 24)
        right, base = left + column_width, top + 6 + line_height * line
        middle = base + line_height / 2
        # the figure is whole, always: the label gives way to it
        room = int((column_width - 9.2 * len(figure) - 10) / 7.2)
        parts.append(
            f'<text x="{left:.1f}" y="{middle + 3.5:.1f}" font-family="{FONT}" font-size="10" '
            f'fill="{palette["muted"]}" letter-spacing="0.05em">{_clip(label.upper(), max(4, room))}</text>')
        parts.append(
            f'<text x="{right:.1f}" y="{middle + 5:.1f}" font-family="{FONT_MONO}" font-size="15" font-weight="700" '
            f'fill="{palette["text"]}" text-anchor="end">{_text(figure)}</text>')
        bar = cells[index].get("bar")
        with_bar = isinstance(bar, (int, float)) and not isinstance(bar, bool)
        if with_bar or line < lines - 1:
            y, thick = base + line_height - 2, 2 if with_bar else 1
            parts.append(f'<rect x="{left:.1f}" y="{y:.1f}" width="{column_width:.1f}" height="{thick}" rx="1" '
                         f'fill="{palette["track"]}"/>')
            if with_bar and float(bar) > 0:
                filled = min(100.0, float(bar)) / 100 * column_width
                parts.append(f'<rect x="{left:.1f}" y="{y:.1f}" width="{max(2.0, filled):.1f}" height="{thick}" rx="1" '
                             f'fill="{_bar_colour(cells[index], palette)}"/>')
    return parts


def _favourite_list(favourites: Sequence[Mapping[str, Any]], top: int, height: int, palette: Mapping[str, str]) -> list[str]:
    """
    The player's favourites, a line each: its picture (embedded, like the avatar), what it is ("FAVOURITE MAP") and its
    name. One with no picture, or whose picture could not be read, has its initials on a tinted square.
    """
    left = WIDE - 16 - FAVOURITES_WIDTH
    parts = [_panel(left, top, FAVOURITES_WIDTH, height, palette)]
    line_height = (height - 12) / max(1, len(favourites))
    for index, favourite in enumerate(favourites):
        name = str(favourite.get("name") or "")
        x, y = left + 10, top + 6 + line_height * index + (line_height - 32) / 2
        image = str(favourite.get("image") or "")
        if image.startswith("data:"):
            fit = "slice" if favourite.get("image_fit") == "cover" else "meet"
            parts.append(f'<rect x="{x}" y="{y:.1f}" width="46" height="32" rx="6" fill="{palette["track"]}"/>')
            parts.append(f'<clipPath id="ps-fav-{index}"><rect x="{x}" y="{y:.1f}" width="46" height="32" rx="6"/></clipPath>')
            parts.append(f'<image x="{x}" y="{y:.1f}" width="46" height="32" clip-path="url(#ps-fav-{index})" '
                         f'preserveAspectRatio="xMidYMid {fit}" href="{_text(image)}"/>')
        else:
            parts.append(f'<rect x="{x}" y="{y:.1f}" width="46" height="32" rx="6" fill="hsl({tint_hue(name)} 45% 28%)"/>')
            parts.append(f'<text x="{x + 23}" y="{y + 16:.1f}" font-family="{FONT}" font-size="12" font-weight="700" '
                         f'fill="#ffffff" text-anchor="middle" dominant-baseline="central">{_text(initials(name))}</text>')
        parts.append(f'<text x="{x + 56}" y="{y + 12:.1f}" font-family="{FONT}" font-size="8.5" fill="{palette["muted"]}" '
                     f'letter-spacing="0.06em">{_clip(str(favourite.get("label") or "").upper(), 24)}</text>')
        parts.append(f'<text x="{x + 56}" y="{y + 27:.1f}" font-family="{FONT}" font-size="13" font-weight="700" '
                     f'fill="{palette["text"]}">{_clip(name, 20)}</text>')
    return parts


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
    favourites: Sequence[Mapping[str, Any]] | None = None,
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

    `favourites` ({"label", "name", "image", "image_fit"}, the image a `data:` URI too) makes it the wide card: the stats
    as a list on the left and the favourites on the right. Without one it is the card every signature has been.
    """
    palette = pick_theme(theme)
    cells = list(stats)[:MAX_STATS]
    columns = _stat_columns(cells)
    days = list(activity or [])
    liked = list(favourites or [])[:MAX_FAVOURITES]
    width_ = WIDE if liked else WIDTH
    height = card_height(len(columns), bool(days), len(liked))
    hue = tint_hue(name)
    safe_name = _clip(name, 22)
    # the width of ONE cell, the same on every row: a last row of two stats keeps the size of the four above
    # it and is centred, rather than becoming two half-card-wide columns that match nothing
    column_width = (width_ - 32) / max(1, min(COLUMNS, len(columns)))
    gap = 6

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_}" height="{height}" '
        f'viewBox="0 0 {width_} {height}" role="img" '
        f'aria-label="{safe_name} on {_clip(server_name, 40)}">',
        # the theme's colours as gradients: the card's light, the stripe, the avatar's ring, the bars
        '<defs>'
        f'<linearGradient id="ps-bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{palette["bg"]}"/><stop offset="1" stop-color="{palette["bg2"]}"/>'
        '</linearGradient>'
        f'<radialGradient id="ps-light" cx="1" cy="0" r="0.9">'
        f'<stop offset="0" stop-color="{palette["accent"]}" stop-opacity="0.28"/>'
        f'<stop offset="1" stop-color="{palette["accent"]}" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="ps-ring" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{palette["accent"]}"/><stop offset="1" stop-color="{palette["glow"]}"/>'
        '</linearGradient>'
        f'<linearGradient id="ps-bar" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{palette["accent"]}"/><stop offset="1" stop-color="{palette["glow"]}"/>'
        '</linearGradient>'
        f'<linearGradient id="ps-day" x1="0" y1="1" x2="0" y2="0">'
        f'<stop offset="0" stop-color="{palette["accent"]}"/><stop offset="1" stop-color="{palette["glow"]}"/>'
        '</linearGradient>'
        f'<clipPath id="ps-card"><rect width="{width_}" height="{height}" rx="14"/></clipPath>'
        '</defs>',
        '<g clip-path="url(#ps-card)">',
        f'<rect width="{width_}" height="{height}" fill="url(#ps-bg)"/>',
        f'<rect width="{width_}" height="{height}" fill="url(#ps-light)"/>',
        f'<rect width="4" height="{height}" fill="url(#ps-ring)"/>',
        '</g>',
        f'<rect x="0.5" y="0.5" width="{width_ - 1}" height="{height - 1}" rx="14" fill="none" '
        f'stroke="{palette["border"]}"/>',
        *_disc(name, hue, avatar, palette),
        f'<text x="76" y="38" font-family="{FONT}" font-size="19" font-weight="700" '
        f'fill="{palette["text"]}">{safe_name}</text>',
        f'<text x="76" y="57" font-family="{FONT}" font-size="11" '
        f'fill="{palette["muted"]}">{_clip(server_name, 56 if liked else 34)}</text>',
    ]

    # the right-hand corner: the rank in a badge. A hidden rank simply has nothing here - the privacy flag means
    # the position is not public, not that it should read as "unranked".
    if rank is not None:
        figure = f"#{format_number(rank)}"
        badge = max(46, 14 + 12 * len(figure))
        parts.append(
            f'<rect x="{width_ - 16 - badge}" y="16" width="{badge}" height="28" rx="14" '
            f'fill="{palette["accent"]}" fill-opacity="0.16" stroke="{palette["accent"]}" stroke-opacity="0.45"/>'
        )
        parts.append(
            f'<text x="{width_ - 16 - badge / 2:.1f}" y="35" font-family="{FONT_MONO}" font-size="17" '
            f'font-weight="700" fill="{palette["accent"]}" text-anchor="middle">{_text(figure)}</text>'
        )
        if rank_label:
            parts.append(
                f'<text x="{width_ - 16 - badge / 2:.1f}" y="58" font-family="{FONT}" font-size="9" '
                f'fill="{palette["muted"]}" text-anchor="middle" letter-spacing="0.08em">'
                f'{_clip(rank_label.upper(), 16)}</text>'
            )
    if online:
        parts.append(f'<circle cx="{width_ - 16}" cy="{height - 14}" r="4" fill="{palette["online"]}"/>')
        parts.append(
            f'<text x="{width_ - 26}" y="{height - 10}" font-family="{FONT}" font-size="10" '
            f'fill="{palette["online"]}" text-anchor="end">PLAYING NOW</text>'
        )

    # The rows of stats: a tile per stat, four to a row, and a last row with fewer centred over the same cell
    # width. A stat with a bar (the one its column has in the Players ranking) draws it along the tile's foot.
    body = wide_body(len(columns), len(liked)) if liked else 0
    if liked:
        parts.extend(_stat_list(cells, columns, HEADER, WIDE - 32 - 8 - FAVOURITES_WIDTH, body, palette))
        parts.extend(_favourite_list(liked, HEADER, body, palette))
    for row_index in range(0 if liked else rows_of(len(columns))):
        row = columns[row_index * COLUMNS:(row_index + 1) * COLUMNS]
        if not row:
            break
        top = HEADER + row_index * (ROW_HEIGHT + ROW_GAP)
        band = column_width * len(row)
        left = 16 + ((width_ - 32) - band) / 2
        for index, (figure, label) in enumerate(row):
            cell = cells[row_index * COLUMNS + index]
            x = left + column_width * index + (gap / 2 if len(row) > 1 else 0)
            width = column_width - (gap if len(row) > 1 else 0)
            centre = x + width / 2
            parts.append(
                f'<rect x="{x:.1f}" y="{top}" width="{width:.1f}" height="{ROW_HEIGHT}" rx="9" '
                f'fill="{palette["panel"]}" fill-opacity="0.85" stroke="{palette["border"]}"/>'
            )
            parts.append(
                f'<text x="{centre:.1f}" y="{top + 20}" font-family="{FONT_MONO}" font-size="17" '
                f'font-weight="700" fill="{palette["text"]}" text-anchor="middle">{_text(figure)}</text>'
            )
            parts.append(
                f'<text x="{centre:.1f}" y="{top + 33}" font-family="{FONT}" font-size="9" '
                f'fill="{palette["muted"]}" text-anchor="middle" letter-spacing="0.06em">'
                f'{_clip(label.upper(), 13)}</text>'
            )
            bar = cell.get("bar") if isinstance(cell, Mapping) else None
            if isinstance(bar, (int, float)) and not isinstance(bar, bool):
                track = width - 20
                filled = max(0.0, min(100.0, float(bar))) / 100 * track
                parts.append(
                    f'<rect x="{x + 10:.1f}" y="{top + 38}" width="{track:.1f}" height="4" rx="2" '
                    f'fill="{palette["track"]}"/>'
                )
                if filled > 0:
                    parts.append(
                        f'<rect x="{x + 10:.1f}" y="{top + 38}" width="{max(2.0, filled):.1f}" height="4" rx="2" '
                        f'fill="{_bar_colour(cell, palette)}"/>'
                    )
    if not columns and not liked:
        # the empty card still has its one band (rows_of(0) is 1), so this writes inside it
        parts.append(
            f'<rect x="16" y="{HEADER}" width="{width_ - 32}" height="{ROW_HEIGHT}" rx="9" '
            f'fill="{palette["panel"]}" stroke="{palette["border"]}"/>'
        )
        parts.append(
            f'<text x="{width_ / 2}" y="{HEADER + 28}" font-family="{FONT}" font-size="12" '
            f'fill="{palette["muted"]}" text-anchor="middle">No stats to show yet</text>'
        )

    # the chart of their last days, between the stats and the footer line
    if days:
        parts.extend(_activity_bars(
            days, HEADER + (body + ROW_GAP if liked else rows_of(len(columns)) * (ROW_HEIGHT + ROW_GAP)), palette, width_))

    if playtime_seconds is not None:
        parts.append(
            f'<text x="16" y="{height - 10}" font-family="{FONT}" font-size="10" fill="{palette["muted"]}">'
            f'{_text(format_duration(playtime_seconds))} played</text>'
        )
    parts.append("</svg>")
    return "".join(parts)
