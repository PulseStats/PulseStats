-- An event whose stats count however empty the server is (issue #254).
--
-- `MinPlayers` exists because one or two people alone on a server are not playing the game the stats are
-- about: below it the stat rules do not run (the infos still do - a map change is a map change). A boss fight
-- is not that. `boss_start` and `boss_dead` are the fight's own record - it happened, it had that much health,
-- it was killed - and a fight on a quiet server is still a fight, which is what "they should count as usual
-- without looking at minplayers" asks for.
--
-- It is also what lets the game plugins stop sending the rest: the daemon tells them the counting state
-- (`MinPlayers`, who counts as a player, and whether it is counting right now) in the handshake and whenever it
-- changes, and a plugin that skips its point events while nothing counts must NOT skip these. The flag is
-- therefore one fact in one place rather than a list of exceptions in each plugin.
--
-- The period events (`period_start`, `period_end`, `award_given`) have always ignored MinPlayers in code: a
-- weekly award given at midnight on an empty server still counts. This is the same rule, as data.

SET @add_event_ignore_min = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types' AND COLUMN_NAME = 'ignore_min_players') = 0,
    'ALTER TABLE pulsestats_event_types ADD COLUMN ignore_min_players TINYINT(1) NOT NULL DEFAULT 0 AFTER dont_save',
    'DO 0'
);
PREPARE add_event_ignore_min_stmt FROM @add_event_ignore_min;
EXECUTE add_event_ignore_min_stmt;
DEALLOCATE PREPARE add_event_ignore_min_stmt;

SET @add_default_ignore_min = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_event_types_defaults' AND COLUMN_NAME = 'ignore_min_players') = 0,
    'ALTER TABLE pulsestats_event_types_defaults ADD COLUMN ignore_min_players TINYINT(1) NOT NULL DEFAULT 0 AFTER dont_save',
    'DO 0'
);
PREPARE add_default_ignore_min_stmt FROM @add_default_ignore_min;
EXECUTE add_default_ignore_min_stmt;
DEALLOCATE PREPARE add_default_ignore_min_stmt;
