"""
The two public pages that read every stat change there is: the ranking of one reason, and the biggest gains and losses
of a group's players. tools/ci_db_smoke.py checks MySQL accepts the ranking.
"""
from pulsestats.api.web.repository import WebRepository
from pulsestats.utils.common import utcnow
from tests.WebClient import WebClient
from tests.test_integration import A
# the module, not the class: a TestCase imported by name is collected (and run) a second time in this file
from tests import test_country_combined_stats

CHANGES = "/api/servers/test1/entities/country/FR/stat-changes"
RANKING = "/api/servers/test1/entity-types/player/stat-change-ranking"


class RecordingDb:
    def __init__(self, rows):
        self.rows = rows
        self.statements: list[tuple[str, tuple]] = []

    def fetch_all(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return [dict(row) for row in self.rows]

    def fetch_one(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return {"n": len(self.rows)}


class StatChangeCostTests(test_country_combined_stats.CountryCombinedStatsTests):
    async def test_a_reason_is_added_up_once_and_before_the_names(self):
        db = RecordingDb([{"entity_id": 7, "total": 3.0, "gained": 4.0, "lost": 1.0, "changes": 5, "ranked": 12}])
        rows, total = WebRepository(db).stat_change_ranking(1, 9, "player_death", 3, "gained", 50, 0, [7, 8])
        self.assertEqual((rows, total), ([{"entity_id": 7, "total": 3.0, "gained": 4.0, "lost": 1.0, "changes": 5}], 12))
        (sql, params), = db.statements
        added_up = sql[sql.index("FROM (") + 6:sql.index(") g ")]
        self.assertIn("GROUP BY sc.entity_id", added_up)
        self.assertNotIn("JOIN", added_up)
        # who may be ranked is asked of the totals, before the page is cut
        self.assertLess(sql.index("p.hide_rank = 0"), sql.index("ORDER BY g.gained DESC, g.entity_id LIMIT"))
        self.assertEqual(params, (1, 9, "player_death", 7, 8, 3, 50, 0))

    async def test_the_whole_log_is_read_in_its_own_order(self):
        narrowed = ({"reason": "player_death"}, {"entity_ids": [7]}, {"since": utcnow()}, {"until": utcnow()},
                    {"period_ids": [3]})
        for asked in ({}, *narrowed):
            db = RecordingDb([])
            WebRepository(db).stat_change_ranking(1, 9, **{"reason": None, "type_id": 3, **asked})
            self.assertEqual("FORCE INDEX (PRIMARY)" in db.statements[0][0], not asked, asked)

    async def test_the_biggest_changes_of_a_group_are_sorted_once_a_minute(self):
        calls = []
        changes = self.web_repo.player_stat_changes

        def recorded(*args, **kwargs):
            calls.append(kwargs["order"])
            return changes(*args, **kwargs)

        self.web_repo.player_stat_changes = recorded
        for order in ("gained", "lost", "newest"):
            first, again = [(await self.web.get(CHANGES, order=order)).json() for _ in range(2)]
            self.assertTrue(first["items"])
            self.assertEqual(first, again)
        self.assertEqual(calls, ["gained", "lost", "newest", "newest"])
        # another page, another reason: not the same answer
        self.assertEqual(len((await self.web.get(CHANGES, order="gained", limit=1)).json()["items"]), 1)
        self.assertEqual((await self.web.get(CHANGES, order="gained", reason="nothing_like_it")).json()["items"], [])
        self.assertEqual(len(calls), 6)

        # whose each one was is not part of what is kept: a profile hidden since is not named
        named = {item["player"]["target_name"] for item in (await self.web.get(CHANGES, order="gained")).json()["items"]}
        self.assertIn(A, named)
        alice = next(eid for (_type, target), eid in self.repo.entities.items() if target == A)
        self.repo.update_player_privacy(alice, False, True)
        items = (await self.web.get(CHANGES, order="gained")).json()["items"]
        self.assertNotIn(A, {item["player"]["target_name"] for item in items if item["player"]})
        self.assertEqual(len(calls), 6)

    async def test_the_ranking_of_the_whole_log_is_made_once_a_minute(self):
        calls = []
        ranking = self.web_repo.stat_change_ranking

        def recorded(*args, **kwargs):
            calls.append(args)
            return ranking(*args, **kwargs)

        self.web_repo.stat_change_ranking = recorded
        first, again = [(await self.web.get(RANKING)).json() for _ in range(2)]
        self.assertTrue(first["items"])
        self.assertEqual(first, again)
        self.assertEqual(len(calls), 1)
        # another order, page or reason is another answer, and a ranking narrowed to a group is not kept
        for asked in ({"order": "lost"}, {"limit": 1}, {"reason": "player_death"}):
            await self.web.get(RANKING, **asked)
        self.assertEqual(len(calls), 4)
        for _ in range(2):
            await self.web.get(RANKING, group_type="country", group="FR")
        self.assertEqual(len(calls), 6)

    async def test_the_kept_ranking_never_shows_who_hides(self):
        self.assertIn(A, [item["target_name"] for item in (await self.web.get(RANKING)).json()["items"]])
        alice = next(eid for (_type, target), eid in self.repo.entities.items() if target == A)
        self.repo.update_player_privacy(alice, True, False)
        self.assertNotIn(A, [item["target_name"] for item in (await self.web.get(RANKING)).json()["items"]])
        # who may see the hidden players has an answer of their own, and leaves the visitors' as it is
        self.assertEqual((await self.as_admin()).app, self.app)
        self.assertIn(A, [item["target_name"] for item in (await self.web.get(RANKING)).json()["items"]])
        visitor = WebClient(self.app)
        self.assertNotIn(A, [item["target_name"] for item in (await visitor.get(RANKING)).json()["items"]])


# only the new tests run from this module
for name in [name for name in dir(test_country_combined_stats.CountryCombinedStatsTests) if name.startswith("test_")]:
    setattr(StatChangeCostTests, name, None)
