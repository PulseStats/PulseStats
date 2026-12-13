# Web API

!!! abstract "In short"
    - The HTTP API behind the website. Everything the website shows is available here, for your own tools, bots or website.
    - Every PulseStats serves its interactive documentation at **`/docs`** (for example `http://localhost:8080/docs`), which is the most precise reference.


The daemon serves the website's API itself (`pulsestats/api/web/`, FastAPI), as one more background task in its own
event loop. That is on purpose: a route can read the **live** managers — `game_manager`, `server_manager`,
`server.entity_manager`, `server.player_manager`, `server.period_manager` — instead of reading a database that is
always one flush behind. Only history is queried: players, leaderboards, sessions, closed periods, awards, events.

The panel that consumes it lives in [`web/`](../contributing/website-code.md) (React + TypeScript + Vite) and has its own README; [the website section](../website/index.md) is the tour of it.

```bash
# the API comes up with the daemon, on WebAPI.host:WebAPI.port
python -m pulsestats
# -> Web API listening on http://127.0.0.1:5000 (docs at /docs)
```

`http://127.0.0.1:5000/docs` documents every route, parameter and response. Turn the API off with
`WebAPI.Enabled = false`; the `WebAPI.*` settings (host, port, CORS origins, session lifetime, page sizes, the
anonymous role) are rows in `pulsestats_settings` like everything else.

## What the API serves

