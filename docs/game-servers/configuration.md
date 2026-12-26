# Plugin settings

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
| `sm_pulsestats_warmup_mode` | `0` | The warmup at the start of a map, when no points are counted: `-1` none, `0` the first round (in the games that have one), `N` the first N seconds. See **Warmup**. |
| `sm_pulsestats_paused` | `0` | `1` pauses the ranking for an event: nothing played counts. Never written to the cfg, so a map change keeps it; a server restart ends it. See **Pausing the ranking for an event**. |
| `sm_pulsestats_pause_map_grace` | `0` | Minutes. A pause carried into a new map ends that long after the map started, unless it was renewed on it. `0`: it lasts across maps until resumed. |
| `sm_pulsestats_pause_timeout` | `0` | Minutes. Any pause ends by itself that long after it began. `0`: never. |
| `sm_pulsestats_pause_reminder` | `10` | Minutes between two chat reminders to the admins who may resume it. `0`: none. |
| `sm_pulsestats_start_hold` | `10` | Seconds (60 at most). At a server start the events of the startup map wait that long before they are sent: if the map changes within them, nothing of that map is recorded. `0`: off, everything is sent at once. See **A server start**. |
| `sm_pulsestats_teamkills` | `1` | A kill of a teammate is a **team kill**: sent as `team_kill` instead of `player_death`, so it earns no kill, headshot, streak or weapon kill, and the pack takes `TeamKillPenalty` skill away (10 by default; the teammate loses nothing and gets a death). `0` makes every kill a kill, for a mode that puts everybody on one team. Teams 0 and 1 (unassigned, spectators) are nobody's side, so a free-for-all has no team kills. |

Admin commands (RCON flag): `sm_pulsestats_status` (the connection, every player's state, and the counting
state: whether stats are counted, how many players the daemon counts, `MinPlayers`, the bot settings
and how many events have been held back, whether the warmup is on, whether the ranking is paused, and what
`UnvalidatedPlayers` does with the players Steam has not validated), `sm_pulsestats_reconnect`. `sm_pulsestats_pause [1|0]` has a flag of its own, see below.

## Pausing the ranking for an event

An event (a tournament, a special map rotation, an evening of admin games) should not move anybody's ranking, and
the PulseStats plugins cannot simply be unloaded for it: other plugins use their library. Pause the ranking instead:

