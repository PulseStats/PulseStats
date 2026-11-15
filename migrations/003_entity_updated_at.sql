-- Schedules (issue: entity-stats reset / stale-entity cleanup). A delete_entities schedule needs to know when
-- an entity was last touched; pulsestats_entities only had created_at. pulsestats_schedules itself is a brand
-- new table, created by schema.sql (CREATE TABLE IF NOT EXISTS), so it needs no migration.
-- Every step checks information_schema first, so a database created from the current schema.sql is left as it is.

SET @add_entity_updated_at = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_entities' AND COLUMN_NAME = 'updated_at') = 0,
    'ALTER TABLE pulsestats_entities ADD COLUMN updated_at DATETIME NULL AFTER created_at',
    'DO 0'
);
PREPARE add_entity_updated_at_stmt FROM @add_entity_updated_at;
EXECUTE add_entity_updated_at_stmt;
DEALLOCATE PREPARE add_entity_updated_at_stmt;
