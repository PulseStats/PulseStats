"""
Finding awards: the award log's search filters - one period, the type of the winner and one winner
exactly, a text search over the awards' names, the order - and the medal table of who has won the most
(`GET .../awards/leaders`), with the leaderboard's privacy.

Every filter is SQL (WebRepository._award_filter, the same one for the log and the medal table), so each test
checks `total` as well as the rows: a page sieved after the query would show the right rows under a wrong count.
"""
from __future__ import annotations

from pulsestats.Constants import HIDDEN_PLAYER_NAME
from tests.test_integration import A, B
# the module, not the class: a TestCase imported by name is collected (and run) a second time in this file
from tests import test_web_api


class AwardSearchBase(test_web_api.AwardShowcaseTests):
    """Two maps played and closed: Alice takes ze_a, Bob takes ze_b."""

    async def two_maps(self) -> tuple[int, int]:
        first = await self.play_a_map("ze_a")
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        second = await self.play_a_map("ze_b", kills=((B, A), (B, A), (A, B)))
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_b"}})
        return first, second

    def entity_id(self, target_name: str) -> int:
        return next(eid for (_type, target), eid in self.repo.entities.items() if target == target_name)

    async def log(self, **filters) -> dict:
        response = await self.web.get("/api/servers/test1/awards", **filters)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def leaders(self, client=None, **filters) -> dict:
        response = await (client or self.web).get("/api/servers/test1/awards/leaders", **filters)
        self.assertEqual(response.status, 200, response.text)
        return response.json()


