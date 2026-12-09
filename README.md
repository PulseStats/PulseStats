<p align="center"><img src="docs/assets/logo.svg" width="112" alt="PulseStats logo"></p>

<h1 align="center">PulseStats</h1>

<p align="center">Real-time player statistics for Source engine game servers, with a website and an admin panel.<br>
<a href="https://pulsestats.github.io/PulseStats-docs/"><b>Documentation</b></a> ·
<a href="https://pulsestats.github.io/PulseStats-docs/getting-started/quick-start/">Quick start</a> ·
<a href="https://pulsestats.github.io/PulseStats-docs/help/community/">Community</a></p>

A SourceMod plugin on each game server sends what happens (players joining, kills, damage, rounds, maps...) to the
**PulseStats daemon** over TCP. The daemon turns these events into **stats** with rules you write as data, stores
them in MySQL with rankings, player sessions, periods (map, day, week...) and **awards**, and serves the **website**
where everybody browses them and you run everything.

```
 game server                       PulseStats container                                       MySQL
 ┌──────────────────┐  TCP :27132  ┌───────────────────────────────────────────────┐        ┌──────────────┐
 │ pulsestats_core  │ ───────────▶ │ daemon: handshake (token) → rule engine        │ ─────▶ │ stats, infos │
 │ + a game plugin  │ ◀─────────── │ website + web API on :8080                     │        │ events, ...  │
 └──────────────────┘   replies    └───────────────────────────────────────────────┘        └──────────────┘
```

Nothing about a game is hard-coded in the daemon: entity types, stats, events, periods and awards are
**definitions** loaded from a game pack (`games/`) and editable on the website.

## Install

On a Linux machine with Docker:

```bash
mkdir pulsestats && cd pulsestats
curl -fsSLO https://raw.githubusercontent.com/PulseStats/PulseStats/main/install.sh
bash install.sh
```

It writes `.env` with random passwords, downloads and starts two containers, **MySQL** and **PulseStats** (the daemon,
its API and the website), and prints the address and the `admin` password. On Windows: [`install.ps1`](docs/install/windows.md)
with Docker Desktop.

Then [connect your first game server](docs/getting-started/first-server.md).

## Documentation

**Website: <https://pulsestats.github.io/PulseStats-docs/>**. The sources are in [`docs/`](docs/index.md), readable
here on GitHub too (preview them with `pip install -r docs/requirements.txt && mkdocs serve`, publish them with
`tools/publish_docs.sh`).

| | |
|---|---|
| **Getting started** | [How it works](docs/getting-started/how-it-works.md) · [Quick start](docs/getting-started/quick-start.md) · [Your first server](docs/getting-started/first-server.md) |
| **Installation** | [Docker](docs/install/docker.md) · [Your own MySQL](docs/install/docker-external-mysql.md) · [Windows](docs/install/windows.md) · [Manual](docs/install/manual.md) · [HTTPS](docs/install/reverse-proxy.md) · [Upgrading](docs/install/upgrading.md) · [Backups](docs/install/backup.md) |
| **Game servers** | [Install for your game](docs/game-servers/install-by-game.md) · [Supported games](docs/game-servers/games.md) · [The plugins](docs/game-servers/index.md) · [Install them](docs/game-servers/install.md) · [Configuration](docs/game-servers/configuration.md) · [Commands](docs/game-servers/commands.md) · [Zombie Escape](docs/game-servers/zombie-escape.md) |
| **Website** | [Tour](docs/website/index.md) · [Users and roles](docs/website/users-and-roles.md) · [Customising](docs/website/customising.md) |
| **Guides** | [Concepts](docs/guides/concepts.md) · [Rules and expressions](docs/guides/rules.md) · [Periods and awards](docs/guides/periods-and-awards.md) · [Sessions](docs/guides/player-sessions.md) · [Game packs](docs/guides/game-packs.md) · [more](docs/guides/) |
| **Reference** | [Settings](docs/reference/settings.md) · [Environment](docs/reference/environment.md) · [Network](docs/reference/network.md) · [Commands](docs/reference/cli.md) · [Web API](docs/reference/web-api.md) · [Protocol](docs/reference/protocol.md) |
| **Help** | [FAQ](docs/help/faq.md) · [Troubleshooting](docs/help/troubleshooting.md) · [Glossary](docs/help/glossary.md) |
| **Contributing** | [Development](docs/contributing/development.md) · [Building the plugins](docs/contributing/building-plugins.md) · [Writing a game plugin](docs/contributing/writing-a-game-plugin.md) |

## Repository layout

| | |
|---|---|
| `pulsestats/` | the daemon (Python): the TCP server, the rule engine, the periods, the web API |
| `web/` | the website and admin panel (React + TypeScript + Vite), see [`web/README.md`](web/README.md) |
| `sourcemod/` | the SourceMod plugins, see [`sourcemod/README.md`](sourcemod/README.md) |
| `games/` | the game packs |
| `schema.sql`, `migrations/` | the database, applied by the daemon itself on start |
| `docs/`, `mkdocs.yml` | the documentation site |
| `Dockerfile`, `docker-compose*.yml`, `install.sh`, `install.ps1` | the Docker install |
| `tools/`, `tests/` | pack tools, the test suite |
