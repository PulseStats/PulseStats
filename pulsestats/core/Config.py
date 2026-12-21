"""
core/Config.py

  1. The ENVIRONMENT, only for what is needed before the database can be reached ("bootstrap"):
         PULSESTATS_DB_HOST        (default 127.0.0.1)
         PULSESTATS_DB_PORT        (default 3306)
         PULSESTATS_DB_USER        (default pulsestats)
         PULSESTATS_DB_PASSWORD    (no default)
         PULSESTATS_DB_NAME        (default pulsestats)
         PULSESTATS_DB_POOL_SIZE   (default 5)
         PULSESTATS_SCHEMA         path of schema.sql      (default: next to the pulsestats/ folder)
         PULSESTATS_MIGRATIONS     folder of migrations    (default: ./migrations next to it)
         PULSESTATS_LOG_LEVEL      log level until the database settings are loaded (default INFO)
     Any single database setting can also be forced from the environment with PULSESTATS__<Section>__<key>,
     e.g. PULSESTATS__PulseStats__host=0.0.0.0 (this is what the Docker image uses). The environment wins over
     the database, the database wins over the built-in defaults.

  2. The table `pulsestats_settings` (setting_key, setting_value JSON, description): EVERYTHING else.
     On the first start every missing setting is inserted with its default value, so your panel can list and edit
     them. Keys are dotted: `PulseStats.port`, `Logging.level`, `ServerConfig_Default.Disable`.
     Settings are read once at startup (restart the daemon after changing them).

Per-server settings live in `pulsestats_servers_config` (see server/ServerConfig.py).

Kept from the earlier version: get("A.B.C", default), path(), config["Section"], ConfigError.
"""
from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any, Mapping

from pulsestats.utils.common import deep_merge, flatten_dict, unflatten_dict

_PROJECT_ROOT = Path(__file__).resolve().parents[2]      # the folder that contains pulsestats/ and schema.sql


class ConfigError(KeyError):
    """Raised for every configuration problem. (KeyError so `config[...]` behaves like a dict.)"""

    def __str__(self) -> str:  # KeyError would wrap the message in quotes
        return str(self.args[0]) if self.args else ""


