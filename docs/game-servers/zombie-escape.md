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

Load `games/css_ze.json` and every stat below follows. What each thing is worth: [how points are given](zombie-escape-scoring.md).

| What happens | The event | What the pack does with it |
|---|---|---|
| A fight begins | `boss_start` (`max_health`, and how many humans and zombies were alive), sent on the boss's **first read health** rather than when its entities are found: that is a frame or more earlier, before BossHP knows what the boss has, and a boss whose health never appears is a config error rather than a fight | the boss's `fights_started`, and its `map` info: the map it is fought on, a column of the bosses' ranking tables that links to the map |
| A human hits the boss | `boss_damage`, added up per boss and per player and sent every `sm_bosshp_pulsestats_interval` seconds with `hits` | the player's `boss_damage` / `boss_hits`, the boss's `damage_taken` / `hits_taken`, the humans' `boss_damage_dealt` |
| A human dies to no player during a fight | `boss_kill` | the player's `boss_deaths`, the boss's `kills` and `css_zescape.boss_human_kill_points` |
| The boss is defeated | `boss_dead` (`team`: the humans), then one `boss_fight_end` per hitter with its `rank` and its `share` | **every human** gets a point, **who hit it** more by how much, and they are told ([how points are given](zombie-escape-scoring.md#what-a-boss-pays)) |
| The boss wipes the humans | `boss_win` (`team`: the zombies) | the boss's `wins`, `humans_wiped` and `css_zescape.boss_wipe_points_per_human` for each human who began the fight, announced to everybody. Each of those humans [loses 1 point, or 2](zombie-escape-scoring.md#what-costs-points) when the humans usually beat this boss |
| The humans win | `round_end` (`winner`: humans) | the humans still alive are paid and told ([how points are given](zombie-escape-scoring.md#what-a-round-win-pays)), and each Mother Zombie of the round loses 1 point |
| The zombies win | `round_end` (`winner`: zombies) | every Mother Zombie of the round (`round_mz`, alive or not) gets a `mother_zombie_wins` and `css_zescape.mother_zombie_win_points` of skill (their part of it on a server that is not full), and is told. On an easy map [the humans lose 2](zombie-escape-scoring.md#what-costs-points) |
| A human is infected or killed by a zombie | `player_infect` from `pulsestats_zombie` (`killed`: killed, not infected) | the zombie's points, and [the human loses 1](zombie-escape-scoring.md#what-costs-points) |
| A Mother Zombie leaves before the round ends | `mother_zombie_left` from `pulsestats_zombie`, for "Disconnect by user" only | they lose 5 points, and everybody is told |
| The round ends | `round_top_defender` / `round_top_infector` from `pulsestats_zombie`, one per player of the podium each plugin crowns, with their `rank` and the players of each side (`humans_count`, `zombies_count`) | `top_defender_rounds` / `top_infector_rounds` and the skill of a podium place |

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
