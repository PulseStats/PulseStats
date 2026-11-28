-- The latest session of each player on a server, read from an index (issue #268).
--
-- session_stat_trends (the arrow beside each value on the players page) picks every listed player's latest
-- session first: `SELECT player_id, MAX(id) FROM pulsestats_player_sessions WHERE server_id = ? AND player_id IN
-- (...) GROUP BY player_id`. Without this index that step goes through idx_sessions_open (server_id,
-- disconnected_at) and reads every session the server ever had - about 10k rows and 6 ms on the GunGame server
-- today, and growing with every connection. With (server_id, player_id, id) it is one short range per player,
-- however many sessions there are.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- index already) is left as it is.

SET @add_sessions_server_player = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_player_sessions'
       AND INDEX_NAME = 'idx_sessions_server_player') = 0,
    'ALTER TABLE pulsestats_player_sessions ADD INDEX idx_sessions_server_player (server_id, player_id, id)',
    'DO 0'
);
PREPARE add_sessions_server_player_stmt FROM @add_sessions_server_player;
EXECUTE add_sessions_server_player_stmt;
DEALLOCATE PREPARE add_sessions_server_player_stmt;
