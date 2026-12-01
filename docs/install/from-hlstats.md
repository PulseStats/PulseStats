# Coming from HLstatsX

!!! abstract "In short"
    - `tools/import_hlstats.py` copies an HLstatsX:CE database into a PulseStats server: players with their
      totals, names, countries and dates, the weapons, the maps and the server's totals.
    - It only reads HLstats. Stop the PulseStats daemon of that server while it runs, and try `--dry-run` first.

## Before you start

1. Create the server in the panel and install its game pack (for Counter-Strike: Source, `css_default`): the
   import writes into the stats the pack defines, matched **by key**, so it needs them to exist.
2. Stop the daemon (`docker compose stop pulsestats`). A running daemon keeps the weapons, the maps and the server
   in memory, and its next save would write over what was imported.
3. Back up the PulseStats database ([Backups](backup.md)).

## Running it

```bash
export HLSTATS_DB_HOST=127.0.0.1 HLSTATS_DB_USER=hlstats HLSTATS_DB_PASSWORD=... HLSTATS_DB_NAME=hlstats
python tools/import_hlstats.py --server myserver --game css --dry-run    # what it would do
python tools/import_hlstats.py --server myserver --game css
```

PulseStats is reached with the daemon's own `PULSESTATS_DB_*` variables. With Docker, run it inside the container
(`docker compose run --rm pulsestats python tools/import_hlstats.py ...`) with the HLstats database reachable from
it.

| Option | |
|---|---|
| `--game` | The HLstats game code (`hlstats_Games.code`): `css`, `csgo`, `tf`... |
| `--hlstats-servers 1,3` | Only these HLstats servers for the event log and the server totals (default: every server of the game). |
| `--existing skip\|add\|replace` | A player already in PulseStats: left alone (default), HLstats' counts added to theirs, or replaced. |
| `--with-ips` | Also the IPs of the connection log, as each player's IP history. |
| `--no-events` | Skip what is counted from the event log (see below). |
| `--hl-prefix` | The HLstats tables' prefix, `hlstats` by default. |
| `--dry-run` | Read everything and print the report, write nothing. |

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
| `hlstats_Events_Connects` | `connections` (and the IP history with `--with-ips`) |
| `hlstats_Weapons`, `hlstats_Maps_Counts` | `kills` (and `headshots` where the pack has it) of each weapon and map |
| `hlstats_Servers` | the server's `kills`, `rounds`, `ct_wins`, `bombs_planted`... added up over its servers |

A value is written only where the server has a stat of that key. Whatever HLstats has that the pack does not is
listed under `unmapped` in the report, so you can see what was left out (or add those stats to your pack and run
it again with `--existing replace`).

!!! warning "The event log is short"
    HLstats deletes its events after `DeleteDays` (28 days by default), so the per-weapon, per-action, hit group
    and connection counts only cover what it still had. The players' own totals (kills, deaths, skill, time) are
    complete.

**Not imported**: HLstats clans (they are name tags; a PulseStats clan is a Steam group, filled in by the game
plugin), awards, the daily history (`hlstats_Players_History`), chat and the kill log itself.