class Config:
    # ---- the settings that live in the database, with their built-in defaults --------------------------
    DEFAULTS: dict[str, Any] = {
        "CleanupTimeDays": 28,                   # raw events older than this are deleted (0 = keep forever)
        "PeriodCleanupTimeDays": 90,             # stats/infos/players of periods ended longer ago are deleted (0 = keep)
        "ScheduleCheckIntervalSeconds": 300,      # how often pulsestats_schedules is checked for schedules that are due
        "Logging": {
            "level": "INFO",
            "output": "default",                 # "default" = console, anything else = a log file path
            "format": "%(asctime)s | %(levelname)s | %(message)s",
            "datefmt": "%Y-%m-%dT%H:%M:%S%z",
        },
        "PulseStats": {
            "host": "127.0.0.1",
            "port": 27132,
            "WhitelistedIPs": [],
            "FlushIntervalSeconds": 5,           # how often memory is written to the database
            "MaxMessagesPerSecond": 500,         # per game-server connection
            "IdleTimeoutSeconds": 120,           # drop a connection that says nothing for this long
            "OfflineGraceSeconds": 120,          # a server away this long has its map/round/event periods closed
            "TLS": {"certfile": "", "keyfile": ""},
        },
        # fallback for every server; a server's own rows in pulsestats_servers_config win
        "ServerConfig_Default": {
            "Disable": False,
            "MinPlayers": 0,
            # who MinPlayers counts: only the players who are playing (not AFK, not spectating), and not the bots
            "MinPlayersActive": True,
            "MinPlayersBot": False,
            "IncludeBotsPlayers": False,
            "IncludeBotsInvoled": False,
            # keep EVERY countable stat in the periods, as every server did before a stat could choose
            # (value_config.period_tracked); a stat that says `false` is still left out
            "PeriodTrackAllStats": False,
            # the players' ranking and the rank numbers: the bots left out unless shown, and the players not seen
            # for RankingInactiveDays days left out too (0 keeps everybody) - a search still finds them
            "RankingShowBots": False,
            "RankingInactiveDays": 90,
            # the ladder of badges on the server's overview page (when its packs have badges at all)
            "ShowBadgesOnOverview": True,
            # a human Steam never validated (#737): 1 attach them by their address to the one player it belongs to,
            # 2 count the events they are in for the others only, 3 count them under the id Steam did not check,
            # 0 ignore them (nobody gets a profile from an id Steam has not validated, except with 3)
            "UnvalidatedPlayers": 1,
            # a round shorter than this many seconds (round_start to round_end) gives no stats: its outcome events
            # (MinRoundEvents) are logged but their rules do not run, and MinRoundAnnounce says so in the chat. 0: off
            "MinRoundSeconds": 120,
            "MinRoundEvents": "round_end, round_win, round_won, round_lost, round_mvp, cts_win, terrorists_win, "
                              "round_top_defender, round_top_infector",
            "MinRoundAnnounce": True,
            "MinRoundMessage": "{config.ChatTag} This round lasted {olive}{round.duration}{default}: shorter than "
                               "{olive}{round.min_duration}{default}, it does not count.",
        },
        "GeoIP2DatabasePath": "",                # path to a GeoIP2 database (e.g. GeoLite2-Country.mmdb)
        # A player's own Steam picture as their picture on the website. Needs a Steam Web API key
        # (https://steamcommunity.com/dev/apikey); without one nothing here does anything.
        "Steam": {
            "WebAPIKey": "",
            "Avatars": True,                     # look up the avatar of a player who connects
            "AvatarSize": "full",                # small (32px) | medium (64px) | full (184px)
            "AvatarRefreshDays": 14,             # how old a stored avatar may get before it is looked up again
            "RequestTimeoutSeconds": 5,
        },
        # What the public website looks like. Unlike everything else here these are read by the web API on every
        # request, straight from pulsestats_settings, so changing one takes effect without a restart: a notice
        # that needs the daemon bounced before anybody sees it is not a notice.
        "Website": {
            "Title": "PulseStats",
            "Tagline": "",                       # a line under the title on the dashboard
            "Logo": "",                          # the picture beside the title; "" = the PulseStats logo
            "Icon": "",                          # the browser tab's icon; "" = the panel's own
            "Theme": "pulse",                    # system | a panel theme (pulse, aurora, dark, light, nebula, sandstone, armory, horizon) | custom-...
            "ThemeForced": False,                # True = everyone gets Theme, the visitor's picker is hidden
            "Accent": "",                        # a hex colour (#4c8dff) that replaces the panel's own, "" = keep it
            "Message": "",                       # a notice shown on the dashboard ("" = none)
            "MessageTone": "info",               # info | warn | danger
            "ShowGames": True,                   # the games section of the dashboard
            "ShowCharts": True,                  # the per-server graphs of the dashboard
            "FoldGameServers": False,            # the games page: each game's servers behind "Show servers"
            "PageSections": {},                  # the dashboard's and a server page's sections: order, shown/folded/hidden
            # the players' Activity bar (#315): full for ActivityGraceDays after they were last here, then
            # ActivityDecayPerDay percent less every further day; its tooltip counts the days they played of the
            # last ActivityDays
            "ActivityDays": 14,
            "ActivityGraceDays": 2,
            "ActivityDecayPerDay": 5,
        },
        # The website's API (pulsestats/api/web/), started by PulseStatsHandler as a background task.
        "WebAPI": {
            "Enabled": True,
            "host": "127.0.0.1",
            "port": 5000,
            "RootPath": "",                      # when the API is served under a path prefix by a reverse proxy
            "ImagesPath": "pulsestats_images",   # a folder served as /api/images/ (flags, weapons); "" = none
            "PanelPath": "",                     # the built panel (web/dist) served by the API itself; "" = none
            "CORSOrigins": [],                    # only a panel on another origin needs it (npm run dev proxies /api)
            "TrustedProxies": ["127.0.0.1"],     # reverse proxies whose X-Forwarded-For is believed
            "DatabasePoolSize": 4,               # the panel's own MySQL connections (separate from the daemon's)
            "SessionTTLHours": 72,               # how long a panel login stays valid
            "SessionCookieName": "pulsestats_session",
            "SessionCookieSecure": False,        # True: always Secure (it is anyway on a request that came over HTTPS)
            "AnonymousRole": "Viewer",           # role used for requests without a login ("" = login required)
            "BootstrapAdminUsername": "admin",   # created on the first start when there is no user yet
            "MaxLoginAttemptsPerMinute": 10,     # per address, and per address and username
            "DefaultPageSize": 50,
            "MaxPageSize": 500,
        },
    }

    DESCRIPTIONS: dict[str, str] = {
        "CleanupTimeDays": "Delete raw events older than this many days (0 = never).",
        "PeriodCleanupTimeDays": "Delete the stats, infos and players of periods that ended more than this many days ago "
                                 "(0 = never). The periods and their awards are kept.",
        "ScheduleCheckIntervalSeconds": "How often (seconds) pulsestats_schedules is checked for schedules due to run "
                                         "(each schedule's own interval_hours decides whether it actually runs this check).",
        "Logging.level": "DEBUG, INFO, WARNING or ERROR.",
        "Logging.output": "'default' (console) or a log file path.",
        "Logging.format": "Layout of a log line, in Python logging's %-style (%(asctime)s, %(levelname)s, %(message)s...).",
        "Logging.datefmt": "Layout of the time in a log line (%(asctime)s), in strftime codes.",
        "PulseStats.host": "Address the daemon listens on (0.0.0.0 for all interfaces).",
        "PulseStats.port": "TCP port game servers connect to.",
        "PulseStats.WhitelistedIPs": "List of IPs / CIDR ranges allowed to connect (loopback is always allowed).",
        "PulseStats.FlushIntervalSeconds": "Seconds between database writes.",
        "PulseStats.MaxMessagesPerSecond": "Rate limit per game-server connection.",
        "PulseStats.IdleTimeoutSeconds": "Disconnect a server that is silent this long (it should ping).",
        "PulseStats.OfflineGraceSeconds": "A server that stays disconnected this long has the periods its events opened "
                                          "(map, round, event) closed, ended when it went offline. A reconnection "
                                          "sooner (a network drop, a daemon restart) keeps them open.",
        "PulseStats.TLS.certfile": "Certificate file for TLS (empty = plain TCP).",
        "PulseStats.TLS.keyfile": "Private key file for TLS.",
        "ServerConfig_Default.Disable": "Ignore all events of a server.",
        "ServerConfig_Default.MinPlayers": "No stats are counted while fewer players than this are online "
                                           "(who is a player here: MinPlayersActive and MinPlayersBot).",
        "ServerConfig_Default.MinPlayersActive": "MinPlayers counts only the players who are playing: somebody AFK "
                                                 "or spectating is not one of them. Off: everybody connected counts.",
        "ServerConfig_Default.MinPlayersBot": "MinPlayers counts the bots too. Off (the default): a server filled up "
                                              "with bots still needs MinPlayers humans before anything counts.",
        "ServerConfig_Default.MinRoundSeconds": "A round shorter than this many seconds, from its round_start to its "
                                                "round_end, does not count: the stat rules of its MinRoundEvents do "
                                                "not run (the round is still logged, its infos and periods follow). "
                                                "0 turns it off. A round whose start the daemon did not see counts.",
        "ServerConfig_Default.MinRoundEvents": "The events that are a round's outcome, skipped when the round was too "
                                               "short (MinRoundSeconds): its end and the wins, MVPs and podiums sent "
                                               "with it. A list: \"round_end, cts_win\".",
        "ServerConfig_Default.MinRoundAnnounce": "Say in the chat, once per round, that a round was too short to "
                                                 "count (MinRoundMessage).",
        "ServerConfig_Default.MinRoundMessage": "What MinRoundAnnounce says. {round.duration} and {round.seconds} are "
                                                "how long the round lasted, {round.min_duration} and "
                                                "{round.min_seconds} MinRoundSeconds; {config.<key>} and the color "
                                                "tags work as in any notification.",
        "ServerConfig_Default.IncludeBotsPlayers": "Create player entities and count bot player stats.",
        "ServerConfig_Default.IncludeBotsInvoled": "Process events that involve bots.",
        "ServerConfig_Default.RankingShowBots": "Show the bots in the players' ranking and count them in the rank "
                                                "numbers (the players page, a profile's rank, !rank and !top). Off "
                                                "(the default): they are left out of both.",
        "ServerConfig_Default.RankingInactiveDays": "Players not seen for this many days are left out of the "
                                                    "players' ranking and of the rank numbers (the players page, a "
                                                    "profile's rank, !rank and !top); a search still finds them. 0 "
                                                    "keeps everybody.",
        "ServerConfig_Default.ShowBadgesOnOverview": "Show the ladder of badges on the server's overview page - every "
                                                     "badge, what it takes and how many wear it. Off: the overview "
                                                     "has no ladder; the badges keep their own pages, and players "
                                                     "keep wearing them.",
        "ServerConfig_Default.UnvalidatedPlayers": "A human Steam has not validated 10 seconds after joining. 1 (the "
                                                   "default): attached to the one player whose last address is "
                                                   "theirs, when exactly one is and that player is not hidden, not "
                                                   "online and was seen in the last 30 days; otherwise as 0. 2: no "
                                                   "profile and no session, but the kills, infections and hits they "
                                                   "are in still count for the other players. 3: counted under the "
                                                   "SteamID their client gave, which Steam did not check and can be "
                                                   "spoofed. 0: ignored, as before. Steam validating them later "
                                                   "switches them to their own profile.",
        "ServerConfig_Default.PeriodTrackAllStats":"Keep every stat that can be counted in the map, day and week "
                                                    "periods, instead of only the main, rankable and award stats. "
                                                    "What every server did before a stat could choose with "
                                                    "value_config.period_tracked; a stat that sets it to false is "
                                                    "still left out. Bigger pulsestats_period_stats, and a profile's "
                                                    "day by day and the period pages then list every stat.",
        "GeoIP2DatabasePath": "Path to a GeoIP2 database (e.g. GeoLite2-Country.mmdb) for looking up player countries.",
        "Steam.WebAPIKey": "Steam Web API key (https://steamcommunity.com/dev/apikey). Without one, players keep "
                           "their initials and nothing is ever asked of Steam.",
        "Steam.Avatars": "Give a player their own Steam picture when they connect. A picture set by hand in the "
                         "panel is never overwritten.",
        "Steam.AvatarSize": "Which size Steam returns: small (32px), medium (64px) or full (184px).",
        "Steam.AvatarRefreshDays": "How many days a stored avatar is kept before it is looked up again (0 = only "
                                   "once, when the player has none).",
        "Steam.RequestTimeoutSeconds": "How long to wait for Steam before giving up on a lookup.",
        "Website.Title": "The site's name, in the sidebar and the browser tab.",
        "Website.Tagline": "A line under the title on the dashboard (empty for none).",
        "Website.Logo": "The site's logo, shown beside its name (a path or a URL); empty uses the PulseStats logo.",
        "Website.Icon": "The browser tab's icon (a path or a URL to a .png/.ico/.svg); empty uses the built-in one.",
        "Website.Theme": "The theme a visitor gets before they pick one (pulse by default): system (dark or light, "
                         "as their device prefers), pulse, dark, light, nebula, sandstone, armory, horizon, or a theme "
                         "imported on the Website page (custom-...).",
        "Website.ThemeForced": "Give everyone the default theme: the visitors' theme picker is hidden.",
        "Website.Accent": "A hex colour (#4c8dff) used for links, buttons and charts; empty keeps the built-in one.",
        "Website.Message": "A notice shown on the dashboard — an announcement, a maintenance window (empty for none).",
        "Website.MessageTone": "How the dashboard message reads: info, warn or danger.",
        "Website.ShowGames": "Show the games section on the dashboard.",
        "Website.ShowCharts": "Show the per-server graphs on the dashboard.",
        "Website.FoldGameServers": "On the games page, put each game's servers behind a Show servers button (with "
                                   "more than one game) instead of listing them all.",
        "Website.PageSections": "The sections of the dashboard and of a server's page, in order, each shown, folded "
                                "(behind its title, opened with a click) or hidden: "
                                '{"dashboard": [{"id": "servers", "mode": "shown"}, ...], "server": [...]}. '
                                "Empty is the default: every section shown, the numbers at the bottom.",
        "Website.ActivityDays": "The players' Activity bar: over how many of the last days it counts the days they "
                                "played (its tooltip, and a profile's \"played on N of the last … days\").",
        "Website.ActivityGraceDays": "The players' Activity bar stays full for this many days after they were last "
                                     "here.",
        "Website.ActivityDecayPerDay": "The players' Activity bar: how many percent it loses for every day away "
                                       "after the grace days (5: a week away is 75%, three weeks 0%).",
        "WebAPI.Enabled": "Run the website API (pulsestats/api/web) with the daemon.",
        "WebAPI.host": "Address the web API listens on (0.0.0.0 for all interfaces, behind a reverse proxy).",
        "WebAPI.port": "TCP port of the web API.",
        "WebAPI.RootPath": "Path prefix the API is served under by a reverse proxy (e.g. '/api'); empty for none.",
        "WebAPI.ImagesPath": "A folder of pictures the web API serves under /api/images/ (relative to the daemon's "
                             "working directory, or absolute); empty serves none.",
        "WebAPI.PanelPath": "The built panel (the web/dist folder of 'npm run build') served by the web API itself "
                            "on its own port, so one process is the whole website; empty serves only the API. The "
                            "Docker image sets it.",
        "WebAPI.CORSOrigins": "Origins the panel may call the API from ('*' allows everyone, but then cookies are refused).",
        "WebAPI.TrustedProxies": "Addresses of the reverse proxies in front of the API: X-Forwarded-For is only "
                                 "believed from them (the login throttle and the audit log use the client IP).",
        "WebAPI.DatabasePoolSize": "MySQL connections of the panel, in their own pool so the panel never takes the "
                                   "daemon's.",
        "WebAPI.SessionTTLHours": "How many hours a panel login stays valid.",
        "WebAPI.SessionCookieName": "Name of the session cookie the panel receives.",
        "WebAPI.SessionCookieSecure": "Always mark the session cookie Secure. It already is on a request that came over "
                                      "HTTPS, directly or through a trusted proxy sending X-Forwarded-Proto.",
        "WebAPI.AnonymousRole": "Role granted to requests without a login, for the public stats pages "
                                "(empty = everything requires a login).",
        "WebAPI.BootstrapAdminUsername": "Username created with the Administrator role when the panel has no user yet "
                                         "(its password comes from PULSESTATS_WEB_ADMIN_PASSWORD, or is generated "
                                         "and written to updates/admin-password.txt).",
        "WebAPI.MaxLoginAttemptsPerMinute": "Failed logins allowed per minute from one address (an IPv6 /64), and "
                                            "from one address for one username, before they are throttled. A "
                                            "username failing ten times as often from many addresses only refuses "
                                            "the addresses that failed: it never locks its owner out.",
        "WebAPI.DefaultPageSize": "Rows a paged endpoint returns when the caller asks for no size.",
        "WebAPI.MaxPageSize": "Largest page size a caller may ask for.",
    }

    def __init__(self, bootstrap: Mapping[str, Any] | None = None, overrides: Mapping[str, Any] | None = None):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.bootstrap: dict[str, Any] = dict(bootstrap or {})
        self.overrides: dict[str, Any] = dict(overrides or {})      # flat dotted keys, highest priority
        self.settings_loaded = False
        self._stored: dict[str, Any] = {}
        self.config: dict[str, Any] = {}
        self._rebuild()

    # ----------------------------------------------------------------------------------------------
    # Construction
    # ----------------------------------------------------------------------------------------------
    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Config":
        if environ is None:
            # imported here, not at the top: the pack check of CI (tools/import_pack_to_defaults.py) reaches this
            # module through ServerConfig with only requirements-dev.txt installed, and never reads a .env
            from dotenv import load_dotenv
            load_dotenv()
            env = os.environ
        else:
            env = environ

        def get_int(name: str, default: int) -> int:
            raw = env.get(name)
            if raw in (None, ""):
                return default
            try:
                return int(raw)
            except ValueError:
                raise ConfigError(f"{name} must be a number, got {raw!r}") from None

        bootstrap = {
            "Database": {
                "host": env.get("PULSESTATS_DB_HOST", "127.0.0.1"),
                "port": get_int("PULSESTATS_DB_PORT", 3306),
                "user": env.get("PULSESTATS_DB_USER", "pulsestats"),
                "password": env.get("PULSESTATS_DB_PASSWORD", ""),
                "database": env.get("PULSESTATS_DB_NAME", "pulsestats"),
                "pool_size": get_int("PULSESTATS_DB_POOL_SIZE", 5),
            },
            "sql_schema": env.get("PULSESTATS_SCHEMA", str(_PROJECT_ROOT / "schema.sql")),
            "sql_migrations": env.get("PULSESTATS_MIGRATIONS", str(_PROJECT_ROOT / "migrations")),
            "log_level": env.get("PULSESTATS_LOG_LEVEL", "INFO"),
        }
        # Case-insensitive, because Windows is. `PULSESTATS__PulseStats__port=27199` arrives in os.environ as
        # PULSESTATS__PULSESTATS__PORT there (cmd.exe upper-cases every name it puts in the block), which gave
        # the key "PULSESTATS.PORT" - a name no setting has, so the override was dropped in silence and the
        # daemon started on the default port. Matching the parsed name against the known settings fixes it
        # without changing anything on Linux, where the name already arrives as written.
        known = {key.lower(): key for key in cls.flat_defaults()}
        overrides: dict[str, Any] = {}
        for name, raw in env.items():                      # PULSESTATS__PulseStats__port=27133
            if name.startswith("PULSESTATS__") and len(name) > len("PULSESTATS__"):
                key = name[len("PULSESTATS__"):].replace("__", ".")
                key = known.get(key.lower(), key)          # the spelling the settings use, whatever the shell did
                try:
                    overrides[key] = json.loads(raw)       # numbers, true/false, lists, "quoted"
                except ValueError:
                    overrides[key] = raw                   # a plain string
        return cls(bootstrap, overrides)

    @classmethod
    def from_dict(cls, overrides: Mapping[str, Any] | None = None, database: Mapping[str, Any] | None = None) -> "Config":
        """For tests and scripts: built-in defaults plus nested overrides, no environment, no database."""
        bootstrap = {"Database": dict(database or {}), "sql_schema": str(_PROJECT_ROOT / "schema.sql"),
                     "sql_migrations": str(_PROJECT_ROOT / "migrations"), "log_level": "INFO"}
        config = cls(bootstrap, flatten_dict(overrides or {}))
        config.settings_loaded = True        # nothing to read from a database
        return config

    # ----------------------------------------------------------------------------------------------
    # Database settings
    # ----------------------------------------------------------------------------------------------
    @classmethod
    def flat_defaults(cls) -> dict[str, Any]:
        flat = flatten_dict(cls.DEFAULTS)
        # a setting whose default is an empty object ({} - Website.PageSections) is a setting all the same:
        # flattening has nothing inside it to list, so it would have no row, and its description no setting
        def empty_objects(data: Any, prefix: str = "") -> None:
            for key, value in data.items():
                full = f"{prefix}.{key}" if prefix else str(key)
                if isinstance(value, dict):
                    if value:
                        empty_objects(value, full)
                    else:
                        flat[full] = {}
        empty_objects(cls.DEFAULTS)
        return flat

    def load_settings(self, repository: Any) -> None:
        """
        Read `pulsestats_settings` through the repository: first insert every default that is missing (so the panel
        can list/edit them), then layer  defaults < database < environment.
        """
        stored = repository.load_settings()
        missing = {k: (v, self.DESCRIPTIONS.get(k)) for k, v in self.flat_defaults().items() if k not in stored}
        legacy_include_bots = stored.get("ServerConfig_Default.IncludeBots")
        if isinstance(legacy_include_bots, bool):
            for key in ("ServerConfig_Default.IncludeBotsPlayers", "ServerConfig_Default.IncludeBotsInvoled"):
                if key not in stored:
                    missing[key] = (legacy_include_bots, self.DESCRIPTIONS.get(key))
        if missing:
            repository.seed_settings(missing)
            stored = {**{k: v for k, (v, _d) in missing.items()}, **stored}
        self._stored = dict(stored)
        self._rebuild()
        self.settings_loaded = True
        self.validate()

    def _rebuild(self) -> None:
        # a copy: deep_merge shares the sections nothing overrides, and set_runtime writes into them
        merged = deep_merge(copy.deepcopy(self.DEFAULTS), unflatten_dict(self._stored))
        merged = deep_merge(merged, unflatten_dict(self.overrides))
        legacy_key = "ServerConfig_Default.IncludeBots"
        if legacy_key in self.overrides:
            for key in ("IncludeBotsPlayers", "IncludeBotsInvoled"):
                dotted_key = f"ServerConfig_Default.{key}"
                if dotted_key not in self.overrides:
                    merged["ServerConfig_Default"][key] = self.overrides[legacy_key]
        merged["Database"] = dict(self.bootstrap.get("Database", {}))
        merged["sql_schema"] = self.bootstrap.get("sql_schema", str(_PROJECT_ROOT / "schema.sql"))
        merged["sql_migrations"] = self.bootstrap.get("sql_migrations", str(_PROJECT_ROOT / "migrations"))
        self.config = merged

    def set(self, dotted: str, value: Any) -> None:
        """Override one setting in memory (tests, scripts)."""
        self.overrides[dotted] = value
        self._rebuild()

    def validate(self) -> None:
        ps = self.config["PulseStats"]
        if not isinstance(ps.get("port"), int) or isinstance(ps.get("port"), bool) or not (0 <= ps["port"] <= 65535):
            raise ConfigError("PulseStats.port must be an integer between 0 and 65535")
        if not isinstance(ps.get("WhitelistedIPs"), list) or not all(isinstance(x, str) for x in ps["WhitelistedIPs"]):
            raise ConfigError("PulseStats.WhitelistedIPs must be a list of strings")
        level = str(self.config["Logging"].get("level", "INFO")).upper()
        if level not in logging.getLevelNamesMapping():
            raise ConfigError(f"Logging.level {level!r} is not a valid log level")
        for key in ("CleanupTimeDays", "PeriodCleanupTimeDays"):
            days = self.config[key]
            if not isinstance(days, (int, float)) or isinstance(days, bool) or days < 0:
                raise ConfigError(f"{key} must be a number >= 0")
        schedule_interval = self.config["ScheduleCheckIntervalSeconds"]
        if not isinstance(schedule_interval, (int, float)) or isinstance(schedule_interval, bool) or schedule_interval <= 0:
            raise ConfigError("ScheduleCheckIntervalSeconds must be a number > 0")
        for key in ("FlushIntervalSeconds", "MaxMessagesPerSecond", "IdleTimeoutSeconds"):
            value = ps.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ConfigError(f"PulseStats.{key} must be a number > 0")

        web = self.config.get("WebAPI", {})
        port = web.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not (0 <= port <= 65535):
            raise ConfigError("WebAPI.port must be an integer between 0 and 65535")
        if not isinstance(web.get("CORSOrigins"), list) or not all(isinstance(x, str) for x in web["CORSOrigins"]):
            raise ConfigError("WebAPI.CORSOrigins must be a list of strings")
        if not isinstance(web.get("TrustedProxies"), list) or not all(isinstance(x, str) for x in web["TrustedProxies"]):
            raise ConfigError("WebAPI.TrustedProxies must be a list of strings")
        for key in ("SessionTTLHours", "MaxLoginAttemptsPerMinute", "DefaultPageSize", "MaxPageSize",
                    "DatabasePoolSize"):
            value = web.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ConfigError(f"WebAPI.{key} must be a number > 0")

    # ----------------------------------------------------------------------------------------------
    # Reading
    # ----------------------------------------------------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        if key not in self.config:
            raise ConfigError(f"Missing config key: {key!r}")
        return self.config[key]

    def __contains__(self, key: str) -> bool:
        return key in self.config

    def get(self, dotted: str, default: Any = None) -> Any:
        """config.get("PulseStats.port", 27132)"""
        node: Any = self.config
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set_runtime(self, dotted: str, value: Any) -> bool:
        """
        Change one value in the config the daemon is running with. Returns whether it was taken.

        Settings are read at startup, and that is still true of almost all of them: this is for the handful the
        daemon can adopt without being rebuilt (`PulseStatsHandler.apply_settings`), so that saving a Steam Web
        API key in the panel does something other than nothing until the next restart.

        An **environment override** wins and is not touched: `PULSESTATS__Steam__WebAPIKey` is the operator
        saying "whatever the database says, use this", and quietly replacing it here would make the panel look
        like it had worked while the next restart undid it. The settings endpoint already reports those keys as
        `overridden_by_environment`.
        """
        if dotted in self.overrides:
            return False
        parts = dotted.split(".")
        node: Any = self.config
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return False
            node = node[part]
        if not isinstance(node, dict) or parts[-1] not in node:
            return False
        node[parts[-1]] = value
        return True

    def path(self, key: str) -> Path:
        """The bootstrap paths: 'sql_schema' and 'sql_migrations'."""
        return Path(str(self.get(key, "")))
