-- What each visit gained, for the Sessions tab of a player's page: {stat_key: {"gained", "total"}} of the stats that
-- moved, written when the visit ends. NULL: a visit from before this column, or one the daemon did not see end; the
-- page then estimates it from the periods it overlaps.
--
-- Checks information_schema first, so a database created from the current schema.sql (which has it already) is left
-- as it is.

SET @add_session_stats = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_player_sessions'
       AND COLUMN_NAME = 'session_stats') = 0,
    'ALTER TABLE pulsestats_player_sessions ADD COLUMN session_stats JSON NULL AFTER live_seconds',
    'DO 0'
);
PREPARE add_session_stats_stmt FROM @add_session_stats;
EXECUTE add_session_stats_stmt;
DEALLOCATE PREPARE add_session_stats_stmt;
