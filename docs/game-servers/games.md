# Supported games

!!! abstract "In short"
    - Every game runs `pulsestats_core` and **one** game plugin, with that game's pack loaded on its server.
    - A Source game or mod without a plugin of its own still works: `pulsestats_source` sends the events every Source
      game has, with `games/source_default.json`.
    - The Source games' plugins share one module, so they all send the same core events: kills, hits, shots, kill
      streaks, headshots, dominations and revenges, rounds, teams, the game's own scoreboard, the map and the chat.

| Game | Game plugin | Game pack |
|---|---|---|
| Counter-Strike: Source | `pulsestats_css` | [`css_default.json`](../packs/css_default.md) |
| Counter-Strike: Source, zombie mods (ZombieReloaded) | `pulsestats_zombie` | [`css_zombie.json`](../packs/css_zombie.md) |
| Counter-Strike: Source, Zombie Escape | `pulsestats_zombie` + srcdslab's `BossHP` | [`css_ze.json`](../packs/css_ze.md) |
| Team Fortress 2 | `pulsestats_tf2` | [`tf2.json`](../packs/tf2.md) |
| Left 4 Dead | `pulsestats_l4d` | [`l4d.json`](../packs/l4d.md) |
| Left 4 Dead 2 | `pulsestats_l4d` | [`l4d2.json`](../packs/l4d2.md) |
| Day of Defeat: Source | `pulsestats_dods` | [`dods.json`](../packs/dods.md) |
| Counter-Strike: Global Offensive | `pulsestats_csgo` | [`csgo.json`](../packs/csgo.md) |
| Half-Life 2: Deathmatch | `pulsestats_source` | [`hl2mp.json`](../packs/hl2mp.md) |
| Half-Life 2 Capture the Flag | `pulsestats_source` | [`hl2ctf.json`](../packs/hl2ctf.md) |
| Insurgency: Modern Infantry Combat | `pulsestats_insmod` | [`insmod.json`](../packs/insmod.md) |
| Zombie Panic! Source | `pulsestats_source` | [`zps.json`](../packs/zps.md) |
| Age of Chivalry | `pulsestats_source` | [`aoc.json`](../packs/aoc.md) |
| NeoTokyo | `pulsestats_source` | [`nts.json`](../packs/nts.md) |
| CSPromod | `pulsestats_source` | [`csp.json`](../packs/csp.md) |
| Fistful of Frags | `pulsestats_source` | [`fof.json`](../packs/fof.md) |
| Fortress Forever | `pulsestats_source` | [`ff.json`](../packs/ff.md) |
| The Hidden: Source | `pulsestats_source` | [`hidden.json`](../packs/hidden.md) |
| Battle Grounds 2 | `pulsestats_source` | [`bg2.json`](../packs/bg2.md) |
| Stargate: The Last Stand | `pulsestats_source` | [`sgtls.json`](../packs/sgtls.md) |
| Dystopia | `pulsestats_source` | [`dystopia.json`](../packs/dystopia.md) |
| Nuclear Dawn | `pulsestats_nd` | [`nd.json`](../packs/nd.md) |
| Pirates, Vikings and Knights II | `pulsestats_pvkii` | [`pvkii.json`](../packs/pvkii.md) |
| GoldenEye: Source | `pulsestats_ges` | [`ges.json`](../packs/ges.md) |
| Dino D-Day | `pulsestats_dinodday` | [`dinodday.json`](../packs/dinodday.md) |
| Any other Source game or mod | `pulsestats_source` | [`source_default.json`](../packs/source_default.md) |

## Team Fortress 2

`pulsestats_tf2` adds what Team Fortress 2 has of its own to the shared events:

- **Classes**: a `player_class` event when a player spawns or changes class keeps their `current_class` info, and
  each class has its kills, deaths and lives (`kills_as_<class>`, `deaths_as_<class>`, `spawns_as_<class>`).
