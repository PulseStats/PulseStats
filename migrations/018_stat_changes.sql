-- The main player stat's log (issue #363): why a player's skill (or whichever stat the server ranks by) moved.
-- One row per gameplay change, with the event that caused it; schema.sql has the same table for a new database.

CREATE TABLE IF NOT EXISTS pulsestats_stat_changes (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id  INT NOT NULL,
    entity_id  BIGINT UNSIGNED NOT NULL,
    stat_id    INT NOT NULL,
    reason     VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,     -- the event's name, or what a plugin's push said
    delta      DOUBLE NOT NULL,
    value      DOUBLE NOT NULL,                              -- the stat after this change
    changed_at DATETIME(3) NOT NULL,

    INDEX idx_stat_changes_player (entity_id, stat_id, changed_at),
    INDEX idx_stat_changes_time (changed_at),                -- cleanup (CleanupTimeDays, like the events)

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
