-- The players of one address, read from an index (#737, ServerConfig UnvalidatedPlayers 1).
--
-- A client Steam has not validated is matched by its address with the one player of the server whose last address
-- it is (Repository.players_with_ip). Any client can cause that lookup by not being validated, so it must not read
-- the whole players table: with this index it reads the few rows of that address. The index is updated only when a
-- player's address changes, not on every connect.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- index already) is left as it is.

SET @add_players_current_ip = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_players'
       AND INDEX_NAME = 'idx_players_current_ip') = 0,
    'ALTER TABLE pulsestats_players ADD INDEX idx_players_current_ip (current_ip)',
    'DO 0'
);
PREPARE add_players_current_ip_stmt FROM @add_players_current_ip;
EXECUTE add_players_current_ip_stmt;
DEALLOCATE PREPARE add_players_current_ip_stmt;
