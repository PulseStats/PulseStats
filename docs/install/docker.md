# Docker (recommended)

The repository ships everything to run PulseStats with Docker:

| File | What it is |
|---|---|
| `Dockerfile` | **One image with everything**: the daemon, its web API and the website, served together. |
| `docker-compose.yml` | MySQL + PulseStats. The default: `docker compose up` uses it. |
| `docker-compose.external-db.yml` | PulseStats alone, for [a MySQL you already have](docker-external-mysql.md). |
| `install.sh` / `install.ps1` | Writes `.env` with random passwords, builds, starts and waits until it is up. |
| `.env.example` | Every variable the compose files read, with comments. |

## Install

```bash
git clone https://github.com/PulseStats/PulseStats.git pulsestats
cd pulsestats
./install.sh
```

The installer is described in the [Quick start](../getting-started/quick-start.md). Its options:

| Option | |
|---|---|
| `--yes`, `-y` | Do not ask anything: use the defaults (or the other options). |
| `--web-port 8080` | The port the website is published on. |
| `--game-port 27132` | The port the game servers connect to. |
| `--local-only` | Publish the website on `127.0.0.1` only (a reverse proxy on this machine serves it). |

You can run it again at any time: an existing `.env` is kept, the image is rebuilt and the containers restarted.

## Install by hand

If you prefer to see every step:

```bash
cp .env.example .env
nano .env                         # set PULSESTATS_DB_PASSWORD, MYSQL_ROOT_PASSWORD and PULSESTATS_WEB_ADMIN_PASSWORD
docker compose up -d --build
docker compose logs -f pulsestats # wait for "Web API listening on http://0.0.0.0:5000"
```

Use long random passwords (`openssl rand -base64 18`). Avoid `$`, quotes and `#` in them: `.env` is not a shell file.

## What is running

```text
$ docker compose ps
NAME                    SERVICE      STATUS                   PORTS
pulsestats-db-1         db           Up (healthy)             3306/tcp, 33060/tcp
pulsestats-pulsestats-1 pulsestats   Up (healthy)             0.0.0.0:8080->5000/tcp, 0.0.0.0:27132->27132/tcp
```

| Container | Ports | Data |
|---|---|---|
| `db` (MySQL 8.4) | none published: only PulseStats reaches it | volume `pulsestats_db` |
| `pulsestats` | `27132` game servers, `8080` → `5000` website and API | volumes `pulsestats_uploads` (pictures uploaded on the website), `pulsestats_packs` (game packs made on the website) and `pulsestats_updates` (updates installed from the website), folder `./geoip` (optional GeoIP database) |

On every start the daemon creates the missing tables, applies the new migrations, inserts the missing settings with
their defaults, and loads the servers. The first start also creates the website's `admin` account.

## The `.env` file

| Variable | Default | |
|---|---|---|
| `PULSESTATS_DB_PASSWORD` | *required* | Password of the MySQL user PulseStats uses. |
| `MYSQL_ROOT_PASSWORD` | *required* | Password of MySQL's `root` (only in its own container). |
| `PULSESTATS_DB_NAME` / `PULSESTATS_DB_USER` | `pulsestats` | The database and its user. |
| `PULSESTATS_WEB_ADMIN_PASSWORD` | empty | Password of the first `admin` account. Empty: one is generated and written to `/app/updates/admin-password.txt` in the container (`docker compose exec pulsestats cat /app/updates/admin-password.txt`; delete it once you changed the password). Only used while the website has no user. |
| `PULSESTATS_WEB_PORT` | `8080` | Port of the website on the host. |
| `PULSESTATS_WEB_BIND` | `0.0.0.0` | `127.0.0.1` to make the website reachable only from this machine (behind a reverse proxy). |
| `PULSESTATS_TRUSTED_PROXIES` | `["127.0.0.1", "172.30.27.1"]` | The peers whose `X-Forwarded-For` is believed (JSON list): this machine and the network's gateway, where a reverse proxy on this machine comes from. `'["127.0.0.1"]'` without a proxy (the installer writes it). See [Which client IP](reverse-proxy.md#which-client-ip-the-website-sees). |
| `PULSESTATS_SUBNET` | `172.30.27.0/24` | The subnet of the compose network. Change it only when it is taken on your network, and `PULSESTATS_TRUSTED_PROXIES` with it. |
| `PULSESTATS_PORT` | `27132` | Port the game servers connect to. |
| `TZ` | `UTC` | Time zone of the log lines. Stats and periods are always stored in UTC. |
| `PULSESTATS_IMAGE` | `pulsestats:local` | The name of the image. Leave it: the installer builds the image from your copy of the code. |

Change a variable, then apply it with `docker compose up -d`.

All other settings are on the website (**Settings**), see the [Settings reference](../reference/settings.md).
Any of them can also be forced from the environment, see [Environment variables](../reference/environment.md).

## Optional extras

- **Country flags**: put a GeoLite2 database in `./geoip`, see
  [the FAQ](../help/faq.md#how-do-i-show-the-players-country-and-flag).
- **Steam pictures**: set `Steam.WebAPIKey`, see
  [the FAQ](../help/faq.md#how-do-i-show-the-players-steam-avatars).
- **HTTPS**: [HTTPS and a domain](reverse-proxy.md).

## Useful commands

```bash
docker compose logs -f pulsestats              # follow the daemon's log
docker compose restart pulsestats              # apply a setting that needs a restart
docker compose exec db mysql -upulsestats -p pulsestats   # a MySQL prompt (password from .env)
docker compose exec pulsestats python tools/import_pack_to_defaults.py --help
docker compose down                            # stop (the data stays in the volumes)
docker compose down -v                         # stop AND DELETE all the data
```
