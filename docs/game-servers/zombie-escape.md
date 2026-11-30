# Zombie Escape

!!! abstract "In short"
    - Zombie Escape stats need three extra plugins: our builds of **BossHP**, **TopDefenders** and **TopInfectors**. They send boss fights and the round's podiums.
    - Install them over the original ones; see [Install the plugins](install.md).


`pulsestats_zombie` is the zombie half of a ZE server. The escape half comes from the three plugins that
already own it — **BossHP, TopDefenders and TopInfectors, copied here with the pushes added**
([`scripting/FORKS.md`](../contributing/plugin-forks.md)): install our `.smx` over theirs, load `games/css_ze.json`, and
every stat below follows. Why forked rather than driven from outside: a boss fight's hits, with the right
number for the kind of boss it is, live in BossHP's own hits table, and the podium a round is rewarded for
has to be the podium TopDefenders and TopInfectors just announced on everybody's screen.

| What happens | The event | What the pack does with it |
|---|---|---|
| A fight begins | `boss_start` (`max_health`, and how many humans and zombies were alive), sent on the boss's **first read health** rather than when its entities are found: that is a frame or more earlier, before BossHP knows what the boss has, and a boss whose health never appears is a config error rather than a fight | the boss's `fights_started` |
| A human hits the boss | `boss_damage`, added up per boss and per player and sent every `sm_bosshp_pulsestats_interval` seconds with `hits` | the player's `boss_damage` / `boss_hits`, the boss's `damage_taken` / `hits_taken`, the humans' `boss_damage_dealt` |
| A human dies to no player during a fight | `boss_kill` | the player's `boss_deaths`, the boss's `kills` and `css_zescape.boss_human_kill_points` |
| The boss is defeated | `boss_dead` (`team`: the humans), then one `boss_fight_end` per top hitter with its `rank` | the humans team's `rewarded_players` loop gives **every human on the server** `css_zescape.boss_kill_skill_points` and tells them; the top hitters also get `boss_fight_skill_points` (`+ boss_top_hitter_skill_points` for rank 1) |
| The boss wipes the humans | `boss_win` (`team`: the zombies) | the boss's `wins`, `humans_wiped` and `css_zescape.boss_wipe_points`, announced to everybody |
| The round ends | `round_top_defender` / `round_top_infector`, one per player of the podium each plugin crowns | `top_defender_rounds` / `top_infector_rounds` and the skill of a podium place |

The boss damage is batched for the same reason the hits are ([Chat, hits and shots](chat-hits-and-shots.md)): a human emptying a P90 into a boss is sixty
health changes a second, and BossHP sees every one of them. The push hangs off `Hits_Add()`, the one place every
hit on a boss goes through — so it counts what BossHP counts, whatever reported it — and is added up **per boss
and per player**, so a map running two bosses at once keeps them apart. A line is sent early when something
should see it first — the boss's death, the round, the map, a disconnection — so the rules of `boss_dead` run
against a boss that has taken the fight's damage.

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

**The podium is the one the players saw.** TopDefenders and TopInfectors each have their own idea of what a defender
is (damage or kills, by cvar) and announce it on everybody's screen; rewarding a different player from the one the
server just crowned is worse than rewarding nobody. So the push sits in the very loop that crowns them: `rank` is
their order, and the podium is exactly as deep as it always was — TopDefenders' three places (four from
`sm_topdefenders_minimal_4` players on), and TopInfectors' `sm_topinfectors_players`.
