-- Countdowns (issue #232): "what is this server counting down to", shown on its overview.
--
-- A countdown is not a new kind of thing the daemon runs - nothing fires when one reaches zero. It is a
-- READING of something that already has a deadline, so the three sources are the three things that have one:
--   schedule: the next run of a pulsestats_schedules row (last_run_at + interval_hours).
--   period:   the end of the open period of a kind, for the kinds that end with the clock (interval_days).
--             A map has no predictable end, so a countdown on one counts up from its start instead.
--   manual:   a date somebody typed. `repeat_hours` makes it roll forward instead of sitting at zero, which is
--             what "every Friday at 20:00" is.
-- `entity_type` + `target_name` is the optional thing it is ABOUT - the map they are going to play, the event
-- entity people attend - so a countdown can carry a picture and a link instead of being a bare clock.
--
-- `title` and `description` are the reader's words and `name` is the operator's handle (unique per server, the
-- way a schedule's is), because the same server wants two countdowns both titled "Next reset".
CREATE TABLE IF NOT EXISTS pulsestats_countdowns (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    server_id        INT NOT NULL,
    name             VARCHAR(128) NOT NULL,                        -- the operator's handle for it
    title            VARCHAR(128) NOT NULL,                        -- what a reader sees
    description      VARCHAR(512) NULL,
    source           ENUM('manual', 'schedule', 'period') NOT NULL DEFAULT 'manual',
    schedule_id      INT NULL,                                     -- source = schedule
    period_kind      VARCHAR(32) COLLATE utf8mb4_bin NULL,         -- source = period
    ends_at          DATETIME NULL,                                -- source = manual
    repeat_hours     INT NULL,                                     -- manual: roll forward by this instead of ending
    entity_type      VARCHAR(64) COLLATE utf8mb4_bin NULL,         -- what it is about, when it is about something
    target_name      VARCHAR(128) COLLATE utf8mb4_bin NULL,
    show_on_overview TINYINT(1) NOT NULL DEFAULT 1,                 -- the operator decides whether anyone sees it
    is_active        TINYINT(1) NOT NULL DEFAULT 1,
    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_countdown_name (server_id, name),
    INDEX idx_countdowns_shown (server_id, is_active, show_on_overview),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE,
    FOREIGN KEY (schedule_id) REFERENCES pulsestats_schedules(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
