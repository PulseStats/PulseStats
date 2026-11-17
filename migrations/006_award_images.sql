-- A picture for an award definition (the trophy wall and a player's profile both draw it).
--   * pulsestats_award_definitions.image   a path or a URL; the daemon stores the text and never a file
-- Like every migration here the step checks information_schema first, so a database created from the current
-- schema.sql is left exactly as it is.

SET @add_award_image = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_award_definitions'
       AND COLUMN_NAME = 'image') = 0,
    'ALTER TABLE pulsestats_award_definitions ADD COLUMN image VARCHAR(256) DEFAULT NULL AFTER value_config',
    'DO 0'
);
PREPARE add_award_image_stmt FROM @add_award_image;
EXECUTE add_award_image_stmt;
DEALLOCATE PREPARE add_award_image_stmt;
