# Periods and awards in detail

!!! abstract "In short"
    - A **period** is a window stats are also counted in: a round, a map, a day, a week. Each has its own rankings, and **awards** are given when it ends.
    - The shipped packs already define map, day and week periods with awards. Read this to add your own (a monthly season, a weekend event).


A **period** is a time window of a server. What opens and closes it is data (`pulsestats_period_types`), so the daemon
never needs to know what a map is:

| kind | definition | level | scope |
|---|---|---|---|
| `round` | `open_event = 'round_start'`, `close_event = 'round_end'`, `scope_role = 'map'` | 5 | the map entity of the event |
| `map` | `open_event = 'map_start'`, `close_event = 'map_end'`, `scope_role = 'map'` | 10 | the map entity of the event |
| `event` | `open_event = 'event_start'`, `close_event = 'event_end'` | 20 | none |
| `round` only during an `event` | the `round` row above plus `requires_kind = 'event'` | none | none |
| `day` | `interval_days = 1` | 30 | none: calendar days, 00:00 UTC |
| `week` | `interval_days = 7` | 40 | none: ISO weeks, Monday 00:00 UTC |

A period does **not** need an entity: a daily or weekly period, or an event period without `scope_role`, has none.

## A period type that only runs during another (`requires_kind`)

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

## Stat pauses: periods nothing counts in

The panel's **Stat pauses** page (under Periods, `periods.manage`) picks periods in which no stat counts. A pause is:

| field | what it picks |
|---|---|
| **Period** | a period type of the server: a round, a map, an event, a day, a week, any kind it counts in |
| **Entity** (optional) | only the periods about that entity, for a type with a `scope_role`: the map periods of `ze_mako_reactor` |
| **Dates** (optional, UTC) | only the periods that start on those days. A fixed window (a day, a week) is in them when it overlaps them, so one day of a week pauses that whole week. Both empty: forever |
| **Only when** (optional) | an expression, read like a stat rule's (`event.*`, the event's roles, `server.*`, `config.*`, `now`): only the events it is true for are held |

Examples: *Map* + `ze_mako_reactor` (every time it is played); *Day* from 2026-12-25 to 2026-12-25 (Christmas);
*Week* with one day of the week; *Round* + a map's name (its rounds only); *Map* with no entity and a date range (every
map of an event weekend); *Map* + `ze_mako_reactor` + only when `event.weapon == "knife"` (its knife kills only);
*Day* with no dates + only when `server.players < 10` (nothing counts on a near-empty server, every day).

- While a period a pause matches is open, every event is processed like one of the
  [ranking pause](../game-servers/configuration.md): state only. Its infos follow the game (the current map, the
  teams) and its listeners run, but no stat rule, no stat a listener sets, no plugin `push entity_stat`, no row in the
  event log, and the sessions add no seconds. `server.counting.paused` is true, `.reason` is `stat_pause` and `.pause_name` its name: the shipped packs say it
  in chat at every round start, as they do for an event's pause, the warmup and MinPlayers.
- **The periods go on.** The paused map opens and closes as always (with no counters, so no awards), the rounds inside
  it open and close, and the pause ends with its period: the next map counts. The event that opens a paused period
  (its `map_start`) is held too, and so are the `period_start`, `period_end` and `award_given` of the paused period
  itself; those of the other periods (the day a paused map is played in) are not.
- **A map paused in the middle gives no awards**, whether the pause ends before the map does or not. What was counted
  outside the pause is kept. The same goes for its rounds. A day, a week, or an event of several maps still gives
  its own awards, on what counted.
- A disconnect still counts the seconds played before the pause (they leave the paused time out).
- **A pause that follows what is played.** The config key `PauseStatsWhen` is an expression on what a period is about:
  `scope.type == 'map' and scope.infos.category == 'MG'` pauses every MG map, the ones added later too. It reads `scope`
  (`type`, `target_name`, `name`, `infos`) and `kind`, and holds like a pause without an "Only when". A pack can ship it
  (`css_ze` does), a server overrides it on its *Configuration* page, and an empty one pauses nothing.
- A pause added for the period open right now holds at once; deleting or turning one off counts again from then on.
  What a pause did not count is not counted back.
- **A condition decides event by event.** With *Only when*, the events it is false for count as usual, and the sessions
  keep adding seconds (there is no event to read it on). A condition only reads: it cannot call the server's
  functions (`entity_manager.set_entity_stat`), and one that fails to evaluate holds nothing (the daemon logs it).
- A pause whose period type is deleted or turned off, or that names an entity on a type about none, holds nothing,
  and the page says why.

## Super and sub periods

