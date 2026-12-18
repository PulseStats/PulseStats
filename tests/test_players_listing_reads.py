"""
The players listing reads its page in the order of its sort column's index, not every player of the server (#752):

* by last seen, first joined, name or a stored stat, the first `offset + limit` players are walked in the index's
  order (STRAIGHT_JOIN, LIMIT): the key of the last one is the edge of the page, and the page is read from the near
  side of it, ties included, ordered and cut as before;
* by activity the walk is of the players offline, and the ones online are added to the near side of its edge;
* not when the walk would read more of the index than the listing has players, nor with a filter that keeps the
  players of one end of it (the ones online, a date range on another column), nor by a stat past the players who
  have a value for it;
* the total is counted once a minute by the route, and never shown below the rows.

tools/ci_db_smoke.py runs both reads on MySQL and checks they give the same rows, page by page, in every order.
"""
import unittest
from datetime import datetime
from unittest import mock

from pulsestats.api.web import repository as repository_module
from pulsestats.api.web.repository import WebRepository
from pulsestats.core.Repository import RankingRules
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase


class RecordingDb:
    """Answers the counts with `total` and `players`, the walk with `found` rows ending at `edge`."""

    def __init__(self, total=75_000, players=140_000, found=50, edge=datetime(2026, 12, 18, 12, 0)):
        self.statements: list[tuple[str, tuple]] = []
        self.total, self.players, self.found, self.edge = total, players, found, edge

    def fetch_one(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        if sql.startswith("SELECT COUNT(*) AS found"):
            return {"found": self.found, "edge": self.edge if self.found else None}
        if sql == "SELECT COUNT(*) AS total FROM pulsestats_players":
            return {"total": self.players}
        return {"total": self.total}

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return []

    def sql(self, start: str) -> list[str]:
        return [sql for sql, _ in self.statements if sql.startswith(start)]


RULES = RankingRules(hide_bots=True, active_since=datetime(2026, 9, 19, 12, 0))


class PageFromIndexTests(unittest.TestCase):
    def test_by_last_seen_the_page_is_read_from_the_edge_of_the_index(self):
        db = RecordingDb()
        WebRepository(db).list_players(1, 3, rules=RULES, limit=50, offset=100)
        (walk, walk_params), (page, page_params) = db.statements[-2:]
        self.assertTrue(walk.startswith("SELECT COUNT(*) AS found, MIN(walk.k) AS edge FROM (SELECT STRAIGHT_JOIN "
                                        "p.last_seen AS k FROM pulsestats_players p JOIN pulsestats_entities e "), walk)
        self.assertTrue(walk.endswith("ORDER BY p.last_seen DESC LIMIT %s) walk"), walk)
        self.assertEqual(walk_params, (1, 3, "BOT%", RULES.active_since, 150))
        chosen = page[page.index("FROM (SELECT"):page.index(") page")]
        self.assertTrue(chosen.startswith("FROM (SELECT STRAIGHT_JOIN e.id FROM pulsestats_players p "), chosen)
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
                self.assertIn(f"ORDER BY {column} ASC LIMIT %s) walk", walk)
                self.assertIn(f" AND {column} <= %s AND ", page)
                self.assertIn(f"ORDER BY {column} ASC, e.id LIMIT %s OFFSET %s) page", page)

    def test_by_a_stat_the_walk_starts_from_its_values(self):
        for descending, column in ((True, "value_int"), (False, "value_real")):
            with self.subTest(descending=descending):
                db = RecordingDb(edge=1234)
                WebRepository(db).list_players(1, 3, sort="stat", descending=descending, sort_stat_id=9,
                                               sort_column=column, rules=RULES)
                (walk, walk_params), (page, page_params) = db.statements[-2:]
                self.assertIn(f"SELECT STRAIGHT_JOIN sv.{column} AS k FROM pulsestats_stat_values sv JOIN "
                              f"pulsestats_entities e ON e.id = sv.entity_id JOIN pulsestats_players p ON "
                              f"p.entity_id = e.id WHERE sv.stat_id = %s AND sv.{column} IS NOT NULL AND ", walk)
                self.assertEqual(walk_params, (9, 1, 3, "BOT%", RULES.active_since, 50))
                way = "DESC" if descending else "ASC"
                self.assertIn(f" AND sv.{column} {'>=' if descending else '<='} %s AND e.server_id = %s", page)
                self.assertIn(f"ORDER BY sv.{column} IS NULL, sv.{column} {way}, e.id LIMIT %s OFFSET %s) page",
                              page)
                # the page's rows join their value again, as before
                self.assertIn(") page JOIN pulsestats_entities e ON e.id = page.id JOIN pulsestats_players p ON "
                              "p.entity_id = e.id LEFT JOIN pulsestats_stat_values sv ", page)
                self.assertEqual(page_params, (9, 1234, 1, 3, "BOT%", RULES.active_since, 50, 0, 9))

    def test_a_listing_that_keeps_few_of_the_index_is_read_as_before(self):
        """A country of 20 players among 140k: walking the index for 50 of them would read all of it."""
        for total in (20, 3_000):
            with self.subTest(total=total):
                db = RecordingDb(total=total)
                WebRepository(db).list_players(1, 3, info_id=4, info_value="LU", rules=RULES)
                self.assertEqual(db.sql("SELECT COUNT(*) AS found"), [])
                self.assertIn("FROM (SELECT e.id FROM pulsestats_entities e JOIN pulsestats_players p",
                              db.statements[-1][0])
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
                              ("activity", dict(online=True)), ("activity", dict(joined_since=since)),
                              ("playtime", {}), ("active_playtime", {})):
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
                self.assertIn("FROM (SELECT STRAIGHT_JOIN e.id AS id FROM pulsestats_players p JOIN pulsestats_entities e "
                              f"ON e.id = p.entity_id WHERE 1 = 1 AND p.last_seen {'>=' if descending else '<='} %s "
                              "AND e.server_id = %s", page)
                self.assertIn(" UNION SELECT DISTINCT s.player_id AS id FROM pulsestats_player_sessions s WHERE "
                              "s.server_id = %s AND s.disconnected_at IS NULL) near JOIN pulsestats_entities e ON "
                              "e.id = near.id", page)
                self.assertEqual(page_params, (db.edge, 1, 3, "BOT%", RULES.active_since, 1, 1, 3, "BOT%",
                                               RULES.active_since, 50, 0))
        db = RecordingDb(found=0)                       # nobody offline: the ones online only
        WebRepository(db).list_players(1, 3, sort="activity", rules=RULES)
        self.assertIn("FROM (SELECT DISTINCT s.player_id AS id FROM pulsestats_player_sessions s WHERE s.server_id = %s",
                      db.statements[-1][0])
        self.assertEqual(db.statements[-1][1], (1, 1, 3, "BOT%", RULES.active_since, 50, 0))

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
        self.assertEqual(walk_params, (1, 3, 4, "FR", "BOT%", RULES.active_since, 50))
        WebRepository(db).players_total(1, 3, info_id=4, info_value="FR", online=True)
        self.assertIn("AND EXISTS(SELECT 1 FROM pulsestats_player_sessions s3 WHERE s3.player_id = e.id "
                      "AND s3.disconnected_at IS NULL) AND EXISTS(SELECT 1 FROM pulsestats_info_values iv ",
                      db.statements[-1][0])

    def test_by_a_stat_a_page_past_the_valued_players_is_read_as_before(self):
        db = RecordingDb(found=30)
        WebRepository(db).list_players(1, 3, sort="stat", sort_stat_id=9, sort_column="value_int", rules=RULES)
        self.assertEqual(len(db.sql("SELECT COUNT(*) AS found")), 1)
        self.assertIn("FROM (SELECT e.id FROM pulsestats_entities e JOIN pulsestats_players p ON p.entity_id = e.id "
                      "LEFT JOIN pulsestats_stat_values sv", db.statements[-1][0])

    def test_a_short_walk_is_the_whole_listing_and_an_empty_one_reads_nothing_more(self):
        db = RecordingDb(found=30)
        WebRepository(db).list_players(1, 3, rules=RULES)
        self.assertIn("AND p.last_seen >= %s AND", db.statements[-1][0])
        db = RecordingDb(found=0)
        self.assertEqual(WebRepository(db).list_players(1, 3, rules=RULES), ([], 75_000))
        self.assertTrue(db.statements[-1][0].startswith("SELECT COUNT(*) AS found"), db.statements[-1][0])

    def test_a_total_given_is_not_counted_again_and_the_table_is_counted_once(self):
        db = RecordingDb()
        repository = WebRepository(db)
        self.assertEqual(repository.list_players(1, 3, rules=RULES, total=42_000)[1], 42_000)
        self.assertEqual(repository.list_players(1, 3, rules=RULES, total=42_000)[1], 42_000)
        self.assertEqual(db.sql("SELECT COUNT(*) AS total FROM pulsestats_entities"), [])
        self.assertEqual(len(db.sql("SELECT COUNT(*) AS total FROM pulsestats_players")), 1)
        with mock.patch.object(repository_module, "PLAYERS_TABLE_SECONDS", 0.0):
            repository.list_players(1, 3, rules=RULES, total=42_000)
        self.assertEqual(len(db.sql("SELECT COUNT(*) AS total FROM pulsestats_players")), 2)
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

    async def test_the_total_is_counted_once_a_minute_and_never_below_the_rows(self):
        url = "/api/servers/test1/players"
        with mock.patch.object(self.web_repo, "players_total", wraps=self.web_repo.players_total) as counted:
            first = (await self.web.get(url)).json()
            again = (await self.web.get(url, sort="stat", order="asc")).json()
            self.assertEqual(counted.call_count, 1)
            self.assertEqual((first["total"], again["total"]), (2, 2))
            await self.web.get(url, search="Ali")                    # another search: its own total
            self.assertEqual(counted.call_count, 2)
        self.context._cache.clear()
        with mock.patch.object(self.web_repo, "players_total", return_value=1):     # kept from before a join
            self.assertEqual((await self.web.get(url)).json()["total"], 2)


if __name__ == "__main__":
    unittest.main()
