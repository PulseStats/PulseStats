"""
Themes an operator imports on the Website page (#229): what the file may say, how it is scoped, and the routes.

The compiler tests are the security boundary: an imported theme is CSS served to every visitor, so each way a
stylesheet can load something from another host or run something has a test that it is refused - including
written with CSS escapes, which the browser decodes and a naive substring check would not.
"""
from __future__ import annotations

import time
import unittest

from pulsestats.api.web import themes
from pulsestats.api.web.schemas import WEBSITE_THEMES
from tests.WebClient import WebClient
from tests.test_web_api import WebBase

OCEAN = """
/* Ocean: a starter that only changes a few colours */
:root {
  --bg: #04121f;
  --accent: #2bb3c0;
  --bg-image: url("/api/images/uploads/waves.png");
}
"""


def compiled(css: str) -> str:
    return themes.stylesheet("custom-test", "Test", themes.compile_theme(css))


class CompilerTests(unittest.TestCase):
    def test_the_root_block_is_the_themes_variables(self):
        theme = themes.compile_theme(OCEAN)
        self.assertEqual(theme.variables["--bg"], "#04121f")
        self.assertEqual(theme.variables["--bg-image"], 'url("/api/images/uploads/waves.png")')
        self.assertEqual(theme.scoped, [])

    def test_the_variables_match_the_page_and_the_chips_and_outweigh_the_base(self):
        """Two attributes: the base theme's block is one (`[data-base-theme]`), so the imported one wins."""
        self.assertIn('[data-theme="custom-test"][data-theme] {\n  --bg: #04121f;', compiled(OCEAN))

    def test_html_and_data_theme_selectors_count_as_the_page_too(self):
        for selector in ("html", ":root, html", '[data-theme="custom-ocean"]'):
            with self.subTest(selector=selector):
                self.assertEqual(themes.compile_theme(f"{selector} {{ --bg: #000; }}").variables, {"--bg": "#000"})

    def test_other_rules_only_apply_while_the_page_is_in_the_theme(self):
        css = compiled(".card { border-width: 2px; }")
        self.assertIn(':root[data-theme="custom-test"] {\n  .card {\n    border-width: 2px;', css)

    def test_a_selector_naming_the_page_becomes_the_nesting_parent(self):
        css = compiled("html body .card, :root .x { color: red; } :root { font-size: 17px; }")
        self.assertIn("& body .card, & .x {", css)
        self.assertIn("& {\n    font-size: 17px;", css)
        self.assertNotIn(":root .x", css)

    def test_media_queries_are_scoped_with_their_rules(self):
        css = compiled("@media (max-width: 600px) { :root { --radius: 4px; } .card { padding: 0; } }")
        self.assertIn("@media (max-width: 600px) {\n    & {\n      --radius: 4px;", css)

    def test_keyframes_and_font_faces_stay_global(self):
        css = compiled("@keyframes glow { from { opacity: 0 } to { opacity: 1 } } .a { animation: glow 1s; }")
        self.assertTrue(css.rstrip().endswith("}"))
        self.assertIn("\n@keyframes glow {\n", css)

    def test_strings_and_data_urls_do_not_break_the_parsing(self):
        css = compiled('.a { content: "}{;"; background: url(data:image/png;base64,AAAA); }')
        self.assertIn('content: "}{;"', css)
        self.assertIn("url(data:image/png;base64,AAAA)", css)

    def test_a_charset_line_is_dropped(self):
        self.assertEqual(themes.compile_theme('@charset "utf-8"; :root { --bg: #000; }').variables, {"--bg": "#000"})

    def test_paths_on_this_site_are_allowed(self):
        for target in ("/api/images/uploads/a.png", "images/a.png", "'/a b.png'", "#gradient"):
            with self.subTest(target=target):
                themes.compile_theme(f".a {{ background: url({target}); }}")

    def test_what_reaches_another_host_or_runs_something_is_refused(self):
        refused = {
            "@import": '@import "https://example.com/x.css";',
            "an absolute url": ".a { background: url(https://example.com/x.png); }",
            "a quoted absolute url": '.a { background: url("http://example.com/x.png"); }',
            "a protocol-relative url": ".a { background: url(//example.com/x.png); }",
            "an escaped url(": ".a { background: \\75 rl(//example.com/x.png); }",
            "an escaped scheme": ".a { background: url(ht\\74 p://example.com/x.png); }",
            "a non-image data url": ".a { background: url(data:text/html,hi); }",
            "image-set": '.a { background: image-set("https://example.com/x.png" 1x); }',
            "src()": '.a { background: src("https://example.com/x.png"); }',
            "expression": ".a { width: expression(alert(1)); }",
            "javascript:": ".a { background: url(javascript:alert(1)); }",
            "-moz-binding": ".a { -moz-binding: url(/x.xml#x); }",
            "behavior": ".a { behavior: url(/x.htc); }",
            "a closing style tag": '.a { content: "</style><script>"; }',
            "a url the check cannot read": ".a { background: url(\n'/x.png'); }",
            # the browser's URL parser reads a \ as a /, drops tabs and newlines and leading controls
            "a backslash after the slash": '.a { background: url("/\\\\evil.example/x.png"); }',
            "an escaped backslash": ".a { background: url(/\\5c evil.example/x.png); }",
            "an escaped tab": '.a { background: url("/\\9 /evil.example/x.png"); }',
            "a leading control": '.a { background: url("\\1 //evil.example/x.png"); }',
            "a scheme split by a tab": '.a { background: url("ht\\9 tps://evil.example/x.png"); }',
        }
        for name, css in refused.items():
            with self.subTest(name), self.assertRaises(themes.ThemeError):
                themes.compile_theme(css)

    def test_a_bracket_that_is_never_closed_is_refused(self):
        """An unclosed ( makes the browser read every theme after this one as part of one value."""
        cases = {
            ":root {\n  --pad: calc(1px + 2px;\n}": "Line 2",
            ":root { --x: (} ) a{}": "Line 1",
            ".a[data-x { color: red; }": "Line 1",
            ".a { color: red; )": "Line 1",
        }
        for css, line in cases.items():
            with self.subTest(css=css):
                with self.assertRaises(themes.ThemeError) as caught:
                    themes.compile_theme(css)
                self.assertIn(line, str(caught.exception))

    def test_an_escaped_bracket_is_part_of_a_name(self):
        css = compiled(".w-\\(2\\) { color: red; } :root { --bg: #000; }")
        self.assertIn(".w-\\(2\\) {", css)
        self.assertIn("--bg: #000;", css)

    def test_a_theme_with_an_unclosed_bracket_does_not_reach_the_next_one(self):
        stored = [{"id": "custom-bad", "label": "Bad", "css": ":root { --pad: calc(1px + 2px; }"},
                  {"id": "custom-ok", "label": "OK", "css": OCEAN}]
        css = themes.full_stylesheet(themes.stored_themes(stored))
        self.assertIn("custom-bad skipped", css)
        self.assertNotIn("calc(", css)
        self.assertIn('[data-theme="custom-ok"][data-theme] {\n  --bg: #04121f;', css)

    def test_at_rules_that_would_reach_every_theme_are_refused(self):
        for css in ('@property --x { syntax: "*"; inherits: false; }', "@page { margin: 0; }",
                    "@namespace svg url(http://www.w3.org/2000/svg);", "@layer base;"):
            with self.subTest(css=css), self.assertRaises(themes.ThemeError):
                themes.compile_theme(css)

    def test_broken_files_are_refused_with_their_line(self):
        cases = {
            ":root {\n  --bg: #000;\n": "Line 1",
            ".a { color: red; }\n}": "Line 2",
            "/* never closed": "Line 1",
            ":root { --bg: #000; }\n--accent: red;": "Line 2",
            '.a {\n content: "open\n}': "Line 2",
        }
        for css, line in cases.items():
            with self.subTest(css=css):
                with self.assertRaises(themes.ThemeError) as caught:
                    themes.compile_theme(css)
                self.assertIn(line, str(caught.exception))

    def test_a_url_that_never_ends_is_refused_at_once(self):
        """The daemon compiles on its event loop: the longest file a theme may be must not hold it."""
        for value in ("url(" + " " * 65_000 + "x y)", 'url("a"' + " " * 65_000 + "y)", "url(" * 13_000 + ")" * 13_000):
            with self.subTest(value=value[:12]):
                started = time.monotonic()
                with self.assertRaises(themes.ThemeError):
                    themes.compile_theme(f":root {{ --a: {value}; }}"[:themes.MAX_CSS_CHARS])
                self.assertLess(time.monotonic() - started, 1.0)

    def test_the_forms_of_a_url_are_read(self):
        for value in ("url()", "url(  )", "url(/a.png)", "url(  /a.png  )", 'url( "/a b.png" )', "url('/a (1).png')",
                      "url(data:image/png;base64,AA==)", 'URL("/a.png"), url(/b.png)'):
            with self.subTest(value=value):
                self.assertEqual(themes.compile_theme(f":root {{ --a: {value}; }}").variables,
                                 {"--a": " ".join(value.split())})
        for value in ("url(//host/a.png)", 'url( "https://host/a.png" )', "url(/a.png), url( //host )"):
            with self.subTest(value=value), self.assertRaisesRegex(themes.ThemeError, "another site"):
                themes.compile_theme(f":root {{ --a: {value}; }}")

    def test_blocks_nested_too_deep_are_refused(self):
        def nested(depth: int) -> str:
            return ".a{" * depth + "color:red" + "}" * depth

        self.assertTrue(themes.compile_theme(nested(themes.MAX_DEPTH)).scoped)
        for depth in (themes.MAX_DEPTH + 1, 2000):
            with self.assertRaisesRegex(themes.ThemeError, "Line 1: more than"):
                themes.compile_theme(nested(depth))

    def test_an_empty_file_is_refused(self):
        with self.assertRaises(themes.ThemeError):
            themes.compile_theme("/* nothing */")

    def test_size_limits(self):
        with self.assertRaises(themes.ThemeError):
            themes.compile_theme(":root { --bg: #000; }" + " " * themes.MAX_CSS_CHARS)
        with self.assertRaises(themes.ThemeError):
            themes.compile_theme(f":root {{ --bg: {'a' * (themes.MAX_VALUE_CHARS + 1)}; }}")

    def test_ids_come_from_the_name_and_never_collide(self):
        self.assertEqual(themes.new_id("Ocean Blue!", set()), "custom-ocean-blue")
        self.assertEqual(themes.new_id("Ocean Blue", {"custom-ocean-blue"}), "custom-ocean-blue-2")
        self.assertEqual(themes.new_id("***", set()), "custom-theme")
        self.assertRegex(themes.new_id("é" * 80, set()), themes.ID_PATTERN)

    def test_a_stored_theme_that_no_longer_compiles_does_not_take_the_others_down(self):
        stored = [{"id": "custom-ok", "label": "OK", "css": OCEAN},
                  {"id": "custom-bad", "label": "Bad", "css": "@import 'x';"}]
        css = themes.full_stylesheet(themes.stored_themes(stored))
        self.assertIn('[data-theme="custom-ok"]', css)
        self.assertIn("custom-bad skipped", css)

    def test_a_hand_broken_row_reads_as_no_themes(self):
        for value in (None, "not json", {"id": "custom-x"}, [{"id": "not-custom", "css": ""}], [42]):
            with self.subTest(value=value):
                self.assertEqual(themes.stored_themes(value), [])


