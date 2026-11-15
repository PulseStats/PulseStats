# Web API + panel — TODO plan

Working plan for the website: the **web API** (`pulsestats/api/web/`, python/FastAPI, started as a task by
`core/PulseStatsHandler.py`) and the **panel UI** (`web/`, React + TypeScript + Vite).

Rules this plan follows:

* **Live data comes from the daemon objects**, not from the database: games from `handler.game_manager`, servers from
  `handler.server_manager` (`server.is_online`, `current_players_count`, `server.config`, `server.entity`), entity
  types / stat & info definitions from `server.entity_manager`, who is online from `server.player_manager`, open
  periods from `server.period_manager`. Only history and anything not held in memory is read from the database
  (players, leaderboards, sessions, closed periods, awards, raw events, chat).
* Every panel action is checked against a **permission** of the signed-in user's **role** (Administrator, Manager,
  Moderator, Viewer, …). Roles are rows, so an operator can make their own.
* The daemon's SQL convention is kept: the daemon's queries stay in `core/Repository.py`, the panel's own queries
  live in `api/web/repository.py` (`WebRepository`), nowhere else.
* No new python dependency: FastAPI/uvicorn are already in `requirements.txt`, password hashing and session tokens
  use `hashlib`/`secrets` from the standard library.

Legend: `[x]` done · `[~]` partially done · `[ ]` not started.

---

## Phase 1 — foundation (auth, users, roles)

* [x] `schema.sql`: `pulsestats_web_roles`, `pulsestats_web_users`, `pulsestats_web_sessions`, `pulsestats_web_audit`.
* [x] `Config.DEFAULTS["WebAPI"]` + descriptions (enabled, host, port, cors, session TTL, anonymous role,
      bootstrap admin) — so the panel can list/edit them like every other setting.
* [x] `api/web/permissions.py`: the permission catalog (grouped, with labels for the UI), `*` and `group.*`
      wildcards, the built-in roles.
* [x] `api/web/security.py`: PBKDF2-SHA256 password hashing + verification, session token generation/hashing,
      login throttle.
* [x] `api/web/repository.py`: `WebRepository` — roles, users, sessions, audit log, and the panel's read queries.
* [x] `api/web/dependencies.py`: handler/repository access, the signed-in user, `require("perm")`, server lookup.
* [x] `api/web/API.py`: app factory, CORS, error handling, `start_api(handler)` returning the asyncio task.
* [x] `PulseStatsHandler`: start the web API task in `start()`, cancel it in `shutdown()`.
* [x] Bootstrap: seed the built-in roles and, when there is no user yet, create the admin
      (`PULSESTATS_WEB_ADMIN_PASSWORD`, or a random password logged once).
* [x] Routes `auth`: login, logout, me, change password, sessions list/revoke.
* [x] Routes `users` + `roles`: CRUD, permission catalog, guards (no self-delete, no last-administrator lockout).
* [x] Audit log: every write route records who did what (`/api/audit`).

## Phase 2 — read API (daemon objects)

* [x] `api/web/serializers.py`: `Game`, `Server`, `EntityType`, stat/info definitions, `Entity`, `Player`, period,
      schedule → JSON, with `include_hidden` honouring the viewer's permission.
* [x] `GET /api/games` (+ `single_server` so the UI can jump straight to the server), `GET /api/games/{short_name}`.
* [x] `GET /api/servers`, `GET /api/servers/{id}` (live status, player count, current map, open periods, config).
* [x] `GET /api/servers/{id}/entity-types` and `/entity-types/{code}` (stat + info definitions, entity count).
* [x] `GET /api/servers/{id}/entity-types/{code}/entities` — paged, searchable, sortable by any stat (DB), cached
      daemon values win when an entity is in memory.
* [x] `GET /api/servers/{id}/entity-types/{code}/leaderboard` — the type's main stat by default.
* [x] `GET /api/servers/{id}/entities/{code}/{target_name}` — one entity with every stat/info, rank, derived stats.
* [x] `GET /api/servers/{id}/players` (paged/searchable), `/players/online` (daemon), `/players/{target_name}`
      (profile, sessions, names/IPs, awards, rank).