class AwardLogSearchTests(AwardSearchBase):
    async def test_the_awards_one_period_gave(self):
        first, second = await self.two_maps()
        everything = await self.log()
        of_first = await self.log(period_id=first)
        self.assertTrue(of_first["items"])
        self.assertEqual({row["period_id"] for row in of_first["items"]}, {first})
        self.assertEqual(of_first["total"], len(of_first["items"]))
        self.assertLess(of_first["total"], everything["total"])
        # the page can say which period it is showing without a second request
        self.assertEqual(of_first["period"]["id"], first)
        self.assertEqual(of_first["period"]["kind"], "map")
        self.assertEqual(of_first["filters"]["period_id"], first)
        self.assertIsNone(everything["period"])
        self.assertEqual((await self.log(period_id=999_999))["total"], 0)

    async def test_the_type_of_the_winner_and_one_winner_exactly(self):
        await self.two_maps()
        everything = await self.log()
        players = await self.log(entity_type="player")
        self.assertEqual(players["total"], everything["total"])        # every test award ranks players
        self.assertEqual((await self.log(entity_type="map"))["total"], 0)
        self.assertIn("player", {entry["code"] for entry in players["entity_types"]})

        alice = await self.log(entity_type="player", target=A)
        self.assertTrue(alice["items"])
        self.assertTrue(all(row["target_name"] == A for row in alice["items"]))
        self.assertEqual(alice["total"], len(alice["items"]))
        self.assertLess(alice["total"], everything["total"])
        # exactly, not a substring: that is what ?winner= is for
        self.assertEqual((await self.log(target=A[:-1]))["total"], 0)

    async def test_an_unknown_type_is_a_400_not_an_empty_page(self):
        response = await self.web.get("/api/servers/test1/awards", entity_type="dragon")
        self.assertEqual(response.status, 400, response.text)
        response = await self.web.get("/api/servers/test1/awards/leaders", entity_type="dragon")
        self.assertEqual(response.status, 400, response.text)

    async def test_what_is_counted_over_every_award_is_kept_a_minute(self):
        await self.two_maps()
        calls: list[str] = []

        def count(name: str) -> None:
            real = getattr(self.web_repo, name)
            setattr(self.web_repo, name, lambda *args, **kwargs: calls.append(name) or real(*args, **kwargs))

        for name in ("award_scopes", "count_awards", "award_leaders", "latest_award_podiums", "award_counts",
                     "list_awards"):
            count(name)

        first = await self.log()
        self.assertEqual(first["total"], len(first["items"]))
        self.assertEqual((await self.log())["total"], first["total"])
        self.assertEqual(sorted(calls), ["award_scopes", "count_awards", "list_awards", "list_awards"])
        await self.log(period_kind="map")                               # another search has its own total
        self.assertEqual(calls.count("count_awards"), 2)

        calls.clear()
        leaders = await self.leaders()
        self.assertEqual(await self.leaders(), leaders)
        await self.leaders(limit=1)
        self.assertEqual(calls, ["award_leaders", "award_leaders"])     # one per page, the scopes were kept

        calls.clear()
        for _ in range(2):
            response = await self.web.get("/api/servers/test1/awards/showcase")
            self.assertEqual(response.status, 200, response.text)
        self.assertEqual(calls, ["latest_award_podiums", "award_counts", "latest_award_podiums"])

        calls.clear()
        for _ in range(2):
            await self.log(winner="alice")                              # a name is looked for anew
        self.assertEqual(calls.count("count_awards"), 2)

    async def test_an_award_is_found_by_its_name(self):
        await self.two_maps()
        killers = await self.log(award_name="KILLER")                  # case does not matter
        self.assertTrue(killers["items"])
        self.assertTrue(all(row["award_key"].endswith("killer") for row in killers["items"]), killers["items"])
        everything = await self.log()
        self.assertEqual(killers["total"],
                         sum(1 for row in everything["items"] if row["award_key"].endswith("killer")))
        # a name no award has is an empty page, not every award
        nothing = await self.log(award_name="no award is called this")
        self.assertEqual((nothing["total"], nothing["items"]), (0, []))
        self.assertTrue(nothing["definitions"])                         # the controls still come along
        self.assertEqual(nothing["filters"]["award_name"], "no award is called this")

    async def test_the_log_can_be_read_oldest_first_or_by_value(self):
        first, second = await self.two_maps()
        newest = await self.log(award_key="best_killer")
        self.assertEqual(newest["items"][0]["period_id"], second)
        oldest = await self.log(award_key="best_killer", sort="oldest")
        self.assertEqual(oldest["items"][0]["period_id"], first)
        self.assertEqual(oldest["total"], newest["total"])
        by_value = await self.log(sort="value")
        values = [row["value"] for row in by_value["items"]]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(by_value["filters"]["sort"], "value")
        self.assertEqual((await self.web.get("/api/servers/test1/awards", sort="random")).status, 422)

    async def test_an_award_won_by_a_map_is_found_by_its_type_its_name_and_its_scope(self):
        """Not every award is won by a player: a pack can rank maps, and a map's own page lists what it won."""
        first, _second = await self.two_maps()
        ze_a = self.entity_id("ze_a")
        self.repo.awards.append((first, "best_map", ze_a, 1, 42.0))

        maps = await self.log(entity_type="map")
        self.assertEqual([(row["award_key"], row["target_name"]) for row in maps["items"]], [("best_map", "ze_a")])
        self.assertEqual(maps["items"][0]["entity_type"], "map")
        self.assertEqual((await self.log(entity_type="map", target="ze_a"))["total"], 1)
        self.assertEqual((await self.log(entity_type="map", target="ze_b"))["total"], 0)
        # what was won ON it is the scope filter, and that is every award of the period played there
        on_it = await self.log(scope="ze_a")
        self.assertEqual(on_it["total"], (await self.log(period_id=first))["total"])


