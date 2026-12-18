# Player sessions

!!! abstract "In short"
    - A **session** is one visit of a player, from connect to disconnect, with how long they were active, AFK or spectating.
    - Rules can read the current session (`attacker.session...`) to reward playtime or a streak within one visit.


`pulsestats_player_sessions` has a row per connection of a player (live view: `disconnected_at IS NULL`). The plugin
pushes the player's state (`active`, `afk`, `spec`) and the daemon adds up the seconds of each. A heartbeat keeps
`last_seen` and these seconds (`live_seconds`) fresh every minute; after a crash, the open sessions are closed at their
last heartbeat, with the seconds known then.

**Being away.** `pulsestats_core` is the one place that decides it: no input for `sm_pulsestats_afk_time`
(default 120) is `afk`, being in no team or in the spectators is `spec`, everything else is `active`. Typing
and any client command (a menu, a vote) count as being there, not only moving and shooting, and a game plugin
adds whatever else its own game proves — both CS:S plugins call `PulseStats_MarkPlaying()` when a player hits
or kills somebody, because a sniper holding `+attack` at one angle changes neither a button nor a view and was
being marked away in the middle of playing. A plugin reads the same answer instead of timing input a second
time: `PulseStats_IsClientAfk()`, `PulseStats_GetClientState()`, `PulseStats_GetClientIdleTime()`, and the
`PulseStats_OnClientStateChanged()` forward. `sm_pulsestats_status` prints every player's state and idle time.

**Alive or dead.** `pulsestats_core` also pushes whether a player is alive right now: it reads `IsPlayerAlive`
one frame after `player_spawn` (during the event it is still false) and on `player_death`. A `player_death` the
player survives does not count: Zombie:Reloaded fires one for a human who is infected and plays on. Unlike the state
above there is nothing to add up — being alive is a question a rule asks *while* it runs, not a duration — so
the daemon keeps the flag and fires `player_alive` (`alive`, `previous`) for a pack that wants to count spawns
or deaths of its own. A game plugin gets the same answer from the `PulseStats_OnClientAliveChanged()` forward.
Somebody who just connected is **not** alive until their first spawn says so: they are in no round yet, and a
rule must not reward them for one.

## What a rule reads: `<role>.session`

Every player role of a rule carries the live session, so an expression can ask what somebody is *doing* and
not only what they have ever done:

```json
{"if": "attacker.is_alive and attacker.session.state == 'active'", "then": 1}
```

| on the role | |
|---|---|
| `.is_alive` | alive in the round right now. `false` for somebody who is not on the server |
| `.is_online` | whether they are connected at all |
| `.session` | the whole visit, or `null` when they are not connected |

| on `.session` | |
|---|---|
| `.unique_id`, `.name`, `.userid`, `.is_bot` | who they are on this connection |
| `.identity` | how they are known: `steam` (validated, or a bot), or for a client Steam has not validated `ip_match` or `unvalidated` ([`UnvalidatedPlayers`](../game-servers/configuration.md#players-steam-has-not-validated)) |
| `.is_alive` | the same flag as `<role>.is_alive`, read from the same place |
| `.state`, `.is_active`, `.is_afk`, `.is_spec` | what they are doing (see above) |
| `.team`, `.team_seconds` | which side they are on, and the seconds on each one this visit |
| `.current_team_seconds` | the seconds on the side they are on right now (0 on none) |
| `.seconds` | `total`, `active`, `afk`, `spec` so far, the state they are in right now included |
| `.state_seconds` | how long they have been in the state they are in now (AFK for 300 s...) |
| `.joined_at` | when they connected, in unix seconds like the rule's `now`: `now - player.session.joined_at` |
| `.stats` | what this visit has done: every numeric stat's **gain** since they connected (`player.session.stats.kills`), 0 when it did not move |
| `.start` | where the visit started: `.start.stats` (the values when they joined), `.start.rank` (their place then, `null` for none) and `.start.resumed` (`true` when the daemon restarted mid-visit and the numbers count from there) |

A player who is not connected reads `session: null`, `is_alive: false` and `is_online: false`, so a rule can ask
either question of anybody without checking first. The entity's own `stats` and `infos` are never shadowed by
any of it — they are the pack's namespaces.

`.stats` and `.start` are the same snapshot `!session` answers from, and are only worked out when something
reads them. They are in every place a player is read: the roles of a rule, `this`, each `server.online_players`,
the notifications and the [event listeners](rules-actions.md#doing-something-on-an-event-without-a-stat-listeners).

```json
{"if": "attacker.session.stats.kills == 10", "then": 1}
```

**Not in it on purpose:** the player's `ip` (a rule's context is what a notification interpolates, and a chat
line must not be able to print somebody's address), the session row id, and the monotonic clocks — they are not
wall-clock times, so `seconds` above is what they are for.

Each span **leaves as a built-in event** when it closes — `player_state` with `state`, `previous` and the
`seconds` the state they just left lasted — the same accounting `player_team_time` does per side of the game.
So a pack keeps its own counters as they happen rather than waiting for the disconnect to learn them: both
packs have `afk_time` and `spec_time` (durations) fed by it.

When the connection to a game server ends - the daemon restarts, the network drops, the plugin is reloaded - every
session of that server is closed, and after the next handshake the plugin announces the players who are still
there with `"resumed": true`. A resumed connect opens a new session row like any other but does not fire the
built-in `player_connect`, so the `connections` stat, the "connected from" message and any rule that runs on
joining only react to people who really joined. A player who joined while the link was down was never announced,
so their push is a normal connect. Every connect also says whether the player is `alive` at that moment, so the
survivors of a round still win it after a daemon restart in the middle of it. This needs a `pulsestats_core` and a
daemon of the same version: with an older one of either, a resumed player counts as dead until their next death and
spawn.