- **Kills**: the weapon is the game's log name (`sniperrifle`, `tf_projectile_rocket`, `obj_sentrygun3`...), so every
  unlock is a weapon of its own. A headshot is the game's own (`customkill`). A spy's **Dead Ringer** death is no
  death at all. The shots are the attacks (TF2 has no `weapon_fire`).
- **Actions**, each with its own stat, its award of the day and its points:

| Event | Points | |
|---|---|---|
| `flag_picked_up` / `flag_captured` / `flag_defended` / `flag_dropped` | 2 / 5 / 1 / −2 | dropping it by dying does not count |
| `point_captured` | 5 | each capper; `team_point_captured` gives the team 5 team points |
| `capture_blocked` | 1 | |
| `built_sentrygun` / `built_minisentry` / `built_dispenser` / `built_teleporter` | 3 / 3 / 3 / 2 | not one carried somewhere else and put down again |
| `destroyed_sentrygun` / `destroyed_minisentry` / `destroyed_dispenser` / `destroyed_teleporter` | 4 / 4 / 3 / 2 | not an engineer's own |
| `sapper_placed` / `sapper_removed` | 2 / 1 | |
| `kill_assist` / `kill_assist_medic` | 2 / 3 | |
| `backstab` / `headshot` / `first_blood` / `killed_charged_medic` | 2 / 2 / 1 / 1 | |
| `domination` / `revenge` | 5 / 3 | |
| `charge_deployed` | 1 | |
| `mvp_1` / `mvp_2` / `mvp_3` | 5 / 3 / 2 | the round's end panel |
| `sandvich_stolen` / `jarate` / `extinguished_teammate` / `teleporter_used` / `defended_medic` / `buff_deployed` / `escort_score` | 2 / 1 / 1 / 1 / 1 / 1 / 1 | |
| `crit_kill` / `stun` | 0 | counted, worth nothing |

Teams are `red` and `blue`, with their time played (`red_time`, `blue_time`) and their round wins per map and per
server. A won round (`teamplay_round_win`, a mini-round included) is the shared `round_win` team reward.

## Left 4 Dead and Left 4 Dead 2