Periods nest by `level` (higher = wider). When a period opens, its **super period** (`pulsestats_periods.parent_id`) is
the open period of the nearest higher level. With the table above, a day is a sub-period of its week, a ZE event of the
day it started in, a map of the running event, or of the day when no event is running, and a round of its map.

- The super is chosen once, when the period opens: a map that started before midnight stays a sub-period of the day it
  started in, and a map that was already running when an event started is not part of that event.
- Wider periods open first (the week before the day), so a period always finds its super.
- Two open types on the same level: the newest one is the super. A type without a level (`NULL`) is never nested.
- A round is finer than its map but is a **part** of it: an event-driven type below another event-driven type with the
  same `scope_role`. What happens between a `round_end` and the next `round_start` is in the map and in no round, so
  where PulseStats wants "the finest period" (the in-game `get period` without a `kind`, the trend of a listing, the
  overview's last day, the charts, the awards by period, where a stat change happened) it takes the map, and the round
  only when nothing else is there.

## What a period keeps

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

### Which stats a period keeps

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
                  "events": {"player_disconnect": {"increment": "event.session_time"}}}}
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

## A player's stats on each map (`breakdown`)

"Player A has played `ze_boatescape` 10 times, player B 15" is a question about one player **and** one map, and
neither entity can answer it: a player's stats are their whole history, a map's are everybody's. The answer is
already being counted - a `map` period is scoped to the map, and it keeps what every player changed while it was
open - but per *period*, and `PeriodCleanupTimeDays` deletes those rows after 90 days. So a type can ask for the
totals to be kept:

```json
{"code": "map", "display_name": "Maps", "data": {"auto_create": true, "breakdown": {"period": "map"}}}
```

- When a period of that kind closes, each of its players' counters is **added** to their total on the period's
  scope entity (`pulsestats_breakdown_stats`), with one more period played and the seconds they were
  playing in it (`pulsestats_breakdown_players`). It happens in the same transaction as the close, and only on
  the first one: a close written again after a lost commit does not count the map twice.
- Every stat that adds up is kept - kills, infections, damage, the time on each team - and the breakdown adds two
  of its own: `periods` (**times played**: the periods of that map they were in - online when it started, joined
  while it ran, or changed by an event; not a map that never had `MinPlayers`, as for the map's own *Times played*) and `seconds` (**time played**: how long they were playing during
  them, not AFK and not spectating), plus when they last played it. A derived stat is not broken down: its formula reads the player's whole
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
- **The play time stats are not columns of it**: a duration only `player_disconnect` adds to (`playtime`,
  `active_playtime`) is the length of a whole visit, which can span many maps, and all of it would go to the map
  the player left on. The breakdown's own **time played** is the active time on that map.
