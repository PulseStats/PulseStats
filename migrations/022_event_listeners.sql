-- Event listeners (#497): what an event type does on its own - a broadcast on round_start, a rule that runs without a
-- stat to hang it on (see pulsestats/event/listeners.py). A JSON list, NULL for none, on a server's event types and
-- on a game's defaults.
--
-- Every step checks information_schema first, so a database created from the current schema.sql (which has them
-- already) is left as it is.

SET @add_event_types_listeners = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types' AND COLUMN_NAME = 'listeners') = 0,
    'ALTER TABLE pulsestats_event_types ADD COLUMN listeners JSON NULL',
    'DO 0'
);
PREPARE add_event_types_listeners_stmt FROM @add_event_types_listeners;
EXECUTE add_event_types_listeners_stmt;
DEALLOCATE PREPARE add_event_types_listeners_stmt;

SET @add_event_types_defaults_listeners = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types_defaults' AND COLUMN_NAME = 'listeners') = 0,
    'ALTER TABLE pulsestats_event_types_defaults ADD COLUMN listeners JSON NULL',
    'DO 0'
);
PREPARE add_event_types_defaults_listeners_stmt FROM @add_event_types_defaults_listeners;
EXECUTE add_event_types_defaults_listeners_stmt;
DEALLOCATE PREPARE add_event_types_defaults_listeners_stmt;
