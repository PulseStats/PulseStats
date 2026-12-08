-- #535: the Counter-Strike: Source and Source default packs gave their `round` period level 20, above the map's 10,
-- so every map opened as a sub-period of the round that was running. A round is a part of a map: it is level 5 now.
--
-- Only a round that still has the pack's level (and the pack's shape) is moved: a level a server set itself is kept.
-- A database created after this pack change has nothing at level 20 and is left as it is.

UPDATE pulsestats_period_types_defaults
SET level = 5
WHERE kind = 'round' AND level = 20 AND open_event = 'round_start' AND scope_role = 'map';

UPDATE pulsestats_period_types
SET level = 5
WHERE kind = 'round' AND level = 20 AND open_event = 'round_start' AND scope_role = 'map';
