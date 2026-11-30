# Plugin configuration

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

Admin commands (RCON flag): `sm_pulsestats_status` (the connection, every player's state, and the counting
state: whether stats are counted, how many players the daemon counts, `MinPlayers`, the bot settings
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
`sm_pulsestats_*_chat_stats` cvar any more: the plugins stopped choosing.

Only one plugin may show them. The core fires `PulseStats_OnNotify` in **every** plugin that implements it, so a
second one prints the daemon's own messages (an award, a period that ended, anything a rule sent with
`player_manager.send_notification`) twice: `pulsestats_css` and `pulsestats_zombie` have it, and `pulsestats_ze`
deliberately does not, because it runs beside `pulsestats_zombie`.

CSS round outcome rewards also announce the team's actual `team_points` change globally, for example when the
Terrorists bomb the target or the Counter-Terrorists defuse it. Individual players on the rewarded team receive their
configured player-stat reward separately.
