-- The players' `active_playtime` stat, which their playtime badge goes by, catches up with their own sessions: the
-- stat is newer than the sessions (a player from before it started again at 0 on the badges' ladder), a visit a crash
-- cut short and one that ended below MinPlayers were never added to it, while the website shows the sessions' time.
-- It is only ever raised, once, and only where it adds up the visits (the packs' rule). A server with a schedule that
-- resets the players' stats is left alone: there, less than the sessions is what its admin asked for.

INSERT INTO pulsestats_stat_values (entity_id, stat_id, value_int, updated_at)
SELECT played.player_id, d.id, played.active, UTC_TIMESTAMP()
FROM (
    SELECT server_id, player_id, SUM(CAST(JSON_UNQUOTE(JSON_EXTRACT(session_seconds, '$.active')) AS SIGNED)) AS active
    FROM pulsestats_player_sessions
    WHERE disconnected_at IS NOT NULL
      AND JSON_TYPE(JSON_EXTRACT(session_seconds, '$.active')) IN ('INTEGER', 'UNSIGNED INTEGER')
    GROUP BY server_id, player_id
) played
JOIN pulsestats_entities e ON e.id = played.player_id AND e.server_id = played.server_id
JOIN pulsestats_stat_definitions d ON d.entity_type_id = e.type_id AND d.stat_key = 'active_playtime'
    AND JSON_UNQUOTE(JSON_EXTRACT(d.value_config, '$.events.player_disconnect.increment')) = 'event.playtime'
WHERE played.active > 0
  AND NOT EXISTS (SELECT 1 FROM pulsestats_schedules s
                  WHERE s.server_id = played.server_id AND s.entity_type = 'player' AND s.action = 'reset_stats')
ON DUPLICATE KEY UPDATE
    value_int = GREATEST(COALESCE(pulsestats_stat_values.value_int, 0), VALUES(value_int));
