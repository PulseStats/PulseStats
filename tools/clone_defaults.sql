-- ============================================================================
-- Clone a game's defaults into ONE server's real tables.
-- 1) edit the two SET lines, 2) run the whole file in one go:   mysql pulsestats < clone_defaults.sql
--
-- * Everything is INSERT IGNORE and every real table has a unique key, so running it again only adds what is
--   MISSING and never overwrites a server's own edits. That makes it your "sync missing defaults" button too.
-- * ids are re-mapped by joining on the entity type CODE / event NAME, never copied.
-- * Order matters: types, then infos/stats/entities, then events, then roles.
-- * Wrap it in START TRANSACTION / COMMIT if you run it by hand with a client that autocommits.
-- * The daemon only reads servers at startup: restart it (or add a reload hook) after cloning a NEW server.
-- * The daemon itself creates the 'player' and 'server' types and the built-in player_connect/player_disconnect
--   events when it loads a server, and skips ones that already exist. The defaults contain 'player' and 'server'
--   as ENTITY TYPES (stats need them), and only the built-in events the pack gives listeners to.
-- ============================================================================
SET @game = (SELECT id FROM pulsestats_games   WHERE short_name = 'css');
SET @srv  = (SELECT id FROM pulsestats_servers WHERE short_name = 'css1');

-- 1. entity types
INSERT IGNORE INTO pulsestats_entity_types (server_id, code, display_name, data)
SELECT @srv, code, display_name, data
FROM pulsestats_entity_types_defaults
WHERE game_id = @game;

-- 1b. the favourites a pack decides (data.favourites, EntityType.favourite_specs) on a type the server already has:
--     the daemon creates `player` itself when it loads a server, so step 1 never gives it the pack's `data`. Only a
--     type with no favourites of its own gets them - a server's own choice is kept, like everything else here.
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.favourites',
                    (SELECT JSON_EXTRACT(d.data, '$.favourites') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.favourites') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.favourites') IS NOT NULL);

-- the same for the rankings an entity's page shows ("Most P90 kills" on the P90, entity/links.py): the pack's
-- (pack_links), beside the admin's own choice (data.links) like the three below (EntityType.PACK_DEFAULTS)
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.pack_links',
                    (SELECT JSON_EXTRACT(d.data, '$.pack_links') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.pack_links') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.pack_links') IS NOT NULL);

-- the same for the bars of its ranking tables (pack_ranking_bars), beside the admin's own (data.ranking_bars)
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.pack_ranking_bars',
                    (SELECT JSON_EXTRACT(d.data, '$.pack_ranking_bars') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.pack_ranking_bars') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.pack_ranking_bars') IS NOT NULL);

-- the same for the stats of the landing page
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.dashboard',
                    (SELECT JSON_EXTRACT(d.data, '$.dashboard') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.dashboard') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.dashboard') IS NOT NULL);

-- ...these three beside the admin's own choice (EntityType.PACK_DEFAULTS). A type that has the pack's value as its choice
-- was cloned before the two were kept apart: it is left to the next load of the pack, which moves it.
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.pack_ranking_columns',
                    (SELECT JSON_EXTRACT(d.data, '$.pack_ranking_columns') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.pack_ranking_columns') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.pack_ranking_columns') IS NOT NULL
                AND (JSON_EXTRACT(pulsestats_entity_types.data, '$.ranking_columns') IS NULL
                     OR JSON_EXTRACT(pulsestats_entity_types.data, '$.ranking_columns') <> JSON_EXTRACT(d.data, '$.pack_ranking_columns')));

UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.pack_overview_tiles',
                    (SELECT JSON_EXTRACT(d.data, '$.pack_overview_tiles') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.pack_overview_tiles') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.pack_overview_tiles') IS NOT NULL
                AND (JSON_EXTRACT(pulsestats_entity_types.data, '$.overview_tiles') IS NULL
                     OR JSON_EXTRACT(pulsestats_entity_types.data, '$.overview_tiles') <> JSON_EXTRACT(d.data, '$.pack_overview_tiles')));

UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.pack_main_stat',
                    (SELECT JSON_EXTRACT(d.data, '$.pack_main_stat') FROM pulsestats_entity_types_defaults d
                     WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code))
WHERE server_id = @srv
  AND JSON_EXTRACT(data, '$.pack_main_stat') IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_entity_types_defaults d
              WHERE d.game_id = @game AND d.code = pulsestats_entity_types.code
                AND JSON_EXTRACT(d.data, '$.pack_main_stat') IS NOT NULL
                AND (JSON_EXTRACT(pulsestats_entity_types.data, '$.main_stat') IS NULL
                     OR JSON_EXTRACT(pulsestats_entity_types.data, '$.main_stat') <> JSON_EXTRACT(d.data, '$.pack_main_stat')));

-- 2. infos
INSERT IGNORE INTO pulsestats_info_definitions
    (server_id, entity_type_id, info_key, display_name, description, value_type, default_value, value_config, is_hidden, web_only)
SELECT @srv, t.id, d.info_key, d.display_name, d.description, d.value_type, d.default_value,
       COALESCE(d.value_config, JSON_OBJECT('type', d.value_type, 'initial', d.default_value)), d.is_hidden, d.web_only
FROM pulsestats_info_definitions_defaults d
JOIN pulsestats_entity_types_defaults dt ON dt.id = d.entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE d.game_id = @game;

-- 3. stats
INSERT IGNORE INTO pulsestats_stat_definitions
    (server_id, entity_type_id, stat_key, display_name, description, value_config, is_main, is_leaderboard, is_hidden)
SELECT @srv, t.id, d.stat_key, d.display_name, d.description, d.value_config, d.is_main, d.is_leaderboard, d.is_hidden
FROM pulsestats_stat_definitions_defaults d
JOIN pulsestats_entity_types_defaults dt ON dt.id = d.entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE d.game_id = @game;

-- 4. entities
INSERT IGNORE INTO pulsestats_entities (server_id, type_id, target_name, data)
SELECT @srv, t.id, d.target_name, d.data
FROM pulsestats_entities_defaults d
JOIN pulsestats_entity_types_defaults dt ON dt.id = d.entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE d.game_id = @game;

-- 5. entity info values
INSERT IGNORE INTO pulsestats_info_values (entity_id, info_id, info_value)
SELECT e.id, i.id, JSON_EXTRACT(d.infos, CONCAT('$.', di.info_key))
FROM pulsestats_entities_defaults d
JOIN pulsestats_entity_types_defaults dt ON dt.id = d.entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
JOIN pulsestats_info_definitions_defaults di ON di.entity_type_id = dt.id
JOIN pulsestats_info_definitions i ON i.server_id = @srv AND i.entity_type_id = t.id AND i.info_key = di.info_key
JOIN pulsestats_entities e ON e.server_id = @srv AND e.type_id = t.id AND e.target_name = d.target_name
WHERE d.game_id = @game AND JSON_EXTRACT(d.infos, CONCAT('$.', di.info_key)) IS NOT NULL;

-- 6. event types
INSERT IGNORE INTO pulsestats_event_types
    (server_id, event_name, event_displayname, event_entity_type_id, event_data, event_override_name, description,
     dont_save, ignore_min_players, is_active, listeners)
SELECT @srv, e.event_name, e.event_displayname, t.id, e.event_data, e.event_override_name, e.description,
       e.dont_save, e.ignore_min_players, e.is_active, e.listeners
FROM pulsestats_event_types_defaults e
LEFT JOIN pulsestats_entity_types_defaults dt ON dt.id = e.event_entity_type_id
LEFT JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE e.game_id = @game;

