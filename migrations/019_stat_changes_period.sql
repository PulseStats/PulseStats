-- The stat changes say WHERE they happened and can be ranked by reason.
--
-- period_id is the finest period open when the change was made (the map rather than the day), so the log reads
-- "+5 player_death on de_dust2" and links to that map. The new index is the leaderboard of one reason: who got
-- the most skill from a kill, which weapon the most kills from a headshot.
--
-- Every step checks information_schema first, so a database created from the current schema.sql (which has
-- them already) is left as it is.

SET @add_stat_changes_period = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_stat_changes' AND COLUMN_NAME = 'period_id') = 0,
    'ALTER TABLE pulsestats_stat_changes ADD COLUMN period_id BIGINT UNSIGNED NULL AFTER changed_at',
    'DO 0'
);
PREPARE add_stat_changes_period_stmt FROM @add_stat_changes_period;
EXECUTE add_stat_changes_period_stmt;
DEALLOCATE PREPARE add_stat_changes_period_stmt;

SET @add_stat_changes_reason = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_stat_changes'
       AND INDEX_NAME = 'idx_stat_changes_reason') = 0,
    'ALTER TABLE pulsestats_stat_changes ADD INDEX idx_stat_changes_reason (server_id, stat_id, reason)',
    'DO 0'
);
PREPARE add_stat_changes_reason_stmt FROM @add_stat_changes_reason;
EXECUTE add_stat_changes_reason_stmt;
DEALLOCATE PREPARE add_stat_changes_reason_stmt;
