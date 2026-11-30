# PulseStats

Real-time player statistics for Source engine servers.

A SourceMod plugin on each game server sends what happens (players joining, kills, damage, map changes...) to the
**PulseStats daemon** over TCP. The daemon turns these events into **stats** with rules you write as data, and stores
them in MySQL with rankings, player sessions, periods (map, day, week...) and **awards**. A website reads the same database.

```
 game server                       PulseStats daemon (python -m pulsestats)                 MySQL
 ┌──────────────────┐  TCP/JSON   ┌───────────────────────────────────────────────┐        ┌──────────────┐
 │ pulsestats_core  │ ──────────▶ │ handshake (token) → requests → rule engine     │ ─────▶ │ stats, infos │
 │ + pulsestats_css │ ◀────────── │ entities in memory, flushed every few seconds  │        │ events, ...  │
 └──────────────────┘   replies   └───────────────────────────────────────────────┘        └──────────────┘
```

Nothing about a game is hard-coded in the daemon. Entity types (players, weapons, maps...), stats, infos, events and
periods are all **definitions** that a plugin registers or that you load from a game pack (`games/css_default.json`).

## Contents

- [Run it](#run-it)
- [Configuration](#configuration)
- [Add a game and a server](#add-a-game-and-a-server)
- [Concepts](#concepts)
- [Rules and expressions](#rules-and-expressions)
- [Periods and awards](#periods-and-awards)
- [Player sessions](#player-sessions)
- [Schedules](#schedules)
- [Countdowns](#countdowns)
- [Player signatures](#player-signatures)
- [Game packs and defaults](#game-packs-and-defaults)
- [Web API and panel](#web-api-and-panel)
- [Protocol](#protocol)
- [SourceMod plugins](#sourcemod-plugins)
- [Development](#development)

## Run it

The daemon needs a MySQL 8 (or MariaDB 10.6+) database and a user that can create tables in it:

```sql
CREATE DATABASE pulsestats CHARACTER SET utf8mb4;
CREATE USER 'pulsestats'@'%' IDENTIFIED BY 'change-me';
GRANT ALL PRIVILEGES ON pulsestats.* TO 'pulsestats'@'%';
```

```bash
cp .env.example .env            # set PULSESTATS_DB_PASSWORD (and PULSESTATS_DB_HOST if MySQL is not on this machine)
docker compose up --build       # the daemon only, listening on 27132
```

Or the whole of it on one machine - MySQL, the daemon and the panel (`web/Dockerfile`: the built panel behind Caddy,
`/api/` forwarded to the daemon), on http://localhost:8080 with your HTTPS reverse proxy in front:

```bash
cp .env.example .env            # PULSESTATS_DB_PASSWORD, MYSQL_ROOT_PASSWORD, PULSESTATS_WEB_ADMIN_PASSWORD
docker compose -f docker-compose.stack.yml up -d --build
```

In the container, `127.0.0.1` is the container itself: the default `PULSESTATS_DB_HOST=host.docker.internal` reaches
a MySQL running on the same machine (the compose file maps that name on Linux too). That MySQL must accept connections
from the Docker network (`bind-address` other than `127.0.0.1`, and a user allowed from there).

Without Docker (Python 3.11+): `pip install -r requirements.txt`, export the `PULSESTATS_DB_*` variables below, and run
`python -m pulsestats` from the folder that contains `pulsestats/` and `schema.sql`.

On every start the daemon applies `schema.sql` (only `CREATE TABLE IF NOT EXISTS`), then the numbered files of
`migrations/` that were not applied yet, then reads its settings and the servers. Ctrl+C / SIGTERM disconnect the
players and write everything that is still in memory before exiting; the compose file gives it 30 seconds.

## Configuration

There is no configuration file.

| Where | What |
|---|---|
| **Environment** (what is needed before the database is reachable) | `PULSESTATS_DB_HOST` (127.0.0.1), `_PORT` (3306), `_USER` (pulsestats), `_PASSWORD`, `_NAME` (pulsestats), `_POOL_SIZE` (5); optional `PULSESTATS_SCHEMA`, `PULSESTATS_MIGRATIONS`, `PULSESTATS_LOG_LEVEL` |
| **Table `pulsestats_settings`** | Everything else. Missing settings are inserted with their default on the first start, so a panel can list and edit them. Read at startup: restart the daemon after a change — except the `Steam.*` and `Website.*` ones, which the running daemon adopts at once (`PUT /api/settings` answers with the keys it took in `applied_now`). |
| **`PULSESTATS__Section__key`** | Forces one setting from the environment (wins over the database). The Docker image sets `PULSESTATS__PulseStats__host=0.0.0.0`. Values are JSON when they parse as JSON: `PULSESTATS__PulseStats__WhitelistedIPs='["10.0.0.0/8"]'`. The name is matched case-insensitively, because Windows upper-cases every variable it passes to a process. |
| **Table `pulsestats_servers_config`** | Values per server, e.g. `css_zescape.human_damage_points`. Rules read them as `config.css_zescape.human_damage_points`. Layers: these rows > `ServerConfig_Default.*` > the game's defaults (`pulsestats_servers_config_defaults`: a pack's `server_config`, written by *Load a pack* or `tools/import_pack_to_defaults.py`) > the defaults a plugin registers. |

Settings (`pulsestats_settings`):

| Key | Default | |
|---|---|---|
| `PulseStats.host` / `PulseStats.port` | `127.0.0.1` / `27132` | Where the daemon listens. |
| `PulseStats.WhitelistedIPs` | `[]` | IPs or CIDR ranges allowed to connect. Loopback is always allowed. |
| `PulseStats.FlushIntervalSeconds` | `5` | How often memory is written to the database. |
| `PulseStats.MaxMessagesPerSecond` | `500` | Rate limit per game-server connection. |
| `PulseStats.IdleTimeoutSeconds` | `120` | A server that sends nothing for this long is disconnected (the plugin pings every third of it). |
| `PulseStats.OfflineGraceSeconds` | `120` | A server that stays disconnected this long has the periods its events opened (map, round, event) closed, ended when it went offline ([Periods and awards](#periods-and-awards)). A reconnection sooner keeps them open, and keeps the server's **uptime** (`uptime_seconds` on every server the API answers with): a network blink is not a restart. `0` closes them at the next flush tick, a daemon restart included. |
| `PulseStats.TLS.certfile` / `.keyfile` | empty | TLS for the game-server port (empty = plain TCP). |
| `Logging.level` / `.output` / `.format` / `.datefmt` | `INFO` / console | `output` is `default` (console) or a file path. |
| `CleanupTimeDays` | `28` | Raw events older than this are deleted (0 = keep them), and the main stat's log (`pulsestats_stat_changes`, #363) with them. |
| `PeriodCleanupTimeDays` | `90` | The stats, infos and players of periods that ended longer ago than this are deleted (0 = keep them). The periods, their summary and their awards stay. |
| `ScheduleCheckIntervalSeconds` | `300` | How often `pulsestats_schedules` is checked for schedules due to run ([Schedules](#schedules); each schedule's own `interval_hours` decides whether it actually runs). |
| `ServerConfig_Default.Disable` | `false` | Ignore every event of a server. |
| `ServerConfig_Default.MinPlayers` | `0` | No stats while fewer humans than this are online (events are still logged and info rules still run). The game plugins are told about it and stop sending their point events while it holds — see [What the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers). |
| `ServerConfig_Default.IncludeBotsPlayers` | `false` | Create bot player entities and count stats for bots. |
| `ServerConfig_Default.IncludeBotsInvoled` | `false` | Process events when any participant is a bot. |
| `ServerConfig_Default.PeriodTrackAllStats` | `false` | Keep **every** countable stat in the periods instead of only the main, rankable and award ones — what every server did before a stat could choose. A stat whose `value_config.period_tracked` is `false` is still left out. See [Which stats a period keeps](#which-stats-a-period-keeps). |
| `GeoIP2DatabasePath` | empty | Path to a MaxMind GeoIP2 country `.mmdb` database; empty disables country lookups. |
| `Steam.WebAPIKey` | empty | A [Steam Web API key](https://steamcommunity.com/dev/apikey). With one, a player's own Steam picture becomes their picture on the website; without one they keep their initials and Steam is never contacted. Saving it in the panel takes effect at once — no restart — and the next player to connect is looked up. Only a full administrator may read or change it, and the panel shows everyone else its last four characters. |
| `Steam.Avatars` / `Steam.AvatarSize` / `Steam.AvatarRefreshDays` | `true` / `full` / `14` | Look a player's avatar up when they connect (`full` = 184px, `medium` = 64px, `small` = 32px) and keep it this many days before asking again (0 = only once). A picture set by hand in the panel is marked `manual` and never overwritten; clearing it hands it back to Steam, and `POST .../players/{id}/avatar` fetches one right now. |
| `WebAPI.Enabled` | `true` | Serve the website's API with the daemon ([Web API and panel](#web-api-and-panel)). |
| `WebAPI.host` / `WebAPI.port` | `127.0.0.1` / `5000` | Where the web API listens (keep it on loopback behind a reverse proxy). |
| `WebAPI.CORSOrigins` | `["http://localhost:5173"]` | Origins the panel may call the API from; not needed when both are served from one host name. |
| `WebAPI.SessionTTLHours` / `.SessionCookieName` / `.SessionCookieSecure` | `72` / `pulsestats_session` / `false` | Panel sessions. Set `SessionCookieSecure` once the panel is on HTTPS. |
| `WebAPI.AnonymousRole` | `Viewer` | Role given to visitors who are not signed in (`""` = everything needs a login). |
| `WebAPI.BootstrapAdminUsername` | `admin` | Administrator created when the panel has no user yet (password from `PULSESTATS_WEB_ADMIN_PASSWORD`, else generated and printed once on stderr, never in the log). |
| `WebAPI.MaxLoginAttemptsPerMinute` / `.DefaultPageSize` / `.MaxPageSize` | `10` / `50` / `500` | Login throttle per IP and per username, and the paging limits of the API. |
| `WebAPI.TrustedProxies` | `["127.0.0.1"]` | Reverse proxies whose `X-Forwarded-For` is believed; from anyone else the header is ignored. Add your proxy's address when it is not on the same host (Docker network). |
| `WebAPI.DatabasePoolSize` | `4` | MySQL connections of the panel, in a pool of their own: a busy panel never takes the daemon's connections. |
| `WebAPI.RootPath` | empty | Path prefix the API is served under by a reverse proxy. |
| `WebAPI.ImagesPath` | `pulsestats_images` | A folder of pictures the web API serves under `/api/images/`, relative to the daemon's working directory (the repository root, `/app` in the container, where `docker-compose.yml` mounts `pulsestats_images/`) or absolute. Empty, or a folder that does not exist, serves nothing. |

## Add a game and a server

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
the token, show it once and load the new server into the running daemon ([Web API and panel](#web-api-and-panel)).

`pulsestats_servers.main_player_stat` (optional, e.g. `'skill'`) is the stat the server's **players** are ranked by
when nobody names one: the website's default leaderboard, `get leaderboard` without `stat_key`, the plugins' `!top`.
Like the rest of the row, it is read at startup.

Every other type chooses its own, with `main_stat` in the entity type's `data` — maps by rounds played, weapons by
kills, bosses by wins. Without it a type ranked by "whichever leaderboard stat happens to come first", which is an
arbitrary answer to a question a pack author has an opinion about. The resolution order is:

1. for players, the server's `main_player_stat`;
2. for players, `config.MainPlayerStat` — **the game pack's own choice** (#207), which every shipped pack sets to
   `skill`. A pack's `server_config` becomes the game's defaults, so one line in the pack ranks the players of
   every server of that game, without touching a server row; an admin still overrides it per server with the
   column above or with a config override, and the daemon applies it with no restart when *Load a pack* stores it;
3. the type's own `data.main_stat` (`PATCH .../entity-types/{code}` takes it as `main_stat`, and the panel offers it
   as "Ranked by" on the type's editor) — which is also how a pack chooses for **every other** type;
4. the leaderboard stat with `is_main`, then the first leaderboard stat.

A configured key that names nothing rankable — hidden, derived, not a leaderboard stat, deleted since — is skipped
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
  defaults](#game-packs-and-defaults).

The game plugins do not register a pack themselves (they stopped in #83): a file copied to the game server's
`configs/pulsestats/` is not read by anything.

## Concepts

Everything belongs to **one server**: two servers never share definitions or entities, even when they run the same game.

| | |
|---|---|
| **Entity type** | A kind of thing that has stats: `player` and `server` always exist; packs add `weapon`, `map`... `data.auto_create` (default true) says whether an unknown name seen in an event creates a new entity. `data.keep_in_memory` (default true) says whether its entities stay cached once loaded; set it false for a type that is written once and never revisited (chat messages: `games/css_default.json`'s `chat` type) so the daemon does not keep every one of them resident. `data.is_log` says the type is a **log** - a stream of records, like chat messages - which the website browses newest-first with the content in the columns instead of as a listing of named entities; without it, a type with no stats at all whose infos point at other entities is read as one (a team or a country, which have plain infos and no stat, is not). `data.breakdown` (`{"period": "map"}`) keeps every player's stats **per entity of this type** - what they did on each map - see [A player's stats on each map](#a-players-stats-on-each-map-breakdown). |
| **Entity** | One thing of a type, identified by its `target_name`: a SteamID64 for a player, `ak47` for a weapon, the server's `short_name` for the server. |
| **Stat** | A value that events change: `int`, `float`, `bool`, `string`, `duration` or `time` (see [Durations and points in time](#durations-and-points-in-time)), with an `initial` value, rules per event, optional `min` / `max` (numbers or expressions), and flags `is_main` (the type's default ranking), `is_leaderboard`, `is_hidden`. `value_config.period_tracked` says whether the periods keep what it gains ([Which stats a period keeps](#which-stats-a-period-keeps)). A stat with a `formula` is **derived**: computed when it is read, never stored. |
| **Info** | A descriptive value such as a weapon's slot or a map's display name. It has a type and initial value; `edit` and `push info` set values, and optional `value_config.events` rules can update it on events. An `entity_<type>` info names an entity of that type (`server.current_map` is an `entity_map`): setting it loads that entity, so rules read `server.infos.current_map.stats.<key>`. |
| **Event type** | Something that happens: `player_death`. It has **roles** (`{"attacker": "player", "victim": "player", "weapon": "weapon"}`): each role is an entity of a type. Its **payload fields** are typed (`{"headshot": {"type": "bool", "default": false}}`); an event without declared fields accepts any scalar field. |
| **Built-in events** | `player_connect`, `player_disconnect`, `player_changename`, `player_team_time`, `player_state` and `player_alive` are fired by the daemon itself from player pushes. `player_disconnect` carries `playtime` (active seconds), `session_time`, `afk_time`, `spec_time`, and the `team` they finished on with their `team_time` on it; `player_team_time` fires every time a player **leaves** a team - and when they leave while on one - with that `team` and the `seconds` they were on it, so a pack keeps a stat per side of the game (`humans_time` / `zombies_time` in `games/css_ze.json`). The daemon times the spans itself from the pack's own `current_team` info, so a plugin reload cannot lose the total, and a player who is a human for two maps and a zombie for one has three spans rather than one number. `player_state` is the same accounting for being there: it fires when a player stops being `active`, `afk` or `spec`, with the `state` they are in now, the `previous` one and the `seconds` it lasted (`afk_time` / `spec_time` in every pack - see [Player sessions](#player-sessions)); `player_changename` carries `oldname` and `newname`. `player_alive` fires when a player starts or stops being alive (`alive`, `previous`), though most rules want `<role>.is_alive` and `<role>.session` instead — see [Player sessions](#player-sessions). `player_connect` and `player_disconnect` also carry `rank`, the player's position in the server's `main_player_stat` leaderboard at that moment (`0` when they have no rank), so a join message can greet them with it without asking for a leaderboard. `period_start`, `period_end` and `award_given` come from the periods (see [Period events](#period-events)). A plugin cannot push these events directly. |
| **`ignore_min_players`** | An event type whose stats count **however empty the server is**: `MinPlayers` does not apply to it. A boss fight is the case - it happened, it had that much health, it was won or lost, whoever was on the server - so `games/css_ze.json` sets it on `boss_start` and `boss_dead`. It is also what lets a game plugin hold back everything else: the daemon names these events in the handshake, so a plugin asks instead of keeping its own list of exceptions ([What the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers)). The period events have always ignored `MinPlayers` in code; this is the same rule as data. |
| **`dont_save`** | An event type that is processed but whose **raw row is never written**. `pulsestats_events` is the biggest table of the database and the events that fill it are the ones nobody reads back one by one: a chat line (the `chat` entity already holds the text), a batch of hits, a scoreboard mirror. The rules, the periods, the breakdowns and the notifications all run exactly as before - only the row and its participants are skipped, so nothing a stat counts changes. The `seq` is still acknowledged, so a reconnection does not resend it. Every shipped pack sets it on its own noisy events (`chat_message`, `player_hurt`, `weapon_fire`, `player_score`, `team_score`, `boss_damage`, `boss_hurt`); the panel's event editor has it as **Keep no log entry**, and the log's event filter marks such a type `(not logged)` rather than looking broken when it answers nothing. What an event logged before the flag was set stays logged. |
| **`event_override_name`** | A mod's event that declares `event_override_name: "player_death"` replaces `player_death` on that server: while it is active, a pushed `player_death` does nothing. |

Values are kept in memory and written in one transaction every `FlushIntervalSeconds`. Ints must fit in 64 bits,
floats must be finite and string stats are limited to 255 characters, so that one value cannot block the writes.
Every other entity (weapons, maps, the server...) is loaded at startup and stays in memory. Players stay in memory
while they are online: a minute after they leave, once their values are written, they are removed, and loaded again
from the database when they come back or an event names them.

## Rules and expressions

> Everything in this chapter can also be done in the panel: `/servers/<ref>/types/<code>` → Definitions edits a
> stat's rule as a form (which event, which participant, the operation or an if/elif/else chain, the values it
> works out first, the messages it sends) with a JSON tab showing the same `value_config` and a **Check** button
> that compiles it. The form refuses to rewrite what it cannot express — several blocks for one event, a condition
> nested inside a value — and shows those as JSON instead. Read on for what the JSON means.

A stat says what each event does to it:

```json
{
  "entity_type": "player", "stat_key": "kills", "display_name": "Kills", "is_leaderboard": true,
  "value_config": {
    "type": "int", "initial": 0,
    "events": {
      "player_death": {
        "role": "attacker",
        "increment": [
          { "if": "attacker.target_name != victim.target_name", "then": 1 },
          { "else": 0 }
        ]
      }
    }
  }
}
```

- Operations: `increment`, `decrement`, `absolute` (set). The value is a number, a bool, an expression, an
  `if` / `elif` / `else` list (the first branch whose condition is true gives the value; no branch = no change), or
  a `for` loop over a list ([Looping over a list](#looping-over-a-list-for)).
- Declare rule-local values before operations with `"variables": {"skill_ratio": "victim.stats.skill / attacker.stats.skill"}`.
  Use `variables.skill_ratio` in `if` / `elif` conditions and their `then` expressions. An operation can also capture
  its final evaluated operand for later rules: `"increment": {"variable": "attacker_skill_change", "value": 3}`.
  Names must be unique within that event, and values do not carry across events.
- `role` says which participant the stat belongs to. It can be left out when the event has exactly one role of the
  stat's entity type. A list of blocks lets a stat react once per role (`skill` in `games/css_default.json`: the attacker gains,
  the victim loses). `"role": "this"` applies the rule to every connected player, for events that have no player
  ([Events without a player](#events-without-a-player-role-this)).
- All rules of an event are computed from the values **before** the event, then applied: `attacker.stats.skill` and
  `victim.stats.skill` are fair whatever order the stats are in.
- `"min": 0`, `"max": "config.css_zescape.zombie_infect_points_max_normal"` clamp the result.
- `"formula": "stats.damage_total // config.css_zescape.human_damage_required"` makes a derived stat (it cannot have `events`).

What an expression can read:

| Name | |
|---|---|
| `event` | `event.name` and the payload fields: `event.headshot`, `event.damage` |
| `<role>` | each participant: `attacker.stats.kills`, `victim.infos.slot`, `.target_name`, `.name`, `.id`, `.type`; players also have `.unique_id` and `.is_bot` |
| `this` | the entity the rule applies to: the participant of its `role`, or each connected player in turn for `"role": "this"` |
| `server` | `server.name`, `.short_name`, `.players` (how many are online), `.online_players` (who: each one read like a role, `.target_name`, `.stats.<key>`, `.infos.<key>`), `.max_players`, `.stats.<key>`, `.infos.<key>`; with the CS:S pack, `server.infos.current_map` is the map entity (`.target_name`, `.stats.<key>`) |
| `config` | the server config: `config.css_zescape.human_damage_points` |
| `now` | unix time (seconds) |
| formulas | `stats`, `infos`, `this`, `config` |

Syntax: numbers, strings, `true` / `false` / `null`, `+ - * / // % **` (`%` on numbers only, no string formatting),
`& |`, comparisons (also chained: `1 < x <= 10`), `in`, `not in`, `is`, `is not`, `and` / `or` / `not`, `a if cond else b`,
lists and tuples, `x[0]`, and the functions `min max abs int float str bool len round floor ceil format_num`,
`format_duration duration timestamp` ([durations and points in time](#durations-and-points-in-time)) and the string
helpers `to_upper to_lower startswith endswith contains replace concat`. Names and attributes
starting with `_` are refused, an expression is at most 512 characters, powers and products are size-limited (a product
of strings or lists at 10,000 characters or items, nested lists included), and `round()` takes at most 64 digits.
Syntax errors are reported when the stat is registered; errors on an event (an unknown name, `'a' + 1`) skip that stat
and are logged once.

**A config value can be an expression too** (#294). With `"increment": "config.skill_config_for_boss"` and

```json
"server_config": {
  "skill_config_for_boss": "10 if server.current_map.infos.level > 1 else 5"
}
```

the rule gains 10 on a map above level 1 and 5 on the others: a string read under `config` is worked out again, in the
context of the expression that read it (the rule's `event`, its roles, `server`, `variables`...), whenever it is
valid expression syntax, more than a lone name or literal, and every name it reads is in that context. Everything
else stays the text it is: `"skill"`, `"{green}[PulseStats]{default}"`, `"Top-Killer"`, `"5"`. A config formula may read
another one (`"config.boss_points * 2"`), at most 8 deep and never itself; an error in one names its key. Only values
read by an expression are worked out: the settings the daemon reads itself (`MinPlayers`, `IncludeBots*`...) keep
their kind, and the panel refuses a formula there. Anywhere else a number and a formula may replace each other.

**A division by zero is `0`**, for `/`, `//` and `%` alike. `stats.headshots / stats.kills` is the normal shape of a
ratio and it divides by zero for every player who has not killed anybody yet; a pack would otherwise have to write
`stats.headshots / stats.kills if stats.kills else 0` around every one of them. Only numbers divide: `'a' / 0` is still
the type error it is. A derived stat whose formula fails for a real reason (an unknown name) reads as its `initial`
rather than as nothing, and is logged once instead of on every read.

### Changing another entity from a rule (`entity_manager.*`)

A rule changes the stat it belongs to, and nothing else. That is the right default and it is also a wall: a
chain infection cannot reward the player who started it, a player event cannot move the map's own counter, and
a pack that needs either had to ask for a daemon change.

The server's managers are callable from a rule for exactly that:

```json
{"entity_type": "player", "stat_key": "infections_super", "display_name": "Chain infections",
 "value_config": {"type": "int", "initial": 0, "events": {"player_infect": {
   "role": "super",
   "increment": "1 if entity_manager.set_entity_stat('player', super.target_name, 'skill', 'increment', config.css_zescape.chain_points) else 0"}}}}
```

| | |
|---|---|
| `entity_manager.set_entity_stat(type, name, stat, operation, value)` | `operation` is `increment`, `decrement` or `absolute` — the same three a rule has. The stat's `min` / `max` are applied and the period counters are told, so it is the same kind of change a rule makes to its own stat. `name` is a target name, or an entity as a rule reads it (a role, the item of a loop over `server.online_players`), in every one of these functions. |
| `entity_manager.set_entity_info(type, name, info, operation, value)` | The same for an info. An `entity_<type>` info can only name an entity the daemon is already holding. |
| `entity_manager.get_entity_stat(type, name, stat)` | Read a stat the rule's roles do not name (a derived one is computed). `null` when the entity is not held, so `... or 0` is the usual shape. |
| `entity_manager.get_entity_info(type, name, info)` | The same for an info. |
| `entity_manager.entity_exists(type, name)` | Whether the daemon is holding it. |
| `player_manager.is_online(steamid)` / `player_manager.players_online()` | Who is on the server, and how many. |
| `player_manager.send_notification(recipient, message)` | Send a chat message: to `'broadcast'` or to one player. See [Sending a message from a rule](#sending-a-message-from-a-rule-player_managersend_notification). |

- They return **`false` / `null` for an entity the daemon is not holding**, rather than failing: a player who
  left mid-round must not break the event for everybody else. Every entity but a player is loaded at startup
  and stays; a player is held while they are online. A *mistake* — an unknown type, an unknown stat, an
  operation that is not one of the three — does fail, and the engine logs it once against that stat.
- They can only be called from a **stat or info rule of an event**: its `variables`, its conditions and its
  operands. A `formula` is read on every page, a `min` / `max` on every change and a notification template
  after the fact, and none of those contexts carries them — a pack that calls one there is refused when it is
  read, not silently given side effects. The names are fixed in the daemon
  (`Evaluator.NAMESPACE_FUNCTIONS`), so a typo is reported when the stat is **registered**.
- `entity_manager` and `player_manager` are reserved: a role or a payload field cannot be called one.
- The call happens while the rule's value is worked out, and a rule's value is worked out from the values
  **before** the event (see above). So a stat changed this way is not what the other rules of the same event
  read — use it to reach somebody the event does not name, not to chain two rules together.

### Looping over a list (`for`)

A rule that wants to reach **everybody** on an event that names nobody — reward the players of the team that won
the round — loops over `server.online_players`. A loop is a value, like an `if` list, so it goes wherever a value
goes: an operation, a `then` / `else`, a variable.

```json
{"entity_type": "server", "stat_key": "rewarded_winners", "display_name": "Players rewarded for a round win",
 "value_config": {"type": "int", "initial": 0, "events": {"round_end": {
   "increment": {
     "for": "player in server.online_players",
     "do": [
       {"if": "player.infos.current_team.target_name == event.winner",
        "then": "entity_manager.set_entity_stat('player', player, 'skill', 'increment', 2)"}
     ]}}}}}
```

- `"for": "<name> in <expression>"`: the expression gives a list, and `do` is worked out once per item with
  `<name>` bound to it. `do` is any value: a number, an expression, an `if` / `elif` / `else` list or another loop.
- **The loop gives the sum of what its turns gave.** A turn where no branch of `do` applies gives nothing, and a
  loop where no turn gave anything leaves the stat alone, like an `if` with no branch that applies (add an
  `{"else": 0}` to `do` to have it count 0 instead). So the same loop counts players (`"then": 1`), adds up their
  stats (`"do": "player.stats.kills"`), or counts who a side effect reached: `set_entity_stat` is true when it
  changed something, so `rewarded_winners` above grows by one per player rewarded. A turn must give a number (a
  bool counts 1 or 0): `... or 0` around a value that can be `null`.
- `server.online_players` is who `server.players` counts, oldest connection first: each one is read like a role
  (`player.target_name`, `player.stats.skill`, `player.infos.current_team.target_name`) and can be handed to the
  `entity_manager` functions as it is. Bots are in it only with `IncludeBotsPlayers`. It is **the values from before
  the event**, like everything else a rule reads, even when another rule of the same event has already changed one
  of those players through `entity_manager`. `server.players` stays the number packs compare (`server.players >= 10`).
- Any list can be gone through: `"for": "n in [1, 2, 3]"`. The payload of an event does not carry lists yet, so
  `server.online_players` is the list that matters today.
- The loop variable exists only inside `do`. It cannot be called like a name the rule already has — `this`,
  `event`, `server`, `config`, `now`, `variables`, `stats`, `infos`, `entity_manager`, `player_manager`, `true` /
  `false` / `null`, a function, or a role of the event (`attacker` on `player_death`) — nor like the loop it is
  inside, and these are refused when the stat (or the event) is registered.
- Bounds: a loop goes through at most **128** items and loops nest at most **2** deep, so one event cannot turn
  into millions of evaluations. A longer list fails the rule (logged once) rather than being cut, which would
  reward some players and not the others. An award's `value_config` cannot loop: it reads one entity's counters.
- It is evaluated once per item: like `"role": "this"`, keep it for rare events (`round_end`, `map_start`).

**What the shipped packs do with it (#215): one event, not one per player.** Something that happens to a whole
side is pushed once, and the pack's loop finds the players it is about, rather than the plugin pushing one copy of
the event per player — 30 requests for a round end on a full server.

- `games/css_ze.json`: the round's winners are the players **alive** on the winning side when `round_end` arrives.
  The server's `round_winners` loop gives each of them `human_wins` or `zombie_wins`; `small_team_winners` counts
  them first (a loop in a variable) and, when there are 1, 2 or 3 of them, gives each one `human_solo_wins`,
  `human_duo_wins` or `human_trio_wins` (`zombie_*` for the zombies) on top. Those eight player stats have no rule
  of their own: only the loops write them. A round nobody won (`winner: "none"`) gives nothing.
- `games/css_default.json`: a team reward (`cts_win`, `terrorists_win`, `target_bombed`, `bomb_defused`,
  `all_hostages_rescued`, `escaped_as_vip`, `assassinated_the_vip`) is one event naming the team, and the team's
  `rewarded_players` loop gives every online player on it the skill, dead or alive, as the game rewards a round.
  `pulsestats_css` up to 1.1.2 also pushed one copy per player with `attacker` set: the event still declares that
  role so those copies are accepted, and nothing reacts to them any more, so an old plugin gives no skill twice.
  The other way round needs the pack updated: 1.1.3 with the old pack gives no team reward skill at all.
- A stat changed through `entity_manager` is not one of the event's changes, so these wins and rewards are not in
  the chat line a player is shown for the event (the team's own broadcast is unchanged).
### Sending a message from a rule (`player_manager.send_notification`)

A rule's [`notification`](#stat-event-notifications) is sent when the rule changes its stat, to the roles of the
event. `player_manager.send_notification(recipient, message)` is for what that cannot say: a message to a player the
event does not name, like each winner of a round, or one that does not wait for a stat to move.

```json
{"entity_type": "server", "stat_key": "round_win_messages", "display_name": "Round win messages",
 "value_config": {"type": "int", "initial": 0, "events": {"round_end": {
   "increment": {
     "for": "player in server.online_players",
     "do": [
       {"if": "player.infos.current_team.target_name == event.winner",
        "then": "player_manager.send_notification(player, '{green}[PulseStats]{default} Your team won the round.')"}
     ]}}}}}
```

- `recipient` is `'broadcast'` (everybody on the server) or one player: their SteamID, their userid, or a player
  as a rule reads one (a role such as `attacker`, the item of a loop over `server.online_players`). A team is a
  loop with an `if`, as above.
- `message` is a string and is sent **as the expression wrote it**: `{green}` and the other color tags of a
  notification template work, and `concat()` / `+` build the text (`str()` a number first). It is not a
  template, so there is no `{attacker.stats.kills}` to fill in, and nothing escapes what is put into it either: a
  player's name that holds `{red}` colors the rest of the line. A template does escape it, so prefer a rule's
  `notification` when the message is about the event's own roles.
- It is **true** when the message is on its way and **false**, rather than an error, for a player who is not on
  the server, a bot, a role that is null, an empty message and a message over the limits below. So
  `round_win_messages` above counts the players it reached. A recipient or a message of the wrong kind (a number,
  a map) is a mistake in the pack: the rule fails and is logged once, like any other.
- Nothing is sent while the rule runs. The messages of an event are queued and go to the game server **in one
  frame once all its rules have run**, the same `notify` message the daemon's own events use
  ([Protocol](#protocol)), so a rule never waits for the network and the game plugins show them with the
  `PulseStats_OnNotify` they already have. Like the other functions, a message a rule queued is sent even if the
  rule fails afterwards, and only an event rule can call it: a formula, a `min` / `max` or a notification template
  cannot.
- Limits, so a rule cannot flood the chat or the connection: a message is cut at **1024** characters, the same
  message to the same recipient is sent once per event (a `"role": "this"` rule that broadcasts sends it once,
  not once per player), a server sends at most **64** of them a second, and the messages of one event fit in
  **128 KiB**. What goes over is dropped and logged once.

### What a stat is about (`category`) and the favourites it answers

A pack has many stats on one type that are each really about **one entity of another type**: `infections` is
about the zombies, `humans_time` about the humans, `damage_weapon_ak47` about the ak47, `head_hits` about the
head. Say so with `value_config.category`, and the daemon can answer "which is this player's favourite?"
without a line of it knowing that a team or a weapon exists:

```json
{"entity_type": "player", "stat_key": "damage_weapon_ak47", "display_name": "Damage with the AK-47",
 "value_config": {"type": "int", "initial": 0, "category": "weapon:ak47", "events": {"...": "..."}}}

{"entity_type": "player", "stat_key": "humans_time", "display_name": "Time as a human", "value_config": {
  "type": "duration", "initial": 0,
  "category": {"entity_type": "team", "target_name": "humans", "group": "playtime", "weight": 1},
  "events": {"...": "..."}}}
```

- `"category": "<type>:<entity>"` is the short form of `{"entity_type": "<type>", "target_name": "<entity>"}`.
- `group` is what the stat is comparable **within**, and it defaults to the category's entity type - which is
  the whole answer for the usual case, since every `damage_weapon_*` is one weapon's damage in the same unit.
  Name one when a pack counts the same type two ways at once: `humans_time` / `zombies_time` are seconds and
  `defending` / `infections` are counts, both about `team`, and adding seconds to counts would rank nothing.
  Two groups, two favourites, one question each.
- `weight` scales a stat inside its group, for a group that mixes stats of different worth. It is 1 otherwise.
- Only a numeric stat (`int`, `float`, `duration`, `time`) can be categorised: the favourite is the biggest
  total in the group, and a string has no biggest.

The favourite of each group is then on the entity: in `GET /api/servers/<ref>/entities/<type>/<name>` and on a
player's profile as `favourites` (the group, the entity type, the winner with its name and picture, the total,
the stats it came from and the full ranking), and in the game plugin's `get entity` response as
`favourites.<group>`. A group where **every** total is zero names nobody: a player who has never played has no
favourite team, and the alphabetically first one would be an answer nobody asked for. The panel shows them as a
row of tiles on the entity and profile pages ("Favourite weapon: AK-47"), each linking to that entity's page.

**A category also decides how the stats are shown.** An entity's **Stats** tab is one section per
`category.group` rather than one long table — `category` is on every stat of the entity payload for exactly
that — with the stats a pack tagged nowhere in a last section of their own. A section says how many stats it
holds and, when they are all plain numbers of the same type, what they add up to; a group of more than ten
opens closed, because a `css_default` player has 125 stats and 58 of them are one damage counter per weapon.
Typing in the filter opens every section, so a search can never hide its own matches. A type whose stats carry
no category at all renders a single section — the table it has always had.

A map cannot be a category: there is no stat per map to tag, the maps are whatever the server plays. A type that
keeps a [breakdown](#a-players-stats-on-each-map-breakdown) answers its own favourite instead - won by the map
the player has played the most periods of by default (the longest time played breaks a tie). It is in the same
`favourites` everywhere: the payloads above, and `favourites.map` in `get entity`.

**What decides each favourite** is the pack's, on the type whose favourites they are (`data.favourites` of
`player`). Without it every category group is a favourite and every breakdown one, as above. With it, exactly the
favourites it names are answered, in its order:

```json
{"code": "player", "display_name": "Players", "data": {"auto_create": true, "favourites": {
  "team":     {"group": "playtime", "display_name": "Favourite team", "score": {"humans_time": 1, "zombies_time": 1}},
  "weapon":   {"group": "weapon", "display_name": "Favourite weapon"},
  "hitgroup": {"group": "hitgroup", "display_name": "Favourite hit group"},
  "map":      {"breakdown": "map", "display_name": "Favourite map",
               "score": {"damage_total": 0.001, "infections": 1, "periods": 1}}}}}
```

- The key is the favourite's name: `favourites.team` in `get entity`, the `group` of the API's rows, the page's URL.
- `group` takes a category group of the type's stats; `breakdown` takes a type that keeps a breakdown of them
  (the maps). Exactly one of the two.
- `score` is how it is scored: a weight per stat key. For a group, **only** the stats it names count, each with
  its weight - so a pack can decide a favourite team is about time played rather than kills without retagging a
  stat. Without it, every stat of the group counts with its category `weight`. For a breakdown, it names the
  breakdown's columns: `periods` (times played), `seconds` (time played) or any player stat that adds up. Without
  it, times played.
- `display_name` is the title the profile and the page show.
- The import checks every name: a group no stat is in, a score stat that is not in the group, a breakdown no
  type keeps, a column a breakdown does not have. Any of these would be a favourite that never names anybody.

What the packs ship (#172): on `games/css_ze.json`, the favourite team is the side they spend their time on
(`playtime`), the weapon the one they deal the most defending damage with (the 26 `damage_weapon_*`), the hit
group where they hit zombies most (the eight `*_hits`), and the map the one they defend, infect and come back to
most. Defending damage is weighted `0.001`, a point per 1000 damage like the defense points
(`css_zescape.human_damage_required`), so one infection or one more time played counts as much as 1000 damage.
On `games/css_default.json`: the team by time played, the hit group by hits, and the map by times played.
`tools/clone_defaults.sql` gives a server's types the pack's `favourites` when they have none of their own: the
daemon creates the `player` type itself, so cloning never gave it the pack's `data`.

**Each favourite has a page** (`/servers/<ref>/players/<id>/favourites/<name>`, linked from the profile's tiles):
the podium of the three they lean on most, then the whole ranking with every stat its score was made of and the
formula above it. The API behind it is `GET .../players/{id}/favourites/{name}`.

**Both are editable from the panel** (#199), which is what a pack author or an admin without SQL actually has:

- A type's page has a **Favourites** card beside its definitions: one block per favourite, each a choice of the
  two sources above (a category group of the type's stats, or the breakdown another type keeps), the optional
  score as a list of values and weights, the name it is shown under, and the order they are drawn in. It saves
  the type's `data` through `PATCH .../entity-types/{code}`, so `parse_favourites` checks it and a bad entry
  comes back as the daemon's own message. Declaring none removes the key, which is back to "every group".
- A stat's editor has **What it is about**: the type it is about, which entity of it (free text with
  suggestions - a pack legitimately tags `team:zombies` before that entity exists), the group it is comparable
  within (empty = the type it is about) and its weight. A non-numeric stat says why it cannot have one.

Before this the only way to write either was the JSON tab, replacing a whole `data` object or a whole
`value_config` by hand.

### The online scoreboard's columns (`scoreboard`)

A server's "Online now" list is a scoreboard, and which numbers it shows is the pack's choice: a **player** stat
or info with `value_config.scoreboard` is one of its columns.

```json
{"entity_type": "player", "info_key": "current_score", "display_name": "Current score",
 "value_config": {"type": "int", "initial": 0, "scoreboard": 1, "events": {"...": "..."}}}

{"entity_type": "player", "info_key": "is_mz", "display_name": "Mother Zombie",
 "value_config": {"type": "bool", "initial": false, "scoreboard": true, "events": {"...": "..."}}}
```

- `true` shows it; a number from 1 shows it **at that place** (1 is the first column). Numbered columns come
  first, then the `true` ones; a tie keeps the pack's order (stats before infos, each in declaration order).
  `false`, or no key at all, leaves it out; anything else is refused when the definition is registered.
- It is in the `value_config` like `category`, so a pack, the definitions API (`PUT .../stats/<key>`,
  `PUT .../infos/<key>`) and the panel's editor (an "On the online scoreboard" switch and a column number on a
  player stat or info) all carry it without a column or a migration. An info with no `value_config` gets one by
  writing `{"type": ..., "initial": ..., "scoreboard": true}`.
- **A pack that flags nothing keeps the scoreboard every server had**: the `current_score` and
  `current_deaths` infos when it has them, then the stat the server ranks players by (`Server.main_stat`). Once
  any player stat or info is flagged, the scoreboard is exactly the flagged ones.
- A hidden definition is a column only for a viewer with `hidden.view`, as everywhere else.

`GET .../players/online` lists the columns as `scoreboard` - each with its `key` (`stats.kills`,
`infos.is_mz`, the name a rule uses), `source` (`stat` / `info`), `name`, `display_name`, `description` and
value `type` - and each player's values as their own `scoreboard` object keyed the same way: live from memory,
a derived stat computed like on a profile, an `entity_<type>` info as the named entity's name. The panel formats
every column for its type (a duration reads `3h 12m`) and draws a `bool` column as a **badge beside the name**
for the players it is true for ("Mother Zombie" on one player says more than a column of "no"); in the team
blocks every column is a cell of the same width under one row of labels, the first one leading as a chip.

`games/css_default.json` flags the game's score, deaths and `kills`; `games/css_ze.json` the score, deaths,
`skill` and `is_mz`.

### An info in its type's ranking (`ranking`)

A stat is a column of its type's listing and leaderboard when it is `is_main` / `is_leaderboard`. An info gets
there with `value_config.ranking` (#274): a map's `level` beside its rounds played.

```json
{"entity_type": "map", "info_key": "level", "display_name": "Level",
 "value_config": {"type": "int", "initial": 0, "ranking": 1, "events": {"...": "..."}}}
```

- The values are the ones `scoreboard` takes: `true` shows it, a number from 1 shows it **at that place**
  among the info columns (numbered ones first, then the `true` ones in the pack's order). `false`, or no key at
  all, leaves it out. Anything else is refused when the definition is registered.
- **The leaderboard** (`GET .../entity-types/<code>/leaderboard`, the panel's *Ranking* tab) lists the flagged
  infos as `infos` after its stat columns, and each row carries their values in its own `infos`, an entity info
  with the name to print, as on the listing.
- **The listing** (`GET .../entity-types/<code>/entities`, the *Entities* tab) shows **exactly** the flagged infos
  once any info of the type is flagged. A type that flags nothing keeps the listing it always had: its first six
  infos, the entity ones first. Choosing columns never narrows a search: `?search=` and `?text=` look inside
  the same infos as before.
- Any entity type can use it, players included. It is in the `value_config`, so a pack, the definitions API and
  the panel's info editor (an "In the ranking" switch and a column number) all carry it, with no column and no
  migration. A hidden info is a column only for a viewer with `hidden.view`.

### Durations and points in time

Two of the value types are seconds with a meaning, for stats and infos alike:

| type | is | written as |
|---|---|---|
| `duration` | a **length** of time that `increment` adds to | `3600`, `"1 hour"`, `"90 minutes"`, `"1.5 hours"` |
| `time` | a **point** in time, as a unix timestamp | `1764547200`, `"now"`, `"never"`, `"2 hours ago"`, `"in 2 days"`, `-7200` |

```json
{"entity_type": "player", "stat_key": "humans_time", "display_name": "Time as a human", "value_config": {
  "type": "duration", "initial": 0,
  "events": {"player_team_time": {"role": "player", "increment": [
    {"if": "team.target_name == 'humans'", "then": "event.seconds"}]}}}}

{"entity_type": "map", "stat_key": "last_played", "display_name": "Last played", "value_config": {
  "type": "time", "initial": "never",
  "events": {"map_start": {"absolute": "now"}, "map_end": {"absolute": "now"}}}}
```

- Both are stored as whole seconds in the same numeric column as an `int`, so they rank, clamp with
  `min` / `max` and sort in a leaderboard like any number. The website formats them from the type: a duration
  reads `3d 4h`, a point in time reads `2 hours ago`.
- A `time` of **0 is "never"** - a map nobody has played - rather than a date in 1970. `"initial": "never"`,
  `"initial": null` and `"initial": 0` all say that.
- A **negative** number given to a `time` means *that long ago*: `"absolute": "-config.MapCooldown"`. That is
  how a rule says it, because an expression yields a number and not a sentence; a real timestamp is always
  positive, so nothing is given up. `"absolute": "now"` works too - `now` is a name every rule context carries.
- `increment` / `decrement` always take a **length** of time, on a `time` as much as on a `duration`:
  `"increment": "2 hours"` moves a point in time two hours forward. Naming a moment is `absolute`'s job.
- A duration never runs backwards: a `decrement` larger than the value leaves `0`, not a negative.
- A period records what a `duration` **gained** (so "most time played today" is an award); a `time` is a clock
  nobody gains, so it is not something a period or an award can rank.
- Expressions get three functions for them: `format_duration(seconds)` for a notification
  (`{format_duration(this.stats.humans_time)}` says `3h 12m`), and `duration("90 minutes")` /
  `timestamp("2 hours ago")` to write one out in full.

### Events without a player (`"role": "this"`)

Some events name no player: `round_start`, `round_end`, `map_start`. A rule acts on a participant of its event, so a
player stat's rule on such an event would have nobody to apply to and is skipped. `"role": "this"` applies the rule
to **every player connected to the server**, once each, with `this` bound to that player:

```json
"events": {
  "round_start": {"role": "this", "increment": 1}
}
```

Infos take the same rules. This info marks the Mother Zombie and clears it for everyone when a round starts:

```json
{"entity_type": "player", "info_key": "is_mz", "display_name": "Mother-Zombie", "value_config": {
  "type": "bool", "initial": false, "events": {
    "player_infect": {"role": "victim", "absolute": [{"if": "event.mother == true", "then": true}, {"else": false}]},
    "round_start":   {"role": "this", "absolute": false},
    "player_connect": {"role": "player", "absolute": false}}}}
```

- `"this"` works for **player** stats and infos only, and only on events that have **no player role**. Anything else
  skips the rule and logs a warning once.
- The targets are the players online when the event fires. A player who connects later is not changed; their
  `initial` value applies. Bots are included only with `IncludeBotsPlayers`.
- Like every rule, all targets are computed from the values before the event, then applied. Each player has their
  own `variables`, so the same variable name in the rule is not a duplicate.
- A value that does not change is not a change: no counter, no notification. The one exception is the first
  event that gives an entity that stat: it is applied and reported even when the value equals the initial
  one, because "never stored" and "stored, still at the initial value" are different states — only a stored
  row puts the entity in that stat's leaderboard and ranks.
- Stats follow `MinPlayers`; info rules still run below it (see [Configuration](#configuration)).
- Info rules of an event are applied **before** its stat rules, so a stat rule on the same event that reads
  `this.infos.is_mz` sees the value the info rule just set.
- The rule is evaluated once per player, so use it on rare events (`round_start`, `map_start`), not on events that
  fire constantly such as `player_hurt`.

### Stat event notifications

Notifications belong to the stat rule that causes the change, not to the event definition. Add `notification` beside
the operation in a stat's `value_config.events.<event>` rule. Its keys are recipient player roles, `this` or `broadcast`; its
values can be chat templates or `{ "message": "...", "enabled": "expression" }` objects. `enabled` may also be set on
the notification object to gate all recipients; it defaults to `1` (true). The expression uses the event/role context
and may combine conditions (`and`, `or`, `not`, comparisons, the string functions), so a notification can be sent only
for a headshot, or only for a human: `"enabled": "config.ConnectAnnounce and not player.is_bot"`. A name that does not
exist is **not** caught when the rule is registered (only its syntax is) and raises where the message is rendered,
which drops that notification and logs it once - so a typo there reads as a message that silently never arrives.
`tools/import_pack_to_defaults.py` and CI check a pack's `enabled` expressions for unknown names, config keys, stats
and infos. A message is sent only when that rule changes its stat. The daemon renders the message after
the event's stat rules run and the SourceMod plugin sends it to the configured recipient(s).
`this` sends the message to the player whose stat the rule changed. It works with any rule of a **player** stat
(`"role": "attacker"` with a `this` recipient notifies the attacker), and with `"role": "this"` every player gets
their own message.

Infos also accept stat-style `value_config` with `type`, `initial`, and `events`, for example:
`{"type":"int","initial":0,"events":{"player_death":{"role":"attacker","increment":1}}}`.
Legacy `value_type` / `default_value` definitions remain supported.

```json
"value_config": {
  "type": "int",
  "initial": 1000,
  "events": {
    "player_death": [
      {
        "role": "attacker",
        "increment": {
          "variable": "attacker_skill_change",
          "value": 5
        },
        "notification": {
          "attacker": "{green}[PulseStats]{default} {attacker.current_name} ({attacker.stats.skill}) got {variables.attacker_skill_change} points for killing {victim.current_name}."
        }
      },
      {
        "role": "victim",
        "decrement": 5,
        "notification": {
          "victim": "{green}[PulseStats]{default} Your skill is now {victim.stats.skill}."
        }
      }
    ]
  }
}
```

Placeholders can read `event.<payload_field>`, `<role>.current_name` and `<role>.is_bot` (players),
`<role>.target_name`,
`<role>.stats.<stat_key>`, `<role>.infos.<info_key>`, and variables such as `variables.attacker_skill_change`,
`variables.attacker_skill_delta`, `variables.attacker_skill_old`, and `variables.attacker_skill_new`. They can also
use evaluator expressions and functions, for example `{format_num(attacker.stats.skill)}`. `change` is signed;
`delta` is absolute. Color tokens such as `{default}`, `{green}`, `{blue}`, and `{olive}` are passed through for
MultiColors. Private recipients must be player roles declared by the event, or `this`. Invalid placeholders are left visible and
logged (`tools/import_pack_to_defaults.py` and CI report them for a pack); notification templates are limited to 1024
characters.
For a `this` rule or recipient the same data is available as `this.current_name`, `this.stats.<stat_key>`,
`this.infos.<info_key>` and `variables.this_<stat_key>_change` / `_delta` / `_old` / `_new`.

## Periods and awards

A **period** is a time window of a server. What opens and closes it is data (`pulsestats_period_types`), so the daemon
never needs to know what a map is:

| kind | definition | level | scope |
|---|---|---|---|
| `round` | `open_event = 'round_start'`, `close_event = 'round_end'` | none | none |
| `map` | `open_event = 'map_start'`, `close_event = 'map_end'`, `scope_role = 'map'` | 10 | the map entity of the event |
| `event` | `open_event = 'event_start'`, `close_event = 'event_end'` | 20 | none |
| `round` only during an `event` | the `round` row above plus `requires_kind = 'event'` | none | none |
| `day` | `interval_days = 1` | 30 | none: calendar days, 00:00 UTC |
| `week` | `interval_days = 7` | 40 | none: ISO weeks, Monday 00:00 UTC |

A period does **not** need an entity: a daily or weekly period, or an event period without `scope_role`, has none.

### A period type that only runs during another (`requires_kind`)

`round` is the example. A round period is worth its rows while something is going on that wants to know about
rounds - during the three maps of an `event`, "who was alive when the round ended, and on which side" is the
whole point of the page - and on an ordinary Tuesday it is a row per round per player for a question nobody
asks. So a type can be **stacked** on another kind:

```sql
UPDATE pulsestats_period_types SET requires_kind = 'event' WHERE server_id = 1 AND kind = 'round';
```

- While no `event` period is open, `round_start` opens nothing: the type is there, it costs nothing, and the
  panel's period list says why (*only while an `event` period is open - no `event` period is open*) instead of
  looking like a type that is broken.
- The moment an `event` period is open, the next `round_start` opens a round as it always did, with its super
  period, its counters, its awards and its `period_start`. Nothing re-opens the round that was already being
  played when the event started: a period counts from when it opened or it would say it counted the rest.
- **Closing the `event` closes the rounds stacked on it**, narrowest first and at the same instant, awards
  included. Their `round_end` is not coming, and a round period left open would run until the next
  `round_start` - days later - counting the week in between as one round. The same holds for a close the panel
  asks for (`also_closed` says which went with it) and for the event periods a server going offline closes.
- A **fixed window** can be stacked too: the window that ended still closes (its counters are real) and the
  next one waits for the kind it needs rather than reopening itself at midnight.
- This is **not** the nesting below and not `level`. A sub-period is a period *inside* another one, which a
  round already is; this says whether it exists at all. The two are independent, and a stacked period finds its
  super period the usual way.
- A type cannot require itself, and a loop (A only during B, B only during A - neither could ever open) is
  refused by the API and by the pack validator. A kind that does not exist *yet* is not refused - a pack sets a
  stacked type up before the kind it needs exists, exactly as a period type names an event no plugin has
  registered - and the list says so. Deleting the kind something is stacked on leaves that something saying it,
  rather than quietly unstacking it: what it needed may be added again.
- The panel's period editor has it as **Only while**, and a type that others are stacked on says which ones
  stop with it.

### Super and sub periods

Periods nest by `level` (higher = wider). When a period opens, its **super period** (`pulsestats_periods.parent_id`) is
the open period of the nearest higher level. With the table above, a day is a sub-period of its week, a ZE event of the
day it started in, and a map of the running event, or of the day when no event is running.

- The super is chosen once, when the period opens: a map that started before midnight stays a sub-period of the day it
  started in, and a map that was already running when an event started is not part of that event.
- Wider periods open first (the week before the day), so a period always finds its super.
- Two open types on the same level: the newest one is the super. A type without a level (`NULL`) is never nested.

### What a period keeps

While a period is open, what changes in the game is kept for it: the stats it tracks (below), every info, and who
played:

| table | one row per | columns |
|---|---|---|
| `pulsestats_period_stats` | entity and **tracked** stat it changed | `value` = the sum of the changes (numeric stats, `0` for text and bool), `start_value` / `end_value` = the stat before its first change in the period and after its last one (JSON, any type) |
| `pulsestats_period_infos` | entity and info it changed | `start_value` / `end_value` |
| `pulsestats_period_players` | player who played in it | online when it opened, connected while it was open, or changed by an event |

Event rules and plugin pushes (`push entity_stat`, `push info`) are counted; admin `edit` requests are corrections and
are not. Every entity type is kept (a weapon's kills during the event too). These rows add up: `PeriodCleanupTimeDays`
(90 days by default) deletes them once a period has ended that long ago, the period and its awards stay. All the players of a period and how their
stats changed:

```sql
SELECT pl.current_name, d.stat_key, s.value, s.start_value, s.end_value
FROM pulsestats_period_players pp
JOIN pulsestats_players pl ON pl.entity_id = pp.player_id
LEFT JOIN pulsestats_period_stats s ON s.period_id = pp.period_id AND s.entity_id = pp.player_id
LEFT JOIN pulsestats_stat_definitions d ON d.id = s.stat_id
WHERE pp.period_id = 42;                              -- the sub-periods of 42: WHERE parent_id = 42
```

#### Which stats a period keeps

A row per entity, stat and period adds up fast: a pack with a damage counter per weapon writes one per weapon per
player per map, day and week, for figures nobody reads per period. So a stat says whether the periods keep it, in its
`value_config`:

| `period_tracked` | the periods keep it |
|---|---|
| absent (the default) | when it is `is_main` or `is_leaderboard`: what the leaderboards, the daily ranking, a profile's day by day and the charts read first |
| `true` | always (a stat that is not ranked but is worth following per map or per day: `playtime`, a team's `round_wins`) |
| `false` | never (a ranked stat nobody follows per period) |

```json
{"entity_type": "player", "stat_key": "playtime", "display_name": "Play time",
 "value_config": {"type": "duration", "initial": 0, "period_tracked": true,
                  "events": {"player_disconnect": {"increment": "event.playtime"}}}}
```

- **A stat an award reads is always kept**, whatever it says: an award ranks the period's counters, and one with no
  counter would silently rank nobody. `period_tracked: false` on such a stat is logged once and overruled. The awards
  are checked again whenever stats change, like their own definitions.
- A change to a stat that is not kept still makes the entity a participant of the period (`data.participants`) and a
  player one who played in it: only the counter row is skipped. Infos are always kept (they rarely change).
- A derived stat is never counted (nothing increments a formula): `period_tracked: true` on one is refused.
- Changing the flag (re-importing the pack, the panel's stat editor) applies to the next change: the open periods
  keep what they already counted, and a stat that stops being kept has no rows in the periods after it.
- A database from before this flag has no `period_tracked` anywhere, so only the main, ranked and award stats are
  kept from then on. `tools/clone_defaults.sql` does not overwrite a server's existing stats, so the pack's opt-ins
  reach a running server through the panel's stat editor (**Kept in periods**, live) or by SQL before a restart:

  ```sql
  UPDATE pulsestats_stat_definitions SET value_config = JSON_SET(value_config, '$.period_tracked', TRUE)
  WHERE server_id = 1 AND stat_key = 'playtime';
  ```

**Or keep everything, per server.** `ServerConfig_Default.PeriodTrackAllStats` (overridable per server, like every
`ServerConfig_Default.*`) keeps every stat that can be counted, which is what every server did before this flag
existed. It is there because that is the one answer a deployment cannot write stat by stat: wanting the whole
history per period would otherwise mean `period_tracked: true` on each of fifty stats, and the next stat somebody
adds would quietly not be kept. A stat that says `period_tracked: false` is still left out under it - that one *is*
written stat by stat, and it says what somebody decided about that stat. Turning it on costs what the default
avoids: a row per entity, stat and period.

### A player's stats on each map (`breakdown`)

"Player A has played `ze_boatescape` 10 times, player B 15" is a question about one player **and** one map, and
neither entity can answer it: a player's stats are their whole history, a map's are everybody's. The answer is
already being counted - a `map` period is scoped to the map, and it keeps what every player changed while it was
open - but per *period*, and `PeriodCleanupTimeDays` deletes those rows after 90 days. So a type can ask for the
totals to be kept:

```json
{"code": "map", "display_name": "Maps", "data": {"auto_create": true, "breakdown": {"period": "map"}}}
```

- When a period of that kind closes, each of its players' counters is **added** to their total on the period's
  scope entity (`pulsestats_breakdown_stats`), with one more period played and the seconds their sessions
  overlapped it (`pulsestats_breakdown_players`). It happens in the same transaction as the close, and only on
  the first one: a close written again after a lost commit does not count the map twice.
- Every stat that adds up is kept - kills, infections, damage, the time on each team - and the breakdown adds two
  of its own: `periods` (**times played**: the periods of that map they were in - online when it started, joined
  while it ran, or changed by an event) and `seconds` (**time played**: how long they were connected during
  them), plus when they last played it. A derived stat is not broken down: its formula reads the player's whole
  history. Nothing cleans these totals; deleting the map or the player deletes theirs.
- A period still open is read from its own rows, so the map being played right now is in every answer as of the
  last flush, and the close moves it from one side to the other without a gap or a double count.
- **A derived stat is computed per map**, its formula applied to that map's totals: a player's K/D on `ze_x` is
  the kills they got there over the deaths they took there, never a sum of ratios - the same way the players of a
  country share one (`combined_stats`). A stat the map has no total for reads its `initial`. Because the totals
  are only ever what the periods kept, a formula over a stat the periods do not keep
  ([which stats a period keeps](#which-stats-a-period-keeps)) reads that stat as its initial here. A derived
  column cannot be sorted by: there is nothing stored to order a map's whole player list on, so the API refuses
  `?sort=` on one and its inputs are sorted instead.
- Nothing cleans these totals, so the way to clear them is the `reset_breakdowns`
  [schedule](#schedules): a player's on every map, or every player's on one map.
- Only the named kind counts. `games/css_default.json` scopes its rounds to the map too, and counting both would
  count every kill twice.
- The daemon does not know what a map is here either: any type a period is scoped to can keep one (a boss fight
  period scoped to the boss gives a player's stats against each boss). Admin `edit` corrections are not counted,
  as they are not counted in periods.
- **Only the stats the periods keep are broken down** ([which stats a period keeps](#which-stats-a-period-keeps)): the totals are rolled up from the period
  counters, so a stat with `period_tracked: false`, or an unflagged one that is neither main nor ranked, has
  no per-map total either. A stat worth following per map is opted in with `"period_tracked": true`.

Every shipped pack has it on `map`. A database from before it existed gets it from `migrations/008_player_breakdowns.sql`:
the two tables, `breakdown` set on every server's `map` type that has a scoped `map` period (once, like the
country flags of 007), and the map periods that still have their details (the last `PeriodCleanupTimeDays`) counted
in, so the players do not start from zero.

The answers: a player's profile has a tab per breakdown (one row per map, every column sortable) and their
favourite map ([favourites](#what-a-stat-is-about-category-and-the-favourites-it-answers)); a map's page has a
**Players** tab ranking everybody who played it by any column; the web API serves both
(`.../players/{id}/breakdowns/{type}`, `.../entities/{type}/{name}/players`), and `get entity` with
`"breakdown": "map"` gives a game plugin what a player did on the map being played.

### Awards

When a period closes, each **award definition** (`pulsestats_award_definitions`) is computed on its counters, for
every entity of its type that changed at least one stat the award reads. The `top_n` best (`sort_order` desc or asc, at
least `min_value`) are written to `pulsestats_awards`, and the period gets `ended_at` and a `data` summary
(`participants`: entities with a stat change, `players`).

`value_config` says what is ranked. It takes what a stat rule takes: `value` is a number, an expression over the stat
keys (`kills + headshots`, `infections * 2 + damage_total // 1000`) or an `if` / `elif` / `else` list, and `variables`
are computed first, in order, and read as `variables.<name>`. An entity that no branch applies to (an `if` without an
`else`) is not ranked, whatever `min_value` is:

```json
{"period_kind": "event", "award_key": "clean_killer", "display_name": "Cleanest killer", "entity_type": "player",
 "value_config": {"variables": {"kd": "kills / max(deaths, 1)"},
                  "value": [{"if": "kills >= 10", "then": "variables.kd"}, {"elif": "kills >= 5", "then": "variables.kd / 2"}]}}
```

`value_expression` (a plain expression) still works and means `{"value": value_expression}`; a pack award has one or
the other.

```sql
INSERT INTO pulsestats_period_types (server_id, kind, display_name, interval_days, level) VALUES (1, 'day', 'Day', 1, 30);
INSERT INTO pulsestats_award_definitions (server_id, period_kind, award_key, display_name, entity_type_id, value_expression, top_n)
VALUES (1, 'day', 'player_of_the_day', 'Player of the day',
        (SELECT id FROM pulsestats_entity_types WHERE server_id = 1 AND code = 'player'), 'kills + headshots', 3);
```

- An award ranks **any** entity type, not only players: `entity_type` is a type of the pack, so a day can crown the map it was played on most (`games/*.json`: `map_of_the_day` / `map_of_the_week` over the map's `played`, `map_most_rounds` over its `rounds`) exactly as it crowns a player or a boss. The winner is the entity, and the panel links to it.
- A stat an award reads is kept by the periods whatever `period_tracked` says (`PeriodManager.tracks`), so adding an award over a stat nothing ranked is enough - the counters follow.
- A definition with `scope_target = 'ze_mako_reactor'` applies to that map only and replaces the global award with the same key.
- Award definitions are checked again whenever stats are registered, so an award may use a stat the plugin registers after the daemon started.
- Open periods survive a restart, with their super, counters, values and players. A new `open_event` closes a period
  whose close event was missed. A close that cannot be written is retried; if the daemon stops first, the restart
  closes the older period and resumes the newest.
- **A server that goes offline closes its event periods.** When a game server's connection ends (it shut down,
  crashed, or was silent for `PulseStats.IdleTimeoutSeconds`) and it does not reconnect within
  `PulseStats.OfflineGraceSeconds` (120 s), every open period an event opened (`map`, `round`, `event`: any type
  without `interval_days`) is closed, ended at the moment the server went offline, awards included, narrowest first.
  Their close event will never come, and otherwise the map would stay open until the next `map_start`, counting the
  downtime in its duration. The calendar periods (`day`, `week`) go on: they end with the clock. The period's `data`
  says `"offline": true` and its `period_end` carries `period_offline`.
  - A reconnection within the grace (the network dropped, the plugin was reloaded, the daemon restarted while the
    game server kept its map) keeps them open: the plugin reconnects within `sm_pulsestats_reconnect_delay` (10 s)
    and the map it is running is the same one. The players' sessions still end and start again
    ([Player sessions](#player-sessions)); the periods count the players who come back as before.
  - A daemon that stops does not mark its servers offline for this: the periods are resumed by the next start. If a
    game server never reconnects to the new daemon, its event periods are closed one grace after the daemon started,
    ended at that start (the daemon does not know when the game server went away while it was down).
  - A server that comes back after the grace has lost its map period: the next `map_start` opens a new one.
- Period types and award definitions are read at startup, and the panel can change them while the daemon runs
  (`POST/PUT/DELETE .../period-types` and `.../award-definitions`, below): the write replaces the period
  manager's live copy in the same request, so the next period that opens or closes uses the new definition
  without a restart. A period that is open right now keeps running under the definition it opened with — a
  window is the thing its counters were collected in.
- A database from before levels existed: `migrations/002_period_nesting.sql` adds the columns at the next start (and
  gives the existing awards their `value_config`), then re-import the pack and run `tools/clone_defaults.sql` to give
  the server's period types the pack's levels (a level the server set itself is kept).

### Period events

The daemon fires three built-in events, so stats and notifications can react to periods like to any other event:

| event | roles | when |
|---|---|---|
| `period_start` | `srv` (this server) | a period opens |
| `period_end` | `srv` | a period closes, once its end and awards are written |
| `award_given` | `srv`, `player` (the winner, when the award ranks players) | after `period_end`, once per rank of every award, best rank first |

Each one carries its period in flat fields, with the same names in all three:

- `period_id`, `period_kind` (`map`, `day`...), `period_name` (display name), `period_level` (`0` without a level),
  `period_parent_id` / `period_parent_kind` (the super period, `0` / `""` without one), `period_scope` /
  `period_scope_type` (the scope entity, `ze_mako_reactor` / `map`), `period_started_at` (unix time);
- `period_end` and `award_given`: `period_ended_at`, `period_duration` (seconds);
- `period_end`: `period_participants`, `period_players`, `period_awards` (ranks given), `period_replaced` (closed by
  the next open event because its close event was missed), `period_offline` (closed because the server went offline);
- `award_given`: `award_key`, `award_name`, `award_entity_type`, `award_target` (the winner's target name),
  `award_rank` (`1` = the winner), `award_value`.

A stat that counts the awards a player won and tells the winner:

```json
{"entity_type": "player", "stat_key": "awards_won", "display_name": "Awards won", "value_config": {
  "type": "int", "initial": 0, "events": {"award_given": {
    "role": "player", "increment": [{"if": "event.award_rank == 1", "then": 1}],
    "notification": {"player": "{green}[PulseStats]{default} You are {event.award_name} of {event.period_scope}!"}}}}}
```

```json
"round_start": {
  "role": "this",
  "increment": 1,
  "notification": {"this": "{green}[PulseStats]{default} {this.current_name}, you have played {this.stats.rounds_played} rounds."}
}
```
- No plugin push waits for these events, so their notifications are sent to the game server on their own:
  `{"method": "notify", "success": true, "notify": {"event": "award_given", "notifications": [...]}}`. The core plugin
  gives them to the game plugins (`PulseStats_OnNotify`), which show them. The notifications of `player_connect`,
  `player_disconnect` and `player_changename` are sent the same way. A message is sent only while the server is
  connected (a day that ends while it is not just has its stats).
- They ignore `MinPlayers`: a weekly award given at midnight on an empty server still counts.
- They never open or close a period: a period type bound to one of them would open a period on every period.
- The older periods that a restart closes (see above) fire nothing.

## Player sessions

`pulsestats_player_sessions` has a row per connection of a player (live view: `disconnected_at IS NULL`). The plugin
pushes the player's state (`active`, `afk`, `spec`) and the daemon adds up the seconds of each. A heartbeat keeps
`last_seen` fresh; after a crash, the open sessions are closed at their last heartbeat.

**Being away.** `pulsestats_core` is the one place that decides it: no input for `sm_pulsestats_afk_time`
(default 120) is `afk`, being in no team or in the spectators is `spec`, everything else is `active`. Typing
and any client command (a menu, a vote) count as being there, not only moving and shooting, and a game plugin
adds whatever else its own game proves — both CS:S plugins call `PulseStats_MarkPlaying()` when a player hits
or kills somebody, because a sniper holding `+attack` at one angle changes neither a button nor a view and was
being marked away in the middle of playing. A plugin reads the same answer instead of timing input a second
time: `PulseStats_IsClientAfk()`, `PulseStats_GetClientState()`, `PulseStats_GetClientIdleTime()`, and the
`PulseStats_OnClientStateChanged()` forward. `sm_pulsestats_status` prints every player's state and idle time.

**Alive or dead.** `pulsestats_core` also pushes whether a player is alive right now: it reads `IsPlayerAlive`
one frame after `player_spawn` (during the event it is still false) and on `player_death`. Unlike the state
above there is nothing to add up — being alive is a question a rule asks *while* it runs, not a duration — so
the daemon keeps the flag and fires `player_alive` (`alive`, `previous`) for a pack that wants to count spawns
or deaths of its own. A game plugin gets the same answer from the `PulseStats_OnClientAliveChanged()` forward.
Somebody who just connected is **not** alive until their first spawn says so: they are in no round yet, and a
rule must not reward them for one.

### What a rule reads: `<role>.session`

Every player role of a rule carries the live session, so an expression can ask what somebody is *doing* and
not only what they have ever done:

```json
{"if": "attacker.is_alive and attacker.session.state == 'active'", "then": 1}
```

| on the role | |
|---|---|
| `.is_alive` | alive in the round right now. `false` for somebody who is not on the server |
| `.is_online` | whether they are connected at all |
| `.session` | the whole visit, or `null` when they are not connected |

| on `.session` | |
|---|---|
| `.unique_id`, `.name`, `.userid`, `.is_bot` | who they are on this connection |
| `.is_alive` | the same flag as `<role>.is_alive`, read from the same place |
| `.state`, `.is_active`, `.is_afk`, `.is_spec` | what they are doing (see above) |
| `.team`, `.team_seconds` | which side they are on, and the seconds on each one this visit |
| `.seconds` | `total`, `active`, `afk`, `spec` so far, the state they are in right now included |

A player who is not connected reads `session: null`, `is_alive: false` and `is_online: false`, so a rule can ask
either question of anybody without checking first. The entity's own `stats` and `infos` are never shadowed by
any of it — they are the pack's namespaces.

**Not in it on purpose:** the player's `ip` (a rule's context is what a notification interpolates, and a chat
line must not be able to print somebody's address), the session row id, and the monotonic clocks — they are not
wall-clock times, so `seconds` above is what they are for.

Each span **leaves as a built-in event** when it closes — `player_state` with `state`, `previous` and the
`seconds` the state they just left lasted — the same accounting `player_team_time` does per side of the game.
So a pack keeps its own counters as they happen rather than waiting for the disconnect to learn them: both
packs have `afk_time` and `spec_time` (durations) fed by it.

When the connection to a game server ends - the daemon restarts, the network drops, the plugin is reloaded - every
session of that server is closed, and after the next handshake the plugin announces the players who are still
there with `"resumed": true`. A resumed connect opens a new session row like any other but does not fire the
built-in `player_connect`, so the `connections` stat, the "connected from" message and any rule that runs on
joining only react to people who really joined. A player who joined while the link was down was never announced,
so their push is a normal connect.

## Schedules

`pulsestats_schedules` is periodic entity maintenance an operator sets up as rows (insert/edit them directly,
there is no pack or protocol support for them yet, the same way games and servers are managed today).
`ScheduleManager.run_due()` checks every `ScheduleCheckIntervalSeconds` (default 300) whether a schedule's own
`interval_hours` has elapsed since its `last_run_at`, and runs it if so:

| `action` | What it does |
|---|---|
| `delete_entities` | Deletes entities of `entity_type` not touched (`pulsestats_entities.updated_at`, or `created_at` if it was never touched) for more than `older_than_days` (default 28). A candidate that is currently cached and has unflushed changes is left for a later run. |
| `reset_stats` | Sets `stat_keys` (every resettable, non-derived stat of the type when `NULL`) of `target_name` (every entity of the type when `NULL`) back to their `value_config.initial`. The database is always reset directly; a cached entity (an online player, a resident weapon) also gets its in-memory value set so the daemon does not keep showing the old one until its next unrelated change. |
| `reset_breakdowns` | Deletes the [breakdown](#a-players-stats-on-each-map-breakdown) totals of `target_name` (every entity of the type when `NULL`). The type decides which side it is on: a type that **keeps** a breakdown (the `map`) is the scope, so resetting `ze_x` clears what every player did there; any other type is the player side, so resetting a player clears their totals on every map. `reset_stats` cannot reach these — they are a separate table, filled when a period closes, and nothing cleans them. What the periods still open have counted for the entity goes too, so the next close cannot add it back; the entity stays somebody who **played** in them, so a map still open when the reset runs counts as one played with no stats under it. |

```sql
INSERT INTO pulsestats_schedules (server_id, name, entity_type, action, older_than_days, interval_hours)
VALUES (1, 'drop stale weapons', 'weapon', 'delete_entities', 28, 24);

INSERT INTO pulsestats_schedules (server_id, name, entity_type, action, stat_keys, interval_hours)
VALUES (1, 'weekly skill reset', 'player', 'reset_stats', '["skill"]', 168);
```

**Once, now, without a schedule** (#252): `POST /api/servers/{ref}/schedules/action` with a schedule's fields and no
name or interval - `{"entity_type": "player", "action": "reset_stats", "target_name": "<steamid>", "stat_keys":
["kills"]}` - runs that action right away, with the code and the lock a schedule uses, and answers how many rows it
touched (`affected`). What a schedule would silently skip is an error here: a type, a stat, or an entity this server
does not have is a 404 or a 400, and `delete_entities` still needs `older_than_days` of at least 1. It needs
`schedules.manage` and is audited as `schedule.action`. In the panel it is the Schedules page's **Run an action** tab,
and each schedule's **Run once** button (its action now, whether it is due or not; its own `last_run_at` is not
moved).

## Countdowns

`pulsestats_countdowns` is "what is this server counting down to", shown on its overview page and managed from
the panel's **Countdowns** tab (`countdowns.view` to read, `countdowns.manage` to edit; reading is public, the
way the rest of the stats are).

Nothing fires when a countdown reaches zero and **no deadline is ever stored**: a countdown is a *reading* of
something that already has one, resolved on every request by `pulsestats/api/web/countdowns.py`. A stored
deadline would be a copy of the schedule's `last_run_at` or the open period's `started_at`, and it would be
wrong the moment that schedule ran.

| `source` | Counts down to | Needs |
|---|---|---|
| `schedule` | The next run of a [schedule](#schedules): its `last_run_at` + `interval_hours`. One that never ran reads as **due** — it runs at the next check — and one that was switched off or deleted has nothing to count. | `schedule_id` |
| `period` | The end of the open period of `period_kind`. A kind with `interval_days` ends with the clock, so the same window arithmetic `PeriodManager` rolls it over with gives the moment; a kind that ends on a game event (a map, a round) has no predictable end, so it **counts up** from `started_at` instead of inventing a number. | `period_kind` |
| `manual` | A date somebody typed. `repeat_hours` rolls it forward in whole steps until it is in the future, which is what "every Friday at 20:00" is: a weekly event nobody touched for a month is still at 20:00. Without it, a date that passed reads as **ended** and stays up until an operator takes it down. | `ends_at` |

A `period` countdown also answers with `period_id`, the open period it is reading, so the card links straight
to it: the period page already holds the counters, the players and the awards of that very day, and a clock
with no way in is a fact and nothing else. It is null when nothing of that kind is open, which is the same
moment the state stops being a clock.

`title` and `description` are the reader's words, `name` is the operator's handle (unique per server, like a
schedule's), and `show_on_overview` is the "should anyone see this" switch — separate from `is_active`, so a
countdown can be kept and not shown. `entity_type` + `target_name` is the optional thing it is **about**: the
map you are going to play, the event entity people attend. It is shown with that entity's picture and links to
it, so a countdown is not a bare clock.

Each one answers with a `state`, which is what the panel draws:

| `state` | Means |
|---|---|
| `counting` | There is a future moment: a clock. |
| `due` | The moment passed and the thing still happens (a schedule waiting for the next check). |
| `ended` | A one-off date that passed. |
| `open` | No deadline to show, but it started: count up from `started_at`. |
| `unknown` | Nothing to read — the schedule is gone, or the kind has no open period. |

```sql
-- the next run of schedule 3, on the overview
INSERT INTO pulsestats_countdowns (server_id, name, title, description, source, schedule_id)
VALUES (1, 'next-reset', 'Next skill reset', 'Everyone goes back to 1000.', 'schedule', 3);

-- a weekly event, about the map it is played on
INSERT INTO pulsestats_countdowns (server_id, name, title, source, ends_at, repeat_hours, entity_type, target_name)
VALUES (1, 'friday-night', 'Map vote night', 'manual', '2026-11-27 20:00:00', 168, 'map', 'ze_bathroom_escape_v3');
```

## Player signatures

`GET /api/servers/{ref}/players/{target}/signature.svg` draws one player's stats as a picture, for a forum
signature or a clan page, and a **Share these stats** card on their profile hands over the HTML, BBCode and
Markdown to paste it.

| Parameter | |
|---|---|
| `?theme=dark\|light` | Which palette to draw it in, so it suits wherever it is embedded. |
| `?stats=kills,deaths` | Which stats it shows and **in which order** — up to **sixteen** (#245). The profile's card is a picker for it, and the number on a chosen stat is its place. Empty means the columns a listing of players leads with, this server's ranked stat first. |
| `?activity=1`, `?activity_days=14` | A bar per day under the stats: how long they played each day, scaled to **their own** busiest day, over 7 to 31 days. "Do they still play here" is what a signature on a clan page is really asked, and no column of totals answers it — a player with 400 hours who stopped in March looks exactly like one who is there every night. A session counts on the day it started, and the sitting somebody is in right now is not in it (its seconds are written when they disconnect). |

**The card is as tall as what it carries.** Four stats is one row and the 150 units every signature was drawn
at, so a snippet pasted before #245 keeps drawing the same picture; the fifth stat starts a second row of four
and the card grows by 52 units, the chart adds 50 more. Nothing is rescaled to fit — a figure is the same size
on a card with sixteen stats as on one with two, because the alternative is sixteen figures nobody can read.
Sixteen is where it stops: past that the thing being asked for is a profile page, which exists and is one
click away through the link around the image. The profile's own payload carries `signature.stats` (what the
card draws when nothing is picked) and `signature.max_stats`, so the panel's picker starts from the real
defaults — picking a fifth stat is "those four plus one" rather than a guess that silently replaces them.

An unknown key is **ignored rather than refused**, and a list with nothing usable in it falls back to the
default. That is deliberate for an endpoint whose job is to be an `<img>` in a page somebody else controls: a
pack that renames a stat would otherwise turn every signature pasted before the rename into a broken-image icon
in a forum nobody can go back and edit. A hidden stat is dropped the same way rather than named in an error,
since a 400 would confirm the key exists.

It is an image and nothing more — `<img src=".../signature.svg">` — which is what makes it embeddable at all,
and it is **live**: the next person to load that forum thread gets the stats as they are then, not as they were
the day it was pasted.

**SVG rather than PNG.** The daemon's dependencies deliberately stay small (mysql-connector, fastapi, uvicorn,
dotenv, geoip2) and rasterising would add Pillow to them for one endpoint; an SVG is text, so it costs nothing
to build and nothing to cache; and it stays sharp on a phone, which is where small type in a 480px bitmap
actually becomes unreadable.

That choice is also the constraint `pulsestats/api/web/signature.py` is shaped by. **An SVG loaded through
`<img>` is sealed** — the browser gives it no network and no script — so there is no web font and no stylesheet,
and the player's avatar is **embedded** rather than linked: `<image href="https://avatars.steamstatic.com/…">`
draws nothing in a sealed document, so `pulsestats/api/web/avatar_data.py` turns the stored picture into a
`data:` URI and the bytes become part of the file. A path is read from under `WebAPI.ImagesPath`; an **https**
URL is fetched once and cached for an hour. A player with no picture, or one that could not be read, keeps the
initials on a tinted disc — the same fallback the panel's `Thumb` draws, down to the hue arithmetic.

`data.image` is a free-text field an operator can type anything into, and this is the one place the daemon
reads it as an *address*, so: **https only** (`http://169.254.169.254/…` is a cloud metadata endpoint, and
fetching it would mean base64-ing the answer into a public SVG), the response has to **be** an image (an
`image/*` content type *and* a recognised magic number), a 256 KB cap, and a path that resolves outside the
images folder is refused. Every failure falls back to the initials rather than to an error.

Every value that reaches the markup is escaped: a player types their own name in-game, and a name containing
`</text><script>` has to come out as characters.

It carries only what the public profile carries — the name, the main stats, the rank and the playtime. Never an
IP, never a hidden stat, and a player with `hide_profile` is a 404 here exactly as they are on their profile:
the one place a privacy flag must not leak is the one that renders on a page you do not control. `hide_rank`
draws no position rather than "unranked". `Cache-Control` is a minute, because a signature in a busy thread is
fetched by every reader who scrolls past it.

## Game packs and defaults

A pack (`games/css_default.json`) is a whole schema in one file: `entity_types`, `infos`, `stats`, `entities`, `events`,
`period_types`, `awards` and `server_config` for the defaults. Each entry under `entities` names an entity type and
target name, with optional `display_name` and an `infos` object whose keys must be defined for that type.

Three are shipped, one per game plugin:

| Pack | For | With |
|---|---|---|
| `games/css_default.json` | Counter-Strike: Source | `pulsestats_css` |
| `games/css_zombie.json` | a zombie mod (zombiereloaded): infections, the damage humans deal to zombies, zombie kills, rounds | `pulsestats_zombie` |
| `games/css_ze.json` | Zombie Escape: the zombie pack **plus** the boss fights and the round's podiums | `pulsestats_zombie`, and the forked `BossHP` / `TopDefenders` / `TopInfectors` |

The last two were one file - a Zombie Riot server declared boss events nothing would ever push, and read the name
of a mode it does not have on its plugin (#225). The zombie pack is its own file now, and `games/css_ze.json` is
that file plus the escape half, which `tests/test_plugin_contract.py` checks, so the half they share cannot drift.

```bash
python tools/import_pack_to_defaults.py --pack games/css_default.json --game css --dry-run   # validate only
python tools/import_pack_to_defaults.py --pack games/css_default.json --game css             # write the *_defaults of game 'css'
mysql pulsestats < tools/clone_defaults.sql                                          # copy them into one server
```

- The import validates everything with the daemon's own classes first (field rules, types, every expression, roles, and
  that expressions only use names that exist), then writes it in one transaction. A key written twice in the JSON is an error.
- `tools/clone_defaults.sql`: edit its two `SET` lines (game and server). It only adds what the server does not have,
  so running it again is the "sync missing defaults" button. Restart the daemon after cloning a new server.
- `--prune` deletes default stats / infos / entities / events that are no longer in the file.
- **Or from the panel:** a server's page has *Load a pack*, which applies any file in `games/` to that server
  directly (`POST /api/servers/<ref>/apply-pack`). It registers rather than replaces, the same way a game plugin's
  own bundle does on every connect, so it is also the "give this server the rest of the pack" button for a server
  that has been counting for months. The pack's `server_config` (the values its rules read, `config.SkillMode`...)
  becomes the defaults of the server's **game** (`pulsestats_servers_config_defaults`), which every server of that
  game reads at once and at every start; a server's own overrides still win. They are not written as this server's
  overrides, which would freeze them.
- One `server_config` key is read by the daemon rather than by a rule: **`MainPlayerStat`**, the stat the game's
  servers rank players by when nobody names one (#207). **Every shipped pack sets `"skill"`**: a count of kills
  measures how long somebody has played and skill measures how well, so the leaderboard a visitor lands on, the
  rank a connect announces and `!top` all open on skill. Change that one line and every server of the game
  follows on its next start or the next *Load a pack*, with no server row touched. It is only a preference — a
  key that names nothing rankable is skipped with a warning, the way a type's `main_stat` is, and `is_main`
  (`kills` on the default pack) is still what answers then.

### A pack built on another one (`extends`)

A pack can inherit another pack of the same folder and only say what it does differently (#291) -
`games/css_ze.json` and `games/css_zombie.json` are both built on `games/css_default.json`:

```json
{
    "extends": "css_default.json",
    "remove": {
        "events": ["bomb_planted"],
        "stats": [{"entity_type": "player", "stat_key": "kills"}],
        "server_config": ["SkillMode"]
    },
    "stats": [
        {"entity_type": "player", "stat_key": "skill", "display_name": "Points"},
        {"entity_type": "player", "stat_key": "infections", "display_name": "Infections", "value_config": {}}
    ]
}
```

- Each list (`entity_types`, `infos`, `events`, `stats`, `period_types`, `awards`, `entities`) is matched on its key:
  `code`, `entity_type`+`info_key`, `event_name`, `entity_type`+`stat_key`, `kind`, `period_kind`+`award_key`,
  `entity_type`+`target_name`.
- An item the parent has is **changed**: its fields are merged into the parent's, objects recursively, a list
  replacing the whole list, `null` removing a field. `"_replace": true` replaces the parent's item instead.
- An item the parent does not have is **added**.
- `remove` **deletes** parent items (a string for the one-field keys, an object for the others) and
  `server_config` keys. `server_config` itself is merged key by key.
- Order: the parent's items the child does not list come first, then the child's, in the child's order; an item
  listed by its key alone changes nothing but its place.
- `_comment` and `tests` are never inherited. A parent can extend another one; a circle is an error.

Everything that reads a pack (the panel's "Load a pack", `tools/import_pack_to_defaults.py`, the tests) gets the
resolved pack, so a child is validated as the whole pack it stands for.

### Packs from the panel

The **Game packs** page (`/packs`, `definitions.manage` to read and to change: a viewer has no business with the files) is everything that
can be done to a file of `games/` (#293):

- **Edit**: the file as it is written, in a JSON editor; a pack that `extends` another can also be shown whole,
  read-only. **Download** hands the file to the browser.
- **New pack**: blank (every section there, empty), built on another pack (a file holding only `extends`), or a
  `.json` file from your computer.
- **Copy**: as a pack built on it (it follows every later change of the original and holds only what you change)
  or as a plain copy of the file.
- **Delete**: refused while another pack extends it. A server it was loaded into keeps what it got.
- A server's page has **Make a pack**: everything the server has (entity types, infos, stats, events without the
  built-in ones, period types, awards, the config its rules read — the game's defaults with this server's overrides
  on top, never the `ServerConfig_Default.*` settings) as one pack, downloaded or saved to `games/`, where *Load
  a pack* gives it to another server. It carries the entities of the types you tick, with their names, pictures
  and infos but never their stats; the types that do not auto-create (whose entities only exist because somebody
  declared them, like the hit groups) are ticked to begin with. At most 1,000 entities per type.

A file is only written when it is a pack: a JSON object whose `extends` resolves (no missing parent, no circle).
Past that it is saved as it is, and the answer lists what `tools/import_pack_to_defaults.py --dry-run` would refuse
in it (`problems`) and the packs built on it that the change broke (`broken_children`): a pack being written is
unfinished most of the time it exists. A file is written whole or not at all, never half. Names are plain file
names (`my_pack.json`, letters, digits, `_ - .`); a create or a copy never replaces an existing pack. Every
change is in the audit log (`pack.*`, `server.generate_pack`).

**In Docker**, `games/` is part of the image: mount a named volume on `/app/games` (`- pulsestats-games:/app/games`)
to keep the packs made from the panel when the container is recreated. A new, empty named volume starts with the
packs of the image; it then keeps its own, so a newer image's shipped packs have to be copied in.

### A pack's own tests (`tests`)

A pack carries what its rules must do with a game (#146), next to the rules themselves. `tests/test_pack_scenarios.py`
runs every scenario of **every** file in `games/`, each on a fresh daemon running that pack and nothing else, so a
new pack brings its tests with it rather than somebody writing a test class that names it. The defaults import and
*Load a pack* ignore the section; `--dry-run` checks it.

```json
"tests": {
    "plugins": ["pulsestats_css.sp"],
    "shared_plugins": [],
    "config": {},
    "scenarios": [{
        "name": "a headshot with an AK-47",
        "players": {"A": "Alice", "B": "Bob"},
        "config": {"MinPlayers": 0},
        "steps": [
            {"event": "player_death", "data": {"attacker": "$A", "victim": "$B", "weapon": "ak47", "headshot": true}},
            {"push": {"type": "info", "entity_type": "player", "target_name": "$A", "info_key": "current_score", "value": 1}}
        ],
        "expect": [
            {"entity_type": "player", "target_name": "$A", "stat": "kills", "equals": 1},
            {"entity_type": "player", "target_name": "$B", "stat": "skill", "less_than": 1000},
            {"entity_type": "weapon", "target_name": "ak47", "stat": "kills", "equals": 1}
        ]
    }]
}
```

- `players` connect first, in order; `$A`, `$B`... anywhere in a step or an expectation stand for their SteamIDs.
- A step is an `event` (with its `data`, pushed like a plugin pushes it) or a raw `push` of the protocol. Every
  event must be accepted: a step the daemon refuses fails the scenario.
- An expectation names one `stat` (a derived one is computed) or one `info` of an entity, and exactly one of
  `equals`, `at_least`, `at_most`, `greater_than`, `less_than`.
- `config` (the section's, then the scenario's) goes over the pack's `server_config`.
- `plugins` are the SourceMod plugins this pack is **the** schema of, and `shared_plugins` the ones it serves as well
  (`pulsestats_zombie` is the zombie half of a ZE server). `tests/test_plugin_contract.py` reads them to know which
  packs each plugin's pushes are checked against, the plugin's own pack first.
- The shipped packs each test a round of their game: the kill, the headshot, the weapon and the round in
  `css_default` (and that nothing counts below MinPlayers while the teams and the map still follow), the infection,
  the damage and the zombie kill in `css_zombie` and `css_ze`, and the boss fight and the top defender in `css_ze`.

## Web API and panel

The daemon serves the website's API itself (`pulsestats/api/web/`, FastAPI), as one more background task in its own
event loop. That is on purpose: a route can read the **live** managers — `game_manager`, `server_manager`,
`server.entity_manager`, `server.player_manager`, `server.period_manager` — instead of reading a database that is
always one flush behind. Only history is queried: players, leaderboards, sessions, closed periods, awards, events.

The panel that consumes it lives in [`web/`](web/README.md) (React + TypeScript + Vite) and has its own README.

```bash
# the API comes up with the daemon, on WebAPI.host:WebAPI.port
python -m pulsestats
# -> Web API listening on http://127.0.0.1:5000 (docs at /docs)
```

`http://127.0.0.1:5000/docs` documents every route, parameter and response. Turn the API off with
`WebAPI.Enabled = false`; the `WebAPI.*` settings (host, port, CORS origins, session lifetime, page sizes, the
anonymous role) are rows in `pulsestats_settings` like everything else.

### Users, roles and permissions

Four tables: `pulsestats_web_roles`, `pulsestats_web_users`, `pulsestats_web_sessions`, `pulsestats_web_audit`.

A role owns a list of permissions; a route asks for exactly one (`servers.manage`, `players.view`...). `"*"` is
everything and `"servers.*"` is a whole group, so a role can say "everything about servers, including what we add
later". `GET /api/roles/permissions` returns the catalog with a description per permission, which is what the panel's
role editor renders.

The built-in roles are created on the first start (editable, not deletable):

| Role | What it is for |
|---|---|
| **Administrator** | everything, including panel users and settings (it always keeps `*`) |
| **Manager** | runs the servers: schema, entities, players, schedules, countdowns, server configuration, hidden servers |
| **Moderator** | watches the servers and moderates players (privacy flags), sees player IPs and the event log |
| **Viewer** | read-only, and the role visitors get when they are not signed in (`WebAPI.AnonymousRole`) |

`WebAPI.AnonymousRole` is what makes the public stats pages work: a request without a session is not an error, it
is simply a viewer with that role's permissions. Set it to `""` and the whole site needs a login. Hidden games,
hidden servers and hidden stats are only ever serialized for someone holding `hidden.view`, and player IPs (plus the
profiles of players who set `hide_profile`) need `players.view_sensitive`.

**What a visitor is not shown about the daemon** (#224). The site is stats; how the daemon goes about producing
them is the team's business, and a reader has no use for it. So the operator half of it is behind a permission
rather than on the public pages:

| What | Who sees it |
|---|---|
| `GET /api/overview`'s `entities_cached` and its `daemon` block (the flush interval, the port the game servers connect to) | `settings.view` |
| The event types a server knows — the "Events" page's schema half, and the card of them on a server's overview | `definitions.manage` (the raw log beside it needs `events.view`, so the page as a whole is staff-only) |
| Which events move a stat, a definition's `hidden` / `derived` / `scoreboard` flags, "in memory", "not cached", "no auto-create", a type's JSON | `definitions.manage` |
| A player's SteamID in its other three spellings (`STEAM_1:Y:Z`, `[U:1:N]`, the account id), which exist to be pasted into a config | `players.manage` |

The numbers themselves are untouched: a stat means the same thing to a visitor and to an administrator, and the
panel's own pages simply have one tile, one column or one card fewer.

On the very first start, when there is no user yet, an administrator is created: username
`WebAPI.BootstrapAdminUsername` (default `admin`), password from `PULSESTATS_WEB_ADMIN_PASSWORD` or generated and
printed **once** on the daemon's stderr (not through the logger: log files and log shippers keep what they receive).
Change it after the first sign-in. Passwords are stored as PBKDF2-SHA256; a login returns an opaque session token (cookie
for the browser, `Authorization: Bearer <token>` for a script) of which only the SHA-256 is stored, the same way a
game server's token is. Every write is recorded in `pulsestats_web_audit` with who did it and from where.

A few rules keep the permissions honest:

* A role or a user can only be given what the person doing it holds: `users.manage` or `roles.manage` alone cannot
  create an administrator, and a user can only be edited by someone whose role covers theirs.
* The `WebAPI.*`, `PulseStats.*` and `Logging.*` settings (who gets in, where the daemon listens and logs, which game
  servers may connect) can only be written by a role with `*`.
* A browser write (session cookie) must carry an `X-Requested-With` header, which the panel always sends and another
  site cannot add: that is the CSRF protection on top of the `SameSite=Lax` cookie. A script using
  `Authorization: Bearer` does not need it.
* Failed sign-ins are throttled per client IP and per username. The client IP is the TCP peer, or the
  `X-Forwarded-For` of a proxy listed in `WebAPI.TrustedProxies`; behind nginx use
  `proxy_set_header X-Forwarded-For $remote_addr;` so the client cannot prepend an address of its choice.

### What the API serves

| | |
|---|---|
| `GET /api/overview`, `/api/games`, `/api/games/{ref}` | the dashboard and the games, each with its servers. A game with exactly one visible server reports it as `single_server`, and the panel links straight to the server instead of a list of one |
| `GET /api/servers`, `/api/servers/{ref}` | live status, player count, current map, open periods, every entity type, event types, totals (`{ref}` is a `short_name` or an id) |
| `GET /api/servers/{ref}/entity-types[/{code}]` | the server's schema: types, stat and info definitions, entity counts |
| `.../entity-types/{code}/entities`, `.../leaderboard` | paged, searchable, sortable by any stored stat; without `?stat=` the leaderboard uses the stat the daemon itself ranks by (the server's `main_player_stat` for players, then the type's own `main_stat`, then `is_main`), the same list as `!top` in game. Every row also carries the type's `infos`, each with the value *and* the name to print for it — which is what makes a listing of chat messages read "Alice / hello everyone" rather than a SteamID and an id. `?search=` covers those infos and the **names** of the entities they point at, and `?info=player&info_value=<steamid>` is "only the ones this player sent". `?text=` searches the type's own text infos and nothing else - a chat message's words, never the name of who sent it, which on a history narrowed to one player would match every row (#216) - case-insensitively and taken literally (`%` and `_` are characters, not wildcards), read as `?text_match=contains` (the phrase anywhere, the default), `words` (every word, in any order, at most 8) or `exact` (the whole message); `?created_since=`/`?created_before=` are its date range and `?order=asc` reads it oldest first. `?period=<id>` is that range taken from a period (#273): only what was created while it was open (an open one runs until now), intersected with any `created_*` sent with it, and answered as `period`. It is how the panel shows the chat of one map, one day or one week: the advanced search of a log offers the period kinds and their periods, and a period's page links to each log during it. A country also carries its `players_count` and its players' stats combined (`players_stats`), and `?players_stat=` ranks the countries by one of them - by the server's main player stat when nothing is chosen (#208), answered as `players_sorted_by`. See "And what those people did together" |
| `.../entities/{code}/{target_name}` | one entity of any type — player, map, weapon, team, country, boss, the server itself — with every stat (derived ones computed), every info and its rank |
| `.../players`, `.../players/online`, `.../players/{id}` | players from the database, ranked by the server's own stat (`?sort=stat`) with the type's main stats and their picture on every row; who is online **from the daemon** (state and session seconds included, bots only when `IncludeBotsPlayers` counts them, so the list and `players_online` are the same answer, the `scoreboard` columns the pack chose and each row's values for them - see "The online scoreboard's columns" -, each row's `score` and `deaths` - their `current_score` and `current_deaths` infos, the line the game's own scoreboard shows them on - and the `country` they are from, the code that draws a flag with the country's full name to label it, which the daemon looked up from their address on the connect - plus the `team` each player is on and a `teams` list when the pack has teams - the team's name, its `color` info, its `current_score` and its `order` info: 1 is the first side of the game, 2 the second (CT then T, Humans then Zombies) and 0 is not a side, so the sides come first in that order and everything else follows in pack order), and a profile with playtime, names, IPs, sessions and awards. A profile also carries `steam_ids` — the same account as `STEAM_1:Y:Z`, `[U:1:N]` and the bare account id, derived from the SteamID64 and null for a bot. `POST .../players/{id}/avatar` (needs `entities.manage`) fetches their Steam picture right now, cache and all ignored - what the daemon otherwise does by itself on a connect |
| `.../players/{id}/breakdowns/{code}` | a player's [breakdown](#a-players-stats-on-each-map-breakdown) over a type that keeps one: one row per map they played with `periods` (times played), `seconds` (time played), `last_at` and `values` - their total there in every column of `columns` (the two counts, then every player stat that adds up; one they never moved there is absent). `favourite` is the map they played most. A profile lists the types that keep one in `breakdowns`, and adds each one's favourite to its `favourites` |
| A profile's `logs` | the log types that are **about** this player, one section of their page each (#202): a chat history. A log is an entity type whose rows *are* the record (`data.is_log`) with an info naming the player who made one, so each entry is `{entity_type, display_name, info_key, image}` and the section is that type's own listing narrowed to them (`?info=<info_key>&info_value=<their id>`), with a search box (`?text=`) and an advanced search for how the words match, a date range and the order (#216). Derived from the schema rather than from a list of codes, so a pack that logs commands or reports per player gets its section without the daemon or the panel knowing what it logs. Empty for a viewer without `entities.view`, which is the permission that reads the log itself |
| `.../players/{id}/favourites/{name}` | one of a player's [favourites](#what-a-stat-is-about-category-and-the-favourites-it-answers) in full: the winner, the whole `ranking` with each entry's `stats` (value and weight: what its score was made of), the `score` and its `score_columns` with their labels, the `source` (a category group or a breakdown) and the `others` they have. A profile's own `favourites` carry the ranking without the stats |
| `.../entities/{code}/{target_name}/players` | the other side: everybody who played this map, ranked by any column (`?sort=periods` by default, `seconds` or a stat key, `?order=`), paged, each row with all of its `values`. `hide_rank` / `hide_profile` keep a player out as on the leaderboards. An entity of a type that keeps a breakdown says so with `breakdown` in its payload |
| `.../entities/{code}/{target_name}/daily` | what one entity gained day by day: one row per day with every stat that moved in it (`gained`) and what it stood at when the day closed (`total`), plus the window's `totals`. The days come from the pack's own one-day period type - a period type with `interval_days` of 1, whatever its kind is called - so `?kind=` can read the same answer over maps or weeks, and `?days=` is how far back to go. A day somebody played and gained nothing on is here with no stats; days they were away are not, because a month of zeroes reads as losing rather than as being elsewhere. A server whose pack declares no daily window answers with a null `daily_kind` and no days |
| `.../players/daily` | the players of ONE day, ranked by what they gained in it: today by default, or `?day=YYYY-MM-DD` for any of the 28 days before it. `days` lists the dates there is a daily period for (newest first), which is what the players page offers in its day picker; a day is a date, so two periods of the same date are summed. `?stat=` picks the stored stat to rank by (the server's own by default), the type's other main stats follow as what each of them gained that day, and `hide_rank` / `hide_profile` keep a player out exactly as on the leaderboard. Today is read from what the last flush wrote. No daily window: a null `daily_kind` and nobody ranked |
| `.../charts/players`, `.../charts/new-players` | players per period (one point per map, day, week or month — whatever period types the server defines) and first-time joins per hour, with the empty hours filled in |
| `.../charts/entities/{code}/{name}`, `/api/overview/charts` | one entity's main stats over the last periods (`gained` during each one, `total` at its end), and both server series for every server in one request, which is what the dashboard draws |
| `.../periods[/{id}]`, `.../awards` | periods with their counters and awards; an open period answers with its live counters and the awards it *would* give. `?roots=true` lists the periods that are inside no other and `?parent_id=` the ones inside one, which is how the panel walks the nesting (`level`) a level at a time |
| `.../awards/periods` | what each period gave out: one entry per period of a kind (`?kind=`, the finest by default, `?limit=` how many of its most recent ones), newest first, each with what it was scoped to - the map it was played on - and every award it gave with its podium. `?latest_per_scope=true` turns it into one entry per **scope**: the last period of every map rather than the last periods, which on a rotation is the only one of the two that answers "what happened on ze_bathroom" (without `?kind=` it then answers for the finest kind that is about something, and a kind's `scope_role` says which are). `/awards/showcase` answers "who holds best killer", which on a server that plays twenty maps a night is twenty periods collapsed into one name |
| `.../awards/showcase` | who holds each award right now: one entry per award with the podium of the last period that gave it, including the awards nobody has won yet. `period_kinds` comes with it (finest period first, by `level`), because the wall groups the awards by the kind of period that gives them — a map's awards, then a day's, then a week's |
| `.../awards/{award_key}/history` | one award's own page: what it is (`award`, with `times_awarded`), **whose it is** (`holders` - every entity that has ever placed, by the firsts it has taken, with its podiums, its best winning value and when it last won), and every time it was given (`items`, paged and newest first: one entry per period, with the map it was about and the whole podium, the time included - a period hands its awards out as it closes). The other three award endpoints are each a list of something else; this is the page of a trophy. An award whose definition was deleted still answers, because its winners are history |
| `GET .../awards` | the log of every award ever given, narrowed by `award_key`, `period_kind`, `scope` (the map it was won on), `winner` (a name or target name), `rank`, `since`/`until`. The payload also carries what there *is* to filter by — the definitions, the period kinds that define an award (with their `level`, finest first), and the scopes that have actually given one — so a page builds its controls without a second round of requests |
| `GET/PUT /api/website` | what the public site looks like — its name, theme, accent colour and dashboard notice. The one family of settings read on every request instead of at startup, so a change is live; reading is public, writing needs `settings.manage`. `theme` is `system` (Dark or Light, as the visitor's device prefers) or one of the panel's themes — `dark`, `light`, `nebula`, `sandstone` — and anything else is refused; `theme_forced` gives everyone that theme and hides the visitors' own theme picker. A stored theme the panel no longer has reads back as `system`, not forced |
| `GET /api/website/themes.css`, `GET/POST /api/website/themes`, `GET/PUT/DELETE /api/website/themes/{id}`, `POST /api/website/themes/preview` | themes an operator imports from a `.css` file (#229). `GET /api/website` lists them (`custom_themes`: id, name, base) with a `custom_themes_version`; `themes.css` serves them compiled, public, with that version as its ETag. A theme is the panel's variables in a `:root { ... }` block plus any other rule, scoped to the theme; whatever it does not set comes from its `base` (a built-in theme). `@import`, `url()` to another host, `image-set()`, `src()`, `expression()`, `javascript:` and `<` are refused with the line (`pulsestats/api/web/themes.py`). Writing (and `preview`, which checks without saving) needs `settings.manage`, reading a theme's source `settings.view`. Its id is `custom-<name>`; it may be the default, forced or not; deleting the default puts the site back on `system` |
| `.../events` | the raw event log, filterable by event name and by participant. An event type with `dont_save` has nothing here by design, and `unlogged_event_names` says which ones those are |
| `.../schedules`, `.../config`, `/api/settings` | maintenance schedules, per-server configuration, the daemon settings (operator data: `schedules.view`, `servers.manage`, `settings.view`, none of them public) |
| `.../countdowns` | what a server is counting down to ([Countdowns](#countdowns)). `?shown=true` is what the overview asks for: the ones an operator both kept and chose to show. Public to read (`countdowns.view`), `countdowns.manage` to edit |
| `.../players/{target}/signature.svg` | one player's stats as a picture to paste elsewhere ([Player signatures](#player-signatures)). `?theme=dark\|light`, `?stats=` (up to sixteen, in order), `?activity=1&activity_days=14`. Public (`players.view`), because the browser loading it is a stranger's on another site |
| `.../players/{target}/stat-changes` | why the player's main stat (the one the server ranks by, skill in the shipped packs) is what it is (#363): every gameplay change of it, newest first, with the event that caused it (`reason`, its `name` to show), and `reasons`, what each one added up to (times, gained, lost, total). `?reason=` narrows the log to one. A plugin's `push entity_stat` may send its own `reason`; without one it is `push`. Admin edits are not logged. Kept as long as the raw events (`CleanupTimeDays`). The profile's **Stat changes** tab |
| `POST /api/games`, `POST /api/servers`, `POST .../token` | what the SQL in [Add a game and a server](#add-a-game-and-a-server) does, with the token generated and shown once |
| `POST/PATCH/DELETE .../entity-types[/{code}]` | add an entity type, change its flags (`auto_create`, `keep_in_memory`, `hidden`, its default image, the `main_stat` it is ranked by), delete it. A type with entities, or one an event type gives a role to, is refused with the reason |
| `POST/PUT/DELETE .../entity-types/{code}/stats[/{key}]` | stat definitions, rules included: `value_config` is the whole rule and is replaced as a whole, so removing one event from it really removes it. Deleting a stat deletes **every value of it** (its rows, its period counters, its awards): the panel asks first |
| `POST/PUT/DELETE .../entity-types/{code}/infos[/{key}]` | the same three for info definitions |
| `POST .../entity-types/{code}/entities` | add one entity by hand — a weapon a pack forgot, a map, a team — with its starting values. Players are refused: their target name is a SteamID the daemon learns when they connect |
| `GET/POST .../period-types`, `PUT/DELETE .../period-types/{kind}` | the windows a server counts in: an event-driven type (`open_event` / `close_event`, and `scope_role` names the role of the open event whose entity the period is about) or a fixed window (`interval_days`), plus its `level` (the nesting), its `requires_kind` ([only during another kind](#a-period-type-that-only-runs-during-another-requires_kind), with `requirement_problem` saying why it is not opening anything and `required_by` the kinds that stop with it) and `is_active`. One of the two ways to open is required; an event the type names does not have to exist yet (a plugin registers its events on connect) and is reported as `unknown_events` rather than refused. A kind cannot be renamed, and deleting one is refused while a period of it is open (close it first, so its counters are written) or while it has any periods at all — `is_active: false` stops a type from opening another one without throwing that history away. A delete that does go through takes the award definitions of the kind with it |
| `GET/POST .../award-definitions`, `PUT/DELETE .../award-definitions/{kind}/{key}` | what a closing period gives out: `value_expression` or the whole `value_config`, the `entity_type` it ranks, `sort_order`, `min_value`, `top_n` and the `scope_target` that gives one map its own version (`?scope_target=` picks the variant on a `PUT`/`DELETE`). A value that cannot be parsed is a 400; one that parses but names a stat nothing has registered is **saved** and answers `usable: false` with the `problem`, because that is the normal state of a pack whose plugin has not connected and the daemon resolves every award again on each registration. The awards already given are never touched: who won what is history, not configuration. `PATCH .../awards/{kind}/{key}` remains the presentation-only write |
| `POST/PUT/DELETE .../event-types[/{name}]` | event types: the roles (what rules read as `attacker.stats.kills`) and the payload fields. Built-ins are read-only, and an event with anything in the log cannot be deleted (`is_active: false` stops it from firing without touching its history) |
| `GET .../rule-reference`, `POST .../rule-check` | everything a rule on this server may name (events with their roles and fields, types with their stats, config keys, operations, functions, colour tags), and "is this `value_config` valid?" compiled by the real `ValueResolver` without saving. The panel's rule editor is generated from the first and validates with the second |
| `GET .../schema` | the whole schema of a server as one document, in the shape of a pack file in `games/` |
| `PATCH .../entities/{code}/{name}` | correct an entity's values — through `entity_manager.edit_values`, so limits apply and the game server sees the new value immediately (an `UPDATE` would be overwritten by the next flush) — and set its name and image |
| `POST .../config/copy` | copy another server's configuration onto this one (`source`, its short name or id): only the **overrides** travel, because the defaults are already shared and copying the merged values would freeze every inherited one here. A key this server has already set is kept and reported in `skipped` unless `overwrite` is sent. Applied to the running server in the same request, like the editor |
| `POST .../packs/generate` | a pack made of this server (#293, [Packs from the panel](#packs-from-the-panel)): `entity_types` (whose entities it carries; the types that do not auto-create when `null`), `description`, and `name` to save it to `games/` (409 when taken, unless `overwrite`). Answers the pack as `content` with its `counts` and `problems` |
| `GET /api/packs`, `GET /api/packs/<name>` | every pack file with what it holds, the pack it `extends` and the ones that extend it; one file as written, or `?resolved=true` the whole pack it stands for |
| `POST /api/packs`, `PUT /api/packs/<name>`, `POST /api/packs/<name>/copy`, `DELETE /api/packs/<name>` | a new pack (`name`, and `content`, or `description` / `extends` for a blank one), a save (`content`), a copy (`name`, `mode`: `copy` or `extend`), a delete (409 while another pack extends it). `definitions.manage` |
| `GET .../packs`, `POST .../apply-pack` | the pack files in the daemon's `games/` folder (each with what it holds, so a picker can name it), and loading one into this server: its entity types, infos, stats and events, then its period types, award definitions and its own named entities. It **registers** exactly as a plugin's bundle does on connect — an existing definition is updated, a missing one added, nothing deleted — so applying a pack twice does what applying it once did and no stat is lost. An entity's `data` keys and infos it already has are kept, and its stats are only ever set on one this call created. The pack's `server_config` becomes the defaults of the server's game (`pulsestats_servers_config_defaults`, read by every server of it), not this server's overrides. One bad item is reported in `errors` and the rest still go in |
| `POST /api/images-manage/upload`, `GET/DELETE .../uploads[/{name}]` | put a picture where `/api/images/` serves it, so an `image` field can be filled in from the panel instead of from a web host: JSON (`{"name": "ak47.png", "data": "<base64 or a data: URL>"}`, which is what `FileReader` and a `<canvas>` crop both hand the browser), at most 2 MB, into an `uploads/` subfolder of `WebAPI.ImagesPath`, and the answer's `path` is what goes in the field. The extension has to match what the bytes really are, and an SVG carrying a script or an event handler is refused rather than cleaned — the folder is served to every visitor. Any role that manages something with a picture may upload (`entities`, `definitions`, `servers`, `games`, `periods` or `settings` `.manage` — the site's own logo is a `Website.*` setting); deleting removes the file and leaves the fields that named it alone, so they draw their fallback |
| `POST /api/settings` | add a row for a setting that has none: a known key the daemon has not seeded, or a new `ServerConfig_Default.*` knob (the per-server defaults a rule reads as `config.<name>`). Anything else is refused — a typo would become a row nothing ever reads |
| `/api/users`, `/api/roles`, `/api/audit` | the panel's own administration |
| `GET /api/health` | liveness for a proxy or a monitor, and the daemon's `version` and `repository`. Public: it is what the website's footer reads, and the footer is the one part of the site a visitor who is not signed in also sees |

**Stats on a listing row.** `.../players`, `.../entities` and `.../leaderboard` each carry `stats`: the columns
the page fills (the stat the daemon ranks by first, then the type's other main stats) and, per row, each stat's
value and its `trend` — how much it moved. The trend is summed from `pulsestats_period_stats`, which the daemon
already writes per period, so there is no history table and no counter anywhere. `trend: null` means no period
recorded a change, which is deliberately not the same as a trend of zero: the panel draws nothing for the first
and `±0` for the second, rather than claiming a player who was away stood still.

The payload's `trend` object says how that figure was measured, because it is not the same window for everything:

| field | meaning |
| --- | --- |
| `basis` | `session` for players — what they did during their **last session**, one sitting; `days` for everything without sessions (a map, a weapon, a team); `none` when the server defines no period type, so nothing ever recorded a change |
| `period_kind` | the single period kind that was counted |
| `days` | the window for `basis: "days"` (`?trend_days=`, 7 by default), and `null` for a player |

`period_kind` matters more than it looks. A server's period kinds **run at the same time**: one kill is a row
under the round, another under the map, another under the day, another under the week. Summing every kind — which
is what this used to do — multiplied every trend by however many kinds the pack happened to define, so a player
who had gained 161 points of skill was shown as "+636". Only one kind is counted now, the finest **nested** one
(the lowest `level`), whose periods tile the timeline instead of nesting inside each other.

The panel draws this as the green ▲ / red ▼ it always was, with the window in the arrow's tooltip rather than
beside it: a column of six stats whose every cell spells out "in their last session" is unreadable.

**Charts.** The `charts/*` routes are derived from the same rows: `pulsestats_period_players` is the attendance
of a period, `pulsestats_players.first_joined` is exactly "new players in the last 24 hours", and
`pulsestats_period_stats` keeps what a stat gained and what it stood at when each period closed. The period
kinds a chart can be drawn over come from the server's own period types, so a pack that defines `map`, `day`,
`week` and `month` offers all four and one that defines only maps offers maps.

Every listing takes the filters its page needs, and they are SQL, not a filter applied to a page after it was
read — so `total` and the pager follow them. Entities take a value range on the stat being sorted by
(`?stat=kills&min_value=100`) and a creation-date range; players a `last_seen` range, `online` and
`min_sessions`; events and periods a date range (periods also `state=open|closed`); the audit log a `target`
substring and a date range. Every `?since=`/`?until=` is an instant: an offset is converted to UTC and dropped,
because the daemon and the database are naive UTC throughout.

**Images.** A game, a server and an entity can each carry a picture, and the daemon only ever stores the text:
there is no upload and no file of its own. `pulsestats_games` and `pulsestats_servers` have `image` (the wide
artwork or banner) and `thumbnail` (the small square); an entity's is `data.image`, with its entity type's
`data.image` as the fallback for all of them. Point them at whatever serves your media.

Either image may name the entity: `{target_name}` is replaced by its target name, `{target_name_lower}` and
`{target_name_upper}` by the same in lower or upper case, URL-encoded. So one default on a type gives every
entity its own picture — the country type's is `/api/images/flags/h32/{target_name_lower}.png`, which turns the
GeoIP code `FR` into the flag `fr.png`, and `https://flagcdn.com/h40/{target_name_lower}.png` works the same
way from a CDN. The API returns the resolved picture on every entity, player, leaderboard and award row; an
entity type's `image` is null when its default is such a pattern (it is a picture per entity, not one for the
type) and `image_setting` is what is stored.

**How a picture sits in its box** is the type's too: `data.image_fit`, served as `image_fit` beside every
`image` the API answers with. `contain` (the default) letterboxes, which is what a drawing needs — a 2.67:1
weapon silhouette has to stay a recognisable silhouette at 22px, and a flag cropped to a square is another
country's flag. `cover` fills the box and crops to the middle, which is the only sensible thing to do with a
**screenshot**: a map's 16:9 picture letterboxed into a square avatar is a thin band with empty space above
and below it. It is a setting rather than a rule about wide pictures because those two cases are the same
shape and want opposite treatment. Every shipped pack sets `cover` on `map`, and `migrations/011_map_image_fit.sql`
gives it to the maps that already exist.

An entity type also has **a picture of its own**, `data.type_image`, served as `type_image` (with
`type_image_setting` for its editor). It is the icon beside the type's name — in the sidebar, in the listing of
types, at the top of its page — and it is a separate setting because the two are not the same picture: a
pattern that draws every weapon draws nothing for "Weapons", and an icon for "Weapons" is not a weapon. Left
unset, `type_image` falls back to the entities' default when that one *is* a single picture, so a type that
only ever set `image` keeps the icon it had. **Every shipped pack gives every one of its types an icon** (`pulsestats_images/types/`: a figure for `player`, a
rifle for `weapon`, a folded map, three figures for `team`, a globe for `country`, a crowned skull for `boss`,
a speech bubble for `chat`), drawn in one neutral palette so the same file reads on a light and on a dark
panel — an `<img>` cannot inherit the page's colour. The `hitgroup` type takes the body overview
(`/api/images/hitgroups/svg/overview.svg`) while each hit group carries its own body part — which a pattern
could not do, since the groups are numbered `0`-`7` and the files are named.

`player`, `server` and `country` are the exception, because they are not a pack's types: the daemon creates
them itself whether or not a pack ever registers one (a connecting player, this server and a player's GeoIP
country all need their type to exist), so it carries their icons itself — `Constants.BUILTIN_TYPE_IMAGES`, and
`migrations/010_type_images.sql` gave the types that already existed theirs, once. Only a type being *created*
is given one; an existing type keeps whatever it has, which may be somebody's own choice.

The `weapon` type takes a **pattern** instead, `/api/images/weapons/light/svg/{target_name_lower}.svg`, so all
29 weapons of either pack get their own drawing without a single `image` set by hand. The repository's weapon
set is named after the same target names the game sends, and the two the set did not have —
`smokegrenade_projectile` (the entity `player_death` names for a smoke) and `prop_physics` (crushed by a prop,
which has no weapon to draw) — now ship as the smoke drawing and the set's own `unknown`, in every size and
both inks. `weapons/dark/` is the same set with darker ink for a light background; the packs use `light`, and a
server that prefers the other only edits the type's `image`.

A pack's default entity can carry its own `data` for exactly that reason:
`{"entity_type": "hitgroup", "target_name": "1", "display_name": "Head Hit", "data": {"image": "/api/images/hitgroups/svg/head.svg"}}`.

The daemon serves the repository's `pulsestats_images/` (flags, weapons, hit groups) under `/api/images/`
(`WebAPI.ImagesPath`), so `/api/images/weapons/light/svg/ak47.svg` works with nothing else hosted. A picture of
your own goes in the same place **from the panel**: every image field has *Upload*, which stores the file under
`uploads/` in that folder and writes the path it answers into the field (and *Choose* offers what is already
there, so the same icon is not uploaded once per server). What is stored is still only the text — there are no
pictures in the database.

A picture is also **cropped** there. A field's box has a shape that nobody chose when they picked the file —
an avatar is square, a banner is wide — so *Upload* opens the picture in a crop dialog first (square, 3:1,
16:9 or free; *Use as is* skips it), and *Crop* does the same to a picture that is already set, without going
to find the original file again. The crop is done in the browser on a `<canvas>`, capped at 1024px on its long
edge, and uploaded as a new file so nothing that pointed at the original changes. Two things it will not do:
an **SVG** is never cropped (rasterising a drawing throws away the one thing it is good for), and a picture
hosted on **another site** cannot be — a browser refuses to let a page read the pixels of a cross-origin
image, so the dialog says so and suggests downloading it first. A new
country type gets the flags pattern, and migration `007_country_flags.sql` gives it to the country types that
had no picture. A pack that registers a type without an `image` keeps the stored one, so an older copy of a
pack on a game server does not wipe it on every reconnect.

**A country's content is its people.** Nothing in a game ever increments a country's stat, so a country has
nothing of its own to show. What it has is the players who are from it — a player's country is an
`entity_country` info **on the player**, which the daemon fills in from GeoIP on their connect — so:

* `GET /api/servers/<ref>/players?country=FR` is the players page narrowed to one country: the same columns,
  the same trends, the same privacy and the same ranking, because it *is* that page rather than a second
  listing that would have to repeat all of it. It combines with every other filter (`?country=FR&search=Al`).
* A country carries `players_count`, and the listing of countries is **ordered by it** — the only thing there
  is to rank a country by. The panel shows it as a `Players` column, and a country's page opens on its players.

**And what those people did together** (#162). A country carries its players' stats **combined**, so it can
be compared with another country the way a player is compared with another player:

* The listing of countries (`GET .../entity-types/country/entities`) lists the players' main stats as
  `players_stats` columns - the same ones the players page leads with - and each row's `players_stats` holds the
  country's value of each. `?players_stat=<player stat>` ranks the countries by one of them (with
  `order=asc|desc`); the panel makes every such column a sortable header. **With nothing chosen the listing is
  ranked by the stat the server ranks players by** — `Server.main_stat` for players, so the pack's
  `MainPlayerStat` — all of a country's players together (#208). It used to default to the head count, which on
  a server where most countries have one or two players is a page ordered by the tie-breaker: the entity id, so
  the order the countries were first seen in. The answer carries `players_sorted_by`, so the panel marks the
  column it is actually ordered by rather than guessing from the URL.
* A country's own page (`GET .../entities/country/FR`) carries every player stat that combines as
  `players_stats`, which the panel shows the way a profile shows one player's: the headline stats over the
  country's players, and a "Their stats" tab with all of them, each with its value per player.

How a stat combines depends on what its value **is**, not on its name:

| value | combined as | why |
|---|---|---|
| `int`, `float`, `duration` | the **sum**, plus `average` = sum / players | kills and hours add up |
| `time` | the **latest** | adding timestamps together is a date in the year 3000 |
| a derived stat (`formula`) | its **formula over the totals** | a K/D of a country is its kills over its deaths; the players' ratios added up would be thirty times a ratio |
| `bool`, `string` | left out | there is no total of a name |

A player with no row for a stat counts its `initial` - what a profile shows them with - so a pack whose skill
starts at 1000 does not rank a country of newcomers at 0; `average` is what reads well for a level like that.
The sums are one `GROUP BY` over the player -> country link and the stored values
(`WebRepository.holders_stat_totals`, and a derived table in the listing's ranking), never a query per player,
so they are the stored values - a flush behind the live ones of the players online. A derived stat has no stored
total to rank by, so it is a column but not a ranking.

This is hard-coded on the `country` type, like its flags are: it is a built-in type, so what its entities are
is not a pack's decision.

**`Website.*` is the exception to "settings are read at startup".** Those eleven rows — the site's name, its
tagline, its logo, its browser-tab icon, its default theme and whether it is forced on everyone, its accent
colour, the dashboard notice and what the dashboard shows — are read by
`GET /api/website` on every request, so saving one takes effect immediately. The imported themes
(`Website.CustomThemes`) are a twelfth row with its own editor on the Website page: the Settings page does not
list it, and `PUT /api/settings` refuses it. Everything else in
`pulsestats_settings` decides how the daemon *runs* and is read once, on purpose.

Writing a setting changes `pulsestats_settings` and says `restart_required`: settings are read at startup. Writing a
server's configuration applies to the running server at once, because rules read `config.*` on every event — and a
key no plugin registered can be added there, which is how a rule gets a knob of its own
(`config.css_zescape.boss_points`) before any plugin knows about it.

Everything that changes a schema goes through the daemon's own registries — `register_entity_type`,
`manage_stat_registry`, `manage_info_registry`, `manage_event_registry`, the same path a plugin's `register`
request takes. So a stat added from the panel is compiled by `ValueResolver`, written, and fires on the very next
event without a restart; a route that wrote SQL itself would leave the running server with a schema the database
no longer has.

## Protocol

TCP, both directions: **4 bytes big-endian length + a UTF-8 JSON object** (at most 1 MB). Bytes that are not valid
UTF-8 (a player name cut in the middle of a character) and lone surrogate escapes (`"\ud800"`) are read as U+FFFD;
`NaN`, `Infinity` and numbers too large for a double are read as `null`. An event `seq` is at most 2^63 - 1.

**Handshake.** The first frame is the token; a wrong token closes the connection (5 failures in a minute block the IP for a minute).

```json
→ {"token": "the-server-token", "version": 1}
← {"success": true, "id": 1, "version": 1, "last_seq": 41, "heartbeat": 40.0, "config_count": 6, "config": {"css_zescape.human_damage_points": 1},
   "main_player_stat": "skill",
   "counting": {"counted": true, "players": 7, "min_players": 4, "include_bots_players": false, "include_bots_involed": false, "ignore_min_players": ["boss_start", "boss_dead"]}}
```

`counting` is [what the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers), sent again on
its own whenever it changes.

**Requests.** `{"request_id": n, "method": "<method>", "<method>": {...}}`. Every request gets a reply
`{"request_id": n, "success": true, "data": {...}}` or `{"request_id": n, "success": false, "error": {"message": "..."}}`,
unless it carries `"ack": false`. Send a `ping` at least every `heartbeat` seconds.

**Messages from the daemon.** A frame with a `method` and no `request_id` is not a reply:
`{"method": "notify", "success": true, "notify": {"event": "award_given", "notifications": [{"recipient": "player",
"target_name": "7656...", "message": "..."}]}}` brings the notifications of an event the daemon fired itself
([Period events](#period-events)), and the messages the rules of any event sent with
[`player_manager.send_notification`](#sending-a-message-from-a-rule-player_managersend_notification).
`success: true` keeps an older core plugin quiet. `{"method": "counting", "success": true, "counting": {...}}` is
the other one it sends by itself: `MinPlayers` and whether anything is being counted
([What the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers)).

| Method | Body | Reply `data` |
|---|---|---|
| `register` | `{"type": "entity_type" \| "info" \| "stat" \| "event" \| "config" \| "bundle", "<type>": {...} or [...]}` | `{"ids": [...]}` / `{"registered": n}` |
| `push` | `event`, `player`, `server`, `entity`, `entity_stat` or `info`, see below | depends on the type |
| `get` | `{"type": "entity", "entity_type": "player", "target_name": "7656..."}` | `stats`, `infos`, `name`, `display_names`, and `favourites.<group>` (a player's favourite map among them). With `"breakdown": "map"` also `breakdown`: what the player did on the map being played (`"breakdown_target"` names another) - `periods`, `seconds`, `stats` and their `display_names` |
| | `{"type": "leaderboard", "entity_type": "player", "stat_key": "kills", "limit": 10, "offset": 0}` | `entity_type`, `stat_key`, `display_name`, `rows` |
| | `{"type": "server"}` | the server, its config, `main_player_stat`, the time |
| | `{"type": "rank", "entity_type": "player", "target_name": "7656..."}` | `position` and `total` in the stat's leaderboard, with `value` and `hidden`. Without `stat_key` it is the stat the server ranks by, so it is the same ranking `!top` and the website show. `position` is null for somebody who hides their rank and for an entity whose stat has no value: both mean "no position", which is not 0th |
| | `{"type": "awards", "entity_type": "player", "target_name": "7656...", "limit": 10}` | `rows`: the awards they have won, newest first, each with its `rank_position`, `value`, the `period_kind` and the `scope_target` it was won on (the map), and `won_at` as unix seconds; plus `total`. An award whose definition was deleted keeps its key as its name |
| | `{"type": "period", "kind": "map", "target_name": "7656..."}` | the period running **now**, from the daemon's memory: how long it has been open, how many players, `gained` (what that entity has gained since it opened) and `awards` (what it would give if it closed here, from the same `compute_awards` that really gives them). `open_kinds` lists every window that is open, so a menu can offer "today" too. Without `kind`, the finest open period — the map |
| | `{"type": "session", "target_name": "7656..."}` | what that player has done **since they connected** (#209), from the session in memory: `seconds` (total / active / afk / spec) and `team_seconds`, `changes` (every stored, visible stat that moved, biggest movement first, each with `old`, `new`, `gain` and the printed `display` / `display_gain`), and `rank` - the stat the server ranks players by, their `position` and `total` now, the `start` they connected on and `moved`, **positive for places gained**. `counted_from` is `connect`, or `resume` when the daemon was restarted mid-visit and the numbers count from there. A player who is not connected is an error, not an empty answer: a period is a map, a day or a week, and a visit is none of those |
| `trigger` | `{"event": "player_death", "data": {...}, "report": [...]}`: process one event now (no `seq`) | `changes`: old and new value of each stat (only the `report` stats when it is given) |
| `edit` | change part of a definition or set values, see below | `id` and `fields` / the values |
| `ping` | none | `{"pong": <time>}` |

Registering the same definition again is free (nothing is written), so a plugin registers its schema on every connection.

```json
{"method": "push", "push": {"type": "event", "events": [
    {"name": "player_death", "seq": 42, "time": 1761730000, "data": {"attacker": "76561198000000001", "victim": "76561198000000002", "weapon": "ak47", "headshot": true}}]}}
{"method": "push", "push": {"type": "player", "action": "connect", "player": {"unique_id": "76561198000000001", "name": "Alice", "ip": "198.51.100.7", "userid": 12, "bot": false}}}
{"method": "push", "push": {"type": "player", "action": "connect", "player": {"unique_id": "76561198000000001", "name": "Alice", "userid": 12, "resumed": true}}}
{"method": "push", "push": {"type": "player", "action": "name", "player": {"unique_id": "76561198000000001", "name": "Alice renamed"}}}
{"method": "push", "push": {"type": "player", "action": "state", "player": {"unique_id": "76561198000000001", "state": "afk"}}}
{"method": "push", "push": {"type": "player", "action": "alive", "player": {"unique_id": "76561198000000001", "alive": true}}}
{"method": "push", "push": {"type": "player", "action": "disconnect", "player": {"unique_id": "76561198000000001"}}}
{"method": "push", "push": {"type": "server", "server": {"max_players": 64}}}
{"method": "push", "push": {"type": "entity", "entity_type": "boss", "target_name": "ze_boss_mako", "display_name": "Mako", "image": "/img/bosses/mako.png"}}
{"method": "push", "push": {"type": "entity", "entity_type": "boss", "entities": [{"target_name": "ze_boss_mako", "display_name": "Mako"}, {"target_name": "ze_boss_tyrant", "display_name": "Tyrant"}]}}
{"method": "push", "push": {"type": "entity_stat", "entity_type": "player", "target_name": "7656...", "stat_key": "points", "operation": "increment", "value": 5}}
{"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": "current_map", "value": "de_dust2"}}
```

For the `server` entity type (`push entity_stat`, `push info`, `edit entity`, `get entity`), `target_name` can be left
out: it is always the server that sends the request, and another name is refused.

- **Entities** (up to 200 per push): "this thing exists, and here is what it is called". A plugin could already
  push a stat or an info for a boss - which creates a nameless row when the type has `auto_create`, and nothing at
  all when it does not - but it had no way to say that `ze_boss_mako` should read **Mako**, so a display name could
  only be set in the panel. `display_name`, `image` and any other `data` key go in with the row, and `stats` /
  `infos` set starting values through the same path an `edit entity` uses (so the stats' limits hold).
  `auto_create` is not consulted: that flag stops *events* from inventing rows for every name they mention, which
  is a guess, where a plugin naming an entity outright is a statement. An entity that already exists keeps its
  stored `data` unless `overwrite: true` is sent, so re-sending a pack on every connect cannot revert a name
  somebody fixed in the panel. Players and the server entity are refused (one is created on connect, the other
  already exists). The reply is `{"created": n, "results": [...]}`, one entry per entity, so one bad name does not
  lose the good ones.
- **Events** (up to 1000 per push): `seq` numbers them per server. The daemon ignores a `seq` it already processed,
  and the handshake's `last_seq` tells the plugin where to resume after a reconnection. A role is a SteamID64 / target
  name, or a `userid` of a connected player. `STEAM_ID_PENDING`, `STEAM_ID_LAN` and `"0"` are never tracked. A bad
  event is reported in `errors` without stopping the others. The reply is
  `{"processed": n, "duplicates": n, "errors": [...], "stored_seq": n}`: every event up to `stored_seq` is in the
  database, so the plugin can forget it (it keeps the others to send them again after a reconnection).
- **Added-up events**: what fires many times a second is not sent once per occurrence. The CS:S plugins add hits up
  per attacker, victim, hitgroup (and weapon, in ZE) and send one `player_hurt` per line every
  `sm_pulsestats_hits_interval` seconds, with `hits` (how many hits it stands for) and `damage` (their total); shots
  go the same way, one `weapon_fire` per shooter with `shots`. A pack counts them with the field, not with a
  constant: `"increment": "event.hits"` where it used to say `1`, and `event.damage` is already the sum. Both fields
  are declared with `"default": 1`, so a plugin that still sends one event per hit counts exactly as before. Every
  counter, every sum and the ZE defending milestones (`(damage_total + event.damage) // required`, which telescopes)
  end with the same values as one event per hit would give, in the stats, the periods and the awards
  (`tests/test_hits_batching.py`). What an added-up event cannot express is a rule about **one** hit: a cap per hit
  (`min(event.damage, 100)`) would cap the sum, and a condition on the victim's health at that hit has no single
  value to read. Neither pack has one; such a rule needs the plugin to keep sending that event one by one. The
  plugin sends a line early whenever an event should see it first: the victim's death (or infection), the end and
  the start of a round, the end of the map, a team change and a disconnection.
- **What an event changed**: a push carries many events under one `request_id`, so an event that wants its result says
  it with `report`, and the reply gets `reports`, one entry per such event, matched by `seq`:
  ```json
  → {"name": "player_death", "seq": 42, "data": {...}, "report": ["skill"]}
  ← "reports": [{"seq": 42, "status": "processed", "changes": [
        {"entity_type": "player", "target_name": "7656...1", "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 1005},
        {"entity_type": "player", "target_name": "7656...2", "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 997}]}]
  ```
  `report` is a list of stat keys (`"skill"` is the skill of every entity type, `"player.kills"` only the players'
  kills), `true` for every leaderboard stat that is not hidden, or `[]` / `false` for the status alone. Only the values
  that moved are listed. `status` is `processed`, `duplicate` (already processed: its changes were in a reply that was
  lost) or `error` (with `error`). A `report` that is not one of these refuses the event. `trigger` takes the same
  `report` to filter its `changes`.
- **Leaderboards**: `get leaderboard` without `entity_type` is about players; without `stat_key` it ranks by the type's
  main stat (`main_player_stat` of the server for players, then the pack's `config.MainPlayerStat`, then the type's
  own `data.main_stat`, then the leaderboard stat with `is_main`, then the first leaderboard stat — see
  [Add a game and a server](#add-a-game-and-a-server)).
  `get entity` gives the `display_names` of the stats and infos it returns.
- **Players**: the daemon only counts what happens to players it knows (`connect`), and fires `player_connect` /
  `player_disconnect` itself. Ids starting with `BOT` are bots.

**edit** changes part of something that exists (`register` creates). For a definition, `fields` is a
[JSON Merge Patch](https://www.rfc-editor.org/rfc/rfc7386): objects are merged, `null` removes a key, anything else
replaces it. The result is validated and saved like a `register`; keys cannot change, and built-in events cannot be edited.

```json
{"method": "edit", "edit": {"type": "stat", "entity_type": "player", "stat_key": "kills", "fields": {"display_name": "Frags"}}}
{"method": "edit", "edit": {"type": "stat", "entity_type": "player", "stat_key": "deaths",
                            "fields": {"value_config": {"events": {"player_infect": {"role": "victim", "increment": 1}}}}}}
{"method": "edit", "edit": {"type": "info", "entity_type": "weapon", "info_key": "slot", "fields": {"default_value": "primary"}}}
{"method": "edit", "edit": {"type": "event", "event_name": "player_death", "fields": {"event_data": {"noscope": {"type": "bool", "default": false}}}}}
{"method": "edit", "edit": {"type": "event", "event_name": "player_hurt", "fields": {"roles": {"weapon": null}}}}
{"method": "edit", "edit": {"type": "entity", "entity_type": "weapon", "target_name": "ak47", "infos": {"slot": "primary"}, "stats": {"kills": 10}}}
```

`pulsestats_test_client.py` plays a game server from the command line (`python pulsestats_test_client.py --token ...`)
and checks that the daemon tracks it.

### What the plugins know about MinPlayers

Below `MinPlayers` the daemon runs no stat rules, so a kill, an infection or a batch of hits pushed on a nearly
empty server is a frame, a request and a round trip for a change that is never made. The plugins are told, and
stop sending them (#254).

The handshake carries a `counting` object, and the daemon sends `{"method": "counting", "success": true,
"counting": {...}}` on its own whenever the answer changes:

```json
{"counted": true, "players": 7, "min_players": 4, "include_bots_players": false,
 "include_bots_involed": false, "ignore_min_players": ["boss_start", "boss_dead"]}
```

- `counted` is the whole answer; the rest is there so a plugin can say *why* (`sm_pulsestats_status` prints it).
- It is the **daemon's** count, not `GetClientCount()`: what counts as a player here is `IncludeBotsPlayers`
  and the sessions the daemon actually has, and on a server full of bots the two would disagree — with the
  plugin's guess being the one that would silently drop real events.
- A frame is sent when the **decision** changes (`counted`, the minimum, the bot settings, the exempt events),
  not on every join. A server with `MinPlayers` at 0 — every server until somebody sets one — therefore costs
  no traffic at all. Once a minimum is set, the player count rides along so a status line can say "3 of 5".
- `ignore_min_players` names the event types counted anyway, so a plugin asks rather than keeping a list.
- An older core plugin ignores all of it and sends everything, as before; a plugin connected to an older
  daemon gets no `counting` and does the same.

In the plugins: `PulseStats_AreStatsCounted()`, `PulseStats_GetMinPlayers()`, `PulseStats_GetCountedPlayers()`,
`PulseStats_BotsCountAsPlayers()`, `PulseStats_BotsCountWhenInvolved()`, `PulseStats_EventCountsWhenEmpty()` and
the forward `PulseStats_OnCountingChanged`. `PulseStats_ShouldPushPoints("<event>")` is the test a game plugin
actually uses, and the line it draws is **the events that are only worth points**:

| held back while nothing counts | always sent |
|---|---|
| `player_death`, `player_infect`, `player_hurt`, `weapon_fire`, the headshots, streaks, dominations and revenges, the bomb and hostage actions, the team rewards, `boss_damage`, `boss_hurt`, `boss_kill`, `boss_fight_end`, `round_top_defender`, `round_top_infector` | `map_start` / `map_end`, `round_start` / `round_end`, `player_team`, `team_score` / `player_score`, `chat_message`, the player pushes, `boss_start`, `boss_dead`, `boss_win` |

The right-hand column is everything that carries **state**: the daemon's info rules run below `MinPlayers` and
its periods still open and close, so holding those back would stop a map period or leave `current_team` wrong.
The damage is not even added up while nothing counts, so the first line sent after the minimum is reached does
not carry hits from before it; a plugin's own bookkeeping (a kill streak, who infected whom) goes on either way,
because that is what happened on the server.

## SourceMod plugins

In [`sourcemod/`](sourcemod/README.md): `pulsestats_core` (the connection, the event queue, players, the callbacks of
events), `pulsestats_css` (Counter-Strike: Source) and `pulsestats_zombie` (zombie mods with zombiereloaded), which
show the players in chat how a kill changed their stats, plus `pulsestats_commands` (`!stats`, `!top`, `!getstats`).
On Zombie Escape the boss fights and the round's podiums come from **BossHP, TopDefenders and TopInfectors
themselves**: copies of srcdslab's three with the pushes added, which replace the originals (#225,
[`sourcemod/scripting/FORKS.md`](sourcemod/scripting/FORKS.md)). The README there explains how to build them, how to
test them on a CS:S server step by step, and how to write a plugin for another game.

## Development

```bash
pip install -r requirements.txt -r requirements-dev.txt     # the daemon, then the pinned check tools (ruff, coverage)
python -m unittest discover -s tests -t .     # unit and end-to-end tests: a real TCP server, an in-memory database
ruff check .                                  # lint (settings in pyproject.toml)
python -m coverage run -m unittest discover -s tests -t . && python -m coverage report    # the same tests, with coverage
python tools/ci_db_smoke.py                   # the whole flow against a real MySQL (PULSESTATS_DB_* variables)
```

The panel has its own checks (see [`web/README.md`](web/README.md)):

```bash
cd web && npm install
npm run typecheck                             # tsc --noEmit
npm run build                                 # type-check and bundle into web/dist/
```

`tests/test_web_api.py` covers the web API end to end without MySQL and without an HTTP server: the ASGI app is
driven directly (`tests/WebClient.py`) over the in-memory daemon, with `tests/MemoryWebRepository.py` standing in for
the panel's tables.

`tests/test_plugin_contract.py` reads the SourceMod plugins' source and checks them against the daemon: the protocol
version and push limits of `pulsestats_core.sp`, and for each game plugin that its `FALLBACK_SCHEMA` is valid and the
same as its pack in `games/`, and that every event, event key and info it sends is declared there. Which packs a
plugin goes with is the packs' own `tests.plugins` ([A pack's own tests](#a-packs-own-tests-tests)).

**The packs in the tests** (#146). `tests/packs.py` is how a test reaches them: `ALL_PACKS` (every file of `games/`),
`load_pack`, and `start_pack_server`, a daemon running one pack the way a clone of the defaults sets a server up
(its config, period types, awards, schema and seeded entities). A test about "every pack" loops over `ALL_PACKS`
rather than naming the three that ship, and what one pack's rules must do is a scenario in that pack, run by
`tests/test_pack_scenarios.py`. `tests/test_integration.py`'s `IntegrationBase` stays the css_default server most
of the suite is written against.

`tests/test_panel_styles.py` checks that `web/src/styles.css` parses: braces that balance, no comment left open
and no selector nested inside another rule. A lost `}` there is only a *warning* from `npm run build`, and what
the browser does with the rules after it is nothing at all - which is how one dropped character switched off a
hundred and thirty lines of styling across two pages (#194).

CI (`.github/workflows/`):
- `ci.yml`: ruff, validation of every `games/*.json`, actionlint on the workflows, hadolint on the `Dockerfile` and a
  check of `docker-compose.yml`; the tests on Python 3.11 / 3.12 / 3.13 (coverage in the run summary on 3.12); the MySQL
  smoke test; then the Docker image (amd64 + arm64), pushed to `ghcr.io/<owner>/<repo>` from `main` and `v*` tags;
- `sourcemod.yml`: compiles the plugins with SourceMod 1.12 (a warning fails the build) and keeps the `.smx` files as an
  artifact.

Dependabot (`.github/dependabot.yml`) opens one weekly pull request for the actions and one for `requirements-dev.txt`.

GitHub does not block merging a pull request whose checks failed on this repository (a private repository needs GitHub
Pro for branch protection), so look at the checks before merging.

Schema changes: `schema.sql` can only create tables. Change an existing table with a numbered file in `migrations/`
(`001_add_column.sql`), applied once in name order and recorded in `pulsestats_schema_migrations`.

Layout: `pulsestats/` the daemon (`core/` config, database, repository, TCP server · `api/game/` the requests ·
`server/` · `entity/` · `event/` · `player/` · `period/` · `resolvers/` the rule engine · `utils/`) · `schema.sql` and
`migrations/` · `games/` packs · `tools/` import, clone, smoke test · `tests/` · `sourcemod/` the plugins ·
`pulsestats_images/` flags, weapons and hitgroup pictures for the website, served under `/api/images/` (not part of
the Docker image: `docker-compose.yml` mounts it).
