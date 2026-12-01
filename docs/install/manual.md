# Without Docker

This runs the daemon directly with Python, as a systemd service, and lets it serve the website too.

## Requirements

- **Python 3**, a recent version (no specific one is required; the tests run on 3.13), with `venv`
- **MySQL 8** or **MariaDB 10.6+**
- **Node.js 22** (only to build the website; not needed at runtime)
- git

On Debian / Ubuntu:

```bash
sudo apt install python3 python3-venv git mysql-server
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo bash - && sudo apt install nodejs
```

## 1. The database

```bash
sudo mysql
```

```sql
CREATE DATABASE pulsestats CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'pulsestats'@'localhost' IDENTIFIED BY 'a-long-random-password';
GRANT ALL PRIVILEGES ON pulsestats.* TO 'pulsestats'@'localhost';
```

## 2. The code and its dependencies

```bash
sudo useradd --system --create-home --home-dir /opt/pulsestats pulsestats
sudo -u pulsestats -H bash
cd /opt/pulsestats
git clone https://github.com/PulseStats/PulseStats.git app
cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 3. The website

```bash
cd web
npm ci
npm run build          # writes web/dist/
cd ..
```

## 4. Configuration

The daemon reads the `.env` file at the root of the checkout. Create `/opt/pulsestats/app/.env`:

```bash
PULSESTATS_DB_HOST=127.0.0.1
PULSESTATS_DB_USER=pulsestats
PULSESTATS_DB_PASSWORD=a-long-random-password
PULSESTATS_DB_NAME=pulsestats
PULSESTATS_WEB_ADMIN_PASSWORD=the-first-admin-password
# serve the built website from the daemon's own web port (default 5000)
PULSESTATS__WebAPI__PanelPath=web/dist
# listen for game servers on every interface (the default is 127.0.0.1)
PULSESTATS__PulseStats__host=0.0.0.0
```

`chmod 600 .env`: it holds passwords.

## 5. Try it

```bash
.venv/bin/python -m pulsestats
```

You should see the tables being created, then `Web API listening on http://127.0.0.1:5000`. Open
`http://127.0.0.1:5000` from that machine (or through an SSH tunnel) and sign in as `admin`. Stop it with Ctrl+C.

The website listens on `127.0.0.1` on purpose: put [a reverse proxy with HTTPS](reverse-proxy.md) in front. To
reach it directly instead, add `PULSESTATS__WebAPI__host=0.0.0.0` to `.env`.

## 6. Run it as a service

`/etc/systemd/system/pulsestats.service`:

```ini
[Unit]
Description=PulseStats daemon and website
After=network-online.target mysql.service
Wants=network-online.target

[Service]
User=pulsestats
WorkingDirectory=/opt/pulsestats/app
ExecStart=/opt/pulsestats/app/.venv/bin/python -m pulsestats
Restart=on-failure
RestartSec=5
# the daemon writes what is in memory on shutdown: give it time
TimeoutStopSec=30
KillSignal=SIGTERM

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pulsestats
journalctl -u pulsestats -f
```

## Upgrading

```bash
sudo -u pulsestats -H bash -c 'cd /opt/pulsestats/app && git pull && .venv/bin/pip install -r requirements.txt && cd web && npm ci && npm run build'
sudo systemctl restart pulsestats
```

Migrations are applied by the daemon itself when it starts. See [Upgrading](upgrading.md).

## Without the built-in website server

`WebAPI.PanelPath` is optional. You can serve `web/dist` with nginx and forward `/api/` to the daemon instead;
the configuration is in [HTTPS and a domain](reverse-proxy.md#nginx-serving-the-website-files-itself).
