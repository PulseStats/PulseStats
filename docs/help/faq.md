# FAQ

## Installing

### Do I need Docker?

No, but it is the easiest way: one command installs MySQL, the daemon and the website and keeps them running. Without
Docker, follow the [manual installation](../install/manual.md): Python, MySQL and a systemd service.

### Can everything run in one single container, MySQL included?

The image holds **the daemon, the web API and the website** together. MySQL stays in its own container on purpose:
the database is where your data lives, and keeping it separate means you can upgrade, restart or rebuild PulseStats
without touching it, back it up with the standard tools, or swap in a MySQL you already run. `docker compose` starts
both with one command, so for you it is the same as one container.

### Can I run PulseStats on the same machine as my game servers?

Yes. The daemon is light next to a game server; MySQL is what takes the most memory. Whitelist Docker's network, see
[below](#the-game-server-is-on-the-same-machine-as-pulsestats-what-do-i-whitelist).

### Which games are supported?

Every Source game HLstatsX:CE supports: Counter-Strike: Source (classic, zombie mods, Zombie Escape), CS:GO, Team
Fortress 2, Left 4 Dead 1 and 2, Day of Defeat: Source, Half-Life 2: Deathmatch and Capture the Flag, Insurgency
(the mod), Nuclear Dawn, Zombie Panic! Source, Age of Chivalry, NeoTokyo, CSPromod, Fistful of Frags, Fortress
Forever, The Hidden, Battle Grounds 2, Stargate: The Last Stand, Dystopia, Pirates, Vikings and Knights II, GoldenEye: Source and Dino D-Day. Any other Source game works with
`pulsestats_source` and `source_default.json`. Which plugin and pack each takes: [Install for your game](../game-servers/install-by-game.md);
what each counts: [Supported games](../game-servers/games.md). GoldSrc games (CS 1.6...) cannot run SourceMod. CS2 is
not supported yet.

### Can one PulseStats serve several game servers?

Yes, as many as you want, of one or several games. Each server has its own token, its own definitions and its own
stats; the website lists them all.

### Where do I get the plugins (`.smx`)?

They will be attached to each release on GitHub. Until the first release, compile them yourself:
[Building the plugins](../contributing/building-plugins.md).

## Connecting game servers

### The game server is on the same machine as PulseStats. What do I whitelist?

With Docker, a connection from the same machine reaches the container through Docker's network, not from
`127.0.0.1`: the daemon sees the gateway of that network, an address like `172.18.0.1`. Whitelist **that one
address**, not Docker's whole private range. The daemon's log says which address it refused:

```bash
docker compose logs pulsestats | grep -i whitelist          # Blocked 172.18.0.1 (not whitelisted)
docker network inspect pulsestats_default --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'   # the same, on Linux
```

```json
["172.18.0.1"]
```

Then `docker compose restart pulsestats`. On Docker Desktop for Windows or macOS the address is in
`192.168.65.0/24`: whitelist the one the log shows. If the network is created again (`docker compose down`), the
address can change, and the log says so.

Why not `172.16.0.0/12`: it is every Docker network of the machine, and Docker can hand the container connections
from **other machines** from that same gateway address (clients over IPv6, Docker Desktop, rootless Docker), so a
range lets them past the whitelist. Even one address does in those setups: keep port `27132` closed to everything
but your game servers in the firewall (see [Network and firewall](../reference/network.md)). The token still
protects the connection.

### I lost a server's token.

It cannot be shown again (only its fingerprint is stored). Open the server's **Configuration** page and click **New
token**, then put the new one in `sm_pulsestats_token` on the game server and run `sm_pulsestats_reconnect`.

### What happens if PulseStats is down while people are playing?

Nothing is lost for a while: `pulsestats_core` keeps up to `sm_pulsestats_queue_size` events (5000) and sends them
when the daemon is back. If more pile up than that, the oldest ones are dropped (the plugin logs it once).

### Do I have to restart the daemon after adding a server?

Not when you add it on the website: it is loaded at once. A server added with SQL needs a restart.

## Stats

### Nothing is counted while few people are online.

That is `ServerConfig_Default.MinPlayers` (or the server's own `MinPlayers`): no stats are counted while fewer
players than that are on the server. By default only the humans who are playing count towards it: an AFK player, a
spectator or a bot does not (`MinPlayersActive`, `MinPlayersBot`). Every round start says so in the chat while it
holds, and `sm_pulsestats_status` says whether stats are counted right now. Set it to `0` to always count. See [What the plugins know about MinPlayers](../reference/protocol.md#what-the-plugins-know-about-minplayers).

### Bots do not get stats.

By default bots are ignored. Turn on `ServerConfig_Default.IncludeBotsPlayers` (bots get stats) and
`ServerConfig_Default.IncludeBotsInvoled` (events where a bot takes part are counted). Both apply live.

### How do I change how many points a kill is worth?

Most numbers are **server config values** the rules read, e.g. `css_zescape.zombie_kill_skill_points`: change them on
the server's **Configuration** page. For anything else, edit the stat's rule on **Entity types**. See
[Rules and expressions](../guides/rules.md).

### How do I reset the stats?

To start a new season, use a **schedule** with the `reset_stats` action (see [Schedules](../guides/schedules.md)), or a
[period](../guides/periods-and-awards.md) (a week, a month) if you want rankings that restart on their own while the
all-time ones stay. To wipe everything, stop PulseStats and drop the database
(`docker compose down -v` deletes it all).

### Where are the players' IPs, and who can see them?

They are stored with each session for moderation, and only roles with `players.view_sensitive` see them.
Players can hide their profile or rank with `!ps_settings`.

## The website

### How do I show the players' country and flag?

PulseStats looks the country up from the player's IP with a MaxMind GeoLite2 database, which you download yourself
(its licence does not let us ship it):

1. Create a free account at [MaxMind](https://www.maxmind.com/en/geolite2/signup) and download **GeoLite2 Country**
   (`GeoLite2-Country.mmdb`).
2. Docker: put it in the `geoip/` folder of your PulseStats checkout. Manual install: anywhere the daemon can read.
3. **Settings → `GeoIP2DatabasePath`** = `/app/geoip/GeoLite2-Country.mmdb` (Docker) or the file's path.
4. `docker compose restart pulsestats`. Players get their country on their next connection.

The flags themselves ship with PulseStats.

### How do I show the players' Steam avatars?

Get a [Steam Web API key](https://steamcommunity.com/dev/apikey) and paste it in **Settings → `Steam.WebAPIKey`**.
It applies at once: each player gets their Steam picture the next time they connect. Without a key nobody contacts
Steam and players keep their initials.

### I forgot the admin password.

If you can still sign in with another administrator, change it on **Panel users**. Otherwise, reset it in MySQL by
deleting the users so the daemon creates `admin` again on its next start:

```bash
# set a new password in .env first: PULSESTATS_WEB_ADMIN_PASSWORD=...
docker compose exec db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" pulsestats -e "DELETE FROM pulsestats_web_users;"'
docker compose up -d --force-recreate pulsestats
```

This removes every website account and its sessions (not the stats, and the audit log stays). Recreate the
other accounts afterwards.

### Can I make the whole website private?

Yes: set **Settings → `WebAPI.AnonymousRole`** to an empty value and restart. Every page then needs a login.

### Can I use my own domain and HTTPS?

Yes, with a reverse proxy: [HTTPS and a domain](../install/reverse-proxy.md).

### Can I build my own website on top of PulseStats?

Yes. Everything the website shows comes from the web API, documented at `/docs` on your PulseStats and in the
[Web API reference](../reference/web-api.md).

## Operating it

### How do I upgrade?

Run the installer again (`bash install.sh`). See [Upgrading](../install/upgrading.md).

### How big will the database get?

Mostly the raw event log, kept `CleanupTimeDays` (28) days, and the period history, kept `PeriodCleanupTimeDays`
(90). See [Backups → What takes space](../install/backup.md#what-takes-space).

### Where are the logs?

`docker compose logs pulsestats` (Docker) or `journalctl -u pulsestats` (systemd). `Logging.level` = `DEBUG` shows
much more; `Logging.output` can be a file path.
