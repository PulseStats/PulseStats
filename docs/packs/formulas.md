# Formulas explained

!!! abstract "In short"
    - A **formula** is what something is worth. Many are a plain **amount** (a headshot is `1`). Others are **worked out**: from
      the players, the map, the boss or how many people are on.
    - They are on the server's **Formulas** page. To change the points of a game you only need to change amounts: the worked out
      ones read them.
    - The packs come in three families, and each is explained below: [classic games](#classic-games), [zombie
      mods](#zombie-mods) and [Zombie Escape](#zombie-escape).

## Reading a formula

This is what a kill gives in the classic packs, `skill.player_death.attacker`:

| Case | Value |
|---|---|
| **Killed themselves** | `0` |
| **No ratio cap** (`SkillRatioCap` is 0) | `min(int(victim.stats.skill / max(attacker.stats.skill, 1) * config.skill.kill_base_points * weapon.infos.multiplier), config.SkillMaxChange)` |
| otherwise | `int(max(0.7, min(1.4, victim.stats.skill / max(attacker.stats.skill, 1))) * config.skill.kill_base_points * weapon.infos.multiplier)` |

The cases are tried from the top, and the first one that is true gives the value. The second one says, piece by piece:

| Piece | Meaning |
|---|---|
| `victim.stats.skill / max(attacker.stats.skill, 1)` | How much better the victim is. `max(..., 1)` keeps it from dividing by zero. |
| `* config.skill.kill_base_points` | times the amount `skill.kill_base_points` (5) |
| `* weapon.infos.multiplier` | times the weapon's **Multiplier**, typed on the weapon's page |
| `int(...)` | cut to a whole number |
| `min(..., config.SkillMaxChange)` | and never more than `SkillMaxChange` (25) |

### What a formula can read

| Written | What it is |
|---|---|
| `config.<key>` | Another config key, or another formula |
| `event.<field>` | What the plugin said: `event.damage`, `event.headshot`, `event.rank` |
| `attacker`, `victim`, `player`, `weapon`, `map`, `team`, `boss` | Who and what took part: `map.target_name`, `attacker.stats.kills`, `weapon.infos.multiplier` |
| `server` | `server.players` (how many are on), `server.counting.players` (how many are playing), `server.infos.current_map` |
| `variables.<name>` | Something the rule worked out before |

Each pack's page lists its events with their roles and fields. The words of the language (`and`, `or`, `x if y else z`, `min`, `max`,
`round`, `contains`...) are in [Rules and expressions](../guides/rules.md).

Three things worth knowing:

- `int(x + 0.5)` rounds to the nearest whole number: `2.5` is 3 and `2.4` is 2. `int(x)` alone always rounds down.
- Dividing by zero gives `0`, not an error.
- A formula that reads something the event does not have gives nothing for that event, and the daemon's log says so once.

## Changing one

1. Open the server, then **Formulas**.
2. In **Normal** mode, change the number. A worked out formula has a field for each case that is a number.
3. In **Advanced** mode, write it as a number, as cases (if / elif / else) or as an expression.
4. Save. It counts from the next event. What was given before does not change.

Cases can be written for any amount, on what its event has. A kill knows its weapon, so `skill.kill_base_points` can be 10 with
the knife and 5 with everything else:

```json
[
  {"if": "weapon.target_name == 'knife'", "then": 10, "label": "With the knife"},
  {"else": 5}
]
```

## Classic games

`css_default`, `source_default` and every pack built on it. A kill **moves** points from the victim to the attacker, by how good
they both are. Everything else is an amount per action.

| The attacker has | The victim has | Weapon | The attacker gets |
|---|---|---|---|
| 1,000 | 1,000 | x1 | 5 |
| 1,000 | 2,000 | x1 | 10 |
| 2,000 | 1,000 | x1 | 2 |
| 1,000 | 1,000 | x2 | 10 |
| 1,000 | 8,000 | x1 | 25, the most (`SkillMaxChange`) |

What the victim loses is `skill.player_death.victim`, by `SkillMode`. Of a kill that gave 10:

| `SkillMode` | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| The victim loses | 10 | 7 | 5 | 2 | 0 |

With `SkillRatioCap` above 0 the two players' difference is held between 0.7 and 1.4: killing somebody twice as good gives 7
rather than 10, and somebody half as good 3 rather than 2.

**Kill streaks** add up. The second kill without dying gives `skill.kill_streak_2` (1), the third `skill.kill_streak_3` (2), and so
on up to the twelfth. Five kills in a row are 1 + 2 + 3 + 4 = 10 points on top of the kills.

**Team rewards** pay twice: `team_points.<event>` to the team itself, and `skill.<event>` to every player of it.

**An action's amount** is `skill.<event>`. A negative one takes points away, and `0` counts the action without giving anything.

## Zombie mods

`css_zombie`. Nobody loses points for being infected or killed: points are only earned.

