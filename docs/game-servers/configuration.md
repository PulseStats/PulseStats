# Plugin settings

!!! abstract "In short"
    - The settings of the plugins on the game server (cvars), how players are detected as AFK, and how stat changes are shown in chat.


## Core cvars (`cfg/sourcemod/pulsestats_core.cfg`)

| Cvar | Default | |
|---|---|---|
| `sm_pulsestats_host` / `sm_pulsestats_port` | `127.0.0.1` / `27132` | The daemon. |
| `sm_pulsestats_token` | empty | This server's token; the daemon stores its SHA-256 (`pulsestats_servers.token_hash`). |
| `sm_pulsestats_reconnect_delay` | `10` | Seconds before reconnecting (60 after a refused token). |
| `sm_pulsestats_queue_size` | `5000` | Events kept while the daemon is unreachable, sent when it is back. |
| `sm_pulsestats_afk_time` | `120` | Seconds without activity before a player is `afk` (0 = never). Spectators are `spec`. See **AFK**. |
| `sm_pulsestats_warmup_mode` | `0` | The warmup at the start of a map, when no points are counted: `-1` none, `0` the first round (in the games that have one), `N` the first N seconds. See **Warmup**. |
| `sm_pulsestats_teamkills` | `1` | A kill of a teammate is a **team kill**: sent as `team_kill` instead of `player_death`, so it earns no kill, headshot, streak or weapon kill, and the pack takes `TeamKillPenalty` skill away (10 by default; the teammate loses nothing and gets a death). `0` makes every kill a kill, for a mode that puts everybody on one team. Teams 0 and 1 (unassigned, spectators) are nobody's side, so a free-for-all has no team kills. |

Admin commands (RCON flag): `sm_pulsestats_status` (the connection, every player's state, and the counting
state: whether stats are counted, how many players the daemon counts, `MinPlayers`, the bot settings
and how many events have been held back, and whether the warmup is on), `sm_pulsestats_reconnect`.

## Warmup

Many servers start a map with a warmup (GunGame's first minute, the first round of a match) where kills are not
fair game. `sm_pulsestats_warmup_mode` tells the core how long it lasts:

- `0` (the default): the first round of the map. It ends at the `round_start` after the first `round_end`, so
  the warmup round's own winners count nothing either. In Team Fortress 2 and Day of Defeat: Source it is the
  "waiting for players" time, or the first round when the server has none. The other games (no rounds, or a round
  that lasts the whole map) have no such warmup: only Counter-Strike: Source, Counter-Strike: Global Offensive,
  Team Fortress 2 and Day of Defeat: Source do. Give the others a number of seconds.
- `N` above 0: the first `N` seconds after the map started.
- `-1`: no warmup, everything counts from the first second.

While it lasts the game plugins hold back every event that is only worth points (a kill, a hit, a round's
reward), exactly as below `MinPlayers`; what carries state (the map, the rounds, teams, connections) still goes
out. A plugin asks with `PulseStats_IsWarmup()` and hears the start and end through
`PulseStats_OnWarmupChanged`; `PulseStats_ShouldPushPoints` already says no during the warmup. A plugin loaded
in the middle of a map does not start one. Changing the setting during a warmup starts it again with the new value;
after it, the new value waits for the next map.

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
`PulseStats_MarkPlaying()` ([`include/pulsestats_game.inc`](../contributing/plugin-api.md#pulsestats_gameinc)). Both CS:S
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
built-in `player_state` event when it closes, which is what a pack counts an `afk_time` with (see
[Player sessions](../guides/player-sessions.md)).

## Stat changes in chat

What a player is told after an event is **the pack's**, not the plugin's: a stat's rule carries a `notification`
template per role (and `broadcast`), the daemon renders it with the values the event produced, and the plugin prints
what came back (`PulseStats_ShowConfiguredEvent`, `include/pulsestats_game.inc`). So which stats are announced, and
in which words, is edited in the pack — see [Stat event notifications](../guides/rules-time-and-notifications.md#stat-event-notifications). There is no
`sm_pulsestats_*_chat_stats` cvar any more: the plugins stopped choosing. The daemon tells the plugins which events
have a notification at all (`notify_events`, see the [Protocol](../reference/protocol.md#what-the-plugins-know-about-minplayers)),
and they wait for a reply to show only for those; a notification added in the panel reaches them with the next push.

Only one plugin may show them. The core fires `PulseStats_OnNotify` in **every** plugin that implements it, so a
second one prints the daemon's own messages (an award, a period that ended, anything a rule sent with
`player_manager.send_notification`) twice: `pulsestats_css` and `pulsestats_zombie` have it, and `pulsestats_ze`
deliberately does not, because it runs beside `pulsestats_zombie`.

CSS round outcome rewards also announce the team's actual `team_points` change globally, for example when the
Terrorists bomb the target or the Counter-Terrorists defuse it. Individual players on the rewarded team receive their
configured player-stat reward separately.
