# Bug index (original -> fix)

Structure note: entity/event managers are PER SERVER like your original (`server.entity_manager`,
`server.event_manager`). Built-in events and `event_override_name` are new behaviour, see README.

Files are named as in your original project. "(new)" = file did not exist.

## Could not import / parse
| File | Problem | Fix |
|---|---|---|
| server/ServerConfig.py | `__init__` without `:` and body (SyntaxError) | rewritten (ServerConfig + ServerConfigDefinition) |
| server/ServerManager.py | empty `manage_server_config_registry`; `set_server_config(id)` missing `self` | implemented |
| resolvers/ContextResolver.py | `if` without body; module-level `ContextResolver()` without args | finished, no code at import |
| test_value_resolver.py | `left = ` / `condition = ` | replaced by tests/test_value_resolver.py |
| StatManager.py, Stat.py, Globals.py, EventParser.py, Constants.py | empty/unused stubs | removed (Constants.py now has the shared enums) |
| event/EventAction.py | non-default dataclass field after a default one (TypeError at import); `Operation` name clash | removed (operations are `Constants.Operation`) |
| event/Event.py | `from time import time` + `time.time()` -> AttributeError at import; default arg evaluated once | timestamps set per event |
| entity/EntityManager.py <-> info/stat | circular import via `ValueType` | `Constants.ValueType` |
| all | three import roots (`src2.pulsestats`, `resolvers`, `pulsestats`) | one root: `pulsestats` |
| __main__.py | `run()` at import time | `main()` + `__main__` guard |

## Crashed at first use
| File | Problem | Fix |
|---|---|---|
| utils/container.py, Entity.py | `Container` lacked keys/values/items; `Container[str, X] = Container()` typo | plain dicts |
| Entity/EntityType/definitions | `set_attr()` used `__setattr__` (returns None) -> always False | `update()` with a field whitelist + validate-then-apply |
| EntityType | `add_or_modify_*` never created anything; `self.infos.get("info_key")` literal | fixed |
| EntityType/Entity | definitions only imported under TYPE_CHECKING but instantiated | normal imports (no cycle) |
| Entity | `get_stat_value` defined twice (2nd was get_info_value); `add_info` used `info.stat_key`; `__getattr__` raised ValueError/recursed | fixed/removed |
| EntityManager | `entity_types`/`entities_types` typos; iterating dict keys; `add_entity_type` overwrote the type it just updated; early return skipped player type + definitions; fake id never saved | rewritten, built-in types persisted |
| info manager | `pulseinfos_handler`, `pulseinfos_{name}_infos`, `_definitions_fetched`, `add_entity_info` | fixed |
| stat/info managers | `self.get_entity_type_by_code` on the wrong object; `self.logger.stat` | fixed, registry now persists and returns ids |
| EventManager | `get_data_by_db`; tuple rows used as dicts; events never loaded (`_servers_fetched` is False while servers are constructed); `manage_event_registry` arity; `entity_type.add_event` missing | per-server manager, loaded explicitly by `server.load()` after construction |
| Player/PlayerManager | `add_stat` signature + `EntityStat(...)` arity; `get_player_by_uniqueid`; stray `"` in SQL f-string; tuples passed as `**info` | rewritten (PlayerSession) |
| common.validate_data | validator called for ABSENT optional keys; raising validator leaked | fixed |
| Request.py | push/get/trigger returned None (client waits forever); handler signatures wrong; never registered in RequestManager | implemented + registered |
| ValueResolver | `look_for_operations(dict)`; undefined `val`/`value_sections`; `Operation("events")` raised; scalars not found | rewritten |
| Evaluator | `ast.parse(5)` for JSON numbers; `0`/False rejected as "empty"; no ternary/calls/lists/`is`; unbounded `**`; BoolOp fell through | fixed + guards |

## Logic / security
| File | Problem | Fix |
|---|---|---|
| utils/common `is_ip_in_cidr` | entry without `/` whitelisted everybody; `int("1.2.3.4")`; no IPv6 | `ipaddress` |
| StatsServer | reconnect race closed the NEW socket; no timeouts; bad packet -> silent drop; blocking handling; IPv6 peer crash | `Connection` objects, asyncio streams, timeouts |
| DatabaseHandler | one blocking connection on the event loop; no reconnect; tuples; `split(";")`; FK checks stayed off after a failure | pool + threads + dict rows + SQL splitter |
| PlayerManager | identified players by IP | removed (SteamID from the plugin) |
| API | negative request_id -> no id; leaked exception text | fixed |
| Config | FileNotFoundError uncaught, error code ignored, bare Exception | ConfigError + defaults + validation |
| config.json | root user + plaintext password | dedicated user placeholder, `PULSESTATS_DB_PASSWORD` env |

## Schema (schema.sql)
`DEFAULT SELECT ...` (invalid SQL, x2) · index on non-existent `player_id` in entity_infos · `stat_value VARCHAR(32)` sorted as text
· global `UNIQUE(unique_id)` with a `server_id` column · definitions referencing types by string · `server_id` kept on every schema table (per-server schemas) · cascade-delete of history
· case-insensitive keys · TIMESTAMP (2038) · plaintext tokens · no migrations · redundant index · `FOREIGN_KEY_CHECKS` wrapper.
Each is explained next to the statement.

---

# Merge pass (periods, sessions, settings in the database, Docker)

Fixes in the version you uploaded (it did not run: 47 of 85 tests failed):
* `Repository.upsert_entity_type`: 5 placeholders for 4 columns (left over from removing `target_key`); `EntityManager._ensure_builtin_types` still passed `target_key`.
* `EventManager`: `evaluate_rule(rule)` was called without its context argument, and `this` was set once for the whole event instead of per rule.
* `ServerConfig.to_context()` returned the flat dict, which broke every `config.section.key` expression; now `to_context()` is nested and `to_flat()` (used by the handshake) is flat.
* `schema.sql`: `CREATE TABLE pulsestats_player_sessions` had no `IF NOT EXISTS`, so the second start failed. `web_only = FALSE` filter now NULL-safe.
* `ServerManager` still called the removed `Entity.pin()`; tests for the removed eviction code were dropped.
* `tools/import_pack_to_defaults.py` passed `target_key` positionally into `EntityType`; `games/css.json` had `"1.0"` (a string) as a float default.
* The `target_key` column is gone from the schema (the code no longer uses it).

New: `pulsestats_settings` + environment bootstrap (no config.json), per-game `servers_config_defaults`, player sessions with AFK/spec
seconds, periods + period counters + awards (+ their defaults and clone SQL), built-in `player_disconnect` fields, Dockerfile,
compose file, `.dockerignore`, GitHub Actions CI, `tools/ci_db_smoke.py`, LF line endings (`.gitattributes`).