class AwardLeadersTests(AwardSearchBase):
    async def test_the_medal_table_agrees_with_the_log(self):
        await self.two_maps()
        table = await self.leaders()
        self.assertTrue(table["items"])
        self.assertEqual(table["total"], len(table["items"]))
        self.assertEqual([row["position"] for row in table["items"]], list(range(1, len(table["items"]) + 1)))
        for row in table["items"]:
            target = {"entity_type": row["entity_type"], "target": row["target_name"]}
            self.assertEqual(row["golds"], (await self.log(rank=1, **target))["total"], row)
            self.assertEqual(row["silvers"], (await self.log(rank=2, **target))["total"], row)
            self.assertEqual(row["podiums"], (await self.log(**target))["total"], row)
            self.assertEqual(row["entity_type"], "player")
            self.assertIsNotNone(row["last_won"])
        order = [(row["golds"], row["silvers"], row["bronzes"], row["podiums"]) for row in table["items"]]
        self.assertEqual(order, sorted(order, reverse=True))
        # the names, not the SteamIDs: a medal table is read by people
        self.assertIn("Alice", {row["name"] for row in table["items"]})

    async def test_the_filters_narrow_the_medal_table(self):
        first, _second = await self.two_maps()
        one_award = await self.leaders(award_key="best_killer")
        self.assertEqual(sum(row["podiums"] for row in one_award["items"]),
                         (await self.log(award_key="best_killer"))["total"])
        one_map = await self.leaders(period_id=first)
        self.assertEqual(sum(row["podiums"] for row in one_map["items"]), (await self.log(period_id=first))["total"])
        on_ze_a = await self.leaders(scope="ze_a")
        self.assertEqual(on_ze_a["total"], one_map["total"])
        self.assertEqual((await self.leaders(entity_type="map"))["total"], 0)
        self.assertEqual((await self.leaders(award_name="no award is called this"))["total"], 0)
        self.assertEqual(one_award["filters"]["award_key"], "best_killer")

    async def test_the_medal_table_is_paged(self):
        await self.two_maps()
        everyone = await self.leaders()
        self.assertGreater(everyone["total"], 1)
        second_page = await self.leaders(limit=1, offset=1)
        self.assertEqual(second_page["total"], everyone["total"])
        self.assertEqual(len(second_page["items"]), 1)
        self.assertEqual(second_page["items"][0]["position"], 2)
        self.assertEqual(second_page["items"][0]["entity_id"], everyone["items"][1]["entity_id"])

    async def test_a_player_who_hid_their_rank_is_left_out_for_the_public(self):
        """The leaderboard's privacy: a medal table ranks people, and some asked not to be ranked."""
        await self.two_maps()
        alice = self.entity_id(A)
        self.repo.update_player_privacy(alice, True, False)

        public = await self.leaders()
        self.assertTrue(public["hidden_players_excluded"])
        self.assertNotIn(A, {row["target_name"] for row in public["items"]})
        self.assertEqual(public["total"], len(public["items"]))

        admin = await self.as_admin()
        everyone = await self.leaders(client=admin)
        self.assertFalse(everyone["hidden_players_excluded"])
        self.assertIn(A, {row["target_name"] for row in everyone["items"]})

    async def test_a_hidden_profile_is_left_out_too(self):
        await self.two_maps()
        self.repo.update_player_privacy(self.entity_id(B), False, True)
        public = await self.leaders()
        self.assertNotIn(B, {row["target_name"] for row in public["items"]})


