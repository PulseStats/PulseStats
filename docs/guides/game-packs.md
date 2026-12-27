# Game packs

!!! abstract "In short"
    - A **game pack** (`games/*.json`) holds everything a game needs: types, stats, events, rules, periods, awards and config values.
    - Load one on a server with **Load a pack**. Make your own with **Game packs → Make a pack** on the website, or by extending a shipped one.


A pack (`games/css_default.json`) is a whole schema in one file: `entity_types`, `infos`, `stats`, `entities`, `events`,
`period_types`, `awards` and `server_config` for the defaults (with `server_config_descriptions`, what each of those
keys is for: `{"SkillMode": "What the victim loses..."}`, shown beside the key on a server's *Configuration* page). Each entry under `entities` names an entity type and
target name, with optional `display_name`, an `infos` object whose keys must be defined for that type, and `links`:
the rankings its page shows ("Most P90 kills", see [Rankings on an entity's page](stat-presentation.md#rankings-on-an-entitys-page-links)).

`formulas` marks the `server_config` keys that are **formulas**: the values the rules score with, each with the name
it is searched by and the group it is listed in.

```json
"server_config": {
    "skill.planted_the_bomb": 10,
    "skill.player_death.attacker": [
        {"if": "attacker.target_name == victim.target_name", "then": 0, "label": "Killed themselves"},
        {"elif": "config.SkillRatioCap <= 0", "then": "min(int(victim.stats.skill / max(attacker.stats.skill, 1) * config.skill.kill_base_points * weapon.infos.multiplier), config.SkillMaxChange)"},
        {"else": "int(max(0.7, min(1.4, victim.stats.skill / max(attacker.stats.skill, 1))) * config.skill.kill_base_points * weapon.infos.multiplier)"}
    ]
},
"formulas": {
    "skill.planted_the_bomb": {"display_name": "Points: Planted the bomb", "category": "Player"},
    "skill.player_death.attacker": {"display_name": "Points for a kill", "category": "Player"}
}
```

A formula is a config key like any other (its value a number, a [config formula](rules.md) or **if / elif / else
branches**, worked out in the context of the rule that reads it), so a server overrides it and a [config group](config-groups.md) changes it for a
while. A rule reads it as `config.<key>`: `"increment": "config.skill.planted_the_bomb"`. The shipped packs name
theirs `<stat>.<event>` (`skill.kill_streak_5`, `team_points.round_win`), plus a role when one event scores twice
(`skill.player_death.attacker` and `.victim`), and file them under **Player**, **Team**, **Round** or **Boss**.
`display_name` (up to 128 characters) is required, `category` (up to 64) is not.

Branches are written like a rule's `increment`: an `if`, any number of `elif`, and an `else` last (required: a
formula always has a value). Each `then` (and the `else`) is a number or an expression; the first branch whose
condition is true gives the value. A branch may have a `label` (up to 128 characters), the plain words the panel's
Normal mode shows instead of the condition ("Killed themselves"). A formula written on one line (`a if b else c if d else e`) is kept as the branches it is: the panel's Formulas API, a
pack being applied and the daemon's start (for the values already stored) turn it into if / elif / else branches that
give the same value. Keep the numbers a manager tunes out of the expressions, as formulas of their own: the kill reads
`config.skill.kill_base_points` ("Base points for a kill", 5) and `config.SkillMaxChange` ("Most points one kill can
give"), so Normal mode shows them as two number fields. Prefer branches to one long `a if b else c if d else
e` line: each case is one line, and a manager can change its number without reading the expression.

On the website, a server's **Formulas** page (next to *Configuration*, `servers.manage`) lists them by category. A
formula is listed there and not on the *Configuration* page, which says how many it leaves to the Formulas page.

The panel has a **Normal / Advanced** switch (in the sidebar, remembered by the browser; Normal by default):

- **Normal** is for a manager: each formula is its name, what it does and its value. A number is changed in a number
  field; branches are listed one per line, by their `label` (or their condition), and the ones whose value is a
  number have a number field. Reset takes a pack's formula back to its pack's value.
- **Advanced** adds the keys (`config.<key>`), what reads each formula ("Skill on player_death"), the filters
  (modified, the server's own, read by nothing), adding, renaming, recategorising and deleting a formula of the
  server's own (unless a rule or another formula still reads it), copying one to the other servers of the game, and
  an editor that writes a value as a **number**, **branches** (if / elif / else rows: a condition and a value each,
  then the else) or an **expression**, where branches show as the pack's JSON list and can be edited there. An old one-line `a if b else c` opens as branches.

### Notifications

A rule's chat message is a **notification** of the pack: a named config key a manager changes on the server's
**Notifications** page, the way a formula is changed on the Formulas page. The rule names it, and the pack holds
its text in `server_config` and its name in `notifications` (merged key by key, like `formulas`):

```json
"notification": {"attacker": {"key": "notify.skill.player_death.attacker"},
                 "victim": {"key": "notify.skill.player_death.victim", "enabled": "attacker"}},
...
"server_config": {"notify.skill.player_death.attacker": "{config.ChatTag} {olive}{attacker.current_name}{default} got ..."},
"notifications": {"notify.skill.player_death.attacker": {"display_name": "Skill: Player died → the attacker", "category": "Skill"}}
```

The value is a template, or **if / elif / else branches** of templates (a condition and a message each, `label`
naming the case on the page); the first true case is sent, none sends nothing. `enabled` stays the rule's. A rule
may still carry its text itself (`"attacker": "..."`): it is simply not on the page. Every shipped pack names its
notifications this way (`notify.<stat>.<event>.<recipient>`, and `notify.<event>.<recipient>` for an event's own listeners); the messages built inside an expression
(`player_manager.send_notification(...)`) are not notifications.

On the website (`servers.manage`), Normal mode changes a message's words and colours - a field per message, the
placeholders of the pack's text as buttons, the chat line drawn as the game draws it - and Advanced mode its
conditions and its raw text. In Advanced mode the Formulas and Notifications pages are the sidebar's **Developer**
section. Both tables show a value as a summary: a number, the message, "Conditions · 3 cases" or "Expression".

### What the Activity tab says

A server's page has an **Activity** tab: its event log as sentences. Each event's is a `server_config` key,
`activity.<group>.<event>` (the group is the filter it is under), and an event without one is not told:

```json
"activity.kills.player_death": "{attacker} killed {victim} with {weapon}{' (headshot)' if event.headshot else ''} || {victim} died",
"activity.nominations.map_nominated": "{player} nominated {map}"
```

Which filters the tab has is the pack's as well: `activity_groups` lists them in order with their name and icon
(`players`, `kill`, `infection`, `boss`, `map`, `trophy`, `flag`, `pulse`), a group left out comes last, one
none of the server's events is in is not shown, and
`activity_banners` names the events drawn as a banner. `activity_notify` is what **pops up on the server's
overview** as it happens: `all`, or the names of some events, for whoever has the page open. A visitor turns them off with the bell beside the page's tabs, and
an empty value turns them off for everybody:

```json
"activity_groups": "infections: Infections, infection | bosses: Bosses, boss | maps: Maps, map | joins: Joins, players",
"activity_banners": "map_start",
"activity_notify": "all"
```

`{attacker}`, a role of the event, is a link to that entity; any other `{...}` is an expression on `event` and the roles.
`||` separates versions, and the first one whose roles all took part, each somebody else, is used. 

*View more* under a sentence opens its details, two more keys: `activity_more.<event>`, facts as `label: value` with `|`
between them (one with nothing to say is left out), and `activity_list.<event>`, a line for every event of another kind
logged with it about the same things. An event that opens or closes a period, a map or a round, shows that period's
numbers and best players by itself.

```json
"activity_more.boss_dead": "Lasted: {format_duration(event.duration)} | Health: {event.max_health or ''}",
"activity_list.boss_dead": "boss_fight_end: {attacker} {event.hits} hits"
```

A server changes one, or hides it with an empty text, on its *Configuration* page. An event that is not saved (`dont_save`) cannot be told, nor
what was played while the stats were paused.

### What !pointsinfo lists

`!pointsinfo` tells the players what each action gives now. A pack writes it as `<prefix>.points_list.<group>`, one config key per group:
`label: value`, with `|` between the lines.

```json
"css_zescape.points_groups": "round: Winning a round | humans: As a human",
"css_zescape.points_list.round": "Round win: {config.css_zescape.map_win_payout}",
"css_zescape.points_list.humans": "Top defender [rank=1]: {config.css_zescape.top_defender_payout}"
```

- A value reads `config`, `server` and `map` (the one being played), so naming the formula the rule uses keeps the list right when a
  server changes it.
- `[rank=1]` after a label is the event the line is about, for a formula that reads `event.rank` (or `variables.rank`). With commas for
  several. Every other field is 0 or empty.
- A line that gives 0 is left out, and so is one that cannot be worked out.
- The packs of a game share their config, so the prefix is the pack's own: a list is told on the servers whose player stats read
  `config.<prefix>.`. A server's own `points_list.<group>`, without a prefix, is always told.
- `points_groups` names the groups and gives their order.
- A pack without a list shows its `skill.<event>` amounts, by the names they have on the Formulas page.

### Categories (sections)

Every stat and info is shown in one **category** of its type: a tab of its pages on the website, a menu of
`!stats` / `!getstats` in game. A type declares its categories in `data.sections`, an object so a pack that
`extends` another adds to its parent's, and each stat or info names its own in `value_config.section`:

```json
{"code": "player", "display_name": "Players", "data": {"sections": {
    "combat": {"name": "Combat", "order": 10}, "weapons": {"name": "Weapons", "order": 20}}}},
...
{"entity_type": "player", "stat_key": "kills_ak47", "value_config": {"section": "weapons", "type": "int", ...}}
```

**General** (`general`) is always there. A stat or info without a category, or with one its type does not have, is
shown in General, and loading the pack says which (the panel's *Load a pack* answers them as `warnings`). The type's
main stat (a player's skill) is in none: it heads the page and `!stats`. Not to be confused with
`value_config.category`, which says what a stat is *about* (the favourites).

On the website, a type's page manages its categories (added, renamed, ordered, removed when empty - kept over the
pack's when the pack is applied again), and a stat or info is created with a category picked, or a new one named.
In game, `!stats` shows the main stat and the categories; `!stats weapons`, `!stats <player> weapons` open one.

Three are shipped, one per game plugin:

| Pack | For | With |
|---|---|---|
| `games/css_default.json` | Counter-Strike: Source | `pulsestats_css` |
| `games/css_zombie.json` | a zombie mod (zombiereloaded): infections, the damage humans deal to zombies, zombie kills and the kills of each weapon, deaths (a zombie killed, a human infected - the Mother Zombie's turning is not one), rounds. `games/css_ze.json` is the same plus the [Zombie Escape](../game-servers/zombie-escape.md) half | `pulsestats_zombie` |
| `games/tf2.json` | Team Fortress 2: classes, weapons and the game's actions, on `source_default.json` | `pulsestats_tf2` |
| `games/l4d.json`, `games/l4d2.json` | Left 4 Dead and Left 4 Dead 2 (built on `l4d.json`): the infected, the horde, the survivors' and the infected's actions | `pulsestats_l4d` |
| `games/dods.json` | Day of Defeat: Source: the Allies and the Axis, the weapons, areas captured and blocked, bombs | `pulsestats_dods` |
| `games/csgo.json` | CS:GO: the terrorists and the counter-terrorists, the weapons, the bomb, the hostages, the round's MVP and the team rewards | `pulsestats_csgo` |
| `games/hl2mp.json` | Half-Life 2: Deathmatch: the Combine and the Rebels, the weapons | `pulsestats_source` |
| `games/hl2ctf.json` | Half-Life 2 Capture the Flag: `hl2mp.json` plus the mod's weapons | `pulsestats_source` |
| `games/insmod.json` | Insurgency (the Source mod): the Marines and the Insurgents, the weapons, the objectives | `pulsestats_insmod` |
| `games/zps.json` | Zombie Panic! Source: its teams and its weapons | `pulsestats_source` |
| `games/aoc.json` | Age of Chivalry: its teams and its weapons | `pulsestats_source` |
| `games/nts.json` | NeoTokyo: its teams and its weapons | `pulsestats_source` |
| `games/csp.json` | CSPromod: its teams and its weapons | `pulsestats_source` |
| `games/fof.json` | Fistful of Frags: its teams and its weapons | `pulsestats_source` |
| `games/ff.json` | Fortress Forever: its teams and its weapons | `pulsestats_source` |
| `games/hidden.json` | The Hidden: Source: its teams and its weapons | `pulsestats_source` |
| `games/bg2.json` | Battle Grounds 2: its teams and its weapons | `pulsestats_source` |
| `games/sgtls.json` | Stargate: The Last Stand: its teams and its weapons | `pulsestats_source` |
| `games/dystopia.json` | Dystopia: its teams and its weapons | `pulsestats_source` |
| `games/nd.json` | Nuclear Dawn: the Consortium and the Empire, the weapons, commanders, structures, resources, the bunker | `pulsestats_nd` |
| `games/pvkii.json` | Pirates, Vikings and Knights II: the Pirates, the Vikings and the Knights, the classes, the weapons, assists, objectives, chests and the grail, the MVPs | `pulsestats_pvkii` |
| `games/ges.json` | GoldenEye: Source: MI6 and Janus, the characters, the weapons, a free-for-all round won, the awards of the round's end | `pulsestats_ges` |
| `games/dinodday.json` | Dino D-Day: the Allies and the Axis, the classes, the weapons, assists, points captured, goats | `pulsestats_dinodday` |
| `games/source_default.json` | any Source game or mod: the events every one of them has. The other games' packs are built on it | `pulsestats_source` |
| `games/css_ze.json` | Zombie Escape: the zombie pack **plus** the boss fights and the round's podiums | `pulsestats_zombie`, and srcdslab's `BossHP` (2.1.0 or newer) |

The last two were one file - a Zombie Riot server declared boss events nothing would ever push, and read the name
of a mode it does not have on its plugin. The zombie pack is its own file now, and `games/css_ze.json` is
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
  It does not copy the config: the daemon reads the game's defaults itself. Before, it did, as the server's own
  overrides, and a server cloned then keeps those values whatever a later pack says: **Remove override** on its
  *Configuration* page gives a key back to the pack (and **Back to the defaults** under *Overview tiles*, the tiles).
- `--prune` deletes default stats / infos / entities / events that are no longer in the file.
- **Or from the panel:** the *New server* dialog has a **Game pack** field that loads one into the server as it is
  created (`pack` in `POST /api/servers`), and a server's page has *Load a pack*, which applies any pack (`games/` and
  `packs/`) to that server directly (`POST /api/servers/<ref>/apply-pack`). It registers rather than replaces, the same way a game plugin's
  own bundle does on every connect, so it is also the "give this server the rest of the pack" button for a server
  that has been counting for months. The pack's `server_config` (the values its rules read, `config.SkillMode`...)
  becomes the defaults of the server's **game** (`pulsestats_servers_config_defaults`), which every server of that
  game reads at once and at every start; a server's own overrides still win. They are not written as this server's
  overrides, which would freeze them.
- One `server_config` key is read by the daemon rather than by a rule: **`MainPlayerStat`**, the stat the game's
  servers rank players by when nobody names one. **Every shipped pack sets `"skill"`**: a count of kills
  measures how long somebody has played and skill measures how well, so the leaderboard a visitor lands on, the
  rank a connect announces and `!top` all open on skill. Change that one line and every server of the game
  follows on its next start or the next *Load a pack*, with no server row touched. It is only a preference — a
  key that names nothing rankable is skipped with a warning, the way a type's `main_stat` is, and `is_main`
  (`skill` too on the shipped packs: the main stat and the ranking are the same stat) is what answers then.
- **Milestones**: every shipped pack announces in chat when a player's kills go over a round number ("Alice just
  reached 1,000 kills!"; the zombie packs their zombie kills and infections), and when a player earns a badge ("Alice
  just earned the Veteran badge! (2,000 points)", #779: the points have no milestone of their own) or a playtime badge ("Alice just earned the Regular playtime badge! (10h 02m played)": a ladder of its own, the `playtime_badge` type and info - any player info worked out by `highest_earned('<type>', stats)` is a ladder, and `!badge` and the overview show each one). `MilestoneAnnounce` turns it
  off, and `MilestoneKills` (`MilestoneInfections` on the zombie packs) says which numbers: [the shipped packs'
  milestones](rules-time-and-notifications.md#the-shipped-packs).

## A pack built on another one (`extends`)

A pack can inherit another pack of the same folder and only say what it does differently -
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

Every shipped pack counts two times for a player: **Play time** (`playtime`, every second of a session, AFK and
spectating included - the built-in `player_disconnect`'s `session_time`) and **Active play time** (`active_playtime`,
the seconds spent playing - its `playtime`); the play time awards rank the second. A pack loaded before this counted
only the active seconds as `playtime`, so its old values are active time.

- Each list (`entity_types`, `infos`, `events`, `stats`, `period_types`, `awards`, `entities`) is matched on its key:
  `code`, `entity_type`+`info_key`, `event_name`, `entity_type`+`stat_key`, `kind`, `period_kind`+`award_key`,
  `entity_type`+`target_name`.
- An item the parent has is **changed**: its fields are merged into the parent's, objects recursively, a list
  replacing the whole list, `null` removing a field. `"_replace": true` replaces the parent's item instead.
- An item the parent does not have is **added**.
- `remove` **deletes** parent items (a string for the one-field keys, an object for the others) and
  `server_config` keys (and their descriptions and formulas). `server_config`, `server_config_descriptions` and
  `formulas` are merged key by key.
- Order: the parent's items the child does not list come first, then the child's, in the child's order; an item
  listed by its key alone changes nothing but its place.
- `_comment` and `tests` are never inherited. A parent can extend another one; a circle is an error.

Everything that reads a pack (the panel's "Load a pack", `tools/import_pack_to_defaults.py`, the tests) gets the
resolved pack, so a child is validated as the whole pack it stands for.

## Packs from the panel

The **Game packs** page (`/packs`, `definitions.manage` to read and to change: a viewer has no business with the files) is everything that
can be done to a pack file. It lists two folders as one: the packs that ship with PulseStats (`games/`, part of the
code, replaced by every update) and the packs made or edited on the page, which are written to a folder of their own,
`packs/` next to the installation (`PULSESTATS_PACKS_DIR` to put it elsewhere; `/app/packs`, a volume, in Docker).
Nothing is ever written to `games/`: saving a shipped pack writes its copy to `packs/`, and that copy is the one
that counts (for *Load a pack* and for the packs built on it) until it is deleted.

- **Edit**: the file as it is written, in a JSON editor; a pack that `extends` another can also be shown whole,
  read-only. **Download** hands the file to the browser.
- **New pack**: blank (every section there, empty), built on another pack (a file holding only `extends`), or a
  `.json` file from your computer.
- **Copy**: as a pack built on it (it follows every later change of the original and holds only what you change)
  or as a plain copy of the file.
- **Delete**: only a pack made or edited on the page; refused while another pack extends it. Deleting the edited
  copy of a shipped pack (**Undo changes**) brings the shipped one back. A server it was loaded into keeps what it
  got.
- A server's page has **Make a pack**: everything the server has (entity types, infos, stats, events without the
  built-in ones, period types, awards, the config its rules read — the game's defaults with this server's overrides
  on top, never the `ServerConfig_Default.*` settings) as one pack, downloaded or saved to `packs/`, where *Load
  a pack* gives it to another server. It carries the entities of the types you tick, with their names, pictures
  and infos but never their stats; the types that do not auto-create (whose entities only exist because somebody
  declared them, like the hit groups) are ticked to begin with. At most 1,000 entities per type.

A file is only written when it is a pack: a JSON object whose `extends` resolves (no missing parent, no circle).
Past that it is saved as it is, and the answer lists what `tools/import_pack_to_defaults.py --dry-run` would refuse
in it (`problems`) and the packs built on it that the change broke (`broken_children`): a pack being written is
unfinished most of the time it exists. A file is written whole or not at all, never half. Names are plain file
names (`my_pack.json`, letters, digits, `_ - .`); a create or a copy never replaces an existing pack. Every
change is in the audit log (`pack.*`, `server.generate_pack`).

**In Docker**, `games/` is part of the image and `/app/packs` is a volume (`pulsestats_packs`), so the packs made
on the page survive a recreated container and an update, and the shipped ones are always those of the version that
runs. `tools/import_pack_to_defaults.py --pack packs/my_pack.json` finds the shipped pack it extends in `games/`.

## A pack's own tests (`tests`)

A pack carries what its rules must do with a game, next to the rules themselves. `tests/test_pack_scenarios.py`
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
- Or it names a text: `{"notified": "Alice just reached 2 kills!", "equals": 1}` counts the chat messages of the
  scenario that contain it (their color tags left out), those of the push replies and those the daemon sent on its
  own alike. That is how a pack says a message is sent once and not again - the milestones of the shipped packs
  ([a stat's own notification](rules-time-and-notifications.md#a-stats-own-notification-milestones)) - or never.
- `config` (the section's, then the scenario's) goes over the pack's `server_config`.
- `plugins` are the SourceMod plugins this pack is **the** schema of, and `shared_plugins` the ones it serves as well
  (`pulsestats_zombie` is the zombie half of a ZE server). `tests/test_plugin_contract.py` reads them to know which
  packs each plugin's pushes are checked against, the plugin's own pack first.
- The shipped packs each test a round of their game: the kill, the headshot, the weapon and the round in
  `css_default` (and that nothing counts below MinPlayers while the teams and the map still follow), the infection,
  the damage and the zombie kill in `css_zombie` and `css_ze`, and the boss fight and the top defender in `css_ze`.
