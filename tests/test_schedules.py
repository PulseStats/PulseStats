"""
Schedules (pulsestats_schedules / ScheduleManager): delete_entities and reset_stats, run via run_due().
"""
from datetime import timedelta

from pulsestats.utils.common import utcnow
from tests.test_integration import IntegrationBase, A, B, death


class ScheduleTests(IntegrationBase):
    def add_schedule(self, **fields):
        schedule_id = len(self.repo.schedules) + 1
        row = {
            "id": schedule_id, "server_id": self.server.id, "name": f"schedule-{schedule_id}",
            "entity_type": "player", "action": "reset_stats", "target_name": None, "stat_keys": None,
            "older_than_days": 28, "interval_hours": 24, "is_active": 1, "last_run_at": None,
        }
        row.update(fields)
        self.repo.schedules[schedule_id] = row
        return schedule_id

    async def test_reset_stats_resets_one_entity(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        await self.server.flush()
        self.assertEqual(self.stat("player", A, "kills"), 1)

        self.add_schedule(entity_type="player", action="reset_stats", target_name=A, stat_keys=["kills"])
        await self.server.schedule_manager.run_due()

        self.assertEqual(self.stat("player", A, "kills"), 0)
        player = self.server.player_manager.get_player(A)
        kills_id = self.server.entity_manager.player_entity_type.stats["kills"].id
        self.assertNotIn((player.id, kills_id), self.repo.stat_values)   # reset at the database too

    async def test_reset_stats_resets_every_entity_of_the_type_when_target_name_is_none(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        await c.push_events(death(1, A, B))
        await c.push_events(death(2, B, A))
        await self.server.flush()
        self.assertEqual(self.stat("player", A, "kills"), 1)
        self.assertEqual(self.stat("player", B, "kills"), 1)

        self.add_schedule(entity_type="player", action="reset_stats", target_name=None, stat_keys=["kills"])
        await self.server.schedule_manager.run_due()

        self.assertEqual(self.stat("player", A, "kills"), 0)
        self.assertEqual(self.stat("player", B, "kills"), 0)

    async def test_schedule_only_runs_once_its_own_interval_has_elapsed(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        await self.server.flush()

        recent_run = utcnow() - timedelta(hours=1)
        schedule_id = self.add_schedule(
            entity_type="player", action="reset_stats", target_name=A, stat_keys=["kills"],
            interval_hours=24, last_run_at=recent_run,
        )
        await self.server.schedule_manager.run_due()
        self.assertEqual(self.stat("player", A, "kills"), 1)      # too soon: untouched
        self.assertEqual(self.repo.schedules[schedule_id]["last_run_at"], recent_run)

        self.repo.schedules[schedule_id]["last_run_at"] = utcnow() - timedelta(hours=25)
        await self.server.schedule_manager.run_due()
        self.assertEqual(self.stat("player", A, "kills"), 0)      # interval elapsed: it ran

    async def test_delete_entities_removes_a_stale_weapon_but_not_a_dirty_one(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B, weapon="ak47"))
        await self.server.flush()

        weapon_type = self.server.entity_manager.get_entity_type(code="weapon")
        stale = weapon_type.get_entity_by_targetname("ak47")
        self.assertIsNotNone(stale)
        old = utcnow() - timedelta(days=40)
        self.repo.entity_created_at[stale.id] = old
        self.repo.entity_updated_at[stale.id] = old

        # a second weapon, created but not flushed yet: dirty, and (artificially) just as "old" by its created_at
        await c.push_events(death(2, A, B, weapon="awp"))
        fresh = weapon_type.get_entity_by_targetname("awp")
        self.assertIsNotNone(fresh)
        self.assertTrue(fresh.dirty_stats)
        self.repo.entity_created_at[fresh.id] = old

        self.add_schedule(entity_type="weapon", action="delete_entities", older_than_days=28)
        await self.server.schedule_manager.run_due()

        self.assertIsNone(weapon_type.get_entity_by_targetname("ak47"))
        self.assertNotIn((weapon_type.id, "ak47"), self.repo.entities)
        self.assertIsNotNone(weapon_type.get_entity_by_targetname("awp"))      # dirty: left alone this cycle
        self.assertIn((weapon_type.id, "awp"), self.repo.entities)

    async def test_unknown_entity_type_logs_and_does_not_raise(self):
        self.add_schedule(entity_type="no_such_type", action="delete_entities")
        await self.server.schedule_manager.run_due()   # must not raise
