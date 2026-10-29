-- ============================================================================
-- PulseStats schema  (MySQL 8.0+ / MariaDB 10.6+)
--
-- Tags:  [FIX] bug in the original   [CHANGED] design change   [NEW] added   [REMOVED]
--
-- General notes
--  * Every statement is `CREATE TABLE IF NOT EXISTS`, so this file can run on every start. It can NOT
--    alter existing tables: put later changes in migrations/NNN_name.sql (applied once, tracked in
--    pulsestats_schema_migrations).
--  * [REMOVED] `SET FOREIGN_KEY_CHECKS = 0/1`. Tables are already created in dependency order, and if a
--    statement failed the "= 1" never ran, leaving foreign keys disabled on the connection.
--  * [CHANGED] Identifier-like columns (codes, keys, target names, SteamIDs) use utf8mb4_bin: the default
--    collation is case-insensitive, so the database treated 'AbC' and 'abc' as the same key while the
--    python code treats them as different.
--  * [CHANGED] ON DELETE: RESTRICT for things that own history (games, servers, entity types), CASCADE only
--    for leaf rows that make no sense without their parent (values, aliases, participants). The original
--    cascaded everywhere, so deleting a game or a server silently wiped all stats.
-- ============================================================================


-- ============================================================================
-- Global settings   [NEW] replaces config.json. Keys are dotted (PulseStats.port, Logging.level,
-- ServerConfig_Default.MinPlayers). The daemon inserts every missing default on its first start; edit the
-- values here (restart the daemon to apply). An environment variable PULSESTATS__<Section>__<key> wins over it.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_settings (
    setting_key   VARCHAR(128) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
    setting_value JSON NOT NULL,
    description   VARCHAR(255) NULL,
    updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Games
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_games (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(64) NOT NULL,
    short_name  VARCHAR(16) COLLATE utf8mb4_bin NOT NULL UNIQUE,
    hidden      TINYINT(1) NOT NULL DEFAULT 0,
    image       VARCHAR(128) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Servers
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers (
    id                    INT AUTO_INCREMENT PRIMARY KEY,
    game_id               INT NOT NULL,
    -- [CHANGED] was `token VARCHAR(64) UNIQUE` (plaintext). Now sha256(token) as 64 hex chars:
    -- your panel generates the token, shows it ONCE, and stores only the hash.
    token_hash            CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    name                  VARCHAR(128) NOT NULL,
    short_name            VARCHAR(32) COLLATE utf8mb4_bin NOT NULL UNIQUE,
    ip                    VARCHAR(45) NOT NULL,
    port                  SMALLINT UNSIGNED NOT NULL,
    is_online             TINYINT(1) NOT NULL DEFAULT 0,
    hidden                TINYINT(1) NOT NULL DEFAULT 0,
    disabled              TINYINT(1) NOT NULL DEFAULT 0,
    current_players_count INT NOT NULL DEFAULT 0,
    max_players_count     INT NOT NULL DEFAULT 0,
    current_map           VARCHAR(64) NOT NULL DEFAULT '',
    last_connected        DATETIME NULL,
    -- [NEW] highest event sequence number that is safely stored. The plugin resends everything after it
    -- when it reconnects (at-least-once delivery) and the daemon drops duplicates.
    last_event_seq        BIGINT UNSIGNED NOT NULL DEFAULT 0,

    -- [REMOVED] `INDEX idx_server_lookup (ip, port)`: the UNIQUE key below already is that index.
    UNIQUE KEY uq_server_identifier (ip, port),

    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Entity types   (per SERVER: every server owns its own schema, as in your original design)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_entity_types (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    server_id      INT NOT NULL,
    code         VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name VARCHAR(128) NOT NULL,
    data         JSON NOT NULL,          -- e.g. {"auto_create": false}; the daemon always supplies it

    UNIQUE KEY uq_entity_type (server_id, code),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Entities   [CHANGED] players, weapons, maps and the server itself are ALL rows here (per server).
-- target_name is the natural key: SteamID64 for players, "ak47" for a weapon, the server short_name
-- for the 'server' entity.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_entities (
    id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    type_id     INT NOT NULL,
    target_name VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    data        JSON NOT NULL,
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_entity (type_id, target_name),
    INDEX idx_entities_server (server_id),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Players   [FIX] the original had `server_id` AND a GLOBAL `unique_id UNIQUE`: a SteamID could only
-- ever exist on the first server it joined, which contradicts per-server players.
-- [CHANGED] A player is now an entity of type 'player' (so unique per server by (type_id, target_name));
-- this table only holds the profile.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_players (
    entity_id    BIGINT UNSIGNED PRIMARY KEY,
    current_name VARCHAR(128) NOT NULL,
    current_ip   VARCHAR(45) NOT NULL DEFAULT '',     -- personal data: purge/anonymise per your retention policy
    first_joined DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    INDEX idx_players_last_seen (last_seen),
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Player aliases (names and IPs a player used)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_player_changes (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    player_id     BIGINT UNSIGNED NOT NULL,
    changed_key   ENUM('ip', 'name') NOT NULL,
    changed_value VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    first_seen    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    times_used    INT UNSIGNED NOT NULL DEFAULT 1,       -- [NEW] like HLstatsX's alias counters

    -- [FIX] the original unique key ignored `changed_key`
    UNIQUE KEY uq_player_change (player_id, changed_key, changed_value),
    INDEX idx_player_history (player_id, last_seen),

    FOREIGN KEY (player_id) REFERENCES pulsestats_players(entity_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Player sessions: one row per connection of a player to a server (written on connect and disconnect).
-- [FIX] the CREATE had no IF NOT EXISTS, so the SECOND daemon start failed with "table already exists".
-- [NEW] last_seen = heartbeat (the daemon refreshes it every minute); after a crash open sessions are closed at it.
--       state = what the player is doing right now: active / afk / spec (the plugin pushes state changes).
-- session_seconds (JSON, set on disconnect): {"total": 1800, "active": 1500, "afk": 200, "spec": 100}
-- The website's live view: rows with disconnected_at IS NULL; it only needs connected_at + UTC_TIMESTAMP().
-- If you already created the old version of this table (no last_seen/state), DROP it once: it holds no data yet.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_player_sessions (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id       INT NOT NULL,
    player_id       BIGINT UNSIGNED NOT NULL,
    connected_at    DATETIME NOT NULL,
    disconnected_at DATETIME NULL,
    last_seen       DATETIME NOT NULL,
    state           VARCHAR(8) NOT NULL DEFAULT 'active',
    session_seconds JSON NULL,

    INDEX idx_sessions_open (server_id, disconnected_at),
    INDEX idx_sessions_player (player_id, connected_at),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Stat definitions   [CHANGED] the entity type is a real foreign key
-- (the original stored the type as a string `entity_type_code`, nothing checked it)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_stat_definitions (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    server_id      INT NOT NULL,
    entity_type_id INT NOT NULL,
    stat_key       VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name   VARCHAR(128) NOT NULL,
    description    VARCHAR(256) NULL DEFAULT NULL,
    value_config   JSON NOT NULL,
    is_main        TINYINT(1) NOT NULL DEFAULT 0,
    is_leaderboard TINYINT(1) NOT NULL DEFAULT 0,
    is_hidden      TINYINT(1) NOT NULL DEFAULT 0,

    UNIQUE KEY uq_stat_definition (entity_type_id, stat_key),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Info definitions
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_info_definitions (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    server_id      INT NOT NULL,
    entity_type_id INT NOT NULL,
    info_key       VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name   VARCHAR(128) NOT NULL,
    description    VARCHAR(256) NULL DEFAULT NULL,
    value_type     VARCHAR(10) NOT NULL,
    default_value  JSON NOT NULL,          -- [CHANGED] typed JSON (0 stays a number, false stays a bool)
    is_hidden      TINYINT(1) NOT NULL DEFAULT 0,
    web_only       BOOLEAN NULL DEFAULT FALSE,

    UNIQUE KEY uq_info_definition (entity_type_id, info_key),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Stat values   [CHANGED] ONE table for every entity type (players, weapons, servers...), typed columns.
--
-- [FIX] The original had `stat_value VARCHAR(32)` and an index `stat_value DESC`: numbers sorted as
-- TEXT ('9' ranked above '10000'), long strings were truncated or rejected, and every leaderboard
-- would have been wrong. Now: value_int (ints and bools as 0/1), value_real, value_text. Exactly one
-- of them is used per stat, chosen by the stat's type.
-- [REMOVED] `server_id` in the key: the entity already belongs to one server, so the key is (entity, stat).
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_stat_values (
    entity_id  BIGINT UNSIGNED NOT NULL,
    stat_id    INT NOT NULL,
    value_int  BIGINT NULL,
    value_real DOUBLE NULL,
    value_text VARCHAR(255) NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (entity_id, stat_id),

    -- "top N by <stat>": the index is ordered by the value (MySQL 8 honours DESC, MariaDB < 10.8 scans backwards)
    INDEX idx_leaderboard_int  (stat_id, value_int DESC, entity_id),
    INDEX idx_leaderboard_real (stat_id, value_real DESC, entity_id),

    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Info values   [FIX] the original `DEFAULT SELECT default_value FROM ...` is not valid SQL (a column
-- default can't be a subquery) and its leaderboard index referenced a column (`player_id`) that the
-- entity table does not have. Infos are descriptive, nobody ranks by them, so no index either.
-- The daemon fills the definition's default when it creates a row.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_info_values (
    entity_id  BIGINT UNSIGNED NOT NULL,
    info_id    INT NOT NULL,
    info_value JSON NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (entity_id, info_id),

    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (info_id) REFERENCES pulsestats_info_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Server config overrides (config.json "ServerConfig_Default" < these rows)
-- [CHANGED] config_value is JSON (typed) instead of TEXT: 0 / false / "0" are different things.
-- Key is dotted: 'css_zescape.human_damage_points'.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers_config (
    server_id    INT NOT NULL,
    config_key   VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    config_value JSON NOT NULL,

    PRIMARY KEY (server_id, config_key),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Event types   [CHANGED] the entity type is a foreign key
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_event_types (
    id                   INT AUTO_INCREMENT PRIMARY KEY,
    server_id              INT NOT NULL,
    event_name           VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    event_displayname    VARCHAR(256) NOT NULL,
    event_entity_type_id INT NULL DEFAULT NULL,
    event_data           JSON NOT NULL,                  -- payload field schema, see event/Event.py
    event_override_name  VARCHAR(64) NULL DEFAULT NULL,
    description          VARCHAR(255) NULL DEFAULT NULL,
    is_active            TINYINT(1) NOT NULL DEFAULT 1,
    created_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    -- [REMOVED] idx_event_type_name / idx_event_entity_code: the unique key covers lookups by name
    UNIQUE KEY uq_event_types (server_id, event_name),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (event_entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Event roles (attacker / victim / weapon ...) -> which entity type plays each role
-- [REMOVED] server_id: roles belong to the event type, which already belongs to one server.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_event_roles (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    event_type_id       INT NOT NULL,
    role_key            VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    role_entity_type_id INT NOT NULL,

    UNIQUE KEY uq_event_role (event_type_id, role_key),

    FOREIGN KEY (event_type_id) REFERENCES pulsestats_event_types(id) ON DELETE CASCADE,
    FOREIGN KEY (role_entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Raw event log   (append-only: lets you recompute stats after changing a rule)
--
-- [CHANGED] occurred_at (game server clock) is separate from received_at; DATETIME instead of TIMESTAMP
-- (which stops in 2038). server_seq + UNIQUE(server_id, server_seq) = idempotent inserts.
-- Volume tip: this is the biggest table. Cleanup deletes rows older than `CleanupTimeDays` in small
-- batches. If you outgrow that, partition by week and DROP PARTITION instead - but MySQL cannot combine
-- partitioning with foreign keys, so you would drop the FKs of this table (and event_participants).
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_events (
    id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    event_type_id INT NOT NULL,
    server_seq    BIGINT UNSIGNED NULL,
    event_data    JSON NOT NULL,
    occurred_at   DATETIME(3) NOT NULL,
    received_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    UNIQUE KEY uq_event_seq (server_id, server_seq),      -- several NULL seqs are allowed
    INDEX idx_events_lookup (server_id, event_type_id, occurred_at),
    INDEX idx_events_time (occurred_at),                  -- cleanup

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (event_type_id) REFERENCES pulsestats_event_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Who took part in an event   [NEW] "show me this player's kills / deaths" without scanning JSON.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_event_participants (
    event_id  BIGINT UNSIGNED NOT NULL,
    role_key  VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    entity_id BIGINT UNSIGNED NOT NULL,

    PRIMARY KEY (event_id, role_key),
    INDEX idx_participant_entity (entity_id, event_id),

    FOREIGN KEY (event_id) REFERENCES pulsestats_events(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- PERIODS AND AWARDS   [NEW]
--
-- A period is a time window of one server, optionally tied to an entity (a map, for example). Which events open and
-- close it is DATA, so the daemon never needs to know what a "map" is:
--   kind 'map'    open_event 'map_start'  close_event 'map_end'  scope_role 'map'   (the entity of that role = the map)
--   kind 'week'   interval_days 7                                                    (aligned windows, no events)
-- While a period is open, every change of a stat that an award uses is also added to period_stats. When the period
-- closes, the awards are computed from those counters and written to pulsestats_awards.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_period_types (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    kind          VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    display_name  VARCHAR(128) NOT NULL,
    open_event    VARCHAR(64) NULL,
    close_event   VARCHAR(64) NULL,
    scope_role    VARCHAR(64) NULL,
    interval_days INT NULL,
    is_active     TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_period_type (server_id, kind),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_award_definitions (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    server_id        INT NOT NULL,
    period_kind      VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    award_key        VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name     VARCHAR(128) NOT NULL,
    description      VARCHAR(256) NULL,
    entity_type_id   INT NOT NULL,
    -- an expression over the STAT KEYS of that entity type, evaluated on the period's counters: "infections"
    -- or "infections * 2 + damage_total // 1000"
    value_expression VARCHAR(512) NOT NULL,
    sort_order       VARCHAR(4) NOT NULL DEFAULT 'desc',     -- 'desc' (highest wins) or 'asc'
    min_value        DOUBLE NOT NULL DEFAULT 1,              -- needs at least this value to be awarded
    top_n            INT NOT NULL DEFAULT 1,                 -- how many ranks are awarded
    -- '' = applies to every period of that kind; a target_name (e.g. 'ze_mako_reactor') = only for that scope entity,
    -- and it REPLACES the global award with the same key there. That is how maps get their own awards.
    scope_target     VARCHAR(128) COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    is_active        TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_award_definition (server_id, period_kind, award_key, scope_target),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_periods (
    id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id       INT NOT NULL,
    kind            VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    scope_entity_id BIGINT UNSIGNED NULL,
    started_at      DATETIME NOT NULL,
    ended_at        DATETIME NULL,                           -- NULL = running now
    data            JSON NULL,                               -- {"duration_seconds": .., "participants": .., "aborted": false}

    INDEX idx_periods_server (server_id, kind, ended_at),
    INDEX idx_periods_scope (scope_entity_id, started_at),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (scope_entity_id) REFERENCES pulsestats_entities(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_period_stats (
    period_id BIGINT UNSIGNED NOT NULL,
    entity_id BIGINT UNSIGNED NOT NULL,
    stat_id   INT NOT NULL,
    value     DOUBLE NOT NULL,

    PRIMARY KEY (period_id, entity_id, stat_id),
    INDEX idx_period_stats_entity (entity_id),
    FOREIGN KEY (period_id) REFERENCES pulsestats_periods(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_awards (
    id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    period_id     BIGINT UNSIGNED NOT NULL,
    award_key     VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    entity_id     BIGINT UNSIGNED NOT NULL,
    rank_position TINYINT UNSIGNED NOT NULL,                 -- 1 = winner ("rank" is a reserved word in MySQL 8)
    value         DOUBLE NOT NULL,

    UNIQUE KEY uq_award_rank (period_id, award_key, rank_position),
    INDEX idx_awards_entity (entity_id),
    FOREIGN KEY (period_id) REFERENCES pulsestats_periods(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Applied migrations (see DatabaseHandler.apply_schema)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_schema_migrations (
    version    VARCHAR(64) PRIMARY KEY,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- *_defaults tables: the templates a NEW server is cloned from (one set per GAME).
--
-- Same columns as the real per-server tables, with two differences:
--   * `game_id` instead of `server_id`  (a default belongs to a game, e.g. 'css' or 'cssze')
--   * the foreign keys point at the *_defaults tables
-- Keep them in step: when you add a column to pulsestats_stat_definitions (etc.), add it here too,
-- and to the INSERT ... SELECT in clone_defaults.sql.
--
-- `web_only` (info definitions): pictures and other things only the website uses. Cloned like the others;
-- the daemon decides to ignore them. If your real pulsestats_info_definitions has no `web_only` column yet:
--   ALTER TABLE pulsestats_info_definitions ADD COLUMN web_only TINYINT(1) NOT NULL DEFAULT 0 AFTER is_hidden;
-- Safe to run repeatedly (CREATE TABLE IF NOT EXISTS).
-- ============================================================================

CREATE TABLE IF NOT EXISTS pulsestats_entity_types_defaults (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    game_id      INT NOT NULL,
    code         VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name VARCHAR(128) NOT NULL,
    data         JSON NOT NULL,

    UNIQUE KEY uq_entity_type_default (game_id, code),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_info_definitions_defaults (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    game_id        INT NOT NULL,
    entity_type_id INT NOT NULL,
    info_key       VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name   VARCHAR(128) NOT NULL,
    description    VARCHAR(256) NULL DEFAULT NULL,
    value_type     VARCHAR(10) NOT NULL,
    default_value  JSON NOT NULL,
    is_hidden      TINYINT(1) NOT NULL DEFAULT 0,
    web_only       TINYINT(1) NOT NULL DEFAULT 0,

    UNIQUE KEY uq_info_definition_default (entity_type_id, info_key),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_stat_definitions_defaults (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    game_id        INT NOT NULL,
    entity_type_id INT NOT NULL,
    stat_key       VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name   VARCHAR(128) NOT NULL,
    description    VARCHAR(256) NULL DEFAULT NULL,
    value_config   JSON NOT NULL,
    is_main        TINYINT(1) NOT NULL DEFAULT 0,
    is_leaderboard TINYINT(1) NOT NULL DEFAULT 0,
    is_hidden      TINYINT(1) NOT NULL DEFAULT 0,

    UNIQUE KEY uq_stat_definition_default (entity_type_id, stat_key),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_event_types_defaults (
    id                   INT AUTO_INCREMENT PRIMARY KEY,
    game_id              INT NOT NULL,
    event_name           VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    event_displayname    VARCHAR(256) NOT NULL,
    event_entity_type_id INT NULL DEFAULT NULL,
    event_data           JSON NOT NULL,
    event_override_name  VARCHAR(64) NULL DEFAULT NULL,
    description          VARCHAR(255) NULL DEFAULT NULL,
    is_active            TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_event_type_default (game_id, event_name),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (event_entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_event_roles_defaults (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    event_type_id       INT NOT NULL,
    role_key            VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    role_entity_type_id INT NOT NULL,

    UNIQUE KEY uq_event_role_default (event_type_id, role_key),
    FOREIGN KEY (event_type_id) REFERENCES pulsestats_event_types_defaults(id) ON DELETE CASCADE,
    FOREIGN KEY (role_entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Defaults for server config, period types and award definitions   [NEW]
-- (cloned to a server like the other *_defaults tables, see defaults_import/tools/clone_defaults.sql)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers_config_defaults (
    game_id      INT NOT NULL,
    config_key   VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    config_value JSON NOT NULL,

    PRIMARY KEY (game_id, config_key),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_period_types_defaults (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    game_id       INT NOT NULL,
    kind          VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    display_name  VARCHAR(128) NOT NULL,
    open_event    VARCHAR(64) NULL,
    close_event   VARCHAR(64) NULL,
    scope_role    VARCHAR(64) NULL,
    interval_days INT NULL,
    is_active     TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_period_type_default (game_id, kind),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_award_definitions_defaults (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    game_id          INT NOT NULL,
    period_kind      VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    award_key        VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name     VARCHAR(128) NOT NULL,
    description      VARCHAR(256) NULL,
    entity_type_id   INT NOT NULL,
    value_expression VARCHAR(512) NOT NULL,
    sort_order       VARCHAR(4) NOT NULL DEFAULT 'desc',
    min_value        DOUBLE NOT NULL DEFAULT 1,
    top_n            INT NOT NULL DEFAULT 1,
    scope_target     VARCHAR(128) COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    is_active        TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_award_definition_default (game_id, period_kind, award_key, scope_target),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
