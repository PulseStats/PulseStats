# Settings

!!! abstract "In short"
    - Every daemon setting, its default and what it does. Edit them on the website's **Settings** page.
    - Settings marked *restart needed* apply after `docker compose restart pulsestats`. The `Steam.*` and `Website.*` ones apply at once.


There is no configuration file.

| Where | What |
|---|---|
| **Environment** (what is needed before the database is reachable) | `PULSESTATS_DB_HOST` (127.0.0.1), `_PORT` (3306), `_USER` (pulsestats), `_PASSWORD`, `_NAME` (pulsestats), `_POOL_SIZE` (5); optional `PULSESTATS_SCHEMA`, `PULSESTATS_MIGRATIONS`, `PULSESTATS_LOG_LEVEL` |
| **Table `pulsestats_settings`** | Everything else. Missing settings are inserted with their default on the first start, so a panel can list and edit them. Read at startup: restart the daemon after a change — except the `Steam.*` and `Website.*` ones, which the running daemon adopts at once (`PUT /api/settings` answers with the keys it took in `applied_now`). |
| **`PULSESTATS__Section__key`** | Forces one setting from the environment (wins over the database). The Docker image sets `PULSESTATS__PulseStats__host=0.0.0.0`. Values are JSON when they parse as JSON: `PULSESTATS__PulseStats__WhitelistedIPs='["10.0.0.0/8"]'`. The name is matched case-insensitively, because Windows upper-cases every variable it passes to a process. |
| **Table `pulsestats_servers_config`** | Values per server, e.g. `css_zescape.human_damage_points`. Rules read them as `config.css_zescape.human_damage_points`. Layers: the [config groups](../guides/config-groups.md) that are on now (`pulsestats_config_groups`) > these rows > `ServerConfig_Default.*` > the game's defaults (`pulsestats_servers_config_defaults`: a pack's `server_config`, written by *Load a pack* or `tools/import_pack_to_defaults.py`) > the defaults a plugin registers. The *Configuration* page says what each key is for: the pack's `server_config_descriptions`, the description a plugin registered, or the daemon's own for a `ServerConfig_Default.*` switch. |

Settings (`pulsestats_settings`):

