-- The players who had an address, read from an index (#778).
--
-- An admin's player search also looks for an IP address: the player's current one (idx_players_current_ip) and
-- every one they had before (pulsestats_player_changes). That table was only indexed by player, so finding an
-- address in it read all of it. With this index the start of an address is a range of the rows of that key.
--
-- Checked against information_schema first, so a database created from the current schema.sql (which has the
-- index already) is left as it is.

SET @add_player_change_value = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_player_changes'
       AND INDEX_NAME = 'idx_player_change_value') = 0,
    'ALTER TABLE pulsestats_player_changes ADD INDEX idx_player_change_value (changed_key, changed_value)',
    'DO 0'
);
PREPARE add_player_change_value_stmt FROM @add_player_change_value;
EXECUTE add_player_change_value_stmt;
DEALLOCATE PREPARE add_player_change_value_stmt;
