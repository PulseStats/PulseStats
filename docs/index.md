---
hide:
  - navigation
---

# PulseStats

**Real-time player statistics for Source engine game servers.** A SourceMod plugin on each game server sends what
happens (players joining, kills, damage, rounds, maps...) to the **PulseStats daemon**. The daemon turns those events
into **stats** using rules you write as data, stores them in MySQL with rankings, sessions, periods and awards, and
serves a **website** where everybody can browse them and you can run everything.

<div class="grid cards" markdown>

-   :material-rocket-launch:{ .lg .middle } **Install it in 5 minutes**

    ---

    One command installs MySQL, the daemon and the website with Docker.

    [:octicons-arrow-right-24: Quick start](getting-started/quick-start.md)

-   :material-server-network:{ .lg .middle } **Connect a game server**

    ---

    Add the server on the website, install the plugins and see the first stats appear.

    [:octicons-arrow-right-24: Your first server](getting-started/first-server.md)

-   :material-tune-variant:{ .lg .middle } **Make it yours**

    ---

    Change the points, add a stat, give weekly awards, run seasons: ready-made recipes.

    [:octicons-arrow-right-24: Common tasks](guides/recipes.md)

-   :material-help-circle:{ .lg .middle } **Stuck?**

    ---

    Answers to the questions everybody asks, and a guide for when something does not work.

    [:octicons-arrow-right-24: FAQ](help/faq.md) · [Troubleshooting](help/troubleshooting.md) · [Community](help/community.md)

</div>

## What you get

- **Live stats.** Kills, damage, headshots, infections, boss fights, playtime... counted the moment they happen,
  with the changes shown to players in chat.
- **Nothing hard-coded.** Every stat, event and rule is data in a *game pack*. The shipped packs cover
  Counter-Strike: Source, zombie mods and Zombie Escape, and you can change any of it from the website.
- **Rankings, periods and awards.** Leaderboards per stat, per map, per day and per week, and awards given
  automatically when a period ends.
- **A real website.** Public stats pages, player profiles, charts and an admin panel with users, roles and an
  audit log, all served by the daemon itself.
- **In-game commands.** `!stats`, `!rank`, `!top`, `!session`, `!awards` and more.

## How the pieces fit

```mermaid
flowchart LR
    subgraph GS[Game servers]
        P1[SourceMod plugins<br/>pulsestats_core + a game plugin]
    end
    subgraph PS[PulseStats container]
        D[Daemon<br/>rule engine, in-memory entities]
        W[Website + web API]
    end
    DB[(MySQL)]
    U[Players and admins<br/>in a browser]
    P1 -- "TCP :27132<br/>events (JSON)" --> D
    D -- "flushed every few seconds" --> DB
    W --- D
    W -- "history" --> DB
    U -- "HTTP(S) :8080" --> W
```

Read [How it works](getting-started/how-it-works.md) for the details.

## Where to go next

| I want to... | Read |
|---|---|
| install PulseStats on a Linux server | [Quick start](getting-started/quick-start.md), then [Docker](install/docker.md) for the details |
| install it on Windows | [Windows](install/windows.md) |
| use a MySQL I already run | [Docker with your own MySQL](install/docker-external-mysql.md) |
| install it without Docker | [Manual installation](install/manual.md) |
| put it behind HTTPS and a domain name | [HTTPS and a domain](install/reverse-proxy.md) |
| install the plugins on my game server | [Install the plugins](game-servers/install.md) |
| change what is counted, or how many points a kill gives | [Common tasks](guides/recipes.md), then [Rules and expressions](guides/rules.md) |
| upgrade, back up or move PulseStats | [Upgrading](install/upgrading.md), [Backups](install/backup.md) |
| look up a setting | [Settings reference](reference/settings.md) |
| write a plugin or a website on top of it | [Web API](reference/web-api.md), [Protocol](reference/protocol.md) |
| ask a question, report a bug, contribute | [Community and support](help/community.md) |
