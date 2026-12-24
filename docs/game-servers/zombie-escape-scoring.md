# Zombie Escape: points by difficulty

!!! abstract "In short"
    - `games/css_ze_scoring.json` is a pack of its own, built on `css_ze.json`: everything of [Zombie Escape](zombie-escape.md), with other points.
    - A boss pays the players who helped take it down, by how often it wins. A round win pays by how often the map is played.
    - The maps are split into Nemesis, Knife, MG and Normal.
    - `css_ze.json` is unchanged: load one or the other with **Load a pack**.

Every number is on the server's **Formulas** or **Configuration** page. The keys start with `css_zescape.`.

## What a round win pays

Every round the humans win pays the humans who are alive at its end:

```text
points = map_win_points x min(100%, 9% + rank x 1%)
```

`rank` is the map's place among the maps by times played: the most played pays 10%, the second 11%, and from the 91st
on 100%. A map played for the first time pays 100%. The place is worked out when the map starts and kept until it ends.

| Key | Default | |
|---|---|---|
| `map_win_points` | `25` | A win on a map that pays 100%. `0`: nothing. |
| `map_first_percent` | `10` | What the most played map pays. |
| `map_step_percent` | `1` | How much more each next map pays. |
| `map_win_who` | `alive` | `team`: every human, dead or alive. |
| `map_announce_seconds` | `240` | Says what a win pays at the round starts of a map's first seconds. `0`: never. |

The points are rounded to the nearest one: with 25, the first two maps pay 3. A round shorter than `MinRoundSeconds` pays
nothing.

## What a boss pays

```text
multiplier = 2 x (wins + 2) / (wins + defeats + 4)      held between 0.25 and 2.5
points     = multiplier x (boss_kill + boss_fight points, + the bonus of the top hitter)
```

| The boss won | Multiplier |
|---|---|
| 19 of 20 fights | x1.75 |
| 10 of 20 | x1 |
| 1 of 20 | x0.25 |
| none yet | x1 |

- **Who is paid**: everybody who helped, all the same. Helping is doing at least `boss_helper_min_percent` (`10`) percent
  of what the average hitter did, so a stray bullet is not. Dead or turned by the end, they still helped.
  `boss_reward_who` `team` pays every human `boss_kill_skill_points` instead.
- **By hand**: a **Points multiplier** typed on the boss's page wins. `0` pays nothing, `-1` works it out.
- **A boss the map removed** with more than `boss_max_health_left` (`50`) percent of its health left pays nobody.
- **Each map's boss is its own**: "Bahamut" on two maps is two bosses. Two bosses with one name on the same map are one.
- Its page says whether its health is damage (a breakable) or hits (a counter), and the hits it takes per human.

This needs the BossHP version that says how a fight ended (`share`, `health_left`...). With an older one everybody who
hit the boss helped.

## Mapchooser Extended

`pulsestats_mce` is optional: next to srcdslab's
[Mapchooser Extended](https://github.com/srcdslab/sm-plugin-mapchooser-extended) (a version with map tiers) it fills
the *Nomination* category of every map's page, and it does nothing without it.

**The split.** A map's category comes from its `Description`, in any letter case, the first that fits:

1. contains `Nemesis`: **Nemesis**
2. contains `Knife`: **Knife**
3. has the word `MG` (not the end of "omg" or "dmg"): **MG**
4. anything else, or no `Description`: **Normal**

Each category is a list of its own under **Maps** and in game (`!getstats nemesis_maps`, `knife_maps`, `mg_maps`,
`normal_maps`), and a column of the maps' ranking. There is one popularity ranking, for all the maps together.

| Cvar | Default | |
|---|---|---|
| `sm_pulsestats_mce` | `2` | `2` every map of the map list, `1` the map being played, `0` nothing. With `1` a map is Normal until it is played. |
| `sm_pulsestats_mce_names` | `0` | `1`: the website calls a map by its `DisplayName`. A name given in the panel is kept. |
