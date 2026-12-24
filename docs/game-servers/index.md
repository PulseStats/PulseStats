# The plugins

The game servers talk to PulseStats through **SourceMod plugins**. `pulsestats_core` holds the connection; a
**game plugin** knows the game and sends its events.

| Plugin | What it does |
|---|---|
| `pulsestats_core` | The connection to the daemon (token, heartbeat, reconnection), the event queue and the callbacks of events, and player connect / disconnect / active-afk-spec for every game. A session is opened on the game's own `player_connect` and closed on its `player_disconnect`, so it covers the download and the load too; after a reconnection to the daemon (or a reload of the plugin) the players already on the server are announced as `resumed`, which opens their session without counting a new connection; a client who is still loading keeps the `active` their session started with until they are in game. It is also the one place that decides who is away (see [AFK](configuration.md#afk)). Game plugins use its API: [`include/pulsestats.inc`](../contributing/plugin-api.md#pulsestatsinc). |
| `pulsestats_css` | Counter-Strike: Source: player death/hurt and weapon shots (added up, below), bomb and hostage actions, round outcomes, MVP, headshots, kill streaks, domination/revenge, map events, team infos (`ct`, `t`, `spec`), the game's own scoreboard (`team_score` / `player_score`: each team's `GetTeamScore`, and each player's frags and deaths, at the start of a round and a second after one ends, stored as their `current_score` and the player's `current_deaths` infos), and chat logging ([Chat, hits and shots](chat-hits-and-shots.md)). It updates server-wide counters plus per-map kill, round, win, bomb, shot, and hit stats. Server `map_*` counters are cumulative across maps. |
| `pulsestats_zombie` | Zombie mods with zombiereloaded: the same events plus `player_infect` (with a `super` role for chain infections, `sm_pulsestats_zombie_super_infect_window`, and `killed` when a zombie killed the human instead of infecting them - zombiereloaded's immunity mode `kill`, the Nemesis zombies, #791: the packs count it as `humans_killed`, an infection's points and the human's death), human → zombie damage added up per attacker, victim, weapon and hitgroup ([Chat, hits and shots](chat-hits-and-shots.md)), a human's kill of a zombie as `player_death` (victim, attacker, weapon and the game's own `headshot`, so a pack rule can read `event.headshot`), and chat logging ([Chat, hits and shots](chat-hits-and-shots.md)). Team entities use `humans`/`zombies` labels, and it pushes the same `team_score` / `player_score` scoreboard as `pulsestats_css`. Use it **instead of** `pulsestats_css`, with `games/css_zombie.json`. It was `pulsestats_css_ze` until the Zombie Escape half moved out of it: nothing in it is about escaping, so it is the plugin of Zombie Riot and Zombie Plague too. |
| `pulsestats_mce` | Optional, with `games/css_ze_scoring.json`: what srcdslab's Mapchooser Extended knows about each map, on its page. See [Mapchooser Extended](zombie-escape-scoring.md#mapchooser-extended). |
| `BossHP` (srcdslab's, 2.1.0 or newer) | **Zombie Escape only**, with `games/css_ze.json`. Not a plugin of ours: srcdslab's own BossHP sends the boss fights to `pulsestats_core` itself — `boss_start`, `boss_damage` (added up per boss and per player), `boss_kill` (a human dying to no player during a fight), `boss_dead` with one `boss_fight_end` per hitter in its own ranking, `boss_win` when it wipes the humans. srcdslab's TopDefenders and TopInfectors, when the server runs them, give the round's podiums, which `pulsestats_zombie` reads and sends as `round_top_defender` / `round_top_infector`. See [Zombie Escape](zombie-escape.md). |
| `pulsestats_source` | Any Source game or mod without a plugin of its own, and the base of every other game's plugin (they include its module, `pulsestats_source/stream.sp`): player death/hurt and weapon shots (added up), kill streaks, headshots, dominations and revenges, rounds from whichever round events the game has (with a `round_win` team reward), teams named after the game's own (`red`, `survivor`, `allies`...), the game's own scoreboard, map events and chat logging. With `games/source_default.json`. See [Supported games](games.md). |
| `pulsestats_tf2` | Team Fortress 2, on the shared stream: classes, the game's weapon log names, its headshots, no Dead Ringer deaths, and its actions (flags, control points, buildings, sappers, assists, ubercharges, backstabs, MVPs...). With `games/tf2.json`. See [Supported games](games.md#team-fortress-2). |
| `pulsestats_l4d` | Left 4 Dead and Left 4 Dead 2, on the shared stream: special infected killed (bots included, credited to the killer), the horde added up, healing, reviving, rescuing, Witches, pounces, grabs, bile, Jockeys and Chargers, friendly fire, classes, melee weapons by name. With `games/l4d.json` or `games/l4d2.json`. See [Supported games](games.md#left-4-dead-and-left-4-dead-2). |
| `pulsestats_dods` | Day of Defeat: Source, on the shared stream: areas captured and blocked, bombs planted and defused, planters and defusers killed, shots from `dod_stats_weapon_attack`. With `games/dods.json`. See [Supported games](games.md#day-of-defeat-source). |
| `pulsestats_csgo` | Counter-Strike: Global Offensive, on the shared stream: the bomb, the hostages, the round's MVP and the team rewards, under the CS:S pack's names. With `games/csgo.json`. See [Supported games](games.md#counter-strike-global-offensive). |
| `pulsestats_insmod` | Insurgency: Modern Infantry Combat (the 2007 mod), on the shared stream: its teams (it plays 1 and 2, watches from 3), the objectives captured, the weapons without their `weapon_`. With `games/insmod.json`. See [Supported games](games.md#insurgency-modern-infantry-combat). |
| `pulsestats_nd` | Nuclear Dawn, on the shared stream: commanders promoted and killed, the thirteen kinds of structure destroyed, resources captured, the enemy bunker hit, rounds won and lost. With `games/nd.json`. See [Supported games](games.md#nuclear-dawn). |
| `pulsestats_pvkii` | Pirates, Vikings and Knights II, on the shared stream: classes, kill assists, objectives, chests captured, chest and grail carriers killed, the game's own dominations and revenges, the round's MVPs (the end of the round too), ranged attacks as shots. With `games/pvkii.json`. See [Supported games](games.md#pirates-vikings-and-knights-ii). |
| `pulsestats_ges` | GoldenEye: Source, on the shared stream: the characters, a free-for-all round won, the thirteen awards of the round's end, the weapons by the game's own names, its player_shoot as shots. With `games/ges.json`. See [Supported games](games.md#goldeneye-source). |
| `pulsestats_dinodday` | Dino D-Day, on the shared stream: the Allies and the Axis, the classes (the dinosaurs included), kill assists, points captured, goats murdered, the round score as the end of a round. With `games/dinodday.json`. See [Supported games](games.md#dino-d-day). |
| `pulsestats_commands` | Menu-based player commands for every game: `!stats`, `!rank`, `!badge`, `!top`, `!getstats`, `!getserver`, `!awards`, `!session`, `!periods` and `!ps_settings` ([Chat, hits and shots](chat-hits-and-shots.md)). The first ones read all-time totals; `!rank` answers "where am I" for the player who is not in the top ten, `!awards` is the only way in game to learn what somebody has won, `!session` is what one player has done since they connected and `!periods` is the period being played, whose counters are in the daemon's memory and nowhere else. `!stats` on a player also offers their awards, their visit and the running period, so none of them has to be known about to be found. Each one also answers to a `ps` name no other plugin takes (`!psstats`, `!psrank`, `!pstop`, `!psawards`, `!pssession` or `!ps_session`, `!psperiods`), for a server where GunGame, HLstatsX or RankMe already owns `!top` and `!rank`. Optional. |

## Which plugins do I need?

| Server | Plugins | Game pack |
|---|---|---|
| Counter-Strike: Source (classic) | `pulsestats_core` + `pulsestats_css` | `css_default.json` |
| Zombie mod (ZombieReloaded) | `pulsestats_core` + `pulsestats_zombie` | `css_zombie.json` |
| Zombie Escape | `pulsestats_core` + `pulsestats_zombie` + srcdslab's `BossHP` (2.1.0+), optionally `TopDefenders` / `TopInfectors` | `css_ze.json` |
| Team Fortress 2 | `pulsestats_core` + `pulsestats_tf2` | `tf2.json` |
| Left 4 Dead / Left 4 Dead 2 | `pulsestats_core` + `pulsestats_l4d` | `l4d.json` / `l4d2.json` |
| Day of Defeat: Source | `pulsestats_core` + `pulsestats_dods` | `dods.json` |
| Counter-Strike: Global Offensive | `pulsestats_core` + `pulsestats_csgo` | `csgo.json` |
| Half-Life 2: Deathmatch | `pulsestats_core` + `pulsestats_source` | `hl2mp.json` |
| Half-Life 2 Capture the Flag | `pulsestats_core` + `pulsestats_source` | `hl2ctf.json` |
| Insurgency: Modern Infantry Combat | `pulsestats_core` + `pulsestats_insmod` | `insmod.json` |
| Zombie Panic! Source | `pulsestats_core` + `pulsestats_source` | `zps.json` |
| Age of Chivalry | `pulsestats_core` + `pulsestats_source` | `aoc.json` |
| NeoTokyo | `pulsestats_core` + `pulsestats_source` | `nts.json` |
| CSPromod | `pulsestats_core` + `pulsestats_source` | `csp.json` |
| Fistful of Frags | `pulsestats_core` + `pulsestats_source` | `fof.json` |
| Fortress Forever | `pulsestats_core` + `pulsestats_source` | `ff.json` |
| The Hidden: Source | `pulsestats_core` + `pulsestats_source` | `hidden.json` |
| Battle Grounds 2 | `pulsestats_core` + `pulsestats_source` | `bg2.json` |
| Stargate: The Last Stand | `pulsestats_core` + `pulsestats_source` | `sgtls.json` |
| Dystopia | `pulsestats_core` + `pulsestats_source` | `dystopia.json` |
| Nuclear Dawn | `pulsestats_core` + `pulsestats_nd` | `nd.json` |
| Pirates, Vikings and Knights II | `pulsestats_core` + `pulsestats_pvkii` | `pvkii.json` |
| GoldenEye: Source | `pulsestats_core` + `pulsestats_ges` | `ges.json` |
| Dino D-Day | `pulsestats_core` + `pulsestats_dinodday` | `dinodday.json` |
| Any other Source game or mod | `pulsestats_core` + `pulsestats_source` | `source_default.json` |
| any of them | `pulsestats_commands` for the player commands (optional) | |

Every game, and which plugin and pack it takes: [Supported games](games.md). Another game? A game plugin is a small
SourcePawn file: see [Writing a game plugin](../contributing/writing-a-game-plugin.md).

## Pages in this section

- [Supported games](games.md): every game, its plugin and its pack.
- [Install the plugins](install.md): requirements, files, the config, checking it works.
- [Plugin configuration](configuration.md): every cvar, AFK detection, stat messages in chat.
- [Player commands](commands.md): `!stats`, `!rank`, `!top`...
- [Zombie Escape](zombie-escape.md): boss fights and podiums.
- [Chat, hits and shots](chat-hits-and-shots.md): how the busy events are batched.
