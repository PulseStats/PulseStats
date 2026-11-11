-- Super and sub periods, and periods that keep every stat and info change (issue #78).
--   * pulsestats_period_types(_defaults).level: nesting order (higher = wider), NULL = not nested
--   * pulsestats_periods.parent_id: the super period
--   * pulsestats_period_stats.start_value / end_value: the stat before its first change and after its last one
-- The new tables pulsestats_period_infos and pulsestats_period_players are created by schema.sql.
-- Every step checks information_schema first, so a database created from the current schema.sql is left as it is.

SET @add_server_period_level = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_types' AND COLUMN_NAME = 'level') = 0,
    'ALTER TABLE pulsestats_period_types ADD COLUMN level INT NULL AFTER interval_days',
    'DO 0'
);
PREPARE add_server_period_level_stmt FROM @add_server_period_level;
EXECUTE add_server_period_level_stmt;
DEALLOCATE PREPARE add_server_period_level_stmt;

SET @add_default_period_level = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_types_defaults' AND COLUMN_NAME = 'level') = 0,
    'ALTER TABLE pulsestats_period_types_defaults ADD COLUMN level INT NULL AFTER interval_days',
    'DO 0'
);
PREPARE add_default_period_level_stmt FROM @add_default_period_level;
EXECUTE add_default_period_level_stmt;
DEALLOCATE PREPARE add_default_period_level_stmt;

SET @add_period_parent = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_periods' AND COLUMN_NAME = 'parent_id') = 0,
    'ALTER TABLE pulsestats_periods ADD COLUMN parent_id BIGINT UNSIGNED NULL AFTER kind, ADD INDEX idx_periods_parent (parent_id), ADD FOREIGN KEY (parent_id) REFERENCES pulsestats_periods(id) ON DELETE SET NULL',
    'DO 0'
);
PREPARE add_period_parent_stmt FROM @add_period_parent;
EXECUTE add_period_parent_stmt;
DEALLOCATE PREPARE add_period_parent_stmt;

SET @add_period_stat_values = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_stats' AND COLUMN_NAME = 'start_value') = 0,
    'ALTER TABLE pulsestats_period_stats ADD COLUMN start_value JSON NULL AFTER value, ADD COLUMN end_value JSON NULL AFTER start_value',
    'DO 0'
);
PREPARE add_period_stat_values_stmt FROM @add_period_stat_values;
EXECUTE add_period_stat_values_stmt;
DEALLOCATE PREPARE add_period_stat_values_stmt;
