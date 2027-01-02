# Durations and notifications

!!! abstract "In short"
    - Stats that are **durations** or **dates**, events that concern **every connected player** (`"role": "this"`), and the **chat messages** players see when a stat changes.


## Durations and points in time

Two of the value types are seconds with a meaning, for stats and infos alike:

| type | is | written as |
|---|---|---|
| `duration` | a **length** of time that `increment` adds to | `3600`, `"1 hour"`, `"90 minutes"`, `"1.5 hours"` |
| `time` | a **point** in time, as a unix timestamp | `1764547200`, `"now"`, `"never"`, `"2 hours ago"`, `"in 2 days"`, `-7200` |

```json
{"entity_type": "player", "stat_key": "humans_time", "display_name": "Time as a human", "value_config": {
  "type": "duration", "initial": 0,
  "events": {"player_team_time": {"role": "player", "increment": [
    {"if": "team.target_name == 'humans'", "then": "event.seconds"}]}}}}

{"entity_type": "map", "stat_key": "last_played", "display_name": "Last played", "value_config": {
  "type": "time", "initial": "never",
  "events": {"map_start": {"absolute": "now"}, "map_end": {"absolute": "now"}}}}
```

- Both are stored as whole seconds in the same numeric column as an `int`, so they rank, clamp with
  `min` / `max` and sort in a leaderboard like any number. The website formats them from the type: a duration
  reads `3d 4h`, a point in time reads `2 hours ago`.
- A `time` of **0 is "never"** - a map nobody has played - rather than a date in 1970. `"initial": "never"`,
  `"initial": null` and `"initial": 0` all say that.
- A **negative** number given to a `time` means *that long ago*: `"absolute": "-config.MapCooldown"`. That is
  how a rule says it, because an expression yields a number and not a sentence; a real timestamp is always
  positive, so nothing is given up. `"absolute": "now"` works too - `now` is a name every rule context carries.
- `increment` / `decrement` always take a **length** of time, on a `time` as much as on a `duration`:
  `"increment": "2 hours"` moves a point in time two hours forward. Naming a moment is `absolute`'s job.
- A duration never runs backwards: a `decrement` larger than the value leaves `0`, not a negative.
- A period records what a `duration` **gained** (so "most time played today" is an award); a `time` is a clock
  nobody gains, so it is not something a period or an award can rank.
- Expressions get three functions for them: `format_duration(seconds)` for a notification
  (`{format_duration(this.stats.humans_time)}` says `3h 12m`), and `duration("90 minutes")` /
  `timestamp("2 hours ago")` to write one out in full.

## Events without a player (`"role": "this"`)

Some events name no player: `round_start`, `round_end`, `map_start`. A rule acts on a participant of its event, so a
player stat's rule on such an event would have nobody to apply to and is skipped. `"role": "this"` applies the rule
to **every player connected to the server**, once each, with `this` bound to that player:

```json
"events": {
  "round_start": {"role": "this", "increment": 1}
}
```

Infos take the same rules. This info marks the Mother Zombie and clears it for everyone when a round starts:

```json
{"entity_type": "player", "info_key": "round_mz", "display_name": "Mother Zombie", "value_config": {
  "type": "bool", "initial": false, "events": {
    "player_infect": {"role": "victim", "absolute": [{"if": "event.mother == true", "then": true}]},
    "round_start":   {"role": "this", "absolute": false},
    "player_connect": {"role": "player", "absolute": false},
    "player_disconnect": {"role": "player", "absolute": false}}}}
```

- `"this"` works for **player** stats and infos only, and only on events that have **no player role**. Anything else
  skips the rule and logs a warning once.
- The targets are the players online when the event fires. A player who connects later is not changed; their
  `initial` value applies. Bots are included only with `IncludeBotsPlayers`.
- Like every rule, all targets are computed from the values before the event, then applied. Each player has their
  own `variables`, so the same variable name in the rule is not a duplicate.
- A value that does not change is not a change: no counter, no notification. The one exception is the first
  event that gives an entity that stat: it is applied and reported even when the value equals the initial
  one, because "never stored" and "stored, still at the initial value" are different states — only a stored
  row puts the entity in that stat's leaderboard and ranks.
- Stats follow `MinPlayers`; info rules still run below it (see [Configuration](../reference/settings.md)).
- The stats of an event that opens a period (`map_start`) wait below `MinPlayers`: they count once, when the minimum is
  reached while that period is open, and never when it is not. So a map's *Times played* is the times it was played with
  enough players, and its *Time played* the whole length of those same sessions. A round's start does not wait. An event with `ignore_min_players` counts at once.
