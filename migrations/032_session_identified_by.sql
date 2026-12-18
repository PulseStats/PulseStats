-- How the daemon knew who a session's player was (#737, ServerConfig UnvalidatedPlayers).
--
-- NULL (every session before this, and every session of a client Steam validated): the SteamID Steam validated.
-- 'ip_match': Steam had not validated the client, and it was attached by its address to the one player it belongs
-- to. 'unvalidated': counted under the SteamID its client gave, which Steam did not check. A session whose client
-- Steam validates later as the same account goes back to NULL.
--
-- A nullable column with no default to fill: added in place by MySQL 8 and MariaDB 10.3+, without copying the table.
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- column already) is left as it is.

SET @add_sessions_identified_by = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_player_sessions'
       AND COLUMN_NAME = 'identified_by') = 0,
    'ALTER TABLE pulsestats_player_sessions ADD COLUMN identified_by VARCHAR(16) NULL',
    'DO 0'
);
PREPARE add_sessions_identified_by_stmt FROM @add_sessions_identified_by;
EXECUTE add_sessions_identified_by_stmt;
DEALLOCATE PREPARE add_sessions_identified_by_stmt;
