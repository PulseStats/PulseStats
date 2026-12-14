# Countdowns

!!! abstract "In short"
    - **Countdowns** show on a server's page what it is counting down to: the next reset, the end of the week, a date you set.


`pulsestats_countdowns` is "what is this server counting down to", shown on its overview page and managed from
the panel's **Countdowns** tab (`countdowns.view` to read, `countdowns.manage` to edit; reading is public, the
way the rest of the stats are).

**New countdown** (or a countdown's **Edit**) opens a form in a dialog, and beside it the card as it will look,
updated while you type: the clock of a date, the next run of a schedule, the period it reads, the thing it is about.

Nothing fires when a countdown reaches zero and **no deadline is ever stored**: a countdown is a *reading* of
something that already has one, resolved on every request by `pulsestats/api/web/countdowns.py`. A stored
deadline would be a copy of the schedule's `last_run_at` or the open period's `started_at`, and it would be
wrong the moment that schedule ran.

| `source` | Counts down to | Needs |
|---|---|---|
| `schedule` | The next run of a [schedule](schedules.md#schedules): its `last_run_at` + `interval_hours`. One that never ran reads as **due** — it runs at the next check — and one that was switched off or deleted has nothing to count. | `schedule_id` |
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
