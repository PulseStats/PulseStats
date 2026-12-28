"""
Schedules (pulsestats_schedules / ScheduleManager): delete_entities and reset_stats, run via run_due().
"""
import asyncio
from datetime import timedelta
from unittest import mock

from pulsestats.period.PeriodManager import Period
from pulsestats.utils.common import utcnow
from tests.test_integration import IntegrationBase, A, B, C, death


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

    async def test_a_reset_during_a_visit_is_not_a_loss_of_that_visit(self):
        c = await self.client()
        await c.push_events(*(death(seq, A, B) for seq in range(1, 6)))
        await c.connect_player(A, "Alice", 1)                                # comes with 5 kills
        skill = self.stat("player", A, "skill")
        await c.push_events(death(6, A, B))
        self.add_schedule(entity_type="player", action="reset_stats", target_name=None, stat_keys=["kills"])
        await self.server.schedule_manager.run_due()
        await c.push_events(death(7, A, B))
        session = self.server.player_manager.sessions[A]
        self.assertEqual(session.stat_gains()["kills"], 1)
        self.assertEqual(session.moved_stats()["kills"], {"gained": 1, "total": 1})
        self.assertEqual(session.start_stats["skill"], skill)                # not reset: still where they started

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

    async def test_delete_entities_spares_online_players_and_what_an_open_period_holds(self):
        """
        Stale by updated_at, but online (reconnected below MinPlayers, nothing moved) or counted by this week:
        deleting those left their id in the session or the period, and every later flush failed on it (1452).
        """
        c = await self.client()
        for uid, name, userid in ((A, "Alice", 1), (B, "Bob", 2), (C, "Carol", 3)):
            await c.connect_player(uid, name, userid)
        await c.push_events(death(1, A, B))
        await self.server.flush()
        player_type = self.server.entity_manager.player_entity_type
        ids = {uid: player_type.get_entity_by_targetname(uid).id for uid in (A, B, C)}
        for uid in (B, C):
            await c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                        "player": {"unique_id": uid}}})
        await self.server.flush()
        old = utcnow() - timedelta(days=100)
        for entity_id in ids.values():
            self.repo.entity_created_at[entity_id] = old
            self.repo.entity_updated_at[entity_id] = old
        week = Period(id=990, kind="week_test", started_at=utcnow())
        week.players.add(ids[B])                          # Bob played this week, Carol did not
        self.server.period_manager.open["week_test"] = week
        self.addCleanup(self.server.period_manager.open.pop, "week_test", None)

        self.add_schedule(entity_type="player", action="delete_entities", older_than_days=90)
        await self.server.schedule_manager.run_due()

        self.assertIn((player_type.id, A), self.repo.entities)           # online
        self.assertIn((player_type.id, B), self.repo.entities)           # held by the open week
        self.assertNotIn((player_type.id, C), self.repo.entities)        # offline, in no open period: deleted
        self.assertIsNone(player_type.get_entity_by_id(ids[C]))
        self.assertIs(self.server.player_manager.get_player(A), player_type.get_entity_by_targetname(A))
        await c.push_events(death(2, A, B))
        await self.server.flush()                                        # nothing of a deleted id to write
        self.assertEqual(self.stat("player", A, "kills"), 2)

    async def test_a_buffered_event_no_longer_names_a_deleted_entity(self):
        """
        Below MinPlayers a kill changes no stat: its weapon is neither dirty nor held, and it was deleted while the
        event that names it still waited for the flush, which the foreign key then refused every time (1452).
        """
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B, weapon="scout"))
        await self.server.flush()
        weapon_type = self.server.entity_manager.get_entity_type(code="weapon")
        scout = weapon_type.get_entity_by_targetname("scout")
        self.repo.entity_created_at[scout.id] = self.repo.entity_updated_at[scout.id] = utcnow() - timedelta(days=40)
        self.server.config.set_overrides({"MinPlayers": 5})
        await c.push_events(death(2, A, B, weapon="scout"))
        self.assertIn(scout.id, self.server.event_buffer[-1].participants.values())

        self.add_schedule(entity_type="weapon", action="delete_entities", older_than_days=28)
        await self.server.schedule_manager.run_due()
        self.assertNotIn((weapon_type.id, "scout"), self.repo.entities)
        await self.server.flush()
        stored = self.repo.events[-1]
        self.assertEqual(stored["server_seq"], 2)                        # the event itself is kept, with its players
        roles = {role: entity_id for event_id, role, entity_id in self.repo.participants if event_id == stored["id"]}
        self.assertEqual(sorted(roles), ["attacker", "victim"])

    async def test_delete_entities_spares_what_a_period_being_closed_holds(self):
        """A close waits for the flush lock: a delete that had it first must see what that period is about to write."""
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await c.push_events(death(1, A, B))
        await self.server.flush()
        player_type = self.server.entity_manager.player_entity_type
        bob = player_type.get_entity_by_targetname(B).id
        self.repo.entity_created_at[bob] = self.repo.entity_updated_at[bob] = utcnow() - timedelta(days=100)
        periods = self.server.period_manager
        week = periods.open["week_test"] = Period(id=990, kind="week_test", started_at=utcnow())
        week.players.add(bob)
        week.dirty_players.add(bob)
        written = []
        self.add_schedule(entity_type="player", action="delete_entities", older_than_days=90)
        with mock.patch.object(self.repo, "close_period", side_effect=lambda *args: written.append(args)):
            async with self.server._flush_lock:                          # a flush is being written
                deleting = asyncio.create_task(self.server.schedule_manager.run_due())
                await asyncio.sleep(0.1)
                closing = asyncio.create_task(periods.close_period("week_test", utcnow()))
                await asyncio.sleep(0.1)
            await asyncio.gather(deleting, closing)
        self.assertIn((player_type.id, B), self.repo.entities)
        self.assertEqual([args[0] for args in written], [990])
        self.assertNotIn(bob, periods.held_entity_ids())                 # closed: it holds nothing any more

    async def test_delete_entities_stops_on_a_full_batch_that_must_all_wait(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        await self.server.flush()
        player = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        self.repo.entity_updated_at[player.id] = utcnow() - timedelta(days=100)
        with mock.patch("pulsestats.schedule.ScheduleManager.DELETE_BATCH_SIZE", 1):
            affected = await asyncio.wait_for(
                self.server.schedule_manager.run_action("delete_entities", "player", older_than_days=90), 5)
        self.assertEqual(affected["affected"], 0)                       # Alice is online: the same batch every time
        self.assertIn(player.id, self.repo.entities.values())

    async def test_unknown_entity_type_logs_and_does_not_raise(self):
        self.add_schedule(entity_type="no_such_type", action="delete_entities")
        await self.server.schedule_manager.run_due()   # must not raise
