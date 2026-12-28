-- ============================================================================
-- PulseStats schema  (MySQL 8.0+ / MariaDB 10.6+)
--
-- General notes
--  * Every statement is `CREATE TABLE IF NOT EXISTS`, so this file can run on every start. It does not alter
--    existing tables; schema changes are applied here while the project is unreleased.
--  * No `SET FOREIGN_KEY_CHECKS = 0/1`: tables are created in dependency order (and a failure between the two
--    statements would leave foreign keys disabled on the connection).
--  * Identifier-like columns (codes, keys, target names, SteamIDs) use utf8mb4_bin: the default collation is
--    case-insensitive, it would treat 'AbC' and 'abc' as the same key while the python code treats them as different.
--  * ON DELETE: RESTRICT for things that own history (games, servers, entity types), CASCADE only for leaf rows
--    that make no sense without their parent (values, aliases, participants): deleting a game or a server must
--    not silently wipe its stats.
-- ============================================================================


-- ============================================================================
-- Global settings (there is no config file). Keys are dotted (PulseStats.port, Logging.level,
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
    -- paths/URLs the website renders; the daemon only stores them (`image` is the artwork, `thumbnail` the logo)
    image       VARCHAR(128) DEFAULT NULL,
    thumbnail   VARCHAR(128) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Servers
-- main_player_stat is the stat its players are ranked by by default.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers (
    id                    INT AUTO_INCREMENT PRIMARY KEY,
    game_id               INT NOT NULL,
    -- sha256(token) as 64 hex chars: the panel generates the token, shows it ONCE, and stores only the hash.
    token_hash            CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    name                  VARCHAR(128) NOT NULL,
    name_from_hostname    TINYINT(1) NOT NULL DEFAULT 0,   -- 1: `name` follows the game server's hostname
    short_name            VARCHAR(32) COLLATE utf8mb4_bin NOT NULL UNIQUE,
    ip                    VARCHAR(45) NOT NULL,
    port                  SMALLINT UNSIGNED NOT NULL,
    is_online             TINYINT(1) NOT NULL DEFAULT 0,
    hidden                TINYINT(1) NOT NULL DEFAULT 0,
    disabled              TINYINT(1) NOT NULL DEFAULT 0,
    current_players_count INT NOT NULL DEFAULT 0,
    max_players_count     INT NOT NULL DEFAULT 0,
    main_player_stat      VARCHAR(64) COLLATE utf8mb4_bin NULL DEFAULT NULL,
    -- like a game's: `image` is the banner, `thumbnail` the small icon (the website renders them, the daemon stores them)
    image                 VARCHAR(128) DEFAULT NULL,
    thumbnail             VARCHAR(128) DEFAULT NULL,
    last_connected        DATETIME NULL,
    -- highest event sequence number that is safely stored. The plugin resends everything after it
    -- when it reconnects (at-least-once delivery) and the daemon drops duplicates.
    last_event_seq        BIGINT UNSIGNED NOT NULL DEFAULT 0,

    UNIQUE KEY uq_server_identifier (ip, port),

    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Entity types   (per SERVER: every server owns its own schema)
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
-- Entities: players, weapons, maps and the server itself are ALL rows here (per server).
-- target_name is the natural key: SteamID64 for players, "ak47" for a weapon, the server short_name
-- for the 'server' entity.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_entities (
    id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    type_id     INT NOT NULL,
    target_name VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    -- free-form: {"display_name": "AK-47", "image": "/images/weapons/ak47.png"} (the panel writes both)
    data        JSON NOT NULL,
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- last time one of its stat/info values changed (Repository.write_batch); NULL = never, only created_at
    -- applies. The only "last activity" a delete_entities schedule (pulsestats_schedules) has to go on.
    updated_at  DATETIME NULL,

    UNIQUE KEY uq_entity (type_id, target_name),
    INDEX idx_entities_server (server_id),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Players: a player is an entity of type 'player' (unique per server by (type_id, target_name));
-- this table only holds the profile.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_players (
    entity_id    BIGINT UNSIGNED PRIMARY KEY,
    current_name VARCHAR(128) NOT NULL,
    current_ip   VARCHAR(45) NOT NULL DEFAULT '',     -- personal data: purge/anonymise per your retention policy
    first_joined DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    hide_rank    TINYINT(1) NOT NULL DEFAULT 0,
    hide_profile TINYINT(1) NOT NULL DEFAULT 0,

    INDEX idx_players_last_seen (last_seen),
    -- the global player search (WebRepository.search_players): a name typed in the header is a prefix range here
    INDEX idx_players_name (current_name),
    -- the new players of the last hours (WebRepository.new_players_per_hour / new_players_count): a range here
    INDEX idx_players_first_joined (first_joined),
    -- the players of one address (#737: Repository.players_with_ip, a client Steam has not validated)
    INDEX idx_players_current_ip (current_ip),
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
    times_used    INT UNSIGNED NOT NULL DEFAULT 1,       -- like HLstatsX's alias counters

    UNIQUE KEY uq_player_change (player_id, changed_key, changed_value),
    INDEX idx_player_history (player_id, last_seen),
    INDEX idx_player_change_value (changed_key, changed_value),   -- an admin's search by address (#778)

    FOREIGN KEY (player_id) REFERENCES pulsestats_players(entity_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Player sessions: one row per connection of a player to a server (written on connect and disconnect).
-- last_seen = heartbeat (the daemon refreshes it every minute); after a crash open sessions are closed at it.
--       state = what the player is doing right now: active / afk / spec (the plugin pushes state changes).
-- session_seconds (JSON, set on disconnect): {"total": 1800, "active": 1500, "afk": 200, "spec": 100}
--                 (+ "aborted": true when a crash ended it)
-- live_seconds = the same as of last_seen, while the session is open: what a crash leaves of it.
-- The website's live view: rows with disconnected_at IS NULL; it only needs connected_at + UTC_TIMESTAMP().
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
    live_seconds    JSON NULL,
    -- what the visit gained, {stat_key: {"gained", "total"}} of the stats that moved, written when it ends (038)
    session_stats   JSON NULL,
    -- how the daemon knew who it was (#737): NULL = Steam validated the id; 'ip_match' = Steam had not, and the
    -- client was attached by its address to the one player it belongs to; 'unvalidated' = counted under the id
    -- its client gave, which Steam did not check (UnvalidatedPlayers)
    identified_by   VARCHAR(16) NULL,

    INDEX idx_sessions_open (server_id, disconnected_at),
    INDEX idx_sessions_player (player_id, connected_at),
    -- the latest session of each player on a server (session_stat_trends: MAX(id) GROUP BY player_id) is read
    -- from this index alone, so the players page's trend step stays constant as the sessions grow (#268)
    INDEX idx_sessions_server_player (server_id, player_id, id),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Stat definitions (the entity type is a foreign key)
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
    value_type     VARCHAR(74) NOT NULL,
    default_value  JSON NOT NULL,          -- typed JSON (0 stays a number, false stays a bool)
    value_config   JSON NULL,               -- event-driven info updates; migration 001 fills legacy rows
    is_hidden      TINYINT(1) NOT NULL DEFAULT 0,
    web_only       BOOLEAN NULL DEFAULT FALSE,

    UNIQUE KEY uq_info_definition (entity_type_id, info_key),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Stat values: ONE table for every entity type (players, weapons, servers...), with typed columns so numbers sort
-- as numbers: value_int (ints and bools as 0/1), value_real, value_text. Exactly one of them is used per stat,
-- chosen by the stat's type. The key is (entity, stat): the entity already belongs to one server.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_stat_values (
    entity_id  BIGINT UNSIGNED NOT NULL,
    stat_id    INT NOT NULL,
    value_int  BIGINT NULL,
    value_real DOUBLE NULL,
    value_text VARCHAR(255) NULL,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

    PRIMARY KEY (entity_id, stat_id),

    -- "top N by <stat>": the index is ordered by the value (MySQL 8 honours DESC, MariaDB < 10.8 scans backwards)
    INDEX idx_leaderboard_int  (stat_id, value_int DESC, entity_id),
    INDEX idx_leaderboard_real (stat_id, value_real DESC, entity_id),

    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Why an entity's MAIN stat moved (#363): one row per gameplay change of it (the stat its type is ranked by,
-- Server.main_stat: a player's skill, a weapon's kills), with the event that caused it. "+2 for an infection, +2 for
-- a zombie kill" - so a profile can say where the 1,100 skill points came from. Admin edits are not logged here
-- (they are in the panel's audit).
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_stat_changes (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    server_id  INT NOT NULL,
    entity_id  BIGINT UNSIGNED NOT NULL,
    stat_id    INT NOT NULL,
    reason     VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,     -- the event's name, or what a plugin's push said
    delta      DOUBLE NOT NULL,
    value      DOUBLE NOT NULL,                              -- the stat after this change
    changed_at DATETIME(3) NOT NULL,
    -- the finest period open then (the map it was on). No foreign key: pulsestats_periods is created below this
    -- table, and a period that is gone leaves a change without a link, not a change that cannot be written.
    period_id  BIGINT UNSIGNED NULL,

    INDEX idx_stat_changes_player (entity_id, stat_id, changed_at),
    INDEX idx_stat_changes_time (changed_at),                -- cleanup (CleanupTimeDays, like the events)
    INDEX idx_stat_changes_reason (server_id, stat_id, reason), -- the leaderboard of one reason

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Info values. Infos are descriptive and nobody ranks by them; the one value index is for the members of a group
-- (a clan, a country: the players whose info holds its target name). A missing row means the definition's default
-- value.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_info_values (
    entity_id  BIGINT UNSIGNED NOT NULL,
    info_id    INT NOT NULL,
    info_value JSON NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    -- the value as text, cut to a target name's length: what a group's members are looked up and grouped by
    -- (migration 020). VIRTUAL: computed, only the index below keeps it
    value_key  VARCHAR(128) COLLATE utf8mb4_bin GENERATED ALWAYS AS (LEFT(JSON_UNQUOTE(info_value), 128)) VIRTUAL,
    PRIMARY KEY (entity_id, info_id),
    INDEX idx_info_values_key (info_id, value_key),

    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (info_id) REFERENCES pulsestats_info_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Server config overrides (the ServerConfig_Default.* settings < these rows)
-- config_value is JSON (typed): 0 / false / "0" are different things.
-- Key is dotted: 'css_zescape.human_damage_points'.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers_config (
    server_id    INT NOT NULL,
    config_key   VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    config_value JSON NOT NULL,
    description  VARCHAR(255) NULL,           -- what the key is for, given when it was added (migration 023)
    formula      JSON NULL,                    -- {display_name, category}: the key is a formula of the Formulas page (035)

    PRIMARY KEY (server_id, config_key),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Event types (the entity type is a foreign key)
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
    dont_save            TINYINT(1) NOT NULL DEFAULT 0,   -- 1: process it, never keep the row (see event/EventManager.py)
    ignore_min_players   TINYINT(1) NOT NULL DEFAULT 0,   -- 1: its stats count however empty the server is (#254)
    is_active            TINYINT(1) NOT NULL DEFAULT 1,
    listeners            JSON NULL,                       -- what it does on its own (#497), see event/listeners.py
    created_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    UNIQUE KEY uq_event_types (server_id, event_name),

    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (event_entity_type_id) REFERENCES pulsestats_entity_types(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Event roles (attacker / victim / weapon ...) -> which entity type plays each role
-- No server_id: roles belong to the event type, which already belongs to one server.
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
-- occurred_at (game server clock) is separate from received_at; DATETIME, not TIMESTAMP (which stops in 2038). server_seq + UNIQUE(server_id, server_seq) = idempotent inserts.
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
-- Who took part in an event: "show me this player's kills / deaths" without scanning JSON.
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
-- PERIODS AND AWARDS
--
-- A period is a time window of one server, optionally tied to an entity (a map, for example). Which events open and
-- close it is DATA, so the daemon never needs to know what a "map" is:
--   kind 'map'    open_event 'map_start'  close_event 'map_end'  scope_role 'map'   (the entity of that role = the map)
--   kind 'week'   interval_days 7                                                    (aligned windows, no events)
-- Periods nest by `level`: when a period opens, its super period (parent_id) is the open period of the nearest higher
-- level (map 10 < event 20 < day 30 < week 40). A type without a level is not nested.
-- While a period is open, every stat change is added to period_stats (the sum of the changes, and the value before
-- and after), every info change to period_infos, and the players who play in it to period_players. When the period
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
    level         INT NULL,                                  -- nesting: higher = wider (week 40 > day 30 > map 10); NULL = not nested
    requires_kind VARCHAR(32) COLLATE utf8mb4_bin NULL,      -- only runs while a period of THAT kind is open (period/PeriodManager.py)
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
    -- what is ranked, evaluated on the period's counters of each entity that changed a stat it reads:
    -- {"value": "infections * 2 + damage_total // 1000"}, or a stat-rule style if/elif/else list with variables:
    -- {"variables": {"kd": "kills / max(deaths, 1)"}, "value": [{"if": "kills >= 10", "then": "variables.kd"}]}
    -- (an entity no branch applies to is not ranked). value_expression is the older plain form ({"value": ...}).
    value_expression VARCHAR(512) NULL,
    value_config     JSON NULL,
    -- a picture for the award: a trophy, a medal, a weapon icon. A path or a URL the website renders; the daemon
    -- stores the text and never a file, exactly like a game's or an entity's image.
    image            VARCHAR(256) NULL DEFAULT NULL,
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
    parent_id       BIGINT UNSIGNED NULL,                    -- the super period (the open period of the nearest higher level)
    scope_entity_id BIGINT UNSIGNED NULL,
    started_at      DATETIME NOT NULL,
    ended_at        DATETIME NULL,                           -- NULL = running now
    data            JSON NULL,                               -- {"duration_seconds": .., "participants": .., "players": .., "aborted": false}

    INDEX idx_periods_server (server_id, kind, ended_at),
    INDEX idx_periods_scope (scope_entity_id, started_at),
    INDEX idx_periods_parent (parent_id),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE RESTRICT,
    FOREIGN KEY (parent_id) REFERENCES pulsestats_periods(id) ON DELETE SET NULL,
    FOREIGN KEY (scope_entity_id) REFERENCES pulsestats_entities(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- One row per stat an entity changed during the period (every stat, not only the ones awards use; admin edits do not
-- count). value = the sum of the changes (numeric stats, 0 for text/bool); start_value / end_value = the stat before
-- its first change in the period and after its last one, for every type (NULL on rows written before they existed).
CREATE TABLE IF NOT EXISTS pulsestats_period_stats (
    period_id   BIGINT UNSIGNED NOT NULL,
    entity_id   BIGINT UNSIGNED NOT NULL,
    stat_id     INT NOT NULL,
    value       DOUBLE NOT NULL,
    start_value JSON NULL,
    end_value   JSON NULL,

    PRIMARY KEY (period_id, entity_id, stat_id),
    INDEX idx_period_stats_entity (entity_id),
    FOREIGN KEY (period_id) REFERENCES pulsestats_periods(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- The infos an entity changed during the period: the value before the first change and after the last one.
CREATE TABLE IF NOT EXISTS pulsestats_period_infos (
    period_id   BIGINT UNSIGNED NOT NULL,
    entity_id   BIGINT UNSIGNED NOT NULL,
    info_id     INT NOT NULL,
    start_value JSON NULL,
    end_value   JSON NULL,

    PRIMARY KEY (period_id, entity_id, info_id),
    INDEX idx_period_infos_entity (entity_id),
    FOREIGN KEY (period_id) REFERENCES pulsestats_periods(id) ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (info_id) REFERENCES pulsestats_info_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- The players who played in the period: online when it opened, connected while it was open, or changed by an event.
CREATE TABLE IF NOT EXISTS pulsestats_period_players (
    period_id BIGINT UNSIGNED NOT NULL,
    player_id BIGINT UNSIGNED NOT NULL,
    -- the seconds they were playing in it, not AFK and not spectating (042), kept for the periods a breakdown is made
    -- of (a map); NULL when it is not known
    active_seconds INT UNSIGNED NULL,

    PRIMARY KEY (period_id, player_id),
    INDEX idx_period_players_player (player_id),
    FOREIGN KEY (period_id) REFERENCES pulsestats_periods(id) ON DELETE CASCADE,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Breakdowns: a player's totals per scope entity - what they did on each map, for as long as the map exists. A type
-- says it keeps one with {"breakdown": {"period": "map"}} in its `data` (EntityType.breakdown_period): when a period of
-- that kind closes, its players' counters (pulsestats_period_stats) are added here, in the same transaction as the
-- close, along with one more period played and the seconds they were playing in it. Nothing cleans these:
-- PeriodCleanupTimeDays deletes the per-period rows, which is exactly why the totals are kept apart. A period still
-- open is read from its own rows instead (Repository.breakdown_*), so the map being played is never missing.
CREATE TABLE IF NOT EXISTS pulsestats_breakdown_stats (
    scope_entity_id BIGINT UNSIGNED NOT NULL,                -- the map
    player_id       BIGINT UNSIGNED NOT NULL,
    stat_id         INT NOT NULL,                            -- a player stat that adds up (int, float, duration)
    value           DOUBLE NOT NULL,                         -- the sum of its changes over every closed period of the map

    PRIMARY KEY (scope_entity_id, player_id, stat_id),
    INDEX idx_breakdown_stats_player (player_id, stat_id),
    INDEX idx_breakdown_stats_rank (scope_entity_id, stat_id, value),
    FOREIGN KEY (scope_entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (stat_id) REFERENCES pulsestats_stat_definitions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_breakdown_players (
    scope_entity_id BIGINT UNSIGNED NOT NULL,
    player_id       BIGINT UNSIGNED NOT NULL,
    periods         INT UNSIGNED NOT NULL DEFAULT 0,         -- how many closed periods of the map they played in
    seconds         BIGINT UNSIGNED NOT NULL DEFAULT 0,      -- how long they were playing in them (not AFK, not spectating)
    last_at         DATETIME NULL,                           -- when the last of them ended

    PRIMARY KEY (scope_entity_id, player_id),
    INDEX idx_breakdown_players_player (player_id),
    FOREIGN KEY (scope_entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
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
-- Schedules: periodic entity maintenance an operator sets up directly (insert/edit rows, no API yet), run by
-- ScheduleManager (pulsestats/schedule/ScheduleManager.py). `entity_type` is a loose code, not a foreign key,
-- the same way pulsestats_period_types.scope_role is: the type can be re-created between restarts.
--   delete_entities: entities of `entity_type` not touched (pulsestats_entities.updated_at, or created_at if
--                    never touched) for more than `older_than_days`.
--   reset_stats:     stat_keys (NULL = every resettable stat of the type) of target_name (NULL = every entity
--                    of the type) back to their initial value.
--   reset_breakdowns: the breakdown totals (a player's stats per map) of target_name (NULL = every entity of
--                    the type) are deleted. A type that keeps the breakdown is the scope side (one map, every
--                    player); any other type is the player side (one player, every map).
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_schedules (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    server_id       INT NOT NULL,
    name            VARCHAR(128) NOT NULL,
    entity_type     VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    action          ENUM('delete_entities', 'reset_stats', 'reset_breakdowns') NOT NULL,
    target_name     VARCHAR(128) COLLATE utf8mb4_bin NULL,       -- reset_stats / reset_breakdowns; NULL = every entity of the type
    stat_keys       JSON NULL,                                   -- reset_stats only; NULL = every resettable stat
    older_than_days INT NOT NULL DEFAULT 28,                      -- delete_entities only
    interval_hours  INT NOT NULL DEFAULT 24,                      -- how often this schedule itself runs
    is_active       TINYINT(1) NOT NULL DEFAULT 1,
    last_run_at     DATETIME NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_schedule_name (server_id, name),
    INDEX idx_schedules_active (server_id, is_active),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Config groups: config values that are only in force some of the time (server/ConfigGroups.py). A Christmas
-- event that doubles the points every year from 20 December to 2 January, a weekend happy hour, a tournament.
-- While a group is on its values are the strongest layer of the server's config, above the server's own
-- overrides; when it goes off the server is back to what it was. `mode`: schedule (on while its schedule
-- says so: every part of it that is given has to hold), on, off. All times are UTC, like the periods.
-- ============================================================================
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


-- ============================================================================
-- Countdowns: "what is this server counting down to", read on its overview page (#232).
--
-- Nothing fires when one reaches zero: a countdown is a READING of something that already has a deadline, so
-- its three sources are the three things that have one.
--   schedule: the next run of a pulsestats_schedules row (last_run_at + interval_hours).
--   period:   the end of the open period of `period_kind`, for the kinds that end with the clock
--             (pulsestats_period_types.interval_days). A map has no predictable end, so a countdown on one
--             counts up from its start instead of lying about when it stops.
--   manual:   a date somebody typed. `repeat_hours` makes it roll forward instead of sitting at zero, which is
--             what "every Friday at 20:00" is, and how an event people attend keeps coming back.
-- `entity_type` + `target_name` is the optional thing it is ABOUT - the map they are going to play, the event
-- entity people attend - so a countdown can carry that entity's picture and link instead of being a bare clock.
--
-- `title` and `description` are the reader's words and `name` is the operator's handle (unique per server, like
-- a schedule's), because the same server wants two countdowns both titled "Next reset". `show_on_overview` is
-- the "should anyone see this" switch, separate from `is_active`: a countdown can be kept and not shown.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_countdowns (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    server_id        INT NOT NULL,
    name             VARCHAR(128) NOT NULL,
    title            VARCHAR(128) NOT NULL,
    description      VARCHAR(512) NULL,
    source           ENUM('manual', 'schedule', 'period') NOT NULL DEFAULT 'manual',
    schedule_id      INT NULL,                                     -- source = schedule
    period_kind      VARCHAR(32) COLLATE utf8mb4_bin NULL,         -- source = period
    ends_at          DATETIME NULL,                                -- source = manual
    repeat_hours     INT NULL,                                     -- manual: roll forward by this instead of ending
    entity_type      VARCHAR(64) COLLATE utf8mb4_bin NULL,         -- what it is about, when it is about something
    target_name      VARCHAR(128) COLLATE utf8mb4_bin NULL,
    show_on_overview TINYINT(1) NOT NULL DEFAULT 1,
    is_active        TINYINT(1) NOT NULL DEFAULT 1,
    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_countdown_name (server_id, name),
    INDEX idx_countdowns_shown (server_id, is_active, show_on_overview),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE,
    FOREIGN KEY (schedule_id) REFERENCES pulsestats_schedules(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Webhooks: a closed period's awards, posted to a community's Discord (or any URL that takes JSON).
--
-- One message per closed period that gave awards, batched, to every active webhook of the server whose
-- `period_kinds` lists the period's kind (NULL lists them all): a channel that wants the days and weeks does
-- not want every map of a 24/7 server. Posting is best effort (utils/webhooks.py) - a failure is a warning in
-- the log and `last_error` here, never a period that fails to close.
--
-- `url` is the credential of a Discord webhook (whoever holds it posts in that channel), so it is written by
-- the panel and read by the daemon and nothing else answers it whole. https to a public host only (#418).
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_webhooks (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    name          VARCHAR(64) NOT NULL,                          -- the operator's handle, unique per server
    url           VARCHAR(512) NOT NULL,                         -- a secret: the API only ever answers it masked
    format        ENUM('discord', 'json') NOT NULL DEFAULT 'discord',
    period_kinds  VARCHAR(512) COLLATE utf8mb4_bin NULL,         -- comma-separated kinds; NULL = every kind
    is_active     TINYINT(1) NOT NULL DEFAULT 1,
    last_sent_at  DATETIME NULL,                                 -- the last post, announcement or test
    last_ok       TINYINT(1) NULL,                               -- whether it worked; NULL = never sent
    last_error    VARCHAR(255) NULL,                             -- why it did not (never the URL)
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_webhook_name (server_id, name),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Stat pauses (the panel's "Stat pauses" page): while a period one matches is open, no stat counts - the events are
-- processed as state only, like the ranking pause of an event (#753), and the periods still open and close. A rule is
-- a period kind, optionally the entity its periods are about (a map) and optionally the dates they start in (a day, a
-- week: a window that overlaps them). See period/PeriodManager.py.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_stat_pauses (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    name          VARCHAR(64) NOT NULL,                          -- the operator's words for it ("Mako event night")
    period_kind   VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,      -- a kind of pulsestats_period_types ('map', 'day')
    scope_target  VARCHAR(255) NULL,                             -- only its periods about this entity ('ze_mako_reactor')
    from_date     DATE NULL,                                     -- only its periods that start (a window: overlap) from...
    to_date       DATE NULL,                                     -- ...until this day, included. NULL = no bound
    is_active     TINYINT(1) NOT NULL DEFAULT 1,
    condition_expr TEXT NULL,                                    -- only the events this expression is true for (037)
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    KEY ix_stat_pauses_server (server_id),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================================================================
-- Applied migrations (see DatabaseHandler.apply_schema)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_schema_migrations (
    version    VARCHAR(64) PRIMARY KEY,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- Website panel: users, roles, sessions and the audit log (pulsestats/api/web/).
--
-- A role owns a list of permissions (JSON array of strings, see api/web/permissions.py): "*" is everything,
-- "servers.*" is every permission of the servers group, "players.view" is one. The built-in roles
-- (Administrator, Manager, Moderator, Viewer) are seeded on the first start with is_system = 1; they can be
-- edited but not deleted, and Administrator keeps "*".
--
-- Passwords are stored as PBKDF2-SHA256 ("pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>"), never reversible.
-- A login creates a row in pulsestats_web_sessions and returns the token ONCE (cookie or bearer); only its
-- SHA-256 is stored, the same way a game server's token is.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_web_roles (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(64) COLLATE utf8mb4_bin NOT NULL UNIQUE,
    description VARCHAR(256) NULL,
    permissions JSON NOT NULL,                              -- ["*"] / ["servers.*", "players.view"]
    is_system   TINYINT(1) NOT NULL DEFAULT 0,              -- built-in: editable, not deletable
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_web_users (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    username      VARCHAR(64) COLLATE utf8mb4_bin NOT NULL UNIQUE,
    display_name  VARCHAR(128) NOT NULL DEFAULT '',
    email         VARCHAR(190) NULL,
    password_hash VARCHAR(255) NOT NULL,
    role_id       INT NOT NULL,
    steam_id      VARCHAR(32) COLLATE utf8mb4_bin NULL,     -- optional: links a panel user to their player entities
    is_active     TINYINT(1) NOT NULL DEFAULT 1,
    last_login_at DATETIME NULL,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    INDEX idx_web_users_role (role_id),
    FOREIGN KEY (role_id) REFERENCES pulsestats_web_roles(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_web_sessions (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id    INT NOT NULL,
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    ip         VARCHAR(45) NOT NULL DEFAULT '',
    user_agent VARCHAR(255) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,

    INDEX idx_web_sessions_user (user_id, expires_at),
    FOREIGN KEY (user_id) REFERENCES pulsestats_web_users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Who changed what in the panel. The username is copied in so a deleted user does not erase their history.
CREATE TABLE IF NOT EXISTS pulsestats_web_audit (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id    INT NULL,
    username   VARCHAR(64) NOT NULL DEFAULT '',
    action     VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,    -- 'server.update', 'user.create', 'settings.update'...
    target     VARCHAR(190) NOT NULL DEFAULT '',            -- what it applied to ('server:css1', 'user:bob')
    detail     JSON NULL,
    ip         VARCHAR(45) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    INDEX idx_web_audit_created (created_at),
    INDEX idx_web_audit_user (user_id, created_at),
    FOREIGN KEY (user_id) REFERENCES pulsestats_web_users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ============================================================================
-- *_defaults tables: the templates a NEW server is cloned from (one set per GAME).
--
-- Same concepts as the real per-server tables, with two differences:
--   * `game_id` instead of `server_id`  (a default belongs to a game, e.g. 'css' or 'cssze')
--   * the foreign keys point at the *_defaults tables
-- Entity defaults store data and info values together; clone_defaults.sql maps their type/info keys to
-- the destination server's ids.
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

CREATE TABLE IF NOT EXISTS pulsestats_entities_defaults (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    game_id        INT NOT NULL,
    entity_type_id INT NOT NULL,
    target_name    VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    data           JSON NOT NULL,
    infos          JSON NOT NULL,

    UNIQUE KEY uq_entity_default (entity_type_id, target_name),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pulsestats_info_definitions_defaults (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    game_id        INT NOT NULL,
    entity_type_id INT NOT NULL,
    info_key       VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    display_name   VARCHAR(128) NOT NULL,
    description    VARCHAR(256) NULL DEFAULT NULL,
    value_type     VARCHAR(74) NOT NULL,
    default_value  JSON NOT NULL,
    value_config   JSON NULL,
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
    dont_save            TINYINT(1) NOT NULL DEFAULT 0,
    ignore_min_players   TINYINT(1) NOT NULL DEFAULT 0,
    is_active            TINYINT(1) NOT NULL DEFAULT 1,
    listeners            JSON NULL,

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
-- Defaults for server config, period types and award definitions
-- (cloned to a server like the other *_defaults tables, see tools/clone_defaults.sql)
-- ============================================================================
CREATE TABLE IF NOT EXISTS pulsestats_servers_config_defaults (
    game_id      INT NOT NULL,
    config_key   VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    config_value JSON NOT NULL,
    description  VARCHAR(255) NULL,                  -- what the key is for (a pack's server_config_descriptions)
    formula      JSON NULL,                          -- {display_name, category}: a formula (a pack's `formulas`, 035)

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
    level         INT NULL,
    requires_kind VARCHAR(32) COLLATE utf8mb4_bin NULL,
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
    value_expression VARCHAR(512) NULL,
    value_config     JSON NULL,
    image            VARCHAR(256) NULL DEFAULT NULL,
    sort_order       VARCHAR(4) NOT NULL DEFAULT 'desc',
    min_value        DOUBLE NOT NULL DEFAULT 1,
    top_n            INT NOT NULL DEFAULT 1,
    scope_target     VARCHAR(128) COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    is_active        TINYINT(1) NOT NULL DEFAULT 1,

    UNIQUE KEY uq_award_definition_default (game_id, period_kind, award_key, scope_target),
    FOREIGN KEY (game_id) REFERENCES pulsestats_games(id) ON DELETE RESTRICT,
    FOREIGN KEY (entity_type_id) REFERENCES pulsestats_entity_types_defaults(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
