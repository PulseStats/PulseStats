-- The value of an info as text, indexed: the lookups of a group's members (a clan, a country) by its value.
--
-- In-game `get groups` / `get group` and a group's leaderboards (group_totals, holders_stat_totals), and the website's
-- countries and group pages (players_per_info_value, info_holder_ids), all ask "who holds this value of this info".
-- With only the primary key (entity_id, info_id) and the foreign key's index on info_id, each one read every row of
-- the info and unquoted its JSON: every player's country or clan, on the daemon's own small pool of connections.
-- value_key is that text (cut to 128 characters, the length of a target name, which is what a group's value is
-- matched against), and (info_id, value_key) finds one value's holders in a range and groups them without reading
-- the rows (the primary key is in the index: it covers entity_id too).
--
-- VIRTUAL, not STORED: adding a STORED column rebuilds the table with writes blocked (ALGORITHM=COPY), while a
-- VIRTUAL one is instant and its index is built online (INPLACE, concurrent writes allowed). The index keeps the
-- values, so the lookups are the same.
--
-- Every step checks information_schema first, so a database created from the current schema.sql (which has them
-- already) is left as it is.

SET @add_info_value_key = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_info_values' AND COLUMN_NAME = 'value_key') = 0,
    'ALTER TABLE pulsestats_info_values ADD COLUMN value_key VARCHAR(128) COLLATE utf8mb4_bin GENERATED ALWAYS AS (LEFT(JSON_UNQUOTE(info_value), 128)) VIRTUAL',
    'DO 0'
);
PREPARE add_info_value_key_stmt FROM @add_info_value_key;
EXECUTE add_info_value_key_stmt;
DEALLOCATE PREPARE add_info_value_key_stmt;

SET @add_info_values_key_index = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_info_values'
       AND INDEX_NAME = 'idx_info_values_key') = 0,
    'ALTER TABLE pulsestats_info_values ADD INDEX idx_info_values_key (info_id, value_key)',
    'DO 0'
);
PREPARE add_info_values_key_index_stmt FROM @add_info_values_key_index;
EXECUTE add_info_values_key_index_stmt;
DEALLOCATE PREPARE add_info_values_key_index_stmt;
