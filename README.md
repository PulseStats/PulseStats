# PulseStats

Real-time player statistics for Source engine servers. A game server (SourceMod plugin) sends events over TCP/JSON;
PulseStats turns them into stats, rankings, sessions and awards, stored in MySQL.

## Run it

```bash
cp .env.example .env            # set the two passwords
docker compose up --build       # MySQL + the daemon (listens on 27132)
```
Without Docker: `pip install -r requirements.txt`, export the `PULSESTATS_DB_*` variables below, then `python -m pulsestats`.
Run it from the folder that contains `pulsestats/` and `schema.sql`.

## Configuration: environment + database, no config file

| Where | What |
|---|---|
| **Environment** (needed before the database is reachable) | `PULSESTATS_DB_HOST` `_PORT` `_USER` `_PASSWORD` `_NAME` `_POOL_SIZE`, optional `PULSESTATS_SCHEMA`, `PULSESTATS_MIGRATIONS`, `PULSESTATS_LOG_LEVEL` |
| **Table `pulsestats_settings`** | everything else: `PulseStats.host/port/WhitelistedIPs/FlushIntervalSeconds/...`, `Logging.*`, `CleanupTimeDays`, `ServerConfig_Default.*`. Missing defaults are inserted on the first start so your panel can list and edit them. Read at startup. |
| **`PULSESTATS__Section__key`** | forces one setting from the environment (wins over the database), e.g. `PULSESTATS__PulseStats__host=0.0.0.0` (the Docker image sets it) |
| **Table `pulsestats_servers_config`** | per-server values (`css_zescape.human_damage_points` ...), exposed to rules as `config.css_zescape.human_damage_points`. Layers: server rows > `ServerConfig_Default.*` > defaults a plugin registers. |

## Defaults per game (templates a new server is cloned from)

`*_defaults` tables (entity types, infos, stats, events + roles, period types, award definitions, server config) are keyed by
`game_id`. `tools/import_pack_to_defaults.py` validates a pack file and imports it once; `tools/clone_defaults.sql` copies a
game's defaults into one server (edit the two `SET` lines). Running the clone again only adds what is missing.
`python tools/import_pack_to_defaults.py --pack games/css.json --game css --dry-run` first.

## Sessions, periods and awards

* **Sessions** (`pulsestats_player_sessions`): a row per connection (live view = rows with `disconnected_at IS NULL`).
  The plugin pushes `{"type":"player","action":"state","player":{"unique_id":"...","state":"afk"}}` (`active` / `afk` / `spec`);
  the daemon adds up the seconds. `player_disconnect` carries `playtime` (active only), `session_time`, `afk_time`, `spec_time`.
  A heartbeat keeps `last_seen` fresh; after a crash open sessions are closed at it.
* **Period types** (`pulsestats_period_types`): data that says what a period is. `kind='map'`, `open_event='map_start'`,
  `close_event='map_end'`, `scope_role='map'` (the map entity), or `interval_days=7` for fixed windows. The daemon never needs
  to know what a map is.
* **Award definitions** (`pulsestats_award_definitions`): an expression over stat keys evaluated on the period's counters
  (`infections * 2 + damage_total // 1000`), `top_n`, `min_value`, `sort_order`. `scope_target = 'ze_mako_reactor'` makes the
  award apply to that map only and replace the global one with the same key.
* While a period is open, changes of the stats an award uses are also counted per period (`pulsestats_period_stats`). When it
  closes, the awards are written to `pulsestats_awards` and the period gets its `ended_at` and a `data` summary. Open periods
  survive a restart; a missed close event is handled by the next open event.

```sql
INSERT INTO pulsestats_period_types (server_id, kind, display_name, open_event, close_event, scope_role)
VALUES (1, 'map', 'Map session', 'map_start', 'map_end', 'map');
INSERT INTO pulsestats_award_definitions (server_id, period_kind, award_key, display_name, entity_type_id, value_expression, top_n)
VALUES (1, 'map', 'best_infector', 'Best infector',
        (SELECT id FROM pulsestats_entity_types WHERE server_id = 1 AND code = 'player'), 'infections', 3);
```
(`map_start` / `map_end` are normal events with a `map` role; they must be registered like any event.)

## Tests and CI

* `python -m unittest discover -s tests -t .`: unit + end-to-end tests (real TCP server, in-memory database).
* `tools/ci_db_smoke.py`: the same flow against a real MySQL (schema twice, defaults import, clone, daemon, restart).
* `.github/workflows/ci.yml`: tests on Python 3.11-3.13, the MySQL smoke test, then the Docker image is built for
  amd64+arm64 and pushed to `ghcr.io/<owner>/<repo>` on main and `v*` tags. Add a badge:
  `![CI](https://github.com/<owner>/<repo>/actions/workflows/ci.yml/badge.svg)`

## Layout

`pulsestats/` core (config, repository, TCP server), `api/`, `server/`, `entity/`, `event/`, `player/`, `period/`, `resolvers/`,
`utils/` · `schema.sql` + `migrations/` · `games/` seed pack files · `tools/` import/clone/smoke · `tests/` ·
`Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml` · `pulsestats_images/` (not part of the image).
