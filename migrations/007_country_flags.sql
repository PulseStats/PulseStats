-- Every country type draws its flag.
--
-- A country is named by its GeoIP ISO code (`FR`) and pulsestats_images/flags/ holds one picture per code
-- (`fr.png`), which the web API now serves under /api/images/ (WebAPI.ImagesPath). A type's default image
-- may name the entity (`{target_name_lower}`), so one pattern on the type is every flag at once.
--
-- A new country type gets it when the daemon creates it (EntityManager._ensure_builtin_types). The ones that
-- already exist get it here, once: only those with no image at all, so a picture somebody chose is kept, and
-- because this is recorded in pulsestats_schema_migrations, clearing it in the panel afterwards stays cleared.

UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.image', '/api/images/flags/h32/{target_name_lower}.png')
WHERE code = 'country'
  AND JSON_EXTRACT(data, '$.image') IS NULL;
