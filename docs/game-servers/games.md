# Supported games

!!! abstract "In short"
    - Every game runs `pulsestats_core` and **one** game plugin, with that game's pack loaded on its server.
    - A Source game or mod without a plugin of its own still works: `pulsestats_source` sends the events every Source
      game has, with `games/source_default.json`.
    - The Source games' plugins share one module, so they all send the same core events: kills, hits, shots, kill
      streaks, headshots, dominations and revenges, rounds, teams, the game's own scoreboard, the map and the chat.

| Game | Game plugin | Game pack |
|---|---|---|
| Counter-Strike: Source | `pulsestats_css` | `css_default.json` |
| Counter-Strike: Source, zombie mods (ZombieReloaded) | `pulsestats_zombie` | `css_zombie.json` |
| Counter-Strike: Source, Zombie Escape | `pulsestats_zombie` + srcdslab's `BossHP` | `css_ze.json` |
| Team Fortress 2 | `pulsestats_tf2` | `tf2.json` |
| Any other Source game or mod | `pulsestats_source` | `source_default.json` |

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
| `built_sentrygun` / `built_minisentry` / `built_dispenser` / `built_teleporter` | 3 / 3 / 3 / 2 | |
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

## Any other Source game

`pulsestats_source` reads the events the Source engine and almost every game on it share:

- `player_death`, `player_hurt` and `player_team`, and `weapon_fire` where the game has it;
- the rounds, from whichever of `round_start` / `round_end`, `teamplay_round_start` / `teamplay_round_win` /
  `teamplay_round_stalemate` or `dod_round_start` / `dod_round_win` the game fires (a round told twice is counted
  once);
- where a player was hit, from the game's `hitgroup` or, when it has none, from the bullet itself, and a headshot
  from the game's `headshot` or from a kill whose last bullet hit the head.

Teams are named after the game's own names, in lower case: `red` and `blue`, `survivor` and `infected`, `allies`
and `axis`. Spectators are `spec` and no team at all is `none`. A won round is also one `round_win` event naming
the team, which gives each of its players the points (`team.rewarded_players`).

`games/source_default.json` has every stat these events can fill. It knows nothing about a game's weapons: they are
created the first time somebody is killed with one, and named after the game's own weapon names. A game's own pack
extends it with the game's teams, weapons, actions and awards.

## Games without SourceMod

The GoldSrc games (Counter-Strike 1.6, Team Fortress Classic, Day of Defeat 1.3, Natural Selection, Half-Life 1
Deathmatch) cannot run SourceMod, so they cannot run the plugins.
