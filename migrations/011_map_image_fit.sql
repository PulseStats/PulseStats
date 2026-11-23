-- A map's picture fills its box instead of being letterboxed into it (issue #196).
--
-- A map's picture is a screenshot: 16:9, and the panel draws an entity's picture in a square box. Letterboxed
-- (the default, and the only behaviour there was) a 16:9 shot in a 22px square is a thin band with empty space
-- above and below it, which is what "it will be unfair to have it completely fit on the map's avatar" means.
-- The middle of the shot is what somebody recognises a map by, so `data.image_fit` of "cover" is right for it.
--
-- It is a setting and not a rule about wide pictures, because a weapon silhouette is 2.67:1 and wants the
-- opposite: cropped to a square it stops being a recognisable silhouette, and a flag cropped to a square is
-- another country's flag. Only the types whose pictures are photographs get this.
--
-- Both packs now declare it, so a map type registered from here on has it. The ones that already exist get it
-- here, once - and only where nothing has been set, so a choice somebody made in the panel is kept. Being
-- recorded in pulsestats_schema_migrations, switching it back to letterboxed afterwards stays switched back.

UPDATE pulsestats_entity_types
SET data = JSON_SET(data, '$.image_fit', 'cover')
WHERE code = 'map'
  AND JSON_EXTRACT(data, '$.image_fit') IS NULL;

UPDATE pulsestats_entity_types_defaults
SET data = JSON_SET(data, '$.image_fit', 'cover')
WHERE code = 'map'
  AND JSON_EXTRACT(data, '$.image_fit') IS NULL;
