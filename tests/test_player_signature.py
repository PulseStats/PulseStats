"""
A player's stats as one picture (#238): `GET .../players/{target}/signature.svg`.

Two halves. The renderer (`SignatureRenderTests`) is pure text and the only thing it really has to get right is
escaping: a player's name is attacker-controlled - people type it in-game - and this writes XML a browser
renders, so every case here ends by PARSING the document. A name that breaks the parse is the whole bug, and it
would show up as one broken image for one player, which nobody reports.

The route (`SignatureApiTests`) is a public read, because the browser that loads it belongs to a stranger on
somebody else's forum: no session, no CSRF header. So the tests are mostly about what it must NOT say.
"""
import base64
import unittest
import xml.dom.minidom as minidom
from unittest import mock

from pulsestats.api.web import signature as sig
from tests.WebClient import WebClient
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase


def parsed(document: str):
    """The document, parsed. Every test goes through here: invalid XML is a broken image, not a cosmetic bug."""
    return minidom.parseString(document)


class SignatureRenderTests(unittest.TestCase):
    def render(self, **kwargs):
        defaults = {"name": "Alice", "server_name": "Test server",
                    "stats": [{"stat_key": "kills", "display_name": "Kills", "value": 12}]}
        return sig.render(**{**defaults, **kwargs})

    # ---------------------------------------------------------------- escaping
    def test_a_name_full_of_markup_comes_out_as_characters(self):
        document = self.render(name='</text><script>alert(1)</script>')
        parsed(document)
        self.assertNotIn("<script>", document)
        self.assertIn("&lt;", document)

    def test_an_ampersand_in_a_name_is_an_entity_and_the_document_still_parses(self):
        document = self.render(name="Al & Bob", server_name="Fun & Games")
        parsed(document)
        self.assertIn("&amp;", document)
        self.assertNotIn("&AMP;", document)          # a label is upper-cased: escaping first would break this

    def test_an_ampersand_in_a_stat_label_survives_being_upper_cased(self):
        """The bug this guards: `.upper()` over escaped text turns `&amp;` into `&AMP;`, which is not XML."""
        document = self.render(stats=[{"stat_key": "k", "display_name": "Hits & runs", "value": 1}])
        parsed(document)
        self.assertNotIn("&AMP;", document)

    def test_quotes_in_a_name_cannot_close_an_attribute(self):
        document = self.render(name='Bob "The Wall" <x>')
        parsed(document)                              # the name is in an aria-label as well as in a <text>
        self.assertIn("&quot;", document)

    def test_a_control_character_is_dropped_rather_than_breaking_the_parse(self):
        document = self.render(name="Al\x0bice\x00")
        parsed(document)
        self.assertNotIn("\x0b", document)

    def test_a_very_long_name_is_clipped(self):
        document = self.render(name="M" * 300)
        parsed(document)
        self.assertNotIn("M" * 40, document)

    def test_a_favourites_name_and_picture_are_escaped_too(self):
        document = self.render(favourites=[{"label": "Map & more", "name": '<b>"x"</b>', "image": "https://x/y.png"},
                                           {"label": "Team", "name": "CT", "image": "data:image/png;base64,AAAA"}])
        parsed(document)
        self.assertNotIn("<b>", document)
        self.assertNotIn("https://x/y.png", document)                    # not embedded: its initials instead
        self.assertEqual(document.count("<image"), 1)

    def test_a_long_list_takes_two_columns_and_every_line_fits_the_card(self):
        liked = [{"label": "Favourite map", "name": "ze_test"}]
        for count in (0, 1, 6, 7, 16):
            stats = [{"stat_key": f"s{n}", "display_name": f"Some stat {n}", "value": n * 1000, "bar": 50} for n in range(count)]
            document = self.render(stats=stats, favourites=liked)
            root = parsed(document).documentElement
            height = float(root.getAttribute("height"))
            self.assertEqual(height, sig.card_height(count, False, 1))
            for text in root.getElementsByTagName("text"):
                self.assertLess(float(text.getAttribute("y")), height)
        self.assertEqual((sig.list_rows(6), sig.list_rows(7), sig.list_rows(16)), (6, 4, 8))

    # ---------------------------------------------------------------- what it draws
    def test_the_stats_are_drawn_with_their_figures_and_their_words(self):
        document = self.render(stats=[{"stat_key": "kills", "display_name": "Kills", "value": 1234},
                                      {"stat_key": "deaths", "display_name": "Deaths", "value": 7}])
        parsed(document)
        self.assertIn("1,234", document)
        self.assertIn("KILLS", document)
        self.assertIn("DEATHS", document)

    def test_only_the_first_few_stats_fit(self):
        many = [{"stat_key": f"s{index}", "display_name": f"Stat{index}", "value": index} for index in range(9)]
        document = self.render(stats=many)
        parsed(document)
        self.assertIn("STAT0", document)
        self.assertNotIn(f"STAT{sig.MAX_STATS}", document)

    def test_a_player_with_no_stats_says_so_instead_of_drawing_an_empty_band(self):
        document = self.render(stats=[])
        parsed(document)
        self.assertIn("No stats to show yet", document)

    def test_a_rank_is_drawn_and_no_rank_draws_nothing(self):
        with_rank = self.render(rank=12, rank_label="Skill")
        parsed(with_rank)
        self.assertIn("#12", with_rank)
        self.assertIn("SKILL", with_rank)
        # a rank is the only text node that starts with "#": the colour literals are all inside attributes
        self.assertNotIn(">#", self.render())

    # ---------------------------------------------------------------- the avatar
    def test_an_embedded_picture_is_drawn_instead_of_the_initials(self):
        uri = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\npixels").decode()
        document = self.render(avatar=uri)
        parsed(document)
        self.assertIn(uri, document)
        self.assertIn("clip-path", document)             # a circle, like the panel draws a player

    def test_without_a_picture_the_initials_are_still_there(self):
        document = self.render()
        parsed(document)
        self.assertIn(">AL<", document)
        self.assertNotIn("<image", document)

    def test_a_remote_url_is_ignored_rather_than_drawn(self):
        """It would draw NOTHING in a sealed SVG - no picture, no fallback, and no error either."""
        document = self.render(avatar="https://avatars.steamstatic.com/abc_full.jpg")
        parsed(document)
        self.assertNotIn("avatars.steamstatic.com", document)
        self.assertIn(">AL<", document)                  # the initials took over, as they should

    def test_somebody_playing_right_now_says_so(self):
        self.assertIn("PLAYING NOW", self.render(online=True))
        self.assertNotIn("PLAYING NOW", self.render(online=False))

    def test_both_themes_are_whole_palettes_and_an_unknown_one_falls_back(self):
        self.assertIn(sig.THEMES["light"]["bg"], self.render(theme="light"))
        self.assertIn(sig.THEMES["dark"]["bg"], self.render(theme="nonsense"))
        self.assertEqual(set(sig.THEMES["light"]), set(sig.THEMES["dark"]))

    # ---------------------------------------------------------------- the formatting helpers
    def test_numbers_are_grouped_and_shortened(self):
        self.assertEqual(sig.format_number(1234), "1,234")
        self.assertEqual(sig.format_number(2_500_000), "2.5M")
        self.assertEqual(sig.format_number(3_000_000), "3M")
        self.assertEqual(sig.format_number(2.0), "2")              # a K/D of two is "2", not "2.0"
        self.assertEqual(sig.format_number(1.25), "1.2")
        self.assertEqual(sig.format_number(None), "—")
        self.assertEqual(sig.format_number(True), "yes")

    def test_playtime_is_hours_and_minutes(self):
        self.assertEqual(sig.format_duration(3600 * 312 + 40 * 60), "312h 40m")
        self.assertEqual(sig.format_duration(18 * 60), "18m")
        self.assertEqual(sig.format_duration(5), "5s")
        self.assertEqual(sig.format_duration(None), "0s")

    def test_the_initials_and_the_tint_are_the_panels_own(self):
        """So the disc on a signature and the disc on the profile it links to are the same person."""
        self.assertEqual(sig.initials("Alice Smith"), "AL")
        self.assertEqual(sig.initials("[ADMIN] bob"), "AD")
        self.assertEqual(sig.initials("!!!"), "?")
        self.assertEqual(sig.tint_hue("Alice"), sig.tint_hue("Alice"))
        self.assertTrue(0 <= sig.tint_hue("Bob") < 360)


