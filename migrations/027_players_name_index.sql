-- The players by name, read from an index: the global player search (GET /api/players/search).
--
-- The search box in the website's header looks for a name on every server at once. Without an index on
-- current_name every keystroke read the whole players table of every server. WebRepository.search_players asks
-- for the names that START with what was typed first (`current_name LIKE 'abc%'`), which this index answers as
-- a range, and only falls back to a contains-search (which no index can serve) for what is left under its limit.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- index already) is left as it is.

SET @add_players_name = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_players'
       AND INDEX_NAME = 'idx_players_name') = 0,
    'ALTER TABLE pulsestats_players ADD INDEX idx_players_name (current_name)',
    'DO 0'
);
PREPARE add_players_name_stmt FROM @add_players_name;
EXECUTE add_players_name_stmt;
DEALLOCATE PREPARE add_players_name_stmt;
