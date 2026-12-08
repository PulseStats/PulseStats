-- Config groups: config values that are only in force some of the time (a Christmas event, a weekend happy
-- hour). See server/ConfigGroups.py and the table's comment in schema.sql.
--
-- CREATE TABLE IF NOT EXISTS: a database created from the current schema.sql already has it.

CREATE TABLE IF NOT EXISTS pulsestats_config_groups (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    name          VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    description   VARCHAR(255) NULL,
    config_values JSON NOT NULL,                                 -- {"SkillMode": 2, "css_zescape.x": 10}
    mode          ENUM('schedule', 'on', 'off') NOT NULL DEFAULT 'schedule',
    starts_at     DATETIME NULL,                                 -- UTC; NULL = no start
    ends_at       DATETIME NULL,                                 -- UTC; NULL = no end
    yearly        TINYINT(1) NOT NULL DEFAULT 0,                 -- only the month, day and time of the window count
    weekdays      JSON NULL,                                     -- [4, 5]: Monday = 0; NULL = every day
    daily_from    CHAR(5) NULL,                                  -- "20:00"; with daily_until, may cross midnight
    daily_until   CHAR(5) NULL,
    priority      INT NOT NULL DEFAULT 0,                        -- the higher wins a key two groups set
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_config_group_name (server_id, name),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