class SignatureBase(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, A, B))
        await self.server.flush()

    async def fetch(self, target=A, client=None, **params):
        response = await (client or self.web).get(
            f"/api/servers/test1/players/{target}/signature.svg", **params)
        return response

    def entity_id(self, target):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).id

    def give_a_picture(self, target, image):
        """
        Where the daemon keeps a player's picture: `data.image` on the entity.

        On the cached object and not in `repo.entity_data`, because these players are online and the route
        serializes the cached entity - which is the whole point of a signature being current.
        """
        self.server.entity_manager.player_entity_type.get_entity_by_targetname(target).data["image"] = image


class SignatureApiTests(SignatureBase):
    # ---------------------------------------------------------------- it is an image
    async def test_it_answers_with_an_svg_a_browser_will_render(self):
        response = await self.fetch()
        self.assertEqual(response.status, 200, response.text)
        self.assertIn("image/svg+xml", response.header("content-type") or "")
        parsed(response.text)
        self.assertIn("Alice", response.text)

    async def test_it_can_be_cached_by_whatever_embeds_it(self):
        """A signature in a busy thread is fetched by every reader who scrolls past it."""
        response = await self.fetch()
        self.assertIn("max-age", response.header("cache-control") or "")
        self.assertEqual(response.header("x-content-type-options"), "nosniff")
        self.assertIn("default-src 'none'", response.header("content-security-policy") or "")

    async def test_a_visitor_with_no_session_gets_it(self):
        """The browser that loads it belongs to a stranger on somebody else's site: it has to be public."""
        response = await self.fetch(client=WebClient(self.app))
        self.assertEqual(response.status, 200, response.text)

    async def test_either_theme_can_be_asked_for_and_nothing_else(self):
        for theme in ("dark", "light"):
            response = await self.fetch(theme=theme)
            self.assertEqual(response.status, 200, response.text)
            self.assertIn(sig.THEMES[theme]["bg"], response.text)
        self.assertEqual((await self.fetch(theme="rainbow")).status, 422)

    async def test_an_unknown_player_is_a_404(self):
        self.assertEqual((await self.fetch(target="76561190000000000")).status, 404)

    # ---------------------------------------------------------------- choosing the columns
    async def test_the_columns_can_be_chosen_and_keep_the_order_they_were_asked_in(self):
        """"Put my K/D first" is most of the reason to choose at all, so the order is the caller's."""
        response = await self.fetch(client=WebClient(self.app), stats="deaths,kills")
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertLess(response.text.index("DEATHS"), response.text.index("KILLS"))
        other = await self.fetch(client=WebClient(self.app), stats="kills,deaths")
        self.assertLess(other.text.index("KILLS"), other.text.index("DEATHS"))

    async def test_only_what_was_asked_for_is_drawn(self):
        response = await self.fetch(client=WebClient(self.app), stats="deaths")
        parsed(response.text)
        self.assertIn("DEATHS", response.text)
        self.assertNotIn("KILLS", response.text)

    async def test_without_a_choice_it_is_still_what_the_server_ranks_by(self):
        default = await self.fetch(client=WebClient(self.app))
        self.assertEqual(default.status, 200, default.text)
        chosen = await self.fetch(client=WebClient(self.app), stats="kills")
        self.assertNotEqual(default.text, chosen.text)

    async def test_more_than_the_card_holds_is_capped(self):
        """
        The first few win, rather than the figures shrinking until nobody can read any of them.

        The card holds sig.MAX_STATS of them since #245 (it was 4 before), so the request asks for more stats than
        that, all of them real: a list of six was simply drawn whole once the card grew.
        """
        player_type = self.server.entity_manager.player_entity_type
        keys = [key for key, definition in player_type.stats.items()
                if not definition.is_derived and not definition.is_hidden][:sig.MAX_STATS + 4]
        self.assertGreater(len(keys), sig.MAX_STATS)
        response = await self.fetch(client=WebClient(self.app), stats=",".join(keys), favourites="0")
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        # a stat label is the centred one; the rank's label is anchored to the end and shares the tracking
        self.assertEqual(response.text.count('text-anchor="middle" letter-spacing="0.06em"'), sig.MAX_STATS)

    async def test_an_absurdly_long_list_is_refused_outright(self):
        """
        Only a hand-written URL can be this: the panel never sends more than the card holds. The limit is on the
        length of `?stats=` (1024), which MAX_STATS keys of a real pack stay under: past it is a 422.
        """
        response = await self.fetch(client=WebClient(self.app), stats=",".join(["kills"] * 250))
        self.assertEqual(response.status, 422, response.text)

    async def test_an_unknown_key_is_ignored_rather_than_breaking_the_image(self):
        """A pack that renames a stat must not turn every signature already pasted into a broken image."""
        response = await self.fetch(client=WebClient(self.app), stats="kills,no_such_stat")
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertIn("KILLS", response.text)

    async def test_a_choice_of_nothing_real_falls_back_to_the_default(self):
        fallback = await self.fetch(client=WebClient(self.app), stats="nope,also_nope")
        default = await self.fetch(client=WebClient(self.app))
        self.assertEqual(fallback.status, 200, fallback.text)
        self.assertEqual(fallback.text, default.text)

    async def test_the_same_key_twice_is_one_column(self):
        response = await self.fetch(client=WebClient(self.app), stats="kills,kills,kills")
        parsed(response.text)
        self.assertEqual(response.text.count("KILLS"), 1)

    async def test_a_hidden_stat_cannot_be_asked_onto_a_public_card(self):
        """Dropped rather than named in an error: a 400 would confirm the key exists."""
        player_type = self.server.entity_manager.player_entity_type
        player_type.stats["kills"].is_hidden = True
        self.addCleanup(setattr, player_type.stats["kills"], "is_hidden", False)
        response = await self.fetch(client=WebClient(self.app), stats="kills,deaths")
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertNotIn("KILLS", response.text)
        self.assertIn("DEATHS", response.text)

    # ---------------------------------------------------------------- what it must not say
    async def test_a_hidden_profile_is_a_404_here_too(self):
        """The one place a privacy flag must not leak is the one that renders on a page we do not control."""
        self.repo.players[self.entity_id(A)]["hide_profile"] = True
        self.assertEqual((await self.fetch(client=WebClient(self.app))).status, 404)
        admin = await self.as_admin()
        self.assertEqual((await self.fetch(client=admin)).status, 200)

    async def test_a_hidden_rank_draws_no_position(self):
        plain = await self.fetch(client=WebClient(self.app))
        self.repo.players[self.entity_id(A)]["hide_rank"] = True
        hidden = await self.fetch(client=WebClient(self.app))
        self.assertEqual(hidden.status, 200, hidden.text)
        parsed(hidden.text)
        self.assertIn(">#", plain.text)                         # it had one a moment ago
        self.assertNotIn(">#", hidden.text)
        self.assertLess(len(hidden.text), len(plain.text))      # the rank and its label are simply absent

    async def test_it_never_carries_an_ip(self):
        self.repo.players[self.entity_id(A)]["current_ip"] = "203.0.113.9"
        response = await self.fetch(client=WebClient(self.app))
        self.assertNotIn("203.0.113", response.text)

    # ---------------------------------------------------------------- their actual avatar
    async def test_their_picture_is_embedded_in_the_card(self):
        """The bug this fixes: a Steam URL in an <image href> draws nothing, because a sealed SVG has no network."""
        png = b"\x89PNG\r\n\x1a\npixels"
        self.give_a_picture(A, "https://avatars.steamstatic.com/abc_full.jpg")
        with mock.patch.object(self.context.avatars, "data_uri",
                               return_value="data:image/png;base64," + base64.b64encode(png).decode()) as asked:
            response = await self.fetch(client=WebClient(self.app), favourites="0")
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertIn("data:image/png;base64,", response.text)
        self.assertIn("<image", response.text)
        # it is the stored picture that was resolved, not something made up
        self.assertEqual(asked.call_args.args[0], "https://avatars.steamstatic.com/abc_full.jpg")

    async def test_a_picture_that_cannot_be_read_falls_back_to_the_initials(self):
        self.give_a_picture(A, "https://avatars.steamstatic.com/gone.jpg")
        with mock.patch.object(self.context.avatars, "data_uri", return_value=None):
            response = await self.fetch(client=WebClient(self.app))
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertNotIn("<image", response.text)
        self.assertNotIn("steamstatic", response.text)   # never the bare URL: it would draw nothing

    async def test_a_player_with_no_picture_gets_the_initials_and_no_lookup(self):
        """Most entities have no picture: "no picture" is the common answer, and it must cost nothing."""
        with mock.patch("pulsestats.api.web.avatar_data.urllib.request.urlopen") as opened:
            response = await self.fetch(client=WebClient(self.app), favourites="0")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(opened.call_count, 0)
        self.assertNotIn("<image", response.text)
        self.assertIn(">AL<", response.text)             # Alice, as the panel would draw her

    async def test_their_favourites_are_beside_the_stats_on_a_wider_card(self):
        response = await self.fetch(client=WebClient(self.app))
        parsed(response.text)
        self.assertIn(f'width="{sig.WIDE}"', response.text)
        self.assertIn("FAVOURITE WEAPON", response.text)
        self.assertIn("AK-47", response.text)
        self.assertNotIn("FAVOURITE TEAM", response.text)                # none yet: not a line that says nothing
        profile = (await self.web.get(f"/api/servers/test1/players/{A}")).json()["signature"]
        self.assertGreaterEqual(profile["favourites"], 1)
        height = sig.card_height(len(profile["stats"]), False, profile["favourites"])
        self.assertIn(f'viewBox="0 0 {sig.WIDE} {height}"', response.text)          # what the share card reserves
        plain = await self.fetch(client=WebClient(self.app), favourites="0")
        self.assertIn(f'width="{sig.WIDTH}"', plain.text)
        self.assertNotIn("FAVOURITE", plain.text)

    async def test_a_name_set_in_game_cannot_inject_markup(self):
        """The end-to-end version of the renderer's tests: the name comes from the game, not from the panel."""
        await self.game_client.connect_player(A, '<script>alert(1)</script>', 1)
        await self.server.flush()
        response = await self.fetch(client=WebClient(self.app))
        self.assertEqual(response.status, 200, response.text)
        parsed(response.text)
        self.assertNotIn("<script>", response.text)


