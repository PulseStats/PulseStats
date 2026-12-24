# Zombie Escape: points by difficulty

!!! abstract "In short"
    - `games/css_ze_scoring.json` is a pack of its own, built on `css_ze.json`: everything of [Zombie Escape](zombie-escape.md), with other points.
    - A boss pays the players who helped take it down, by how hard it is. A round win pays by how hard and how rarely played the map is.
    - `css_ze.json` is unchanged: load one or the other with **Load a pack**.

## What a boss pays

A helper of a boss that was taken down gets

```text
points = boss multiplier x ((boss_kill + boss_fight points) x what they did + the top hitter's bonus)
```

Every number and every step is on the server's **Formulas** page (category *Boss*), every choice on its
**Configuration** page. All the keys start with `css_zescape.`; the default is in bold.

| Question | Keys |
|---|---|
| **Who is paid?** | `boss_reward_who`: **`helpers`**, or `team` (every human gets the kill's points, the helpers the fight's on top). |
| **Who helped?** | `boss_helper_min_percent` (**10**): at least that percent of what the average hitter did. One stray bullet is no help; `0` makes it one. |
| **How is it shared?** | `boss_split`: **`share`** (more for who did more, from `boss_split_min` **0.5** to `boss_split_max` **1.5** times the points) or `flat`. |
| **What is a hard boss?** | `boss_difficulty`: **`both`**, `record` (how often it wins), `health` (the hits it takes per human against the server's average boss) or `off`; held between `boss_multiplier_min` (**0.25**) and `boss_multiplier_max` (**2.5**). |
| **Was it taken down?** | `boss_max_health_left` (**50**): a boss that ended with more than this percent of its health was removed by the map, and pays nobody. |

- **One boss at a time**: type a **Points multiplier** on the boss's page to set it by hand. `0` pays nothing (a small NPC), `-1` works it out.
- **Health that is damage and health that is hits.** A breakable loses the damage of each bullet, a counter (and an
  HP bar) the same for every hit, so 5,000 of one is not 5,000 of the other. BossHP says which one a boss is (its
  page shows *Health counted in*) and how many **hits** the fight took, and only the hits are compared.
- A boss's multiplier is worked out when its fight starts, from the fights before it: everybody in a fight is paid by the same one. A new boss is x1.
- This needs the BossHP version that says how a fight ended (`share`, `health_left`, `total_hits`...). With an older 2.1.0
  build, everybody who hit the boss helped, they are all paid the same, and only the record counts.

## What a round win pays

```text
points = map_win_points x map multiplier x how full the server is
map multiplier = difficulty x popularity
```

| Part | Keys |
|---|---|
| The amount | `map_win_points` (**10**, `0` pays nothing), for `map_win_who`: **`alive`** (who escaped) or `team`. |
| **Difficulty** | `map_difficulty`: **`record`** (how often the humans lose the map: x1 at half its rounds) or `off`; between `map_difficulty_min` (**0.5**) and `map_difficulty_max` (**2**). A *Difficulty* typed on the map's page wins, then one typed on its [tier's](#mapchooser-extended). |
| **Popularity** | `map_popularity`: **`recent`** (hours played lately, a full server counting more, halved every `map_popularity_days` **30**), `all_time` (times played) or `off`. The most played map pays `map_popularity_floor` percent (**40**), rising to 100% at rank `map_popularity_ranks` (**90**). Off until `map_popularity_min_maps` (**10**) maps are ranked. |
| **A quiet server** | `map_full_server` (**40**): with half of these players a win pays half. `0`: it does not matter. |

"10% for the most played map, 11% for the second, up to 100%" is `map_popularity` `all_time`, `map_popularity_floor`
`10`, `map_popularity_ranks` `91` and `map_difficulty` `off`.

The multiplier is worked out when the map starts and kept until it ends. The first round starts of a map say it
in chat (`map_announce_seconds`, **240**; `0` never), and the map's page shows it with its rank and its win rate.
A round shorter than `MinRoundSeconds` pays nothing and counts for nothing. A map's rounds won and lost are counted
from the day this pack is loaded: until then every map is x1.

## Mapchooser Extended

`pulsestats_mce` is optional: next to srcdslab's
[Mapchooser Extended](https://github.com/srcdslab/sm-plugin-mapchooser-extended) (a version with map tiers) it fills
the *Nomination* category of every map's page, and it does nothing without it: description, tier, players needed,
hours, who can nominate it, extends, cooldown.

| Cvar | Default | |
|---|---|---|
| `sm_pulsestats_mce` | `1` | `0` nothing, `1` the map being played, `2` every map of the map list: a page for the maps never played too, and the cooldowns. |
| `sm_pulsestats_mce_names` | `0` | `1`: the website calls a map by its `DisplayName`. A name given in the panel is kept. |

Each tier is an entity (*Map tiers*). Type a **Difficulty** on its page and every map of the tier pays by it; `-1`
leaves it to each map's own record.
