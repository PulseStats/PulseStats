-- An event type that is processed but never stored (issue #253).
--
-- `pulsestats_events` is the biggest table of the database, and the events that fill it are the ones nobody
-- ever reads back: a chat line, a hit, a shot fired. They still have to REACH the daemon - a damage counter
-- is built from player_hurt, a chat entity from chat_message - but their row is only ever deleted again by
-- `CleanupTimeDays`. `dont_save` says so per event type: the rules, the periods and the notifications run as
-- usual, and the raw row (with its participants) is simply not written.
--
-- It is a column rather than a `data` key because the event tables have no JSON column, and the flag is read
-- on every single event: `event/EventManager.process_event`.
--
-- Nothing is turned on here. The flag defaults to 0, which is what every event type did until now; the packs
-- ship it on their own noisy events and `tools/clone_defaults.sql` carries that to a server's own types.

SET @add_event_dont_save = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types' AND COLUMN_NAME = 'dont_save') = 0,
    'ALTER TABLE pulsestats_event_types ADD COLUMN dont_save TINYINT(1) NOT NULL DEFAULT 0 AFTER description',
    'DO 0'
);
PREPARE add_event_dont_save_stmt FROM @add_event_dont_save;
EXECUTE add_event_dont_save_stmt;
DEALLOCATE PREPARE add_event_dont_save_stmt;

SET @add_default_dont_save = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types_defaults' AND COLUMN_NAME = 'dont_save') = 0,
    'ALTER TABLE pulsestats_event_types_defaults ADD COLUMN dont_save TINYINT(1) NOT NULL DEFAULT 0 AFTER description',
    'DO 0'
);
PREPARE add_default_dont_save_stmt FROM @add_default_dont_save;
EXECUTE add_default_dont_save_stmt;
DEALLOCATE PREPARE add_default_dont_save_stmt;
