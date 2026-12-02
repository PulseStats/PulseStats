# Coming from HLstats

!!! abstract "In short"
    - **Admin → Import from HLstats** in the panel copies one HLstats server into one PulseStats server: its players
      with their totals, names, countries and dates, the weapons, the maps and the server's totals.
    - Every kind of HLstats works: HLstats 1.x, HLstatsX, ELstatsNEO and HLstatsX:CE (up to 1.7). HLstats is only read.
    - Try a **dry run** first, and back up the PulseStats database ([Backups](backup.md)).

## Before you start

1. Create the PulseStats server and install its game pack (for Counter-Strike: Source, `css_default`). The
   import writes into the stats the pack defines, matched **by key**, so they must exist.
2. Make the HLstats database reachable from the PulseStats daemon (same machine, or a MySQL user allowed from it).
   A read-only user is enough.

## From the website

**Import from HLstats** is in the admin part of the menu (it needs `servers.manage`, and importing also
`players.manage` and `entities.manage`).

1. **The HLstats database**: host, port, database, user, password and the table prefix (`hlstats` unless you
   changed it). The password is sent with each request and stored nowhere. The page says what kind of HLstats it
   found. If it cannot connect, the page only says so: the exact error (refused, timed out, wrong password) is in
   the daemon's log, `docker compose logs pulsestats | grep -i hlstats`.
2. **The HLstats server**: every row of `hlstats_Servers`, with its name, its address:port and its game. Pick the
   one you are moving.
3. **The PulseStats server** to import into. A PulseStats server has one game; if it is not the HLstats server's
   game the page warns you (the import still matches stats by key, so a dry run shows what would come over).
4. **How**: what to do with players already in PulseStats, which totals to take (see below), the event log
   counts, the IP history.

**Dry run** reads everything and shows the report; **Import** writes. The import runs in the background: the
page shows its progress, its log and, at the end, the report, including every kind of HLstats value the server
has no stat for (`unmapped`). It can be stopped between two players.

The daemon keeps running during the import. What it holds in memory - the weapons, the maps, the server, the
players online - gets its new values there and is saved by its next flush, like any edit from the panel. A player
who joins *while* the import runs can keep their old value of what they change meanwhile, so an empty server is
best.

## One server, one game

An HLstats database holds many games and servers; a PulseStats server is one server of one game. The import is
always of **one HLstats server** (`hlstats_Servers.serverId`):

- its **game** decides which players, weapons and maps come with it;
- its **own totals** (rounds, CT/T wins, bombs...) go to the PulseStats server;
- HLstats keeps a player's totals **per game**. On a game only this server has, they are its own. On a game
  several HLstats servers share, choose:
    - **the whole game's** (default): complete, but the sum of those servers;
    - **this server's only**: the players seen on it, their kills, deaths, suicides, teamkills, time, shots and
      hits counted from its event log. Only as far back as the log goes (see below), and the skill stays the
      game's: HLstats has no per-server skill.

Import several HLstats servers of one game into one PulseStats server with **this server's only** and
**Add HLstats' counts to theirs**, one after the other.

## What goes where

| HLstats | PulseStats |
|---|---|
| `hlstats_PlayerUniqueIds` (`1:2345`, `STEAM_0:1:2345`, `[U:1:N]`) | the player's SteamID64. Bots and LAN-mode ids are skipped; several HLstats players of one account are added together. |
| `hlstats_Players`: kills, deaths, suicides, headshots, teamkills, skill, shots, hits | the player stats of the same keys |
| `connection_time` | `playtime` |
| `lastName`, `lastAddress`, `createdate`, `last_event`, `hideranking` | the profile: name, IP, first joined, last seen, hidden rank |
| `flag` | the `country` info |
| `hlstats_PlayerNames` | the name history |
| `hlstats_Events_Frags` per weapon | `kills_<weapon>`, `headshots_<weapon>` |
| `hlstats_Events_PlayerActions` | `action_<code>` (`Planted_The_Bomb` → `action_planted_the_bomb`) |
| `hlstats_Events_Statsme2` | `head_hits`, `chest_hits`... |
| `hlstats_Events_Connects` | `connections` (and the IP history when asked) |
| `hlstats_Weapons`, `hlstats_Maps_Counts` | `kills` (and `headshots` where the pack has it) of each weapon and map |
| `hlstats_Servers` (the chosen row) | the server's `kills`, `rounds`, `ct_wins`, `bombs_planted`... |

A value is written only where the server has a stat of that key; the rest is listed as `unmapped` in the
report (add those stats to your pack and import again with **Replace** to bring them over).

**Older HLstats.** Not every version has every column: HLstats 1.x has no last visit, connection time, flag or
headshots on its players, no totals on its servers and weapons, and no `Maps_Counts`. The import reads which
tables and columns the database has and uses what is there: a missing date comes from the connection log, a
missing weapon, map or server total is counted from the frags, and what cannot be found at all is left out.

!!! warning "The event log is short"
    HLstats deletes its events after `DeleteDays` (28 days by default), so the per-weapon, per-action, hit group
    and connection counts - and **this server's only** totals - cover what it still had. The players' own totals
    (kills, deaths, skill, time) are complete.

**Not imported**: HLstats clans (they are name tags; a PulseStats clan is a Steam group, filled in by the game
plugin), awards, the daily history (`hlstats_Players_History`), chat and the kill log itself.

## From the command line

`tools/import_hlstats.py` does the same without the website. Here the daemon of that server must be **stopped**
(it is not running the import, so it cannot update what it holds in memory).

```bash
export HLSTATS_DB_HOST=127.0.0.1 HLSTATS_DB_USER=hlstats HLSTATS_DB_PASSWORD=... HLSTATS_DB_NAME=hlstats
python tools/import_hlstats.py --list                                         # the HLstats servers
python tools/import_hlstats.py --server myserver --hlstats-server 3 --dry-run
python tools/import_hlstats.py --server myserver --hlstats-server 203.0.113.10:27015
```

| Option | |
|---|---|
| `--hlstats-server` | The HLstats server: its `serverId` (see `--list`) or its address:port. |
| `--player-scope game\|server` | The players' totals of the whole game (default) or of this server's event log. |
| `--existing skip\|add\|replace` | A player already in PulseStats: left alone (default), added to, or replaced. |
| `--with-ips` | Also the IP history. |
| `--no-events` | Skip what is counted from the event log. |
| `--hl-prefix` | The HLstats tables' prefix, `hlstats` by default. |
| `--dry-run` | Read everything and print the report, write nothing. |

PulseStats is reached with the daemon's own `PULSESTATS_DB_*` variables. With Docker, run it inside the container
(`docker compose run --rm pulsestats python tools/import_hlstats.py ...`).
