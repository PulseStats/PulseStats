"""
Running a schedule's action once, now, from the panel (#252): POST .../schedules/action.

The same ScheduleManager code a schedule runs, so these check what the route adds: the answer says how many rows
it touched, a mistake (an unknown type, stat or entity) is an error rather than "0 rows", it needs
schedules.manage, and it is audited.
"""
from datetime import timedelta

from pulsestats.utils.common import utcnow
from tests.test_integration import A, B, death
from tests.test_web_api import WebBase

ACTION = "/api/servers/test1/schedules/action"


class ScheduleActionTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", 1)
        await self.c.connect_player(B, "Bob", 2)
        await self.c.push_events(death(1, A, B), death(2, A, B), death(3, B, A))
        await self.server.flush()

    def kills(self, target_name):
        player_type = self.server.entity_manager.player_entity_type
        return player_type.get_entity_by_targetname(target_name).get_stat_value("kills")

    async def run_action(self, expected=200, **body):
        admin = await self.as_admin()
        response = await admin.post(ACTION, body)
        self.assertEqual(response.status, expected, response.text)
        return response.json()

    async def test_reset_one_players_stat(self):
        self.assertEqual(self.kills(A), 2)
        result = await self.run_action(entity_type="player", action="reset_stats", target_name=A,
                                       stat_keys=["kills"])
        self.assertEqual((result["action"], result["entity_type"], result["target_name"]),
                         ("reset_stats", "player", A))
        self.assertGreaterEqual(result["affected"], 1)
        self.assertEqual(self.kills(A), 0)          # the cached player too, not only the database
        self.assertEqual(self.kills(B), 1)          # nobody else

    async def test_reset_a_stat_of_everybody(self):
        await self.run_action(entity_type="player", action="reset_stats", stat_keys=["kills"])
        self.assertEqual((self.kills(A), self.kills(B)), (0, 0))

    async def test_delete_stale_entities(self):
        weapon_type = self.server.entity_manager.get_entity_type_by_code("weapon")
        stale = next(iter(weapon_type.entities.values()))
        self.repo.entity_created_at[stale.id] = utcnow() - timedelta(days=60)
        self.repo.entity_updated_at[stale.id] = utcnow() - timedelta(days=60)
        weapon_type.entities.pop(stale.target_name, None)       # not cached, like a weapon nobody used lately
        result = await self.run_action(entity_type="weapon", action="delete_entities", older_than_days=28)
        self.assertEqual(result["affected"], 1)
        self.assertIsNone(self.repo.find_entity(weapon_type.id, stale.target_name))

    async def test_an_unknown_type_is_a_404(self):
        await self.run_action(404, entity_type="no_such_type", action="reset_stats")

    async def test_an_unknown_entity_is_a_404(self):
        await self.run_action(404, entity_type="player", action="reset_stats", target_name="STEAM_0:0:999")

    async def test_an_unknown_stat_is_a_400(self):
        result = await self.run_action(400, entity_type="player", action="reset_stats", stat_keys=["nope"])
        self.assertIn("nope", str(result))
        self.assertEqual(self.kills(A), 2)

    async def test_delete_without_an_age_is_refused(self):
        await self.run_action(422, entity_type="weapon", action="delete_entities", older_than_days=0)

    async def test_it_needs_schedules_manage(self):
        response = await self.web.post(ACTION, {"entity_type": "player", "action": "reset_stats"})
        self.assertIn(response.status, (401, 403), response.text)
        self.assertEqual(self.kills(A), 2)

    async def test_it_is_audited(self):
        await self.run_action(entity_type="player", action="reset_breakdowns", target_name=A)
        actions = [row.get("action") for row in getattr(self.web_repo, "audit", [])]
        self.assertIn("schedule.action", actions)
