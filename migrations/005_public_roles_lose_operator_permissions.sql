-- The built-in Viewer and Moderator roles lose `settings.view` and `schedules.view`.
--
-- Those two were part of the public read set when the roles were first seeded, so a database created back then
-- has them stored on Viewer — which is the role visitors get (`WebAPI.AnonymousRole`). The daemon settings
-- (whitelisted IPs, TLS paths, the bootstrap username) and the maintenance schedules are operator information,
-- not stats, and a logged-out visitor was being shown the panel's Administration section because of it.
--
-- `WebRepository.seed_roles` only ever inserts (`ON DUPLICATE KEY UPDATE id = id`), on purpose: the built-in
-- roles are editable and a start must not silently undo somebody's edit. So the correction has to happen here,
-- once, and it is deliberately narrow: only the two roles that are read-only by definition, only while they are
-- still system roles, and only those two permissions. Administrator keeps `*`; Manager keeps `settings.view`
-- and `schedules.*`, which it is meant to have. A role that was given them back by hand afterwards keeps them,
-- because this runs once and is recorded in pulsestats_schema_migrations.

UPDATE pulsestats_web_roles
SET permissions = JSON_REMOVE(permissions, JSON_UNQUOTE(JSON_SEARCH(permissions, 'one', 'settings.view')))
WHERE is_system = 1
  AND name IN ('Viewer', 'Moderator')
  AND JSON_SEARCH(permissions, 'one', 'settings.view') IS NOT NULL;

UPDATE pulsestats_web_roles
SET permissions = JSON_REMOVE(permissions, JSON_UNQUOTE(JSON_SEARCH(permissions, 'one', 'schedules.view')))
WHERE is_system = 1
  AND name IN ('Viewer', 'Moderator')
  AND JSON_SEARCH(permissions, 'one', 'schedules.view') IS NOT NULL;