- Info rules of an event are applied **before** its stat rules, so a stat rule on the same event that reads
  `this.infos.round_mz` sees the value the info rule just set.
- The rule is evaluated once per player, so use it on rare events (`round_start`, `map_start`), not on events that
  fire constantly such as `player_hurt`.

## Stat event notifications

Notifications belong to the stat rule that causes the change, not to the event definition. Add `notification` beside
the operation in a stat's `value_config.events.<event>` rule. Its keys are recipient player roles, `this` or `broadcast`; its
values can be chat templates, `{ "message": "...", "enabled": "expression" }` objects, or - what the shipped packs do -
`{ "key": "notify.skill.player_death.attacker", "enabled": ... }`, a **notification** of the server's Notifications page:
the message is that config key's value, a template or if / elif / else branches of templates, read when it is sent, so a
server changes it without touching the rule ([Game packs](game-packs.md#notifications)). `enabled` may also be set on
the notification object to gate all recipients; it defaults to `1` (true). The expression uses the event/role context
and may combine conditions (`and`, `or`, `not`, comparisons, the string functions), so a notification can be sent only
for a headshot, or only for a human: `"enabled": "config.ConnectAnnounce and not player.is_bot"`. A name that does not
exist is **not** caught when the rule is registered (only its syntax is) and raises where the message is rendered,
which drops that notification and logs it once - so a typo there reads as a message that silently never arrives.
`tools/import_pack_to_defaults.py` and CI check a pack's `enabled` expressions for unknown names, config keys, stats
and infos. A message is sent only when that rule changes its stat. The daemon renders the message after
the event's stat rules run and the SourceMod plugin sends it to the configured recipient(s).
`this` sends the message to the player whose stat the rule changed. It works with any rule of a **player** stat
(`"role": "attacker"` with a `this` recipient notifies the attacker), and with `"role": "this"` every player gets
their own message.

Infos also accept stat-style `value_config` with `type`, `initial`, and `events`, for example:
`{"type":"int","initial":0,"events":{"player_death":{"role":"attacker","increment":1}}}`. Their rules read what a stat
rule reads, a role the event did not resolve included (a world death, an untracked bot): it is `null`, so
`victim and ...` works in both.
Legacy `value_type` / `default_value` definitions remain supported.

```json
"value_config": {
  "type": "int",
  "initial": 1000,
  "events": {
    "player_death": [
      {
        "role": "attacker",
        "increment": {
          "variable": "attacker_skill_change",
          "value": 5
        },
        "notification": {
          "attacker": "{green}[PulseStats]{default} {attacker.current_name} ({attacker.stats.skill}) got {variables.attacker_skill_change} points for killing {victim.current_name}."
        }
      },
      {
        "role": "victim",
        "decrement": 5,
        "notification": {
          "victim": "{green}[PulseStats]{default} Your skill is now {victim.stats.skill}."
        }
      }
    ]
  }
}
```

Placeholders can read `event.<payload_field>`, `<role>.current_name` and `<role>.is_bot` (players),
`<role>.target_name`,
`<role>.stats.<stat_key>`, `<role>.infos.<info_key>`, and variables such as `variables.attacker_skill_change`,
`variables.attacker_skill_delta`, `variables.attacker_skill_old`, and `variables.attacker_skill_new`. They can also
use evaluator expressions and functions, for example `{format_num(attacker.stats.skill)}`. `change` is signed;
`delta` is absolute. Color tokens such as `{default}`, `{green}`, `{blue}`, and `{olive}` are passed through for
MultiColors. A string a placeholder reads from a role or from `event.*` (a player's name, `event.newname`, a chat
line) has its `{` and `}` turned into `(` and `)`, so a player cannot color the line or pass for an admin message;
the strings of `config.*`, `server.*` and `variables.*` are passed on as they are. Private recipients must be player roles declared by the event, or `this`. Invalid placeholders are left visible and
logged (`tools/import_pack_to_defaults.py` and CI report them for a pack); notification templates are limited to 1024
characters.
For a `this` rule or recipient the same data is available as `this.current_name`, `this.stats.<stat_key>`,
`this.infos.<info_key>` and `variables.this_<stat_key>_change` / `_delta` / `_old` / `_new`.

## A stat's own notification (milestones)

A rule's `notification` is about one rule of one event. Some messages are about the **value** instead, whichever rule
moved it: "Alice just reached 1,000 kills!". `skill` alone is changed by a dozen rules (a kill, a team kill, the
bomb, a round...) that each game's pack redefines, so writing the message on each of them would mean copying it into
every rule of every pack. A stat can carry its own `notification` instead, beside its `events`:

```json
{"entity_type": "player", "stat_key": "kills", "display_name": "Kills", "value_config": {
  "type": "int", "initial": 0,
  "notification": {
    "enabled": "config.MilestoneAnnounce and milestone(variables.this_kills_old, variables.this_kills_new, config.MilestoneKills) and not this.is_bot",
    "broadcast": "{config.ChatTag} {lightgreen}{this.current_name}{default} just reached {olive}{format_num(milestone(variables.this_kills_old, variables.this_kills_new, config.MilestoneKills))}{default} kills!"
  },
  "events": {"player_death": {"role": "attacker", "increment": 1}}}}
```

- It is sent after **any** event that changed the stat, once per entity and event: `variables.this_<stat>_old` is
  the value before the event and `_new` the value after it, however many rules moved it in between. A change another
  entity's rule made with `entity_manager.set_entity_stat` counts too: the skill a round win gives the team's players.
- Its recipients are `this` (the player whose stat it is) and `broadcast`. The roles of an event (`attacker`...)
  are not there: no event is named. `enabled` reads `this`, its `variables.this_*`, `config`, `server` and `now`.
  It is worked out after every event that moves the stat, so write what is nearly always false first: `this` is
  only built when the expression gets to it.
- It is not on a derived stat (`formula`): nothing changes one.
- The messages go to the game server in the event's notify frame, like the ones `player_manager.send_notification`
  sends: a player who is not on the server gets nothing, and the same limits apply.
- A pack that `extends` another one keeps it when it changes the stat's rules: the objects of a stat are merged, and
  `notification` is one (`{"notification": {"broadcast": "..."}}` in the child changes only the message).

`milestone(old, new, steps)` is the line a value went **over, upwards**, between `old` and `new`, and `0` when it
crossed none, so it is both the condition and the number to print:

| `steps` | lines | `milestone(99, 100, steps)` |
|---|---|---|
| `(100, 500, 1000)` or the text `"100, 500, 1000"` | those | `100` |
| `1000` | every multiple of 1000 | `0` |

Reaching a line is crossing it; the next change starts above it, so it is said once. Several lines crossed at once
give the highest. Going down crosses nothing - but a value that goes down and climbs back over a line crosses it
again, so on a stat like `skill` the same line can be announced twice. A config value written `"100, 500, 1000"` is a
list when an expression reads it (see [A config value can be an expression too](rules.md)), and an empty one is no
line at all.

### The shipped packs

Every shipped pack announces a player's kills this way (the zombie packs: their zombie kills and their infections),
with these keys of its `server_config`, on a server's **Configuration** page:

| Key | Default | |
|---|---|---|
| `MilestoneAnnounce` | `true` | `false` turns every milestone message off, the badges' too |
| `MilestoneKills` | `100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000, 100000` | the kills (the zombie packs: zombie kills) announced |
| `MilestoneInfections` | `50, 100, 250, 500, 1000, 2500, 5000, 10000` | zombie packs only: the infections announced |

A list or a single number (`1000`: every thousand); empty announces nothing for that stat.

**The points are announced as badges (#779).** The skill (the points on the zombie packs) has no milestone of its own
any more - `MilestoneSkill` and `MilestonePoints` are gone. Its lines are the badges': a player who earns a higher
badge is announced to everybody, "Alice just earned the Veteran badge! (2,000 points)", whatever stat the badge is about, so moving a
badge's **Needed** moves the announcement with it. It is the player `badge` info's own notification:

```json
{"entity_type": "player", "info_key": "badge", "value_config": {"type": "entity_badge", "initial": "",
  "from_stats": "entity_manager.highest_earned('badge', stats)",
  "notification": {"enabled": "config.MilestoneAnnounce and not this.is_bot and variables.this_badge_new.target_name != '' and (...)",
                   "broadcast": "{config.ChatTag} {this.current_name} just earned the {variables.this_badge_new.infos.name} badge!"}}}
```

An info worked out from stats (`from_stats`) can have a `notification` like a stat's own - `this` and `broadcast`, an
`enabled` - sent when an event's changes change it. `variables.this_<info>_old` and `variables.this_<info>_new` are its
value before and after; an info that names another entity reads as `this.infos.<info>` does, an object with its
`target_name` and its `infos`, so `.infos.name` is the badge's name and `.infos.order` its place on the ladder. The
shipped one says nothing for a badge lost (skill goes down too), and nothing is announced when a player's badge is
worked out again as they connect. A server whose database still has `MilestoneSkill` / `MilestonePoints` rows keeps
them unread.
