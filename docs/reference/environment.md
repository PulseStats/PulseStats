# Environment variables

The daemon has no configuration file. The environment gives it what it needs **before** it can reach the database;
everything else is a setting in the database ([Settings reference](settings.md)).

A `.env` file at the root of the checkout is read too (Docker Compose reads its own `.env` and passes the values
to the container).

## The database and the first start

| Variable | Default | |
|---|---|---|
| `PULSESTATS_DB_HOST` | `127.0.0.1` | MySQL host. In Docker: `db` (the bundled MySQL) or `host.docker.internal`. |
| `PULSESTATS_DB_PORT` | `3306` | |
| `PULSESTATS_DB_USER` | `pulsestats` | |
| `PULSESTATS_DB_PASSWORD` | empty | |
| `PULSESTATS_DB_NAME` | `pulsestats` | |
| `PULSESTATS_DB_POOL_SIZE` | `5` | MySQL connections of the daemon (the website has its own pool: `WebAPI.DatabasePoolSize`). |
| `PULSESTATS_WEB_ADMIN_PASSWORD` | empty | Password of the first website administrator, created when there is no user yet. Empty: generated and written to `PULSESTATS_WEB_ADMIN_PASSWORD_FILE` (never to the log nor to stderr, which Docker keeps as its log). |
| `PULSESTATS_WEB_ADMIN_PASSWORD_FILE` | `updates/admin-password.txt` | Where a generated first password is written, readable by the daemon's user only (`/app/updates/admin-password.txt` in Docker, a volume). Delete it once the password is changed. Only when it cannot be written is the password printed once on stderr. |
| `PULSESTATS_LOG_LEVEL` | `INFO` | Log level until the `Logging.*` settings are read. |
| `PULSESTATS_SCHEMA` | `schema.sql` | Path of the schema file. Set by the Docker image. |
| `PULSESTATS_MIGRATIONS` | `migrations/` | Path of the migrations folder. Set by the Docker image. |
| `PULSESTATS_PACKS_DIR` | `packs/` next to the installation | Where the game packs made or edited on the website are written (`/app/packs`, a volume, in Docker). The shipped packs stay in `games/`. |

## Forcing a setting: `PULSESTATS__Section__key`

Any database setting can be forced from the environment: replace the dots by double underscores and prefix
`PULSESTATS__`. The environment **wins over the database**, and the Settings page shows the row as overridden.

```bash
PULSESTATS__PulseStats__port=27133
PULSESTATS__PulseStats__WhitelistedIPs='["203.0.113.0/24"]'
PULSESTATS__WebAPI__SessionCookieSecure=true
PULSESTATS__Steam__WebAPIKey=ABCDEF0123456789
```

Values are read as JSON when they parse as JSON (numbers, `true`/`false`, lists, `"quoted strings"`), otherwise as
plain text. Names are matched case-insensitively (Windows upper-cases environment variables).

### What the Docker image and the compose files set

| Variable | Value | Why |
|---|---|---|
| `PULSESTATS__PulseStats__host` | `0.0.0.0` | Accept game servers from outside the container. |
| `PULSESTATS__WebAPI__host` | `0.0.0.0` | Serve the website outside the container. |
| `PULSESTATS__WebAPI__PanelPath` | `/app/web/dist` | The built website inside the image. |
| `PULSESTATS__WebAPI__TrustedProxies` | `PULSESTATS_TRUSTED_PROXIES`, else `["127.0.0.1", "172.30.27.1"]` | A reverse proxy on the host reaches the container from the gateway of the compose network (a fixed subnet, `PULSESTATS_SUBNET`). |

## Docker Compose only

These are read by `docker-compose.yml` / `docker-compose.external-db.yml`, not by the daemon:
`MYSQL_ROOT_PASSWORD`, `PULSESTATS_PORT`, `PULSESTATS_WEB_PORT`, `PULSESTATS_WEB_BIND`, `PULSESTATS_TRUSTED_PROXIES`,
`PULSESTATS_SUBNET`, `PULSESTATS_IMAGE`, `PULSESTATS_DB_BUFFER_POOL`, `TZ`.
See [Docker](../install/docker.md#the-env-file).
