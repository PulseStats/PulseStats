# Zombie Escape

!!! abstract "In short"
    - A Zombie Escape server runs `pulsestats_zombie` and srcdslab's **BossHP** (2.1.0 or newer), which sends its boss fights itself.
    - The round's podiums come from srcdslab's **TopDefenders** and **TopInfectors** when the server runs them: `pulsestats_zombie` reads them. No copy of any of these plugins is needed.

`pulsestats_zombie` is the zombie half of a ZE server. The escape half comes from the plugins that already own it,
unchanged, installed from srcdslab's own releases:

- **[BossHP](https://github.com/srcdslab/sm-plugin-BossHP)** sends the boss fights to `pulsestats_core` itself,
  from version 2.1.0. It builds its events with `PulseStatsEvent` ([Plugin API](../contributing/plugin-api.md)), so it
  needs nothing of PulseStats but `pulsestats.inc`, and does nothing without `pulsestats_core` loaded.
- **[TopDefenders](https://github.com/srcdslab/sm-plugin-TopDefenders)** and
  **[TopInfectors](https://github.com/srcdslab/sm-plugin-TopInfectors)** send nothing. `pulsestats_zombie` asks them
  for each player's place on the podium they just crowned (`TopDefenders_GetClientRank`,
  `TopInfectors_GetClientRank`), so nothing is counted twice. Both are optional, on any zombie server.

Load `games/css_ze.json` and every stat below follows.

| What happens | The event | What the pack does with it |
|---|---|---|
| A fight begins | `boss_start` (`max_health`, and how many humans and zombies were alive), sent on the boss's **first read health** rather than when its entities are found: that is a frame or more earlier, before BossHP knows what the boss has, and a boss whose health never appears is a config error rather than a fight | the boss's `fights_started`, and its `map` info: the map it is fought on, a column of the bosses' ranking tables that links to the map |
| A human hits the boss | `boss_damage`, added up per boss and per player and sent every `sm_bosshp_pulsestats_interval` seconds with `hits` | the player's `boss_damage` / `boss_hits`, the boss's `damage_taken` / `hits_taken`, the humans' `boss_damage_dealt` |
| A human dies to no player during a fight | `boss_kill` | the player's `boss_deaths`, the boss's `kills` and `css_zescape.boss_human_kill_points` |
| The boss is defeated | `boss_dead` (`team`: the humans), then one `boss_fight_end` per hitter with its `rank` and its `share` | **the players who helped** are paid and told: see [What a boss pays](#what-a-boss-pays) |
| The boss wipes the humans | `boss_win` (`team`: the zombies) | the boss's `wins`, `humans_wiped` and `css_zescape.boss_wipe_points`, announced to everybody |
| The humans win | `round_end` (`winner`: humans) | the humans who escaped are paid and told: see [What a round win pays](#what-a-round-win-pays) |
| The zombies win | `round_end` (`winner`: zombies) | every Mother Zombie of the round (`round_mz`, alive or not) gets a `mother_zombie_wins` and `css_zescape.mother_zombie_win_points` of skill, and is told |
| The round ends | `round_top_defender` / `round_top_infector` from `pulsestats_zombie`, one per player of the podium each plugin crowns, with their `rank` | `top_defender_rounds` / `top_infector_rounds` and the skill of a podium place |

**Knife damage is not defending damage.** A human's knife hits on a zombie give no defense points and are left out of their (and the server's) *Defending damage*, the total those points are counted from; the knife's own weapon stats still count them.

The boss damage is batched for the same reason the hits are ([Chat, hits and shots](chat-hits-and-shots.md)): a human emptying a P90 into a boss is sixty
health changes a second, and BossHP sees every one of them. The push hangs off `Hits_Add()`, the one place every
hit on a boss goes through — so it counts what BossHP counts, whatever reported it — and is added up **per boss
and per player**, so a map running two bosses at once keeps them apart. A line is sent early when something
should see it first — the boss's death, the round, the map, a disconnection — so the rules of `boss_dead` run
against a boss that has taken the fight's damage.

BossHP's cvars:

| Cvar | Default | |
|---|---|---|
| `sm_bosshp_pulsestats` | `1` | Send the fights at all (nothing is sent either way without `pulsestats_core`). |
| `sm_bosshp_pulsestats_interval` | `2.0` | Seconds the damage of a fight is added up per player before it is sent. |

**How "the boss killed me" is decided.** A ZE boss hurts the humans with a `trigger_hurt` brush, a laser or a
`point_hurt` of its own map, and BossHP owns none of those: there is no inflictor to recognise, so the damage a boss
deals is not followed at all. What is read is the death: a human who dies while a fight is on (a boss BossHP is
tracking whose `boss_start` went out) to an attacker that is **not a player** is the boss's kill. A death a player
caused never is - a zombie's, or the human's own: a suicide or an admin's slay is attacker == victim.

**Who wins a fight.** A round the zombies win is a `boss_win` for **every** boss still standing whose fight began,
read off BossHP's own list of bosses rather than a "current fight" that the next boss to initialize would reset.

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
| **Difficulty** | `map_difficulty`: **`record`** (how often the humans lose the map: x1 at half its rounds) or `off`; between `map_difficulty_min` (**0.5**) and `map_difficulty_max` (**2**). A *Difficulty* typed on the map's page wins. |
| **Popularity** | `map_popularity`: **`recent`** (hours played lately, a full server counting more, halved every `map_popularity_days` **30**), `all_time` (times played) or `off`. The most played map pays `map_popularity_floor` percent (**40**), rising to 100% at rank `map_popularity_ranks` (**90**). Off until `map_popularity_min_maps` (**10**) maps are ranked. |
| **A quiet server** | `map_full_server` (**40**): with half of these players a win pays half. `0`: it does not matter. |

"10% for the most played map, 11% for the second, up to 100%" is `map_popularity` `all_time`, `map_popularity_floor`
`10`, `map_popularity_ranks` `91` and `map_difficulty` `off`.

The multiplier is worked out when the map starts and kept until it ends. The first round starts of a map say it
in chat (`map_announce_seconds`, **240**; `0` never), and the map's page shows it with its rank and its win rate.
A round shorter than `MinRoundSeconds` pays nothing and counts for nothing. A map's rounds won and lost are counted
from the day this pack is loaded: until then every map is x1.

## Each boss, each map

**Each boss's players (#776).** The boss type keeps a [breakdown by event](../guides/periods-and-awards.md#by-event-a-players-stats-against-each-boss-events-true):
what every event a boss takes part in does to a player is added to that player's totals against that boss, so
two bosses fought at once stay apart. A boss's page ranks its players - **Most damage to**, **Fought the most**,
**Beat the most** (`bosses_beaten`: everybody who helped take it down), **Top hitter the most**, **Killed
by the most** and **Most points from** it - each a block of its Overview and a tab, and its **Players** tab ranks
them by any column. A player's profile has a **Bosses** section, a row per boss they took on. Fights from before
the pack was loaded again are not in them: the totals start with the next fight.

**A map's bosses (#777).** Every map's page has a **Bosses of** block and tab: the bosses whose `map` info is that
map, the most fought (`fights_started`) first.

**The podium is the one the players saw.** TopDefenders and TopInfectors each have their own idea of what a defender
is (damage or kills, by cvar) and announce it on everybody's screen; rewarding a different player from the one the
server just crowned is worse than rewarding nobody. So `rank` is their own rank, read a frame after `round_end`
(once they have ranked the round), and the podium is exactly as deep as theirs — TopDefenders' three places (four
from `sm_topdefenders_minimal_4` players on), and TopInfectors' `sm_topinfectors_players`. A round that ends in a
draw has no podium.

## The "connected from" line

`css_ze.json` and `css_zombie.json` greet every human who joins with one chat line, `<name> (<skill>) connected from
<country>`. A server that already announces connections with another plugin (ConnectAnnounce, for example) shows
two lines per join. The pack's line is switched off per server by the config key **`ConnectAnnounce`**:

- in the panel: the server's *Configuration* page, `ConnectAnnounce`, set to `false`;
- or through the API: `PUT /api/servers/<server>/config` with `{"values": {"ConnectAnnounce": false}}`.

Only that line goes: the `connections` stat still counts every join, and every other message of the pack stays.
It is an override of this server, so *Load a pack* leaves it alone (a pack writes the **game's** defaults, which
the overrides win over) and the other servers of the game keep their line. Setting it to `true`, or **Remove
override**, brings the line back.

## Events

An event (a special map rotation, an evening of admin games) should not move anybody's ranking: pause it with
`sm_pulsestats_pause 1` or `PulseStats_SetRankingPaused(true)` and see [Pausing the ranking for an
event](configuration.md#pausing-the-ranking-for-an-event). `pulsestats_zombie` drops the hits it was adding up and
forgets who infected whom when the pause starts, so the slays and respawns that begin an event are never counted. An
event that is loaded again on each of its maps fits `sm_pulsestats_pause_map_grace`: renew the pause on each map,
and the first map that is not an event resumes the ranking a few minutes in.
