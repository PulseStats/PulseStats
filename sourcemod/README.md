# PulseStats SourceMod plugins

| Plugin | What it does |
|---|---|
| `pulsestats_core` | The connection to the daemon (token, heartbeat, reconnection), the event queue and the callbacks of events, and player connect / disconnect / active-afk-spec for every game. A session is opened on the game's own `player_connect` and closed on its `player_disconnect`, so it covers the download and the load too; after a reconnection to the daemon (or a reload of the plugin) the players already on the server are announced as `resumed`, which opens their session without counting a new connection; a client who is still loading keeps the `active` their session started with until they are in game. It is also the one place that decides who is away (see **AFK** below). Game plugins use its API: [`include/pulsestats.inc`](scripting/include/pulsestats.inc). |
| `pulsestats_css` | Counter-Strike: Source: player death/hurt and weapon shots (added up, below), bomb and hostage actions, round outcomes, MVP, headshots, kill streaks, domination/revenge, map events, team infos (`ct`, `t`, `spec`), the game's own scoreboard (`team_score` / `player_score`: each team's `GetTeamScore`, and each player's frags and deaths, at the start of a round and a second after one ends, stored as their `current_score` and the player's `current_deaths` infos), and chat logging (below). It updates server-wide counters plus per-map kill, round, win, bomb, shot, and hit stats. Server `map_*` counters are cumulative across maps. |
| `pulsestats_zombie` | Zombie mods with zombiereloaded: the same events plus `player_infect` (with a `super` role for chain infections, `sm_pulsestats_zombie_super_infect_window`), human → zombie damage added up per attacker, victim, weapon and hitgroup (below), and chat logging (below). Team entities use `humans`/`zombies` labels, and it pushes the same `team_score` / `player_score` scoreboard as `pulsestats_css`. Use it **instead of** `pulsestats_css`, with `games/css_zombie.json`. It was `pulsestats_css_ze` until the Zombie Escape half moved out of it (#225): nothing in it is about escaping, so it is the plugin of Zombie Riot and Zombie Plague too. |
| `BossHP`, `TopDefenders`, `TopInfectors` | **Zombie Escape only**, with `games/css_ze.json`. Not plugins of ours: copies of [srcdslab's](https://github.com/srcdslab) three, with the PulseStats pushes added, which **replace** the originals ([`scripting/FORKS.md`](scripting/FORKS.md)). BossHP pushes the fight — `boss_start`, `boss_damage` (added up per boss and per player), `boss_hurt` / `boss_kill`, `boss_dead` with one `boss_fight_end` per hitter in its own ranking, `boss_win` when it wipes the humans — and the other two push `round_top_defender` / `round_top_infector` for the podium each of them crowns. Each is upstream's plugin and nothing else without `pulsestats_core` loaded. See **Zombie Escape** below. |
| `pulsestats_commands` | Menu-based player commands for every game: `!stats`, `!rank`, `!top`, `!getstats`, `!getserver`, `!awards`, `!session`, `!periods` and `!ps_settings` (below). The first ones read all-time totals; `!rank` answers "where am I" for the player who is not in the top ten, `!awards` is the only way in game to learn what somebody has won, `!session` is what one player has done since they connected (#209) and `!periods` is the period being played, whose counters are in the daemon's memory and nowhere else. `!stats` on a player also offers their awards, their visit and the running period, so none of them has to be known about to be found. Each one also answers to a `ps` name no other plugin takes (`!psstats`, `!psrank`, `!pstop`, `!psawards`, `!pssession`, `!psperiods`), for a server where GunGame, HLstatsX or RankMe already owns `!top` and `!rank`. Optional. |

## Build

CI compiles them on every pull request (workflow *SourceMod plugins*, a warning fails the build: `spcomp -E`); the `.smx` files are in the run's `pulsestats-plugins` artifact.
The Python tests also read the plugins' source (`tests/test_plugin_contract.py`): a game plugin may keep its schema in
an optional `#define FALLBACK_SCHEMA "..."`; its pack is listed in the test's `PACKS`, and every event and info it
sends must be registered with the pack. Plugins with a fallback are also checked without it.

To build them yourself with SourceMod 1.12, put these includes next to SourceMod's:
- [sm-json](https://github.com/clugg/sm-json) v5.0.2 (`json.inc` and `json/`),
- [`socket.inc`](https://github.com/srcdslab/sm-ext-socket) of srcdslab/sm-ext-socket,
- [`multicolors.inc` and its `multicolors/` includes](https://github.com/srcdslab/sm-plugin-MultiColors/tree/master/addons/sourcemod/scripting/include) for the two CSS plugins (CI pins commit `2788ce59971727980285444f952d87a67d3640d3`),
- for the zombie and the ZE plugins, [`zombiereloaded.inc` and `zr/`](https://github.com/srcdslab/sm-plugin-zombiereloaded/tree/master/src/addons/sourcemod/scripting/include),
- for the three forked plugins, their own includes and the includes they are built on: `BossHP.inc`,
  `CBoss.inc`, `CConfig.inc`, `TopDefenders.inc`, `TopInfectors.inc`, and
  [basic](https://github.com/srcdslab/sm-plugin-basic),
  [smlib](https://github.com/srcdslab/sm-plugin-smlib),
  [LogHelper](https://github.com/srcdslab/sm-plugin-LogHelper),
  [UtilsHelper](https://github.com/srcdslab/sm-plugin-UtilsHelper),
  [outputinfo](https://github.com/srcdslab/sm-ext-outputinfo),
  [DynamicChannels](https://github.com/srcdslab/sm-plugin-DynamicChannels),
  [AFKManager](https://github.com/srcdslab/sm-plugin-AFKManager) and
  [KnifeMode](https://github.com/srcdslab/sm-plugin-KnifeMode) — the same list their own CI installs
  (`.github/workflows/sourcemod.yml` pins every one of them by commit; BossHud is no longer needed, BossHP
  ranks the hitters of a fight itself),

then `spcomp pulsestats_core.sp -i include` (same for the two others).

## Test it on a CS:S server

1. **The daemon.** Start it with its MySQL database (main README, "Run it": `docker compose up --build` at the root of the
   repository runs the daemon only) and add the game and the server:
   ```sql
   INSERT INTO pulsestats_games (name, short_name) VALUES ('Counter-Strike: Source', 'css');
   INSERT INTO pulsestats_servers (game_id, token_hash, name, short_name, ip, port)
   VALUES ((SELECT id FROM pulsestats_games WHERE short_name = 'css'), SHA2('my-secret-token', 256), 'My CS:S', 'css1', '203.0.113.10', 27015);
   ```
   The daemon reads servers at startup: restart it after adding one. If the game server is not on the same machine, add its IP to the
   `PulseStats.WhitelistedIPs` setting (table `pulsestats_settings`, e.g. `["203.0.113.10"]`).
2. **The game server.** Install the [socket extension](https://github.com/srcdslab/sm-ext-socket/releases), then copy
   `pulsestats_core.smx` and `pulsestats_css.smx` into `addons/sourcemod/plugins/` — or `pulsestats_zombie.smx` for a
   zombie mod — and `pulsestats_commands.smx` for the player commands. On Zombie Escape, also copy
   `BossHP.smx`, `TopDefenders.smx` and `TopInfectors.smx` **over** the ones from those plugins' own packages,
   whose configs, translations and materials you still need ([`scripting/FORKS.md`](scripting/FORKS.md)).
3. **The pack.** The plugins do not register a pack (they stopped in #83, and nothing reads a file in
   `configs/pulsestats/`): the daemon must have it. In the panel, open the server and *Load a pack*
   `css_default.json` (`POST /api/servers/<ref>/apply-pack`): its types, stats, events, periods, awards, named entities
   (teams, weapons with their `multiplier`, hit groups) and its `server_config` (the values its rules read, stored as
   the game's defaults). Without the panel, `tools/import_pack_to_defaults.py` and `tools/clone_defaults.sql` (main
   README, "Game packs and defaults"). For a zombie mod, load `css_zombie.json` and use `pulsestats_zombie` instead;
   for Zombie Escape, load `css_ze.json` — the same pack plus the escape half, which the three forked plugins push.
4. **The config.** Start the server once, then edit `cfg/sourcemod/pulsestats_core.cfg`:
   ```
   sm_pulsestats_host "127.0.0.1"
   sm_pulsestats_port "27132"
   sm_pulsestats_token "my-secret-token"
   ```
   and run `sm_pulsestats_reconnect` (or change the map).
5. **Check.** `sm_pulsestats_status` shows `ready` and the server id, the daemon logs `Server My CS:S (...) authenticated successfully.`
   Play a bit, then look at `pulsestats_stat_values`, or ask the daemon (`get entity` in the README "Protocol" section).

## Core cvars (`cfg/sourcemod/pulsestats_core.cfg`)

| Cvar | Default | |
|---|---|---|
| `sm_pulsestats_host` / `sm_pulsestats_port` | `127.0.0.1` / `27132` | The daemon. |
| `sm_pulsestats_token` | empty | This server's token; the daemon stores its SHA-256 (`pulsestats_servers.token_hash`). |
| `sm_pulsestats_reconnect_delay` | `10` | Seconds before reconnecting (60 after a refused token). |
| `sm_pulsestats_queue_size` | `5000` | Events kept while the daemon is unreachable, sent when it is back. |
| `sm_pulsestats_afk_time` | `120` | Seconds without activity before a player is `afk` (0 = never). Spectators are `spec`. See **AFK**. |

Admin commands (RCON flag): `sm_pulsestats_status` (the connection, every player's state, and the counting
state of #254: whether stats are counted, how many players the daemon counts, `MinPlayers`, the bot settings
and how many events have been held back), `sm_pulsestats_reconnect`.

## AFK

`pulsestats_core` is the one place that decides what a player is doing, because it is what it pushes to the
daemon and what a session's `active` / `afk` / `spec` seconds are added up from. No activity for
`sm_pulsestats_afk_time` is `afk`; being in no team or in the spectators is `spec`; everything else is
`active`.

**What counts as activity.** Moving the view or changing the buttons pressed (the engine's own input), typing
in chat, and any client command — which covers menus (`menuselect`) and votes. Input alone was not enough: the
check watches the buttons and the angles *change*, so somebody writing a sentence or holding `+attack` at one
angle looked idle while they were plainly there, and their session stopped counting that time as active.

**What a game plugin adds.** Whatever in *its* game proves a player is playing, with
`PulseStats_MarkPlaying()` ([`include/pulsestats_game.inc`](scripting/include/pulsestats_game.inc)). Both CS:S
plugins call it when a player damages, kills or infects somebody — a sniper watching one chokepoint is the
case the engine's input check cannot see.

**What a game plugin reads**, instead of timing input a second time with its own cvar and a different answer:

| | |
|---|---|
| `PulseStats_IsClientAfk(client)` | True while they count as AFK. Never for a bot. |
| `PulseStats_GetClientState(client, buffer, maxlen)` | `"active"`, `"afk"` or `"spec"`. |
| `PulseStats_GetClientIdleTime(client)` | Seconds since they last did anything, for a plugin that wants its own threshold. |
| `PulseStats_MarkClientActive(client)` | "This counts as activity" (what `PulseStats_MarkPlaying` calls). |
| `PulseStats_OnClientStateChanged(client, oldState, newState)` | Fired when the core changes its mind, just after it tells the daemon. |

`sm_pulsestats_status` prints every player's state and idle time. On the daemon side each span leaves as the
built-in `player_state` event when it closes, which is what a pack counts an `afk_time` with (see the main
README, *Player sessions*).

## Stat changes in chat

What a player is told after an event is **the pack's**, not the plugin's: a stat's rule carries a `notification`
template per role (and `broadcast`), the daemon renders it with the values the event produced, and the plugin prints
what came back (`PulseStats_ShowConfiguredEvent`, `include/pulsestats_game.inc`). So which stats are announced, and
in which words, is edited in the pack — see the main README, *Stat event notifications*. There is no
`sm_pulsestats_*_chat_stats` cvar any more: the plugins stopped choosing (#83).

Only one plugin may show them. The core fires `PulseStats_OnNotify` in **every** plugin that implements it, so a
second one prints the daemon's own messages (an award, a period that ended, anything a rule sent with
`player_manager.send_notification`) twice: `pulsestats_css` and `pulsestats_zombie` have it, and `pulsestats_ze`
deliberately does not, because it runs beside `pulsestats_zombie`.

CSS round outcome rewards also announce the team's actual `team_points` change globally, for example when the
Terrorists bomb the target or the Counter-Terrorists defuse it. Individual players on the rewarded team receive their
configured player-stat reward separately.

## Zombie Escape

`pulsestats_zombie` is the zombie half of a ZE server. The escape half comes from the three plugins that
already own it — **BossHP, TopDefenders and TopInfectors, copied here with the pushes added**
([`scripting/FORKS.md`](scripting/FORKS.md)): install our `.smx` over theirs, load `games/css_ze.json`, and
every stat below follows. Why forked rather than driven from outside: a boss fight's hits, with the right
number for the kind of boss it is, live in BossHP's own hits table, and the podium a round is rewarded for
has to be the podium TopDefenders and TopInfectors just announced on everybody's screen.

| What happens | The event | What the pack does with it |
|---|---|---|
| A fight begins | `boss_start` (`max_health`, and how many humans and zombies were alive), sent on the boss's **first read health** rather than when its entities are found: that is a frame or more earlier, before BossHP knows what the boss has, and a boss whose health never appears is a config error rather than a fight | the boss's `fights_started` |
| A human hits the boss | `boss_damage`, added up per boss and per player and sent every `sm_bosshp_pulsestats_interval` seconds with `hits` | the player's `boss_damage` / `boss_hits`, the boss's `damage_taken` / `hits_taken`, the humans' `boss_damage_dealt` |
| The boss hits a human | `boss_hurt`, added up per victim the same way | the player's `boss_damage_taken`, the boss's `damage_dealt` |
| …and kills them | `boss_kill` | the player's `boss_deaths`, the boss's `kills` and `css_zescape.boss_human_kill_points` |
| The boss is defeated | `boss_dead` (`team`: the humans), then one `boss_fight_end` per top hitter with its `rank` | the humans team's `rewarded_players` loop gives **every human on the server** `css_zescape.boss_kill_skill_points` and tells them; the top hitters also get `boss_fight_skill_points` (`+ boss_top_hitter_skill_points` for rank 1) |
| The boss wipes the humans | `boss_win` (`team`: the zombies) | the boss's `wins`, `humans_wiped` and `css_zescape.boss_wipe_points`, announced to everybody |
| The round ends | `round_top_defender` / `round_top_infector`, one per player of the podium each plugin crowns | `top_defender_rounds` / `top_infector_rounds` and the skill of a podium place |

The boss damage is batched for the same reason the hits are (below): a human emptying a P90 into a boss is sixty
health changes a second, and BossHP sees every one of them. The push hangs off `Hits_Add()`, the one place every
hit on a boss goes through — so it counts what BossHP counts, whatever reported it — and is added up **per boss
and per player**, so a map running two bosses at once keeps them apart. A line is sent early when something
should see it first — the boss's death, the round, the map, a disconnection — so the rules of `boss_dead` run
against a boss that has taken the fight's damage.

| Cvar | Default | |
|---|---|---|
| `sm_bosshp_pulsestats` | `1` | Send the fights at all (nothing is sent either way without `pulsestats_core`). |
| `sm_bosshp_pulsestats_interval` | `2.0` | Seconds the damage of a fight is added up per player before it is sent. |
| `sm_bosshp_pulsestats_kill_window` | `1.0` | Seconds after the boss damaged a human in which their death is its kill. |
| `sm_bosshp_pulsestats_own_entities` | `0` | `1` counts only damage whose inflictor BossHP owns (see below). |

**How "the boss damaged me" is decided.** A ZE boss hurts the humans with a `trigger_hurt` brush, a laser or a
`point_hurt` of its own map, and BossHP owns none of those: there is no inflictor to recognise — inside the plugin
any more than outside it. So what is read is the fight: while one is on, damage a human takes from something that is
not another player is the boss's, their own fall and drowning excluded. `sm_bosshp_pulsestats_own_entities 1` is the
strict reading for a map whose boss does hurt through its own entities, and counts nothing else. A death within
`sm_bosshp_pulsestats_kill_window` seconds of that damage, with no player attacker, is the boss's kill.

**The podium is the one the players saw.** TopDefenders and TopInfectors each have their own idea of what a defender
is (damage or kills, by cvar) and announce it on everybody's screen; rewarding a different player from the one the
server just crowned is worse than rewarding nobody. So the push sits in the very loop that crowns them: `rank` is
their order, and the podium is exactly as deep as it always was — TopDefenders' three places (four from
`sm_topdefenders_minimal_4` players on), and TopInfectors' `sm_topinfectors_players`.

## Chat logging

`PulseStats_HookChat()` (`include/pulsestats_game.inc`, called once from each game plugin's `OnPluginStart`) hooks the
`player_chat` game event and buffers chat lines locally instead of pushing one event per line: `sm_pulsestats_chat_batch_interval`
(default `5.0` seconds) is how often the buffer is flushed as `chat_message` events, so a chat flood cannot spike the
event rate the way `player_hurt` damage would without its own batching. Each message becomes a `chat` entity
(`entity_types` in the pack: `{"keep_in_memory": false}`) — the daemon writes it once and evicts it from the cache
right after, it does not keep every chat message resident the way it does weapons or maps. `get entity chat <id>`
still finds an evicted one; it is a database read instead of a cache hit.

## Hits and shots

A burst of a P90 is ten `player_hurt` a second, and each one used to be an event of its own: a seq in the core's
queue, a row in the daemon's event log, a pass of every `player_hurt` rule. Both CS:S plugins add them up instead
(`PulseStats_InitHits` / `PulseStats_AddHit` / `PulseStats_TakeHits` in `include/pulsestats_game.inc`): one line per
attacker, victim and hitgroup - and weapon in ZE, whose pack counts damage per weapon - with the number of `hits` and
the summed `damage`, sent as one `player_hurt` every `sm_pulsestats_hits_interval` seconds (default `1.0`, between
`0.1` and `10`). `pulsestats_css` does the same with `weapon_fire`: one event per shooter with `shots`. The packs count
`event.hits` and `event.shots`, so the totals are the ones one event per hit would give (main README, *Protocol*).

**MinPlayers (#254).** The daemon counts no stats while fewer than `MinPlayers` are on the server, and it says
so: `counting` in the handshake and a `{"method": "counting"}` frame whenever the answer changes. The core keeps
it (`PulseStats_AreStatsCounted()`, `PulseStats_GetMinPlayers()`, `PulseStats_GetCountedPlayers()`,
`PulseStats_BotsCountAsPlayers()`, `PulseStats_BotsCountWhenInvolved()`, the forward
`PulseStats_OnCountingChanged`, and `sm_pulsestats_status` prints it), and the game plugins stop sending the
events whose only purpose is points: the kill, the infection, the damage, the shots, the streaks, the bomb and
hostage actions, the team rewards, the boss damage and its podium, the round's top defender and top infector.

What carries **state** is always sent, because the daemon's info rules run below the minimum and its periods
still open and close: `map_start` / `map_end`, `round_start` / `round_end`, `player_team`, `team_score` /
`player_score`, the chat, and the player pushes. `boss_start` and `boss_dead` are always sent too, and the ZE
pack marks them `ignore_min_players` so the daemon counts them: a fight on a quiet server still happened.
`PulseStats_ShouldPushPoints("<event>")` is the one test for all of it - it asks the daemon's own list rather
than keeping a copy. The damage is not even added up while nothing counts, so the first line after the minimum
is reached carries no hits from before it.

A line is sent early when something should see it first: the victim's `player_death` (and in ZE the human's
`player_infect`), `round_end` and `round_start` (the round period), `map_end` (the map period and its awards), a
`player_team` (`ct_hits` / `ts_shots` read the attacker's team when the event is processed) and a disconnection. A
line keeps the SteamIDs it started with, so the damage of a player who left still counts. Update the pack
(`event.hits` / `event.shots`) **before** these plugins: an older pack counts one hit per line.

## Player commands (`pulsestats_commands`)

| Command | |
|---|---|
| `!stats [player]` | Open a stats menu for you or an online player. Stats are ordered by their most recent modification (persisted across daemon restarts); selecting a leaderboard stat opens its top 10. For a player the menu also ends in their awards, their visit and the period being played, which are the three questions a total does not answer - the same menus `!awards`, `!session` and `!periods` open, and reaching them this way costs no cooldown. |
| `!rank [player]` | Where they stand in the server's own ranking (`main_player_stat`), as one line in chat: `#412 of 9,004`. `!top` says who the best ten are, which answers nothing for the four hundredth player. Somebody who hides their rank has no position to anybody but themselves and an admin, and neither has somebody whose stat has no value yet - "no position" rather than 0th. |
| `!top [stat]` | Open the top players menu. Without `stat`, the daemon uses this server's `main_player_stat` (else the player stat with `is_main`). Supply a leaderboard stat key to rank by another stat. Players hiding their rank or profile are omitted. Select a result to open that player's details. |
| `!getstats <type> [target]` | Without `target`, open the entity leaderboard by that type's main stat (`!getstats map`, `!getstats weapon`). With a target, open its stats (`!getstats map de_dust2`, `!getstats player <name or SteamID64>`, `!getstats server`). Selecting a leaderboard stat opens that stat's top 10. Entity infos are shown only to users with `ADMFLAG_GENERIC`. |
| `!getserver` | Open this server's stats and the main player stat used by `!top`. Server infos and config are shown only to users with `ADMFLAG_GENERIC`. |
| `!awards [player]` | The awards they have won, newest first, each with the place they took, the map it was won on and the value. An award is announced once as it is given and then never mentioned again, so a player who was away that evening had no way to learn they had won anything. An award whose definition has since been deleted is still listed: winning it happened. |
| `!session [player]` | **This visit, and only this visit** (#209): how long they have been here and how much of it playing, where they stand in the server's ranking and how many places they have gained or lost since they connected, and every stat that moved with what it moved from and by. A duration is printed as a duration ("+1m 54s", not "+114"). It used to answer with the open map period and the awards that period would give, which is a different question - a period is a map, a day or a week, and a visit is none of those: somebody who joined halfway through a map and stayed for three had no period that covered their visit. A player who has left has no session, and the reply says so. After a daemon restart mid-visit the session counts from the restart, and the first line says "Counted for" instead of "Here for" rather than overstating what it knows. |
| `!periods` | The period being played: how long it has been open, how many are in it, what each entity has gained in it, and the awards it would give if it ended here. Those counters live in the daemon's memory until the period closes, so "what is happening this map" has no other answer. Every other open window (today, this week) is an entry that opens the same menu for it. This is where the periods and the awards went when `!session` became about the visit. |
| `!ps_settings` | Toggle independently whether your rank and profile details are hidden. The choices persist across reconnects; you can always view your own stats, and generic admins can view hidden profiles. Hiding either option excludes you from public leaderboards. |

Successful player lookups are shown as paginated menus rather than chat/console replies. Leaderboard results can be selected to
open the entity stats menu; console invocations still print their results because SourceMod menus require a player.

Cvars (`cfg/sourcemod/pulsestats_commands.cfg`): `sm_pulsestats_commands_cooldown` (`3`, seconds between two commands
of a player: each one is a request to the daemon, and a leaderboard writes the unsaved stats first),
`sm_pulsestats_top_count` (`10`, entries in a leaderboard menu).

## Writing a game plugin

```sourcepawn
#include <json>
#include <pulsestats>
#include <pulsestats_game>

public void PulseStats_OnStart(int server_id)          // after every (re)connection
{
    PulseStats_RegisterSchema("mygame.json", "{\"events\":[...]}");
}

public void Event_Something(Event event, const char[] name, bool dontBroadcast)
{
    // an event that is only worth points: not while the daemon counts nothing (MinPlayers, #254). Ask before
    // building the data - the saving is the object and the request, not the call - and only for events whose
    // whole purpose is points: what carries state (a map, a round, a team, the scoreboard) is always sent.
    if (!PulseStats_ShouldPushPoints("player_hurt"))
        return;

    JSON_Object data = new JSON_Object();
    PulseStats_SetClient(data, "attacker", GetClientOfUserId(event.GetInt("attacker")));
    data.SetInt("damage", event.GetInt("dmg_health"));
    PulseStats_PushJsonEvent("player_hurt", data);       // queued, numbered, sent again after a reconnection
}
```

Requests (`RequestManager.Register / Push / Get / Trigger / Edit / Ping`) take the JSON of the request's section and an optional
callback `(int request_id, bool success, const char[] response, any data)`.

Events are sent in batches, many under one request id, so their callback is given per event: the core keeps the seq of
each event that has one, and the daemon's reply has a report per event, matched by seq (README "Protocol"). The callback
runs once, when the daemon answered (or with `success = false` when the connection was lost first, or the queue was
full):

```sourcepawn
// what the players' skill became after this kill
PulseStats_PushJsonEvent("player_death", data, OnDeathReport, 0, "skill");

public void OnDeathReport(const char[] name, bool success, const char[] result, any data)
{
    // result: {"seq": 42, "status": "processed", "changes": [{"entity_type": "player", "target_name": "7656...",
    //          "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 1005}, ...]}
}
```

`PulseStats_PushJsonEventShown(name, data, "skill")` (`pulsestats_game.inc`) does that and shows each player their
changes in chat.

The daemon also fires events of its own (`period_end`, `award_given` when a map ends, `player_connect`...). No push
waits for them, so the daemon sends their notifications on their own and the core gives them to `PulseStats_OnNotify`.
`pulsestats_css` and `pulsestats_zombie` show them, and only one plugin may (see *Stat changes in chat*); a game
plugin of its own does the same:

```sourcepawn
public void PulseStats_OnNotify(const char[] event_name, const char[] result)
{
    PulseStats_ShowConfiguredEvent(event_name, true, result, 0);     // result: {"event": "...", "notifications": [...]}
}
```
