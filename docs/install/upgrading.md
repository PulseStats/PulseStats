# Upgrading

## Docker

```bash
cd pulsestats
git pull
./install.sh            # or: docker compose up -d --build
```

The installer keeps your `.env`, rebuilds the image and restarts the containers. On start the daemon applies the
new database migrations itself (`migrations/`, each one once, recorded in `pulsestats_schema_migrations`).

With a prebuilt image (`PULSESTATS_IMAGE`): `docker compose pull && docker compose up -d`.

!!! tip "Back up first"
    A migration cannot be undone. Take a [backup](backup.md) before upgrading, it is one command.

## Manual installation

```bash
cd /opt/pulsestats/app
git pull
.venv/bin/pip install -r requirements.txt
(cd web && npm ci && npm run build)
sudo systemctl restart pulsestats
```

## The plugins

Update the `.smx` files on the game servers together with the daemon: the two check a protocol version when they
connect, and the plugins and the game packs change together. Change the map after copying them.

## The game packs

Upgrading does **not** change the definitions of your servers: what a pack loaded is a copy you may have edited. To
get a newer version of a pack, open the server and **Load a pack** again (see [Game packs](../guides/game-packs.md)).
The release notes say when a pack changed in a way the plugins depend on.

## Stopping and removing

```bash
docker compose down        # stop; the data stays in the Docker volumes
docker compose down -v     # stop and DELETE the database and the uploaded pictures
```
