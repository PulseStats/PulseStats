-- A stat pause can have a condition (the panel's "Stat pauses" page): an expression on the event, read as a stat rule
-- reads it (event.*, the roles, server.*, config.*, now). When set, the pause holds only the events it is true for,
-- and the sessions' seconds still count. NULL: every event of the paused periods is held, as before.
--
-- Checks information_schema first, so a database created from the current schema.sql (which has it already) is left
-- as it is.

SET @add_stat_pause_condition = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_stat_pauses'
       AND COLUMN_NAME = 'condition_expr') = 0,
    'ALTER TABLE pulsestats_stat_pauses ADD COLUMN condition_expr TEXT NULL AFTER is_active',
    'DO 0'
);
PREPARE add_stat_pause_condition_stmt FROM @add_stat_pause_condition;
EXECUTE add_stat_pause_condition_stmt;
DEALLOCATE PREPARE add_stat_pause_condition_stmt;