| What | Key | Points |
|---|---|---|
| A zombie infects a human | `css_zombie.infect_skill_points` | 2 |
| Somebody they infected infects another | `css_zombie.super_infect_skill_points` | 2 |
| A zombie kills a human instead of infecting them | `css_zombie.human_kill_skill_points` | 2 |
| A human kills a zombie | `css_zombie.zombie_kill_skill_points` | 5 |
| A human deals 1000 damage to zombies | `css_zombie.human_damage_required`, `css_zombie.human_damage_points` | 1 |
| The top defender, the top infector | `css_zombie.top_defender_skill_points`, `css_zombie.top_infector_skill_points` | 10, by the players |
| The other places of both podiums | `css_zombie.top_defender_podium_points`, `css_zombie.top_infector_podium_points` | 3, by the players |

**By the players** means a podium pays in full with 40 players in the round (`css_zombie.crowd_full_players`) and its part of it with
fewer: 5 for the first with 20. It never goes under a quarter (`css_zombie.crowd_min_percent`), which is 3.

## Zombie Escape

`css_ze`. A zombie gets 2 for killing a human (`human_kill_skill_points`) and 1 for infecting one (`infect_skill_points`), or 2 on a
Knife map (`knife_map_infect_points`). A human gets 1 for so much damage to zombies, by the players and the map
([below](#2-how-many-are-playing)), and nothing for the kill itself. A human also
earns with map wins, bosses, defending and the podiums. Four things decide how much.

### 1. The map

A **Normal** map pays more the less it is played. The most played one pays 10% (`map_first_percent`), each next one 1% more
(`map_step_percent`), and a map played for the first time 100%. A map played fewer than 5 times (`new_map_plays`) pays its part of
**15** instead of 25 (`new_map_win_points`).

A **Nemesis** or **Knife** map pays fixed points instead. An **MG** map counts nothing, unless you empty `PauseStatsWhen`.
The category comes from the map's description in Mapchooser Extended.

### 2. How many are playing

64 players (`crowd_full_players`) pay in full, 32 half, 16 or fewer a quarter (`crowd_min_percent`).

What a human gets for a round won, with both together (`map_win_payout`):

| The map | 64 players | 32 players | 16 players |
|---|---|---|---|
| The 91st most played on | 25 | 13 | 6 |
| The same, played fewer than 5 times | 15 | 8 | 4 |
| The 50th most played | 15 | 7 | 4 |
| The most played | 3 | 1 | 1 |
| Nemesis or Knife (fixed) | 3 | 3 | 3 |

The last humans alive get more on top: **15** for a solo win, **10** each for a duo and **5** each for a trio (`solo_win_points`,
`duo_win_points`, `trio_win_points`), times the map's part and the players' as the win itself. On a Nemesis or Knife map they
are fixed too: **3**, **2** and **1** (`fixed_solo_win_points`...).

The top defenders and the top infectors of a round are paid like the win, each place from its own points:

```text
points = the place's points x map's part x players' part      1 at least
```

| On a map that pays 100% | 64 players | 48 | 32 | 16 |
|---|---|---|---|---|
| Top defender #1 | 8 | 6 | 4 | 2 |
| #2 | 5 | 4 | 3 | 1 |
| #3 | 3 | 2 | 2 | 1 |
| Top infector #1 | 6 | 5 | 3 | 2 |
| #2 | 4 | 3 | 2 | 1 |
| #3 | 2 | 2 | 1 | 1 |

**When the zombies win the round, the top infectors get what the top defenders do**: 8, 5 and 3. The keys:
`top_defender_skill_points`, `top_defender_second_points`, `top_defender_third_points` and the same three of `top_infector_`.

On a Nemesis map the first defender gets 2, on a Knife map 0, and the first infector 5 on both, whoever won: the second half
of it and the third a third (`podium_place_factor`).

**Defending** gives 1 point for so much damage (`human_damage_needed`), and so many points a round at most. Both follow the
**active** players: each one counts, and spectators, AFK players and bots do not. The knife's own damage never counts.

| Damage for 1 point | 32 players or fewer | 40 | 48 | 56 | 64 |
|---|---|---|---|---|---|
| Normal, the 91st most played on | 2167 | 2625 | 3083 | 3542 | 4000 |
| Normal, the 41st | 3370 | 4083 | 4796 | 5509 | 6222 |
| Normal, the 24th | 3780 | 4579 | 5379 | 6178 | 6978 |
| Normal, the most played | 4333 | 5250 | 6167 | 7083 | 8000 |
| Nemesis, the 11th on | 6667 | 7500 | 8333 | 9167 | 10000 |
| Nemesis, the most played | 13333 | 15000 | 16667 | 18333 | 20000 |
| Knife, the 11th on | 10000 | 12500 | 15000 | 17500 | 20000 |
| Knife, the most played | 20000 | 25000 | 30000 | 35000 | 40000 |

- **The players**: a quiet server needs what 32 players do (`damage_least_players`), so it is no place to farm. Each one more needs a
  little more.
- **The map**: the most played of its kind takes twice the damage (`damage_map_first`), going down evenly to once at the 91st place
  (`damage_map_places`), the 11th for the Nemesis and Knife maps (`fixed_map_damage_places`). A map played for the first time takes
  it once. `damage_by_map` at `false` leaves the map out.

| Active players | The most points from damage in a round |
|---|---|
| 12 or fewer | 1 |
| 13 to 25 | 2 |
| 26 to 38 | 3 |
| 39 to 51 | 4 |
| 52 or more | 5 |

That is `defending_round_most` (5) x the players / 64, rounded up, 1 at least; `0` is no limit. What is past it still counts for the
damage stats and the top defenders. The amounts: `human_damage_required` (1250) and `human_damage_most` (4000) for a Normal map,
`fixed_map_damage_least` (5000), `special_map_damage_required` (10000, Nemesis) and `knife_map_damage_required` (20000), from a quarter of
a full server to a full one.

### 3. The boss

Every human gets **1** when a boss is taken down. The hits give the rest, next to the top hitter's:

```text
points = (1 + 7 x your hits / the top hitter's x the boss's record, 8 at most) x the win's part      1 at least
```

| Part | Key | |
|---|---|---|
| `1` | `boss_fight_skill_points` | For every human, whether they hit it or not |
| `7` | `boss_base_points` | **Boss points** on the map's page, else `boss_kill_skill_points` (7) |
| your hits | `boss_hits_factor` | 1 for the top hitter, 0.5 for half their hits |
| the boss's record | `boss_multiplier` | 0.5 + the part of its fights it won, 1 at most: 0.5 for a boss the humans always beat, 1 for one that wins half its fights or is new. Or the **Points multiplier** typed on its page |
| `8` | `boss_max_points` | The most a boss gives a player, where a win gives 25 |
| the win's part | `boss_win_share` | What a round win pays there of its 25: the map's part x the players' part, or 3 of 25 on a Nemesis or Knife map |

On a map that pays 100%, a boss that is x1:

| You hit it | 64 players | 32 players | 16 players |
|---|---|---|---|
| the most | 8 | 4 | 2 |
| three quarters of the top hitter's | 6 | 3 | 2 |
| half | 5 | 2 | 1 |
| a quarter | 3 | 1 | 1 |
| never | 1 | 1 | 1 |

A boss the humans usually beat pays less for the same hits, with 64 players:

| It won | | The top hitter | Half their hits | Every other human |
|---|---|---|---|---|
| half its fights or more, or is new | x1 | 8 | 5 | 1 |
| 5 of 20 | x0.79 | 7 | 4 | 1 |
| 1 of 20 | x0.62 | 5 | 3 | 1 |
| 0 of 100 | x0.52 | 5 | 3 | 1 |

The record never lifts anybody over 8, so more hits stay more points on a hard boss too.

**The boss earns points too**, for the ranking of the bosses: 2 for each human it kills (`boss_human_kill_points`) and, when it
wipes them, half a point for each human who was there when the fight began, 1 at least: 20 for 40 humans, 1 for a single one
(`boss_wipe_points_per_human`). A wipe less than 30 seconds into the fight gives it nothing (`boss_wipe_min_seconds`).

### 4. The side

The **zombies** of a round they win get 1 on a Nemesis or Knife map (`fixed_zombie_win_points`) and nothing on a Normal one, and
each **Mother Zombie** of the round 5 more (`mother_zombie_win_points`), times the players' part.

### The switches

| To | Change |
|---|---|
| Pay every human of a won round, dead or alive | `map_win_who` = `team` |
| Pay a boss to the whole team | `boss_reward_who` = `team` |
| Pay every boss the same, however often it wins | `boss_by_record` = `false` |
| Ignore how many are playing | `crowd_full_players` = `0` |
| Pay Nemesis or Knife maps like the others | `nemesis_fixed_win` or `knife_fixed_win` = `false` |
| Pay for killing zombies | `zombie_kill_skill_points` above `0` |

All these keys start with `css_zescape.`. The whole story, with the podiums and Mapchooser Extended: [Zombie Escape:
points](../game-servers/zombie-escape-scoring.md). Every key and formula: [the pack's page](css_ze.md).

### What costs points

Being infected 1, a boss that wipes the humans 1 (2 when they usually beat it), a round the humans lose on an easy map
(they win 60% of its rounds or more) 2, a round lost as a Mother Zombie 1, leaving as a Mother Zombie 5. That is with 64 players; fewer lose their part of it, rounded:

```text
loss = min(points x players' part,  5 - lost this round already,  skill - 1000)      0 with less than 1500 skill
```

[All of it, with the keys](../game-servers/zombie-escape-scoring.md#what-costs-points).
