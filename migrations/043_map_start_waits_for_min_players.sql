-- A map's "times played" goes up only when MinPlayers is reached while the map is on.
--
-- The packs marked map_start `ignore_min_players`, so a map started on an empty server counted as played. Without the
-- flag, the stats of an event that opens a period (the map) wait below the minimum, and the daemon counts them when it
-- is reached before the period closes (PeriodManager.count_waiting). Turned on again in the panel, the flag counts
-- every map started, as before.

UPDATE pulsestats_event_types SET ignore_min_players = 0 WHERE event_name = 'map_start' AND ignore_min_players = 1;
UPDATE pulsestats_event_types_defaults SET ignore_min_players = 0 WHERE event_name = 'map_start' AND ignore_min_players = 1;