| Key | Default | |
|---|---|---|
| `PulseStats.host` / `PulseStats.port` | `127.0.0.1` / `27132` | Where the daemon listens. |
| `PulseStats.WhitelistedIPs` | `[]` | IPs or CIDR ranges allowed to connect. Loopback is always allowed. |
| `PulseStats.FlushIntervalSeconds` | `5` | How often memory is written to the database. |
| `PulseStats.MaxMessagesPerSecond` | `500` | Rate limit per game-server connection. A request over it is refused, except an event push, which waits for the next second (its events would be lost otherwise). |
| `PulseStats.IdleTimeoutSeconds` | `120` | A server that sends nothing for this long is disconnected (the plugin pings every third of it). |
| `PulseStats.OfflineGraceSeconds` | `120` | A server that stays disconnected this long has the periods its events opened (map, round, event) closed, ended when it went offline ([Periods and awards](../guides/periods-and-awards.md)). A reconnection sooner keeps them open, and keeps the server's **uptime** (`uptime_seconds` on every server the API answers with): a network blink is not a restart. `0` closes them at the next flush tick, a daemon restart included. |
| `PulseStats.TLS.certfile` / `.keyfile` | empty | TLS for the game-server port (empty = plain TCP). |
| `Logging.level` / `.output` / `.format` / `.datefmt` | `INFO` / console | `output` is `default` (console) or a file path. |
| `CleanupTimeDays` | `28` | Raw events older than this are deleted (0 = keep them), and the main stats' log (`pulsestats_stat_changes`, #363: every entity's main stat, a player's and a weapon's alike) with them. |
| `PeriodCleanupTimeDays` | `90` | The stats, infos and players of periods that ended longer ago than this are deleted (0 = keep them). The periods, their summary and their awards stay. |
| `ScheduleCheckIntervalSeconds` | `300` | How often `pulsestats_schedules` is checked for schedules due to run ([Schedules](../guides/schedules.md#schedules); each schedule's own `interval_hours` decides whether it actually runs). |
| `ServerConfig_Default.Disable` | `false` | Ignore every event of a server. |
| `ServerConfig_Default.MinPlayers` | `0` | No stats while fewer players than this are online (events are still logged and info rules still run). Who is a player here is the two settings below. The game plugins are told about it and stop sending their point events while it holds, and the shipped packs say so in the chat at every round start — see [What the plugins know about MinPlayers](protocol.md#what-the-plugins-know-about-minplayers). |
| `ServerConfig_Default.MinPlayersActive` | `true` | `MinPlayers` counts only the players who are **playing**: somebody AFK or spectating is on the server but is not one of them. `false`: everybody connected counts. |
| `ServerConfig_Default.MinPlayersBot` | `false` | `MinPlayers` counts the bots too. Off, a server filled up with bots still needs `MinPlayers` humans before anything counts, whatever `IncludeBotsPlayers` says. |
| `ServerConfig_Default.MinRoundSeconds` | `120` | A round shorter than this, from its `round_start` to its `round_end`, does not count: the stat rules of its outcome (`MinRoundEvents`) do not run. The round is still logged, its infos and periods follow, and a podium or an MVP sent a moment after a short `round_end` does not count either. A round whose `round_start` the daemon did not see (a restart mid-round) counts. `0` turns it off. |
| `ServerConfig_Default.MinRoundEvents` | `round_end, round_win, round_won, round_lost, round_mvp, cts_win, terrorists_win, round_top_defender, round_top_infector` | The events that are a round's outcome: what a too-short round skips. |
| `ServerConfig_Default.MinRoundAnnounce` | `true` | Say so in the chat, once per short round, with `MinRoundMessage`. |
| `ServerConfig_Default.MinRoundMessage` | `{config.ChatTag} This round lasted {olive}{round.duration}{default}: shorter than {olive}{round.min_duration}{default}, it does not count.` | The announcement. `{round.duration}` / `{round.seconds}` are how long the round lasted, `{round.min_duration}` / `{round.min_seconds}` `MinRoundSeconds`; `{config.<key>}` and the color tags as in any notification. |
| `ServerConfig_Default.IncludeBotsPlayers` | `false` | Create bot player entities and count stats for bots. |
| `ServerConfig_Default.IncludeBotsInvoled` | `false` | Process events when any participant is a bot. |
| `ServerConfig_Default.RankingShowBots` | `false` | Show the bots in the players' ranking and count them in the rank numbers. Off: the players page, the Ranking tab, `!top`, a profile's rank and `!rank` leave them out (the players page's Bots filter can still show them). |
| `ServerConfig_Default.RankingInactiveDays` | `90` | Players not seen for this many days are left out of the players' ranking and of every rank number, so nobody ranks behind somebody who left. A search still finds them, marked *inactive · not ranked*, and their profile still opens. `0` keeps everybody. |
| `ServerConfig_Default.ShowBadgesOnOverview` | `true` | Show the ladder of badges on the server's overview page. Off: no ladder there; the badges keep their pages and players keep wearing them. |
| `ServerConfig_Default.UnvalidatedPlayers` | `1` | What happens to a human Steam has still not validated 10 seconds after joining: `1` they are the one player of this server whose last address is theirs (no match, or several, and they are ignored; what they do counts for that player, skill losses included), `2` they get no profile but every event they are in counts for the other players, `3` they are counted under the SteamID their client gave, which can be spoofed, `0` they are ignored (before this setting). A server that accepts clients without Steam should use `2` or `0`. Steam validating them later switches to their own account. See [Players Steam has not validated](../game-servers/configuration.md#players-steam-has-not-validated). |
| `ServerConfig_Default.PeriodTrackAllStats` | `false` | Keep **every** countable stat in the periods instead of only the main, rankable and award ones — what every server did before a stat could choose. A stat whose `value_config.period_tracked` is `false` is still left out. See [Which stats a period keeps](../guides/periods-and-awards.md#which-stats-a-period-keeps). |
| `GeoIP2DatabasePath` | empty | Path to a MaxMind GeoIP2 country `.mmdb` database; empty disables country lookups. |
| `Steam.WebAPIKey` | empty | A [Steam Web API key](https://steamcommunity.com/dev/apikey). With one, a player's own Steam picture becomes their picture on the website; without one they keep their initials and Steam is never contacted. Saving it in the panel takes effect at once — no restart — and the next player to connect is looked up. Only a full administrator may read or change it, and the panel shows everyone else its last four characters. |
| `Steam.Avatars` / `Steam.AvatarSize` / `Steam.AvatarRefreshDays` | `true` / `full` / `14` | Look a player's avatar up when they connect (`full` = 184px, `medium` = 64px, `small` = 32px) and keep it this many days before asking again (0 = only once). A picture set by hand in the panel is marked `manual` and never overwritten; clearing it hands it back to Steam, and `POST .../players/{id}/avatar` fetches one right now. |
| `WebAPI.Enabled` | `true` | Serve the website's API with the daemon ([Web API and panel](web-api.md)). |
| `WebAPI.host` / `WebAPI.port` | `127.0.0.1` / `5000` | Where the web API listens (keep it on loopback behind a reverse proxy). |
| `WebAPI.CORSOrigins` | `[]` | Origins the panel may call the API from; not needed when both are served from one host name. |
| `WebAPI.SessionTTLHours` / `.SessionCookieName` / `.SessionCookieSecure` | `72` / `pulsestats_session` / `false` | Panel sessions. The cookie is `Secure` by itself on a request that came over HTTPS (directly, or with `X-Forwarded-Proto: https` from a trusted proxy); `SessionCookieSecure` forces it for a proxy that does not send that header. |
| `WebAPI.AnonymousRole` | `Viewer` | Role given to visitors who are not signed in (`""` = everything needs a login). |
| `WebAPI.BootstrapAdminUsername` | `admin` | Administrator created when the panel has no user yet (password from `PULSESTATS_WEB_ADMIN_PASSWORD`, else generated and written to `PULSESTATS_WEB_ADMIN_PASSWORD_FILE`, `updates/admin-password.txt`, never to the log). |
| `WebAPI.MaxLoginAttemptsPerMinute` / `.DefaultPageSize` / `.MaxPageSize` | `10` / `50` / `500` | Login throttle per address (an IPv6 /64) and per address and username (a username is never locked for everybody), and the paging limits of the API. |
| `WebAPI.TrustedProxies` | `["127.0.0.1"]` | Reverse proxies whose `X-Forwarded-For` is believed; from anyone else the header is ignored. Add your proxy's address when it is not on the same host (Docker network). |
| `WebAPI.DatabasePoolSize` | `4` | MySQL connections of the panel, in a pool of their own: a busy panel never takes the daemon's connections. |
| `WebAPI.RootPath` | empty | Path prefix the API is served under by a reverse proxy. |
| `WebAPI.ImagesPath` | `pulsestats_images` | A folder of pictures the web API serves under `/api/images/`, relative to the daemon's working directory (the repository root, `/app` in the container, which ships `pulsestats_images/`) or absolute. Empty, or a folder that does not exist, serves nothing. Pictures uploaded on the website go into its `uploads/` folder (a volume with Docker). |
| `WebAPI.PanelPath` | empty (`/app/web/dist` in the Docker image) | The built website (`web/dist` after `npm run build`), served by the web API on its own port, so one process and one address are the whole site, with `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: SAMEORIGIN` and `Content-Security-Policy: frame-ancestors 'self'; object-src 'none'; base-uri 'self'` (the same as the pulsestats-web image's Caddy). Empty serves only the API. |
