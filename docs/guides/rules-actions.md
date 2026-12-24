# Changing other entities, loops, messages

!!! abstract "In short"
    - Advanced rules: change **another** entity than the one the rule is about, **loop** over the online players, **send a chat message**.
    - You only need this for team rewards, "everybody on the winning side gets points", or custom announcements.


## Changing another entity from a rule (`entity_manager.*`)

A rule changes the stat it belongs to, and nothing else. That is the right default and it is also a wall: a
chain infection cannot reward the player who started it, a player event cannot move the map's own counter, and
a pack that needs either had to ask for a daemon change.

The server's managers are callable from a rule for exactly that:

```json
{"entity_type": "player", "stat_key": "infections_super", "display_name": "Chain infections",
 "value_config": {"type": "int", "initial": 0, "events": {"player_infect": {
   "role": "super",
   "increment": "1 if entity_manager.set_entity_stat('player', super.target_name, 'skill', 'increment', config.css_zescape.chain_points) else 0"}}}}
```

| | |
|---|---|
| `entity_manager.set_entity_stat(type, name, stat, operation, value)` | `operation` is `increment`, `decrement` or `absolute` — the same three a rule has. The stat's `min` / `max` are applied and the period counters are told, so it is the same kind of change a rule makes to its own stat. `name` is a target name, or an entity as a rule reads it (a role, the item of a loop over `server.online_players`), in every one of these functions. |
| `entity_manager.set_entity_info(type, name, info, operation, value)` | The same for an info. An `entity_<type>` info can only name an entity the daemon is already holding. |
| `entity_manager.get_entity_stat(type, name, stat)` | Read a stat the rule's roles do not name (a derived one is computed). `null` when the entity is not held, so `... or 0` is the usual shape. |
| `entity_manager.get_entity_info(type, name, info)` | The same for an info. |
| `entity_manager.entity_exists(type, name)` | Whether the daemon is holding it. |
| `entity_manager.entity_rank(type, name, stat)` | Its place among the entities of its type by that stat: 1 is the highest, ties share a place, 0 when it has none (its value is not above 0). With two more arguments, `(..., time_stat, half_life)`, every value first fades by its own age, as `decay()` does: "the most played lately" with no job that ages the scores. Not for players (only the online ones are held). |
| `entity_manager.ranked_count(type, stat)` | How many entities have a place in that ranking. |
| `player_manager.is_online(steamid)` / `player_manager.players_online()` | Who is on the server, and how many. |
| `player_manager.send_notification(recipient, message)` | Send a chat message: to `'broadcast'` or to one player. See [Sending a message from a rule](#sending-a-message-from-a-rule-player_managersend_notification). |

- They return **`false` / `null` for an entity the daemon is not holding**, rather than failing: a player who
  left mid-round must not break the event for everybody else. Every entity but a player is loaded at startup
  and stays; a player is held while they are online. A *mistake* — an unknown type, an unknown stat, an
  operation that is not one of the three — does fail, and the engine logs it once against that stat.
- They can only be called from a **stat or info rule of an event**: its `variables`, its conditions and its
  operands. A `formula` is read on every page, a `min` / `max` on every change and a notification template
  after the fact, and none of those contexts carries them — a pack that calls one there is refused when it is
  read, not silently given side effects. The names are fixed in the daemon
  (`Evaluator.NAMESPACE_FUNCTIONS`), so a typo is reported when the stat is **registered**.
- `entity_manager` and `player_manager` are reserved: a role or a payload field cannot be called one.
- The call happens while the rule's value is worked out, and a rule's value is worked out from the values
  **before** the event (see above). So a stat changed this way is not what the other rules of the same event
  read — use it to reach somebody the event does not name, not to chain two rules together.

## Looping over a list (`for`)

A rule that wants to reach **everybody** on an event that names nobody — reward the players of the team that won
the round — loops over `server.online_players`. A loop is a value, like an `if` list, so it goes wherever a value
goes: an operation, a `then` / `else`, a variable.

```json
{"entity_type": "server", "stat_key": "rewarded_winners", "display_name": "Players rewarded for a round win",
 "value_config": {"type": "int", "initial": 0, "events": {"round_end": {
   "increment": {
     "for": "player in server.online_players",
     "do": [
       {"if": "player.infos.current_team.target_name == event.winner",
        "then": "entity_manager.set_entity_stat('player', player, 'skill', 'increment', 2)"}
     ]}}}}}
```

- `"for": "<name> in <expression>"`: the expression gives a list, and `do` is worked out once per item with
  `<name>` bound to it. `do` is any value: a number, an expression, an `if` / `elif` / `else` list or another loop.
- **The loop gives the sum of what its turns gave.** A turn where no branch of `do` applies gives nothing, and a
  loop where no turn gave anything leaves the stat alone, like an `if` with no branch that applies (add an
  `{"else": 0}` to `do` to have it count 0 instead). So the same loop counts players (`"then": 1`), adds up their
  stats (`"do": "player.stats.kills"`), or counts who a side effect reached: `set_entity_stat` is true when it
  changed something, so `rewarded_winners` above grows by one per player rewarded. A turn must give a number (a
  bool counts 1 or 0): `... or 0` around a value that can be `null`.
- `server.online_players` is who `server.players` counts, oldest connection first: each one is read like a role
  (`player.target_name`, `player.stats.skill`, `player.infos.current_team.target_name`) and can be handed to the
  `entity_manager` functions as it is. Bots are in it only with `IncludeBotsPlayers`. It is **the values from before
  the event**, like everything else a rule reads, even when another rule of the same event has already changed one
  of those players through `entity_manager`. `server.players` stays the number packs compare (`server.players >= 10`).
- Any list can be gone through: `"for": "n in [1, 2, 3]"`. The payload of an event does not carry lists yet, so
  `server.online_players` is the list that matters today.
- The loop variable exists only inside `do`. It cannot be called like a name the rule already has — `this`,
  `event`, `server`, `config`, `now`, `variables`, `stats`, `infos`, `entity_manager`, `player_manager`, `true` /
  `false` / `null`, a function, or a role of the event (`attacker` on `player_death`) — nor like the loop it is
  inside, and these are refused when the stat (or the event) is registered.
- Bounds: a loop goes through at most **128** items and loops nest at most **2** deep, so one event cannot turn
  into millions of evaluations. A longer list fails the rule (logged once) rather than being cut, which would
  reward some players and not the others. An award's `value_config` cannot loop: it reads one entity's counters.
- It is evaluated once per item: like `"role": "this"`, keep it for rare events (`round_end`, `map_start`).

**What the shipped packs do with it: one event, not one per player.** Something that happens to a whole
side is pushed once, and the pack's loop finds the players it is about, rather than the plugin pushing one copy of
the event per player — 30 requests for a round end on a full server.

- `games/css_ze.json`: the round's winners are the players **alive** on the winning side when `round_end` arrives.
  The server's `round_winners` loop gives each of them `human_wins` or `zombie_wins`; `small_team_winners` counts
  them first (a loop in a variable) and, when there are 1, 2 or 3 of them, gives each one `human_solo_wins`,
  `human_duo_wins` or `human_trio_wins` (`zombie_*` for the zombies) on top. Those eight player stats have no rule
  of their own: only the loops write them. A round nobody won (`winner: "none"`) gives nothing.
- `games/css_default.json`: a team reward (`cts_win`, `terrorists_win`, `target_bombed`, `bomb_defused`,
  `all_hostages_rescued`, `escaped_as_vip`, `assassinated_the_vip`) is one event naming the team, and the team's
  `rewarded_players` loop gives every online player on it the skill, dead or alive, as the game rewards a round.
  `pulsestats_css` up to 1.1.2 also pushed one copy per player with `attacker` set: the event still declares that
  role so those copies are accepted, and nothing reacts to them any more, so an old plugin gives no skill twice.
  The other way round needs the pack updated: 1.1.3 with the old pack gives no team reward skill at all.
- A stat changed through `entity_manager` is not one of the event's changes, so these wins and rewards are not in
  the chat line a player is shown for the event (the team's own broadcast is unchanged). The stat's own
  [notification](rules-time-and-notifications.md#a-stats-own-notification-milestones) does see it: a milestone
  reached through a reward is announced.
## Sending a message from a rule (`player_manager.send_notification`)

A rule's [`notification`](rules-time-and-notifications.md#stat-event-notifications) is sent when the rule changes its stat, to the roles of the
event. `player_manager.send_notification(recipient, message)` is for what that cannot say: a message to a player the
event does not name, like each winner of a round, or one that does not wait for a stat to move.

```json
{"entity_type": "server", "stat_key": "round_win_messages", "display_name": "Round win messages",
 "value_config": {"type": "int", "initial": 0, "events": {"round_end": {
   "increment": {
     "for": "player in server.online_players",
     "do": [
       {"if": "player.infos.current_team.target_name == event.winner",
        "then": "player_manager.send_notification(player, '{green}[PulseStats]{default} Your team won the round.')"}
     ]}}}}}
```

- `recipient` is `'broadcast'` (everybody on the server) or one player: their SteamID, their userid, or a player
  as a rule reads one (a role such as `attacker`, the item of a loop over `server.online_players`). A team is a
  loop with an `if`, as above.
- `message` is a string and is sent **as the expression wrote it**: `{green}` and the other color tags of a
  notification template work, and `concat()` / `+` build the text (`str()` a number first). It is not a
  template, so there is no `{attacker.stats.kills}` to fill in, and nothing escapes what is put into it either: a
  player's name that holds `{red}` colors the rest of the line. A template does escape it, so prefer a rule's
  `notification` when the message is about the event's own roles.
- It is **true** when the message is on its way and **false**, rather than an error, for a player who is not on
  the server, a bot, a role that is null, an empty message and a message over the limits below. So
  `round_win_messages` above counts the players it reached. A recipient or a message of the wrong kind (a number,
  a map) is a mistake in the pack: the rule fails and is logged once, like any other.
- Nothing is sent while the rule runs. The messages of an event are queued and go to the game server **in one
  frame once all its rules have run**, the same `notify` message the daemon's own events use
  ([Protocol](../reference/protocol.md)), so a rule never waits for the network and the game plugins show them with the
  `PulseStats_OnNotify` they already have. Like the other functions, a message a rule queued is sent even if the
  rule fails afterwards, and only an event rule can call it: a formula, a `min` / `max` or a notification template
  cannot.
- Limits, so a rule cannot flood the chat or the connection: a message is cut at **1024** characters, the same
  message to the same recipient is sent once per event (a `"role": "this"` rule that broadcasts sends it once,
  not once per player), a server sends at most **64** of them a second, and the messages of one event fit in
  **128 KiB**. What goes over is dropped and logged once.

## Doing something on an event without a stat (`listeners`)

A stat's rule runs on an event to change that stat. When an event should *do* something that is not about one stat
of its own (a broadcast when a round starts, a bonus for the round's MVP, a stat moved on another entity) give the
event type a list of `listeners`:

```json
{
    "event_name": "round_start",
    "event_displayname": "Round start",
    "roles": {"srv": "server", "map": "map"},
    "listeners": [
        {
            "description": "Say who is playing",
            "enabled": "len(server.online_players) >= 2",
            "variables": {"online": "len(server.online_players)"},
            "notification": {
                "broadcast": "{config.ChatTag} Round started on {map.target_name} with {variables.online} players"
            }
        }
    ]
}
```

Each listener can have:

| Key | What it is |
|---|---|
| `enabled` | a condition: the listener does nothing when it is false |
| `variables` | worked out in order and read as `variables.<name>` by what follows; a value is what a rule's is (an expression, an `if`/`elif`/`else` list, a `for` loop) |
| `run` | a list of values worked out for what they **do**: `entity_manager.set_entity_stat(...)`, `player_manager.send_notification(...)`... What they give is thrown away |
| `notification` | the same object as a rule's: `broadcast` or a **player role** of the event, each a template, with `enabled` conditions. Sent whether or not any stat moved |
| `description` | what it is for, for whoever reads the pack |

A listener reads everything a rule does: `event.*` (the payload, and `event.name`), each **role** of the event
(`attacker.stats.kills`, `player.session.is_afk`...), `server.*`, `config.*`, `now` and its own `variables.*`. A
player role carries the whole [session](player-sessions.md) (`.is_alive`, `.session.state`,
`.session.seconds.total`, `.session.stats.kills` for this visit). There is no `this`: a listener belongs to the
event, not to a stat of an entity.

A listener needs a `run` or a `notification`, and an event has at most 16 of them. They run in order **after** the
event's stat rules, so they read the values the event left, and one that fails is logged once and the next one still
runs. **MinPlayers does not hold them back**: they are not stats. A listener that changes a stat should check the
server itself in its `enabled` (`len(server.online_players) >= 4`).

In a pack, `listeners` goes on the event as above. On the website, *Events* → the event's edit button has a
**Listeners** form (each listener's condition, variables, steps to run and messages, with the payload fields and
roles it can read), and the same list in its JSON view; the list of events marks an event that has some.

**The built-in events** (`player_connect`, `player_disconnect`, `player_state`, `player_alive`,
`player_team_time`...) take listeners too, and **only** listeners: the daemon owns the rest of them. In a pack, give
just the name and the list - the event's payload is what the daemon sends (see the event's page for its fields):

```json
"events": [
    {
        "event_name": "player_state",
        "listeners": [
            {
                "description": "Tell somebody they are marked AFK",
                "enabled": "event.state == 'afk'",
                "notification": {"player": "{config.ChatTag} You are AFK after {event.seconds}s {event.previous}"}
            }
        ]
    },
    {
        "event_name": "player_connect",
        "listeners": [
            {
                "enabled": "not event.is_bot and event.rank > 0",
                "notification": {"broadcast": "{config.ChatTag} {event.name} (#{event.rank}) joined"}
            }
        ]
    }
]
```

Any other key on a built-in event is refused (`only its 'listeners' can be set`); `_comment` keys are fine. The
same goes for an `edit` request and for a `PUT` on the website: only `listeners` is saved. On the website the edit
button of a built-in event opens its listeners alone. An exported pack carries
the built-in events that have listeners in this short form.