class CustomThemeRouteTests(WebBase):
    async def create(self, admin: WebClient, label: str = "Ocean", base: str = "dark", css: str = OCEAN):
        response = await admin.post("/api/website/themes", {"label": label, "base": base, "css": css,
                                                            "description": "Blue"})
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    async def test_an_imported_theme_is_listed_for_every_visitor(self):
        admin = await self.as_admin()
        theme = await self.create(admin)
        self.assertEqual(theme["id"], "custom-ocean")
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual(payload["custom_themes"],
                         [{"id": "custom-ocean", "label": "Ocean", "base": "dark", "description": "Blue"}])
        self.assertTrue(payload["custom_themes_version"])
        self.assertNotIn("css", payload["custom_themes"][0])

    async def test_the_stylesheet_is_public_and_compiled(self):
        admin = await self.as_admin()
        await self.create(admin)
        response = await WebClient(self.app).get("/api/website/themes.css")
        self.assertEqual(response.status, 200, response.text)
        self.assertTrue(response.header("content-type").startswith("text/css"))
        self.assertEqual(response.header("x-content-type-options"), "nosniff")
        self.assertIn('[data-theme="custom-ocean"][data-theme]', response.text)

    async def test_the_stylesheet_answers_304_to_the_version_it_announced(self):
        admin = await self.as_admin()
        await self.create(admin)
        version = (await self.web.get("/api/website")).json()["custom_themes_version"]
        response = await WebClient(self.app).request("GET", "/api/website/themes.css",
                                                     headers={"If-None-Match": f'"{version}"'})
        self.assertEqual(response.status, 304)

    async def test_a_bad_file_is_refused_with_its_line_and_nothing_is_saved(self):
        admin = await self.as_admin()
        response = await admin.post("/api/website/themes", {"label": "Evil", "css": ":root {\n}\n@import 'x';"})
        self.assertEqual(response.status, 400)
        self.assertIn("Line 3", response.json()["detail"])
        self.assertEqual((await self.web.get("/api/website")).json()["custom_themes"], [])

    async def test_the_base_has_to_be_a_built_in_theme(self):
        admin = await self.as_admin()
        response = await admin.post("/api/website/themes", {"label": "X", "base": "custom-ocean", "css": OCEAN})
        self.assertEqual(response.status, 422)

    async def test_an_imported_theme_can_be_the_forced_default(self):
        admin = await self.as_admin()
        await self.create(admin)
        saved = await admin.put("/api/website", {"theme": "custom-ocean", "theme_forced": True})
        self.assertEqual(saved.status, 200, saved.text)
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual((payload["theme"], payload["theme_forced"]), ("custom-ocean", True))

    async def test_a_theme_that_was_never_imported_cannot_be_the_default(self):
        admin = await self.as_admin()
        self.assertEqual((await admin.put("/api/website", {"theme": "custom-ocean"})).status, 422)

    async def test_editing_keeps_the_id_and_changes_the_version(self):
        admin = await self.as_admin()
        await self.create(admin)
        before = (await self.web.get("/api/website")).json()["custom_themes_version"]
        response = await admin.put("/api/website/themes/custom-ocean",
                                   {"label": "Deep ocean", "base": "nebula", "css": ":root { --bg: #000; }"})
        self.assertEqual(response.status, 200, response.text)
        payload = (await self.web.get("/api/website")).json()
        self.assertEqual(payload["custom_themes"][0]["id"], "custom-ocean")
        self.assertEqual(payload["custom_themes"][0]["base"], "nebula")
        self.assertNotEqual(payload["custom_themes_version"], before)
        source = (await admin.get("/api/website/themes/custom-ocean")).json()
        self.assertEqual(source["css"], ":root { --bg: #000; }")

    async def test_deleting_the_default_puts_the_site_back_on_the_shipped_default(self):
        admin = await self.as_admin()
        await self.create(admin)
        await admin.put("/api/website", {"theme": "custom-ocean", "theme_forced": True})
        response = await admin.delete("/api/website/themes/custom-ocean")
        self.assertEqual(response.status, 200, response.text)
        self.assertTrue(response.json()["default_reset"])
        payload = (await WebClient(self.app).get("/api/website")).json()
        self.assertEqual((payload["theme"], payload["theme_forced"], payload["custom_themes"]),
                         ("pulse", False, []))
        self.assertEqual((await admin.delete("/api/website/themes/custom-ocean")).status, 404)

    async def test_the_preview_checks_without_saving(self):
        admin = await self.as_admin()
        response = await admin.post("/api/website/themes/preview", {"css": OCEAN})
        self.assertEqual(response.status, 200, response.text)
        self.assertIn('[data-theme="custom-preview"]', response.json()["css"])
        self.assertEqual((await self.web.get("/api/website")).json()["custom_themes"], [])
        self.assertEqual((await admin.post("/api/website/themes/preview", {"css": "@import 'x';"})).status, 400)

    async def test_there_is_a_limit(self):
        admin = await self.as_admin()
        for number in range(themes.MAX_THEMES):
            await self.create(admin, label=f"Theme {number}")
        response = await admin.post("/api/website/themes", {"label": "One more", "css": OCEAN})
        self.assertEqual(response.status, 400)

    async def test_writing_needs_settings_manage(self):
        visitor = WebClient(self.app)
        self.assertIn((await visitor.post("/api/website/themes", {"label": "X", "css": OCEAN})).status, (401, 403))
        self.assertIn((await visitor.post("/api/website/themes/preview", {"css": OCEAN})).status, (401, 403))
        self.assertIn((await visitor.delete("/api/website/themes/custom-x")).status, (401, 403))
        self.assertIn((await visitor.get("/api/website/themes/custom-x")).status, (401, 403))

    async def test_the_settings_page_does_not_list_the_raw_row(self):
        admin = await self.as_admin()
        await self.create(admin)
        keys = {item["key"] for item in (await admin.get("/api/settings")).json()["items"]}
        self.assertIn("Website.Theme", keys)
        self.assertNotIn(themes.SETTING_KEY, keys)
        response = await admin.put("/api/settings", {"values": {themes.SETTING_KEY: []}})
        self.assertEqual(response.status, 400)

    async def test_every_built_in_theme_can_be_a_base(self):
        admin = await self.as_admin()
        for base in WEBSITE_THEMES:
            with self.subTest(base=base):
                theme = await self.create(admin, label=f"On {base}", base=base)
                self.assertEqual(theme["base"], base)


if __name__ == "__main__":
    unittest.main()
