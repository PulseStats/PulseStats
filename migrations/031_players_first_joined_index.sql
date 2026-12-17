-- The new players of the last hours, read from an index.
--
-- The new-players chart (WebRepository.new_players_per_hour) and the dashboard's "new players today"
-- (new_players_count) count the players whose first_joined is in the last 24 hours. Without an index on
-- first_joined both read the whole players table: about 160 ms for a server of 139k players (17/12/2026), at every
-- view of the chart. With it they read the last day's few rows.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- index already) is left as it is.

SET @add_players_first_joined = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_players'
       AND INDEX_NAME = 'idx_players_first_joined') = 0,
    'ALTER TABLE pulsestats_players ADD INDEX idx_players_first_joined (first_joined)',
    'DO 0'
);
PREPARE add_players_first_joined_stmt FROM @add_players_first_joined;
EXECUTE add_players_first_joined_stmt;
DEALLOCATE PREPARE add_players_first_joined_stmt;
