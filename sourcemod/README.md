# PulseStats SourceMod plugins

The plugins that connect game servers to the PulseStats daemon. Their documentation is on the docs site:

| | |
|---|---|
| [The plugins](../docs/game-servers/index.md) | what each plugin does and which ones a server needs |
| [Install the plugins](../docs/game-servers/install.md) | requirements, files, the config, checking it works |
| [Plugin configuration](../docs/game-servers/configuration.md) | cvars, AFK, stat changes in chat |
| [Player commands](../docs/game-servers/commands.md) | `!stats`, `!rank`, `!top`... |
| [Zombie Escape](../docs/game-servers/zombie-escape.md) | the forked BossHP, TopDefenders and TopInfectors |
| [Chat, hits and shots](../docs/game-servers/chat-hits-and-shots.md) | how the busy events are batched, MinPlayers |
| [Building the plugins](../docs/contributing/building-plugins.md) | compiling them and their includes |
| [Writing a game plugin](../docs/contributing/writing-a-game-plugin.md) | supporting another game |

`scripting/` holds the sources, `scripting/include/` the API other plugins use (`pulsestats.inc`,
`pulsestats_game.inc`), and [`scripting/FORKS.md`](scripting/FORKS.md) what the three forked plugins change.
