-- What a game's config default is for (#499): a pack's `server_config_descriptions`, shown beside the key on a
-- server's Configuration page.
--
-- Checks information_schema first, so a database created from the current schema.sql (which has it already) is left
-- as it is.

SET @add_config_defaults_description = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers_config_defaults'
       AND COLUMN_NAME = 'description') = 0,
    'ALTER TABLE pulsestats_servers_config_defaults ADD COLUMN description VARCHAR(255) NULL',
    'DO 0'
);
PREPARE add_config_defaults_description_stmt FROM @add_config_defaults_description;
EXECUTE add_config_defaults_description_stmt;
DEALLOCATE PREPARE add_config_defaults_description_stmt;
