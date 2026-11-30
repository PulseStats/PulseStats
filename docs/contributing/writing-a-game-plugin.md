# Writing a game plugin

!!! abstract "In short"
    - How to support another Source game: a small SourcePawn plugin that sends that game's events, plus a game pack that says what they count.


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
    // an event that is only worth points: not while the daemon counts nothing (MinPlayers). Ask before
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
each event that has one, and the daemon's reply has a report per event, matched by seq ([Protocol](../reference/protocol.md)). The callback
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
