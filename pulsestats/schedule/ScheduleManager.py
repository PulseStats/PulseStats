"""
schedule/ScheduleManager.py

one per SERVER: server.schedule_manager

Periodic entity maintenance an operator sets up as rows in `pulsestats_schedules` (no pack or protocol support
yet: insert/edit them directly, the same way games and servers are managed today). Two actions:

  * delete_entities: entities of `entity_type` not touched (pulsestats_entities.updated_at, or created_at if it
    was never touched) for more than `older_than_days` are deleted. A candidate that is currently cached AND
    dirty (just created or changed this tick, before its first flush) is left for a later run instead of
    deleting data that was not written yet.
  * reset_stats: `stat_keys` (or every resettable, non-derived stat of the type when it is NULL) of
    `target_name` (or every entity of the type when it is NULL) go back to their value_config.initial. The
    database is always reset directly (an offline player or anything else not currently cached is covered
    without loading it); any entity that IS cached also gets its in-memory value set directly, so the running
    daemon does not keep showing the pre-reset value until its next unrelated change.

`PulseStatsHandler._schedule_loop` calls `run_due()` for every server on `ScheduleCheckIntervalSeconds`. A
schedule only actually runs once its own `interval_hours` has elapsed since its `last_run_at` (or it never
ran) — the check loop's own cadence is unrelated to how often any one schedule fires.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.EntityType import EntityType
    from pulsestats.server.Server import Server

DELETE_BATCH_SIZE = 5000


class ScheduleManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository
        # the check loop and the web API's "run due now" must not run the same due schedule twice at once
        self._running = asyncio.Lock()

    async def run_due(self) -> None:
        async with self._running:
            await self._run_due()

    async def _run_due(self) -> None:
        rows = await asyncio.to_thread(self.repository.load_active_schedules, self.server.id)
        now = utcnow()
        for row in rows:
            last_run_at = row["last_run_at"]
            if last_run_at is not None and now - last_run_at < timedelta(hours=row["interval_hours"]):
                continue
            try:
                await self._run_one(row)
            except Exception:
                self.logger.exception("[%s] schedule '%s' failed", self.server.short_name, row["name"])
                continue
            await asyncio.to_thread(self.repository.mark_schedule_run, row["id"], now)

    async def _run_one(self, row: dict[str, Any]) -> None:
        entity_type = self.server.entity_manager.get_entity_type(code=row["entity_type"])
        if entity_type is None:
            self.logger.warning(
                "[%s] schedule '%s': unknown entity type '%s'", self.server.short_name, row["name"], row["entity_type"]
            )
            return
        if row["action"] == "delete_entities":
            await self._delete_entities(entity_type, row["older_than_days"])
        else:
            await self._reset_stats(entity_type, row["target_name"], row["stat_keys"])

    # ----------------------------------------------------------------------------------
    async def _delete_entities(self, entity_type: EntityType, older_than_days: int) -> None:
        if older_than_days <= 0:
            return
        cutoff = utcnow() - timedelta(days=older_than_days)
        em = self.server.entity_manager
        total = 0
        while True:
            candidates = await asyncio.to_thread(
                self.repository.find_stale_entity_ids, entity_type.id, cutoff, DELETE_BATCH_SIZE
            )
            if not candidates:
                break
            safe = [entity_id for entity_id in candidates if self._safe_to_delete(em, entity_type, entity_id)]
            if safe:
                await asyncio.to_thread(self.repository.delete_entities_by_id, safe)
                for entity_id in safe:
                    cached = entity_type.get_entity_by_id(entity_id)
                    if cached is not None:
                        entity_type.remove_entity(cached)
                total += len(safe)
            if len(candidates) < DELETE_BATCH_SIZE:
                break
        if total:
            self.logger.info("[%s] schedule deleted %d stale '%s' entities", self.server.short_name, total, entity_type.code)

    @staticmethod
    def _safe_to_delete(entity_manager: Any, entity_type: EntityType, entity_id: int) -> bool:
        cached = entity_type.get_entity_by_id(entity_id)
        if cached is None:
            return True
        return cached not in entity_manager.dirty_entities and not cached.dirty_stats and not cached.dirty_infos

    # ----------------------------------------------------------------------------------
    async def _reset_stats(self, entity_type: EntityType, target_name: str | None, stat_keys: list[str] | None) -> None:
        definitions = [
            definition for key, definition in entity_type.stats.items()
            if not definition.is_derived and (stat_keys is None or key in stat_keys)
        ]
        if not definitions:
            return
        stat_ids = [definition.id for definition in definitions]

        entity_id = None
        if target_name is not None:
            cached = entity_type.get_entity_by_targetname(target_name)
            entity_id = cached.id if cached is not None else await asyncio.to_thread(
                self.repository.find_entity, entity_type.id, target_name
            )
            if entity_id is None:
                return      # unknown target_name: nothing to reset

        await asyncio.to_thread(self.repository.reset_stat_values, stat_ids, entity_type.id, entity_id)

        cached_targets = (
            [entity_type.get_entity_by_targetname(target_name)] if target_name is not None
            else list(entity_type.entities.values())
        )
        for entity in cached_targets:
            if entity is None:
                continue
            for definition in definitions:
                entity.set_stat_value(definition.stat_key, definition.initial_value)
