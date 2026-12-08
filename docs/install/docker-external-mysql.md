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
`'%'` lets that password in from anywhere: name the address PulseStats connects from instead. A MySQL on another
machine sees the Docker host's own IP (`'pulsestats'@'192.0.2.20'`); a MySQL on the same machine sees the compose
network, see [MySQL on the same machine](#mysql-on-the-same-machine). An existing user is narrowed with
`RENAME USER 'pulsestats'@'%' TO 'pulsestats'@'<address>';`. Either way, port 3306 is never open to the internet.

## 2. Configure

```bash
mkdir pulsestats && cd pulsestats
curl -fsSLO https://raw.githubusercontent.com/PulseStats/PulseStats/main/install.sh
curl -fsSL https://raw.githubusercontent.com/PulseStats/PulseStats/main/.env.example -o .env
chmod 600 .env
```

In `.env`:

| Variable | Set it to |
|---|---|
| `COMPOSE_FILE` | `docker-compose.external-db.yml` (remove the `#` in front of it): every `docker compose` command then uses that file |
| `PULSESTATS_DB_HOST` | your MySQL's host name or IP. **Not `127.0.0.1`**: inside the container that is the container itself. For a MySQL on the same machine use `host.docker.internal` (the default). |
| `PULSESTATS_DB_PORT` | `3306` unless you changed it |
| `PULSESTATS_DB_NAME`, `PULSESTATS_DB_USER`, `PULSESTATS_DB_PASSWORD` | what you created above |
| `PULSESTATS_WEB_ADMIN_PASSWORD` | the password of the website's first `admin` |

`MYSQL_ROOT_PASSWORD` and `PULSESTATS_DB_BUFFER_POOL` are not used by this file.

## 3. Start

```bash
bash install.sh
docker compose logs -f
```

## MySQL on the same machine

A MySQL installed on the Docker host usually listens on `127.0.0.1` only, which the container cannot reach. Do not
make it listen on every interface (`0.0.0.0`): it holds the players' IPs and the website's password hashes, and one
missing firewall rule puts it on the internet. Add the Docker bridge, and only that.

1. **Listen on this machine and the Docker bridge.** `host.docker.internal` is the address of `docker0` on Linux
   (`ip -4 addr show docker0`, usually `172.17.0.1`). In `mysqld.cnf` (`/etc/mysql/mysql.conf.d/`):

    ```ini
    [mysqld]
    # this machine and the Docker bridge, nothing else (a list needs MySQL 8.0.13+ or MariaDB 10.11+)
    bind-address = 127.0.0.1,172.17.0.1
    ```

    then `sudo systemctl restart mysql` and check with `sudo ss -ltnp | grep 3306`: only those two addresses. An
    older MariaDB takes one address: `bind-address = 172.17.0.1` (local tools then use the socket, `localhost`).

2. **`docker0` exists only while Docker runs.** If MySQL fails to start at boot because it cannot bind
   `172.17.0.1`, start it after Docker: `sudo systemctl edit mysql`, and add

    ```ini
    [Unit]
    After=docker.service
    ```

3. **Let the user in from the compose network only.** `docker-compose.external-db.yml` gives its network a fixed
   subnet, `172.30.27.0/24` (`PULSESTATS_SUBNET` in `.env`), and a connection from the container to the host
   comes from the container's own address in it:

    ```sql
    CREATE USER 'pulsestats'@'172.30.27.%' IDENTIFIED BY 'a-long-random-password';
    GRANT ALL PRIVILEGES ON pulsestats.* TO 'pulsestats'@'172.30.27.%';
    -- or, for the user created above: RENAME USER 'pulsestats'@'%' TO 'pulsestats'@'172.30.27.%';
    ```

4. **The firewall.** Nothing is opened to the internet. With `ufw` enabled, its default `deny incoming` also stops
   the container: allow that network, and only to that address:

    ```bash
    sudo ufw allow from 172.30.27.0/24 to 172.17.0.1 port 3306 proto tcp
    ```

5. Keep `PULSESTATS_DB_HOST=host.docker.internal`.

The error `Can't connect to MySQL server on 'host.docker.internal'` in the logs means step 1, 2 or 4 is missing;
`Access denied for user 'pulsestats'@'172.30.27.2'` means step 3 (the address MySQL saw is in the message).

This is the Linux recipe. With Docker Desktop (Windows, macOS), `host.docker.internal` is Docker Desktop's own
address and MySQL may see the connections come from somewhere else: look at the `Access denied` message, or at
`SELECT user, host FROM information_schema.processlist` once it works, before narrowing the user to that address.
