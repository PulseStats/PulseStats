# Project layout

| Folder | What is in it |
|---|---|
| `pulsestats/` | The daemon (Python). |
| `pulsestats/core/` | Configuration, the database, the repository, the TCP server for game servers. |
| `pulsestats/api/game/` | The requests game servers send (register, push, get...). |
| `pulsestats/api/web/` | The web API (FastAPI) the website uses; `routes/` has one module per area. |
| `pulsestats/server/`, `entity/`, `event/`, `player/`, `period/`, `schedule/` | Servers, entities and stats, events, players and sessions, periods and awards, schedules. |
| `pulsestats/resolvers/` | The rule engine and the expression language. |
| `schema.sql`, `migrations/` | The database: the tables, and the numbered changes to them. |
| `games/` | The game packs (`css_default.json`, `css_zombie.json`, `css_ze.json`). |
| `web/` | The website and admin panel (React, TypeScript, Vite). See [The website's code](website-code.md). |
| `sourcemod/scripting/` | The SourceMod plugins; `include/` has the API other plugins use. |
| `pulsestats_images/` | Flags, hit groups and every game's weapon, map and class pictures (`games/<game>/`, from HLstatsX:CE) the website serves under `/api/images/`. |
| `tools/` | Pack import, defaults cloning, load test, docs publishing. |
| `tests/` | The test suite. See [Tests and CI](testing.md). |
| `docs/`, `mkdocs.yml` | This documentation. See [Writing the docs](docs.md). |
| `Dockerfile`, `docker-compose*.yml`, `install.sh`, `install.ps1` | The Docker installation. |
| `.github/workflows/` | CI. |

## Where to make a change

| You want to... | Look in |
|---|---|
| change what a game counts by default | its pack in `games/` |
| add an expression function or change how rules run | `pulsestats/resolvers/` |
| add an API route for the website | `pulsestats/api/web/routes/` |
| add a page to the website | `web/src/pages/` and `web/src/App.tsx` |
| send a new event from a game | the game plugin in `sourcemod/scripting/`, and declare it in the pack |
| add a setting | `pulsestats/core/Config.py` (`DEFAULTS` and `DESCRIPTIONS`) |