| | |
|---|---|
| `GET /api/overview`, `/api/games`, `/api/games/{ref}` | the dashboard and the games, each with its servers. A game with exactly one visible server reports it as `single_server`, and the panel links straight to the server instead of a list of one. The overview's totals read from the database (players tracked, new players, the last day's sessions, playtime and highlights) are kept for 30 seconds; who and what is online is live |
| `GET /api/servers`, `/api/servers/{ref}` | live status, player count, current map, open periods, every entity type, event types, totals (`{ref}` is a `short_name` or an id) |
| `GET /api/servers/{ref}/entity-types[/{code}]` | the server's schema: types, stat and info definitions, entity counts |
| `.../entity-types/{code}/entities`, `.../leaderboard` | paged, searchable, with `columns`: the order of their stats, infos and (players) own columns, as `data.ranking_columns` chose or the defaults - the players listing answers it too, and `PATCH .../entity-types/{code}` with `ranking_columns` (`[]` for the defaults) changes it, and with `ranking_bars` (`{}` for none) draws a column with a progress bar: each row then carries `bars` (column -> its percentage, null when it cannot be counted) and the payload `bars` (column -> how it is drawn), on the players listing and its days too ([How stats are presented](../guides/stat-presentation.md)); they are sortable by any stored stat; the leaderboard takes `?stat=` (any stat, a computed one too) and `?order=asc` for the lowest first; without `?stat=` it uses the stat the daemon itself ranks by (the server's `main_player_stat` for players, then the type's own `main_stat`, then `is_main`), the same list as `!top` in game. Every row also carries the type's `infos`, each with the value *and* the name to print for it — which is what makes a listing of chat messages read "Alice / hello everyone" rather than a SteamID and an id. `?search=` covers those infos and the **names** of the entities they point at, and `?info=player&info_value=<steamid>` is "only the ones this player sent". `?text=` searches the type's own text infos and nothing else - a chat message's words, never the name of who sent it, which on a history narrowed to one player would match every row - case-insensitively and taken literally (`%` and `_` are characters, not wildcards), read as `?text_match=contains` (the phrase anywhere, the default), `words` (every word, in any order, at most 8) or `exact` (the whole message); `?created_since=`/`?created_before=` are its date range and `?order=asc` reads it oldest first. `?period=<id>` is that range taken from a period: only what was created while it was open (an open one runs until now), intersected with any `created_*` sent with it, and answered as `period`. It is how the panel shows the chat of one map, one day or one week: the advanced search of a log offers the period kinds and their periods, and a period's page links to each log during it. A country also carries its `players_count` and its players' stats combined (`players_stats`), and `?players_stat=` ranks the countries by one of them - by the server's main player stat when nothing is chosen, answered as `players_sorted_by`. `?players_how=average` (the default) ranks by what one member holds on average and `total` by all of it added up, answered as `players_sorted_how`; a type's own default is `PATCH .../entity-types/{code}` with `group_ranking`: `{"stat": "<member stat>" | null, "how": "average" | "total"}` (`{}` back to the average of the main stat), shown as `players_main_stat` and `players_ranking_how` on the type. See "And what those people did together" |
| `GET /api/servers/{ref}/best` | the server page's "best of" card in one request: for each type the viewer may read, the first row of its leaderboard (players without bots), or for a group (a country, a clan) the first row of its listing ranked by its players' stat, on average or in total as the type says (the `unit` then reads "average Skill"). Each item has `code`, `display_name`, `is_player`, `target_name`, `name`, `image`, `value` and `unit`; kept for 60 seconds |
| `.../entities/{code}/{target_name}` | one entity of any type — player, map, weapon, team, country, boss, the server itself — with every stat (derived ones computed), every info and its rank. `tiles` is what its page leads with, in order, `{kind, key}` each: the type's `data.overview_tiles` or the defaults. A player's profile has it too, and `PATCH .../entity-types/{code}` with `overview_tiles` (`[]` for the defaults) changes it ([How stats are presented](../guides/stat-presentation.md)) |
| `.../players`, `.../players/online`, `.../players/{id}` | players from the database, ranked by the server's own stat (`?sort=stat`) with the type's main stats and their picture on every row; who is online **from the daemon** (state and session seconds included, bots only when `IncludeBotsPlayers` counts them, so the list and `players_online` are the same answer, the `scoreboard` columns the pack chose and each row's values for them - see "The online scoreboard's columns" -, each row's `score` and `deaths` - their `current_score` and `current_deaths` infos, the line the game's own scoreboard shows them on - and the `country` they are from, the code that draws a flag with the country's full name to label it, which the daemon looked up from their address on the connect - plus the `team` each player is on and a `teams` list when the pack has teams - the team's name, its `color` info, its `current_score` and its `order` info: 1 is the first side of the game, 2 the second (CT then T, Humans then Zombies) and 0 is not a side, so the sides come first in that order and everything else follows in pack order), and a profile with playtime, names, IPs, sessions and awards. A profile also carries `steam_ids` — the same account as `STEAM_1:Y:Z`, `[U:1:N]` and the bare account id, derived from the SteamID64 and null for a bot. `POST .../players/{id}/avatar` (needs `entities.manage`) fetches their Steam picture right now, cache and all ignored - what the daemon otherwise does by itself on a connect |
| `.../players/{id}/breakdowns/{code}` | a player's [breakdown](../guides/periods-and-awards.md#a-players-stats-on-each-map-breakdown) over a type that keeps one: one row per map they played with `periods` (times played), `seconds` (time played), `last_at` and `values` - their total there in every column of `columns` (the two counts, then every player stat that adds up; one they never moved there is absent). `favourite` is the map they played most. A profile lists the types that keep one in `breakdowns`, and adds each one's favourite to its `favourites` |
| A profile's `logs` | the log types that are **about** this player, one section of their page each: a chat history. A log is an entity type whose rows *are* the record (`data.is_log`) with an info naming the player who made one, so each entry is `{entity_type, display_name, info_key, image}` and the section is that type's own listing narrowed to them (`?info=<info_key>&info_value=<their id>`), with a search box (`?text=`) and an advanced search for how the words match, a date range and the order. Derived from the schema rather than from a list of codes, so a pack that logs commands or reports per player gets its section without the daemon or the panel knowing what it logs. Empty for a viewer without `entities.view`, which is the permission that reads the log itself |
| `.../players/{id}/favourites/{name}` | one of a player's [favourites](../guides/stat-presentation.md#what-a-stat-is-about-category-and-the-favourites-it-answers) in full: the winner, the whole `ranking` with each entry's `stats` (value and weight: what its score was made of), the `score` and its `score_columns` with their labels, the `source` (a category group or a breakdown) and the `others` they have. A profile's own `favourites` carry the ranking without the stats |
| `.../entities/{code}/{target_name}/players` | the other side: everybody who played this map, ranked by any column (`?sort=periods` by default, `seconds` or a stat key, `?order=`), paged, each row with all of its `values`. `hide_rank` / `hide_profile` keep a player out as on the leaderboards. An entity of a type that keeps a breakdown says so with `breakdown` in its payload |
| `.../entities/{code}/{target_name}/links`, `.../links/{key}` | the rankings one entity's page shows ([links](../guides/stat-presentation.md#rankings-on-an-entitys-page-links)): its own `data.links` then its type's, each worked out for it, as `items` - `display_name`, `source` (`stat`: the ranked type's leaderboard by `stat_key`, bots left out of players; `breakdown`: the map's own players by a column), `entity_type`, `stat` (its name and type), `order`, `limit`, `owned` (declared on the entity itself), `more` (there is more to see than these rows) and the rows (`position`, `target_name`, `name`, `image`, `online`, `value`). Whoever has none of it is not in a ranking of the most; a hidden profile or rank is left out as on the leaderboards, and a hidden stat or a type the viewer may not see is no block. The entity's own payload lists the same links (without rows) as `links`: each is a tab of its page, and `.../links/{key}` is that ranking whole, paged (`?limit=`, `?offset=`), with the same fields and `total` stopping at the last row that has any of it. `type_links` on the entity's payload is every ranking its type gives it with `hidden`; `PATCH .../entities/{code}/{target}` takes `links` (its own: `[]` none, `null` back to a pack's) and `hidden_links` (the keys of its type's it does not show), `PATCH .../entity-types/{code}` takes `links` (`null` back to the pack's) |
| `.../entities/{code}/{target_name}/daily` | what one entity gained day by day: one row per day with every stat that moved in it (`gained`) and what it stood at when the day closed (`total`), plus the window's `totals`. The days come from the pack's own one-day period type - a period type with `interval_days` of 1, whatever its kind is called - so `?kind=` can read the same answer over maps or weeks, and `?days=` is how far back to go. A day somebody played and gained nothing on is here with no stats; days they were away are not, because a month of zeroes reads as losing rather than as being elsewhere. A server whose pack declares no daily window answers with a null `daily_kind` and no days |
| `.../players/daily` | the players of ONE day, ranked by what they gained in it: today by default, or `?day=YYYY-MM-DD` for any of the 28 days before it. `days` lists the dates there is a daily period for (newest first), which is what the players page offers in its day picker; a day is a date, so two periods of the same date are summed. `?stat=` picks the stored stat to rank by (the server's own by default), the columns are the all-time listing's (`columns`, `stats`, `infos`: the admin's ranking columns or the defaults) with each stat what it gained that day (a formula computed from those gains) and `playtime`, `active_playtime` and `sessions_count` that day's own (a sitting across midnight counts its share), and `hide_rank` / `hide_profile` keep a player out exactly as on the leaderboard. Today is read from what the last flush wrote. No daily window: a null `daily_kind` and nobody ranked |
| `.../charts/players`, `.../charts/new-players` | players per period (one point per map, day, week or month — whatever period types the server defines) and first-time joins per hour, with the empty hours filled in |
| `.../charts/entities/{code}/{name}`, `/api/overview/charts` | one entity's main stats, or the ones chosen as its page's tiles, over the last periods (`gained` during each one, `total` at its end), and both server series for every server in one request, which is what the dashboard draws |
| `.../periods[/{id}]`, `.../awards` | periods with their counters and awards; an open period answers with its live counters and the awards it *would* give. `?roots=true` lists the periods that are inside no other and `?parent_id=` the ones inside one, which is how the panel walks the nesting (`level`) a level at a time. What is counted over every award of the server - the award log's `total` and `scopes`, `/awards/leaders` and how often each award of `/awards/showcase` was given - is kept for a minute |
| `.../awards/periods` | what each period gave out: one entry per period of a kind (`?kind=`, the finest by default, `?limit=` how many of its most recent ones), newest first, each with what it was scoped to - the map it was played on - and every award it gave with its podium. `?latest_per_scope=true` turns it into one entry per **scope**: the last period of every map rather than the last periods, which on a rotation is the only one of the two that answers "what happened on ze_bathroom" (without `?kind=` it then answers for the finest kind that is about something, and a kind's `scope_role` says which are). `/awards/showcase` answers "who holds best killer", which on a server that plays twenty maps a night is twenty periods collapsed into one name |
| `.../awards/showcase` | who holds each award right now: one entry per award with the podium of the last period that gave it, including the awards nobody has won yet. `period_kinds` comes with it (finest period first, by `level`, a round after the map it is a part of), because the wall groups the awards by the kind of period that gives them — a map's awards, then a day's, then a week's |
| `.../awards/{award_key}/history` | one award's own page: what it is (`award`, with `times_awarded`), **whose it is** (`holders` - every entity that has ever placed, by the firsts it has taken, with its podiums, its best winning value and when it last won), and every time it was given (`items`, paged and newest first: one entry per period, with the map it was about and the whole podium, the time included - a period hands its awards out as it closes). The other three award endpoints are each a list of something else; this is the page of a trophy. An award whose definition was deleted still answers, because its winners are history. `holders` keeps the leaderboard's privacy, like the medal table below, and a podium does not name a hidden player, like the log |
| `GET .../awards` | the log of every award ever given, narrowed by `award_key`, `award_name` (text in an award's display name or key: the daemon turns it into the award keys that match, so a name no award has is an empty page), `period_kind`, `period_id` (the awards one period gave), `scope` (the map it was won on), `entity_type` (what won it: `player`, `map`, a weapon or clan type; an unknown type is a 400), `target` (one winner exactly, by target name - a SteamID, a map's file name - with `entity_type`), `winner` (a name or target name, a substring), `rank`, `since`/`until`, and ordered by `sort`: `newest` (the default), `oldest` or `value` (the biggest winning values first). Every filter is SQL, so `total` and the pager follow them, and `filters` echoes them. The payload also carries what there *is* to filter by — the definitions, the period kinds that define an award (with their `level`, finest first), the scopes that have actually given one and the `entity_types` awards are won by — so a page builds its controls without a second round of requests; with `period_id`, `period` says which period it is (its kind, its map, when it ended). Without `players.view_sensitive`, an award won by a player who hid their rank or their profile keeps its `rank` and `value`, with `name` "Hidden player" and `target_name` and `entity_id` null, here as on every podium (`/showcase`, `/periods`, a period's page); `winner` does not find them, and `target` does only while their profile is public |
| `GET .../awards/leaders` | **who has the most awards**: one row per winner with `golds` (firsts), `silvers`, `bronzes` and `podiums` (every placing), ranked golds first, then silvers, then bronzes, then placings, each with its `position`, name, picture and `last_won`. Narrowed by the log's own filters (`award_key`, `award_name`, `period_kind`, `period_id`, `scope`, `entity_type`, `since`/`until`) and paged by winner (`total` is the number of winners). A medal table ranks people, so it keeps the leaderboard's privacy: players who hid their rank or their profile are left out for anyone without `players.view_sensitive` (`hidden_players_excluded` says so). Carries the same filter lists as the log |
| `GET/PUT /api/website` | what the public site looks like — its name, theme, accent colour and dashboard notice. The one family of settings read on every request instead of at startup, so a change is live; reading is public, writing needs `settings.manage`. `theme` is `system` (Dark or Light, as the visitor's device prefers) or one of the panel's themes — `dark`, `light`, `nebula`, `sandstone`, `armory` (the default), `horizon` — and anything else is refused; `theme_forced` gives everyone that theme and hides the visitors' own theme picker. A stored theme the panel no longer has reads back as `system`, not forced. `page_sections` arranges the dashboard and the server page (`{"dashboard": [{"id": "servers", "mode": "shown" | "folded" | "hidden"}, ...], "server": [...]}`, `{}` for the pages as they always were; a bad shape is a 400) and `fold_game_servers` (off by default) puts each game's servers behind **Show servers** on the games page |
| `GET /api/website/themes.css`, `GET/POST /api/website/themes`, `GET/PUT/DELETE /api/website/themes/{id}`, `POST /api/website/themes/preview` | themes an operator imports from a `.css` file. `GET /api/website` lists them (`custom_themes`: id, name, base) with a `custom_themes_version`; `themes.css` serves them compiled, public, with that version as its ETag. A theme is the panel's variables in a `:root { ... }` block plus any other rule, scoped to the theme; whatever it does not set comes from its `base` (a built-in theme). `@import`, `url()` to another host (read as the browser reads it: `/\host`, an escaped tab or a leading control character count as another host), `image-set()`, `src()`, `expression()`, `javascript:`, `<` and a `(`, `[` or `{` that is never closed (it would swallow every theme after it in `themes.css`) are refused with the line (`pulsestats/api/web/themes.py`). Writing (and `preview`, which checks without saving) needs `settings.manage`, reading a theme's source `settings.view`. Its id is `custom-<name>`; it may be the default, forced or not; deleting the default puts the site back on `armory`, the shipped default |
| `.../events` | the raw event log, filterable by event name and by participant. An event type with `dont_save` has nothing here by design, and `unlogged_event_names` says which ones those are |
| `.../schedules`, `.../config`, `/api/settings` | maintenance schedules, per-server configuration, the daemon settings (operator data: `schedules.view`, `servers.manage`, `settings.view`, none of them public) |
| `GET/POST .../webhooks`, `PATCH/DELETE .../webhooks/{id}`, `POST .../webhooks/{id}/test` | where the server's closed periods' awards are posted ([Webhooks](../guides/webhooks.md)): `name`, `url` (https to a public host, refused otherwise with a 422), `format` (`discord` or `json`), `period_kinds` (the kinds it announces, `[]` for every kind; a kind the server does not declare is a 400) and `is_active`. The URL is **never answered**, only `url_masked` (its host and last four characters), and a `PATCH` without `url` keeps the stored one. Each item also has the result of its last post (`last_sent_at`, `last_ok`, `last_error`). `/test` posts a made-up week through the webhook's format and answers 200 with `ok` and `error` either way. All of it needs `servers.manage` |
| `GET/POST .../config-groups`, `PATCH/DELETE .../config-groups/{id}` | [config groups](../guides/config-groups.md): config values that are only in force some of the time (`servers.manage`). Each row has `active` (on right now) and the list has `active` (the names) and `check_interval_seconds`. A write applies to the running server in the same request. Refused with a 400: a `schedule` group with no condition, an end before its start, a yearly window without both ends, half a daily range, a key that is not one, or a value of another type than the key has (`MinPlayers` cannot become text). A name that is taken is a 409. `GET .../config` marks a key a group sets with `source: "group"`, `group` and `base` (the value it goes back to), and says for every key whether it may hold a [formula](../guides/rules.md) (`takes_formula`) and whether it does (`is_formula`, `base_is_formula`). |
| `.../countdowns` | what a server is counting down to ([Countdowns](../guides/countdowns.md#countdowns)). `?shown=true` is what the overview asks for: the ones an operator both kept and chose to show. Public to read (`countdowns.view`), `countdowns.manage` to edit |
| `GET /api/players/search?q=` | a player on **every** server at once, the search box of the website's sidebar and header: `q` is a name (at least 2 characters) or a SteamID in any spelling (`STEAM_1:0:123`, `[U:1:246]`, a SteamID64, a `steamcommunity.com/profiles/` link), which is turned into the SteamID64 and matched exactly. `?game=` and `?server=` (a `short_name` or an id) narrow it, `?limit=` (20, at most 50) caps the people. `items` has one entry per **person** - the same SteamID on several servers is one - with `target_name`, `name` and `image` (from where they were seen last), `steam_ids`, `match` (`exact`, `prefix` or `contains`), `online`, `last_seen` and `servers`: each with `server`, `server_name`, `game`, `game_name`, `last_seen`, `online` and `main_stat` (their value of the stat that server ranks by: `stat_key`, `display_name`, `type`, `value`). Ordered by match, then by who was seen most recently; `more` says more people matched than were sent. The servers searched are the ones `/api/servers` lists for the viewer (a hidden one only with `hidden.view`, naming it otherwise is a 404), and a `hide_profile` player is only found with `players.view_sensitive`, as on a server's own listing. It stays cheap on a big database (#410): a SteamID is one index probe per server, a name is read from the start first (`idx_players_name`, migration 027) and only then anywhere inside it, both with a hard limit; the names a player used before are not searched. Public (`players.view` and `servers.view`) |
| `.../players/compare?players=a,b` | two to four players side by side, the page behind a profile's **Compare** button: each player's `rank` (by the stat the server ranks by, `position` null for a hidden rank), `playtime` (the sitting they are in included), `awards_total` and `awards_first` (won outright), `first_joined`, `last_seen`; `stats`, every stat the viewer may see in the order a listing leads with, each with its `values` in the order of `players` and `best`, the target names of the **highest** value (the way the leaderboards rank it; empty when they all tie). `head_to_head.events` is what they did to each other, per event type whose roles are an `attacker` and a `victim` who are both players: `counts` of `{attacker, victim, times}`. It is read from each player's own participant rows, newest first and at most `scan_max` (20,000) of them, never an aggregate of the events table (#410); `capped` says a player has more than that kept. A `hide_profile` player is a 404 exactly as on their profile. Public (`players.view`) |
| `.../players/{target}/signature.svg` | one player's stats as a picture to paste elsewhere ([Player signatures](../guides/signatures.md#player-signatures)). `?theme=dark\|light`, `?stats=` (up to sixteen, in order), `?activity=1&activity_days=14`. Public (`players.view`), because the browser loading it is a stranger's on another site |
| `.../players/{target}/stat-changes` | why the player's main stat (the one the server ranks by, skill in the shipped packs) is what it is: every gameplay change of it, newest first, with the event that caused it (`reason`, its `name` to show), and `reasons`, what each one added up to (times, gained, lost, total). Each change has its `period`: the finest period open when it happened (the map it was on: `id`, `kind`, `kind_name`, `label`), null when none was. `?reason=` narrows the log to one, and the rest of the search (#500) narrows the log and its `reasons` together: `since`/`until` (a time range), `period` (the changes made during a period: a map, a day, a week; `search.period` names it in the answer), `direction` (`gained` or `lost`) and `order` (`newest`, `oldest`, or the biggest `gained` / `lost` first). A plugin's `push entity_stat` may send its own `reason`; without one it is `push`. Admin edits are not logged. Kept as long as the raw events (`CleanupTimeDays`). The profile's **Stat changes** tab |
| `.../entities/{code}/{name}/stat-changes` | the same for **any** entity: the changes of its type's main stat (the one `main_stat` ranks it by: a weapon's kills, a map's rounds), the entity page's **Stat changes** tab. For a group of players (a clan, a country, #385) it is every change of its members' main stat together instead, each item's `player` saying whose it was (null for a hidden profile), and `?player=` (a member's target name) narrows it to one of them. A group's favourites (`GET .../entities/{code}/{name}`), charts and days are its members' too, added up. For a group, `reasons` and `total` are kept a minute (they add up every change of all its members), and a chart's `kinds[].rows` is 1 or 0: whether any member has something under that kind |
| `.../entity-types/{code}/stat-change-ranking?reason=` | the leaderboard of one reason: every entity of the type ranked by what that event (or a plugin's push) did to its main stat - `total` (net), `gained`, `lost`, `changes` (times) per row, `?order=` one of those four. `?group_type=&group=` narrows it to a clan's or a country's members, and `since`/`until` or `period` to a time (#500). Hidden ranks are left out. What a reason of a **Stat changes** tab opens |
| `/api/hlstats/servers`, `/api/hlstats/imports`, `/api/hlstats/imports/{id}` (`/cancel`) | **Import from HLstats** (`servers.manage`; importing also `players.manage` and `entities.manage`): POST the HLstats database's connection to list its servers (and the PulseStats servers to import into), POST it with `hlstats_server_id` and `server` to start an import in the background, GET the job for its progress, log and report. The credentials are never stored. See [Coming from HLstats](../install/from-hlstats.md) |
| `POST /api/games`, `POST /api/servers`, `POST .../token` | what the SQL in [Add a game and a server](../guides/games-and-servers.md) does, with the token generated and shown once |
| `POST/PATCH/DELETE .../entity-types[/{code}]` | add an entity type, change its flags (`auto_create`, `keep_in_memory`, `hidden`, `restricted` - staff only: a viewer needs `entities.view_restricted` or `hidden.view` to see the type, its pages and its entities - its default image, the `main_stat` it is ranked by), delete it. A type with entities, or one an event type gives a role to, is refused with the reason |
| `POST/PUT/DELETE .../entity-types/{code}/stats[/{key}]` | stat definitions, rules included: `value_config` is the whole rule and is replaced as a whole, so removing one event from it really removes it. Deleting a stat deletes **every value of it** (its rows, its period counters, its awards): the panel asks first |
| `POST/PUT/DELETE .../entity-types/{code}/infos[/{key}]` | the same three for info definitions |
| `POST .../entity-types/{code}/entities` | add one entity by hand — a weapon a pack forgot, a map, a team — with its starting values. Players are refused: their target name is a SteamID the daemon learns when they connect |
| `GET/POST .../period-types`, `PUT/DELETE .../period-types/{kind}` | the windows a server counts in: an event-driven type (`open_event` / `close_event`, and `scope_role` names the role of the open event whose entity the period is about) or a fixed window (`interval_days`), plus its `level` (the nesting), its `requires_kind` ([only during another kind](../guides/periods-and-awards.md#a-period-type-that-only-runs-during-another-requires_kind), with `requirement_problem` saying why it is not opening anything and `required_by` the kinds that stop with it) and `is_active`. One of the two ways to open is required; an event the type names does not have to exist yet (a plugin registers its events on connect) and is reported as `unknown_events` rather than refused. A kind cannot be renamed, and deleting one is refused while a period of it is open (close it first, so its counters are written) or while it has any periods at all — `is_active: false` stops a type from opening another one without throwing that history away. A delete that does go through takes the award definitions of the kind with it |
| `GET/POST .../award-definitions`, `PUT/DELETE .../award-definitions/{kind}/{key}` | what a closing period gives out: `value_expression` or the whole `value_config`, the `entity_type` it ranks, `sort_order`, `min_value`, `top_n` and the `scope_target` that gives one map its own version (`?scope_target=` picks the variant on a `PUT`/`DELETE`). A value that cannot be parsed is a 400; one that parses but names a stat nothing has registered is **saved** and answers `usable: false` with the `problem`, because that is the normal state of a pack whose plugin has not connected and the daemon resolves every award again on each registration. The awards already given are never touched: who won what is history, not configuration. `PATCH .../awards/{kind}/{key}` remains the presentation-only write |
| `POST/PUT/DELETE .../event-types[/{name}]` | event types: the roles (what rules read as `attacker.stats.kills`) and the payload fields. Built-ins are read-only, and an event with anything in the log cannot be deleted (`is_active: false` stops it from firing without touching its history) |
| `GET .../rule-reference`, `POST .../rule-check` | everything a rule on this server may name (events with their roles and fields, types with their stats, config keys, operations, functions, colour tags), and "is this `value_config` valid?" compiled by the real `ValueResolver` without saving. The panel's rule editor is generated from the first and validates with the second |
| `GET .../schema` | the whole schema of a server as one document, in the shape of a pack file in `games/` |
| `PATCH .../entities/{code}/{name}` | correct an entity's values — through `entity_manager.edit_values`, so limits apply and the game server sees the new value immediately (an `UPDATE` would be overwritten by the next flush) — and set its name and image |
| `POST .../config/copy` | copy another server's configuration onto this one (`source`, its short name or id): only the **overrides** travel, because the defaults are already shared and copying the merged values would freeze every inherited one here. A key this server has already set is kept and reported in `skipped` unless `overwrite` is sent. Applied to the running server in the same request, like the editor |
| `POST .../packs/generate` | a pack made of this server (#293, [Packs from the panel](../guides/game-packs.md#packs-from-the-panel)): `entity_types` (whose entities it carries; the types that do not auto-create when `null`), `description`, and `name` to save it with the custom packs (`packs/`; 409 when taken, unless `overwrite`). Answers the pack as `content` with its `counts` and `problems` |
| `GET /api/packs`, `GET /api/packs/<name>` | every pack file, the shipped ones (`games/`) and the custom ones (`packs/`, which win over a shipped one of the same name), with what it holds, the pack it `extends`, the ones that extend it and whether it is `custom` and/or `shipped`; one file as written, or `?resolved=true` the whole pack it stands for |
| `POST /api/packs`, `PUT /api/packs/<name>`, `POST /api/packs/<name>/copy`, `DELETE /api/packs/<name>` | a new pack (`name`, and `content`, or `description` / `extends` for a blank one), a save (`content`), a copy (`name`, `mode`: `copy` or `extend`), a delete (409 while another pack extends it, and for a shipped pack: only a custom file can go). Every write goes to `packs/`, never to `games/`. `definitions.manage` |
| `GET .../packs`, `POST .../apply-pack` | the pack files of the daemon, shipped (`games/`) and custom (`packs/`) (each with what it holds, so a picker can name it), and loading one into this server: its entity types, infos, stats and events, then its period types, award definitions and its own named entities. It **registers** exactly as a plugin's bundle does on connect — an existing definition is updated, a missing one added, nothing deleted — so applying a pack twice does what applying it once did and no stat is lost. An entity's `data` keys and infos it already has are kept, and its stats are only ever set on one this call created. The pack's `server_config` becomes the defaults of the server's game (`pulsestats_servers_config_defaults`, read by every server of it), not this server's overrides, with its `server_config_descriptions`. One bad item is reported in `errors` and the rest still go in |
| `POST /api/images-manage/upload`, `GET/DELETE .../uploads[/{name}]` | put a picture where `/api/images/` serves it, so an `image` field can be filled in from the panel instead of from a web host: JSON (`{"name": "ak47.png", "data": "<base64 or a data: URL>"}`, which is what `FileReader` and a `<canvas>` crop both hand the browser), at most 2 MB, into an `uploads/` subfolder of `WebAPI.ImagesPath`, and the answer's `path` is what goes in the field. The extension has to match what the bytes really are, and an SVG is refused rather than cleaned unless it is a plain drawing — drawing elements only (an editor's own Inkscape/Sodipodi/RDF metadata is fine), no DTD declarations or entities, no processing instruction, no `on...` handler and no link other than `#...` or a `data:image/` PNG/JPEG/GIF/WebP — since the folder is served to every visitor. Everything under `/api/images/` is also sent with `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox` and `X-Content-Type-Options: nosniff`, so an SVG opened directly runs no script. Any role that manages something with a picture may upload (`entities`, `definitions`, `servers`, `games`, `periods` or `settings` `.manage` — the site's own logo is a `Website.*` setting); deleting removes the file and leaves the fields that named it alone, so they draw their fallback |
| `POST /api/settings` | add a row for a setting that has none: a known key the daemon has not seeded, or a new `ServerConfig_Default.*` knob (the per-server defaults a rule reads as `config.<name>`). Anything else is refused — a typo would become a row nothing ever reads |
| `/api/users`, `/api/roles`, `/api/audit` | the panel's own administration |
| `GET /api/health` | liveness for a proxy or a monitor, and the daemon's `version` and `repository`. Public: it is what the website's footer reads, and the footer is the one part of the site a visitor who is not signed in also sees. Its `servers`, `servers_online` and `players_online` count only the servers the caller may see: hidden ones need `hidden.view` |
| `GET /api/update`, `POST /api/update` | the running `current` version and the `latest` GitHub release (`update_available`, `can_install`; cached 15 minutes, `?refresh=1` asks again), `settings.view`. `POST` installs the latest release in `updates/<version>/` and restarts the daemon (`restarting`); a full administrator (`*`) only (`pulsestats/updater.py`) |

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

The `weapon` and `map` types take a **pattern** instead, `/api/images/games/css/weapons/{target_name_lower}.png`
and `/api/images/games/css/maps/{target_name_lower}.jpg`, so every weapon and map of a pack gets its own picture
without a single `image` set by hand. `pulsestats_images/games/<game>/` holds the kill icons, map screenshots and
class pictures of HLstatsX:CE for every game a pack ships for (`tf2`, `dods`, `l4d`, `csgo`...), named after the
target names the game sends, and each game's pack points its types at its own folder. A weapon or a map with no
picture there shows its initials, as any entity without one does. The older drawn CS:S silhouettes are still in
`weapons/light/` and `weapons/dark/` for a server that prefers them: it only edits the type's `image`.

A pack's default entity can carry its own `data` for exactly that reason:
`{"entity_type": "hitgroup", "target_name": "1", "display_name": "Head Hit", "data": {"image": "/api/images/hitgroups/svg/head.svg"}}`.

The daemon serves the repository's `pulsestats_images/` (flags, weapons, hit groups) under `/api/images/`
(`WebAPI.ImagesPath`), so `/api/images/games/css/weapons/ak47.png` works with nothing else hosted. A picture of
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

**And what those people did together**. A country carries its players' stats **combined**, so it can
be compared with another country the way a player is compared with another player:

* The listing of countries (`GET .../entity-types/country/entities`) lists the players' main stats as
  `players_stats` columns - the same ones the players page leads with - and each row's `players_stats` holds the
  country's value of each. `?players_stat=<player stat>` ranks the countries by one of them (with
  `order=asc|desc`); the panel makes every such column a sortable header. **With nothing chosen the listing is
  ranked by the stat the server ranks players by** — `Server.main_stat` for players, so the pack's
  `MainPlayerStat` — all of a country's players together. It used to default to the head count, which on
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

A **total** counts every member's value, a member with no row at its `initial` - what a profile shows them with.
An **average** counts what each member **made of it above its `initial`**: a pack whose skill starts at 1000 gives
every player 1000 points they did nothing for, so a country's average skill leaves those out (a member at 1018
counts 18, a newcomer with no row 0) - in the listing and its order, on its page, its member columns and in game
(`get group` / `get groups`). A point in time is the latest one, a member with no row at its `initial`.

**How the groups are ranked** (#680): by what one member holds **on average** in that stat, the default - so a
country of three regulars is not out-ranked by forty newcomers just by being forty - or by **all of it added up**,
the type's `data.group_ranking` (`{"stat": "<member stat>" | null, "how": "average" | "total"}`, the type editor's
*Ranked by its members'*) or `?players_how=` for one listing. The game's `get group` / `get groups` rank the same
way. Which members' stats are the listing's columns, and whether each is their total or their average, is its `ranking_columns` (`"@players"`, `"member:<stat>"`, `"member_avg:<stat>"`): each column shows its own figure, and the panel ranks by a column's figure when its header is clicked.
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
