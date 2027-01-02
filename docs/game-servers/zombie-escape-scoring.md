# Zombie Escape: how points are given

!!! abstract "In short"
    - Every round the humans win pays the ones alive, by how often the map is played. A boss taken down pays every human 1 point, and the players who hit it up to 8 by how much they did.
    - A zombie gets `human_kill_skill_points` (2) for killing a human, as the Nemesis zombies do, and `infect_skill_points` (1) for infecting one. On a Knife map an infection gives 2 (`knife_map_infect_points`).
    - A human gets a point for so much damage to zombies (`human_damage_needed`), more with more active players and on a map that is played more: 4000 to 8000 on a Normal map with 40 players, and never less than what 32 players need. A round gives 5 points for it at most with a full server, fewer with fewer players (`defending_round_most`). [The tables](../packs/formulas.md#2-how-many-are-playing).
    - Killing a zombie gives no points of its own: the damage to it does. `css_zescape.zombie_kill_skill_points` above `0` pays the kill too. On a Knife map a kill with a knife gives 2 (`knife_map_knife_kill_points`).
    - A few things cost points: being infected 1, a boss that wipes the humans 1 or 2, a round lost on an easy map 2 or as a Mother Zombie 1, leaving as a Mother Zombie 5. Never more than 5 in a round, and nothing below 1500 points ([below](#what-costs-points)).
    - The maps are split into Nemesis, Knife, MG and Normal. A win on a Nemesis map pays the humans 3 points for each Nemesis of the round, on a Knife map a fixed 3; the zombies get 1 on both; an MG map counts nothing.

Every number is on the server's **Formulas** or **Configuration** page. The keys start with `css_zescape.`.

## The players on the server

A round won, its podiums and a boss pay in full on a full server, and their part of it with fewer players.
A win on a Nemesis or a Knife map is the exception: its points are fixed.

```text
part = players / crowd_full_players      held between crowd_min_percent and 100%
```

| Key | Default | |
|---|---|---|
| `crowd_full_players` | `40` | How many players it takes to pay in full. `0`: always in full. |
| `crowd_min_percent` | `25` | The least a quiet server pays. |

With 20 players a win of 25 points pays 13, and a boss half its points (the point of taking part stays). Defending is
different: fewer people, down to 32, need less damage for a point, and get fewer points from it in a round, as [the tables](../packs/formulas.md#2-how-many-are-playing) say. The players are the ones `MinPlayers`
counts: playing, not spectating or AFK, and no bots (`MinPlayersActive`, `MinPlayersBot`). They are counted when the
round ends, the boss falls or the hit lands.

## What a round win pays

**On a Nemesis or a Knife map** (and on an MG map, on a server that [does not pause them](#mapchooser-extended)), every round pays the winners who are alive at its end a fixed number of points, however many are playing (on a Nemesis map, for each Nemesis of the round):

| Key | Default | |
|---|---|---|
| `nemesis_win_points` | `3` | A round the humans win on a Nemesis map, for each Nemesis (Mother Zombie) of the round still on the server: 6 against two. A win pays for one at least. `0`: `fixed_human_win_points`. |
| `fixed_human_win_points` | `3` | A round the humans win on a Knife or an MG map. |
| `fixed_zombie_win_points` | `1` | A round the zombies win. A Mother Zombie has `mother_zombie_win_points` on top, as on every map. |
| `nemesis_fixed_win`, `knife_fixed_win`, `mg_fixed_win` | `true` | `false`: this kind of map pays like a Normal one, below. |

**On a Normal map**, every round the humans win pays the humans who are alive at its end:

```text
points = map_win_points x min(100%, 29% + rank x 1%)
```

`rank` is the map's place by times played among the maps of its [category](#mapchooser-extended) - Nemesis, Knife, MG or
Normal, each with a ranking of its own: the most played pays 30%, the second 31%, and from the 71st
on 100%. A map played for the first time pays 100%. A map played fewer than 5 times (`new_map_plays`) pays the same part of a
lower base, 15 instead of 25 (`new_map_win_points`), and its solo, duo and trio wins, its podiums and its bosses shrink by
as much. The place is worked out when the map starts and kept until it ends.

| Key | Default | |
|---|---|---|
| `map_win_points` | `25` | A win on a map that pays 100%. `0`: nothing. |
| `new_map_plays` | `5` | A map played fewer times than this pays from `new_map_win_points`. `0`: no map does. |
| `new_map_win_points` | `15` | A win on such a map when it pays 100%. |
| `map_first_percent` | `30` | What the most played map of a category pays. |
| `map_step_percent` | `1` | How much more each next map pays. |
| `map_win_who` | `alive` | `team`: every human, dead or alive. |
| `map_announce_seconds` | `-1` | Says in chat what a win pays now, at every round start that counts. `240`: only in the map's first 4 minutes. `0`: never. |

Alive means alive when the round is won **and a second later**: a human the winning nuke kills too is no winner, and one who
respawns after it is not either. Whoever turned into a zombie in the round, a Mother Zombie too, and is a human again at its end
gets no points for the win, nor for a solo, duo or trio.

**The last humans alive get more.** When the humans win with one, two or three of them alive, each of those gets this on top of
the win:

| | Normal map | Nemesis, Knife |
|---|---|---|
| Solo | `solo_win_points` (15) x the map's part x the players' | `fixed_solo_win_points` (3) |
| Duo, each | `duo_win_points` (10), the same way | `fixed_duo_win_points` (2) |
| Trio, each | `trio_win_points` (5), the same way | `fixed_trio_win_points` (1) |

`0` gives nothing for it. The zombies have none.

The points are rounded to the nearest one: with 25, the first four maps pay 8. A round shorter than `MinRoundSeconds` pays
nothing.

## What the round's podiums pay

The top defender and the top infector of a round (srcdslab's TopDefenders and TopInfectors) are paid like a win:

| On a Normal map, at most | #1 | #2 | #3 |
|---|---|---|---|
| Top defenders | **8** (`top_defender_skill_points`) | **5** (`top_defender_second_points`) | **3** (`top_defender_third_points`) |
| Top infectors | **6** (`top_infector_skill_points`) | **4** (`top_infector_second_points`) | **2** (`top_infector_third_points`) |
| Top infectors, the zombies won the round | **8** | **5** | **3**, the top defenders' |

That is on a map that pays 100% with a full server: it is multiplied by the map's part and by the players'. A place that pays
gives 1 point at least, and a fourth place, where the plugin crowns one, 2 at most. `pulsestats_zombie` says who won
since these amounts came; with an older one the infectors always get 6, 4 and 2.

On the maps with fixed points the first place gets these, the second half of it and the third a third (`podium_place_factor`,
`1 / event.rank`), whoever won:

| | Nemesis | Knife |
|---|---|---|
| Top defender | `fixed_top_defender_points` (2) | `knife_top_defender_points` (0) |
| Top infector | `fixed_top_infector_points` (5) | the same (5) |

Both pay in full with `crowd_full_players` (40) players in the round and [their part of it](#the-players-on-the-server)
with fewer. `pulsestats_zombie` says how many there were on each side when the round ended, dead or alive and without the
bots (`humans_count`, `zombies_count`).

The map's part is the win's: 30% for the most played map, 1% more for each next one. A kind of map set to pay like a Normal
one (`nemesis_fixed_win`, `knife_fixed_win`) does so here too.

## What costs points

| What happened | On a full server | Key |
|---|---|---|
| A zombie infects or kills you (not turning into one with nobody infecting you) | **-1** | `infected_points_lost` |
| A boss wipes the humans, and you were alive when the fight began | **-1** | `boss_wipe_points_lost` |
| The same with a boss the humans usually beat (3 fights or more, most of them won by the humans) | **-2** | `boss_wipe_easy_points_lost` |
| The zombies win the round on an **easy map**, and you were a human in it | **-2** | `easy_map_points_lost` |
| The humans win and you were a Mother Zombie | **-1** | `mother_loss_points_lost` |
| You leave as a Mother Zombie before the round ends | **-5**, and everybody is told | `mother_left_points_lost` |

A map is **easy** when the humans won 60% of its rounds or more (`easy_map_win_percent`), over 10 rounds at least
(`easy_map_rounds`): **Humans win (%)** on the map's page. Everybody the round took as a human loses it - infected, killed by a
boss or by the map, gone to spectate, or still alive at its end - and never a Mother Zombie, somebody who joined or spawned as a zombie,
or somebody who joined too late to spawn.

`0` turns one off. What limits them, for everybody:

- With fewer players they shrink [like a win](#the-players-on-the-server): 20 players take 3 for leaving, and an infection
  costs nothing under 20.
- `loss_from_points` (1500): a player with less skill loses nothing.
- `loss_floor_points` (1000): no loss takes anybody below it.
- `loss_round_most` (5): the most one player loses in a round, everything together.
- Nothing is lost while the stats are not counted: too few players, the warmup, a pause.

These cost nothing: the Mother Zombie's own turning, any suicide, an admin's slay, a fall or a trap of the map, a crash, a timeout, a kick, a map
change. The player is told each loss and why, `!pointsinfo` lists them, and **Points lost** on their page adds them up. Leaving
as a Mother Zombie needs the `pulsestats_zombie` that came with it.

## What a boss pays

```text
record = 0.5 + (wins + 2) / (wins + defeats + 4)      1 at most
points = (1 + 7 x your hits / the top hitter's x record, 8 at most) x what a round win pays there of its 25 points
```

- **Every human** gets `boss_fight_skill_points` (`1`), dead or alive, whether they hit it or not. A hitter who was turned since gets
  theirs too.
- **The rest goes by your hits** (the damage, or the hits of a counter), next to the top hitter's: the top hitter gets all 7
  (`boss_kill_skill_points`), who did half as much half of it. `boss_top_hitter_skill_points` (`0`) can add a bonus for the first.
- **Never more than** `boss_max_points` (`8`), where a round win gives `map_win_points` (`25`). Like the win, the boss pays its
  part of it by the map and by the players on the server (`boss_win_share`): when a win pays 13 a boss pays 4 at most, and on a
  Nemesis or a Knife map, where a win is 3, a boss is 1.
- **The boss points of the map** are those 7, or the **Boss points** typed on the map's page.
- **A boss the humans usually beat pays less** for the same hits: x0.5 (`boss_multiplier_min`) for one that never wins, x0.62 for 1 of
  20 fights, x0.79 for 5 of 20, and x1, the most, from half its fights won. A new boss is x1, and a few fights count little. It is
  worked out when the fight starts. `boss_by_record` at `false` makes every boss worth the same.
- `boss_reward_who` `team` gives every human the boss's points instead, and who hit it the point of taking part on top.
- **Bosses beaten** counts the ones a player helped with: at least `boss_helper_min_percent` (`10`) percent of what the
  average hitter did.
- **The boss earns points too**, for the ranking of the bosses: `boss_human_kill_points` (`2`) for each human it kills and
  `boss_wipe_points_per_human` (`0.5`) for each human who was in the fight when it began, when it wipes them: 20 for 40
  humans, 8 for 15 (it is rounded), 1 at least. A wipe less than 30 seconds into the fight gives it nothing
  (`boss_wipe_min_seconds`).
- **By hand**: a **Points multiplier** typed on the boss's page wins. `0` pays nothing, `-1` works it out from the record.
- **A boss the map removed** with more than `boss_max_health_left` (`50`) percent of its health left pays nobody.
- **Each map's boss is its own**: "Bahamut" on two maps is two bosses. Two bosses with one name on the same map are one.
- Its page says whether its health is damage (a breakable) or hits (a counter), and the hits it takes per human.

This needs the BossHP version that says how a fight ended (`share`, `health_left`...). With an older one everybody who
hit the boss gets the same.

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
`normal_maps`), and a column of the maps' ranking. Each has its own popularity ranking, which
decides what a round win pays.

**Finding a map.** Maps → *Advanced search*, on its *Ranking* or its *Entities* tab, → *Filter by an info* takes any of these infos, several at once:
**Only for** contains `Leader` (or `VIP`, `Admin`), **Only for** is empty (the maps anybody may nominate), **Players
needed** is at most 30, **Tier** is Extreme. The search is in the address, so it is a link to share.

**The cooldown, twice.** **Fixed cooldown (maps)** and **Fixed cooldown (time)** are the one a map is given each time it is
played: its own `Cooldown` and `CooldownTime` in `mapchooser_extended.cfg`, or `mce_exclude` and `mce_exclude_time`, as
`mce_cooldown_mode` uses them. They do not go down. **Cooldown (maps)** and **Cooldown ends** are what is left of it now.

**MG maps do not count.** While one is played every stat is paused, playtime included, and every round start says so.
It is the config key `PauseStatsWhen` (`scope.type == 'map' and scope.infos.category == 'MG'`): empty it to count them,
with the fixed win points of the Nemesis maps, or write `scope.infos.category in ['MG', 'Knife']` to pause more.
`PauseStatsName` is what the chat says.

**What happens to the maps**, from the forwards of Mapchooser Extended and Nominations Extended: how many times a map was
nominated (one that is gone before the vote - taken back, replaced, removed by an admin, or its player left - is taken off again), won the vote and was extended, how many maps each player
nominated, the most nominated map of the day and of the week, and the server's *Next map*, a link like its current one.

| Cvar | Default | |
|---|---|---|
| `sm_pulsestats_mce` | `2` | `2` every map of the map list, `1` the map being played, `0` nothing. With `1` a map is Normal until it is played. |
| `sm_pulsestats_mce_names` | `0` | `1`: the website calls a map by its `DisplayName`. A name given in the panel is kept. |
