# Chat, hits and shots

!!! abstract "In short"
    - Busy events (every bullet, every chat line) are **batched** by the plugins so the daemon is not flooded. This page explains how, and what is sent while too few players are online.


## Chat logging

`PulseStats_HookChat()` (`include/pulsestats_game.inc`, called once from each game plugin's `OnPluginStart`) hooks the
`player_chat` game event and buffers chat lines locally instead of pushing one event per line: `sm_pulsestats_chat_batch_interval`
(default `5.0` seconds) is how often the buffer is flushed as `chat_message` events, so a chat flood cannot spike the
event rate the way `player_hurt` damage would without its own batching. Each message becomes a `chat` entity
(`entity_types` in the pack: `{"keep_in_memory": false}`) — the daemon writes it once and evicts it from the cache
right after, it does not keep every chat message resident the way it does weapons or maps. `get entity chat <id>`
still finds an evicted one; it is a database read instead of a cache hit.

**Not keeping the chat.** Two switches, for two places:

- `sm_pulsestats_chat 0` on the game server (in the game plugin's config, `cfg/sourcemod/`): the plugin sends no
  chat line at all, so nothing of the chat leaves the server. Lines still in the buffer when it is turned off are
  dropped.
- In the panel, the `chat_message` event of the server turned off (`is_active`): the daemon drops every chat line it
  receives. It stays off when the pack is loaded again, unless that pack names `is_active` itself.

The chat already kept is the `chat` entities of the server: hide the type in the panel, or delete them.

## Hits and shots

A burst of a P90 is ten `player_hurt` a second, and each one used to be an event of its own: a seq in the core's
queue, a row in the daemon's event log, a pass of every `player_hurt` rule. Both CS:S plugins add them up instead
(`PulseStats_InitHits` / `PulseStats_AddHit` / `PulseStats_TakeHits` in `include/pulsestats_game.inc`): one line per
attacker, victim and hitgroup - and weapon in ZE, whose pack counts damage per weapon - with the number of `hits` and
the summed `damage`, sent as one `player_hurt` every `sm_pulsestats_hits_interval` seconds (default `1.0`, between
`0.1` and `10`). `pulsestats_css` does the same with `weapon_fire`: one event per shooter with `shots`. The packs count
`event.hits` and `event.shots`, so the totals are the ones one event per hit would give ([Protocol](../reference/protocol.md)).

**MinPlayers.** The daemon counts no stats while fewer than `MinPlayers` are on the server, and it says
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
