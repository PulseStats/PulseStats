# Rules and expressions

!!! abstract "In short"
    - A **rule** says what an event does to a stat: "on `player_death`, add 1 to the attacker's `kills`".
    - Rules are JSON with small Python-like **expressions**. The website edits them as a form (Entity types → a type → Definitions).
    - New to this? Start with [Common tasks](recipes.md), which has ready-made examples.


> Everything in this chapter can also be done in the panel: `/servers/<ref>/types/<code>` → Definitions edits a
> stat's rule as a form (which event, which participant, the operation or an if/elif/else chain, the values it
> works out first, the messages it sends) with a JSON tab showing the same `value_config` and a **Check** button
> that compiles it. The form refuses to rewrite what it cannot express — several blocks for one event, a condition
> nested inside a value — and shows those as JSON instead. Read on for what the JSON means.

A stat says what each event does to it:

```json
{
  "entity_type": "player", "stat_key": "kills", "display_name": "Kills", "is_leaderboard": true,
  "value_config": {
    "type": "int", "initial": 0,
    "events": {
      "player_death": {
        "role": "attacker",
        "increment": [
          { "if": "attacker.target_name != victim.target_name", "then": 1 },
          { "else": 0 }
        ]
      }
    }
  }
}
```

- Operations: `increment`, `decrement`, `absolute` (set). The value is a number, a bool, an expression, an
  `if` / `elif` / `else` list (the first branch whose condition is true gives the value; no branch = no change), or
  a `for` loop over a list ([Looping over a list](rules-actions.md#looping-over-a-list-for)).
- Declare rule-local values before operations with `"variables": {"skill_ratio": "victim.stats.skill / max(attacker.stats.skill, 1)"}`.
  Use `variables.skill_ratio` in `if` / `elif` conditions and their `then` expressions. An operation can also capture
  its final evaluated operand for later rules: `"increment": {"variable": "attacker_skill_change", "value": 3}`.
  Names must be unique within that event, and values do not carry across events.
- `role` says which participant the stat belongs to. It can be left out when the event has exactly one role of the
  stat's entity type. A list of blocks lets a stat react once per role (`skill` in `games/css_default.json`: the attacker gains,
  the victim loses). `"role": "this"` applies the rule to every connected player, for events that have no player
  ([Events without a player](rules-time-and-notifications.md#events-without-a-player-role-this)).
- All rules of an event are computed from the values **before** the event, then applied: `attacker.stats.skill` and
  `victim.stats.skill` are fair whatever order the stats are in.
- `"min": 0`, `"max": "config.css_zescape.zombie_infect_points_max_normal"` clamp the result.
- `"formula": "stats.damage_total // config.css_zescape.human_damage_required"` makes a derived stat (it cannot have `events`).

What an expression can read:

| Name | |
|---|---|
| `event` | `event.name` and the payload fields: `event.headshot`, `event.damage` |
| `<role>` | each participant: `attacker.stats.kills`, `victim.infos.slot`, `.target_name`, `.name`, `.id`, `.type`; players also have `.unique_id` and `.is_bot` |
| `this` | the entity the rule applies to: the participant of its `role`, or each connected player in turn for `"role": "this"` |
| `server` | `server.name`, `.short_name`, `.players` (how many are online), `.online_players` (who: each one read like a role, `.target_name`, `.stats.<key>`, `.infos.<key>`), `.max_players`, `.stats.<key>`, `.infos.<key>`; with the CS:S pack, `server.infos.current_map` is the map entity (`.target_name`, `.stats.<key>`) |
| `config` | the server config: `config.css_zescape.human_damage_points` |
| `now` | unix time (seconds) |
| formulas | `stats`, `infos`, `this`, `config` |

Syntax: numbers, strings, `true` / `false` / `null`, `+ - * / // % **` (`%` on numbers only, no string formatting),
`& |`, comparisons (also chained: `1 < x <= 10`), `in`, `not in`, `is`, `is not`, `and` / `or` / `not`, `a if cond else b`,
lists and tuples, `x[0]`, and the functions `min max abs int float str bool len round floor ceil format_num`,
`format_duration duration timestamp` ([durations and points in time](rules-time-and-notifications.md#durations-and-points-in-time)),
`milestone` ([milestones](rules-time-and-notifications.md#a-stats-own-notification-milestones)),
`decay(value, seconds, half_life)` (what is left of a score that halves every `half_life` seconds) and the string
helpers `to_upper to_lower startswith endswith contains replace concat`. Names and attributes
starting with `_` are refused, an expression is at most 512 characters and nests at most 100 levels deep, powers and
products are size-limited (a product of strings or lists at 10,000 characters or items, nested lists included), the
text that `+`, `replace()`, `concat()`, `str()` and the other functions build is at most 10,000 characters too, and
`round()` takes at most 64 digits.
Syntax errors are reported when the stat is registered; errors on an event (an unknown name, `'a' + 1`) skip that stat
and are logged once.

**A config value can be an expression too**. With `"increment": "config.skill_config_for_boss"` and

```json
"server_config": {
  "skill_config_for_boss": "10 if server.current_map.infos.level > 1 else 5"
}
```

the rule gains 10 on a map above level 1 and 5 on the others: a string read under `config` is worked out again, in the
context of the expression that read it (the rule's `event`, its roles, `server`, `variables`...), whenever it is
valid expression syntax, more than a lone name or literal, and every name it reads is in that context. Everything
else stays the text it is: `"skill"`, `"{green}[PulseStats]{default}"`, `"Top-Killer"`, `"5"`. A config formula may read
another one (`"config.boss_points * 2"`), at most 8 deep and never itself, and one expression works out at most 64
config formulas in all, every level counted; an error in one names its key. Only values read by an expression are
worked out: the settings the daemon reads itself (`MinPlayers`, `IncludeBots*`...) keep
their kind, and the panel refuses a formula there. Anywhere else a number and a formula may replace each other: `5`
typed over a formula in the panel is the number 5, and the API refuses the text `"5"` there.

**A division by zero is `0`**, for `/`, `//` and `%` alike. `stats.headshots / stats.kills` is the normal shape of a
ratio and it divides by zero for every player who has not killed anybody yet; a pack would otherwise have to write
`stats.headshots / stats.kills if stats.kills else 0` around every one of them. Only numbers divide: `'a' / 0` is still
the type error it is. A derived stat whose formula fails for a real reason (an unknown name) reads as its `initial`
rather than as nothing, and is logged once instead of on every read.
