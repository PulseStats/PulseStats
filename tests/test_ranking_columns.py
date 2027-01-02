"""
The columns of a type's ranking tables, chosen by an admin (data.ranking_columns) - and KPD in css_default.

Without a choice a listing shows what it always did: the main stats, the infos the pack flagged (#274), and for
players the ranked stat, playtime, activity, the other stats, last seen. With one, exactly those columns in that
order: stats (derived ones too), infos, and the players page's own @playtime / @activity / @last_seen.
"""
from pulsestats.api.web import serializers as ser
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase

PLAYERS = "/api/servers/test1/players"


def keys(payload):
    return [f"{column['kind']}:{column['key']}" for column in payload["columns"]]


class RankingColumnsTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B), death(2, A, B), death(3, B, A))
        await self.server.flush()

    async def test_css_default_puts_kpd_after_kills_and_deaths(self):
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(keys(payload), ["builtin:rank", "builtin:image", "builtin:name", "info:badge", "stat:skill",
                                         "builtin:active_playtime", "builtin:activity", "stat:kills", "stat:deaths",
                                         "stat:kpd", "stat:headshots", "builtin:last_seen"])
        alice = next(row for row in payload["items"] if row["target_name"] == A)
        kpd = next(stat for stat in alice["stats"] if stat["stat_key"] == "kpd")
        self.assertEqual(kpd["value"], 2.0)                        # two kills, one death

    async def test_an_admin_chooses_the_columns_and_their_order(self):
        admin = await self.as_admin()
        changed = await admin.patch("/api/servers/test1/entity-types/player",
                                    {"ranking_columns": ["kpd", "info:country", "@last_seen", "kills"]})
        self.assertEqual(changed.status, 200, changed.text)
        payload = (await self.web.get(PLAYERS, sort="stat")).json()
        # a choice that names none of the row's own columns (saved before they could be chosen) keeps them
        self.assertEqual(keys(payload), ["builtin:rank", "builtin:image", "builtin:name", "stat:kpd",
                                         "info:country", "builtin:last_seen", "stat:kills"])
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["country"])
        self.assertTrue(all("infos" in row for row in payload["items"]))
        # the ranking is still by the server's main stat: a column choice is not a ranking choice
        self.assertEqual(payload["ranked_by"], "skill")

        # back to the defaults: [] clears the choice (the pack's columns)
        cleared = await admin.patch("/api/servers/test1/entity-types/player", {"ranking_columns": []})
        self.assertEqual(cleared.status, 200, cleared.text)
        self.assertNotIn("ranking_columns", cleared.json()["data"])
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(keys(payload)[:7], ["builtin:rank", "builtin:image", "builtin:name", "info:badge",
                                             "stat:skill", "builtin:active_playtime", "builtin:activity"])

    async def test_players_show_no_infos_unless_chosen(self):
        """A player's infos are their profile: no default column (only a pack's `ranking` flag, or a choice)."""
        admin = await self.as_admin()
        await admin.patch("/api/servers/test1/entity-types/player", {"ranking_columns": []})
        payload = (await self.web.get(PLAYERS)).json()
        # css_default flags one: the player's badge (value_config.ranking), and it is the only one
        self.assertEqual([column["info_key"] for column in payload["infos"]], ["badge"])
        self.assertEqual([column["key"] for column in payload["columns"] if column["kind"] == "info"], ["badge"])

    async def test_a_computed_column_reads_the_data_column_as_mysql_hands_it_over(self):
        """
        mysql.connector gives a JSON column as text: a computed column (KPD) of an offline player builds an entity
        from the row, and `dict('{"..."}')` was "dictionary update sequence element #0 has length 1".
        """
        player_type = self.server.entity_manager.player_entity_type
        kills, deaths = player_type.stats["kills"], player_type.stats["deaths"]
        detached = ser.detached_entity(player_type, 99, "76561198000000099", '{"display_name": "Carol"}',
                                       {kills.id: {"value_int": 6}, deaths.id: {"value_int": 3}})
        self.assertEqual(detached.data, {"display_name": "Carol"})
        self.assertEqual(detached.get_stat_value("kills"), 6)

    async def test_a_computed_stat_ranks_like_a_stored_one(self):
        """KPD has no stored value: the API computes it for the whole listing, best first, and pages that."""
        await self.game.push_events(death(4, B, A), death(5, B, A), death(6, B, A))   # Bob: 4 kills, 2 deaths
        await self.server.flush()
        best = (await self.web.get(PLAYERS, sort="stat", stat="kpd")).json()
        self.assertEqual(best["ranked_by"], "kpd")
        self.assertEqual([row["target_name"] for row in best["items"]][:2], [B, A])
        worst = (await self.web.get(PLAYERS, sort="stat", stat="kpd", order="asc")).json()
        self.assertEqual(worst["items"][0]["target_name"], A)
        page = (await self.web.get(PLAYERS, sort="stat", stat="kpd", limit=1, offset=1)).json()
        self.assertEqual([row["target_name"] for row in page["items"]], [A])

        board = (await self.web.get("/api/servers/test1/entity-types/player/leaderboard", stat="kpd")).json()
        self.assertEqual([row["target_name"] for row in board["items"]][:2], [B, A])
        self.assertEqual(board["items"][0]["value"], 2.0)
        listing = (await self.web.get("/api/servers/test1/entity-types/player/entities", stat="kpd")).json()
        self.assertEqual([row["target_name"] for row in listing["items"]][:2], [B, A])
        narrowed = await self.web.get("/api/servers/test1/entity-types/player/entities", stat="kpd", min_value=1)
        self.assertEqual(narrowed.status, 400)

    async def test_a_reader_adds_any_column_for_themselves(self):
        plain = keys((await self.web.get(PLAYERS)).json())
        payload = (await self.web.get(PLAYERS, columns=["suicides", "info:country", "@playtime", "kills", "nope"],
                                      sort="stat", stat="suicides")).json()
        # after the ones everybody sees; one that is there already, or that does not exist, is not added
        self.assertEqual(keys(payload), [*plain, "stat:suicides", "info:country", "builtin:playtime"])
        self.assertEqual(payload["ranked_by"], "suicides")
        for row in payload["items"]:
            self.assertIn("suicides", [stat["stat_key"] for stat in row["stats"]])
        self.assertEqual(keys((await self.web.get(PLAYERS)).json()), plain)                # nobody else's table changed

        board = "/api/servers/test1/entity-types/weapon/leaderboard"
        self.assertEqual(keys((await self.web.get(board, columns=["info:slot", "@created"])).json())[-2:],
                         ["info:slot", "builtin:created"] if "info:slot" not in keys((await self.web.get(board)).json())
                         else [keys((await self.web.get(board)).json())[-1], "builtin:created"])
        clans = (await self.web.get("/api/servers/test1/entity-types/clan/entities",
                                    columns=["member:suicides", "member_avg:suicides"])).json()
        self.assertEqual(keys(clans)[-2:], ["member:suicides", "member_avg:suicides"])
        self.assertIn("suicides", [stat["stat_key"] for stat in clans["players_stats"]])

        for wrong in ("@nope", "info:", "kills; drop"):
            self.assertEqual((await self.web.get(PLAYERS, columns=wrong)).status, 400, wrong)
        self.assertEqual((await self.web.get(PLAYERS, columns=[f"s{n}" for n in range(13)])).status, 422)

    async def test_any_table_ranks_by_an_info(self):
        """A number by its size, a text by its letters, a badge by its place on the ladder; the ones without it last."""
        weapons = self.server.entity_manager.get_entity_type(code="weapon")
        for name, slot, multiplier in (("w_a", "rifle", 2.0), ("w_b", "", 0.5), ("w_c", "Knife", 7.0)):
            await self.server.entity_manager.declare_entity(weapons, name, {})
            await self.server.entity_manager.edit_values("weapon", name, {}, {"slot": slot, "multiplier": multiplier}, {})
        await self.server.flush()

        async def order(path, names, **params):
            payload = (await self.web.get(f"/api/servers/test1/{path}", limit=200, **params)).json()
            return [row["target_name"] for row in payload["items"] if row["target_name"] in names], payload

        ours = ("w_a", "w_b", "w_c")
        for tab in ("entity-types/weapon/entities", "entity-types/weapon/leaderboard"):
            with self.subTest(tab=tab):
                names, payload = await order(tab, ours, sort_info="multiplier")
                self.assertEqual((names, payload["sorted_by_info"]), (["w_c", "w_a", "w_b"], "multiplier"))
                self.assertIn("info:multiplier", keys(payload))                       # what it ranks by is shown
                self.assertEqual((await order(tab, ours, sort_info="multiplier", order="asc"))[0], ["w_b", "w_a", "w_c"])
                self.assertEqual((await order(tab, ours, sort_info="slot", order="asc"))[0][:2], ["w_c", "w_a"])
                self.assertEqual((await self.web.get(f"/api/servers/test1/{tab}", sort_info="nope")).status, 400)
        board = (await order("entity-types/weapon/leaderboard", ours, sort_info="multiplier"))[1]
        self.assertTrue(all(row["value"] is not None for row in board["items"]))

        # the players: by their badge, which is its rung and not its name, and by a text
        players = self.server.entity_manager.player_entity_type
        for target, badge in ((A, "soldier"), (B, "elite")):
            players.get_entity_by_targetname(target).set_info_value("badge", badge)
        for name, needed in (("soldier", 1500), ("elite", 3000)):
            badges = self.server.entity_manager.get_entity_type(code="badge")
            await self.server.entity_manager.declare_entity(badges, name, {})
            badges.get_entity_by_targetname(name).set_info_value("needed", needed)
        self.assertEqual((await order("players", (A, B), sort_info="badge"))[0], [B, A])
        self.assertEqual((await order("players", (A, B), sort_info="badge", order="asc"))[0], [A, B])

    async def test_a_type_ranks_by_how_many_players_prefer_each_one(self):
        from unittest import mock

        from pulsestats.api.web.favourites import FavouriteHolders
        weapons = self.server.entity_manager.get_entity_type(code="weapon")
        for name in ("w_a", "w_b", "w_c"):
            await self.server.entity_manager.declare_entity(weapons, name, {})
        await self.server.flush()
        holders = [FavouriteHolders("weapon", "Favourite weapon", "weapon", {"w_b": [1, 2, 3], "w_c": [4]})]
        with mock.patch("pulsestats.api.web.favourites.favourite_holders", mock.AsyncMock(return_value=holders)):
            for tab in ("entities", "leaderboard"):
                with self.subTest(tab=tab):
                    url = f"/api/servers/test1/entity-types/weapon/{tab}"
                    payload = (await self.web.get(url, sort_favourite="weapon", limit=200)).json()
                    self.assertEqual(payload["sorted_by_favourite"], "weapon")
                    names = [row["target_name"] for row in payload["items"]]
                    self.assertEqual(names[:2], ["w_b", "w_c"])
                    self.assertIn("w_a", names)                                       # nobody's favourite, last
                    worst = (await self.web.get(url, sort_favourite="weapon", order="asc", limit=200)).json()["items"]
                    self.assertEqual([row["target_name"] for row in worst][-2:], ["w_c", "w_b"])
                    self.assertEqual((await self.web.get(url, sort_favourite="nope")).status, 400)
            self.assertEqual((await self.web.get("/api/servers/test1/entity-types/map/entities", sort_favourite="weapon")).status, 400)

    async def test_a_reader_cannot_add_a_hidden_stat(self):
        self.server.entity_manager.player_entity_type.stats["suicides"].is_hidden = True
        self.assertNotIn("stat:suicides", keys((await self.web.get(PLAYERS, columns="suicides")).json()))
        admin = await self.as_admin()
        self.assertIn("stat:suicides", keys((await admin.get(PLAYERS, columns="suicides")).json()))

    async def test_a_wrong_column_is_refused(self):
        admin = await self.as_admin()
        for wrong in (["@nope"], ["info:"], ["kills; drop"]):
            response = await admin.patch("/api/servers/test1/entity-types/player", {"ranking_columns": wrong})
            self.assertEqual(response.status, 400, (wrong, response.text))

    async def test_any_type_and_its_leaderboard(self):
        admin = await self.as_admin()
        changed = await admin.patch("/api/servers/test1/entity-types/weapon",
                                    {"ranking_columns": ["info:slot", "kills", "@playtime"]})
        self.assertEqual(changed.status, 200, changed.text)
        listing = (await self.web.get("/api/servers/test1/entity-types/weapon/entities")).json()
        # @playtime is the players page's own; the picture, the name and the target name come back in front
        self.assertEqual(keys(listing), ["builtin:image", "builtin:name", "info:slot",
                                         "stat:kills", "builtin:created", "builtin:updated"])
        board = (await self.web.get("/api/servers/test1/entity-types/weapon/leaderboard")).json()
        # the ranked stat (kills) is the row's "value", where the choice put it
        self.assertEqual(keys(board), ["builtin:rank", "builtin:image", "builtin:name", "info:slot",
                                       "builtin:value", "builtin:last_seen"])

    async def test_the_row_itself_is_columns_too(self):
        """The picture, the name, the target name, the rank: placed, or left out, like any column."""
        admin = await self.as_admin()
        changed = await admin.patch("/api/servers/test1/entity-types/weapon",
                                    {"ranking_columns": ["@target_name", "kills", "@name", "@created"]})
        self.assertEqual(changed.status, 200, changed.text)
        listing = (await self.web.get("/api/servers/test1/entity-types/weapon/entities")).json()
        self.assertEqual(keys(listing), ["builtin:target_name", "stat:kills", "builtin:name", "builtin:created"])
        board = (await self.web.get("/api/servers/test1/entity-types/weapon/leaderboard")).json()
        # no picture, no rank: the leaderboard shows what was chosen, first seen included (both tabs have the dates)
        self.assertEqual(keys(board), ["builtin:target_name", "builtin:value", "builtin:name", "builtin:created"])
        players = await admin.patch("/api/servers/test1/entity-types/player",
                                    {"ranking_columns": ["@name", "@image", "kpd", "@ip"]})
        self.assertEqual(players.status, 200, players.text)
        payload = (await self.web.get(PLAYERS)).json()
        self.assertEqual(keys(payload), ["builtin:name", "builtin:image", "stat:kpd", "builtin:ip"])

    async def test_both_tabs_show_every_date_column(self):
        """One list for the Entities and the Ranking tabs: a column added there is not silently left out of one."""
        admin = await self.as_admin()
        chosen = ["@rank", "@image", "@name", "kills", "@created", "@updated", "@last_seen", "@target_name"]
        changed = await admin.patch("/api/servers/test1/entity-types/weapon", {"ranking_columns": chosen})
        self.assertEqual(changed.status, 200, changed.text)
        board = (await self.web.get("/api/servers/test1/entity-types/weapon/leaderboard")).json()
        listing = (await self.web.get("/api/servers/test1/entity-types/weapon/entities")).json()
        self.assertEqual(keys(board), ["builtin:rank", "builtin:image", "builtin:name", "builtin:value",
                                       "builtin:created", "builtin:updated", "builtin:last_seen",
                                       "builtin:target_name"])
        self.assertEqual(keys(listing), ["builtin:image", "builtin:name", "stat:kills", "builtin:created",
                                         "builtin:updated", "builtin:last_seen", "builtin:target_name"])
        self.assertIn("created_at", board["items"][0])
        self.assertIn("updated_at", board["items"][0])


class RankedOutsideTheColumnsTests(WebBase):
    """A weapon page's "See all" opens the players page ranked by kills_<weapon>: the stat it ranks by is a column."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game = await self.client()
        await self.game.connect_player(A, "Alice", 1)
        await self.game.connect_player(B, "Bob", 2)
        await self.game.push_events(death(1, A, B))
        await self.server.flush()

    async def test_a_stat_outside_the_columns_is_shown_after_the_player(self):
        payload = (await self.web.get(PLAYERS, sort="stat", stat="kills_ak47")).json()
        self.assertEqual(payload["ranked_by"], "kills_ak47")
        names = keys(payload)
        self.assertIn("stat:kills_ak47", names)
        self.assertEqual(names.index("stat:kills_ak47"), names.index("builtin:name") + 1)
        self.assertIn("builtin:active_playtime", names)        # the players page's own columns stay
        self.assertIn("kills_ak47", [column["stat_key"] for column in payload["stats"]])
