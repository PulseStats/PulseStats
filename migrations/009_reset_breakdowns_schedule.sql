-- A schedule can reset breakdown totals (issue #182): the `reset_breakdowns` action.
--
-- `reset_stats` puts a player's stats back to their initial value, but their per-map totals
-- (pulsestats_breakdown_stats / _players, added to when a map period closes) are a different table that
-- nothing cleans, so a reset left them standing. The new action clears them.
--
-- Only the ENUM grows. Adding a value at the END of an ENUM is metadata-only in MySQL 8, so this does not
-- rewrite the table, and no existing row changes: every one of them is still 'delete_entities' or
-- 'reset_stats', which keep the positions they had.
ALTER TABLE pulsestats_schedules
    MODIFY COLUMN action ENUM('delete_entities', 'reset_stats', 'reset_breakdowns') NOT NULL;
