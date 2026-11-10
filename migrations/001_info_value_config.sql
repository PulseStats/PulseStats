-- Add stat-style event rules to infos while preserving legacy type/default definitions.
SET @add_server_info_value_config = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_info_definitions' AND COLUMN_NAME = 'value_config') = 0,
    'ALTER TABLE pulsestats_info_definitions ADD COLUMN value_config JSON NULL AFTER default_value',
    'SELECT 1'
);
PREPARE add_server_info_value_config_stmt FROM @add_server_info_value_config;
EXECUTE add_server_info_value_config_stmt;
DEALLOCATE PREPARE add_server_info_value_config_stmt;

SET @add_default_info_value_config = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_info_definitions_defaults' AND COLUMN_NAME = 'value_config') = 0,
    'ALTER TABLE pulsestats_info_definitions_defaults ADD COLUMN value_config JSON NULL AFTER default_value',
    'SELECT 1'
);
PREPARE add_default_info_value_config_stmt FROM @add_default_info_value_config;
EXECUTE add_default_info_value_config_stmt;
DEALLOCATE PREPARE add_default_info_value_config_stmt;

UPDATE pulsestats_info_definitions
SET value_config = JSON_OBJECT('type', value_type, 'initial', default_value)
WHERE value_config IS NULL;

UPDATE pulsestats_info_definitions_defaults
SET value_config = JSON_OBJECT('type', value_type, 'initial', default_value)
WHERE value_config IS NULL;
