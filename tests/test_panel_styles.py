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


if __name__ == "__main__":
    unittest.main()
