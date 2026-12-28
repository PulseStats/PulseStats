"""
The players listing reads its page in the order of its sort column's index, not every player of the server (#752):

* by last seen, first joined, name or a stored stat, the first `offset + limit` players are walked in the index's
  order (STRAIGHT_JOIN, FORCE INDEX, LIMIT): the key of the last one is the edge of the page, and the page is read
  from the near side of it, ties included, ordered and cut as before;
* the walk reads at most four times the entries it should need, and a fiftieth of the server's players
  (players_walk_bound()): the key of the entry past them bounds it. A walk that comes back short - a server newer or older than the others has its players
  past the bound - and a page that comes back short are read as before;
* by activity the walk is of the players offline, and the ones online are added to the near side of its edge;
* not when the listing keeps too few of the index to meet the page within the bound, nor with a filter that keeps
  the players of one end of it (the ones online, a date range on another column), nor in a narrow range of the key
  (a date range by the same date) that the listing reads from the index already;
* the total is counted once a minute by the route, and never shown below the rows.

tools/ci_db_smoke.py runs both reads on MySQL and checks they give the same rows, page by page, in every order.
"""
import unittest
from datetime import datetime
from unittest import mock

from pulsestats.api.web import repository as repository_module
from pulsestats.api.web.repository import WebRepository, players_walk_bound
from pulsestats.core.Repository import RankingRules
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase

SIZES = "SELECT (SELECT COUNT(*) FROM pulsestats_players) AS players"


class RecordingDb:
    """
    Answers the counts with `total`, the sizes with `players` (the table) and `listed` (the server's), the walk with
    `found` rows ending at `edge`, and a page with `rows` rows.
    """

    def __init__(self, total=75_000, players=167_000, listed=140_000, found=10 ** 6,
                 edge=datetime(2026, 12, 18, 12, 0), rows=50):
        self.statements: list[tuple[str, tuple]] = []
        self.total, self.players, self.listed, self.found, self.edge = total, players, listed, found, edge
        self.rows = rows

    def fetch_one(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        if sql.startswith("SELECT COUNT(*) AS found"):
            found = min(self.found, params[-1])         # the walk's LIMIT
            return {"found": found, "edge": self.edge if found else None}
        if sql.startswith(SIZES):
            return {"players": self.players, "listed": self.listed}
        return {"total": self.total}

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return [{"id": n, "data": "{}"} for n in range(self.rows)]

    def sql(self, start: str) -> list[str]:
        return [sql for sql, _ in self.statements if sql.startswith(start)]


RULES = RankingRules(hide_bots=True, active_since=datetime(2026, 9, 19, 12, 0))
OLD_PAGE = "FROM (SELECT e.id FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id "


class WalkBoundTests(unittest.TestCase):
    def test_the_walk_is_bounded_by_the_servers_players_and_tried_when_it_should_meet_the_page(self):
        # a server of 140k players among 167k, 75k listed: a page of 50 is met after ~112 entries, read up to 448
        self.assertEqual(players_walk_bound(50, 167_000, 75_000, 140_000), 448)
        # page 11: ~1,225 entries, at most a fiftieth of the server's players, 2,800; page 21: ~2,338, over half of it
        self.assertEqual(players_walk_bound(550, 167_000, 75_000, 140_000), 2_800)
        self.assertIsNone(players_walk_bound(1_050, 167_000, 75_000, 140_000))
        # a country of 6,000 of them: ~1,392 entries, under half of the 2,800; of 5,000: ~1,670, over it
        self.assertEqual(players_walk_bound(50, 167_000, 6_000, 140_000), 2_800)
        self.assertIsNone(players_walk_bound(50, 167_000, 5_000, 140_000))
        # a newer or older server of 10k players among 187k: their players can be anywhere in the index, so the
        # walk could cross the whole table for them - it is not tried (it would be bounded to 200 entries)
        self.assertIsNone(players_walk_bound(50, 187_000, 10_000, 10_000))
        self.assertIsNone(players_walk_bound(50, 167_000, 4_525, 8_200))
        self.assertIsNone(players_walk_bound(50, 167_000, 0, 140_000))
        self.assertIsNone(players_walk_bound(50, 0, 0, 0))

    def test_a_narrow_range_of_the_key_is_read_as_before(self):
        """Seen in the last day by last seen: the listing's own plan reads those ~11.7k entries in order already."""
        self.assertIsNone(players_walk_bound(50, 167_000, 9_800, 140_000, spanned=True))
        self.assertEqual(players_walk_bound(50, 167_000, 9_800, 140_000), 2_800)
        # seen in the last 30 days: ~53k entries, the listing sorted them
        self.assertEqual(players_walk_bound(50, 167_000, 44_522, 140_000, spanned=True), 752)
        db = RecordingDb(total=9_800)
        WebRepository(db).list_players(1, 3, seen_since=datetime(2026, 12, 17, 12), rules=RankingRules(hide_bots=True))
        self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])

    def test_a_small_server_is_read_as_before(self):
        db = RecordingDb(total=10_000, players=187_000, listed=10_000)
        for sort in ("last_seen", "first_joined", "name", "activity"):
            WebRepository(db).list_players(1, 3, sort=sort, rules=RankingRules(hide_bots=True))
        self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])


