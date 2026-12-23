-- Stat pauses (the panel's "Stat pauses" page): while a period one matches is open, no stat counts - the events are
-- processed as state only, like the ranking pause of an event (#753), and the periods still open and close. A rule is
-- a period kind, optionally the entity its periods are about (a map) and optionally the dates they start in (a day, a
-- week: a window that overlaps them). See period/PeriodManager.py.
CREATE TABLE IF NOT EXISTS pulsestats_stat_pauses (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    server_id     INT NOT NULL,
    name          VARCHAR(64) NOT NULL,                          -- the operator's words for it ("Mako event night")
    period_kind   VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,      -- a kind of pulsestats_period_types ('map', 'day')
    scope_target  VARCHAR(255) NULL,                             -- only its periods about this entity ('ze_mako_reactor')
    from_date     DATE NULL,                                     -- only its periods that start (a window: overlap) from...
    to_date       DATE NULL,                                     -- ...until this day, included. NULL = no bound
    is_active     TINYINT(1) NOT NULL DEFAULT 1,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

    KEY ix_stat_pauses_server (server_id),
    FOREIGN KEY (server_id) REFERENCES pulsestats_servers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
