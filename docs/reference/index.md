# Overview

These pages are **detailed and technical**. They are for people who want to:

- write their own rules, stats or a game pack,
- change a setting that is not on the other pages,
- look up exactly what a setting or a tool does.

**You do not need them to install and run PulseStats.** If that is what you are doing, the
[Get started](../getting-started/quick-start.md) and [Use PulseStats](../website/index.md) sections are enough.

## Rules and packs

| Page | |
|---|---|
| [Definitions in detail](../guides/concepts.md) | Every option of entity types, stats, infos and events. |
| [Rules and expressions](../guides/rules.md) | The rule format and the expression language. |
| [Changing other entities, loops, messages](../guides/rules-actions.md) | Advanced rules. |
| [Durations and notifications](../guides/rules-time-and-notifications.md) | Time stats, events without a player, chat messages. |
| [How stats are presented](../guides/stat-presentation.md) | Categories, scoreboard columns, rankings of infos. |
| [Game packs](../guides/game-packs.md) | The pack format, extending a pack, a pack's own tests. |
| [Periods and awards](../guides/periods-and-awards.md) | Periods and awards in full. |
| [Player sessions](../guides/player-sessions.md) | Sessions and what rules can read from them. |
| [Schedules](../guides/schedules.md), [Countdowns](../guides/countdowns.md), [Player signatures](../guides/signatures.md) | |
| [Webhooks](../guides/webhooks.md) | A closed period's awards posted to Discord (or any URL that takes JSON). |
| [Games and servers](../guides/games-and-servers.md) | Adding them with SQL, and how the main stat is chosen. |

## The daemon

| Page | |
|---|---|
| [Settings](settings.md) | Every setting and its default. |
| [Environment variables](environment.md) | What the daemon reads from the environment. |
| [Network and firewall](network.md) | Ports. |
| [Commands and tools](cli.md) | The command line tools. |

## Building on PulseStats

Building a plugin, a tool or a website on top of PulseStats, or working on PulseStats itself? That is the
[Development](../contributing/index.md) tab: the protocol, the web API, the plugin API and the code.
