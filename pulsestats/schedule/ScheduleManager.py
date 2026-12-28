"""
schedule/ScheduleManager.py

one per SERVER: server.schedule_manager

Periodic entity maintenance an operator sets up as rows in `pulsestats_schedules` (no pack or protocol support
yet: insert/edit them directly, the same way games and servers are managed today). Two actions:

  * delete_entities: entities of `entity_type` not touched (pulsestats_entities.updated_at, or created_at if it
    was never touched) for more than `older_than_days` are deleted. A candidate that is currently cached AND
    dirty (just created or changed this tick, before its first flush), an online player, or one an open period
    holds is left for a later run instead (see _delete_entities).
  * reset_stats: `stat_keys` (or every resettable, non-derived stat of the type when it is NULL) of
    `target_name` (or every entity of the type when it is NULL) go back to their value_config.initial. The
    database is always reset directly (an offline player or anything else not currently cached is covered
    without loading it); any entity that IS cached also gets its in-memory value set directly, so the running
    daemon does not keep showing the pre-reset value until its next unrelated change.
  * reset_breakdowns: the per-scope-entity totals of `target_name` (or every entity of the type when it is NULL)
    are deleted - a player's stats on each map, or, for the type that KEEPS the breakdown, everything every
    player did on that one map. `reset_stats` does not touch these: they are a different table, filled when a
    period closes rather than by an event, and nothing cleans them (entity/breakdown.py). The periods still
    open are cleared for that entity too, otherwise the next close would add back what it had already counted.

`PulseStatsHandler._schedule_loop` calls `run_due()` for every server on `ScheduleCheckIntervalSeconds`. A
schedule only actually runs once its own `interval_hours` has elapsed since its `last_run_at` (or it never
ran) — the check loop's own cadence is unrelated to how often any one schedule fires.

`run_action()` does one of the three ONCE, now, without a schedule (#252). The work is the same code: an
operator clearing one player's breakdown totals or dropping the stale weapons after a pack change is asking
for exactly what a schedule does, and the only difference is that it happens once and nothing remembers it.
It returns what it did, because "nothing happened" and "nothing was there to happen to" look the same from a
panel otherwise.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pulsestats.entity import breakdown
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
        await self._apply(entity_type, row["action"], row.get("target_name"), row.get("stat_keys"),
                          row.get("older_than_days"))

    async def _apply(self, entity_type: EntityType, action: str, target_name: str | None,
                     stat_keys: list[str] | None, older_than_days: int | None) -> int:
        """One action on one type. Returns how many rows it touched; the schedules ignore that, a panel does not."""
        if action == "delete_entities":
            return await self._delete_entities(entity_type, older_than_days or 0)
        if action == "reset_breakdowns":
            return await self._reset_breakdowns(entity_type, target_name)
        return await self._reset_stats(entity_type, target_name, stat_keys)

    async def run_action(self, action: str, entity_type_code: str, target_name: str | None = None,
                         stat_keys: list[str] | None = None, older_than_days: int | None = None) -> dict[str, Any]:
        """
        Run one of the three actions once, now, without a schedule (#252).

        It takes the same lock the check loop takes, so an operator pressing the button while a schedule of the
        same kind is running waits for it instead of deleting the same rows twice over. `ValueError` for a type
        this server does not have - that is the caller's mistake to report, where a SCHEDULE naming a type that
        was deleted since is only a line in the log.
        """
        entity_type = self.server.entity_manager.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"'{entity_type_code}' is not an entity type of this server")
        async with self._running:
            affected = await self._apply(entity_type, action, target_name, stat_keys, older_than_days)
        self.logger.info("[%s] ran '%s' on '%s'%s by hand: %d row(s)", self.server.short_name, action,
                         entity_type.code, f" ({target_name})" if target_name else "", affected)
        return {"action": action, "entity_type": entity_type.code, "target_name": target_name,
                "stat_keys": stat_keys, "older_than_days": older_than_days, "affected": affected}

    # ----------------------------------------------------------------------------------
    async def _delete_entities(self, entity_type: EntityType, older_than_days: int) -> int:
        """
        The same safeguards as the web API's delete of one entity (routes/entities.py delete_entity), for a batch.

        Not touched for N days says nothing about now: a player can reconnect below MinPlayers (no stat moves, so
        updated_at stays old), or be in this week's counters. Deleting one of those left the session or the open
        period holding its id, and the next flush or period close wrote rows for a missing entity (MySQL 1452):
        every flush of the server then failed until a restart. So a candidate that is online, dirty or held by an
        open period is left for a later run, and the rest is deleted under the flush lock (no flush in between),
        the cached copy forgotten before and, once the loads a game event started meanwhile are settled, after.
        """
        if older_than_days <= 0:
            return 0
        cutoff = utcnow() - timedelta(days=older_than_days)
        total = 0
        while True:
            candidates = await asyncio.to_thread(
                self.repository.find_stale_entity_ids, entity_type.id, cutoff, DELETE_BATCH_SIZE
            )
            if not candidates:
                break
            async with self.server._flush_lock:
                held = self.server.period_manager.held_entity_ids()
                safe = [entity_id for entity_id in candidates if entity_id not in held
                        and self._safe_to_delete(self.server, entity_type, entity_id)]
                if safe:
                    self._forget(entity_type, safe)
                    await asyncio.to_thread(self.repository.delete_entities_by_id, safe)
                    await self._settle_loading(entity_type)
                    self._forget(entity_type, safe)
                    for entity_id in set(safe) & self.server.period_manager.held_entity_ids():
                        self.server.period_manager.forget_entity(entity_id)
                    # an event that changes no stat (below MinPlayers) leaves what it names neither dirty nor held
                    self.server.forget_deleted_entities(set(safe))
            total += len(safe)
            # a full batch of candidates that must all wait would come back as the same batch: stop for this run
            if len(candidates) < DELETE_BATCH_SIZE or not safe:
                break
        if total:
            self.logger.info("[%s] schedule deleted %d stale '%s' entities", self.server.short_name, total, entity_type.code)
        return total

    @staticmethod
    def _safe_to_delete(server: Any, entity_type: EntityType, entity_id: int) -> bool:
        cached = entity_type.get_entity_by_id(entity_id)
        if cached is None:
            return True                        # an online player is always cached: this one is offline
        if entity_type.is_player and server.player_manager.is_online(cached.target_name):
            return False
        entity_manager = server.entity_manager
        return cached not in entity_manager.dirty_entities and not cached.dirty_stats and not cached.dirty_infos

    def _forget(self, entity_type: EntityType, entity_ids: list[int]) -> None:
        """Drop the cached objects of deleted ids, so no flush writes them again."""
        for entity_id in entity_ids:
            cached = entity_type.get_entity_by_id(entity_id)
            if cached is not None:
                self.server.entity_manager.dirty_entities.discard(cached)
                entity_type.remove_entity(cached)

    async def _settle_loading(self, entity_type: EntityType) -> None:
        """Wait for the loads of this type a game event started while the rows were being deleted."""
        loading = self.server.entity_manager._loading
        tasks = [task for (type_id, _name, _create), task in list(loading.items()) if type_id == entity_type.id]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ----------------------------------------------------------------------------------
    async def _reset_breakdowns(self, entity_type: EntityType, target_name: str | None) -> int:
        """
        Clear the breakdown totals this entity is on either side of (#182).

        The type decides which side it is: a type that KEEPS a breakdown (the map) is the scope, so resetting it
        clears what every player did on it; any other type is the player side, so resetting it clears that
        player's totals on every map. A type that is neither - nothing keeps a breakdown of it and it keeps
        none - has nothing to clear, and the schedule says so instead of doing nothing quietly.
        """
        em = self.server.entity_manager
        as_scope = entity_type.keeps_breakdown
        if not as_scope and not breakdown.breakdown_types(em):
            self.logger.warning("[%s] schedule: no type keeps a breakdown, nothing to reset for '%s'",
                                self.server.short_name, entity_type.code)
            return 0

        entity_id = None
        if target_name is not None:
            cached = entity_type.get_entity_by_targetname(target_name)
            entity_id = cached.id if cached is not None else await asyncio.to_thread(
                self.repository.find_entity, entity_type.id, target_name
            )
            if entity_id is None:
                return 0    # unknown target_name: nothing to reset

        # the open periods first, and in memory before the database: a flush between the two writes would
        # otherwise put the counters back after the delete
        period_manager = self.server.period_manager
        ids = {entity_id} if entity_id is not None else set(entity_type.entities_by_id)
        if not as_scope:
            period_manager.forget_entity_stats({int(one) for one in ids})
            open_ids = [period.id for period in period_manager.open.values()]
            await asyncio.to_thread(self.repository.reset_open_period_stats, open_ids, entity_type.id, entity_id)

        # what the events counted and no flush wrote yet (#776, a breakdown kept by event) goes first, the same way
        self.server.forget_event_breakdowns({int(one) for one in ids}, as_scope)
        deleted = await asyncio.to_thread(self.repository.reset_breakdowns, entity_type.id, entity_id, as_scope)
        if deleted:
            self.logger.info("[%s] schedule reset %d breakdown rows of '%s'%s", self.server.short_name, deleted,
                             entity_type.code, f" ({target_name})" if target_name else "")
        return int(deleted or 0)

    # ----------------------------------------------------------------------------------
    async def _reset_stats(self, entity_type: EntityType, target_name: str | None,
                           stat_keys: list[str] | None) -> int:
        definitions = [
            definition for key, definition in entity_type.stats.items()
            if not definition.is_derived and (stat_keys is None or key in stat_keys)
        ]
        if not definitions:
            return 0
        stat_ids = [definition.id for definition in definitions]

        entity_id = None
        if target_name is not None:
            cached = entity_type.get_entity_by_targetname(target_name)
            entity_id = cached.id if cached is not None else await asyncio.to_thread(
                self.repository.find_entity, entity_type.id, target_name
            )
            if entity_id is None:
                return 0    # unknown target_name: nothing to reset

        reset = await asyncio.to_thread(self.repository.reset_stat_values, stat_ids, entity_type.id, entity_id)

        cached_targets = (
            [entity_type.get_entity_by_targetname(target_name)] if target_name is not None
            else list(entity_type.entities.values())
        )
        for entity in cached_targets:
            if entity is None:
                continue
            for definition in definitions:
                entity.set_stat_value(definition.stat_key, definition.initial_value)
            session = self.server.player_manager.sessions.get(entity.target_name) if entity_type.is_player else None
            if session is not None and session.start_stats:
                # their visit counts from the reset: from the old value, one kill later it had "gained" -19
                session.start_stats.update((definition.stat_key, definition.initial_value) for definition in definitions)
        if entity_type.is_player:
            self.server.entity_manager.info_manager.ladders_stale = True     # their badges go with their stats
        return int(reset or 0)
