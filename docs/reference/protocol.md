# Game server protocol

!!! abstract "In short"
    - How a game server talks to the daemon over TCP: the handshake, requests, events and replies.
    - You only need this to write a plugin for another game or a tool that pretends to be a game server.


TCP, both directions: **4 bytes big-endian length + a UTF-8 JSON object** (at most 1 MB). Bytes that are not valid
UTF-8 (a player name cut in the middle of a character) and lone surrogate escapes (`"\ud800"`) are read as U+FFFD;
`NaN`, `Infinity` and numbers too large for a double are read as `null`. An event `seq` is at most 2^63 - 1.

**Handshake.** The first frame is the token, at most 4 KB; a wrong token closes the connection. After 5 wrong tokens in a
minute from one IP, the tokens of that IP shorter than 32 characters are refused for a minute without being checked; a
token the website generated (43 characters) still gets in, so one bad client does not lock out the other game servers
of its IP. A connection that closes or times out before its hello is not a wrong token. At most 16 connections from
one IP (256 in all) may be waiting for their handshake.

```json
→ {"token": "the-server-token", "version": 1}
← {"success": true, "id": 1, "version": 1, "last_seq": 41, "heartbeat": 40.0, "config_count": 6, "config": {"css_zescape.human_damage_points": 1},
   "main_player_stat": "skill",
   "counting": {"counted": true, "players": 7, "min_players": 4, "min_players_active": true, "min_players_bot": false, "include_bots_players": false, "include_bots_involed": false, "ignore_min_players": ["boss_start", "boss_dead"],
                "notify_events": ["player_death", "player_hurt"]},
   "ranking_pause": true}
```

