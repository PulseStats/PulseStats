# Writing a game plugin

!!! abstract "In short"
    - How to support another Source game: a small SourcePawn plugin that sends that game's events, plus a game pack
      that says what they count.
    - A plugin needs `<pulsestats>` (and `<pulsestats_game>` for the game helpers), **not sm-json**: events are a
      `PulseStatsEvent`, requests and replies a `PulseStatsJson`, and `pulsestats_core` builds and reads the JSON for them.

## The pack, not the plugin, says what is counted

The plugin only reports what happens. What an event is worth, which stats and infos exist, which notifications are
sent: that is the game pack (`games/*.json`), loaded into the server from the panel (**Load a pack**) or imported
into the game's defaults (`tools/import_pack_to_defaults.py`). Every event a plugin sends, and every key of its data,
must be declared in the pack: `tests/test_plugin_contract.py` checks it for the plugins in this repository. A new
game also gets a line in `pulsestats/plugin_packages.json` (its release download, `pulsestats-plugins-<game>.zip`) and
in [Install for your game](../game-servers/install-by-game.md): `tests/test_plugin_packages.py` checks both.

## Sending an event

```sourcepawn
#include <sourcemod>
#include <multicolors>          // pulsestats_game.inc prints the notifications with it
#include <pulsestats>
#include <pulsestats_game>

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
    // an event that is only worth points: not while the daemon counts nothing (MinPlayers), nor in the warmup.
    // Ask before building it, and only for events whose whole purpose is points: what carries state (a map,
    // a round, a team, the scoreboard) is always sent.
    if (!PulseStats_ShouldPushPoints("player_hurt"))
        return;

    PulseStatsEvent data = new PulseStatsEvent("player_hurt");
    if (!data.SetClient("attacker", GetClientOfUserId(event.GetInt("attacker"))))
    {
        data.Cancel();                                  // no PulseStats id (world, not authorized yet): nothing sent
        return;
    }
    data.SetInt("damage", event.GetInt("dmg_health"));
    data.Send();                                        // queued, numbered, sent again after a reconnection
}
```

