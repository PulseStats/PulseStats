# Game packs

!!! abstract "In short"
    - A **game pack** is everything PulseStats knows about a game: what gives points and how many, the stats, the awards,
      the badges and the chat messages. You load one per server, with **Load a pack**.
    - Each pack has a page here with **all of it**: every config key, every formula, every stat, event and award, with its
      default and what it does.
    - Nothing in a pack is fixed. A server changes any value on its own pages: see [Configuration explained](configuration.md)
      and [Formulas explained](formulas.md).

## Which pack?

| Counter-Strike: Source | |
|---|---|
| [Classic](css_default.md) | Bomb and hostage maps, deathmatch, gungame: kills, objectives, rounds. |
| [Zombie mods](css_zombie.md) | ZombieReloaded, Zombie Riot, Zombie Plague: infections, defending damage, podiums. |
| [Zombie Escape](css_ze.md) | Everything of the zombie mods, and bosses, map wins, map categories and nominations. |

| Other games | |
|---|---|
| [Counter-Strike: Global Offensive](csgo.md) | [Team Fortress 2](tf2.md) |
| [Left 4 Dead](l4d.md) | [Left 4 Dead 2](l4d2.md) |
| [Day of Defeat: Source](dods.md) | [Half-Life 2: Deathmatch](hl2mp.md) |
| [Half-Life 2 Capture the Flag](hl2ctf.md) | [Insurgency: Modern Infantry Combat](insmod.md) |
| [Zombie Panic! Source](zps.md) | [Age of Chivalry](aoc.md) |
| [NeoTokyo](nts.md) | [CSPromod](csp.md) |
| [Fistful of Frags](fof.md) | [Fortress Forever](ff.md) |
| [The Hidden: Source](hidden.md) | [Battle Grounds 2](bg2.md) |
| [Stargate: The Last Stand](sgtls.md) | [Dystopia](dystopia.md) |
| [Nuclear Dawn](nd.md) | [Pirates, Vikings and Knights II](pvkii.md) |
| [GoldenEye: Source](ges.md) | [Dino D-Day](dinodday.md) |
| [Any other Source game or mod](source_default.md) | |

Which plugin each one needs: [Supported games](../game-servers/games.md).

## How to read a pack's page

| Part | What is in it |
|---|---|
| **What gives points** | Every way to gain or lose Skill, team points or boss points. Start here. |
| **Configuration** | The switches and limits: the shortest round that counts, milestones, who gets paid. |
| **Formulas** | *Amounts* are plain numbers. *Worked out* ones are calculated, with every case, what they read and what uses them. |
| **The Activity tab**, **Chat messages** | The sentences the website and the game show. |
| **Stats**, **Infos** | What is counted, and what is known, about players, maps, weapons, teams... |
| **Events** | What the plugins send, with the names a rule can read. |
| **Awards**, **Badges**, **Weapons** | Who wins what and when, what each badge takes, each weapon's multiplier. |

Each page is written from the pack itself (`tools/pack_docs.py`), so it says what the pack of this version does. A pack that
is built on another one has the other's keys on its page too.

## Packs are built on each other

```mermaid
graph LR
  source[source_default] --> tf2 & csgo & dods & more[the other Source games]
  source --> l4d --> l4d2
  source --> hl2mp --> hl2ctf
  css[css_default] --> css_zombie
  css --> css_ze
```

A pack that `extends` another keeps all of it and adds, changes or removes pieces. That is also the way to make one of your
own: [the pack format](../guides/game-packs.md).

## After an update

A new version of PulseStats often has a new version of the packs. Loading the pack again on a server gets it:

- **Kept**: everybody's stats, the values you changed on the server's own pages, the names and pictures set in the panel, the
  columns and tiles an admin chose.
- **Replaced**: the pack's definitions (stats, rules, events, awards) and its default values.

Servers of one game share the pack's **default** values. On a game with a classic server and a zombie server, each pack
keeps its own points under its own names (`skill.*`, `css_zombie.*`, `css_zescape.*`), so they do not mix.
