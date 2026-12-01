#!/usr/bin/env python3
"""
Import an HLstats database (HLstats 1.x, HLstatsX, HLstatsX:CE...) into a PulseStats server. The website's
**Import from HLstats** page does the same from a browser; pulsestats/importers/hlstats.py says what goes where.

    python tools/import_hlstats.py --list                                     # the HLstats servers, by id
    python tools/import_hlstats.py --server test1 --hlstats-server 3 --dry-run
    python tools/import_hlstats.py --server test1 --hlstats-server 203.0.113.10:27015 --existing add

Everything comes from ONE HLstats server (hlstats_Servers.serverId, or its address:port): its game's players,
weapons and maps, and its own totals. `--player-scope server` takes only the players seen on it, counted from its
event log, instead of the game's totals (which an HLstats game with several servers shares between them).

Run it from the repository folder. PulseStats is reached with the daemon's own environment variables
(PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME), HLstats with --hl-host ... or HLSTATS_DB_HOST / _PORT /
_USER / _PASSWORD / _NAME; nothing is ever written to HLstats.

The PulseStats server's daemon must be STOPPED here: a running daemon keeps the weapons, maps and the server in
memory and its next flush would write its own values over the imported ones (--force skips the check). The
website's import has no such limit: it runs inside the daemon and sets those in memory.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulsestats.importers.hlstats import (  # noqa: E402
    EXISTING_MODES,
    PLAYER_SCOPES,
    HLstatsImporter,
    HLstatsSource,
    ImportOptions,
    list_servers,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    env = os.environ
    parser = argparse.ArgumentParser(description="Import an HLstatsX:CE database into a PulseStats server.")
    parser.add_argument("--list", action="store_true", help="list the HLstats servers and exit")
    parser.add_argument("--server", help="the PulseStats server's short name")
    parser.add_argument("--hlstats-server", help="the HLstats server: its serverId, or its address:port")
    parser.add_argument("--player-scope", choices=PLAYER_SCOPES, default="game",
                        help="players' totals of the whole HLstats game (default) or of this server's event log")
    parser.add_argument("--existing", choices=EXISTING_MODES, default="skip",
                        help="a player already in PulseStats: skip (default), add HLstats' counts, or replace them")
    parser.add_argument("--with-ips", action="store_true", help="also import the IPs of the connection log")
    parser.add_argument("--no-events", action="store_true",
                        help="skip what is counted from the event log (per weapon, action, hit group, connections)")
    parser.add_argument("--dry-run", action="store_true", help="read and report, write nothing")
    parser.add_argument("--force", action="store_true", help="import even though the server looks online")
    parser.add_argument("--hl-host", default=env.get("HLSTATS_DB_HOST", "127.0.0.1"))
    parser.add_argument("--hl-port", type=int, default=int(env.get("HLSTATS_DB_PORT", "3306")))
    parser.add_argument("--hl-user", default=env.get("HLSTATS_DB_USER", "hlstats"))
    parser.add_argument("--hl-password", default=env.get("HLSTATS_DB_PASSWORD", ""))
    parser.add_argument("--hl-db", default=env.get("HLSTATS_DB_NAME", "hlstats"))
    parser.add_argument("--hl-prefix", default="hlstats", help="the HLstats tables' prefix (default hlstats)")
    args = parser.parse_args(argv)
    if not args.list and (not args.server or not args.hlstats_server):
        parser.error("--server and --hlstats-server are required (or --list)")
    return args


def find_hlstats_server(servers: list[dict], reference: str) -> dict | None:
    """An HLstats server by its serverId or its address:port (its public address works too)."""
    for server in servers:
        if reference == str(server["id"]) or reference in (f"{server['address']}:{server['port']}",
                                                          server["public_address"]):
            return server
    return None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from pulsestats.core.Config import Config, ConfigError
    from pulsestats.core.DatabaseHandler import DatabaseHandler
    from pulsestats.core.Repository import Repository

    hl_config = Config.from_dict(database={"host": args.hl_host, "port": args.hl_port, "user": args.hl_user,
                                           "password": args.hl_password, "database": args.hl_db, "pool_size": 2})
    source_db = DatabaseHandler(hl_config, pool_name="hlstats_import", pool_size=2)
    found = list_servers(source_db, args.hl_prefix)
    if args.list:
        print(found["version"])
        for row in found["servers"]:
            print(f"  {row['id']:>4}  {row['address']}:{row['port']:<6} {row['game']:<10} {row['name']}"
                  f"  ({row['game_servers']} server(s) of this game)")
        return 0
    chosen = find_hlstats_server(found["servers"], args.hlstats_server)
    if chosen is None:
        print(f"No HLstats server '{args.hlstats_server}' (see --list)")
        return 2

    try:
        config = Config.from_env()
    except ConfigError as e:
        print(f"Configuration error: {e}")
        return 2
    target = DatabaseHandler(config, pool_name="pulsestats_import", pool_size=2)
    repository = Repository(target)

    server = target.fetch_one("SELECT id, short_name, is_online FROM pulsestats_servers WHERE short_name = %s",
                              (args.server,))
    if server is None:
        print(f"No PulseStats server '{args.server}'")
        return 2
    if server["is_online"] and not args.force and not args.dry_run:
        print(f"'{args.server}' is online: stop its daemon first (or --force)")
        return 2

    print(f"From {found['version']} server {chosen['id']} ({chosen['name']}, {chosen['game']}) "
          f"into {server['short_name']}")
    source = HLstatsSource(source_db, chosen["id"], args.hl_prefix, args.player_scope)
    options = ImportOptions(existing=args.existing, with_ips=args.with_ips, with_events=not args.no_events,
                            dry_run=args.dry_run)
    importer = HLstatsImporter(repository, int(server["id"]), server["short_name"], source, options, log=print)
    report = importer.run()
    print(json.dumps(report.as_dict(), indent=2, default=str))
    if args.dry_run:
        print("Dry run: nothing was written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