-- An event type cloned before `dont_save` existed (#253) takes the default's flag. Only where the server still
-- says 0, which is the column's default: turning it back off in the panel is a choice and is left alone the way
-- a period type's own level is.
UPDATE pulsestats_event_types
SET dont_save = (SELECT de.dont_save FROM pulsestats_event_types_defaults de
                 WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name)
WHERE server_id = @srv AND dont_save = 0
  AND EXISTS (SELECT 1 FROM pulsestats_event_types_defaults de
              WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name);

-- and the same for `ignore_min_players` (#254): an event cloned before it existed takes the pack's flag, so a
-- boss fight on a quiet server counts without anybody editing an event by hand.
UPDATE pulsestats_event_types
SET ignore_min_players = (SELECT de.ignore_min_players FROM pulsestats_event_types_defaults de
                          WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name)
WHERE server_id = @srv AND ignore_min_players = 0
  AND EXISTS (SELECT 1 FROM pulsestats_event_types_defaults de
              WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name);

-- and the pack's listeners (#497) for an event cloned before it had any: a server's own are left as they are
UPDATE pulsestats_event_types
SET listeners = (SELECT de.listeners FROM pulsestats_event_types_defaults de
                 WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name)
WHERE server_id = @srv AND listeners IS NULL
  AND EXISTS (SELECT 1 FROM pulsestats_event_types_defaults de
              WHERE de.game_id = @game AND de.event_name = pulsestats_event_types.event_name);

-- 7. event roles
INSERT IGNORE INTO pulsestats_event_roles (event_type_id, role_key, role_entity_type_id)
SELECT ev.id, r.role_key, t.id
FROM pulsestats_event_roles_defaults r
JOIN pulsestats_event_types_defaults de ON de.id = r.event_type_id
JOIN pulsestats_event_types ev ON ev.server_id = @srv AND ev.event_name = de.event_name
JOIN pulsestats_entity_types_defaults dt ON dt.id = r.role_entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE de.game_id = @game;

-- 8. period types (what opens/closes a map session, weekly windows ...)
INSERT IGNORE INTO pulsestats_period_types (server_id, kind, display_name, open_event, close_event, scope_role, interval_days, level, requires_kind, is_active)
SELECT @srv, kind, display_name, open_event, close_event, scope_role, interval_days, level, requires_kind, is_active
FROM pulsestats_period_types_defaults
WHERE game_id = @game;

-- a period type cloned before levels existed gets the default's level (a level the server set itself is kept)
UPDATE pulsestats_period_types
SET level = (SELECT d.level FROM pulsestats_period_types_defaults d WHERE d.game_id = @game AND d.kind = pulsestats_period_types.kind)
WHERE server_id = @srv AND level IS NULL;

-- the same for `requires_kind` (#255): a type cloned before it existed takes the pack's stacking, and one the
-- server has stacked on something itself is left alone. Like the level above, "not set" and "deliberately
-- cleared" are the same NULL, so re-running this after unstacking a type in the panel stacks it again.
UPDATE pulsestats_period_types
SET requires_kind = (SELECT d.requires_kind FROM pulsestats_period_types_defaults d
                     WHERE d.game_id = @game AND d.kind = pulsestats_period_types.kind)
WHERE server_id = @srv AND requires_kind IS NULL;

-- 9. award definitions
INSERT IGNORE INTO pulsestats_award_definitions
    (server_id, period_kind, award_key, display_name, description, entity_type_id, value_expression, value_config, image, sort_order, min_value, top_n, scope_target, is_active)
SELECT @srv, d.period_kind, d.award_key, d.display_name, d.description, t.id, d.value_expression, d.value_config, d.image, d.sort_order, d.min_value, d.top_n, d.scope_target, d.is_active
FROM pulsestats_award_definitions_defaults d
JOIN pulsestats_entity_types_defaults dt ON dt.id = d.entity_type_id
JOIN pulsestats_entity_types t ON t.server_id = @srv AND t.code = dt.code
WHERE d.game_id = @game;

-- The server config (css_zescape.* ...) is not cloned: the daemon reads the game's defaults itself, for every server of
-- the game. A row in pulsestats_servers_config is the server's own override, and would hide a later pack's value.
