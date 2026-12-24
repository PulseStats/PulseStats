# Install for your game

!!! abstract "Three steps"
    1. Find your game in the table below and download its zip: `pulsestats-plugins-<game>.zip` has
       `pulsestats_core`, the game's own plugin and `pulsestats_commands` (`!stats`, `!rank`, `!top`), already in
       `addons/sourcemod/plugins/`, and a README naming the pack.
    2. Unzip it into the game server's folder (next to `addons/`), and add the socket extension
       ([Install the plugins](install.md#requirements)). Delete `pulsestats_commands.smx` if you do not want the commands.
    3. On the website, pick the pack on the same line as **Game pack** when you add the server, or later: open
       the server's page, click **Load a pack** and pick it there. The dialog that shows the server's token also
       links its game's zip.

| Your game | Download (everything for the game server) | Its game plugin | Pack to load |
|---|---|---|---|
| Counter-Strike: Source | [`pulsestats-plugins-css.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-css.zip) | `pulsestats_css.smx` | `css_default.json` |
| Counter-Strike: Source, zombie mods (ZombieReloaded) | [`pulsestats-plugins-css_zombie.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-css_zombie.zip) | `pulsestats_zombie.smx` | `css_zombie.json` |
| Counter-Strike: Source, Zombie Escape | [`pulsestats-plugins-css_ze.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-css_ze.zip) | `pulsestats_zombie.smx` + srcdslab's BossHP 2.1.0+ | `css_ze.json` |
| Counter-Strike: Source, Zombie Escape, [points by difficulty](zombie-escape-scoring.md) | [`pulsestats-plugins-css_ze_scoring.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-css_ze_scoring.zip) | `pulsestats_zombie.smx`, `pulsestats_mce.smx` (optional) + srcdslab's BossHP 2.1.0+ | `css_ze_scoring.json` |
| Counter-Strike: Global Offensive | [`pulsestats-plugins-csgo.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-csgo.zip) | `pulsestats_csgo.smx` | `csgo.json` |
| Team Fortress 2 | [`pulsestats-plugins-tf2.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-tf2.zip) | `pulsestats_tf2.smx` | `tf2.json` |
| Left 4 Dead | [`pulsestats-plugins-l4d.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-l4d.zip) | `pulsestats_l4d.smx` | `l4d.json` |
| Left 4 Dead 2 | [`pulsestats-plugins-l4d2.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-l4d2.zip) | `pulsestats_l4d.smx` | `l4d2.json` |
| Day of Defeat: Source | [`pulsestats-plugins-dods.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-dods.zip) | `pulsestats_dods.smx` | `dods.json` |
| Insurgency: Modern Infantry Combat | [`pulsestats-plugins-insmod.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-insmod.zip) | `pulsestats_insmod.smx` | `insmod.json` |
| Nuclear Dawn | [`pulsestats-plugins-nd.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-nd.zip) | `pulsestats_nd.smx` | `nd.json` |
| Pirates, Vikings and Knights II | [`pulsestats-plugins-pvkii.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-pvkii.zip) | `pulsestats_pvkii.smx` | `pvkii.json` |
| GoldenEye: Source | [`pulsestats-plugins-ges.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-ges.zip) | `pulsestats_ges.smx` | `ges.json` |
| Dino D-Day | [`pulsestats-plugins-dinodday.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-dinodday.zip) | `pulsestats_dinodday.smx` | `dinodday.json` |
| Half-Life 2: Deathmatch | [`pulsestats-plugins-hl2mp.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-hl2mp.zip) | `pulsestats_source.smx` | `hl2mp.json` |
| Half-Life 2 Capture the Flag | [`pulsestats-plugins-hl2ctf.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-hl2ctf.zip) | `pulsestats_source.smx` | `hl2ctf.json` |
| Zombie Panic! Source | [`pulsestats-plugins-zps.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-zps.zip) | `pulsestats_source.smx` | `zps.json` |
| Age of Chivalry | [`pulsestats-plugins-aoc.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-aoc.zip) | `pulsestats_source.smx` | `aoc.json` |
| NeoTokyo | [`pulsestats-plugins-nts.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-nts.zip) | `pulsestats_source.smx` | `nts.json` |
| CSPromod | [`pulsestats-plugins-csp.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-csp.zip) | `pulsestats_source.smx` | `csp.json` |
| Fistful of Frags | [`pulsestats-plugins-fof.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-fof.zip) | `pulsestats_source.smx` | `fof.json` |
| Fortress Forever | [`pulsestats-plugins-ff.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-ff.zip) | `pulsestats_source.smx` | `ff.json` |
| The Hidden: Source | [`pulsestats-plugins-hidden.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-hidden.zip) | `pulsestats_source.smx` | `hidden.json` |
| Battle Grounds 2 | [`pulsestats-plugins-bg2.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-bg2.zip) | `pulsestats_source.smx` | `bg2.json` |
| Stargate: The Last Stand | [`pulsestats-plugins-sgtls.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-sgtls.zip) | `pulsestats_source.smx` | `sgtls.json` |
| Dystopia | [`pulsestats-plugins-dystopia.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-dystopia.zip) | `pulsestats_source.smx` | `dystopia.json` |
| Any other Source game or mod | [`pulsestats-plugins-source.zip`](https://github.com/PulseStats/PulseStats/releases/latest/download/pulsestats-plugins-source.zip) | `pulsestats_source.smx` | `source_default.json` |

- **Only one game plugin.** Two of them would send every kill twice: a game's zip has only its own.
- **The downloads** are attached to every release from 1.3.0 on: the links above are the latest
  release's. `pulsestats-plugins-<version>.zip` still has every plugin at once, for a machine that hosts several games.
- **Not sure which pack?** The pack is named after the game: `tf2.json` for Team Fortress 2, `l4d2.json` for
  Left 4 Dead 2. A Source game that is not in the table still works with `pulsestats_source` and
  `source_default.json`: kills, hits, rounds, teams, the map and the chat, without its own weapons' names.
- **Changed your mind?** Loading another pack later adds what it has; nothing already counted is lost.
- GoldSrc games (CS 1.6, TFC, DoD 1.3...) cannot run SourceMod, so they are not supported.

What each plugin counts, game by game: [Supported games](games.md). Every setting: [Plugin configuration](configuration.md).