class PageFromIndexTests(unittest.TestCase):
    def test_by_last_seen_the_page_is_read_from_the_edge_of_the_index(self):
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, rules=RULES, limit=50, offset=100)
        (walk, walk_params), (page, page_params) = db.statements[-2:]
        self.assertEqual(walk, (
            "SELECT COUNT(*) AS found, MIN(walk.k) AS edge FROM (SELECT STRAIGHT_JOIN p.last_seen AS k FROM "
            "(SELECT CASE WHEN (SELECT 1 FROM pulsestats_players FORCE INDEX (idx_players_last_seen) WHERE 1 = 1 AND "
            "last_seen >= %s ORDER BY last_seen DESC LIMIT 1 OFFSET %s) IS NULL THEN (SELECT MIN(last_seen) FROM "
            "pulsestats_players FORCE INDEX (idx_players_last_seen) WHERE 1 = 1 AND last_seen >= %s) ELSE (SELECT "
            "last_seen FROM pulsestats_players FORCE INDEX (idx_players_last_seen) WHERE 1 = 1 AND last_seen >= %s "
            "ORDER BY last_seen DESC LIMIT 1 OFFSET %s) END AS b) bound JOIN pulsestats_players p FORCE INDEX "
            "(idx_players_last_seen) JOIN pulsestats_entities e ON e.id = p.entity_id WHERE 1 = 1 AND "
            "p.last_seen >= bound.b AND "
            "e.server_id = %s AND e.type_id = %s "
            "AND p.hide_profile = 0 AND e.target_name NOT LIKE %s AND (p.entity_id IS NULL OR p.last_seen IS NULL "
            "OR p.last_seen >= %s) ORDER BY p.last_seen DESC LIMIT %s) walk"))
        self.assertEqual(walk_params, (RULES.active_since, 1_336, RULES.active_since, RULES.active_since, 1_336, 1, 3,
                                       "BOT%", RULES.active_since, 150))
        chosen = page[page.index("FROM (SELECT"):page.index(") page")]
        self.assertTrue(chosen.startswith("FROM (SELECT STRAIGHT_JOIN e.id FROM pulsestats_players p FORCE INDEX "
                                          "(idx_players_last_seen) "), chosen)
        self.assertIn(" AND p.last_seen >= %s AND e.server_id = %s", chosen)
        self.assertTrue(chosen.endswith("ORDER BY p.last_seen DESC, e.id LIMIT %s OFFSET %s"), chosen)
        self.assertEqual(page_params, (db.edge, 1, 3, "BOT%", RULES.active_since, 50, 100))
        self.assertTrue(page.endswith("ORDER BY p.last_seen DESC, e.id"), page)

    def test_from_the_lowest_the_edge_is_the_highest_key_walked(self):
        for sort, column in (("last_seen", "p.last_seen"), ("first_joined", "p.first_joined"),
                             ("name", "p.current_name")):
            with self.subTest(sort=sort):
                db = RecordingDb(edge="name1")
                WebRepository(db).list_players(1, 3, sort=sort, descending=False,
                                               rules=RankingRules(hide_bots=True))
                walk, page = db.statements[-2][0], db.statements[-1][0]
                self.assertTrue(walk.startswith("SELECT COUNT(*) AS found, MAX(walk.k)"), walk)
                self.assertIn(f"ORDER BY {column[2:]} ASC LIMIT 1 OFFSET %s) IS NULL THEN (SELECT MAX({column[2:]}) ",
                              walk)
                self.assertIn(f"ORDER BY {column[2:]} ASC LIMIT 1 OFFSET %s) END AS b) bound", walk)
                self.assertIn(f" AND {column} <= bound.b AND ", walk)
                self.assertIn(f"ORDER BY {column} ASC LIMIT %s) walk", walk)
                self.assertIn(f" AND {column} <= %s AND ", page)
                self.assertIn(f"ORDER BY {column} ASC, e.id LIMIT %s OFFSET %s) page", page)

    def test_the_walk_starts_in_the_range_its_filters_keep(self):
        since, before = datetime(2026, 12, 11), datetime(2026, 12, 17)
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, seen_since=since, seen_before=before, rules=RULES)
        walk, walk_params = db.statements[-2]
        self.assertIn("WHERE 1 = 1 AND last_seen >= %s AND last_seen >= %s AND last_seen <= %s ORDER BY last_seen "
                      "DESC LIMIT 1 OFFSET %s) IS NULL", walk)
        self.assertEqual(walk_params[:11], (since, RULES.active_since, before, 448) + (since, RULES.active_since, before)
                         + (since, RULES.active_since, before, 448))
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, sort="first_joined", joined_since=since, joined_before=before,
                                       rules=RULES)
        walk, walk_params = db.statements[-2]
        self.assertIn("FROM pulsestats_players FORCE INDEX (idx_players_first_joined) WHERE 1 = 1 AND first_joined "
                      ">= %s AND first_joined <= %s ORDER BY first_joined DESC LIMIT 1 OFFSET %s) IS NULL", walk)
        self.assertEqual(walk_params[:7], (since, before, 448, since, before, since, before))

    def test_by_a_stat_the_walk_starts_from_its_values(self):
        for descending, column in ((True, "value_int"), (False, "value_real")):
            with self.subTest(descending=descending):
                db = RecordingDb(edge=1234)
                WebRepository(db).list_players(1, 3, sort="stat", descending=descending, sort_stat_id=9,
                                               sort_column=column, rules=RULES)
                (walk, walk_params), (page, page_params) = db.statements[-2:]
                index = "idx_leaderboard_int" if column == "value_int" else "idx_leaderboard_real"
                way = "DESC" if descending else "ASC"
                far = "MIN" if descending else "MAX"
                values = f"pulsestats_stat_values FORCE INDEX ({index}) WHERE stat_id = %s"
                # no IS NOT NULL in the bound (MySQL would sort every value from the lowest), and an entry there
                # without a value leaves it NULL - an empty range - rather than the far end (COALESCE did, #761)
                self.assertIn(f"FROM (SELECT CASE WHEN (SELECT 1 FROM {values} ORDER BY {column} {way} LIMIT 1 "
                              f"OFFSET %s) IS NULL THEN (SELECT {far}({column}) FROM {values}) ELSE (SELECT {column} "
                              f"FROM {values} ORDER BY {column} {way} LIMIT 1 OFFSET %s) END AS b) bound JOIN "
                              f"pulsestats_stat_values sv FORCE INDEX "
                              f"({index}) JOIN pulsestats_entities e ON e.id = sv.entity_id JOIN pulsestats_players p "
                              f"ON p.entity_id = e.id WHERE sv.stat_id = %s AND sv.{column} IS NOT NULL AND "
                              f"sv.{column} {'>=' if descending else '<='} bound.b AND ", walk)
                # the values are the server's (140k): ~94 entries to meet the page, read up to 376
                self.assertEqual(walk_params, (9, 376, 9, 9, 376, 9, 1, 3, "BOT%", RULES.active_since, 50))
                self.assertIn(f" AND sv.{column} {'>=' if descending else '<='} %s AND e.server_id = %s", page)
                self.assertIn(f"ORDER BY sv.{column} IS NULL, sv.{column} {way}, e.id LIMIT %s OFFSET %s) page",
                              page)
                # the page's rows join their value again, as before
                self.assertIn(") page JOIN pulsestats_entities e ON e.id = page.id JOIN pulsestats_players p ON "
                              "p.entity_id = e.id LEFT JOIN pulsestats_stat_values sv ", page)
                self.assertEqual(page_params, (9, 1234, 1, 3, "BOT%", RULES.active_since, 50, 0, 9))

    def test_a_listing_that_keeps_few_of_the_index_is_read_as_before(self):
        """A country of 20 players among 167k: walking the index for 50 of them would read all of it."""
        for total in (20, 2_000):
            with self.subTest(total=total):
                db = RecordingDb(total=total)
                WebRepository(db).list_players(1, 3, info_id=4, info_value="LU", rules=RULES)
                self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])
                self.assertIn(OLD_PAGE, db.statements[-1][0])
        db = RecordingDb(total=60_000)
        WebRepository(db).list_players(1, 3, rules=RULES, offset=30_000)          # a deep page: half the index
        self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])
        db = RecordingDb(total=0)
        WebRepository(db).list_players(1, 3, rules=RULES)
        self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])

    def test_a_filter_at_one_end_of_the_index_is_read_as_before(self):
        since = datetime(2026, 12, 11)
        for sort, filters in (("last_seen", dict(online=True)), ("name", dict(online=True)),
                              ("last_seen", dict(joined_since=since)), ("last_seen", dict(joined_before=since)),
                              ("first_joined", dict(seen_since=since)), ("stat", dict(seen_before=since)),
                              ("name", dict(joined_since=since)), ("last_seen", dict(entity_ids=[5, 6])),
                              ("name", dict(search="name1")), ("first_joined", dict(descending=False)),
                              ("activity", dict(online=True)), ("activity", dict(joined_since=since))):
            with self.subTest(sort=sort, **{name: str(value) for name, value in filters.items()}):
                db = RecordingDb()
                WebRepository(db).list_players(1, 3, sort=sort, sort_stat_id=9 if sort == "stat" else None,
                                               sort_column="value_int" if sort == "stat" else None, rules=RULES,
                                               **filters)
                self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])
        # its own column's range is where the walk starts: the players last seen this week, by last seen
        for sort, filters in (("last_seen", dict(seen_since=since)), ("first_joined", dict(joined_since=since)),
                              ("last_seen", dict(online=False)), ("last_seen", dict(search="name1")),
                              ("first_joined", dict(descending=False, rules=RankingRules(hide_bots=True)))):
            with self.subTest(sort=sort, **{name: str(value) for name, value in filters.items()}):
                db = RecordingDb()
                WebRepository(db).list_players(1, 3, sort=sort, **{"rules": RULES, **filters})
                self.assertEqual(len(db.sql("SELECT COUNT(*) AS found")), 1)

    def test_by_activity_the_ones_online_are_added_to_the_near_side_of_the_edge(self):
        for descending in (True, False):
            with self.subTest(descending=descending):
                db = RecordingDb()
                WebRepository(db).list_players(1, 3, sort="activity", descending=descending, rules=RULES)
                (walk, walk_params), (page, page_params) = db.statements[-2:]
                self.assertIn("AND (SELECT COUNT(*) FROM pulsestats_player_sessions s8 WHERE s8.player_id = e.id "
                              f"AND s8.disconnected_at IS NULL) = 0 ORDER BY p.last_seen "
                              f"{'DESC' if descending else 'ASC'} LIMIT %s) walk", walk)
                self.assertIn("FROM (SELECT STRAIGHT_JOIN e.id AS id FROM pulsestats_players p FORCE INDEX "
                              "(idx_players_last_seen) JOIN pulsestats_entities e ON e.id = p.entity_id WHERE 1 = 1 "
                              f"AND p.last_seen {'>=' if descending else '<='} %s AND e.server_id = %s", page)
                self.assertIn(" UNION SELECT DISTINCT s.player_id AS id FROM pulsestats_player_sessions s WHERE "
                              "s.server_id = %s AND s.disconnected_at IS NULL) near JOIN pulsestats_entities e ON "
                              "e.id = near.id", page)
                self.assertEqual(page_params, (db.edge, 1, 3, "BOT%", RULES.active_since, 1, 1, 3, "BOT%",
                                               RULES.active_since, 50, 0))

    def test_the_walk_counts_what_the_listing_asks_with_exists(self):
        """MariaDB turned the EXISTS of a walk into a table of every country or open session first (18/12/2026)."""
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, sort="name", info_id=4, info_value="FR", online=False, rules=RULES)
        (walk, walk_params), (page, _) = db.statements[-2:]
        for sql in (walk, page[page.index("FROM (SELECT"):page.index(") page")]):
            self.assertNotIn("EXISTS", sql)
            self.assertIn("(SELECT COUNT(*) FROM pulsestats_player_sessions s3 WHERE s3.player_id = e.id "
                          "AND s3.disconnected_at IS NULL) = 0", sql)
            self.assertIn("(SELECT COUNT(*) FROM pulsestats_info_values iv WHERE iv.entity_id = e.id AND "
                          "iv.info_id = %s AND JSON_UNQUOTE(iv.info_value) = %s) > 0", sql)
        self.assertEqual(walk_params, (448, 448, 1, 3, 4, "FR", "BOT%", RULES.active_since, 50))
        WebRepository(db).players_total(1, 3, info_id=4, info_value="FR", online=True)
        self.assertIn("AND EXISTS(SELECT 1 FROM pulsestats_player_sessions s3 WHERE s3.player_id = e.id "
                      "AND s3.disconnected_at IS NULL) AND EXISTS(SELECT 1 FROM pulsestats_info_values iv ",
                      db.statements[-1][0])

    def test_a_walk_that_comes_back_short_is_read_as_before(self):
        """
        The players of a server newer or older than the others are past the bound, a listing can end before it,
        and by a stat the page can reach the players without a value: the page is read as it always was.
        """
        for sort in ("last_seen", "first_joined", "name", "activity", "stat"):
            for found in (0, 30):
                with self.subTest(sort=sort, found=found):
                    db = RecordingDb(found=found)
                    WebRepository(db).list_players(1, 3, sort=sort, sort_stat_id=9 if sort == "stat" else None,
                                                   sort_column="value_int" if sort == "stat" else None, rules=RULES)
                    self.assertTrue(db.statements[-2][0].startswith("SELECT COUNT(*) AS found"))
                    self.assertIn(OLD_PAGE, db.statements[-1][0])
                    self.assertEqual(len(db.statements), 4)     # the total, the sizes, the walk, the page

    def test_a_page_that_comes_back_short_is_read_again_as_before(self):
        """A value of the page changed between the walk and the page: 49 rows where the walk saw 50."""
        db = RecordingDb(rows=49)
        rows, _ = WebRepository(db).list_players(1, 3, rules=RULES)
        self.assertEqual(len(rows), 49)
        (walked, _), (old, _) = db.statements[-2:]
        self.assertIn("FROM (SELECT STRAIGHT_JOIN e.id FROM pulsestats_players p FORCE INDEX", walked)
        self.assertIn(OLD_PAGE, old)
        db = RecordingDb(rows=49)
        WebRepository(db).list_players(1, 3, rules=RULES, info_id=4, info_value="LU", total=20)
        self.assertEqual(len(db.sql("SELECT e.id")), 1)          # read as before already: once

    def test_a_total_given_is_not_counted_again_and_the_sizes_are_counted_once(self):
        db = RecordingDb()
        repository = WebRepository(db)
        self.assertEqual(repository.list_players(1, 3, rules=RULES, total=42_000)[1], 42_000)
        self.assertEqual(repository.list_players(1, 3, rules=RULES, total=42_000)[1], 42_000)
        self.assertEqual(db.sql("SELECT COUNT(*) AS total FROM pulsestats_entities"), [])
        self.assertEqual(len(db.sql(SIZES)), 1)
        self.assertEqual(db.sql(SIZES)[0], "SELECT (SELECT COUNT(*) FROM pulsestats_players) AS players, "
                                           "(SELECT COUNT(*) FROM pulsestats_entities WHERE type_id = %s) AS listed")
        repository.list_players(2, 5, rules=RULES, total=42_000)                  # another server: its own
        self.assertEqual(len(db.sql(SIZES)), 2)
        with mock.patch.object(repository_module, "PLAYERS_TABLE_SECONDS", 0.0):
            repository.list_players(1, 3, rules=RULES, total=42_000)
        self.assertEqual(len(db.sql(SIZES)), 3)
        self.assertEqual(repository.players_total(1, 3, rules=RULES), 75_000)
        self.assertEqual(db.statements[-1][1], (1, 3, "BOT%", RULES.active_since))


class PlayersTotalTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.game_client = await self.client()
        await self.game_client.connect_player(A, "Alice", 1)
        await self.game_client.connect_player(B, "Bob", 2)
        await self.game_client.push_events(death(1, A, B), death(2, B, A))
        await self.server.flush()

    async def test_the_order_by_playtime_is_kept_and_who_is_listed_is_not(self):
        """It adds up every session of the server: seconds of work, at every page of the listing."""
        ids = {target: eid for (_type, target), eid in self.repo.entities.items()}
        now = datetime(2026, 12, 18, 12, 0)
        for target, total, active in ((A, 100, 10), (B, 60, 50)):
            self.repo.sessions[900 + total] = {
                "id": 900 + total, "server_id": 1, "player_id": ids[target], "connected_at": now, "disconnected_at": now,
                "last_seen": now, "state": "active", "live_seconds": None,
                "session_seconds": {"total": total, "active": active}, "session_stats": None}
        reads = mock.Mock(wraps=self.web_repo.players_playtimes)
        self.web_repo.players_playtimes = reads

        async def listed(**query):
            payload = (await self.web.get("/api/servers/test1/players", **query)).json()
            return [row["target_name"] for row in payload["items"]], payload["total"]
        for sort, first, last in (("playtime", A, B), ("active_playtime", B, A)):
            self.assertEqual(await listed(sort=sort), ([first, last], 2))
            self.assertEqual(await listed(sort=sort, order="asc"), ([last, first], 2))
            self.assertEqual(await listed(sort=sort, limit=1, offset=1), ([last], 2))
        self.repo.update_player_privacy(ids[A], True, False)                    # hidden since the order was made
        self.assertEqual(await listed(sort="playtime"), ([B], 1))
        self.assertEqual(reads.call_count, 1)

    async def test_the_total_is_counted_once_a_minute_and_never_below_the_rows(self):
        url = "/api/servers/test1/players"
        with mock.patch.object(self.web_repo, "players_total", wraps=self.web_repo.players_total) as counted:
            first = (await self.web.get(url)).json()
            again = (await self.web.get(url, sort="stat", order="asc")).json()
            self.assertEqual(counted.call_count, 1)
            self.assertEqual((first["total"], again["total"]), (2, 2))
        self.context._cache.clear()
        with mock.patch.object(self.web_repo, "players_total", return_value=1):     # kept from before a join
            self.assertEqual((await self.web.get(url)).json()["total"], 2)

    async def test_a_search_is_counted_with_its_page_and_kept_nowhere(self):
        """Every text typed would be a key of its own in the cache the other pages share."""
        url = "/api/servers/test1/players"
        with mock.patch.object(self.web_repo, "players_total", wraps=self.web_repo.players_total) as counted:
            for text in ("Ali", "Ali", "Bo"):
                self.assertEqual((await self.web.get(url, search=text)).json()["total"], 1)
            self.assertEqual(counted.call_count, 0)
        self.assertFalse([key for key in self.context._cache if key[0] == "players_total"])

    async def test_an_admin_and_a_visitor_are_counted_apart(self):
        """An admin's listing holds the hidden profiles: a visitor is never answered the admin's total."""
        url = "/api/servers/test1/players"
        with mock.patch.object(self.web_repo, "players_total", wraps=self.web_repo.players_total) as counted:
            await self.web.get(url)
            await self.as_admin()
            await self.web.get(url)
            await self.web.get(url)
        self.assertEqual([call.kwargs["include_hidden"] for call in counted.call_args_list], [False, True])

if __name__ == "__main__":
    unittest.main()
