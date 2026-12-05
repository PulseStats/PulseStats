# Plugin API (includes)

What a SourceMod plugin uses to talk to PulseStats. Both files ship in `sourcemod/scripting/include/`; put them
next to SourceMod's includes to compile against them. Neither needs sm-json: only `pulsestats_core` does. How to use them: [Writing a game plugin](writing-a-game-plugin.md).

| Include | What it is |
|---|---|
| [`pulsestats.inc`](#pulsestatsinc) | The natives and forwards of `pulsestats_core`: the connection, requests, events, players, AFK state, MinPlayers. `PulseStatsEvent` is an event, `PulseStatsJson` / `PulseStatsJsonArray` a request or a reply (sm-json's `JSON_Object` / `JSON_Array` by other names, held by the core). A plugin that only sends events (srcdslab's BossHP does) needs this file and nothing else. |
| [`pulsestats_game.inc`](#pulsestats_gameinc) | Helpers for game plugins: the map and team infos, batching hits and shots, chat logging, showing the daemon's notifications in chat (needs `<multicolors>`). |

The listings below are the files themselves, as they are in the repository.

## `pulsestats.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats.inc"
```

## `pulsestats_game.inc`

```c
--8<-- "sourcemod/scripting/include/pulsestats_game.inc"
```
