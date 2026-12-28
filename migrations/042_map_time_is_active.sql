-- The time a player played on a map is the time they were PLAYING there: not AFK, not spectating. It was the time they
-- were connected.
--
-- `active_seconds` is that time per period, counted by the daemon from now on. NULL: a period from before it, whose time
-- is worked out from the sessions. Checks information_schema first, so a database created from the current schema.sql
-- (which has it already) is left as it is.

SET @add_active_seconds = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_players'
       AND COLUMN_NAME = 'active_seconds') = 0,
    'ALTER TABLE pulsestats_period_players ADD COLUMN active_seconds INT UNSIGNED NULL AFTER player_id',
    'DO 0'
);
PREPARE add_active_seconds_stmt FROM @add_active_seconds;
EXECUTE add_active_seconds_stmt;
DEALLOCATE PREPARE add_active_seconds_stmt;

-- The totals of the maps closed until now, where nothing says when somebody was away: each player's by the part of all
-- their sessions they were playing.
UPDATE pulsestats_breakdown_players b
JOIN (
    SELECT player_id, SUM(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) AS SIGNED)) AS active,
           SUM(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.total')) AS SIGNED)) AS total
    FROM pulsestats_player_sessions
    WHERE disconnected_at IS NOT NULL
      AND JSON_TYPE(JSON_EXTRACT(session_seconds, '$.active')) IN ('INTEGER', 'UNSIGNED INTEGER')
      AND JSON_TYPE(JSON_EXTRACT(session_seconds, '$.total')) IN ('INTEGER', 'UNSIGNED INTEGER')
    GROUP BY player_id
) played ON played.player_id = b.player_id
SET b.seconds = ROUND(b.seconds * LEAST(1, GREATEST(0, played.active) / played.total))
WHERE played.total > 0 AND b.seconds > 0;
