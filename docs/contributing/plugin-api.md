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

## Who a client is

Every event names a player by the id the daemon knows them by, and `PulseStats_GetClientId(client, buffer,
maxlen)` is what a plugin calls for it: a SteamID64, `BOT_<name>` for a bot, and for a human Steam has not
validated whatever the server's `UnvalidatedPlayers` made of them ([Players Steam has not
validated](../game-servers/configuration.md#players-steam-has-not-validated)) - the player their address belongs
to, `ANON_<userid>`, the SteamID their client gave, or nothing.

| | |
|---|---|
| `bool PulseStats_GetClientId(int client, char[] buffer, int maxlen)` | The id, false when the client has none. A stock: with a core that has the native below it asks the core, with an older one it is the validated id, as before (whether the native is there is checked once per game tick, not at every call). |
| `PulseStatsIdentity PulseStats_GetClientIdentity(int client, char[] buffer, int maxlen)` | The same id, and how the daemon knows it: `PulseStatsIdentity_Steam` (validated, or a bot), `_IpMatch`, `_Anonymous`, `_Unvalidated`, or `_None` with an empty buffer. Optional: check `GetFeatureStatus` first. |
| `bool PulseStats_GetClientSteamId(int client, char[] buffer, int maxlen)` | Only the validated SteamID64 (or `BOT_<name>`), for a plugin that must never act on anything else. |

The core's `PulseStatsEvent.SetClient` and `PulseStatsJson.SetClient` use the same id. A game plugin compiled
before this keeps the validated id for the events it names itself, so recompile the game plugins with the new
include for the players counted this way to be named in all of them.

## `pulsestats.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats.inc"
```

## `pulsestats_game.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats_game.inc"
```
