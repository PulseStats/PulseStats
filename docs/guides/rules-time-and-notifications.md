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
- Info rules of an event are applied **before** its stat rules, so a stat rule on the same event that reads
  `this.infos.round_mz` sees the value the info rule just set.
- The rule is evaluated once per player, so use it on rare events (`round_start`, `map_start`), not on events that
  fire constantly such as `player_hurt`.

## Stat event notifications

Notifications belong to the stat rule that causes the change, not to the event definition. Add `notification` beside
the operation in a stat's `value_config.events.<event>` rule. Its keys are recipient player roles, `this` or `broadcast`; its
values can be chat templates or `{ "message": "...", "enabled": "expression" }` objects. `enabled` may also be set on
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
