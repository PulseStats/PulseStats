# Docker with your own MySQL

Use this when MySQL 8 (or MariaDB 10.6+) already runs somewhere and you want PulseStats to use it. Only the
PulseStats container is started (`docker-compose.external-db.yml`).

## 1. Create the database and its user

On your MySQL server:

```sql
CREATE DATABASE pulsestats CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'pulsestats'@'%' IDENTIFIED BY 'a-long-random-password';
GRANT ALL PRIVILEGES ON pulsestats.* TO 'pulsestats'@'%';
```

The user needs to create and alter tables: the daemon creates its schema and applies migrations itself on start.
Replace `'%'` by the address PulseStats connects from if you want to be stricter.

## 2. Configure

```bash
git clone https://github.com/Dolly132/PulseStats-Dev.git pulsestats
cd pulsestats
cp .env.example .env
```

In `.env`:

| Variable | Set it to |
|---|---|
| `PULSESTATS_DB_HOST` | your MySQL's host name or IP. **Not `127.0.0.1`**: inside the container that is the container itself. For a MySQL on the same machine use `host.docker.internal` (the default). |
| `PULSESTATS_DB_PORT` | `3306` unless you changed it |
| `PULSESTATS_DB_NAME`, `PULSESTATS_DB_USER`, `PULSESTATS_DB_PASSWORD` | what you created above |
| `PULSESTATS_WEB_ADMIN_PASSWORD` | the password of the website's first `admin` |

`MYSQL_ROOT_PASSWORD` is not used by this file.

## 3. Start

```bash
docker compose -f docker-compose.external-db.yml up -d --build
docker compose -f docker-compose.external-db.yml logs -f
```

!!! tip
    Typing `-f docker-compose.external-db.yml` every time gets old: put `COMPOSE_FILE=docker-compose.external-db.yml`
    in `.env`, and every `docker compose ...` command uses it.

## MySQL on the same machine

A MySQL installed on the Docker host usually listens on `127.0.0.1` only, which the container cannot reach.

1. Make it listen on the Docker bridge too: in `mysqld.cnf`, `bind-address = 0.0.0.0` (and firewall port 3306
   from the internet), then restart MySQL.
2. Make sure the user is allowed from Docker's network: `'pulsestats'@'172.%'` or `'pulsestats'@'%'`.
3. Keep `PULSESTATS_DB_HOST=host.docker.internal`.

The error `Can't connect to MySQL server on 'host.docker.internal'` in the logs means one of these is missing.
