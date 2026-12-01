#!/usr/bin/env python3
"""
Import an HLstatsX:CE database into a PulseStats server (pulsestats/importers/hlstats.py says what goes where).

    python tools/import_hlstats.py --server test1 --game css --dry-run
    python tools/import_hlstats.py --server test1 --game css
    python tools/import_hlstats.py --server test1 --game css --existing add --hlstats-servers 1,3 --with-ips

Run it from the repository folder. PulseStats is reached with the daemon's own environment variables
(PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME), HLstats with --hl-host ... or HLSTATS_DB_HOST / _PORT /
_USER / _PASSWORD / _NAME; nothing is ever written to HLstats.

The PulseStats server must exist with its game pack installed (the stats are matched by key), and its daemon must
be STOPPED: a running daemon keeps the weapons, maps and the server in memory and its next flush would write its
own values over the imported ones (--force skips the check).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulsestats.importers.hlstats import EXISTING_MODES, HLstatsImporter, HLstatsSource, ImportOptions  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    env = os.environ
    parser = argparse.ArgumentParser(description="Import an HLstatsX:CE database into a PulseStats server.")
    parser.add_argument("--server", required=True, help="the PulseStats server's short name")
    parser.add_argument("--game", required=True, help="the HLstats game code (hlstats_Games.code), e.g. css")
    parser.add_argument("--hlstats-servers", default="",
                        help="only these HLstats serverIds (comma separated) for the event log and server totals")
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
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from pulsestats.core.Config import Config, ConfigError
    from pulsestats.core.DatabaseHandler import DatabaseHandler
    from pulsestats.core.Repository import Repository

    try:
        config = Config.from_env()
    except ConfigError as e:
        print(f"Configuration error: {e}")
        return 2
    target = DatabaseHandler(config, pool_name="pulsestats_import", pool_size=2)
    hl_config = Config.from_dict(database={"host": args.hl_host, "port": args.hl_port, "user": args.hl_user,
                                           "password": args.hl_password, "database": args.hl_db, "pool_size": 2})
    source_db = DatabaseHandler(hl_config, pool_name="hlstats_import", pool_size=2)
    repository = Repository(target)

    server = target.fetch_one("SELECT id, short_name, is_online FROM pulsestats_servers WHERE short_name = %s",
                              (args.server,))
    if server is None:
        print(f"No PulseStats server '{args.server}'")
        return 2
    if server["is_online"] and not args.force and not args.dry_run:
        print(f"'{args.server}' is online: stop its daemon first (or --force)")
        return 2

    server_ids = [int(part) for part in args.hlstats_servers.split(",") if part.strip()]
    source = HLstatsSource(source_db, args.game, args.hl_prefix, server_ids or None)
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
