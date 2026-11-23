-- Every entity type has its icon (issue #193).
--
-- #189 drew one per type into pulsestats_images/types/ and put it in both packs, but a pack only reaches a
-- server when one is registered over it, and `player`, `server` and `country` are not a pack's types at all:
-- the daemon makes those itself (EntityManager._ensure_builtin_types), and until now it made them with no
-- picture. So "Players" was a blank square in the sidebar, in the types listing and at the top of its own
-- page on every server that already existed.
--
-- A type's own icon is `data.type_image`, a separate setting from `data.image` (the default picture of its
-- ENTITIES): a pattern that draws every flag draws nothing for "Countries", and a figure for "Players" is not
-- anybody's avatar - which is why this sets only the first and leaves the second alone.
--
-- Only types with NO icon are touched, so a picture somebody chose in the panel is kept; a type whose code
-- this does not know keeps its blank square, which is correct - the daemon has no icon to offer for a code it
-- has never seen. A new type gets its icon when it is created (the daemon for those three, the pack for the
-- rest), and because this runs once and is recorded in pulsestats_schema_migrations, clearing an icon in the
-- panel afterwards stays cleared.
--
-- Both tables: a server's own types, and the per-game defaults a new server is cloned from.

UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.type_image', CONCAT('/api/images/types/', code, '.svg'))
WHERE code IN ('player', 'server', 'country', 'map', 'team', 'weapon', 'boss', 'chat')
  AND JSON_EXTRACT(data, '$.type_image') IS NULL;

UPDATE pulsestats_entity_types_defaults
SET data = JSON_SET(data, '$.type_image', CONCAT('/api/images/types/', code, '.svg'))
WHERE code IN ('player', 'server', 'country', 'map', 'team', 'weapon', 'boss', 'chat')
  AND JSON_EXTRACT(data, '$.type_image') IS NULL;

-- The hit groups are the exception: their icon is one of their own pictures (the body overview), not a file in
-- types/, which is what both packs already say.
UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.type_image', '/api/images/hitgroups/svg/overview.svg')
WHERE code = 'hitgroup' AND JSON_EXTRACT(data, '$.type_image') IS NULL;

UPDATE pulsestats_entity_types_defaults
SET data = JSON_SET(data, '$.type_image', '/api/images/hitgroups/svg/overview.svg')
WHERE code = 'hitgroup' AND JSON_EXTRACT(data, '$.type_image') IS NULL;
