-- The seconds per state (active, afk, spec) of a session that is still open, as of its last heartbeat.
--
-- session_seconds is only written when a player leaves. After a crash the daemon closes the sessions left open, and
-- all it knew was how long they were: the visit counted in the playtime and as 0 in the active playtime.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- column already) is left as it is.

SET @add_sessions_live_seconds = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_player_sessions'
       AND COLUMN_NAME = 'live_seconds') = 0,
    'ALTER TABLE pulsestats_player_sessions ADD COLUMN live_seconds JSON NULL',
    'DO 0'
);
PREPARE add_sessions_live_seconds_stmt FROM @add_sessions_live_seconds;
EXECUTE add_sessions_live_seconds_stmt;
DEALLOCATE PREPARE add_sessions_live_seconds_stmt;
