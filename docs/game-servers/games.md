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
| Any other Source game or mod | `pulsestats_source` | `source_default.json` |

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
