-- A server's name can follow the game server's own `hostname` instead of being typed in the panel: `name` is then the
-- last hostname its core plugin told. 0, a fixed name, for every server there is.
--
-- Checks information_schema first, so a database created from the current schema.sql (which has it already) is left
-- as it is.

SET @add_name_from_hostname = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers'
       AND COLUMN_NAME = 'name_from_hostname') = 0,
    'ALTER TABLE pulsestats_servers ADD COLUMN name_from_hostname TINYINT(1) NOT NULL DEFAULT 0 AFTER name',
    'DO 0'
);
PREPARE add_name_from_hostname_stmt FROM @add_name_from_hostname;
EXECUTE add_name_from_hostname_stmt;
DEALLOCATE PREPARE add_name_from_hostname_stmt;
