# PulseStats SourceMod plugins

| Plugin | What it does |
|---|---|
| `pulsestats_core` | The connection to the daemon (token, heartbeat, reconnection), the event queue, and player connect / disconnect / active-afk-spec for every game. Game plugins use its API: [`include/pulsestats.inc`](scripting/include/pulsestats.inc). |
| `pulsestats_css` | Counter-Strike: Source: `player_death`, `player_hurt`, `round_end`, `map_start`, `map_end`, the server's `current_map` info, and player team entity infos (`ct`, `t`, `spec`). |
| `pulsestats_css_ze` | CS:S Zombie Escape with zombiereloaded: the same events plus `player_infect`; human → zombie damage is added up and sent once a second. Team entities use `Humans` and `Zombies` labels. Use it **instead of** `pulsestats_css`. |

## Build

CI compiles them on every pull request (workflow *SourceMod plugins*, a warning fails the build: `spcomp -E`); the `.smx` files are in the run's `pulsestats-plugins` artifact.
The Python tests also read the plugins' source (`tests/test_plugin_contract.py`): a game plugin keeps its schema in
`#define FALLBACK_SCHEMA "..."` and its pack file as the default of a `sm_<name>_pack` cvar, and every event and info it
sends must be registered both with the pack and without it.

To build them yourself with SourceMod 1.12, put these includes next to SourceMod's:
- [sm-json](https://github.com/clugg/sm-json) v5.0.2 (`json.inc` and `json/`),
- [`socket.inc`](https://github.com/srcdslab/sm-ext-socket) of srcdslab/sm-ext-socket,
- for the ZE plugin, [`zombiereloaded.inc` and `zr/`](https://github.com/srcdslab/sm-plugin-zombiereloaded/tree/master/src/addons/sourcemod/scripting/include),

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
   `pulsestats_core.smx` and `pulsestats_css.smx` (or `pulsestats_css_ze.smx`) into `addons/sourcemod/plugins/`.
3. **The pack.** Copy `games/css.json` of this repository to `addons/sourcemod/configs/pulsestats/css.json`. On every connection the
   plugin registers it (entity types, stats, events, and the `css_zescape.*` config defaults), so you do not need to clone defaults in
   the database. Without the file only the events are registered: they are logged, but no stat counts them.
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
| `sm_pulsestats_afk_time` | `120` | Seconds without input before a player is `afk` (0 = never). Spectators are `spec`. |

Admin commands (RCON flag): `sm_pulsestats_status`, `sm_pulsestats_reconnect`.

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
    JSON_Object data = new JSON_Object();
    PulseStats_SetClient(data, "attacker", GetClientOfUserId(event.GetInt("attacker")));
    data.SetInt("damage", event.GetInt("dmg_health"));
    PulseStats_PushJsonEvent("player_hurt", data);       // queued, numbered, sent again after a reconnection
}
```

Requests (`RequestManager.Register / Push / Get / Trigger / Edit / Ping`) take the JSON of the request's section and an optional
callback `(int request_id, bool success, const char[] response, any data)`.
