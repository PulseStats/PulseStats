# Schedules

!!! abstract "In short"
    - **Schedules** are maintenance jobs that run on their own: delete players inactive for a month, reset stats for a new season, clear per-map totals.


`pulsestats_schedules` is periodic entity maintenance an operator sets up as rows (insert/edit them directly,
there is no pack or protocol support for them yet, the same way games and servers are managed today).
`ScheduleManager.run_due()` checks every `ScheduleCheckIntervalSeconds` (default 300) whether a schedule's own
`interval_hours` has elapsed since its `last_run_at`, and runs it if so:

| `action` | What it does |
|---|---|
| `delete_entities` | Deletes entities of `entity_type` not touched (`pulsestats_entities.updated_at`, or `created_at` if it was never touched) for more than `older_than_days` (default 28). A candidate that is online (a player), has unflushed changes, or is held by an open period (its scope, a participant, a counter of this week) is left for a later run, like the panel's delete of one entity; the rest is deleted while no flush runs. |
| `reset_stats` | Sets `stat_keys` (every resettable, non-derived stat of the type when `NULL`) of `target_name` (every entity of the type when `NULL`) back to their `value_config.initial`. The database is always reset directly; a cached entity (an online player, a resident weapon) also gets its in-memory value set so the daemon does not keep showing the old one until its next unrelated change. |
| `reset_breakdowns` | Deletes the [breakdown](periods-and-awards.md#a-players-stats-on-each-map-breakdown) totals of `target_name` (every entity of the type when `NULL`). The type decides which side it is on: a type that **keeps** a breakdown (the `map`) is the scope, so resetting `ze_x` clears what every player did there; any other type is the player side, so resetting a player clears their totals on every map. `reset_stats` cannot reach these — they are a separate table, filled when a period closes, and nothing cleans them. What the periods still open have counted for the entity goes too, so the next close cannot add it back; the entity stays somebody who **played** in them, so a map still open when the reset runs counts as one played with no stats under it. |

```sql
INSERT INTO pulsestats_schedules (server_id, name, entity_type, action, older_than_days, interval_hours)
VALUES (1, 'drop stale weapons', 'weapon', 'delete_entities', 28, 24);

INSERT INTO pulsestats_schedules (server_id, name, entity_type, action, stat_keys, interval_hours)
VALUES (1, 'weekly skill reset', 'player', 'reset_stats', '["skill"]', 168);
```

**Once, now, without a schedule**: `POST /api/servers/{ref}/schedules/action` with a schedule's fields and no
name or interval - `{"entity_type": "player", "action": "reset_stats", "target_name": "<steamid>", "stat_keys":
["kills"]}` - runs that action right away, with the code and the lock a schedule uses, and answers how many rows it
touched (`affected`). What a schedule would silently skip is an error here: a type, a stat, or an entity this server
does not have is a 404 or a 400, and `delete_entities` still needs `older_than_days` of at least 1. It needs
`schedules.manage` and is audited as `schedule.action`. In the panel it is the Schedules page's **Run an action** tab,
and each schedule's **Run once** button (its action now, whether it is due or not; its own `last_run_at` is not
moved).