- Nothing cleans these totals, so the way to clear them is the `reset_breakdowns`
  [schedule](schedules.md#schedules): a player's on every map, or every player's on one map.
- Only the named kind counts. `games/css_default.json` scopes its rounds to the map too, and counting both would
  count every kill twice.
- The daemon does not know what a map is here either: any type a period is scoped to can keep one. Admin `edit`
  corrections are not counted, as they are not counted in periods.
- **Only the stats the periods keep are broken down** ([which stats a period keeps](#which-stats-a-period-keeps)): the totals are rolled up from the period
  counters, so a stat with `period_tracked: false`, or an unflagged one that is neither main nor ranked, has
  no per-map total either. A stat worth following per map is opted in with `"period_tracked": true`.
- **What happens to a map while another one is played** (a nomination) is no part of that period: name its events,
  `{"breakdown": {"period": "map", "events": ["map_nominated", "map_unnominated"]}}`, and what they do to a player's
  stats counts for the map that takes part in them, at once. Only for a stat with `period_tracked: false`: one the
  periods keep is in the played map's counters already.

Every shipped pack has it on `map`. A database from before it existed gets it from `migrations/008_player_breakdowns.sql`:
the two tables, `breakdown` set on every server's `map` type that has a scoped `map` period (once, like the
country flags of 007), and the map periods that still have their details (the last `PeriodCleanupTimeDays`) counted
in, so the players do not start from zero.

The answers: a player's profile has a tab per breakdown (one row per map, every column sortable) and their
favourite map ([favourites](stat-presentation.md#what-a-stat-is-about-category-and-the-favourites-it-answers)); a map's page has a
**Players** tab ranking everybody who played it by any column; the web API serves both
(`.../players/{id}/breakdowns/{type}`, `.../entities/{type}/{name}/players`), and `get entity` with
`"breakdown": "map"` gives a game plugin what a player did on the map being played.

### By event: a player's stats against each boss (`{"events": true}`)

A boss is not somewhere a period can be scoped to: two of them can be fought at once, and what a player does
between a boss's `boss_start` and its death is not all about that boss. What **is** about one boss is what the
events it takes part in do. So a type can keep its breakdown by event instead (#776):

```json
{"code": "boss", "display_name": "Bosses", "data": {"auto_create": true, "breakdown": {"events": true}}}
```

- Every change an event makes to a player's stat that adds up is added to that player's total against **each
  entity of the event whose type keeps one**: a `boss_damage` adds the damage and the hits to the attacker's
  totals against that boss, a `boss_fight_end` the fight and the points, a `boss_kill` the death, and a
  `boss_dead` the points and the `bosses_beaten` its humans team's loop gives every human. The changes a rule
  makes with `entity_manager.set_entity_stat` count, like the rule's own.
- Two bosses fought at once stay apart: each event names its own.
- They are written by the next flush, with the stats they add up, rather than when a period closes.
- There are no periods to count, so this breakdown has no **times played** or **time played**: its columns are the
  player stats, and a ranking or a favourite cannot be scored by `periods` or `seconds`. A boss's Players tab
  opens on the players' main stat instead (the points gained against it).
- Everything else is the same: a boss's page has a **Players** tab and its rankings (`links` with
  `"source": "breakdown"`), a player's profile a **Bosses** section, a derived stat is computed per boss, and the
  `reset_breakdowns` schedule clears them. A favourite boss needs a `score` (`{"boss_damage": 1}`).

`games/css_ze.json` keeps one on its bosses ([Zombie Escape](../game-servers/zombie-escape.md)).

## Awards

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
- **Searching what was given.** `GET .../awards` (the website's *Search every award*) narrows `pulsestats_awards` by award (its key, or text in its name, turned into keys from the definitions the daemon holds), period kind or one period (`period_id`), the map it was won on (`scope`), what won it (`entity_type`, and `target` for one winner exactly), placing and dates, newest or oldest first or by value. `GET .../awards/leaders` counts the same search per winner - golds, silvers, bronzes - which is the *Leaders* medal table. Both are one query with the filters in its WHERE (`WebRepository._award_filter`), over the indexes the table already has (`uq_award_rank` leads with `period_id`, `idx_awards_entity`), so no migration was needed. See [the web API](../reference/web-api.md).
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
    ([Player sessions](player-sessions.md#player-sessions)); the periods count the players who come back as before.
  - A daemon that stops does not mark its servers offline for this: the periods are resumed by the next start. If a
    game server never reconnects to the new daemon, its event periods are closed one grace after the daemon started,
    ended at that start (the daemon does not know when the game server went away while it was down).
  - A server that comes back after the grace has lost its map period: the next `map_start` opens a new one.
- **A game plugin loaded in the middle of a map** (`sm plugins reload pulsestats_zombie`, an update) does not push
  `map_start`: SourceMod calls its `OnMapStart` all the same, and pushing it closed the running map period, with its
  awards given out on half a map, and opened a second one. The map period goes on until the map's `map_end`.
- **A startup map left at once opens no period.** A server that starts on one map and changes to another a second
  later used to record a map period of 0 seconds with nobody in it (and its round, and one more `played`) on every
  restart. `pulsestats_core` holds its events for `sm_pulsestats_start_hold` seconds at a server start and drops
  them if the map changes within them; otherwise they are sent with their own times, so the period starts when the
  map did ([A server start](../game-servers/configuration.md#a-server-start)).
- Period types and award definitions are read at startup, and the panel can change them while the daemon runs
  (`POST/PUT/DELETE .../period-types` and `.../award-definitions`, below): the write replaces the period
  manager's live copy in the same request, so the next period that opens or closes uses the new definition
  without a restart. A period that is open right now keeps running under the definition it opened with — a
  window is the thing its counters were collected in.
- A database from before levels existed: `migrations/002_period_nesting.sql` adds the columns at the next start (and
  gives the existing awards their `value_config`), then re-import the pack and run `tools/clone_defaults.sql` to give
  the server's period types the pack's levels (a level the server set itself is kept).

## Period events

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
- `period_end`: `period_active_seconds` (how long its players were playing in it, all of them together, not AFK and not
  spectating; `0` for a kind no [breakdown](#a-players-stats-on-each-map-breakdown) is kept of), `period_participants`, `period_players`, `period_awards` (ranks given), `period_replaced` (closed by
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

The shipped packs (not the zombie ones) give the winner of an award skill points this way: `skill.award_given` on
the server's Configuration page, 10 by default. The awards for doing
badly - most deaths, suicides or team kills, and the most of an action that costs skill - are given too, but pay nothing:
the rule's condition leaves their `award_key` out.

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
