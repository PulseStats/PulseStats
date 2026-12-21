-- A config key can be a **formula** (the Formulas page): `formula` holds its {display_name, category}, NULL being a
-- plain config key. On the game's defaults it comes from a pack's `formulas`; on a server's own rows, from a formula
-- added on the page. The value stays the key's config_value: a number, or an expression (#294).
--
-- Checks information_schema first, so a database created from the current schema.sql (which has them already) is
-- left as it is.

SET @add_servers_config_formula = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers_config'
       AND COLUMN_NAME = 'formula') = 0,
    'ALTER TABLE pulsestats_servers_config ADD COLUMN formula JSON NULL',
    'DO 0'
);
PREPARE add_servers_config_formula_stmt FROM @add_servers_config_formula;
EXECUTE add_servers_config_formula_stmt;
DEALLOCATE PREPARE add_servers_config_formula_stmt;

SET @add_config_defaults_formula = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers_config_defaults'
       AND COLUMN_NAME = 'formula') = 0,
    'ALTER TABLE pulsestats_servers_config_defaults ADD COLUMN formula JSON NULL',
    'DO 0'
);
PREPARE add_config_defaults_formula_stmt FROM @add_config_defaults_formula;
EXECUTE add_config_defaults_formula_stmt;
DEALLOCATE PREPARE add_config_defaults_formula_stmt;
