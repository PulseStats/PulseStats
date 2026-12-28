"""
api/web/themes.py

Themes an operator imports (#229), on top of the ones the panel ships (#217).

A built-in theme is one block of CSS variables in web/src/styles.css (`[data-theme="<id>"]`). An imported one is
the same thing written by somebody else: a `.css` file whose `:root { --bg: ...; }` block sets the variables it
wants, plus - optionally - any other rule, for people who want to change more than colours. It is stored as the
text the operator gave (`Website.CustomThemes`), and served to every visitor compiled into one stylesheet,
`GET /api/website/themes.css`.

WHAT THE FILE MAY SAY. Everything a stylesheet may, scoped to the theme, minus what would let one operator's CSS
reach outside the site or run something:

  * no `@import`, and no `url()` to another host: a stylesheet that loads from elsewhere tells that host who reads
    the site, and CSS can read attribute values out of the page through the URLs it asks for. A path on this
    site (`/api/images/uploads/bg.png`, what the Website page's upload returns) and an inline `data:image/` are
    fine;
  * no `image-set()` or `src()` (they take a URL as a plain string), `expression()`, `javascript:`,
    `-moz-binding` or `behavior` (old browsers ran script through those), and no `<` at all: the text never goes
    into a `<style>` tag on the daemon's side, but the panel's preview puts it in one;
  * the checks run on the text with its CSS escapes decoded, so `\\75 rl(` is a `url(` like any other, and a url()
    target is read the way the browser's URL parser reads it (`_url_as_browsed`): `/\\host` and `/<tab>/host`
    are `//host` to a browser, so they are another site here too;
  * every ( [ and { is closed, in order: an unclosed `calc(` would make the browser read the rest of
    `themes.css` - the closing } and every theme after it - as part of one value.

HOW IT IS SCOPED. A theme `custom-ocean` compiles to:

    [data-theme="custom-ocean"][data-theme] { --bg: ...; }      <- its variables, wherever the theme is shown
    :root[data-theme="custom-ocean"] { <every other rule> }      <- the rest, only while the page is in it
    @keyframes / @font-face                                       <- the two at-rules that cannot be nested

The variables block matches the page (<html>) and the picker's chips, like a built-in theme's. The doubled
attribute is only there for its weight: the theme's base (`data-base-theme`, see styles.css) is a single
attribute too, and the imported variables have to win over it whichever stylesheet the browser read last.

The other rules are nested (CSS nesting) under the page's theme, so a `.card { ... }` in one theme does not leak
into another. A selector that names the page itself (`:root`, `html`) becomes `&`, which is that same element.

A variable the file does not set comes from its base theme: the panel puts `data-base-theme="<built-in>"` next
to `data-theme`, and every built-in block matches it. So a theme that only changes five colours still works,
and keeps working when a later panel adds a variable.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from pulsestats.api.web.schemas import WEBSITE_THEMES

SETTING_KEY = "Website.CustomThemes"

MAX_THEMES = 12
MAX_CSS_CHARS = 64 * 1024           # the four built-in blocks together are ~8 KB: 64 KB is a theme and a half
MAX_DEPTH = 32                      # brackets inside brackets: `_parse` and `_scope` call themselves for each block
MAX_VALUE_CHARS = 2048              # one variable's value; a data: picture is the long case
ID_PREFIX = "custom-"
ID_PATTERN = re.compile(r"^custom-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")

# selectors that mean "the page": their variables are the theme's, the rest of their declarations go on <html>
_ROOT_SELECTOR = re.compile(r'^(?::root|html|\[data-theme(?:[~|^$*]?=[^\]]*)?\])$', re.IGNORECASE)
# a selector that starts with the page and goes on (`html body`, `:root .card`): the page part becomes `&`
_ROOT_PREFIX = re.compile(r'^(?::root|html)(?![\w-])', re.IGNORECASE)
_CUSTOM_PROPERTY = re.compile(r"^--[A-Za-z0-9_-]+$")

# at-rules that may sit inside the theme's scope, and the two that cannot be nested so stay at the top level
_NESTED_AT_RULES = {"media", "supports", "container", "layer"}
_GLOBAL_AT_RULES = {"keyframes", "-webkit-keyframes", "font-face"}

_FORBIDDEN = (
    (re.compile(r"@import\b"), "@import loads another stylesheet: put its rules in this file instead"),
    (re.compile(r"\bexpression\s*\("), "expression() is script, not style"),
    (re.compile(r"javascript\s*:"), "javascript: is not allowed"),
    (re.compile(r"vbscript\s*:"), "vbscript: is not allowed"),
    (re.compile(r"-moz-binding\b"), "-moz-binding is not allowed"),
    (re.compile(r"\bbehavior\s*:"), "behavior is not allowed"),
    (re.compile(r"\bimage-set\s*\("), "image-set() takes URLs as plain strings: use url() with a path on this site"),
    (re.compile(r"(?<![\w-])src\s*\("), "src() takes a URL as a plain string: use url() with a path on this site"),
    (re.compile(r"<"), "'<' is not allowed in a theme (it could close the <style> tag the preview puts it in)"),
)
# Read in one pass over the line, whatever it holds: the spaces after the target belong to it (two \s* in a row try
# every way to share them), and a bare target stops at a ( or a quote, which a browser refuses there anyway.
_URL = re.compile(r"\burl\s*\(\s*(?:(?:\"([^\"]*)\"|'([^']*)'|([^)(\s\"']+))\s*)?\)", re.IGNORECASE)
_URL_OPEN = re.compile(r"\burl\s*\(", re.IGNORECASE)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
_DATA_IMAGE = re.compile(r"^data:image/(?:png|jpeg|gif|webp|avif|svg\+xml)[;,]", re.IGNORECASE)
_ESCAPE = re.compile(r"\\([0-9a-fA-F]{1,6})[ \t\n\r\f]?|\\(.)", re.DOTALL)
# what the WHATWG URL parser drops before it reads anything: C0 controls and spaces at either end, and a tab or a
# newline anywhere (so "/\t/host" is "//host")
_URL_IGNORED = re.compile(r"^[\x00-\x20]+|[\x00-\x20]+$|[\t\n\r]")
_CLOSERS = {")": "(", "]": "[", "}": "{"}


class ThemeError(ValueError):
    """What is wrong with an imported file, in words an operator can act on (with a line when there is one)."""


@dataclass
class _Node:
    """One piece of a block: a declaration or a statement (`text`), or a rule with its own block (`children`)."""
    text: str
    line: int
    children: list[_Node] | None = None

    @property
    def is_block(self) -> bool:
        return self.children is not None


@dataclass
class CompiledTheme:
    variables: dict[str, str] = field(default_factory=dict)
    scoped: list[str] = field(default_factory=list)       # rules nested under the page's theme
    global_rules: list[str] = field(default_factory=list)  # @keyframes, @font-face


# ---- reading the file ------------------------------------------------------------------------------------

def _without_comments(css: str) -> str:
    """The text with its comments blanked (newlines kept, so line numbers still match). Strings are left alone."""
    out: list[str] = []
    index, quote = 0, ""
    while index < len(css):
        character = css[index]
        if quote:
            out.append(character)
            if character == "\\" and index + 1 < len(css):
                out.append(css[index + 1])
                index += 2
                continue
            if character == quote or character == "\n":
                quote = ""
            index += 1
            continue
        if character in "\"'":
            quote = character
        elif character == "/" and css.startswith("*", index + 1):
            end = css.find("*/", index + 2)
            if end == -1:
                raise ThemeError(f"Line {css.count(chr(10), 0, index) + 1}: a comment is never closed (missing */)")
            out.append(" " + "\n" * css.count("\n", index, end + 2))
            index = end + 2
            continue
        out.append(character)
        index += 1
    return "".join(out)


def _decoded(css: str) -> str:
    """The text with its CSS escapes turned into the characters they stand for, lowercase: what the checks read."""
    def replace(match: re.Match) -> str:
        if match.group(1):
            code = int(match.group(1), 16)
            return chr(code) if 0 < code <= 0x10FFFF else "�"
        return match.group(2)
    return _ESCAPE.sub(replace, css).lower()


def _url_as_browsed(target: str) -> str:
    """A url() target as the browser's URL parser sees it: what it ignores dropped, and a \\ read as a / (on http and
    https, the only schemes a relative URL here can inherit, the parser treats both the same)."""
    return _URL_IGNORED.sub("", target).replace("\\", "/")


def _check_safe(css: str) -> None:
    """Refuse what would reach outside the site or run something (see the module's docstring)."""
    for raw_line_number, raw_line in enumerate(css.split("\n"), start=1):
        line = _decoded(raw_line)
        for pattern, reason in _FORBIDDEN:
            if pattern.search(line):
                raise ThemeError(f"Line {raw_line_number}: {reason}")
        opened = len(_URL_OPEN.findall(line))
        found = _URL.findall(line)
        if opened != len(found):
            raise ThemeError(f"Line {raw_line_number}: a url() this check cannot read; write it as url(\"/path\")")
        for groups in found:
            target = _url_as_browsed(next((part for part in groups if part), ""))
            if _DATA_IMAGE.match(target):
                continue
            if target.startswith("//") or _SCHEME.match(target):
                raise ThemeError(
                    f"Line {raw_line_number}: url({target[:60]}) points at another site. Upload the picture on the "
                    "Website page and use its path (/api/images/uploads/...), or inline it as data:image/..."
                )


def _check_balanced(source: _Source) -> None:
    """
    Refuse a ( [ or { that is never closed, or closed by the wrong bracket. The browser's tokenizer reads up to
    the matching ) whatever is in between, so `calc(1px + 2px; }` would swallow the rest of themes.css, and
    `_parse` and `_matching_brace` would disagree about where a block ends. Strings and escapes are skipped,
    as the browser does. Too many of them inside each other are refused too.
    """
    css, opened = source.css, []
    index = 0
    while index < len(css):
        character = css[index]
        if character == "\\":
            index += 2
            continue
        if character in "\"'":
            index = _string_end(source, index)
            continue
        if character in "([{":
            opened.append((character, index))
            if len(opened) > MAX_DEPTH:
                raise ThemeError(f"Line {source.line(index)}: more than {MAX_DEPTH} brackets inside each other")
        elif character in _CLOSERS:
            if not opened:
                raise ThemeError(f"Line {source.line(index)}: a {character} that closes nothing")
            bracket, where = opened.pop()
            if bracket != _CLOSERS[character]:
                raise ThemeError(f"Line {source.line(where)}: a {bracket} is never closed (found {character} on "
                                 f"line {source.line(index)} first)")
        index += 1
    if opened:
        bracket, where = opened[-1]
        raise ThemeError(f"Line {source.line(where)}: a {bracket} is never closed")


class _Source:
    """The text being parsed, and the line any index of it is on (for the errors)."""

    def __init__(self, css: str):
        self.css = css
        self._line_starts = [0] + [index + 1 for index, character in enumerate(css) if character == "\n"]

    def line(self, index: int) -> int:
        return bisect.bisect_right(self._line_starts, index)

    def first_line(self, start: int, end: int) -> int:
        """The line of the first character that is not white space in css[start:end]."""
        text = self.css[start:end]
        return self.line(start + len(text) - len(text.lstrip()))


def _parse(source: _Source, start: int = 0, end: int | None = None) -> list[_Node]:
    """
    One level of blocks and declarations. Strings and parentheses are skipped over, so a `;` inside
    `url(data:...;base64,...)` or a `}` inside `content: "}"` is not mistaken for the end of anything.
    """
    css = source.css
    end = len(css) if end is None else end
    nodes: list[_Node] = []
    buffer_start, index, depth = start, start, 0
    while index < end:
        character = css[index]
        if character == "\\":
            index += 2                      # an escaped character is never a bracket or a separator
            continue
        if character in "\"'":
            index = _string_end(source, index)
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and character == ";":
            text = css[buffer_start:index].strip()
            if text:
                nodes.append(_Node(text, source.first_line(buffer_start, index)))
            buffer_start = index + 1
        elif depth == 0 and character == "{":
            prelude = css[buffer_start:index].strip()
            if not prelude:
                raise ThemeError(f"Line {source.line(index)}: a block with no selector before its {{")
            close = _matching_brace(source, index)
            nodes.append(_Node(prelude, source.first_line(buffer_start, index), _parse(source, index + 1, close)))
            index = buffer_start = close + 1
            continue
        elif depth == 0 and character == "}":
            raise ThemeError(f"Line {source.line(index)}: a }} that closes nothing")
        index += 1
    text = css[buffer_start:end].strip()
    if text:
        nodes.append(_Node(text, source.first_line(buffer_start, end)))
    return nodes


def _string_end(source: _Source, index: int) -> int:
    """The index just after the string that starts at `index`. A string ends on its line, as in CSS."""
    css, quote = source.css, source.css[index]
    position = index + 1
    while position < len(css):
        character = css[position]
        if character == "\\":
            position += 2
            continue
        if character == quote:
            return position + 1
        if character == "\n":
            break
        position += 1
    raise ThemeError(f"Line {source.line(index)}: a string is never closed")


def _matching_brace(source: _Source, index: int) -> int:
    """The index of the } that closes the { at `index`. Braces inside ( ) are skipped, as `_parse` skips them."""
    css, depth, parens, position = source.css, 0, 0, index
    while position < len(css):
        character = css[position]
        if character == "\\":
            position += 2
            continue
        if character in "\"'":
            position = _string_end(source, position)
            continue
        if character == "(":
            parens += 1
        elif character == ")":
            parens = max(0, parens - 1)
        elif parens == 0 and character == "{":
            depth += 1
        elif parens == 0 and character == "}":
            depth -= 1
            if depth == 0:
                return position
        position += 1
    raise ThemeError(f"Line {source.line(index)}: a {{ is never closed (missing }})")


def _split_selectors(prelude: str) -> list[str]:
    parts, depth, current = [], 0, []
    for character in prelude:
        if character in "([":
            depth += 1
        elif character in ")]":
            depth -= 1
        if character == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(character)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _at_rule_name(prelude: str) -> str | None:
    match = re.match(r"@([\w-]+)", prelude)
    return match.group(1).lower() if match else None


# ---- writing it back, scoped ---------------------------------------------------------------------------

def _scoped_selector(selector: str) -> str:
    """`html body` -> `& body`; `.card` stays `.card` (nesting puts the theme in front of it)."""
    if _ROOT_SELECTOR.match(selector):
        return "&"
    return _ROOT_PREFIX.sub("&", selector, count=1)


def _render(nodes: list[_Node], indent: str = "  ") -> str:
    lines = []
    for node in nodes:
        if node.is_block:
            inner = _render(node.children or [], indent + "  ")
            lines.append(f"{indent}{node.text} {{\n{inner}{indent}}}\n")
        else:
            lines.append(f"{indent}{node.text};\n")
    return "".join(lines)


def _scope(nodes: list[_Node]) -> list[_Node]:
    """Rewrite the selectors of a scoped block (recursively through @media and nested rules)."""
    out = []
    for node in nodes:
        if not node.is_block:
            out.append(node)
            continue
        name = _at_rule_name(node.text)
        if name is not None:
            if name not in _NESTED_AT_RULES:
                raise ThemeError(f"Line {node.line}: @{name} cannot be used inside a rule")
            out.append(_Node(node.text, node.line, _scope(node.children or [])))
            continue
        selectors = ", ".join(_scoped_selector(selector) for selector in _split_selectors(node.text))
        out.append(_Node(selectors, node.line, _scope(node.children or [])))
    return out


def _declaration(node: _Node) -> tuple[str, str]:
    name, colon, value = node.text.partition(":")
    if not colon or not name.strip() or not value.strip():
        raise ThemeError(f"Line {node.line}: '{node.text[:60]}' is not a declaration (name: value)")
    return name.strip(), " ".join(value.split())


def compile_theme(css: str) -> CompiledTheme:
    """
    Read an imported file: its variables, the rules scoped to the theme, and the global at-rules. Raises
    ThemeError, with the line, for anything the module's docstring says a theme may not do.
    """
    if len(css) > MAX_CSS_CHARS:
        raise ThemeError(f"The file is {len(css) // 1024} KB; a theme may be {MAX_CSS_CHARS // 1024} KB at most")
    if "\x00" in css:
        raise ThemeError("The file is not text")
    text = _without_comments(css)
    _check_safe(text)
    source = _Source(text)
    _check_balanced(source)

    compiled = CompiledTheme()
    page_declarations: list[_Node] = []
    scoped: list[_Node] = []
    for node in _parse(source):
        name = _at_rule_name(node.text)
        if not node.is_block:
            if name == "charset":
                continue                    # meaningless once the file is part of another stylesheet
            if name is not None:
                raise ThemeError(f"Line {node.line}: @{name} is not allowed in a theme")
            raise ThemeError(f"Line {node.line}: '{node.text[:60]}' is outside any rule; put it in :root {{ ... }}")
        if name is not None:
            if name in _GLOBAL_AT_RULES:
                compiled.global_rules.append(f"{node.text} {{\n{_render(node.children or [])}}}\n")
            elif name in _NESTED_AT_RULES:
                scoped.extend(_scope([node]))
            else:
                raise ThemeError(f"Line {node.line}: @{name} is not allowed in a theme")
            continue
        selectors = _split_selectors(node.text)
        if selectors and all(_ROOT_SELECTOR.match(selector) for selector in selectors):
            # the page itself: its custom properties are the theme's variables, the rest applies to <html>
            for child in node.children or []:
                if child.is_block:
                    scoped.extend(_scope([_Node("&", child.line, [child])]))
                    continue
                prop, value = _declaration(child)
                if _CUSTOM_PROPERTY.match(prop):
                    if len(value) > MAX_VALUE_CHARS:
                        raise ThemeError(f"Line {child.line}: {prop} is longer than {MAX_VALUE_CHARS} characters")
                    compiled.variables[prop] = value
                else:
                    page_declarations.append(child)
            continue
        scoped.extend(_scope([node]))

    if page_declarations:
        scoped.insert(0, _Node("&", page_declarations[0].line, page_declarations))
    compiled.scoped = [_render([node]) for node in scoped]
    if not compiled.variables and not compiled.scoped and not compiled.global_rules:
        raise ThemeError("The file sets nothing: a theme is a :root { --bg: ...; } block, see the starter file")
    return compiled


def stylesheet(theme_id: str, label: str, compiled: CompiledTheme) -> str:
    """One theme's part of `themes.css`."""
    safe_label = label.replace("*/", "* /")
    parts = [f"/* {safe_label} */\n"]
    if compiled.variables:
        body = "".join(f"  {name}: {value};\n" for name, value in compiled.variables.items())
        parts.append(f'[data-theme="{theme_id}"][data-theme] {{\n{body}}}\n')
    if compiled.scoped:
        parts.append(f':root[data-theme="{theme_id}"] {{\n{"".join(compiled.scoped)}}}\n')
    parts.extend(compiled.global_rules)
    return "".join(parts)


# ---- the stored list -----------------------------------------------------------------------------------

def stored_themes(value: Any) -> list[dict[str, Any]]:
    """`Website.CustomThemes` as a list of well-formed entries; anything a hand edit broke is left out."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    themes = []
    for entry in value:
        if (isinstance(entry, dict) and isinstance(entry.get("id"), str) and ID_PATTERN.match(entry["id"])
                and isinstance(entry.get("css"), str)):
            themes.append({
                "id": entry["id"],
                "label": str(entry.get("label") or entry["id"]),
                "base": entry.get("base") if entry.get("base") in WEBSITE_THEMES else "dark",
                "description": str(entry.get("description") or ""),
                "css": entry["css"],
                "updated_at": entry.get("updated_at"),
            })
    return themes


def summary(theme: dict[str, Any]) -> dict[str, Any]:
    """What every visitor is told about a theme: enough to list it, not its source."""
    return {key: theme[key] for key in ("id", "label", "base", "description")}


def version(themes: list[dict[str, Any]]) -> str:
    """Changes whenever any theme does: the panel re-downloads themes.css when it differs from its cached copy."""
    if not themes:
        return ""
    digest = hashlib.sha256(json.dumps(themes, sort_keys=True, default=str).encode()).hexdigest()
    return digest[:16]


def full_stylesheet(themes: list[dict[str, Any]]) -> str:
    """
    Every imported theme, compiled. A stored theme that no longer compiles (a row edited by hand, or a check
    tightened since) is left out with a comment rather than taking the others down with it.
    """
    parts = ["/* PulseStats: the themes imported on the Website page (#229). Generated, do not edit. */\n"]
    for theme in themes:
        try:
            parts.append(stylesheet(theme["id"], theme["label"], compile_theme(theme["css"])))
        except ThemeError as error:
            parts.append(f"/* {theme['id']} skipped: {str(error).replace('*/', '* /')} */\n")
    return "".join(parts)


def new_id(label: str, taken: set[str]) -> str:
    """`custom-<the label, slugged>`, with a number when that is taken."""
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:30].strip("-") or "theme"
    candidate = f"{ID_PREFIX}{slug}"
    number = 2
    while candidate in taken:
        candidate = f"{ID_PREFIX}{slug}-{number}"
        number += 1
    return candidate