`ranking_pause` says the daemon knows [the ranking pause of an event](#the-ranking-pause-of-an-event); a plugin
connected to a daemon that does not say it sends none of its paused events.

`counting` is [what the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers), sent again on
its own whenever it changes.

**Requests.** `{"request_id": n, "method": "<method>", "<method>": {...}}`. Every request gets a reply
`{"request_id": n, "success": true, "data": {...}}` or `{"request_id": n, "success": false, "error": {"message": "..."}}`,
unless it carries `"ack": false`. Send a `ping` at least every `heartbeat` seconds.

**Messages from the daemon.** A frame with a `method` and no `request_id` is not a reply:
`{"method": "notify", "success": true, "notify": {"event": "award_given", "notifications": [{"recipient": "player",
"target_name": "7656...", "message": "..."}]}}` brings the notifications of an event the daemon fired itself
([Period events](../guides/periods-and-awards.md#period-events)), and the messages the rules of any event sent with
[`player_manager.send_notification`](../guides/rules-actions.md#sending-a-message-from-a-rule-player_managersend_notification).
`success: true` keeps an older core plugin quiet. `{"method": "counting", "success": true, "counting": {...}}` is
the other one it sends by itself: `MinPlayers` and whether anything is being counted
([What the plugins know about MinPlayers](#what-the-plugins-know-about-minplayers)).

| Method | Body | Reply `data` |
|---|---|---|
| `register` | `{"type": "entity_type" \| "info" \| "stat" \| "event" \| "config" \| "bundle", "<type>": {...} or [...]}` | `{"ids": [...]}` / `{"registered": n}` |
| `push` | `event`, `player`, `server`, `entity`, `entity_stat` or `info`, see below | depends on the type |
| `get` | `{"type": "entity", "entity_type": "player", "target_name": "7656..."}` | `stats`, `infos`, `name`, `display_names`, and `favourites.<group>` (a player's favourite map among them). With `"breakdown": "map"` also `breakdown`: what the player did on the map being played (`"breakdown_target"` names another) - `periods`, `seconds`, `stats` and their `display_names` |
| | `{"type": "leaderboard", "entity_type": "player", "stat_key": "kills", "limit": 10, "offset": 0}` | `entity_type`, `stat_key`, `display_name`, `rows`, and `type_name`: what was ranked. A **filter sub-type** (`"entity_type": "nemesis_maps"`) is its super type narrowed by its rule: `entity_type` is then the super type (each row is a map) and `subtype` the one asked for. A **group** type (`country`, `clan`) without `stat_key` answers as `get groups`. With `"group": {"entity_type": "clan", "target_name": "..."}` only the members of that clan or country are ranked, by any stat `get group` marks `rankable`; the reply names the group in `members_of` and prints each value in `text` |
| | `{"type": "group", "entity_type": "clan", "player": "7656..."}` (or `"target_name"`: the clan) | one clan or country: `name`, `url`, `members`, its `position` among `total` by its members' stat as the website ranks it (`stat_key`, `display_name`, `value`; `ranking` says `average` - what one member holds on average, the default - or `total`, from the type's `data.group_ranking`), `group: true`, and `stats`: every visible stat of its players together, the way the website's "Their stats" tab shows it - each with `value`, `average` (per player, for a stat that adds up) and both printed, `text` and `average_text`. The server's main stat comes first, and each has its `category` (the pack's category group, title-cased, or null) and `rankable`: its members can be ranked by it (`get leaderboard` with this `group`). Also: `members_type` (`code`, `display_name`: "Players"), `members_stat` and `members_list` - the members best first by their type's main stat (`target_name`, `name`, `value`, `text`; up to `members_limit`, 50 by default, 100 at most; hidden ranks left out) -, `favourites` (`label`, `entity_type`, `target_name`, `name`: the members' favourites together) and `infos` (the group's own visible infos: `display_name`, `text`). `get entity` on a group type answers this |
| | `{"type": "groups", "entity_type": "country", "limit": 10}` | the best clans or countries by what their players did, ranked as on the website (their average by default, or their total: `ranking`), in the shape of a leaderboard (`rows`, each with `members`), with `group: true` and `total` |
| | `{"type": "server"}` | the server (`name`, `short_name`, `players`, `max_players` (the slots a player can take: SourceTV's is not one), `stats`, `infos`), its config, `main_player_stat`, the time, and `online_players`: who `players` counts, oldest connection first, each `{"target_name", "name", "team"}` |
| | `{"type": "counting"}` | whether the stats are counted right now: `server.counting` as a pack reads it - `counted`, `players`, `min_players`, `needed`, `active_only`, `bots`, `paused`, `warmup`, `reason` (`""` while they are counted, else `event`, `stat_pause`, `warmup` or `min_players`) and `pause_name` (the stat pause's). `"warmup": true/false` says the plugin's own warmup |
| | `{"type": "points"}` | what each action gives on the map being played, with the players on (`!pointsinfo`): `map`, `map_name`, `players` and `groups`, each `{"group", "name", "lines": [{"label", "value"}]}`, from the pack's `<prefix>.points_list.<group>` or the pack's `skill.<event>` amounts |
| | `{"type": "rank", "entity_type": "player", "target_name": "7656..."}` | `position` and `total` in the stat's leaderboard, with `value` and `hidden`. Without `stat_key` it is the stat the server ranks by, so it is the same ranking `!top` and the website show. `position` is null for somebody who hides their rank and for an entity whose stat has no value: both mean "no position", which is not 0th. `badge` is the name of the badge they wear (null without badges) |
| | `{"type": "badge", "target_name": "7656..."}` | A player's badge (`!badge`): `badge` (the one worn, null for none) and `next` (the one above it, null at the top), each with `name`, `place` on the ladder, `stat_key`/`stat_name`, `needed` and the player's `value` (and both as `needed_text`/`value_text`, printed); `badges` is how many there are. `ladders` has the same for every ladder the player climbs (the badges, the playtime badges...), each with its `info_key`, `name` (the player info's: "Playtime badge") and `entity_type`; the top-level fields are the first ladder's. A server without badges answers with an error |
| | `{"type": "badges"}` | Every badge of the server (`!badges`): `ladders`, each with its `entity_type`, `name`, `players` (how many wear one of its badges) and `badges`, lowest first - `target_name`, `name`, `place`, `stat_key`/`stat_name`, `needed`/`needed_text`, `players` and `rank_stat`. Who wears one: `get leaderboard` with `"group": {"entity_type": <ladder>, "target_name": <badge>}` and that `rank_stat`. A server without badges answers with an error |
| | `{"type": "awards", "entity_type": "player", "target_name": "7656...", "limit": 10}` | `rows`: the awards they have won, newest first, each with its `rank_position`, `value`, the `period_kind` and the `scope_target` it was won on (the map), and `won_at` as unix seconds; plus `total`. An award whose definition was deleted keeps its key as its name |
| | `{"type": "period", "kind": "map", "target_name": "7656..."}` | the period running **now**, from the daemon's memory: how long it has been open, how many players, `gained` (what that entity has gained since it opened) and `awards` (what it would give if it closed here, from the same `compute_awards` that really gives them; a player who hides their rank or profile keeps the place as *Hidden player*, with a null `target_name`). `open_kinds` lists every window that is open, so a menu can offer "today" too. Without `kind`, the finest open period — the map |
| | `{"type": "session", "target_name": "7656..."}` | what that player has done **since they connected**, from the session in memory: `seconds` (total / active / afk / spec) and `team_seconds`, `changes` (every stored, visible stat that moved, biggest movement first, each with `old`, `new`, `gain` and the printed `display` / `display_gain`), and `rank` - the stat the server ranks players by, their `value` and its `gain` this visit (`display_gain` printed), their `position` and `total` now (`hidden` when they hide it from this viewer), the `start` they connected on and `moved`, **positive for places gained**. `counted_from` is `connect`, or `resume` when the daemon was restarted mid-visit and the numbers count from there. A player who is not connected is an error, not an empty answer: a period is a map, a day or a week, and a visit is none of those |
| | `{"type": "compare", "targets": ["7656...", "7656..."], "all_stats": false}` | two to four players side by side (`!compare`, the website's Compare page): `targets` is a list or one comma separated string. `players` (each with `name`, `online`, `rank` - `position`, `total`, `hidden`, `text` -, `playtime`/`playtime_text`, `awards_total`, `awards_first`, `first_joined`/`last_seen` unix seconds and their `_text`), `facts` (the "who they are" rows: rank, playtime, awards, first joined, last seen) and `stats` (the main and leaderboard stats, or every visible one with `all_stats`; `stat_count` says how many there are), each row with `texts` per player and `best`, the indexes of its leaders (the highest value; nobody on a tie). `rows_led` counts the stat rows each one leads, and `head_to_head.events` what they did to each other per event type with an attacker and a victim who are both players, `counts` of `attacker`/`victim` (indexes) and `times`. A hidden profile refuses the comparison to anybody but them and an admin; a hidden rank reads `hidden` |
| `trigger` | `{"event": "player_death", "data": {...}}`: process one event now (no `seq`) | `changes`: old and new value of each stat |
| `edit` | change part of a definition or set values, see below | `id` and `fields` / the values |
| `ping` | none | `{"pong": <time>}` |

Registering the same definition again is free (nothing is written), so a plugin registers its schema on every connection.

```json
{"method": "push", "push": {"type": "event", "sent_at": 1761730003, "events": [
    {"name": "player_death", "seq": 42, "time": 1761730000, "data": {"attacker": "76561198000000001", "victim": "76561198000000002", "weapon": "ak47", "headshot": true}}]}}
{"method": "push", "push": {"type": "player", "action": "connect", "player": {"unique_id": "76561198000000001", "name": "Alice", "ip": "198.51.100.7", "userid": 12, "bot": false}}}
{"method": "push", "push": {"type": "player", "action": "connect", "player": {"unique_id": "76561198000000001", "name": "Alice", "userid": 12, "resumed": true, "alive": true}}}
{"method": "push", "push": {"type": "player", "action": "name", "player": {"unique_id": "76561198000000001", "name": "Alice renamed"}}}
{"method": "push", "push": {"type": "player", "action": "state", "player": {"unique_id": "76561198000000001", "state": "afk"}}}
{"method": "push", "push": {"type": "player", "action": "alive", "player": {"unique_id": "76561198000000001", "alive": true}}}
{"method": "push", "push": {"type": "player", "action": "clan", "player": {"unique_id": "76561198000000001", "clan_id": "4242", "clan_tag": "EOD |", "clan_name": "Elite Of Dust"}}}
{"method": "push", "push": {"type": "player", "action": "disconnect", "player": {"unique_id": "76561198000000001"}}}
{"method": "push", "push": {"type": "player", "action": "unvalidated", "player": {"userid": 14, "name": "Dana", "ip": "198.51.100.9", "alive": true}}}
{"method": "push", "push": {"type": "player", "action": "connect", "player": {"unique_id": "76561198000000004", "name": "Dana", "userid": 14, "identity": "ip_match", "ip": "198.51.100.9", "alive": true}}}
{"method": "push", "push": {"type": "player", "action": "validated", "player": {"unique_id": "76561198000000004"}}}
{"method": "push", "push": {"type": "server", "server": {"max_players": 64, "hostname": "My ZE server"}}}
{"method": "push", "push": {"type": "server", "server": {"max_players": 64, "ranking_paused": true, "paused_since": 1761730000}}}
{"method": "push", "push": {"type": "entity", "entity_type": "boss", "target_name": "ze_boss_mako", "display_name": "Mako", "image": "/img/bosses/mako.png"}}
{"method": "push", "push": {"type": "entity", "entity_type": "boss", "entities": [{"target_name": "ze_boss_mako", "display_name": "Mako"}, {"target_name": "ze_boss_tyrant", "display_name": "Tyrant"}]}}
{"method": "push", "push": {"type": "entity_stat", "entity_type": "player", "target_name": "7656...", "stat_key": "points", "operation": "increment", "value": 5}}
{"method": "push", "push": {"type": "info", "entity_type": "server", "info_key": "current_map", "value": "de_dust2"}}
```

For the `server` entity type (`push entity_stat`, `push info`, `edit entity`, `get entity`), `target_name` can be left
out: it is always the server that sends the request, and another name is refused.

- **Entities** (up to 200 per push): "this thing exists, and here is what it is called". A plugin could already
  push a stat or an info for a boss - which creates a nameless row when the type has `auto_create`, and nothing at
  all when it does not - but it had no way to say that `ze_boss_mako` should read **Mako**, so a display name could
  only be set in the panel. `display_name`, `image` and any other `data` key go in with the row, and `stats` /
  `infos` set starting values through the same path an `edit entity` uses (so the stats' limits hold).
  `auto_create` is not consulted: that flag stops *events* from inventing rows for every name they mention, which
  is a guess, where a plugin naming an entity outright is a statement. An entity that already exists keeps its
  stored `data` unless `overwrite: true` is sent, so re-sending a pack on every connect cannot revert a name
  somebody fixed in the panel. Players and the server entity are refused (one is created on connect, the other
  already exists). The reply is `{"created": n, "results": [...]}`, one entry per entity, so one bad name does not
  lose the good ones.
- **Players Steam has not validated** (#737, the server's `UnvalidatedPlayers`, see [Players Steam has not
  validated](../game-servers/configuration.md#players-steam-has-not-validated)): `pulsestats_core` sends
  `unvalidated` for a human still without a validated SteamID 10 seconds after joining, once per connection to the
  daemon, with `userid`, `name`, `alive`, `resumed`, and only what the setting needs - `ip` for `1`, `steamid`
  (what `GetClientAuthId(..., validate = false)` returns, a SteamID64 or nothing) for `1` and `3`: with `1` it
  is only ever a reason to refuse (`other_account`), with `3` it is the identity. One player per push. The reply
  is the id their events go by: `{"accepted": 1, "mode": 1, "identity": "ip_match", "unique_id": "7656..."}`,
  `{"accepted": 1, "mode": 2, "identity": "anonymous", "unique_id": "ANON_14"}` (no session: the name of their
  events, which count for the others), `{"accepted": 1, "mode": 3, "identity": "unvalidated", "unique_id":
  "7656..."}`, or `{"accepted": 0, "mode": 1, "reason": "..."}` (`off`, `no_address`, `no_match`, `ambiguous`,
  `hidden`, `stale`, `online`, `other_account`, `no_id`, `bot`, `invalid`, `error`) and they stay ignored. An
  `ip_match` or `unvalidated` id is an **offer**: nothing is open under it until the core takes it with a
  `connect` for that `userid` carrying `"identity": "ip_match"` or `"unvalidated"`, within 60 seconds, under the
  same value of the setting (not after it changed, even back to the same value), and while that player is online
  on no server. A `connect` with an identity and no such offer is refused (`"accepted": 0`), and so is a
  `connect` whose `identity` is anything but absent, `null`, `"steam"`, `"ip_match"` or `"unvalidated"`. A client
  Steam validates while the answer is on its way is announced as who they are and the offer is simply not taken:
  one connection, no session under the guess. The core names nobody by an offered id (no event carries it) until
  the daemon answered that `connect` with `"accepted": 1`. Events are built with the id the client has at that
  moment and keep it: one held at a server start (`sm_pulsestats_start_hold`) goes later with that id, as a
  player's events do after they left. A validated `connect` of a player on one server ends a guessed or
  unvalidated session of the same id on the daemon's other servers, and events naming that id there are no
  longer credited to them until it has a session there again. A
  question refused (`success: false`, the rate limit) or answered `error` is asked again 30 s later, three
  times at most per client and connection. The core names them by that id from then on
  (`PulseStats_GetClientIdentity`), and closes it with a `disconnect` like any id: when they leave,
  when another value of the setting asks for something else, when the real owner of a guessed id joins, or when
  Steam validates them as another account (then their own `connect` follows). Steam validating them as the very
  account of their session is `validated`: the session goes on, as a validated one. `ANON_<userid>` is never a
  player: a `connect`, an `entity_stat` or an event role cannot create one. In an event it is a stand-in: a
  player with the type's initial values and `anonymous: true`, which the rules of its role run on so the others'
  formulas and messages read right, and which is thrown away with the event (nothing of it is stored, reported or
  counted in a period; the event log keeps the name in the event's data, with no participant row). A `viewer_id`
  is never taken for the player themself (a hidden profile, `privacy`, their own hidden rank) when it is
  an `ANON_` name or the id of a session opened this way.
- **Clans**: `clan_id` is the player's `cl_clanid`, sent on `connect` and by the `clan` action when it changes; `"0"`
  is no clan. A player's clan changes at most once every 5 minutes, reconnects included: a change that comes sooner
  is answered `"accepted": 0` and applied when its turn comes if they are still connected, the latest one winning.
  Going back to the clan they have or just left, or to none, is never held back. `pulsestats_core` sends a change once
  the player is in game and it has not moved for 3 seconds, so a map load is not a change. Steam is asked about two groups at a time.
  `clan_tag` and `clan_name` (optional, on `connect` and `clan`) are what the game says the group is called: a
  CS:S or CS:GO client sends them itself (`ClanTagChanged`), and pulsestats_core passes them on. They name the clan
  while Steam has not answered about it, or for good when it never does (steamcommunity.com unreachable, a private
  group), the way HLstats names a clan by its tag. Steam is asked again on every member's connect, and its answer
  replaces them; a name given in the panel is kept either way.
- **Events** (up to 1000 per push): `seq` numbers them per server. The daemon ignores a `seq` it already processed,
  and the handshake's `last_seq` tells the plugin where to resume after a reconnection. A role is a SteamID64 / target
  name, or a `userid` of a connected player. `STEAM_ID_PENDING`, `STEAM_ID_LAN` and `"0"` are never tracked. A bad
  event is reported in `errors` without stopping the others. The reply is
  `{"processed": n, "duplicates": n, "errors": [...], "stored_seq": n}`: every event up to `stored_seq` is in the
  database, so the plugin can forget it (it keeps the others to send them again after a reconnection).
  `pulsestats_core` sends at most 100 events per push and **one push at a time**: the next one goes when the reply
  to the last one is back. The daemon processes a push before it reads the next frame, so pushes that do not wait
  pile up unread in the socket buffers while a backlog is replayed. It also reconnects when the daemon stops
  answering: no handshake reply within 30 s, or a request left unanswered for 60 s. It reads frames of up to 1 MB,
  the same limit the daemon applies to what it receives. A frame that is not valid JSON is answered with an error that
  has no `request_id`, and the connection is closed. When that frame was an event push, `pulsestats_core` sends its
  events again one at a time and drops the one that is refused alone (an error in the SourceMod log names it), so one
  bad event never stops the others.
  `sent_at` (optional, unix seconds) is when the game server sent the push. Against an event's `time`, both on the
  game server's clock, it says how long the event waited in the queue: a team change an event makes is counted from
  when it was played, not from when the daemon processed it. That holds for every event push, whatever kept it
  waiting: the start hold, a backlog after a reconnection, a daemon slow to answer. The change is never counted from
  before the visit began (after a reconnection: when the session was resumed, so a backlog never adds time beyond
  the visit), the span it ends began, or the last ranking pause began or ended, and never from after the
  processing. Both clocks count whole seconds, so a second is taken off: an event sent as it happened is counted
  from the processing. An event that waited more than 600 s (the bound the ranking pause's own time has) is counted
  from the processing too: it cannot be told from a game server clock stepped forward while it waited, and the
  processing is what the daemon used before `sent_at`. Without `sent_at` the daemon counts from the processing, as
  it did before.
- **Added-up events**: what fires many times a second is not sent once per occurrence. The CS:S plugins add hits up
  per attacker, victim, hitgroup (and weapon, in ZE) and send one `player_hurt` per line every
  `sm_pulsestats_hits_interval` seconds, with `hits` (how many hits it stands for) and `damage` (their total); shots
  go the same way, one `weapon_fire` per shooter with `shots`. A pack counts them with the field, not with a
  constant: `"increment": "event.hits"` where it used to say `1`, and `event.damage` is already the sum. Both fields
  are declared with `"default": 1`, so a plugin that still sends one event per hit counts exactly as before. Every
  counter, every sum and the ZE defending milestones (`(damage_total + event.damage) // required`, which telescopes)
  end with the same values as one event per hit would give, in the stats, the periods and the awards
  (`tests/test_hits_batching.py`). What an added-up event cannot express is a rule about **one** hit: a cap per hit
  (`min(event.damage, 100)`) would cap the sum, and a condition on the victim's health at that hit has no single
  value to read. Neither pack has one; such a rule needs the plugin to keep sending that event one by one. The
  plugin sends a line early whenever an event should see it first: the victim's death (or infection), the end and
  the start of a round, the end of the map, a team change and a disconnection.
- **What an event changed**: a push carries many events under one `request_id`, so the reply has `reports`, matched by
  `seq`: one entry for every processed event that has a notification rule, and for every duplicate or refused event:
  ```json
  → {"name": "player_death", "seq": 42, "data": {...}}
  ← "reports": [{"seq": 42, "status": "processed", "changes": [
        {"entity_type": "player", "target_name": "7656...1", "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 1005},
        {"entity_type": "player", "target_name": "7656...2", "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 997}],
      "notifications": [{"recipient": "attacker", "target_name": "7656...1", "message": "..."}]}]
  ```
  `status` is `processed`, `duplicate` (already processed: its changes were in a reply that was lost) or `error` (with
  `error`). `notifications` holds the messages to show, and is empty when none is due.
  An event sent with `"changes": false` gets its report without `changes`, which are most of the reply.
  `pulsestats_core` sends it for every event except the ones a plugin queued with its own callback
  (`PulseStats_PushEvent`). An older daemon ignores the field and sends the changes.
- **Leaderboards**: `get leaderboard` without `entity_type` is about players; without `stat_key` it ranks by the type's
  main stat (for players `main_player_stat` of the server, then the admin's "Ranked by", then the pack's
  `config.MainPlayerStat`; then the type's own `data.main_stat`, then the leaderboard stat with `is_main`, then the
  first leaderboard stat — see
  [Add a game and a server](../guides/games-and-servers.md)).
  `get entity` gives the `display_names` of the stats and infos it returns.
- **Players**: the daemon only counts what happens to players it knows (`connect`), and fires `player_connect` /
  `player_disconnect` itself. Ids starting with `BOT` are bots.

**edit** changes part of something that exists (`register` creates). For a definition, `fields` is a
[JSON Merge Patch](https://www.rfc-editor.org/rfc/rfc7386): objects are merged, `null` removes a key, anything else
replaces it. The result is validated and saved like a `register`; keys cannot change, and built-in events cannot be edited.

```json
{"method": "edit", "edit": {"type": "stat", "entity_type": "player", "stat_key": "kills", "fields": {"display_name": "Frags"}}}
{"method": "edit", "edit": {"type": "stat", "entity_type": "player", "stat_key": "deaths",
                            "fields": {"value_config": {"events": {"player_infect": {"role": "victim", "increment": 1}}}}}}
{"method": "edit", "edit": {"type": "info", "entity_type": "weapon", "info_key": "slot", "fields": {"default_value": "primary"}}}
{"method": "edit", "edit": {"type": "event", "event_name": "player_death", "fields": {"event_data": {"noscope": {"type": "bool", "default": false}}}}}
{"method": "edit", "edit": {"type": "event", "event_name": "player_hurt", "fields": {"roles": {"weapon": null}}}}
{"method": "edit", "edit": {"type": "entity", "entity_type": "weapon", "target_name": "ak47", "infos": {"slot": "primary"}, "stats": {"kills": 10}}}
```

`pulsestats_test_client.py` plays a game server from the command line (`python pulsestats_test_client.py --token ...`)
and checks that the daemon tracks it.

## What the plugins know about MinPlayers

Below `MinPlayers` the daemon runs no stat rules, so a kill, an infection or a batch of hits pushed on a nearly
empty server is a frame, a request and a round trip for a change that is never made. The plugins are told, and
stop sending them.

The handshake carries a `counting` object, and the daemon sends `{"method": "counting", "success": true,
"counting": {...}}` on its own whenever the answer changes:

```json
{"counted": true, "players": 7, "min_players": 4, "min_players_active": true, "min_players_bot": false,
 "include_bots_players": false, "include_bots_involed": false, "ignore_min_players": ["boss_start", "boss_dead"],
 "notify_events": ["player_death", "player_hurt"], "unvalidated_players": 1}
```

- `counted` is the whole answer; the rest is there so a plugin can say *why* (`sm_pulsestats_status` prints it).
- It is the **daemon's** count, not `GetClientCount()`: `players` is who `MinPlayers` is compared with, the
  sessions the daemon actually has as `MinPlayersActive` (on by default: only the players who are playing,
  not AFK and not spectating) and `MinPlayersBot` (off by default: no bots, whatever `IncludeBotsPlayers`
  says) decide. A plugin's guess would disagree on a server full of bots or AFK players, and silently drop
  real events.
- Somebody going AFK, coming back or moving to the spectators can change the answer, so it is sent then too.
- A frame is sent when the **decision** changes (`counted`, the minimum, the bot settings, the exempt events),
  not on every join. A server with `MinPlayers` at 0 — every server until somebody sets one — therefore costs
  no traffic at all. Once a minimum is set, the player count rides along so a status line can say "3 of 5".
- `ignore_min_players` names the event types counted anyway, so a plugin asks rather than keeping a list.
- `notify_events` names the event types a rule of which has a notification: the only ones a push reply has a
  `report` for. The game plugins attach their display callback to these only (`PulseStats_EventHasNotifications`),
  instead of paying a callback per hit line and per shot for nothing. It is not about `MinPlayers`, but it travels
  the same way; a rule edit that changes it is sent before the reply to the next event push.
- `unvalidated_players` is the server's `UnvalidatedPlayers` (#737). It is not about `MinPlayers` either: its
  being there tells the core this daemon answers an `unvalidated` push, and a change is sent at once so the core
  asks again about the players it concerns. A daemon that does not send it is never asked.
- An older core plugin ignores all of it and sends everything, as before; a plugin connected to an older
  daemon gets no `counting` and does the same.

In the plugins: `PulseStats_AreStatsCounted()`, `PulseStats_GetMinPlayers()`, `PulseStats_GetCountedPlayers()`,
`PulseStats_BotsCountAsPlayers()`, `PulseStats_BotsCountWhenInvolved()`, `PulseStats_EventCountsWhenEmpty()` and
the forward `PulseStats_OnCountingChanged`. `PulseStats_ShouldPushPoints("<event>")` is the test a game plugin
actually uses, and the line it draws is **the events that are only worth points**:

| held back while nothing counts | always sent |
|---|---|
| `player_death`, `player_infect`, `player_hurt`, `weapon_fire`, the headshots, streaks, dominations and revenges, the bomb and hostage actions, the team rewards, `boss_damage`, `boss_kill`, `boss_fight_end`, `round_top_defender`, `round_top_infector`, `mother_zombie_left` | `map_start` / `map_end`, `round_start` / `round_end`, `player_team`, `team_score` / `player_score`, `chat_message`, the player pushes, `boss_start`, `boss_dead`, `boss_win` |

The right-hand column is everything that carries **state**: the daemon's info rules run below `MinPlayers` and
its periods still open and close, so holding those back would stop a map period or leave `current_team` wrong.
The damage is not even added up while nothing counts, so the first line sent after the minimum is reached does
not carry hits from before it; a plugin's own bookkeeping (a kill streak, who infected whom) goes on either way,
because that is what happened on the server.

## The ranking pause of an event

`sm_pulsestats_paused` on the game server ([Pausing the ranking for an
event](../game-servers/configuration.md#pausing-the-ranking-for-an-event)) is told to the daemon **in the event
stream**, so it splits the events exactly where the game server split them:

```json
{"name": "player_death", "seq": 41, "time": 1761730000, "data": {...}}
{"name": "ranking_pause", "seq": 42, "time": 1761730001, "data": {"paused": true}}
{"name": "player_death", "seq": 43, "time": 1761730005, "paused": true, "data": {...}}
{"name": "ranking_pause", "seq": 44, "time": 1761733600, "data": {"paused": false}}
```

- The `ranking_pause` item is the pause starting or ending, at its `time`: the sessions stop adding seconds from
  then, the periods an event opened (map, round) close then, and the built-in event `ranking_pause` (`paused`, and
  on a resume the `seconds` it lasted) fires for the pack's chat messages. Pausing twice is one pause. A game plugin
  cannot push an event of that name; the core does.
- `"paused": true` on an event: it was queued while the ranking was paused. The daemon applies its info rules (state)
  and runs its listeners (a `set_entity_stat` in them changes nothing), and nothing else: no stat rule, no badge, no
  period, no row in the event log.
- Both are numbered like any event, so a resend after a reconnection keeps each event on its side: what was queued
  before the pause counts whenever it arrives, what was queued during it never does.
- The first `push server` of a connection carries `ranking_paused` (and `paused_since`, unix seconds): the state the
  events not sent yet start from. A daemon restarted during an event learns it there, before the players are
  announced again. A first `push server` without the key (an older plugin) ends a pause the daemon still holds.
- While it is paused, `trigger` changes nothing and `push entity_stat` is answered `{"ignored": "paused"}`.
- A `push` or `trigger` request does not wait in the event queue, so it may arrive before a pause item still queued
  (by 0.25 s, or by a whole backlog after a reconnection). The core adds `"paused_since"` beside `request_id`: the
  unix time the pause it was sent under began, `0` when the ranking counts. A player push follows it (a join counts
  no connection, a leave counts the seconds before that time), and a stat push or a trigger under a pause changes
  nothing. A request sent once the plugin has resumed (`0`) while the daemon is still paused closes the calendar
  windows that ended during the event first, so what it counts lands in the open ones. Without the key, or with
  anything but a unix time (`0 <= paused_since < 2^31`), the daemon's own state decides.
- `server.counting.paused` is true in a rule's or a listener's context (the side of the pause the request was sent
  on), and `GET /api/servers/<server>` has `ranking_paused` and `ranking_paused_since`.
