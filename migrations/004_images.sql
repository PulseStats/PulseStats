-- Images for games and servers (issue #24 / the panel's media fields).
--   * pulsestats_games.thumbnail     a small square logo next to the game's name (image stays the large artwork)
--   * pulsestats_servers.image       the server's banner
--   * pulsestats_servers.thumbnail   the server's small icon
-- Entity images (a weapon's icon, a map's screenshot) need no column: they live in pulsestats_entities.data.image,
-- which is already a JSON column the panel writes.
-- Every step checks information_schema first, so a database created from the current schema.sql is left as it is.

SET @add_game_thumbnail = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_games' AND COLUMN_NAME = 'thumbnail') = 0,
    'ALTER TABLE pulsestats_games ADD COLUMN thumbnail VARCHAR(128) DEFAULT NULL AFTER image',
    'DO 0'
);
PREPARE add_game_thumbnail_stmt FROM @add_game_thumbnail;
EXECUTE add_game_thumbnail_stmt;
DEALLOCATE PREPARE add_game_thumbnail_stmt;

SET @add_server_image = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers' AND COLUMN_NAME = 'image') = 0,
    'ALTER TABLE pulsestats_servers ADD COLUMN image VARCHAR(128) DEFAULT NULL AFTER main_player_stat',
    'DO 0'
);
PREPARE add_server_image_stmt FROM @add_server_image;
EXECUTE add_server_image_stmt;
DEALLOCATE PREPARE add_server_image_stmt;

SET @add_server_thumbnail = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_servers' AND COLUMN_NAME = 'thumbnail') = 0,
    'ALTER TABLE pulsestats_servers ADD COLUMN thumbnail VARCHAR(128) DEFAULT NULL AFTER image',
    'DO 0'
);
PREPARE add_server_thumbnail_stmt FROM @add_server_thumbnail;
EXECUTE add_server_thumbnail_stmt;
DEALLOCATE PREPARE add_server_thumbnail_stmt;
