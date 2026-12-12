"""
The panel's stylesheet has to parse (issue #194).

`web/src/styles.css` is one hand-written file that every page reads, and a lost `}` in it does not fail a
build: `npm run build` prints a warning and ships. What the browser does instead is read every rule after the
missing brace as *nested inside* the rule that stayed open - which in plain CSS is nothing at all. So one
dropped character silently switched off a hundred and thirty lines of styling across two pages, which is what
#194 ("the components and elements of periods page look like their css had something wrong on them") was.

Two faults are worth a test here, both of them the kind a merge makes:

* braces that do not balance - the above;
* a comment that is never closed, which eats whatever follows it, and the opposite (a comment body left behind
  when its `/*` was overwritten, which is the other half of what actually happened: the text became
  declarations of the rule above and the `*/` ended a comment nothing had started).

This is a structural check, not a linter: it says the file parses, not that the rules are good.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

STYLESHEET = Path(__file__).resolve().parent.parent / "web" / "src" / "styles.css"


def strip_comments(text: str) -> tuple[str, int | None]:
    """The CSS without its comments, and the line a comment was left open on (None when they all closed)."""
    out, index, line = [], 0, 1
    while index < len(text):
        character = text[index]
        if character == "/" and text[index + 1:index + 2] == "*":
            opened = line
            end = text.find("*/", index + 2)
            if end == -1:
                return "".join(out), opened
            line += text.count("\n", index, end)
            index = end + 2
            continue
        if character == "\n":
            line += 1
        out.append(character)
        index += 1
    return "".join(out), None


class StylesheetTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(STYLESHEET.is_file(), f"{STYLESHEET} is missing")
        self.text = STYLESHEET.read_text(encoding="utf-8")

    def test_every_comment_is_closed(self):
        _css, unclosed = strip_comments(self.text)
        self.assertIsNone(unclosed, f"a /* comment opened on line {unclosed} is never closed")

    def test_no_comment_body_is_left_outside_a_comment(self):
        """
        A `*/` with no `/*` before it: the shape of a comment whose opening line was overwritten, which is how
        #194 began. Stripping the real comments first leaves only the stray ones.
        """
        css, _unclosed = strip_comments(self.text)
        # the line, not `assertNotIn` on the whole file: that prints the stylesheet at somebody debugging it
        stray = [number for number, line in enumerate(css.splitlines(), start=1) if "*/" in line]
        self.assertEqual(stray, [], f"line(s) {stray} carry a */ that closes no comment: their /* line was lost")

    def test_the_braces_balance(self):
        """
        One missing `}` is not a build error, only a warning - and every rule after it stops applying.

        The depth is reported per line so a failure names the rule that stayed open rather than the end of the
        file, which is where the symptom shows up and never where the cause is.
        """
        css, _unclosed = strip_comments(self.text)
        depth, opened_at = 0, []
        for number, line in enumerate(css.split("\n"), start=1):
            for character in line:
                if character == "{":
                    depth += 1
                    opened_at.append(number)
                elif character == "}":
                    depth -= 1
                    self.assertGreaterEqual(depth, 0, f"line {number} closes a block nothing opened")
                    opened_at.pop()
        self.assertEqual(depth, 0, f"{depth} block(s) never closed, opened on line(s) {opened_at}")

    def test_no_rule_is_nested_in_another(self):
        """
        Plain CSS, no nesting: a selector at depth 1 is the tell-tale of the bug above, and it is also the one
        thing a reader of this file cannot see (it looks like an ordinary rule). `@media` and the other
        at-rules are the legitimate one level of nesting, so what is inside those is skipped.
        """
        css, _unclosed = strip_comments(self.text)
        depth, at_rule_depth = 0, []
        for number, line in enumerate(css.split("\n"), start=1):
            stripped = line.strip()
            if stripped.startswith("@") and "{" in stripped:
                at_rule_depth.append(depth)
            elif stripped and stripped[0] in ".#*:[>a-zA-Z" and stripped.rstrip().endswith((",", "{")):
                allowed = max(at_rule_depth) + 1 if at_rule_depth else 0
                self.assertLessEqual(
                    depth, allowed,
                    f"line {number} is a selector inside another rule, so nothing in it applies: {stripped[:60]}",
                )
            for character in line:
                if character == "{":
                    depth += 1
                elif character == "}":
                    depth -= 1
                    while at_rule_depth and at_rule_depth[-1] >= depth:
                        at_rule_depth.pop()


THEMES_TS = STYLESHEET.parent / "site" / "themes.ts"


def theme_blocks(css: str) -> dict[str, dict[str, str]]:
    """
    Every `[data-theme="<id>"]` block of the stylesheet (comments already stripped): the custom properties it
    sets, by theme id. The prefers-color-scheme copy of Light is keyed "system-light".
    """
    blocks: dict[str, dict[str, str]] = {}
    for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", css):
        selector, body = match.group(1), match.group(2)
        ids = re.findall(r'\[data-theme="([a-z0-9-]+)"\]', selector)
        if ":root:not([data-theme])" in selector:
            ids = ["system-light"]
        tokens = {name: " ".join(value.split()) for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body)}
        for theme in ids:
            blocks.setdefault(theme, {}).update(tokens)
    return blocks


class ThemeRegistryTests(unittest.TestCase):
    """
    A theme exists in three places (#217): its block of variables here, its entry in the panel's list
    (web/src/site/themes.ts, which the picker and the Website page show), and the daemon's WEBSITE_THEMES, which
    is what an operator may choose. One missing from any of them is a theme nobody can pick, or one the daemon
    accepts and the stylesheet paints as the default dark theme.
    """

    def setUp(self):
        from pulsestats.api.web.schemas import WEBSITE_THEMES
        self.daemon = set(WEBSITE_THEMES)
        # the THEMES list only: THEME_GROUPS above it has ids too, of the families the pickers group themes in
        source = THEMES_TS.read_text(encoding="utf-8")
        themes = source[source.index("export const THEMES"):]
        themes = themes[:themes.index("\n];")]
        self.panel = set(re.findall(r'\{ id: "([a-z0-9-]+)"', themes))
        css, _unclosed = strip_comments(STYLESHEET.read_text(encoding="utf-8"))
        self.blocks = theme_blocks(css)

    def test_the_panel_and_the_daemon_know_the_same_themes(self):
        self.assertTrue(self.panel, f"no theme found in {THEMES_TS.name}")
        self.assertEqual(self.panel, self.daemon)

    def test_every_theme_has_its_block_of_variables(self):
        styled = set(self.blocks) - {"system-light"}
        self.assertEqual(styled, self.daemon, "a theme without its [data-theme] block, or a block for no theme")

    def test_every_theme_sets_every_colour_the_default_does(self):
        """
        A token a theme forgets is inherited from the default dark one - on a light theme, that is light-grey
        text on a white card. Every colour the Dark block sets, every other theme sets too.
        """
        expected = set(self.blocks["dark"]) - {"--ring"}
        for theme, tokens in self.blocks.items():
            with self.subTest(theme=theme):
                self.assertEqual(sorted(expected - set(tokens)), [], f"{theme} does not set these")

    def test_the_system_light_copy_matches_the_light_theme(self):
        """Light is written twice (picked, and followed from the device): the two copies must not drift."""
        self.assertEqual(self.blocks["system-light"], self.blocks["light"])


if __name__ == "__main__":
    unittest.main()
