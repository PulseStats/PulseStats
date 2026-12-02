# Backups and moving

Everything PulseStats knows is in **MySQL**, plus the pictures uploaded and the game packs made on the website. The daemon writes what it
holds in memory every few seconds (`PulseStats.FlushIntervalSeconds`) and on shutdown.

## Back up (Docker)

```bash
cd pulsestats
mkdir -p backups
docker compose exec -T db sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines pulsestats' \
    | gzip > backups/pulsestats-$(date +%F).sql.gz
# the pictures uploaded on the website
docker run --rm -v pulsestats_uploads:/data -v "$PWD/backups":/backup alpine \
    tar czf /backup/uploads-$(date +%F).tar.gz -C /data .
# the game packs made or edited on the website
docker run --rm -v pulsestats_packs:/data -v "$PWD/backups":/backup alpine \
    tar czf /backup/packs-$(date +%F).tar.gz -C /data .
```

`--single-transaction` takes a consistent copy without stopping anything.

Keep `.env` too (somewhere safe: it holds the passwords).

### Every night

`crontab -e`:

```cron
30 4 * * * cd /home/you/pulsestats && docker compose exec -T db sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction pulsestats' | gzip > backups/pulsestats-$(date +\%F).sql.gz && find backups -name '*.sql.gz' -mtime +14 -delete
```

## Restore (Docker)

```bash
docker compose stop pulsestats
gunzip -c backups/pulsestats-2026-11-30.sql.gz \
    | docker compose exec -T db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" pulsestats'
docker compose start pulsestats
```

Pictures and packs:

```bash
docker run --rm -v pulsestats_uploads:/data -v "$PWD/backups":/backup alpine \
    tar xzf /backup/uploads-2026-11-30.tar.gz -C /data
docker run --rm -v pulsestats_packs:/data -v "$PWD/backups":/backup alpine \
    tar xzf /backup/packs-2026-11-30.tar.gz -C /data
```

## Manual installation

```bash
mysqldump -upulsestats -p --single-transaction pulsestats | gzip > pulsestats-$(date +%F).sql.gz
gunzip -c pulsestats-2026-11-30.sql.gz | mysql -upulsestats -p pulsestats
```

and copy `pulsestats_images/uploads/` and `packs/`.

## Moving to another machine

1. On the new machine, install PulseStats ([Docker](docker.md) or [manual](manual.md)) and **stop** it
   (`docker compose stop pulsestats`).
2. On the old machine, stop PulseStats so nothing is written any more, and take a backup as above.
3. Restore it on the new machine, then start PulseStats.
4. Point the game servers at the new address (`sm_pulsestats_host`) and update your DNS. The tokens do not change.
5. Check `PulseStats.WhitelistedIPs` and `WebAPI.TrustedProxies` if the network changed.

## What takes space

| Table | Grows with | Kept |
|---|---|---|
| `pulsestats_events` (the raw event log) | every event | `CleanupTimeDays` days (28) |
| `pulsestats_period_*` | every map, day and week | `PeriodCleanupTimeDays` days (90) after the period ended; the periods and their awards stay |
| the stats, players and sessions | players | always |

Lower those two settings to keep the database small. Events marked *dont_save* in a pack (hits, chat...) are never
written to the log at all.