| How | |
|---|---|
| `sm_pulsestats_pause 1` | Pause, or renew a pause that is on. Flag `ADMFLAG_CONVARS` (`h`), overridable by the command's name in `admin_overrides.cfg`. Works from a cfg too (`exec`'d by the server console). |
| `sm_pulsestats_pause 0` | Resume. |
| `sm_pulsestats_pause` | Show the state, how long it has lasted and when it was last renewed. |
| `sm_pulsestats_paused 1` / `0` | The same state, as a cvar for any cfg. Setting it to what it already is does nothing (no renewal). |
| `PulseStats_SetRankingPaused(bool)`, `PulseStats_IsRankingPaused()` | The same, for a plugin ([Plugin API](../contributing/plugin-api.md#the-ranking-pause-of-an-event)). |

There is **one** pause: whatever set it, any of these ends it, and the last one to write wins. An admin can always
resume by hand; a pause held by several owners would stay on, invisibly, after the one that forgot to let go.

**While it is on, nothing played counts**: no points, kills, deaths, infections, damage, playtime, streaks, wins,
awards, badges, round or map counters, day or week counters, and no rank message. The game plugins stop sending
the events that are only worth points and drop what they were adding up (the hits of the last second, a kill
streak, an infection chain); the events that carry state (the map, the rounds, the teams, the chat) still go, flagged,
and the daemon keeps their state and counts nothing of them. The daemon also counts no connection, and the event
log keeps no row of any of it.

**What still works**: who is online and their sessions, `!rank`, `!top` and the website (they read what there is),
every native and forward of the plugins, the chat log, the infos (the current map, a player's team).

**The periods.** The map and the round being played close when the pause starts and keep what was played before it, but
give no awards: a map stopped in the middle has no best player. What is played during it is in no period. The map and the round being
played when it resumes open again from there, without awards, and the next ones are whole. A day or a week that ends during the pause closes when it is over, with what was
counted before it: an award given at midnight would be points in the middle of the event.

**Playtime.** A session goes on (the player is online), but its seconds stop: a visit that spans the event
counts the time before and after it, and none of it. So do the AFK and spectator times and the time on each team.

**Ordering.** The pause is an item of the plugin's event queue, and every event queued while it is on is flagged:
what was queued before the pause still counts when it arrives late (after a daemon outage, a reconnection), and
what was queued during it never does, however often it is resent. The pushes that do not wait in that queue (a
player joining or leaving, a plugin's own stat push) say themselves which side they are on, so a join right after
the pause counts no connection even before the daemon has the pause. A full queue may drop the oldest events; if
the pause's own item is among them, the daemon is told the state the queue starts from instead. A round that ended
during the pause sends no podium and no scoreboard after it, even if the ranking has resumed by then; the other
way round, a pause that starts in the very frame after a round ends drops that round's podiums.

**Update the daemon first.** A daemon too old to know the pause is sent none of the paused events, which the core
does not even keep while connected to one (`sm_pulsestats_status` says so); a new daemon with older plugins simply
never pauses.

**Messages.** The packs announce it in chat when it stops and when it resumes (the built-in `ranking_pause`
event's listeners), and tell a player who joins during it; edit or translate them like any other message of the
pack. A pack without these listeners says nothing. A join during the pause counts no connection, so the pack's
public "connected from" line (`ConnectAnnounce`, on that rule) is not said either; the join notice to the player is.
A pause restored after a reconnection says nothing in chat.

**A forgotten pause.** Every `sm_pulsestats_pause_reminder` minutes the admins who may use the command are
reminded in chat. `sm_pulsestats_pause_timeout` ends any pause after that many minutes; `sm_pulsestats_pause_map_grace`
ends a pause carried into a new map that many minutes into it unless it was renewed there - for events that are
started again on each map. A server restart always ends it.

**Across maps and reloads.** A map change keeps the pause. A reload of `pulsestats_core` keeps it too (the cvar
does), but its time limit and reminders count from the reload. A daemon restart learns it from the plugin when it
reconnects, before anybody's session reopens.

**A server that never pauses** behaves exactly as before: nothing of this runs.

## Players Steam has not validated

A player is known by the SteamID64 **Steam validated**: that is the first rule, and nearly everybody is validated
within 2 seconds of connecting. A few are not - Steam slow or down for that ticket, a client not logged into
Steam - and some stay so for their whole visit (on one busy server, 34 connections out of 2,408 in a week, the
longest over two hours). Before this setting such a player had no session, and every event they were in was
dropped: an infection with them as the victim was lost whole, a kill by them had no attacker.

`UnvalidatedPlayers` is a per-server setting (panel, **Configuration** page of the server, or
`ServerConfig_Default.UnvalidatedPlayers` for every server). `pulsestats_core` waits **10 seconds** after the
player joined and is in game, then asks the daemon, which answers with the id the player's events go by:

| Value | What happens | Trade-off |
|---|---|---|
| `1` (default) | **IP match.** The player is the one player of this server whose last address is theirs: a session as that player, with their stats. | Only a guess, so it is made only when nobody else could be meant: **exactly one** player of the server has that address, that player is **online on no server** of this installation, has **not hidden** their rank or profile, had a **Steam-validated visit in the last 30 days**, and the client does not announce **another SteamID** (see below). Otherwise they are ignored as with `0`. The guess never touches the player's profile: their name, address, alias history, country, clan, picture and *last seen* stay what their own validated visits left. |
| `2` | **Counted around.** No profile, no session, no stats of their own; every event they are in still counts for the other players in it. | A kill of them is a kill for the attacker, scored against a newcomer (the pack's initial values: a skill of 1000 in the shipped packs); a kill by them is a death for the victim. Their name shows in the chat lines. Nothing is stored under them. |
| `3` | **Unvalidated id.** Counted under the SteamID64 their client gave, which Steam did not check. | **That id can be spoofed**: a modified client can claim anybody's SteamID and play under their name, and on their ranking. A player who hid their rank or profile is never claimed, the session is marked, and the profile is left alone (name, address, privacy), but the stats go to that player. Every id a client invents becomes a player of the server (a profile named as the client says, and a session); an id the server already knows without a profile (a player only seen in other players' events) gets a session but no profile, so no name from the client, until that player's first validated visit. Only for a server that trusts its players, or one where Steam validation is unreliable for everybody. |
| `0` | **Ignored**, as before this setting: no session, and the events they are in are dropped. | Nothing unchecked is ever counted. |

- **Steam validates them later** (8 times in that week, 13 to 87 s after they entered the game): as the very
  account they were counted under, the visit just goes on, now as a validated one. As another account (or after
  `2`), the session under the guess ends at that moment and keeps what was counted in it, and their own account
  connects from there: nothing is counted twice, and nothing is moved from one account to the other.
- **The real player joins** while their id is used by a guess (`1`) or an unvalidated id (`3`): that session
  ends first, and the other client is not asked about again on this connection.
- **The real player joins another server** of the same installation while their id is used by a guess or an
  unvalidated id here: that session here ends at once. The client keeps playing, but nothing it does is credited
  to that player any more, until it leaves or Steam validates it.
- **A shared address** (a family, a flat, a LAN party, a carrier that puts many customers behind one address) is
  why `1` needs exactly one player with it and the owner not online. It can still be wrong: somebody new on the
  network of a player who is not playing is counted as that player until Steam validates them. A player who does
  not want that hides their rank or profile.
- **The SteamID the client announces** (the one the engine has before Steam checks it) is sent with `1` too, but
  only as a reason to refuse: if it is a SteamID64 and not the one of the player the address belongs to (a
  sibling's or a second account on the same network), nobody is attached. If it is theirs, or the engine has none
  (`STEAM_ID_PENDING`, `STEAM_ID_LAN`), the address decides alone. It is never used as the player's identity
  with `1`: an address with no player is still nobody, whatever id the client announces.
- **A guess plays as that player.** Under `1` everything the client does is counted for the player it was taken
  for: kills, deaths, round wins, awards, and their skill, which goes **down** when the client loses (`SkillMode`
  `1` makes the victim lose part of what the killer gains). The chat lines show that player's profile name, not
  the name the client uses. The panel's sessions mark such a visit `ip_match`, but nothing counted in it is undone
  afterwards. What a guess never does: rename the player, change their address, privacy or clan, renew their
  *last seen* (the 30 days above, `RankingInactiveDays` and the activity bar go by their last validated visit), or
  act as the player themself - `!stats` and `!rank` of a player who hid their profile stay hidden to it, it sees
  no privacy settings and it cannot change them. The same holds for a session opened by `3`.
- **Servers that accept clients without Steam** (a NoSteam / "non-Steam" setup, an emulator, a reverse proxy
  that allows unauthenticated clients): these clients are never validated, and `1` attaches them to a player
  whenever their address was that player's alone - on a shared or recycled address, to somebody else. `3` lets
  any of them claim any SteamID that is not hidden and not online, and creates a player for each id they invent.
  Such a server should use `2` or `0`.
- **Counted around (`2`) and the player counts.** A client counted around has no session, so the daemon does not
  know whether they are alive or playing: they are **not** in the number of players `MinPlayers` compares with,
  nor in the online players the rules loop over. In the shipped zombie packs (`css_ze`, `css_zombie`) the round
  winners and the solo, duo and trio wins are given by such a loop over the online players alive on the winning
  side, so a survivor counted around is not one of them: two players who survive with one of them counted around
  get a solo win for the other. Kills, deaths and infections that name them still count for the others.
- **Bots, SourceTV and Replay** are never asked about, and a validated player is never touched.
- **Changing the value** applies at once: whoever was counted under the old one is asked about again, and an id
  offered under the old value can no longer be taken, even if the value comes back to it.
- **Sessions are marked.** A session opened this way says how (`identity`: `ip_match` or `unvalidated`, `steam`
  for everybody else) in the web API's sessions and in a rule's `<role>.session.identity`; the core's
  `sm_pulsestats_status` adds it after each such player.
- **Privacy.** The address is sent to the daemon only for `1`, the way every connect already sends it, and it is
  never logged or returned by the API on this path.
- **The daemon could not answer** (its rate limit, a database error): the core asks again 30 seconds later, at
  most three times per client and connection.
- **Older versions.** A daemon from before this setting is never asked (the core reads that it does not say what
  to do, and the players are ignored as before); a core from before it never asks, whatever the setting.

## Warmup

Many servers start a map with a warmup (GunGame's first minute, the first round of a match) where kills are not
fair game. `sm_pulsestats_warmup_mode` tells the core how long it lasts:

- `0` (the default): the first round of the map. It ends at the `round_start` after the first `round_end`, so
  the warmup round's own winners count nothing either. In Team Fortress 2 and Day of Defeat: Source it is the
  "waiting for players" time, or the first round when the server has none. The other games (no rounds, or a round
  that lasts the whole map) have no such warmup: only Counter-Strike: Source, Counter-Strike: Global Offensive,
  Team Fortress 2 and Day of Defeat: Source do. Give the others a number of seconds.
- `N` above 0: the first `N` seconds after the map started.
- `-1`: no warmup, everything counts from the first second.

While it lasts the game plugins hold back every event that is only worth points (a kill, a hit, a round's
reward), exactly as below `MinPlayers`; what carries state (the map, the rounds, teams, connections) still goes
out. A plugin asks with `PulseStats_IsWarmup()` and hears the start and end through
`PulseStats_OnWarmupChanged`; `PulseStats_ShouldPushPoints` already says no during the warmup. A plugin loaded
in the middle of a map does not start one. Changing the setting during a warmup starts it again with the new value;
after it, the new value waits for the next map.

## A server start

Many servers start on one map and change to another a second later (a plugin that picks the real first map, a
map vote, a workshop collection). Recorded as it happened, that startup map was a map period of 0 seconds with
nobody in it, one more "Times played" for that map, and a round period under it, on every restart.

So at a server start `pulsestats_core` holds its event queue for `sm_pulsestats_start_hold` seconds (10 by default),
counted from the start of the startup map:

- **The map changes within them**: everything queued on the startup map is dropped, never sent: no map or round
  period, no "Times played", no round or map counter, no event log row. The next map starts as usual (its
  `map_start` says `is_change`, since it is one). One trace is left: the game plugin tells the daemon the current
  map as soon as it is connected, and that push is not held, so the startup map has a map entity (listed among the
  maps with 0 "Times played", absent from their leaderboard) and is the server's current map until the next one.
- **The server stays on its map**: once the time is up, what was held is sent exactly as it was queued, in the same
  order and with the time each event happened. The map's period starts when the map did, and its rounds and stats
  are what they would have been, with these differences:
    - the moment the daemon receives them is later: the event log's *received* column, and a time stat set to
      `now`, such as a map's "Last played", are those seconds later;
    - a team change is counted from when it was played (each push says when it was sent, and the daemon takes the
      difference): a team time can be up to a second shorter, since the game server's clock counts whole seconds.
      A daemon older than this release counts it from when it receives it, up to the whole hold less
      ([protocol](../reference/protocol.md): every event push is timed that way, a backlog too);
    - the map and round periods open when the held events arrive, so they count nothing of what came before
      without being held: the stats a player's connect changes (the built-in `player_connect`) are in the day and
      week periods only. Who is online then plays in them from the start; somebody who joined and left within the
      hold is in them only through what their held events changed, and has no team time for that map (their visit
      was over when their team change arrived).

**What is held.** Every event of the queue, whichever plugin queued it: the game plugins' map, round, team and score
events, `pulsestats_commands`, and other plugins that push events (BossHP and the like). They all share the
startup map's fate. A plugin that asked for an event's result gets `"status": "dropped"` when it is dropped,
and its report once it is sent when it is not ([Plugin API](../contributing/plugin-api.md#pulsestatsinc)).
The drop happens when the next map is being loaded, so what a plugin queues between the end of the startup map and
that moment goes with it, even if it is about the next map: an event pushed from `OnPluginStart` by a plugin
SourceMod loads at that change (a new or updated `.smx`), or from an `OnMapInit` that runs before the core's.
And the queue lives in `pulsestats_core`: unloading or reloading it during the hold loses what it held, as it loses
a queue that waits for the daemon.

**What is not held.** A player joining or leaving, their state and clan, the current map, a plugin's own pushes and
requests (`!rank`, `!top`) go at once, as always: somebody who joins during the hold has their session from the moment
they joined, and it goes on into the next map if the startup map is dropped. A ranking pause set during the hold
(a cfg that runs at the start) is kept either way: if its own event is dropped with the startup map, the daemon is
told the state instead, as after a full queue.

**Only at a server start.** A map change, a reload of `pulsestats_core` in the middle of a map, or a new
`pulsestats_core.smx` that SourceMod loads at a map change never hold anything: the core sets
`sm_pulsestats_core_ran` to 1 the first time it runs, and SourceMod keeps that cvar until the server process ends
(it is not a setting, and is never written to the cfg), so a reload or an update finds it. One case is held once: a
core that has not run in this process yet (a first install dropped into `plugins/` while the server runs) and is
picked up at a map change, on a server whose `sm_maphistory_size` is negative (the map history, which otherwise
says it is not the first map, is then always empty). That map's events are released after the hold, or dropped if
it is left within it. `sm_pulsestats_status` shows the hold while it lasts. Set the cvar in `cfg/sourcemod/pulsestats_core.cfg`: it is read when the startup map's configs
have run, and `0` there turns the hold off before anything could have been sent. A map changed within that first
moment, before the configs ran, is held with the default.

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
`sm_pulsestats_*_chat_stats` cvar any more: the plugins stopped choosing. The daemon tells the plugins which events
have a notification at all (`notify_events`, see the [Protocol](../reference/protocol.md#what-the-plugins-know-about-minplayers)),
and they wait for a reply to show only for those; a notification added in the panel reaches them with the next push.

Only one plugin may show them. The core fires `PulseStats_OnNotify` in **every** plugin that implements it, so a
second one prints the daemon's own messages (an award, a period that ended, anything a rule sent with
`player_manager.send_notification`) twice: `pulsestats_css` and `pulsestats_zombie` have it, and `pulsestats_ze`
deliberately does not, because it runs beside `pulsestats_zombie`.

CSS round outcome rewards also announce the team's actual `team_points` change globally, for example when the
Terrorists bomb the target or the Counter-Terrorists defuse it. Individual players on the rewarded team receive their
configured player-stat reward separately.
