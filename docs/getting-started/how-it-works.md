# How it works

PulseStats has three parts. Knowing which one does what makes everything else easier to follow.

## The three parts

| Part | Where it runs | What it does |
|---|---|---|
| **The plugins** | on every game server (SourceMod) | Watch the game and send what happens to the daemon: a kill, a hit, a round ending, a player joining. They also show players their stat changes in chat and answer `!stats`, `!top`... |
| **The daemon** | on your stats machine (`python -m pulsestats`, or the Docker container) | Receives the events, runs the **rules** that turn them into stats, keeps the busy entities in memory and writes everything to MySQL every few seconds. It also serves the **website** and its **web API**. |
| **MySQL** | next to the daemon | Stores the stats, the players, the history, the definitions and the settings. |

With the Docker install, the daemon and the website are **one container**, and MySQL is a second one.

## Ports

| Port | Protocol | Who connects | Open it to |
|---|---|---|---|
| `27132` | TCP | the game servers (plugin `pulsestats_core`) | your game servers' IPs |
| `8080` (Docker; `5000` inside the container) | HTTP | browsers | everybody, or only to your reverse proxy if you use HTTPS |
| `3306` | MySQL | the daemon only | nobody: the Docker install does not publish it |

See [Network and firewall](../reference/network.md).

## What happens when a player gets a kill

1. The game fires `player_death`. The game plugin (`pulsestats_css`, `pulsestats_zombie`...) builds an event with
   the attacker, the victim and the weapon, and hands it to `pulsestats_core`.
2. `pulsestats_core` queues it, numbers it and sends it to the daemon over its TCP connection, authenticated by the
   server's **token**. If the daemon is unreachable, the queue keeps the events and sends them when it is back.
3. The daemon finds every **rule** that reacts to `player_death` (`kills += 1` for the attacker, `deaths += 1` for the
   victim, `skill += 5`...), runs them against the entities in memory and answers with what changed.
4. The plugin prints the changes in chat, as the game pack's notification templates say.
5. A few seconds later the daemon writes the changed entities to MySQL, and the website shows them.

## Everything is data

Nothing about a game is hard-coded in the daemon. **Entity types** (players, weapons, maps, teams, bosses...),
**stats**, **infos**, **events**, **periods** and **awards** are *definitions* stored per server. You load them from a
**game pack** (a JSON file in `games/`) and change them on the website. See [Concepts](../guides/concepts.md).

## Settings

There is no configuration file. The daemon needs only the database connection (environment variables); every other
setting is a row of the `pulsestats_settings` table, edited on the website's **Settings** page. See
[Settings reference](../reference/settings.md) and [Environment variables](../reference/environment.md).