- `SetString`, `SetInt`, `SetFloat`, `SetBool` and `SetClient` (the client's SteamID64, or `BOT_<name>`) fill
  the data; it is at most 767 bytes once encoded.
- Every event that is created is either sent or cancelled: both free it.
- Events are queued and sent in batches. While the daemon is unreachable the queue keeps the most recent ones
  (`sm_pulsestats_queue_size`) and sends them after the reconnection; the daemon ignores the ones it already had.
- A player emptying a magazine is ten `player_hurt` a second: `pulsestats_game.inc` adds hits up per attacker, victim,
  weapon and hit group (`PulseStats_InitHits`, `PulseStats_AddHit`, `PulseStats_TakeHits`) and buffers the chat
  (`PulseStats_HookChat`). `pulsestats_css.sp` shows how they are used.

## A Source game: the shared stream

Most of a Source game's plugin is the same from one game to the next: the kills and the hits, the shots, the kill
streaks, the rounds, the teams, the scoreboard, the map, the chat. That part is one module,
`sourcemod/scripting/pulsestats_source/stream.sp`, and a game plugin includes it and adds only what its game has of
its own:

```sourcepawn
#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_mygame"      // its cfg/sourcemod/ file
#define PS_GAME_START                           // it has a Game_OnPluginStart()

#include "pulsestats_source/stream.sp"

void Game_OnPluginStart()
{
    HookEvent("flag_captured", Event_FlagCaptured);
}

public void Event_FlagCaptured(Event event, const char[] name, bool dontBroadcast)
{
    Stream_PushAction("flag_captured", GetClientOfUserId(event.GetInt("userid")));
}
```

The module owns `OnPluginStart`, `OnMapStart`, `OnClientDisconnect` and the other forwards, and calls the plugin
back where it says so: each `PS_GAME_*` defined before the `#include` is a function the plugin has. The list, with
what each one is for, is at the top of `stream.sp` (the weapon of a kill, a headshot, the team names, the damage of
a hit, the spawn, the death, the round start and end...). It pushes with:

- `Stream_PushAction(name, attacker)` and `Stream_PushPlayerAction(name, attacker, victim)`: an action of a player
  (and of their victim), with the map. Only while points are counted.
- `Stream_PushTeamReward(name, team)`: one event naming a team, for the pack to reward each of its players.
- `Stream_TeamName(team, buffer, maxlen)`: a team's target name, as every event of the stream names it.

Its pack extends `games/source_default.json` (`"extends": "source_default.json"`) and adds the game's teams,
weapons and actions.

## Showing the notifications

`Send()` (or `Send(true)`) asks for the notifications the pack's rules render for the event, when it has any. They
reach `PulseStats_OnNotify`, together with those of the events the daemon fires itself (`period_end`, `award_given`,
`player_connect`...). The game plugin prints them, and only one plugin on a server may:

```sourcepawn
public void PulseStats_OnNotify(const char[] event_name, const char[] result)
{
    PulseStats_ShowConfiguredEvent(event_name, true, result, 0);   // {"event": "...", "notifications": [...]}
}
```

`Send(false)` sends the event without asking for them.

## Requests and replies

A request is a `PulseStatsJson` (an object) or a `PulseStatsJsonArray` (an array), from `pulsestats.inc`: the core
builds, parses and encodes them, the plugin holds their ids. `PulseStats_SendJson` encodes a request, sends it and
closes it; `PulseStatsJson.Parse` reads the reply:

```sourcepawn
void AskRank(int client, const char[] id)
{
    PulseStatsJson get = new PulseStatsJson();
    get.SetString("type", "rank");
    get.SetString("entity_type", "player");
    get.SetString("target_name", id);
    PulseStats_SendJson("get", get, OnRank, GetClientUserId(client));
}

public void OnRank(int request_id, bool success, const char[] response, any userid)
{
    PulseStatsJson reply = PulseStatsJson.Parse(response);
    PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
    int client = GetClientOfUserId(userid);
    if (result != null && client > 0)
        PrintToChat(client, "You are #%d of %d", result.GetInt("position", 0), result.GetInt("total", 0));
    PulseStats_CloseJson(reply);                         // the whole reply: "data" goes with it
}
```

What a plugin holds:

- An object or an array it **creates** (`new PulseStatsJson()`, `new PulseStatsJsonArray()`, `PulseStatsJson.Parse`) is a
  root: close it with `Close()` or `PulseStats_CloseJson` (not `delete`: the handle is the core's).
- One it **gets** out of another (`GetObject`, `PulseStats_GetJsonArray`) is a part of that root and is freed with it.
- A root put into another with `SetObject` / `PushObject` becomes a part of it.
- A value used after its root was closed is a native error, and whatever a plugin still holds is freed when it is
  unloaded.

The requests themselves (`register`, `push`, `get`, `trigger`, `edit`) are in [Protocol](../reference/protocol.md).
`RequestManager.Get` and the others also take the request's JSON as text, for a plugin that has it already.

## An event's own result

To know what one event did (what a player's skill became after this kill), queue it with `PulseStats_PushEvent`
and a callback: it runs once, when the daemon answered the push that carried it (or with `success = false` when the
connection was lost first, or the queue was full).

```sourcepawn
PulseStatsJson data = new PulseStatsJson();
data.SetClient("attacker", attacker);
data.SetClient("victim", victim);
char encoded[768];
data.Encode(encoded, sizeof(encoded));
data.Close();
PulseStats_PushEvent("player_death", encoded, OnDeathReport);

public void OnDeathReport(const char[] name, bool success, const char[] result, any data)
{
    // result: {"seq": 42, "status": "processed", "changes": [{"entity_type": "player", "target_name": "7656...",
    //          "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 1005}, ...]}
}
```

`changes` has the stats that notifications have.

## A plugin that is not a game plugin

A plugin that only sends events of its own (srcdslab's BossHP sends its boss fights this way) needs `<pulsestats>`
alone: `PulseStatsEvent` and `Send()`, with the events declared in the pack. Check that the core is loaded first:

```sourcepawn
if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") != FeatureStatus_Available)
    return;
```