One plugin, `pulsestats_l4d`, runs on both games. Load `l4d.json` on Left 4 Dead and `l4d2.json` on Left 4 Dead 2,
which is built on it. The teams are `survivor` (Left 4 Dead 2's passing survivors included) and `infected`.

- **The infected are mostly bots** in a campaign, and the daemon drops an event that names a bot unless the server
  includes bots (`IncludeBotsInvoled`). So a special infected killed is credited to the killer alone, as
  `killed_<class>`, and adds to their `special_kills`. A survivor helping a bot teammate is credited the same way.
  The `kills` / `deaths` of `player_death`, the headshots and the kill streaks are the fights between players
  (versus).
- **The horde**: every common infected killed is added up per survivor and sent with the hits as one
  `infected_kills` event (`common_kills`, `common_headshots`, per map and per server too).
- **Classes**: `player_class` when a player spawns (`survivor`, or the special infected), their `current_class`
  info and the lives per class.
- **Weapons**: the game's names, with HLstats' skill multipliers. In Left 4 Dead 2 a melee kill is the melee
  weapon's own name (`katana`, `fireaxe`, `frying_pan`...).

| Event | Points | |
|---|---|---|
| `killed_smoker` / `killed_boomer` / `killed_hunter` | 1 | |
| `killed_tank` / `killed_witch` | 3 | `crowned_witch` (one shot) is counted, worth nothing |
| `killed_spitter` / `killed_jockey` / `killed_charger` | 3 | Left 4 Dead 2 |
| `healed_teammate` / `revived_teammate` / `rescued_survivor` | 5 / 3 / 2 | never yourself |
| `defibrillated_teammate` / `bilebomb_tank` | 5 / 5 | Left 4 Dead 2; `used_adrenaline` is counted, worth nothing |
| `startled_witch` | −5 | |
| `friendly_fire` | −10 (Left 4 Dead 2: −3) | at most once a second per player |
| `hunter_pounce` / `smoker_grab` / `boomer_vomit` | 6 | infected players |
| `jockey_ride` / `charger_pummel` | 5 | infected players, Left 4 Dead 2 |
| `incapacitated_survivor` | 25 | an infected player brought a survivor down |

## Day of Defeat: Source

`pulsestats_dods` adds to the shared events (whose rounds are `dod_round_start` / `dod_round_win`, a won round
being worth 5 team points as in HLstats):

| Event | Points | |
|---|---|---|
| `point_captured` | 6 | every capper; `team_point_captured` gives their team 1 team point |
| `capture_blocked` | 6 | the blocker |
| `bomb_planted` / `bomb_defused` | 6 | and 1 team point (`team_bomb_planted` / `team_bomb_defused`) |
| `killed_planter` / `killed_defuser` | 2 | |

The teams are `allies` and `axis`. The game has no `weapon_fire`: its shots are `dod_stats_weapon_attack`. Its
kills say nothing about headshots, so a headshot is a kill whose last bullet hit the head.

## Counter-Strike: Global Offensive

`pulsestats_csgo` adds to the shared events (the game's own headshots, dominations and revenges included) what
CS:GO has of its own, under the names `css_default.json` gives them, so a CS:S and a CS:GO server read alike. The
teams are `t` and `ct`.

| Event | Points | |
|---|---|---|
| `planted_the_bomb` / `defused_the_bomb` | 10 | planting also gives the Ts 2 team points (`team_planted_the_bomb`) |
| `spawned_with_the_bomb` / `got_the_bomb` / `dropped_the_bomb` | 2 / 2 / −2 | dropping it by dying does not count |
| `rescued_a_hostage` / `killed_a_hostage` | 5 / −15 | |
| `begin_bomb_defuse_with_kit` / `_without_kit`, `touched_a_hostage`, `round_mvp` | 0 | counted, worth nothing |
| `target_bombed` / `bomb_defused` / `all_hostages_rescued` | 5 / 5 / 10 | team rewards: every player of the team, and as many team points |

CS2 is not supported yet.

## Half-Life 2: Deathmatch and Capture the Flag

Half-Life 2: Deathmatch has no events beyond the ones every Source game shares, so it runs on `pulsestats_source`.
`hl2mp.json` adds the Combine and the Rebels (`combine`, `rebels`; in free-for-all nobody has a team) and the
weapons by the game's own names (`smg1`, `crossbow_bolt`, `combine_ball`, `physics`...). Headshots are kills
whose last bullet hit the head, and the damage of a hit is worked out from the health the game says is left.

`hl2ctf.json` is Half-Life 2 Capture the Flag: `hl2mp.json` plus the mod's turrets and guns. The mod's flag events
are not sent, so the captures are not counted.

## Insurgency: Modern Infantry Combat

The 2007 Source mod, not the 2014 game. `pulsestats_insmod` adds to the shared events:

- **Teams**: the mod plays team 1 (the U.S. Marines) and team 2 (the Iraqi Insurgents) and watches from 3, where
  every other Source game watches from 1. They are `marines`, `insurgents` and `spec`, and `pulsestats_core`
  finds the spectators by the name the game gives them.
- **Objectives**: an objective (A to E) a team takes is one `objective_captured` event naming the team, read from
  the mod's own `ObjMsg` message: 5 team points. A won round is worth 10 team points, as in HLstats.
- **Weapons**: the mod's names without their `weapon_` (`ak47`, `m16a4`, `svd`...), each with a headshot stat. The
  mod's kills do not name their weapon: it is the one of the killer's last hit.

## Zombie Panic! Source

Runs on `pulsestats_source` with `zps.json`: the events every Source game shares, the game's teams (`survivor` (Survivors), `undead` (Undead))
and its 34 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Age of Chivalry

Runs on `pulsestats_source` with `aoc.json`: the events every Source game shares, the game's teams (`the_mason_order` (The Mason Order), `agathia_knights` (Agathia Knights))
and its 30 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## NeoTokyo

Runs on `pulsestats_source` with `nts.json`: the events every Source game shares, the game's teams (`jinrai` (Jinrai), `nsf` (NSF))
and its 22 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## CSPromod

Runs on `pulsestats_source` with `csp.json`: the events every Source game shares, the game's teams (`counter_terrorists` (Counter-Terrorists), `terrorists` (Terrorists))
and its 11 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Fistful of Frags

Runs on `pulsestats_source` with `fof.json`: the events every Source game shares, the game's teams (`desperados` (Desperados), `vigilantes` (Vigilantes))
and its 21 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Fortress Forever

Runs on `pulsestats_source` with `ff.json`: the events every Source game shares, the game's teams (`ff_team_blue` (Blue Team), `ff_team_red` (Red Team), `ff_team_yellow` (Yellow Team), `ff_team_green` (Green Team), `attackers` (Attackers), `defenders` (Defenders))
and its 30 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## The Hidden: Source

Runs on `pulsestats_source` with `hidden.json`: the events every Source game shares, the game's teams (`iris` (I.R.I.S.), `hidden` (Subject 617))
and its 9 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Battle Grounds 2

Runs on `pulsestats_source` with `bg2.json`: the events every Source game shares, the game's teams (`americans` (The Americans), `british` (The British))
and its 12 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Stargate: The Last Stand

Runs on `pulsestats_source` with `sgtls.json`: the events every Source game shares, the game's teams (`tau_ri` (Tau'ri), `goa_uld` (Goa'uld))
and its 20 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Dystopia

Runs on `pulsestats_source` with `dystopia.json`: the events every Source game shares, the game's teams (`punks` (Punks), `corps` (Corps))
and its 23 weapons with their skill multipliers. The game's own actions are written to its logs, not
sent as events a SourceMod plugin can read, so they are not counted.

## Nuclear Dawn

`pulsestats_nd` adds to the shared events (whose round end is the game's `round_win`):

| Event | Points | |
|---|---|---|
| `promoted_to_commander` | 10 | |
| `killed_commander` | 5 | |
| `destroyed_<structure>` | 10 | armoury, artillery, assembler, flamethrower / rocket / sonic / machine gun turret, wireless repeater, power station, radar, relay tower, supply station, transport gate; `team_structure_destroyed` gives the team 20 team points |
| `resource_captured` / `bunker_damaged` | 1 team point | the bunker every tenth hit |
| `round_win` / `round_lost` | 20 / −20 team points | |

The teams are `consortium` and `empire`. A kill by the commander's ability is `commander damage` or
`commander poison`, as the game's logs tell them apart.

## Pirates, Vikings and Knights II

`pulsestats_pvkii` adds to the shared events:

| Event | Points | |
|---|---|---|
| `kill_assist` | 2 | the assister and the player killed |
| `objective_completed` / `chest_captured` | 3 / 3 | |
| `chest_defended` / `grail_defended` | 2 / 2 | killing the player carrying a chest or the grail |
| `mvp_1` / `mvp_2` / `mvp_3` | 5 / 0 / 0 | the round's end panel |
| `domination` / `revenge` | as every Source game | the game's own `player_nemesis` and `player_revenge` |

- **Teams**: `pirates`, `vikings` and `knights`, with their time played and their round wins. The round's end
  panel (`update_mvp_panel`) is also the end of the round, and names its winner.
- **Classes**: `player_class` when a player spawns keeps their `current_class` info (`skirmisher`, `captain`,
  `berserker`, `huscarl`, `gestir`, `heavy_knight`, `archer`), and each class has its kills, deaths and lives.
- **Weapons**: the game's names, as HLstats has them. The game has no `weapon_fire`: its shots are its ranged
  attacks (`player_ranged_impact`).

## GoldenEye: Source

`pulsestats_ges` adds to the shared events:

| Event | Points | |
|---|---|---|
| `round_won` | 5 | the winner of a free-for-all round; a team round's winner is its team (`round_win`, 3 team points) |
| `award_most_deadly` / `award_most_professional` | 10 / 10 | the awards of the round's end |
| `award_most_honorable` / `award_wheres_the_armor` | 5 / 4 | |
| `award_ac10` / `award_most_frantic` | 2 / 2 | |
| `award_marksmanship` / `award_wheres_the_ammo` / `award_longest_innings` | 1 | |
| `award_lemming` / `award_shortest_innings` / `award_mostly_harmless` | −1 | |
| `award_most_dishonorable` | −10 | |

- **Teams**: `mi6` and `janus` in a team round; in a free-for-all round nobody has a team.
- **Characters**: `player_class` when a player picks a character or spawns keeps their `current_class` info
  (`bond`, `jaws`, `oddjob`...), and each character has its kills, deaths and lives.
- **Weapons**: the game's names without their `#GE_` (`pp7`, `goldengun`, `klobb`, `proximitymine`...). The
  game has no `weapon_fire`: its shots are its `player_shoot`.

## Dino D-Day

`pulsestats_dinodday` adds to the shared events (whose round end is the game's `update_roundscore`):

| Event | Points | |
|---|---|---|
| `headshot` | 3 | as in HLstats (1 in the other games) |
| `kill_assist` | 1 | the assister and the player killed |
| `point_captured` | 3 | every capper; `team_point_captured` gives their team 3 team points |
| `killed_goat` | −10 | a defenseless goat murdered; a Dilophosaurus eating one is nothing, and neither is a death |

- **Teams**: `allies` and `axis` (the game's `#DDD_Team_Blue` and `#DDD_Team_Red`).
- **Classes**: `player_class` when a player spawns keeps their `current_class` info, of their team: `hardgrave`,
  `spencer`, `blithe_crossley`, `vike`, `brun`, `frank`, `trigger` for the Allies, `streicher`, `hissmann`,
  `von_graff` and the dinosaurs (`velociraptor`, `trex`, `microraptor`...) for the Axis; each class has its
  kills, deaths and lives.
- **Weapons**: the game's names, with HLstats' skill multipliers. Where the game has no `weapon_fire`, its shots
  are its bullets.

## Any other Source game

`pulsestats_source` reads the events the Source engine and almost every game on it share:

- `player_death`, `player_hurt` and `player_team`, and `weapon_fire` where the game has it;
- the rounds, from whichever of `round_start` / `round_end`, `teamplay_round_start` / `teamplay_round_win` or
  `dod_round_start` / `dod_round_win` the game fires (a round told twice is counted once);
- where a player was hit, from the game's `hitgroup` or, when it has none, from the bullet itself, and a headshot
  from the game's `headshot` or from a kill whose last bullet hit the head.

Teams are named after the game's own names, in lower case, each run of other characters one underscore: `red` and
`blue`, `survivor` and `infected`, `allies` and `axis`, `#FF_TEAM_YELLOW` is `ff_team_yellow`. Spectators are `spec` and no team at all is `none`. A won round is also one `round_win` event naming
the team, which gives each of its players the points (`team.rewarded_players`).

`games/source_default.json` has every stat these events can fill. It knows nothing about a game's weapons: they are
created the first time somebody is killed with one, and named after the game's own weapon names. A game's own pack
extends it with the game's teams, weapons, actions and awards.

## Games without SourceMod

The GoldSrc games (Counter-Strike 1.6, Team Fortress Classic, Day of Defeat 1.3, Natural Selection, Half-Life 1
Deathmatch) cannot run SourceMod, so they cannot run the plugins.
