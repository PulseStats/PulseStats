# Troubleshooting

Start with the logs: `docker compose logs --tail 100 pulsestats` (Docker) or `journalctl -u pulsestats -n 100`.
`Logging.level` = `DEBUG` in **Settings** (then restart) shows much more.

## The installer or `docker compose up` fails

| Message | Fix |
|---|---|
| `docker: command not found` | Install Docker: `curl -fsSL https://get.docker.com \| sh`. |
| `permission denied while trying to connect to the Docker daemon socket` | `sudo usermod -aG docker $USER`, log out and in again (or use `sudo`). |
| `set PULSESTATS_DB_PASSWORD in .env` | `.env` is missing or incomplete: run `./install.sh`, or `cp .env.example .env` and fill it. |
| `Bind for 0.0.0.0:8080 failed: port is already allocated` | Something else uses the port: change `PULSESTATS_WEB_PORT` (or `PULSESTATS_PORT`) in `.env`, then `docker compose up -d`. |
| `npm ci` fails during the build | Only with `--build`. Usually memory: building the website needs about 1 GB. Run the released image instead (remove `PULSESTATS_IMAGE` from `.env`), or add swap. |
| `db` stays *unhealthy* | `docker compose logs db`. A changed `MYSQL_ROOT_PASSWORD` does not apply to an existing database: MySQL keeps the password it was created with. |

## The website does not open

1. `docker compose ps`: is `pulsestats` **Up (healthy)**? If it restarts in a loop, read its logs.
2. From the machine itself: `curl http://127.0.0.1:8080/api/health`. If that works but not from outside: a firewall,
   or `PULSESTATS_WEB_BIND=127.0.0.1` in `.env`.
3. `Can't connect to MySQL server` in the logs: the database is not reachable, see
   [Docker with your own MySQL](../install/docker-external-mysql.md#mysql-on-the-same-machine).
4. `Access denied for user 'pulsestats'`: the password in `.env` does not match the database's. With the bundled
   MySQL, the password is set when the database is **created**: changing `.env` later does not change it.
5. The page shows JSON (`"name": "PulseStats Web API"`) instead of the website: the website files are not there.
   With Docker, run the installer again. Manual install: `npm run build` in `web/` and set
   `WebAPI.PanelPath`.

## I cannot sign in

- The first password is `PULSESTATS_WEB_ADMIN_PASSWORD` from `.env`. If it was empty, the generated one is in a file:
  `docker compose exec pulsestats cat /app/updates/admin-password.txt` (`updates/admin-password.txt` of a manual
  installation; the log line `administrator 'admin' created` names it).
- Changing `PULSESTATS_WEB_ADMIN_PASSWORD` later does nothing: it is only used when the website has no user. See
  [I forgot the admin password](faq.md#i-forgot-the-admin-password).
- Signed in, but every click signs you out: you set `WebAPI.SessionCookieSecure` to `true` while using plain
  HTTP. Use HTTPS, or set it back to `false`.
- Refused after several tries: the login throttle (`WebAPI.MaxLoginAttemptsPerMinute`). Wait a minute, or sign in from
  another address: someone else guessing at your username does not lock you out. Behind a proxy, make
  sure it is in `WebAPI.TrustedProxies`, or every visitor shares the proxy's address.

## The game server does not connect

Go through these in order. `sm_pulsestats_status` on the game server and the daemon's logs tell you where it stops.

1. **The plugins are loaded.** `sm plugins list` shows `pulsestats_core`. If it failed, `sm exts list` must show the
   **socket** extension.
2. **The address.** `sm_pulsestats_host` is the PulseStats machine's IP as the game server sees it, and
   `sm_pulsestats_port` the published port (`27132`). Not `127.0.0.1` unless both run on the same machine.
3. **The port is open.** From the game server machine: `nc -vz <pulsestats-ip> 27132` (or
   `Test-NetConnection <ip> -Port 27132` on Windows). If it fails, open the firewall.
4. **The whitelist.** The daemon logs `Blocked 203.0.113.10 (not whitelisted)`: add exactly that address to
   `PulseStats.WhitelistedIPs` and **restart** the daemon.
5. **The token.** A wrong token is refused and the plugin waits 60 seconds before trying again. Copy it again, or
   create a **New token** on the server's Configuration page. After 5 wrong tokens in a minute from one IP, its short
   tokens (written by hand, under 32 characters) are refused for a minute; a token the website made still works.
   A disabled server is refused with "This server is disabled."
6. **Reconnect.** `sm_pulsestats_reconnect` after any change.

When it works, the logs say `Server <name> (...) authenticated successfully.` and `sm_pulsestats_status` says
`ready`.

## Connected, but no stats

- **No game pack.** A server without a pack knows only the built-in types: open the server, **Load a pack**.
- **The wrong plugin for the pack.** Each game has one plugin and one pack:
  [Install for your game](../game-servers/install-by-game.md) lists them. An event the server's pack does not declare is not counted.
- **MinPlayers.** `sm_pulsestats_status` shows whether stats are counted. Fewer players than `MinPlayers`: nothing is
  counted (on purpose). Testing alone? Set it to `0`.
- **Bots.** Bots and events involving bots are ignored unless `IncludeBotsPlayers` / `IncludeBotsInvoled` are on.
- **One player is missing.** Steam may not have validated them: `sm_pulsestats_status` does not list them, or
  marks how they are counted. What happens to them is the server's `UnvalidatedPlayers`
  ([Players Steam has not validated](../game-servers/configuration.md#players-steam-has-not-validated)); with the
  default, a player whose address is shared or new is ignored until Steam validates them or they reconnect.
- **The server is disabled** (`Disable` in its configuration, or *Disabled* on the server).
- **Not written yet.** The website reads live data, but some pages read the database, which is written every
  `PulseStats.FlushIntervalSeconds` (5 s).

## Players have no country or flag

`GeoIP2DatabasePath` must point at a GeoLite2 **Country** database the daemon can read (`/app/geoip/...` with Docker),
followed by a restart. A player gets a country when they connect. Players on a LAN address have none. See
[the FAQ](faq.md#how-do-i-show-the-players-country-and-flag).

## Asking for help

Open an issue with: what you did, what you expected, what happened, the PulseStats version (bottom of the website,
or `/api/health`), and the relevant log lines (remove tokens and passwords).
