# Plugin API (includes)

What a SourceMod plugin uses to talk to PulseStats. Both files ship in `sourcemod/scripting/include/`; put them
next to SourceMod's includes to compile against them. Neither needs sm-json: only `pulsestats_core` does. How to use them: [Writing a game plugin](writing-a-game-plugin.md).

| Include | What it is |
|---|---|
| [`pulsestats.inc`](#pulsestatsinc) | The natives and forwards of `pulsestats_core`: the connection, requests, events, players, AFK state, MinPlayers. `PulseStatsEvent` is an event, `PulseStatsJson` / `PulseStatsJsonArray` a request or a reply, built and read through the core. A plugin that only sends events (srcdslab's BossHP does) needs this file and nothing else. |
| [`pulsestats_game.inc`](#pulsestats_gameinc) | Helpers for game plugins: the map and team infos, batching hits and shots, chat logging, showing the daemon's notifications in chat (needs `<multicolors>`). |

The listings below are the files themselves, as they are in the repository.

## The ranking pause of an event

For a plugin that runs events and must stop the ranking while one is on ([Pausing the ranking for an
event](../game-servers/configuration.md#pausing-the-ranking-for-an-event)):

| | |
|---|---|
| `bool PulseStats_SetRankingPaused(bool paused)` | Pause or resume, at once: the events queued after the call are on the new side. True when the state changed. Pausing while paused only renews the pause (`sm_pulsestats_pause_map_grace`); no second message, no forward. |
| `bool PulseStats_IsRankingPaused()` | Whether it is on. |
| `int PulseStats_GetRankingPausedSince()` | Unix time it began, 0 when it is off. |
| `forward PulseStats_OnRankingPauseChanged(bool paused)` | After every real change (never on a renewal). A game plugin drops here what it was adding up and has not sent. |

The three natives are optional (`MarkNativeAsOptional`): check `GetFeatureStatus` before calling them, an older core
has none. There is one pause for every writer - the cvar, the command and the natives - and the last one wins: a
plugin that wants to leave an admin's manual pause alone resumes only a pause its own call started (the call
returned true). `PulseStats_ShouldPushPoints` already says no while it is on.

## `pulsestats.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats.inc"
```

## `pulsestats_game.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats_game.inc"
```
