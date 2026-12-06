-- What a server's own config key is for: the description given when the key was added from the Configuration page
-- ("Add a key"), shown beside it like the descriptions of a game's defaults (021).
--
-- Checks information_schema first, so a database created from the current schema.sql (which has it already) is left
-- as it is.

SET @add_server_config_description = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers_config'
       AND COLUMN_NAME = 'description') = 0,
    'ALTER TABLE pulsestats_servers_config ADD COLUMN description VARCHAR(255) NULL',
    'DO 0'
);
PREPARE add_server_config_description_stmt FROM @add_server_config_description;
EXECUTE add_server_config_description_stmt;
DEALLOCATE PREPARE add_server_config_description_stmt;
