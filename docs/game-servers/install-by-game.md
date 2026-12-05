# Install for your game

!!! abstract "Three steps"
    1. Find your game in the table below.
    2. Copy **`pulsestats_core.smx`** and **the one game plugin** on its line into `addons/sourcemod/plugins/`
       (plus the socket extension, see [Install the plugins](install.md#requirements)), and optionally
       `pulsestats_commands.smx` for `!stats`, `!rank`, `!top`.
    3. On the website, pick the pack on the same line as **Game pack** when you add the server, or later: open
       the server's page, click **Load a pack** and pick it there.

| Your game | Game plugin (copy this one only) | Pack to load |
|---|---|---|
| Counter-Strike: Source | `pulsestats_css.smx` | `css_default.json` |
| CS:S zombie mod (ZombieReloaded) | `pulsestats_zombie.smx` | `css_zombie.json` |
| CS:S Zombie Escape | `pulsestats_zombie.smx` + srcdslab's BossHP 2.1.0+ | `css_ze.json` |
| Counter-Strike: Global Offensive | `pulsestats_csgo.smx` | `csgo.json` |
| Team Fortress 2 | `pulsestats_tf2.smx` | `tf2.json` |
| Left 4 Dead | `pulsestats_l4d.smx` | `l4d.json` |
| Left 4 Dead 2 | `pulsestats_l4d.smx` | `l4d2.json` |
| Day of Defeat: Source | `pulsestats_dods.smx` | `dods.json` |
| Insurgency: Modern Infantry Combat | `pulsestats_insmod.smx` | `insmod.json` |
| Nuclear Dawn | `pulsestats_nd.smx` | `nd.json` |
| Pirates, Vikings and Knights II | `pulsestats_pvkii.smx` | `pvkii.json` |
| GoldenEye: Source | `pulsestats_ges.smx` | `ges.json` |
| Dino D-Day | `pulsestats_dinodday.smx` | `dinodday.json` |
| Half-Life 2: Deathmatch | `pulsestats_source.smx` | `hl2mp.json` |
| Half-Life 2 Capture the Flag | `pulsestats_source.smx` | `hl2ctf.json` |
| Zombie Panic! Source | `pulsestats_source.smx` | `zps.json` |
| Age of Chivalry | `pulsestats_source.smx` | `aoc.json` |
| NeoTokyo | `pulsestats_source.smx` | `nts.json` |
| CSPromod | `pulsestats_source.smx` | `csp.json` |
| Fistful of Frags | `pulsestats_source.smx` | `fof.json` |
| Fortress Forever | `pulsestats_source.smx` | `ff.json` |
| The Hidden: Source | `pulsestats_source.smx` | `hidden.json` |
| Battle Grounds 2 | `pulsestats_source.smx` | `bg2.json` |
| Stargate: The Last Stand | `pulsestats_source.smx` | `sgtls.json` |
| Dystopia | `pulsestats_source.smx` | `dystopia.json` |
| Any other Source game or mod | `pulsestats_source.smx` | `source_default.json` |

- **Only one game plugin.** Two of them would send every kill twice.
- **Not sure which pack?** The pack is named after the game: `tf2.json` for Team Fortress 2, `l4d2.json` for
  Left 4 Dead 2. A Source game that is not in the table still works with `pulsestats_source` and
  `source_default.json`: kills, hits, rounds, teams, the map and the chat, without its own weapons' names.
- **Changed your mind?** Loading another pack later adds what it has; nothing already counted is lost.
- GoldSrc games (CS 1.6, TFC, DoD 1.3...) cannot run SourceMod, so they are not supported.

What each plugin counts, game by game: [Supported games](games.md). Every setting: [Plugin configuration](configuration.md).
