# Install the plugins

!!! tip "The short way"
    [Install for your game](install-by-game.md) is one table: your game, the plugin to copy, the pack to load.

## Requirements

- **SourceMod 1.12** or newer (1.13 works) and its MetaMod:Source.
- The **socket extension**: [srcdslab/sm-ext-socket](https://github.com/srcdslab/sm-ext-socket/releases). Use the build
  for your SourceMod version.
- For `pulsestats_zombie`: **ZombieReloaded** ([srcdslab's](https://github.com/srcdslab/sm-plugin-zombiereloaded)).
- For Zombie Escape: srcdslab's **[BossHP](https://github.com/srcdslab/sm-plugin-BossHP/releases)** 2.1.0 or newer,
  which sends the boss fights. srcdslab's **TopDefenders** and **TopInfectors** are optional (on any zombie server):
  `pulsestats_zombie` sends their podiums when they run. All three are installed as their own releases say.
- The server's **token** and the daemon's address: see [Your first server](../getting-started/first-server.md).

## Get the `.smx` files

Every [release](https://github.com/PulseStats/PulseStats/releases) has them compiled:

- `pulsestats-plugins-<game>.zip`: **one per game**, with `pulsestats_core`, that game's plugin and
  `pulsestats_commands` already in `addons/sourcemod/plugins/`. Which one is yours: [Install for your game](install-by-game.md).
- `pulsestats-plugins-<version>.zip`: every plugin, for a machine that hosts several games.

To build them yourself: [Building the plugins](../contributing/building-plugins.md).

## Copy them

```text
addons/sourcemod/
├── extensions/
│   └── socket.ext.so / socket.ext.dll     <- the socket extension
└── plugins/
    ├── pulsestats_core.smx                <- always
    ├── pulsestats_css.smx                 <- CS:S classic, OR
    ├── pulsestats_zombie.smx              <- zombie mods and Zombie Escape, OR
    ├── pulsestats_source.smx              <- any other Source game: or that game's own plugin (Supported games)
    └── pulsestats_commands.smx            <- optional: !stats, !top, !rank...
```

Only **one** game plugin, the one of your game ([Supported games](games.md)): two of them would send every kill
twice. Change the map once: SourceMod creates `cfg/sourcemod/pulsestats_core.cfg`.

## Configure

`cfg/sourcemod/pulsestats_core.cfg`:

```text
sm_pulsestats_host "203.0.113.5"            // where PulseStats runs
sm_pulsestats_port "27132"
sm_pulsestats_token "the-server-token"
```

Then `sm_pulsestats_reconnect` in the server console, or change the map. Every cvar:
[Plugin configuration](configuration.md).

!!! warning "Keep the token secret"
    Anybody with it can send stats in your server's name. If it leaks, open the server's **Configuration** page on
    the website and click **New token**.

## Check

```text
] sm_pulsestats_status
```

shows the connection (`ready`, `authenticating` or `disconnected`), the server id, every player's state and whether
stats are being counted. On the website the server turns online. If it stays `disconnected`, see
[Troubleshooting](../help/troubleshooting.md#the-game-server-does-not-connect).

## No game pack in `configs/`

The plugins do not register a game pack: the daemon must have one. Load it from the website (**Load a pack** on
the server's page). A file copied to the game server's `configs/pulsestats/` is not read by anything.
