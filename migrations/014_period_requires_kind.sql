-- A period type that only runs while another kind is running (issue #255).
--
-- `round` is the example. Counting a round is only worth its rows while something is going on that wants to
-- know about rounds: during the three maps of an `event`, "who was alive when the round ended, and on which
-- side" is the whole point, and on an ordinary Tuesday it is a row per round per player for a question nobody
-- asks. `requires_kind = 'event'` says so: the type is there, it opens nothing, and the moment an `event`
-- period is open its periods open with the game's own events as usual.
--
-- It is not `level` and not nesting. A sub-period is a period INSIDE another one, which `round` already is
-- (parent_id); this says whether it exists at all. The two are independent: a stacked type still finds its
-- super period the normal way.
--
-- Closing the required period closes the ones stacked on it, narrowest first, at the same instant - their own
-- close event is not coming while the thing that wanted them is over.
--
-- Nothing is turned on here: the column is NULL for every existing type, which is what every type did until
-- now. A pack or the panel sets it.

SET @add_server_requires_kind = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_types' AND COLUMN_NAME = 'requires_kind') = 0,
    'ALTER TABLE pulsestats_period_types ADD COLUMN requires_kind VARCHAR(32) COLLATE utf8mb4_bin NULL AFTER level',
    'DO 0'
);
PREPARE add_server_requires_kind_stmt FROM @add_server_requires_kind;
EXECUTE add_server_requires_kind_stmt;
DEALLOCATE PREPARE add_server_requires_kind_stmt;

SET @add_default_requires_kind = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'pulsestats_period_types_defaults' AND COLUMN_NAME = 'requires_kind') = 0,
    'ALTER TABLE pulsestats_period_types_defaults ADD COLUMN requires_kind VARCHAR(32) COLLATE utf8mb4_bin NULL AFTER level',
    'DO 0'
);
PREPARE add_default_requires_kind_stmt FROM @add_default_requires_kind;
EXECUTE add_default_requires_kind_stmt;
DEALLOCATE PREPARE add_default_requires_kind_stmt;