class SignatureDefaultsTests(SignatureBase):
    """The website's themes, the ranking's own columns and bars, and what a manager makes every card draw."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin = await self.as_admin()

    async def test_every_website_theme_is_a_palette(self):
        for theme in sig.THEMES:
            with self.subTest(theme=theme):
                response = await self.fetch(theme=theme)
                self.assertEqual(response.status, 200, response.text)
                self.assertIn(sig.THEMES[theme]["accent"], response.text)
                parsed(response.text)

    async def test_the_rankings_own_columns_can_be_drawn(self):
        response = await self.fetch(stats="kills,@activity,@playtime")
        self.assertEqual(response.status, 200, response.text)
        self.assertIn("ACTIVITY", response.text)
        self.assertIn("PLAYTIME", response.text)
        self.assertIn("100%", response.text)                       # online: as active as can be

    async def test_a_column_draws_the_bar_the_players_ranking_draws_for_it(self):
        patched = await self.admin.patch("/api/servers/test1/entity-types/player",
                                         {"ranking_bars": {"kills": {"mode": "ratio", "max": 4}}})
        self.assertEqual(patched.status, 200, patched.text)
        without = await self.fetch(stats="kills")
        self.assertNotIn('url(#ps-bar)"/>', without.text.split("</defs>", 1)[1])
        drawn = await self.fetch(stats="kills", bars="1")
        self.assertIn('fill="url(#ps-bar)"', drawn.text.split("</defs>", 1)[1])   # 2 kills of 4: half a bar

    async def test_a_manager_sets_what_a_card_draws_when_its_link_does_not_say(self):
        viewer = await self.as_role("Viewer")
        refused = await viewer.put("/api/servers/test1/players/signature-defaults", {"theme": "pulse"})
        self.assertIn(refused.status, (401, 403))
        self.assertEqual((await self.admin.put("/api/servers/test1/players/signature-defaults",
                                               {"theme": "rainbow"})).status, 400)
        self.assertEqual((await self.admin.put("/api/servers/test1/players/signature-defaults",
                                               {"stats": ["nope"]})).status, 400)
        saved = await self.admin.put("/api/servers/test1/players/signature-defaults",
                                     {"theme": "pulse", "stats": ["@activity", "kills"], "activity": True})
        self.assertEqual(saved.status, 200, saved.text)
        card = await self.fetch()
        self.assertIn(sig.THEMES["pulse"]["bg"], card.text)
        self.assertIn("ACTIVITY", card.text)
        self.assertIn("LAST 14 DAYS", card.text)
        self.assertIn("FAVOURITE WEAPON", card.text)
        await self.admin.put("/api/servers/test1/players/signature-defaults", {"theme": "pulse", "stats": ["@activity", "kills"],
                                                                               "activity": True, "favourites": False})
        self.assertNotIn("FAVOURITE WEAPON", (await self.fetch()).text)
        self.assertIn("FAVOURITE WEAPON", (await self.fetch(favourites="1")).text)
        # a link that chose keeps its own choice
        self.assertIn(sig.THEMES["light"]["bg"], (await self.fetch(theme="light")).text)
        profile = (await self.admin.get(f"/api/servers/test1/players/{A}")).json()
        self.assertEqual(profile["signature"]["stats"], ["@activity", "kills"])
        self.assertEqual(profile["signature"]["defaults"]["theme"], "pulse")
        self.assertIn("pulse", [theme["value"] for theme in profile["signature"]["themes"]])
