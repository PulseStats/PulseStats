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
| `lastName`, `lastAddress`, `createdate`, `last_event`, `hideranking` | the profile: name, IP, first joined, last seen, hidden rank (see below) |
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

**Hidden ranks.** HLstats' `hideranking` hides a player's rank in PulseStats when it is `1` (the player's own
`hlx_hideranking`, or an admin's choice) or `2` (banned). `3` is HLstatsX:CE's "inactive": its awards script sets
it once a player has not played for a while, and their next game clears it. Those players come over visible:
PulseStats leaves inactive players out of its rankings by itself (`RankingInactiveDays`). An import never un-hides
anybody - a player already hidden in PulseStats stays hidden, whatever HLstats says.

??? note "Imported with PulseStats 1.4.3 or older: the inactive players are hidden"
    Those imports hid every player HLstats had marked inactive (`3`), and **importing again does not
    undo it** (see above). To repair, un-hide only the players of the server that the import hid for being
    inactive: an account HLstats has for the imported game, none of whose rows is `1` or `2`. A player who is in no
    HLstats row of that game (never there, or only in another game) hid themselves in PulseStats and is left alone.

    1. In HLstats, one row per account of the game: its SteamID64 (from every spelling of the uniqueId: `1:2345`,
       `STEAM_0:1:2345`, `[U:1:N]`, a SteamID64; bots and LAN addresses are left out) and whether any of its rows
       hides it:

        ```sql
        SELECT CASE
                 WHEN u.uniqueId REGEXP '^7656[0-9]{13}$' THEN CAST(u.uniqueId AS UNSIGNED)
                 WHEN u.uniqueId LIKE '[U:1:%]'
                   THEN 76561197960265728 + CAST(SUBSTRING(u.uniqueId, 6, CHAR_LENGTH(u.uniqueId) - 6) AS UNSIGNED)
                 ELSE 76561197960265728 + CAST(SUBSTRING_INDEX(u.uniqueId, ':', -1) AS UNSIGNED) * 2
                      + CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(u.uniqueId, ':', -2), ':', 1) AS UNSIGNED)
               END AS steam64,
               MAX(p.hideranking IN (1, 2)) AS kept
        FROM hlstats_PlayerUniqueIds u JOIN hlstats_Players p ON p.playerId = u.playerId
        WHERE p.game = '<game>'
          AND (u.uniqueId REGEXP '^(STEAM_[0-9]:)?[01]:[0-9]+$' OR u.uniqueId REGEXP '^\\[U:1:[0-9]+\\]$'
               OR u.uniqueId REGEXP '^7656[0-9]{13}$')
        GROUP BY steam64;
        ```

    2. In the PulseStats database, load that result into a table
       (`CREATE TABLE hl_accounts (steam64 VARCHAR(20) COLLATE utf8mb4_bin, kept TINYINT)`), then **count** the
       players the repair would un-hide, and read the count before going on:

        ```sql
        SELECT COUNT(*) FROM pulsestats_players p
          JOIN pulsestats_entities e ON e.id = p.entity_id
          JOIN pulsestats_entity_types t ON t.id = e.type_id AND t.code = 'player'
          JOIN pulsestats_servers s ON s.id = e.server_id AND s.short_name = '<server>'
        WHERE p.hide_rank = 1 AND p.hide_profile = 0
          AND EXISTS (SELECT 1 FROM hl_accounts h WHERE h.steam64 = e.target_name AND h.kept = 0)
          AND NOT EXISTS (SELECT 1 FROM hl_accounts h WHERE h.steam64 = e.target_name AND h.kept = 1)
          AND NOT EXISTS (SELECT 1 FROM pulsestats_web_audit a WHERE a.action = 'player.privacy'
                          AND a.target = CONCAT('server:', s.short_name, '/', e.target_name));
        ```

    3. The same conditions un-hide them:
       `UPDATE pulsestats_players p JOIN pulsestats_entities e ... SET p.hide_rank = 0 WHERE ...` (the joins and the
       `WHERE` of step 2), then `DROP TABLE hl_accounts`.

    What is left alone: `hide_profile = 1` (the import never sets it: that player chose it in PulseStats) and every
    privacy change made from the panel since (its audit log, `player.privacy`). What cannot be told apart: **a player
    who hid only their rank in game since the import** (the `sm_ps_settings` menu leaves no trace) looks exactly
    like one the import hid, and is un-hidden too; leave out those you know of. Stop the daemon first, or the players
    online keep their old setting until they reconnect.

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