class HiddenWinnerTests(AwardSearchBase):
    """
    Alice took ze_a, Bob ze_b, and a third map is being played. A player who hid their rank or their profile keeps the
    place they won - the podium is the one that was given - but a visitor is not told whose it is, and the rankings of
    people leave them out.
    """
    SERVER = "/api/servers/test1"

    async def start(self):          # not asyncSetUp: the fixture's own tests run here too, on a server without awards
        self.first, _second = await self.two_maps()
        self.open = await self.play_a_map("ze_c")
        await self.server.flush()
        self.admin = await self.as_admin()
        self.visitor = test_web_api.WebClient(self.app)

    async def hide(self, target=A, **flags):
        response = await self.admin.patch(f"{self.SERVER}/players/{target}/privacy", flags)
        self.assertEqual(response.status, 200, response.text)

    async def get(self, client, page, **query):
        response = await client.get(f"{self.SERVER}/{page}", **query)
        self.assertEqual(response.status, 200, response.text)
        return response.json()

    async def test_the_latest_awards_are_the_last_period_of_each_kind(self):
        """The server page's Latest awards: ze_b, the last map that closed - not ze_a before it, nor the one played now."""
        await self.start()
        items = (await self.get(self.visitor, "awards/latest"))["items"]
        self.assertEqual(len({item["kind"] for item in items}), len(items))
        of_map = next(item for item in items if item["kind"] == "map")
        self.assertEqual(of_map["scope_target_name"], "ze_b")
        self.assertTrue(of_map["kind_name"])
        periods = (await self.get(self.visitor, "awards/periods", kind="map", limit=1))["items"]
        self.assertEqual({key: value for key, value in of_map.items() if key != "kind_name"}, periods[0])
        # a hidden winner is hidden here too
        await self.hide(B, hide_rank=True)
        shown = str((await self.get(self.visitor, "awards/latest"))["items"])
        self.assertNotIn(B, shown)

    async def podiums(self, client) -> dict:
        """page -> the (rank, value, name, target_name) of best_killer on ze_a, wherever a podium is shown."""
        def rows(winners):
            return [(row["rank"], row["value"], row["name"], row["target_name"]) for row in winners
                    if row.get("award_key", "best_killer") == "best_killer"]

        wall = next(entry for entry in (await self.get(client, "awards/showcase", history=5))["items"]
                    if entry["award_key"] == "best_killer")
        of_map = next(entry for entry in (await self.get(client, "awards/periods", kind="map"))["items"]
                      if entry["period_id"] == self.first)
        history = next(entry for entry in (await self.get(client, "awards/best_killer/history"))["items"]
                       if entry["period_id"] == self.first)
        return {
            "log": rows((await self.get(client, "awards", period_id=self.first))["items"]),
            "period": rows((await self.get(client, f"periods/{self.first}"))["awards"]),
            "open period": rows((await self.get(client, f"periods/{self.open}"))["pending_awards"]),
            "showcase": rows(next(entry["winners"] for entry in wall["history"] if entry["period_id"] == self.first)),
            "periods": rows(next(given["winners"] for given in of_map["awards"]
                                 if given["award_key"] == "best_killer")),
            "history": rows(history["winners"]),
        }

    async def ranked(self, client) -> dict:
        """page -> the players it ranks."""
        return {
            "holders": {row["target_name"] for row in (await self.get(client, "awards/best_killer/history"))["holders"]},
            "period": {row["target_name"] for row in (await self.get(client, f"periods/{self.first}", stat="kills",
                                                                     entity_type="player"))["counters"]},
            "open period": {row["target_name"] for row in (await self.get(client, f"periods/{self.open}", stat="kills",
                                                                          entity_type="player"))["counters"]},
        }

    async def test_the_podium_keeps_the_place_without_the_name(self):
        await self.start()
        for flags in ({"hide_rank": True, "hide_profile": False}, {"hide_rank": False, "hide_profile": True}):
            with self.subTest(**flags):
                await self.hide(hide_rank=False, hide_profile=False)
                before = await self.podiums(self.visitor)
                for page, rows in before.items():
                    self.assertEqual(rows[0], (1, 2.0, "Alice", A), page)
                await self.hide(**flags)
                after = await self.podiums(self.visitor)
                for page, rows in after.items():
                    self.assertEqual(rows, [(1, 2.0, HIDDEN_PLAYER_NAME, None), *before[page][1:]], page)
                self.assertEqual(await self.podiums(self.admin), before)

    async def test_the_rankings_leave_them_out(self):
        await self.start()
        everybody = await self.ranked(self.visitor)
        await self.hide(hide_rank=True)
        for page, players in (await self.ranked(self.visitor)).items():
            self.assertIn(A, everybody[page], page)
            self.assertEqual(players, everybody[page] - {A}, page)
        self.assertEqual(await self.ranked(self.admin), everybody)

    async def test_a_player_who_left_the_running_map_is_hidden_too(self):
        """Out of the daemon's memory, their flags come from the database."""
        await self.start()
        await self.hide(hide_rank=True)
        players = self.server.entity_manager.player_entity_type
        players.remove_entity(players.get_entity_by_targetname(A))
        self.assertNotIn(A, (await self.visitor.get(f"{self.SERVER}/periods/{self.open}")).text)

    async def test_the_filters_of_the_log_do_not_find_them(self):
        await self.start()
        total = (await self.get(self.visitor, "awards"))["total"]
        won = (await self.get(self.visitor, "awards", entity_type="player", target=A))["total"]
        self.assertGreater(won, 0)
        await self.hide(hide_profile=True)
        self.assertEqual((await self.get(self.visitor, "awards"))["total"], total)             # the log itself is as long as it was
        for asked in ({"winner": "alice"}, {"winner": A}, {"entity_type": "player", "target": A}):
            self.assertEqual((await self.get(self.visitor, "awards", **asked))["total"], 0, asked)
            self.assertEqual((await self.get(self.admin, "awards", **asked))["total"], won, asked)

    async def test_the_awards_tab_of_a_public_profile_still_works(self):
        """hide_rank alone leaves the profile public, with the awards on it: its tab is the log of that one player."""
        await self.start()
        won = (await self.get(self.visitor, "awards", entity_type="player", target=A))["total"]
        await self.hide(hide_rank=True)
        self.assertEqual((await self.get(self.visitor, f"players/{A}"))["awards_total"], won)
        tab = await self.get(self.visitor, "awards", entity_type="player", target=A)
        self.assertEqual((tab["total"], {row["name"] for row in tab["items"]}), (won, {"Alice"}))
        self.assertEqual((await self.get(self.visitor, "awards", winner="alice"))["total"], 0)

