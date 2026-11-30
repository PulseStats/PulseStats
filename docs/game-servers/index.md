# The plugins

The game servers talk to PulseStats through **SourceMod plugins**. `pulsestats_core` holds the connection; a
**game plugin** knows the game and sends its events.

| Plugin | What it does |
|---|---|
| `pulsestats_core` | The connection to the daemon (token, heartbeat, reconnection), the event queue and the callbacks of events, and player connect / disconnect / active-afk-spec for every game. A session is opened on the game's own `player_connect` and closed on its `player_disconnect`, so it covers the download and the load too; after a reconnection to the daemon (or a reload of the plugin) the players already on the server are announced as `resumed`, which opens their session without counting a new connection; a client who is still loading keeps the `active` their session started with until they are in game. It is also the one place that decides who is away (see [AFK](configuration.md#afk)). Game plugins use its API: [`include/pulsestats.inc`](https://github.com/Dolly132/PulseStats-Dev/blob/main/sourcemod/scripting/include/pulsestats.inc). |
| `pulsestats_css` | Counter-Strike: Source: player death/hurt and weapon shots (added up, below), bomb and hostage actions, round outcomes, MVP, headshots, kill streaks, domination/revenge, map events, team infos (`ct`, `t`, `spec`), the game's own scoreboard (`team_score` / `player_score`: each team's `GetTeamScore`, and each player's frags and deaths, at the start of a round and a second after one ends, stored as their `current_score` and the player's `current_deaths` infos), and chat logging ([Chat, hits and shots](chat-hits-and-shots.md)). It updates server-wide counters plus per-map kill, round, win, bomb, shot, and hit stats. Server `map_*` counters are cumulative across maps. |
| `pulsestats_zombie` | Zombie mods with zombiereloaded: the same events plus `player_infect` (with a `super` role for chain infections, `sm_pulsestats_zombie_super_infect_window`), human → zombie damage added up per attacker, victim, weapon and hitgroup ([Chat, hits and shots](chat-hits-and-shots.md)), and chat logging ([Chat, hits and shots](chat-hits-and-shots.md)). Team entities use `humans`/`zombies` labels, and it pushes the same `team_score` / `player_score` scoreboard as `pulsestats_css`. Use it **instead of** `pulsestats_css`, with `games/css_zombie.json`. It was `pulsestats_css_ze` until the Zombie Escape half moved out of it (#225): nothing in it is about escaping, so it is the plugin of Zombie Riot and Zombie Plague too. |
| `BossHP`, `TopDefenders`, `TopInfectors` | **Zombie Escape only**, with `games/css_ze.json`. Not plugins of ours: copies of [srcdslab's](https://github.com/srcdslab) three, with the PulseStats pushes added, which **replace** the originals ([`scripting/FORKS.md`](https://github.com/Dolly132/PulseStats-Dev/blob/main/sourcemod/scripting/FORKS.md)). BossHP pushes the fight — `boss_start`, `boss_damage` (added up per boss and per player), `boss_kill` (a human dying to no player during a fight), `boss_dead` with one `boss_fight_end` per hitter in its own ranking, `boss_win` when it wipes the humans — and the other two push `round_top_defender` / `round_top_infector` for the podium each of them crowns. Each is upstream's plugin and nothing else without `pulsestats_core` loaded. See [Zombie Escape](zombie-escape.md). |
| `pulsestats_commands` | Menu-based player commands for every game: `!stats`, `!rank`, `!top`, `!getstats`, `!getserver`, `!awards`, `!session`, `!periods` and `!ps_settings` ([Chat, hits and shots](chat-hits-and-shots.md)). The first ones read all-time totals; `!rank` answers "where am I" for the player who is not in the top ten, `!awards` is the only way in game to learn what somebody has won, `!session` is what one player has done since they connected (#209) and `!periods` is the period being played, whose counters are in the daemon's memory and nowhere else. `!stats` on a player also offers their awards, their visit and the running period, so none of them has to be known about to be found. Each one also answers to a `ps` name no other plugin takes (`!psstats`, `!psrank`, `!pstop`, `!psawards`, `!pssession`, `!psperiods`), for a server where GunGame, HLstatsX or RankMe already owns `!top` and `!rank`. Optional. |

## Which plugins do I need?

| Server | Plugins | Game pack |
|---|---|---|
| Counter-Strike: Source (classic) | `pulsestats_core` + `pulsestats_css` | `css_default.json` |
| Zombie mod (ZombieReloaded) | `pulsestats_core` + `pulsestats_zombie` | `css_zombie.json` |
| Zombie Escape | `pulsestats_core` + `pulsestats_zombie` + the forked `BossHP`, `TopDefenders`, `TopInfectors` | `css_ze.json` |
| any of them | `pulsestats_commands` for the player commands (optional) | |

Another game? A game plugin is a small SourcePawn file: see [Writing a game plugin](../contributing/writing-a-game-plugin.md).

## Pages in this section

- [Install the plugins](install.md): requirements, files, the config, checking it works.
- [Plugin configuration](configuration.md): every cvar, AFK detection, stat messages in chat.
- [Player commands](commands.md): `!stats`, `!rank`, `!top`...
- [Zombie Escape](zombie-escape.md): boss fights and podiums.
- [Chat, hits and shots](chat-hits-and-shots.md): how the busy events are batched.
