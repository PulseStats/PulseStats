# How stats are presented

!!! abstract "In short"
    - How stats are **shown**: what a stat is about (a weapon, a team...), which is what makes "favourite weapon" work, the rankings an entity's page shows ("Most FN P90 kills" on the P90), the columns of the online scoreboard, rankings of infos, and the tiles at the top of a page.
    - Pure presentation: none of it changes what is counted.


Where a stat is **shown** - the tab of its pages, the menu of `!stats` - is its *section*
(`value_config.section`, [Game packs: Categories](game-packs.md#categories-sections)); what follows is what a stat
is *about*, which decides the favourites.

## What a stat is about (`category`) and the favourites it answers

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

Every list of more than one row has that search (`?find=`, so a link carries it): an entity's **Stats**,
**Infos** (an info by its name, its key or its value) and a group's **Their stats** and **Best of**, and a player's **Stats** tab.

A map cannot be a category: there is no stat per map to tag, the maps are whatever the server plays. A type that
keeps a [breakdown](periods-and-awards.md#a-players-stats-on-each-map-breakdown) answers its own favourite instead - won by the map
the player has spent the most time on by default. It is in the same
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
  it, time played.
- `multiply`, for a breakdown only, names columns the score is multiplied by, each as 1 + the weight x
  log2(1 + its value): `{"nominations": 1}` is x2 for one nomination, x3 for three, x4 for seven and x1 for none. Every next one
  adds less, so nominating a map every day does not outweigh hours of play. A stat the type does not have, or that is
  0 on every map for this player, is left out.
- `display_name` is the title the profile and the page show.
- The import checks every name: a group no stat is in, a score stat that is not in the group, a breakdown no
  type keeps, a column a breakdown does not have. Any of these would be a favourite that never names anybody.

What the packs ship: on `games/css_ze.json`, the favourite team is the side they spend their time on
(`playtime`), the weapon the one they deal the most defending damage with (the 26 `damage_weapon_*`), the hit
group where they hit zombies most (the eight `*_hits`). On `games/css_default.json`: the team by time played and the hit
group by hits. The favourite map is the one they spent the most time on, in every pack; on `css_ze` how often
they nominated it multiplies that time (`{"multiply": {"nominations": 1}}`). Without nominations it is the time alone.
`tools/clone_defaults.sql` gives a server's types the pack's `favourites` (and its `dashboard`, `ranking_columns`,
`main_stat` and order of the tiles) when they have none of their own: the
daemon creates the `player` type itself, so cloning never gave it the pack's `data`.

**Each favourite has a page** (`/servers/<ref>/players/<id>/favourites/<name>`, linked from the profile's tiles):
the podium of the three they lean on most, then the whole ranking with every stat its score was made of and the
formula above it. The API behind it is `GET .../players/{id}/favourites/{name}`. An entity's favourites have one too
(`/servers/<ref>/types/<type>/<entity>/favourites/<name>`, `GET .../entities/{code}/{name}/favourites/{favourite}`): every
team by the rounds it won on a map, every map a country plays.

**Both are editable from the panel**, which is what a pack author or an admin without SQL actually has:

- A type's page has a **Favourites** card beside its definitions: one block per favourite, each a choice of the
  two sources above (a category group of the type's stats, or the breakdown another type keeps), the optional
  score as a list of values and weights, the name it is shown under, and the order they are drawn in. It saves
  the type's `favourites` alone through `PATCH .../entity-types/{code}`, so `parse_favourites` checks it and a bad entry
  comes back as the daemon's own message. Declaring none removes the key, which is back to "every group".
- A stat's editor has **What it is about**: the type it is about, which entity of it (free text with
  suggestions - a pack legitimately tags `team:zombies` before that entity exists), the group it is comparable
  within (empty = the type it is about) and its weight. A non-numeric stat says why it cannot have one.

Before this the only way to write either was the JSON tab, replacing a whole `data` object or a whole
`value_config` by hand.

## Rankings on an entity's page (`links`)

A player's profile says which weapon is their favourite. The other side of the same stats is the weapon's page
saying **who uses it most**: "Most FN P90 kills" on the P90, "Most Time as a CT" on the counter-terrorists, "Most
kills on de_dust2" on the map. A **link** ties an entity to a ranking of another type's entities (players, nearly
always) by one of their stats, and the entity's page shows it twice: a block per link on its **Overview**, the first
rows of the ranking with **See all →** opening it whole, and a **tab** per link in the page's own tab bar ("Most FN
P90 kills" beside Overview and Stats), the whole ranking, paged.

```json
{"entity_type": "player", "stat_key": "kills_p90", "display_name": "Most P90 kills"}
```

- `entity_type` is what is ranked: `player` when it is left out.
- `stat_key` is the stat it is ranked by, or `category` (below). Exactly one of the two.
- `display_name` is the block's title. `{name}` is the name of the entity it is shown on, `{target_name}` its target
  name and `{stat}` the stat's name. Without one it is "Most <stat>" ("Least <stat>" with `"order": "asc"`).
- `order` is `desc` (the most first, the default) or `asc`; `limit` how many rows the Overview block shows, 1 to 25
  (5). Its tab shows everybody.
- A ranking of "the most" leaves out whoever has none of it: the P90's page lists who killed with it, not everybody.

**On one entity, or on all of a type at once.** A link is declared in either place:

- on **one entity**: `links` on its entry in the pack's `entities` (beside `display_name`), stored as its
  `data.links`. Loading the pack again updates them - they are the pack's, unlike a name or a picture an admin set;
- on **an entity type**: its `data.links`, and **every** entity of the type shows them. This is how one line covers
  every weapon a game has, in two ways:
    - `stat_key` may name the entity it is shown on: `"kills_{target_name}"` is `kills_p90` on the P90's page and
      `kills_ak47` on the AK-47's (`{target_name_lower}` too);
    - `category` takes every stat the pack already tagged as being about that entity ([`value_config.category`,
      above](#what-a-stat-is-about-category-and-the-favourites-it-answers)): `{"category": "weapon"}` on the weapon
      type lists `kills_p90` and `headshots_p90` on the P90 without naming one. A category group narrows it,
      `true` takes every group (a team's time **and** its kills).

An entity's own links come first, then its type's; the same ranking twice is shown once (the entity's), which is how
one weapon names its ranking differently from the rest. A type's rankings are every entity's by default, and one
entity can **hide** any of them on its own page (`data.hidden_links`, the keys of the ones it does not show).

**From the panel.** A type's page has **Rankings on its pages** beside its Favourites: add, remove, reorder and
edit the rankings every entity of it shows (`PATCH .../entity-types/{code}` with `links`). The pack's are kept apart
(`data.pack_links`, like the tiles and the columns), so the admin's choice wins and loading the pack again never
undoes it; **Back to the pack's** drops the choice, and an empty list is "none". An entity's page has **Rankings**
in its header: a switch per ranking its type gives it (off hides it on this page only) and its own list (`PATCH
.../entities/{code}/{target}` with `links` and `hidden_links`). An entity's own links saved there are the panel's
(`links_source: manual`): a pack loaded again leaves them as they are, and **Remove its own** hands them back. A link whose stat this entity has no version of
(`kills_world`: nobody counts kills with the world), a stat that is hidden from the reader, or a type they may not
see is simply not shown.

**The ones that name it (`info`, #777).** A stat ranking can be narrowed to the entities whose info names the
entity it is shown on: `{"entity_type": "boss", "stat_key": "fights_started", "info": "map", "display_name":
"Bosses of {name}"}` on the map type is, on each map's page, the bosses whose `map` info is that map, the most
fought first. The info must name entities of the type the link is shown on (`entity_map` here): anywhere else it
ranks nothing and is not shown, and the pack import refuses it. **See all** opens the ranked type's listing narrowed
to them (`?info=map&info_value=<map>`) and sorted by the stat. The panel's editor has it as **Which ones**.

**On a map: its breakdown.** A map is not a category - there is no stat per map, the maps are whatever the server
plays - so a map's rankings are its [breakdown](periods-and-awards.md#a-players-stats-on-each-map-breakdown), the
players ranked by what they did **on that map**. `"source": "breakdown"` on a type that keeps one, with a column as
`stat_key`: `periods` (times played), `seconds` (time played) or a player stat the periods keep (a derived one is
computed per map, never stored, so it cannot order a ranking). **See all** opens the map's own *Players* tab sorted
by that column.

```json
{"code": "map", "data": {"breakdown": {"period": "map"}, "links": [
  {"entity_type": "player", "source": "breakdown", "stat_key": "periods", "display_name": "Played it the most"},
  {"entity_type": "player", "source": "breakdown", "stat_key": "kills", "display_name": "Most kills"}]}}
```

What the packs ship: every weapon ranks its players by every stat about it (`category: weapon`: its kills and
headshots, the defending damage dealt with it on the zombie packs), every team by every stat about it (the time on
it; on `css_default` the kills on it too, `kills_as_ct` and `kills_as_t`), every hit group by its hits, and every map
by times played, time played and kills there (defending damage, infections and zombie kills on the zombie packs),
and on `css_ze` every map lists who nominated it the most and its bosses. A map's round wins are tagged as being about
the team that won them (`category` group `wins`), so every map lists its teams by the **Most team wins** on it and
every team ranks the **Maps it won the most**.

The import checks every link: a stat its type does not have, a column a breakdown does not have, a breakdown on a type
that keeps none, an entity's category link that is about nothing. A type's `category` link may match nothing in the
pack that declares it - `source_default` declares them for the games built on it. The panel refuses a malformed one
on a type's `data` (`PATCH .../entity-types/{code}`) and on a new entity's. An entity's payload lists its links as
`links` (its tabs), `GET .../entities/{code}/{target}/links` is the Overview's blocks and `.../links/{key}` one tab.

## The online scoreboard's columns (`scoreboard`)

A server's "Online now" list is a scoreboard, and which numbers it shows is the pack's choice: a **player** stat
or info with `value_config.scoreboard` is one of its columns.

```json
{"entity_type": "player", "info_key": "current_score", "display_name": "Score",
 "value_config": {"type": "int", "initial": 0, "scoreboard": 1, "events": {"...": "..."}}}

{"entity_type": "player", "info_key": "round_mz", "display_name": "Mother Zombie",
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
- A **player who hides their rank or profile** is on the scoreboard for everybody, in their team and with their session
  time, but without a single stat or info: no skill, no score, no country, no clan (`hidden: true` in the API). A hidden
  profile also has no link and no id. A viewer with `players.view_sensitive` sees all of it.

`GET .../players/online` lists the columns as `scoreboard` - each with its `key` (`stats.kills`,
`infos.round_mz`, the name a rule uses), `source` (`stat` / `info`), `name`, `display_name`, `description` and
value `type` - and each player's values as their own `scoreboard` object keyed the same way: live from memory,
a derived stat computed like on a profile, an `entity_<type>` info as the named entity's name. The panel formats
every column for its type (a duration reads `3h 12m`) and draws a `bool` column as a **badge beside the name**
for the players it is true for ("Mother Zombie" on one player says more than a column of "no"); in the team
blocks every column is a cell of the same width under one row of labels, the first one leading as a chip.

`games/css_default.json` flags the game's score, deaths and `kills`; `games/css_ze.json` the score, deaths,
`skill` and `round_mz` (a Mother Zombie of the round, still one after dying).

## An info in its type's ranking (`ranking`)

A stat is a column of its type's listing and leaderboard when it is `is_main` / `is_leaderboard`. An info gets
there with `value_config.ranking`: a map's `level` beside its rounds played.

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

## The ranking tables' columns (`ranking_columns`)

The players page, and every type's **Entities** and **Ranking** tabs, are ranking tables. Which columns they show,
and in which order, is the type's `data.ranking_columns`: a list of

- a stat key (`"kills"`, or `"stat:kills"`), a **derived** one included (`"kpd"`);
- an info, `"info:country"`;
- the row's own columns: `"@rank"` (the # while ranked), `"@image"` (its picture), `"@name"`, `"@target_name"`
  (its id: a player's SteamID, a map's name as the game says it), `"@created"` (first seen / first joined),
  `"@updated"` (last change) and `"@last_seen"`; and the players page's `"@playtime"`,
  `"@activity"`, `"@sessions"` and `"@ip"` (staff only). Sessions and the IP are not shown by default: an admin adds them with **Columns**.

The Entities and Ranking tabs show every one of them but the rank, which only a ranking has (the players page
has no "last change"). Both tabs share one list, and the editor opens on all of it, so a column only one tab shows is
not lost by saving from the other. A picture right before the name shares its
cell, anywhere else it is a column of its own. On the **Ranking** tab the stat it ranks by is its value column, where
the choice puts that stat (right after the name otherwise). A choice that names none of the picture, the name or the
target name - one saved before those could be chosen - gets them back in front, and the columns the table always
closed with (first seen and last change, last seen) at the end.

```json
{"code": "player", "data": {"ranking_columns": ["@rank", "@image", "@name", "skill", "@playtime", "@activity", "kills", "deaths", "kpd", "headshots", "@last_seen"]}}
```

A pack sets it on its entity types (games/css_default.json does for its players, with **KPD** after the kills and
deaths), and an admin changes it from the panel: **Ranking table** on the players page or on the type's page (it
needs `definitions.manage`), or **Columns** on the table itself, adds, removes and reorders the columns - stats,
infos and the row's own - and **Back to the defaults** clears the choice, back to the pack's columns. The pack's are
kept apart (`data.pack_ranking_columns`), so the admin's choice wins and applying the pack again never undoes it.
Columns stored by a version that did not keep them apart count as the admin's when the pack now names others: **Back to
the defaults** takes the pack's.
Without either, a table shows what it always did: the type's main stats, the infos flagged with `ranking` (above),
and for players the ranked stat, playtime, activity, the other stats, last seen.

**A visitor adds columns for themselves** with **Add a column** on the table, on the players page (a day's ranking too) and
on every type's Ranking and Entities tabs: any stat or info that is not hidden, and a group's (a clan, a country) members'
stats. The table is ranked by the stat they add, so "top 10 by defending damage" is two clicks, and the page's link keeps
it. Nobody else's table changes. Any column's header ranks the table by it, an info's too (a map's cooldown, a player's
country or badge, `?sort_info=`): a number by its size, a text by its letters, a badge by its place on the ladder. The API takes them as `?columns=` (repeat it, 12 at most), named as in the list above.

The columns are only what a table *shows*: the ranking itself is still by the stat the type is ranked by
(`main_stat`, the server's main player stat), and a column header sorts by its stat - a derived one too, computed
for everybody of the type at most once a minute, so a position can be a minute behind the value. A clan's or a
country's page leads with the same columns of its players, added up. A stat or an info that is deleted later is simply left out.

**A group's table** (a country, a clan, any type that groups another one's entities) has no stats of its own: its
columns are its head count, `"@players"`, and its **members'** stats: all of them added up, `"member:<stat>"`
(`"member:kills"` is the kills of all its players), or what one member holds on average, `"member_avg:<stat>"`
(a point in time or a computed stat has only the first). Each column is the figure it names, whatever the groups are
ranked by, and clicking its header ranks them by that figure. Without a choice they are the head count and the
members' main stats - per member when the type ranks its groups by their average (the default), all of them added up
when it ranks by the total - before the dates; with one they go where the choice puts them. **Ranking table** on the
group's page offers them as *Their members' stats*: an *Average* and a *Total* of each.

A group's page opens on its **Ranking** tab, like every other ranking: the groups best first by what their members
hold (the average or the total, as the type says), the first three on a podium over the table. Its **Entities** tab
is the same table with the search and the filters; they do not narrow the Ranking.

```json
{"code": "clan", "data": {"ranking_columns": ["@image", "@name", "@players", "member_avg:skill", "member:kills", "member:kpd", "info:tag"]}}
``` A child pack that does not want its
parent's columns sets `"ranking_columns": null`, or its own list: css_zombie and css_ze rank their players by
skill with their infections, zombie kills, deaths and **survive rate** (`survive_rate`: the share of their
`rounds_played` they ended alive on the winning human side), never by css_default's kills or a weapon's kills.

### Progress bars in the columns (`ranking_bars`)

Any column of a ranking table can be drawn with a progress bar: **Ranking table → Bar** on the column, saved in the
type's `data.ranking_bars`, keyed by the column as `ranking_columns` writes it. Every table has them - the players
page (its days too), a type's **Entities** and **Ranking** tabs, a group's members' columns. Without one a column is
drawn as it always was, and the players page's *Activity* keeps its own bar (how long ago they were last here) until
one is chosen for `"@activity"`. A bar is counted one of three ways:

| `mode` | The bar is | Needs |
| --- | --- | --- |
| `ratio` | the column's value against a maximum: `(value - min) / (max - min) * 100` | `max`, and `min` (0 when left out) |
| `active_playtime` | the seconds spent **playing** (not AFK, not spectating) in the sittings begun over the last `days` days (14 by default), against `target` seconds - a player's own, a group's its members' together | `target` |
| `formula` | `value`, worked out per row, is the percentage | `value` |

Each of `max`, `min`, `target` and `value` is anything a `value_config` takes: a number, an expression, an
`if` / `elif` / `else` list, a loop. An expression reads `value` (what the row shows in that column; on a day of
the players page, what it gained that day), `row.playtime`, `row.active_playtime`, `row.activity`,
`row.sessions`, `row.players` (a group's head count), `row.rank`, `row.active_seconds` (an `active_playtime`
bar's seconds), the row's `stats.*` and `infos.*`, `config.*`, `server.*` and `now`. `show_value` (true) prints the
value beside the bar, and the bar is green from `high` (50) up, yellow from `low` (20), red under it. A row whose bar
cannot be counted (an operand that fails, a value that is not a number) draws an empty one.

```json
{"code": "player", "data": {"ranking_bars": {
  "kills": {"mode": "ratio", "max": "config.bar_max_kills"},
  "@activity": {"mode": "active_playtime", "days": 7, "target": 36000},
  "kpd": {"mode": "formula", "value": [{"if": "value >= 2", "then": 100}, {"else": "value * 50"}], "show_value": false}
}}}
```

On a clan, `"@players": {"mode": "active_playtime", "target": "3600 * row.players"}` is an hour of play a member
this fortnight.

A tile at the top of an entity's page (`overview_tiles`) takes the bar its column has: a profile's *Activity* tile
is counted the way `"@activity"` says, a map's *Kills* tile against the server's. **Overview tiles → Bar** edits the
same bar the **Ranking table** does - set once, drawn in both.

A pack gives its types bars the same way (`data.ranking_bars` in its `entity_types`, stored as the pack's default,
`pack_ranking_bars`): an admin's choice wins over it, `{}` being "none", and applying the pack again never undoes it.
The CS:S packs draw each map's share of what the whole server counted - css_default its *Times played* against the
server's `map_started` and its rounds, wins, kills, bombs, shots and hits against the server's own; css_ze its sessions
against `sessions_played` and its *Bosses killed* / *Boss wipes* against the server's; css_zombie its sessions - green
from 10% of the server's, red under 3%:

```json
{"code": "map", "data": {"ranking_bars": {"played": {"mode": "ratio", "max": "server.stats.map_started", "high": 10, "low": 3}}}}
```

## Badges: a ladder of what the players reach

Every game's pack gives its players a **badge**, the step of a ladder they have reached: Recruit, Soldier, Veteran,
Elite, Vanguard, Master, Grandmaster, Champion, Warlord, Mythic, Immortal and Legend, each with its own emblem.
**Badges** is a group type of players, like clans and countries (#319): each badge has its page, its members and its
ranking, and the players' ranking table shows each player's badge beside their name.

Each badge says what it takes with two infos, both edited on its page (**Infos**):

- **Stat** (`stat`): the player stat it is about - `skill` for the shipped ladder, or `playtime`, `kills`, any stat a
  player counts (not a formula);
- **Needed** (`needed`): how much of it (the shipped ladder: 0 / 1,500 / 2,000 / 3,000 / 4,000 / 5,500 / 7,500 /
  10,000 / 13,000 / 17,000 / 22,000 / 30,000 skill - skill starts at 1,000). A play time is in seconds: 36000 is ten
  hours.

**A ladder is one stat.** A player wears one badge from **each** ladder, the highest they have reached, so a badge for
kills never takes the place of the one for skill. The packs ship two, the skill badges and the playtime badges. The
**Badges** page (under Players in the menu) has them all, and with `definitions.manage` it makes and changes them:

- **New ladder**: a name, the stat it climbs (any one a player adds up, not a formula) and its badges, each with what it
  takes - hours for a time. A badge without a picture gets one of the standard emblems.
- **Edit** and **Delete** on every ladder, the packs' too. Loading a pack again brings back what was removed from its own.

A new ladder is on the players' profiles, the overview, their ranking table (**Add a column**), `!badge`, `!badges` and `!stats` at once,
and a badge earned is announced in chat if the ladder says so. The players get theirs within seconds, the offline ones too.

A pack can still put badges about different stats on one ladder: a player then wears the highest one by **Order** they
have reached, whichever stat it is about. The editor asks for one stat.

Badges are optional. Remove them all and players wear none. **ShowBadgesOnOverview** (server settings, on by default)
shows or hides the ladder on the server's overview.

A player's `badge` info is worked out from their stats by `value_config.from_stats` - an operand like any rule's -
when an event involves them and their stats have changed since it was last worked out, and each time they connect:

```json
{"entity_type": "player", "info_key": "badge", "display_name": "Badge",
 "value_config": {"type": "entity_badge", "initial": "", "ranking": true,
                  "from_stats": "entity_manager.highest_earned('badge', stats)"}}
```

`entity_manager.highest_earned(type, stats, stat_info="stat", needed_info="needed", order_info="order")` is the
entity of that type furthest up the ladder whose need these stats have met. `entity_manager.highest_reached(type,
info, value)` is the simpler one-number form (the entity whose number in that info is the highest `value` has
reached). Any info can follow the stats the same way (`from_stats` reads `stats.*`, `infos.*` and `config.*`).
What a badge needs, once changed, reaches every player within seconds; a change of a setting, at their next stat change or connect.

## A player's Opponents tab (`opponents`)

A player's profile has an **Opponents** tab: for each two-sided stat (kills, deaths, infections... whatever the
pack's rules count against another player) the players they did it to, or who did it to them, biggest first. Which
stats it lists comes from the rules. Each stat's table has a search (an opponent's name or SteamID) that looks
through every opponent, not only the top ten. An admin (`definitions.manage`) changes it with **Customise** on the tab:

- **Show the Opponents tab** off hides it on every profile. The admin still sees it, as *Opponents (hidden)*, to
  turn it back on.
- the stats it lists: tick the ones to show and move them up or down. All of them in the pack's order is the
  default, which also picks up a stat the pack adds later.
- **Add a stat** searches the other stats the tab can list: the per-weapon and per-team variants (`kills_ak47`,
  the AK-47 kills: who they were against). They are not in the default list, a pack has dozens of them. A variant
  whose rules read a player's stats or infos at that moment (`kills_as_ct` reads the attacker's team) is not
  offered: a past event does not keep them, so it could not be counted. Neither is a derived stat (`kpd`) or the
  main stat.

It is saved on the player type's `data` (`PATCH .../entity-types/player` with `opponents`):

```json
{"code": "player", "data": {"opponents": {"stats": ["kills", "deaths"]}}}
```

`{"show": false}` hides the tab; `{}` or `null` goes back to the default.

## The tiles of an overview (`overview_tiles`)

A player's profile, a group's page (a country, a clan) and any other entity's page (a map, a weapon) start with a row
of tiles. Which ones, and in which order, is the type's `data.overview_tiles`, a list of at most 16 written like
`ranking_columns`:

- a stat key (`"kills"`), a **derived** one included (`"kpd"`). On a group's page it is a stat of its **members**,
  added up: `"kills"` on `country` is the kills of all its players;
- an info, `"info:country"`: one that points at another entity shows its name and links to its page;
- the page's own tiles:

| Page | Its own tiles |
| --- | --- |
| A player's profile | `"@rank"`, `"@playtime"`, `"@active_playtime"`, `"@activity"`, `"@last_seen"`, `"@created"` (first joined), `"@awards"` (how many) |
| A group | `"@players"` (how many), `"@playtime"` (a group of players: all of them together) |
| Any other entity | `"@rank"` (where it stands by the stat its type is ranked by) |

```json
{"code": "player", "data": {"overview_tiles": ["skill", "@rank", "kills", "kpd", "info:country", "@playtime", "@last_seen"]}}
```

**The pack decides the order** of its types' pages: every shipped pack names `overview_tiles` on its weapons, maps,
teams and hit groups (and css_ze on its bosses), the rank first, then the stats a reader of that game looks for - a
map's wins per side after how often it was played. A pack keeps it as the type's default (`data.pack_overview_tiles`).

An admin with `definitions.manage` changes it with **Overview tiles**, at the top of any page of the type: it adds,
removes and reorders them for every entity of that type, and **Back to the defaults** clears the choice, back to the
pack's order. The admin's choice wins over the pack's, and applying the pack again - a plugin does on every connect -
never undoes it; a pack that sets `null` drops its own order.

Without either a page shows the built-in defaults: an entity's **rank** then its first five main or ranked stats; a
profile's first five main or ranked stats, playtime, active playtime, activity and last seen; for a group, its players, their playtime
and their main stats. The **charts** under the tiles
are of the chosen stats that the periods keep (`period_tracked`), or of the main stats when none of them is. A stat or
an info that is deleted later, or hidden from the reader, is left out.