* [x] `GET /api/servers/{id}/periods`, `/periods/{id}` (counters, awards), `/awards`.
* [x] `GET /api/servers/{id}/events` (recent raw events + participants), `/event-types`.
* [x] `GET /api/servers/{id}/schedules`, `/config`, `GET /api/settings` (read side).
* [x] `GET /api/overview` — one dashboard payload (every game and server, totals, what the daemon is doing), and
      `GET /api/servers/{ref}/activity` (sessions/players per day) for the server page's chart data.

## Phase 3 — write/admin API

* [x] `PUT /api/settings` (restart note), `PUT /api/servers/{id}/config`.
* [x] Schedules CRUD (`/api/servers/{id}/schedules`).
* [x] Games CRUD, servers CRUD + `POST /api/servers/{id}/token` (generates the token, shows it once, stores the hash).
* [x] Players: privacy flags (`PATCH .../players/{name}/privacy`); deleting a player is the entity delete route.
* [x] Entities: edit a stat/info value (goes through `entity_manager.edit_values` so the daemon stays consistent),
      delete an entity.
* [ ] Definitions (entity types, stats, infos, event types) write routes — the pack/plugin path exists; the panel
      only reads them so far.
* [ ] Period types / award definitions write routes.
* [ ] Game pack import/export from the panel (`tools/import_pack_to_defaults.py` as an endpoint).

## Phase 4 — panel UI (`web/`)

* [x] Vite + React + TypeScript project, `web/README.md`.
* [x] API client (session cookie, errors, typed responses), auth context, permission-aware rendering (`<Can>`).
* [x] Layout: sidebar, server switcher, theme (light/dark), login page.
* [x] Pages: dashboard, games (one server → jump straight to it), server overview, entity types browser,
      entity detail, leaderboards, players + player profile, periods/awards, events, schedules, settings,
      users, roles, audit.
* [ ] Charts for the dashboard and player profiles (`/activity` already returns the data).
* [ ] Public (unauthenticated) stats pages polish: game/server landing, top lists, player search.
* [ ] i18n and the images in `pulsestats_images/` (flags, weapon icons) wired into the UI.

## Phase 5 — quality

* [x] `tests/test_web_api.py`: permissions, auth flow, users/roles guards, the read routes against
      `MemoryRepository`.
* [x] Drop the `pulsestats/api/web` exclusion from `pyproject.toml` (ruff + coverage) now that it is written.
* [x] `README.md`: a "Web API and panel" section (endpoints, roles, settings) + the `WebAPI.*` settings table.
* [x] CI: a `panel` job that type-checks and builds `web/` (the web API tests run in the existing `test` job).
* [ ] Run the web API's own tests against a real MySQL in the `mysql-integration` job (today only the daemon's
      schema and flow are covered there, the panel's four tables are not).
* [ ] Rate limiting on the public read routes, and an API-key auth for scripts/bots.

---

## What is left, shortest path first

1. Definitions write routes + their panel screens (entity types, stats, infos, event types): the daemon already
   validates everything through `EntityManager`/`EventManager`, so the routes are thin wrappers over
   `manage_*_registry`. Today the panel reads the schema and a pack/plugin writes it.
2. Period types and award definitions write routes (same shape as the schedules routes).
3. Charts in the panel, and the public pages' polish (game/server landing, player search, the images in
   `pulsestats_images/`).
4. API keys for scripts and bots, and a rate limit on the public read routes.

## Notes for whoever continues

* The API never touches the database for something the daemon already has in memory: when you add a route, look
  for the manager first (`server.entity_manager.get_entity_type(code=...)`, `period_manager.open`, …).
* Writing a stat value from the panel must go through `server.entity_manager.edit_values(...)`; writing it with SQL
  would be overwritten by the next flush.
* `handler.repository` methods are synchronous: call them with `await asyncio.to_thread(...)` (the
  `run_db` helper in `dependencies.py` does it).
* A server that is offline still answers: its definitions and entities are loaded, only `is_online`,
  `current_players_count` and the online player list are empty.
