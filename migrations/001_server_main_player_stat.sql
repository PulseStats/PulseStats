-- The stat a server's players are ranked by when nobody names one: the website's default leaderboard, the daemon's
-- `get leaderboard` without stat_key, the plugins' !top. A stat_key of the player type, e.g. 'skill'.
-- NULL (or a stat that is not a leaderboard stat): the player stat with is_main, then the first leaderboard stat.
-- The daemon reads it at startup, with the rest of the server row.
ALTER TABLE pulsestats_servers
    ADD COLUMN main_player_stat VARCHAR(64) COLLATE utf8mb4_bin NULL DEFAULT NULL AFTER max_players_count;
