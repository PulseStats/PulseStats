# Games and servers (SQL)

!!! abstract "In short"
    - A **game** groups servers of the same game; each **server** has its own token, definitions and stats.
    - The website adds games and servers for you ([Your first server](../getting-started/first-server.md)). This page covers the SQL way and how a server chooses the stat its players are ranked by.


```sql
INSERT INTO pulsestats_games (name, short_name) VALUES ('Counter-Strike: Source', 'css');

-- the token is a long random string; only its SHA-256 is stored
INSERT INTO pulsestats_servers (game_id, token_hash, name, short_name, ip, port)
VALUES ((SELECT id FROM pulsestats_games WHERE short_name = 'css'), SHA2('the-server-token', 256),
        'My CS:S server', 'css1', '203.0.113.10', 27015);
```

Then restart the daemon (servers are read at startup), add the game server's IP to `PulseStats.WhitelistedIPs` if it
is not on the same machine, and set `sm_pulsestats_token "the-server-token"` in the plugin's config.

The panel does the same thing without SQL and without a restart: `POST /api/games` and `POST /api/servers` generate
the token, show it once and load the new server into the running daemon ([Web API and panel](../reference/web-api.md)).

**A server's name** is a fixed one or the game server's own. The *New server* and *Edit* dialogs ask: *A fixed name, typed
here*, or *The game server's hostname*, which the core plugin tells the daemon when it connects and whenever it changes
(`name_from_hostname` in the API and in `pulsestats_servers`). It works with every game. Until the server has connected once,
the short name stands in; an older core plugin tells no hostname, and the name stays as it is.

`pulsestats_servers.main_player_stat` (optional, e.g. `'skill'`) is the stat the server's **players** are ranked by
when nobody names one: the website's default leaderboard, `get leaderboard` without `stat_key`, the plugins' `!top`.
Like the rest of the row, it is read at startup.

Every other type chooses its own, with `main_stat` in the entity type's `data` — maps by rounds played, weapons by
kills, bosses by wins. Without it a type ranked by "whichever leaderboard stat happens to come first", which is an
arbitrary answer to a question a pack author has an opinion about. The resolution order is:

1. for players, the server's `main_player_stat`;
2. for players, what an admin chose as "Ranked by" on the type's editor (`data.main_stat`). It is refused while the
   server's `main_player_stat` names another stat: that one would still win;
3. for players, `config.MainPlayerStat` — **the game pack's own choice**, which every shipped pack sets to
   `skill`. A pack's `server_config` becomes the game's defaults, so one line in the pack ranks the players of
   every server of that game, without touching a server row; an admin still overrides it per server with one
   of the two above or with a config override, and the daemon applies it with no restart when *Load a pack* stores it;
4. the type's own `data.main_stat` (`PATCH .../entity-types/{code}` takes it as `main_stat`, and the panel offers it
   as "Ranked by" on the type's editor) — which is also how a pack chooses for **every other** type.
   The pack's is kept apart, as `data.pack_main_stat`, and the admin's wins;
5. the type's **main stat** (`is_main`), then the first leaderboard stat.

**The main stat is the one the type is ranked by.** A type has one: making a stat main takes it from the other, a
main stat is always rankable (its leaderboard flag goes on with it), and choosing "Ranked by" on the type's editor
makes that stat the main one — so the "main" a stat page shows and the ranking a visitor sees are the same stat.
Applying the pack again, or a plugin registering its stats, does not undo what was chosen as "Ranked by"; once that
is cleared, the next load of the pack puts its own main stat back. A sub-type that is a filter (the Nemesis maps) is
ranked by one of the **leaderboard** stats of its super type.
Only a number, a duration or a time can be one. The shipped packs: players by `skill`, weapons by `kills`, maps by
`played` (and every count of a map — rounds, kills, headshots, wins... — can be ranked too), hit groups by
`hits_count`, teams by their points.

A configured key that names nothing rankable — hidden, derived, not a number, deleted since — is skipped
with a warning rather than honoured, because a pack is loaded before its stats exist and a stale key must never
leave a type with no ranking at all. The API refuses one outright once the type *does* have stats, where a typo is
a typo rather than a loading order.

Bot handling is split per server: `IncludeBotsPlayers` controls whether bots get player entities, while
`IncludeBotsInvoled` controls whether events involving bots are processed. Existing
`ServerConfig_Default.IncludeBots` values are copied to both new settings when the daemon upgrades settings.
Per-server `IncludeBots` overrides remain supported as a fallback unless the corresponding new setting is set.
Both are read live: turning `IncludeBotsPlayers` on while the server is running gives the bots already connected
their player entity on the next event, so the change needs no map change and no daemon restart.

A new server starts with only the built-in types and events. Give it a schema in one of two ways:
- from the panel: the server's *Load a pack* (`POST /api/servers/<ref>/apply-pack`) loads `games/css_default.json`
  (or `css_zombie.json`, or `css_ze.json` for Zombie Escape) into it, its `server_config` included;
- or import the pack into the game's defaults and clone them into the server: [Game packs and
  defaults](game-packs.md).

The game plugins do not register a pack themselves: a file copied to the game server's
`configs/pulsestats/` is not read by anything.
