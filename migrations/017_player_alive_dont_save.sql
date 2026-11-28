-- player_alive is processed, never stored (issue #265).
--
-- The daemon fires it on every spawn and every death (PlayerManager, from what the plugin pushes), so a
-- deathmatch server writes two rows per life: about 90 a minute on GunGame, half of what it still kept in
-- pulsestats_events after #253. No rule of a shipped pack reads it, and nobody reads those rows back one by one.
-- With dont_save its rules still run on every life - a pack that counts spawns keeps counting - and only the
-- event log row (and its participants) is not written.
--
-- A built-in event cannot be edited from the panel or a pack, so this is the only place the flag can come from
-- for a server that already has the type. A server created from now on gets it from event/builtin.py.

UPDATE pulsestats_event_types SET dont_save = 1 WHERE event_name = 'player_alive' AND dont_save = 0;
