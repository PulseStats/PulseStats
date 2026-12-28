# Updating

## From the website

**Settings → Version** shows the version running and the latest [release](https://github.com/PulseStats/PulseStats/releases).
When a newer one is out, an administrator (`*`) clicks **Update**: the daemon downloads the release, installs it in
`updates/<version>/` next to the installation and restarts itself; the page reloads when it is back.

- Nothing you own is overwritten: the database (its migrations are applied on start, as always), the uploaded
  pictures, the GeoIP file, the game packs loaded on your servers and the packs made on the website (`packs/`)
  stay as they are. The shipped packs (`games/`) are those of the version that runs, and so are the shipped
  pictures (`pulsestats_images/`: flags, hit groups, every game's weapons and maps): the release's are served
  first, your installation's folder behind them, which is where the uploads stay.
- The daemon must be restarted by a service manager when it exits: Docker (`restart: unless-stopped`) and the
  systemd unit of the [manual installation](manual.md) (`Restart=on-failure`, the daemon exits with 75) do.
- Docker keeps `updates/` in its own volume, so a recreated container still runs the update. A newer image (or a
  `git pull` of a newer version) wins over an older update; deleting `updates/<version>/` goes back to the
  installed version.
- A release that does not manage to start three times in a row is given up: the version that ran before runs again,
  and the log says so. Installing it again from the website gives it another try. The database keeps the migrations
  it had time to apply. A database that is not reachable does not count, and neither does a release that has
  already run once.
- A manual installation needs `updates/` writable by the daemon's user. A panel you serve from your own web server
  instead of `WebAPI.PanelPath` is not updated: rebuild it.
- Then update the [plugins](#the-plugins): each release has them compiled, one zip per game
  (`pulsestats-plugins-<game>.zip`, see [Install for your game](../game-servers/install-by-game.md)) and all of them in
  `pulsestats-plugins-<version>.zip`.

!!! tip "Back up first"
    A migration cannot be undone. Take a [backup](backup.md) before updating.

The daemon, the website and the plugins share one version number (the footer, `/api/health`, `sm plugins list`).

## Docker

```bash
cd pulsestats
bash install.sh         # or: docker compose pull pulsestats && docker compose up -d
```

The installer keeps your `.env`, downloads the last release and restarts the containers. In a clone of the repository,
`git pull` first: the compose files may have changed too. On start the daemon applies the
new database migrations itself (`migrations/`, each one once, recorded in `pulsestats_schema_migrations`).

!!! warning "Running your own changes"
    Without `--build`, the installer runs the last release, not the code in the folder: your own changes, or a branch
    you follow, are replaced. Run `./install.sh --build` (`.\install.ps1 -Build` on Windows) once, see
    [Build the image yourself](docker.md#build-the-image-yourself).

Coming from 1.3.2 or older, where the installer built the image on your machine:

- It now downloads the last release. If you changed the code, or follow a branch, use `./install.sh --build` once: it
  [keeps building](docker.md#build-the-image-yourself) from then on.
- MySQL no longer writes its binary log, and leaves the old files where they are (up to 30 days of them). Once the new
  version runs, delete them to get the space back. They hold nothing PulseStats needs, unless you set up a replica
  yourself:

    ```bash
    docker compose exec db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -Ne "SELECT @@log_bin" | grep -qx 0 && rm -f /var/lib/mysql/binlog.*'
    ```

Coming from 1.0.0 or older, the compose files changed in ways the next `up` applies by itself:

- The compose network now has a fixed subnet (`172.30.27.0/24`, `PULSESTATS_SUBNET`), so Compose recreates it. An
  older Compose that refuses instead: `docker compose down` then `docker compose up -d` (no `-v`: the volumes
  stay). That subnet taken on your network: see [Which client IP](reverse-proxy.md#which-client-ip-the-website-sees).
- `X-Forwarded-For` is believed from `127.0.0.1` and that network's gateway only, no longer from every private
  range. A reverse proxy on another machine or in another container: put its address in
  `PULSESTATS_TRUSTED_PROXIES` in `.env`. Without a reverse proxy, set `PULSESTATS_TRUSTED_PROXIES='["127.0.0.1"]'`.
- The session cookie is `Secure` by itself behind an HTTPS proxy that sends `X-Forwarded-Proto`.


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

For example, the zombie packs (`css_zombie`, `css_ze`) used to leave the **round** period without a map: their
rounds are now scoped to the map they are played on and nested under it, like every other pack's. Loading the pack
again gives a server the new round (or set the Round period's scope role to `map` and its level to 5 under
**Periods**). Loading it again also gives your weapons, teams, hit groups and maps their
[rankings](../website/index.md#rankings-on-an-entitys-page), and it never undoes the rankings you changed yourself.
The release notes say when a pack changed in a way the plugins depend on.

### Packs made on the website before `packs/`

Up to 1.0.0 the **Game packs** page wrote into `games/`, the code's own folder: in Docker that is inside the image,
so a pack made or edited there was lost when the container was recreated, and after an update from the website it was
written into `updates/<version>/games/`, which a later update deletes. Since then the page writes to `packs/` (a
volume, `pulsestats_packs`, in Docker) and never to `games/`. Nothing is moved for you, so copy your own packs
**before** you upgrade (the shipped ones are `css_default.json`, `css_zombie.json`, `css_ze.json`... as listed in
the [release](https://github.com/PulseStats/PulseStats/tree/main/games)):

```bash
# Docker, before recreating the container: the packs of the image, and of an update installed from the website
mkdir -p old-packs
docker compose cp pulsestats:/app/games old-packs/games
docker compose cp pulsestats:/app/updates old-packs/updates     # updates/<version>/games/ if you used Update
```

After the upgrade, put the files you made (not the shipped ones) into the new folder; the page lists them at once:

```bash
docker compose cp old-packs/games/my_pack.json pulsestats:/app/packs/
```

A manual installation: move your own files from `games/` (and `updates/<version>/games/`) to `packs/` next to the
installation. A file left in `games/` still works, but the page lists it as shipped and cannot delete it.

## Stopping and removing

```bash
docker compose down        # stop; the data stays in the Docker volumes
docker compose down -v     # stop and DELETE the database and the uploaded pictures
```
