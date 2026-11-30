# Install the plugins

## Requirements

- **SourceMod 1.12** or newer (1.13 works) and its MetaMod:Source.
- The **socket extension**: [srcdslab/sm-ext-socket](https://github.com/srcdslab/sm-ext-socket/releases). Use the build
  for your SourceMod version.
- For `pulsestats_zombie`: **ZombieReloaded** ([srcdslab's](https://github.com/srcdslab/sm-plugin-zombiereloaded)).
- For Zombie Escape: srcdslab's **BossHP**, **TopDefenders** and **TopInfectors** packages (their configs,
  translations and materials), because our builds replace only their `.smx`.
- The server's **token** and the daemon's address: see [Your first server](../getting-started/first-server.md).

## Get the `.smx` files

Every push builds them: on GitHub, open **Actions → SourceMod plugins**, pick the latest successful run on `main`
and download the **pulsestats-plugins** artifact (a ZIP of every `.smx`). To compile them yourself, see
[Building the plugins](../contributing/building-plugins.md).

## Copy them

```text
addons/sourcemod/
├── extensions/
│   └── socket.ext.so / socket.ext.dll     <- the socket extension
└── plugins/
    ├── pulsestats_core.smx                <- always
    ├── pulsestats_css.smx                 <- CS:S classic, OR
    ├── pulsestats_zombie.smx              <- zombie mods and Zombie Escape (never both game plugins)
    ├── pulsestats_commands.smx            <- optional: !stats, !top, !rank...
    ├── BossHP.smx                         <- Zombie Escape only: replaces the original
    ├── TopDefenders.smx                   <- Zombie Escape only: replaces the original
    └── TopInfectors.smx                   <- Zombie Escape only: replaces the original
```

Change the map once: SourceMod creates `cfg/sourcemod/pulsestats_core.cfg`.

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
