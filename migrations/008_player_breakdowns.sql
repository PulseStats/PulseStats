-- A player's stats on each map (issue #164): the two breakdown tables, the map type of an existing server turned
-- into one, and what its map periods still remember counted in.
--
-- 1. The tables, exactly as schema.sql creates them (IF NOT EXISTS: a database made from the current schema.sql
--    already has them).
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
    seconds         BIGINT UNSIGNED NOT NULL DEFAULT 0,      -- how long they were connected during those periods
    last_at         DATETIME NULL,                           -- when the last of them ended

    PRIMARY KEY (scope_entity_id, player_id),
    INDEX idx_breakdown_players_player (player_id),
    FOREIGN KEY (scope_entity_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (player_id) REFERENCES pulsestats_entities(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 2. The packs now ship {"breakdown": {"period": "map"}} on their `map` type (EntityType.breakdown_period). A server
--    cloned before that has a `map` type without it, and clone_defaults.sql never rewrites a type that exists, so it is
--    set here, once, the same way 007 gave the country types their flags: only on a `map` type that has no
--    breakdown of its own and whose server really has a `map` period scoped to something. Recorded in
--    pulsestats_schema_migrations, so removing it in the panel afterwards stays removed. The game defaults get the
--    same, for the servers cloned from them later (re-importing the pack writes it anyway).
UPDATE pulsestats_entity_types t
SET t.data = JSON_SET(t.data, '$.breakdown', JSON_OBJECT('period', 'map'))
WHERE t.code = 'map'
  AND JSON_EXTRACT(t.data, '$.breakdown') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_period_types pt
              WHERE pt.server_id = t.server_id AND pt.kind = 'map' AND pt.scope_role IS NOT NULL);

UPDATE pulsestats_entity_types_defaults t
SET t.data = JSON_SET(t.data, '$.breakdown', JSON_OBJECT('period', 'map'))
WHERE t.code = 'map'
  AND JSON_EXTRACT(t.data, '$.breakdown') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_period_types_defaults pt
              WHERE pt.game_id = t.game_id AND pt.kind = 'map' AND pt.scope_role IS NOT NULL);

-- 3. The map periods that ended and still have their details (PeriodCleanupTimeDays has not deleted them yet) are
--    counted in, so a server does not start every player's maps from zero: the same sums and the same session overlap
--    the daemon adds when a period closes (Repository.close_period). Aborted periods are left out, as the daemon
--    leaves them out. Any type with a breakdown counts, not only the one step 2 set.
INSERT INTO pulsestats_breakdown_stats (scope_entity_id, player_id, stat_id, value)
SELECT p.scope_entity_id, ps.entity_id, ps.stat_id, SUM(ps.value)
FROM pulsestats_periods p
JOIN pulsestats_entities scope ON scope.id = p.scope_entity_id
JOIN pulsestats_entity_types st ON st.id = scope.type_id
    AND JSON_UNQUOTE(JSON_EXTRACT(st.data, '$.breakdown.period')) = p.kind
JOIN pulsestats_period_stats ps ON ps.period_id = p.id
JOIN pulsestats_entities e ON e.id = ps.entity_id
JOIN pulsestats_entity_types et ON et.id = e.type_id AND et.code = 'player'
WHERE p.ended_at IS NOT NULL
  AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p.data, '$.aborted')), 'false') <> 'true'
  AND ps.value <> 0
GROUP BY p.scope_entity_id, ps.entity_id, ps.stat_id
ON DUPLICATE KEY UPDATE value = VALUES(value);

INSERT INTO pulsestats_breakdown_players (scope_entity_id, player_id, periods, seconds, last_at)
SELECT x.scope_entity_id, x.player_id, COUNT(*), SUM(x.seconds), MAX(x.ended_at)
FROM (
    SELECT p.scope_entity_id, pp.player_id, p.ended_at,
           COALESCE((SELECT SUM(GREATEST(0, TIMESTAMPDIFF(SECOND, GREATEST(s.connected_at, p.started_at),
                                                          LEAST(COALESCE(s.disconnected_at, p.ended_at), p.ended_at))))
                     FROM pulsestats_player_sessions s
                     WHERE s.server_id = p.server_id AND s.player_id = pp.player_id
                       AND s.connected_at < p.ended_at
                       AND (s.disconnected_at IS NULL OR s.disconnected_at > p.started_at)), 0) AS seconds
    FROM pulsestats_periods p
    JOIN pulsestats_entities scope ON scope.id = p.scope_entity_id
    JOIN pulsestats_entity_types st ON st.id = scope.type_id
        AND JSON_UNQUOTE(JSON_EXTRACT(st.data, '$.breakdown.period')) = p.kind
    JOIN pulsestats_period_players pp ON pp.period_id = p.id
    WHERE p.ended_at IS NOT NULL
      AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p.data, '$.aborted')), 'false') <> 'true'
) x
GROUP BY x.scope_entity_id, x.player_id
ON DUPLICATE KEY UPDATE periods = VALUES(periods), seconds = VALUES(seconds), last_at = VALUES(last_at);
