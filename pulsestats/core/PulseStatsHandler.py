"""
core/PulseStatsHandler.py

The composition root: it creates the managers and runs the background tasks.

- Managers/Handlers:
`database_handler`  => The DatabaseHandler object
`repository`        => The repository object to handle database upserting/updating.
`game_manager`      => The Game Manager object.
`server_manager`    => The Server Manager object.
`request_manager`   => The Game API request manager.
`api`               => The Game API main object.
`server`            => The main socket server that accepts game servers connections and requests.

- Background tasks:
* periodic flush (memory -> DB, FlushIntervalSeconds)
* old-event cleanup (CleanupTimeDays setting) and old period details (PeriodCleanupTimeDays)
* periodic entity maintenance (pulsestats_schedules, ScheduleCheckIntervalSeconds)
* the website's API (api/web/API.py, WebAPI settings): started with the other tasks, cancelled on shutdown
"""
from __future__ import annotations

import asyncio
import time
import logging
from typing import Any, Mapping

import geoip2.database

from pulsestats.api.game.API import API
from pulsestats.api.game.Request import EditRequest, GetRequest, PingRequest, PushRequest, RegisterRequest, TriggerRequest
from pulsestats.api.game.RequestManager import RequestManager
from pulsestats.core.Config import Config
from pulsestats.core.StatsServer import StatsServer
from pulsestats.game.GameManager import GameManager
from pulsestats.server.ConfigGroups import CONFIG_GROUP_CHECK_SECONDS
from pulsestats.server.ServerManager import ServerManager
from pulsestats.utils.steam import SteamAvatars, SteamGroups

# How long a shutdown waits for the webhook announcements being posted: one slow post (webhooks.POST_DEADLINE), and
# well under the 30 s docker-compose.yml and the systemd unit give the daemon to stop.
WEBHOOK_SHUTDOWN_SECONDS = 10.0


class PulseStatsHandler:
    def __init__(self, config: Config, repository: Any | None = None):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.config = config

        # ---- database ------------------------------------------------------------------------
        self.database_handler = None
        if repository is None:
            # imported here so the rest of the project (and the tests) never need mysql-connector
            from pulsestats.core.DatabaseHandler import DatabaseHandler
            from pulsestats.core.Repository import Repository

            self.database_handler = DatabaseHandler(config)
            self.database_handler.apply_schema()
            repository = Repository(self.database_handler)
        self.repository = repository

        if not config.settings_loaded:
            config.load_settings(repository)
        self._flush_interval_seconds = float(self.config.get("PulseStats.FlushIntervalSeconds", 5))
        self._cleanup_time_days = float(self.config.get("CleanupTimeDays", 0) or 0)
        self._period_cleanup_days = float(self.config.get("PeriodCleanupTimeDays", 0) or 0)
        self._schedule_check_interval_seconds = float(self.config.get("ScheduleCheckIntervalSeconds", 300))

        # ---- managers ----------------------------------------------------------------------------
        self.game_manager = GameManager(self)
        self.server_manager = ServerManager(self)
        self.request_manager = RequestManager(self)
        self.api = API(self)
        self.server = StatsServer(self)

        for method, request_type in (
            ("register", RegisterRequest), ("push", PushRequest), ("get", GetRequest),
            ("trigger", TriggerRequest), ("ping", PingRequest), ("edit", EditRequest),
        ):
            self.request_manager.register(method, request_type)

        self.game_manager.fetch_games()
        self.server_manager.fetch_servers()

        self._tasks: list[asyncio.Task] = []
        self.stopping = False                                  # shutdown() has begun
        self._started = False

        self.geoip_reader: geoip2.database.Reader | None = None
        if self.config.get("GeoIP2DatabasePath"):
            self.geoip_reader = geoip2.database.Reader(self.config.get("GeoIP2DatabasePath"))

        # A player's own Steam picture, used as their picture on the website. One object for the whole daemon, so
        # the connects of every server share its batching and its cache; without a Web API key it is disabled and
        # answers with nothing (utils/steam.py).
        self.steam_avatars = SteamAvatars(
            api_key=str(self.config.get("Steam.WebAPIKey", "") or ""),
            size=str(self.config.get("Steam.AvatarSize", "full") or "full"),
            timeout=float(self.config.get("Steam.RequestTimeoutSeconds", 5) or 5),
        )
        # what a clan is called and its picture (#304): a Steam group's public page, no key needed for it
        self.steam_groups = SteamGroups(timeout=float(self.config.get("Steam.RequestTimeoutSeconds", 5) or 5))

    # ----------------------------------------------------------------------------------
    def apply_settings(self, changed: Mapping[str, Any]) -> list[str]:
        """
        Adopt settings that were just written to `pulsestats_settings`, and answer which ones were taken.

        Almost everything here is read once, at startup, and that is the documented bargain: a setting that
        decides where the daemon listens or which database it talks to cannot change under a running daemon.
        The Steam ones can, and had to - the panel reported `Steam.WebAPIKey` as live while `SteamAvatars` was
        built once from the config, so saving a key did nothing at all until somebody happened to restart
        (#193). A key a page says it saved has to work.

        A key an environment variable overrides is left alone and not reported: the operator pinned it, and
        `Config.set_runtime` refuses it for that reason.
        """
        applied: list[str] = []
        for key, value in changed.items():
            if key.startswith("Steam.") and self.config.set_runtime(key, value):
                applied.append(key)
        if applied:
            self.steam_avatars.configure(
                api_key=str(self.config.get("Steam.WebAPIKey", "") or ""),
                size=str(self.config.get("Steam.AvatarSize", "full") or "full"),
                timeout=float(self.config.get("Steam.RequestTimeoutSeconds", 5) or 5),
            )
            self.logger.info("Applied without a restart: %s", ", ".join(sorted(applied)))
        return sorted(applied)

    # ----------------------------------------------------------------------------------
    async def start(self) -> None:
        # After a crash the DB still says "online" for servers that are not connected.
        await asyncio.to_thread(self.repository.reset_servers_online)
        await self.server_manager.prepare_servers()
        for server in self.server_manager.servers.values():
            # Tick the period/session manager for all servers
            await server.period_manager.tick()
            # what clans need, and what every known clan's Steam group says now - its tag above all - without
            # waiting for one of its members to connect: in the background, Steam being slow delays nothing
            await server.entity_manager.ensure_builtin_infos()
            server.player_manager.refresh_clans()

        self._tasks = [
            asyncio.create_task(self._flush_loop(), name="flush-loop"),
            asyncio.create_task(self._cleanup_loop(), name="cleanup-loop"),
            asyncio.create_task(self._schedule_loop(), name="schedule-loop"),
            asyncio.create_task(self._config_group_loop(), name="config-group-loop"),
        ]
        self.start_web_api()
        await self.server.start()
        self._started = True

    def start_web_api(self) -> None:
        """
        The website's API (api/web/API.py) runs in this same event loop, as one more background task: that is what
        lets it read the live managers instead of the database. WebAPI.Enabled = false, or fastapi/uvicorn not being
        installed, leaves the daemon running without it.

        A handler built with an injected repository (the tests) has no DatabaseHandler, so the panel has no tables
        to read its users from: the API is not started there. tests/test_web_api.py builds the app itself instead.
        """
        if self.database_handler is None:
            self.logger.debug("Web API not started: this daemon runs without a database handler")
            return
        try:
            from pulsestats.api.web.API import start_api
        except ImportError as e:
            self.logger.warning("Web API not started (%s). Install requirements.txt to enable it.", e)
            return
        try:
            task = start_api(self)
        except Exception:
            self.logger.exception("Web API could not be started; the daemon keeps running without it")
            return
        if task is not None:
            self._tasks.append(task)

    async def serve_forever(self) -> None:
        await self.server.serve_forever()

    async def shutdown(self) -> None:
        """Before we shut down, we make sure that all data are written to the database."""
        self.logger.info("Shutting down...")
        self.stopping = True                                   # the servers it disconnects are not going offline
        await self.server.stop()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for server in list(self.server_manager.servers.values()):
            await server.period_manager.retry_closes()         # a period close that failed earlier
        await self.game_manager.flush_all()
        # what a period that just closed still has to post: its close is written, so the next start would not
        await asyncio.gather(*(server.period_manager.wait_for_webhooks(WEBHOOK_SHUTDOWN_SECONDS)
                               for server in list(self.server_manager.servers.values())))
        if self.geoip_reader is not None:
            self.geoip_reader.close()
            self.geoip_reader = None
        close_groups = getattr(self.steam_groups, "close", None)      # a test's stand-in may have none
        if close_groups is not None:
            close_groups()
        if self.database_handler is not None:
            self.database_handler.close()
        self.logger.info("Bye.")

    # ----------------------------------------------------------------------------------
    # Background tasks
    # ----------------------------------------------------------------------------------
    async def _flush_loop(self) -> None:
        interval = self._flush_interval_seconds
        last_heartbeat = 0.0
        while True:
            await asyncio.sleep(interval)
            # open player sessions get their heartbeat about once a minute
            beat = time.monotonic() - last_heartbeat >= 60
            try:
                await self._flush_tick(beat)
            except Exception:
                # never let one bad tick end the loop: nobody awaits this task before shutdown, so it would die silently
                self.logger.exception("Flush tick failed")
            if beat:
                last_heartbeat = time.monotonic()

    async def _flush_tick(self, beat: bool) -> None:
        """One flush: memory -> DB, then fixed-window periods roll over and the player count is saved when it changed."""
        await self.game_manager.flush_all()
        # a snapshot: the web API adds and removes servers while this awaits
        for server in list(self.server_manager.servers.values()):
            try:
                await server.period_manager.tick()
                # after the flush: the offline players' badges are worked out from what it wrote
                await server.entity_manager.info_manager.refresh_ladders()
                if server.is_online:
                    await server.save_runtime()
                    # #254: the safety net behind the join/leave and config-edit notices. Anything else that
                    # changes the answer - a bot adopted, an event registered with `ignore_min_players`, a
                    # setting changed in the database - reaches the plugin within one flush instead of never.
                    await server.notify_counting()
                if beat and server.is_online:
                    await server.player_manager.heartbeat()
            except Exception:
                self.logger.exception("[%s] period tick / player count / heartbeat failed", server.short_name)

    async def _cleanup_loop(self) -> None:
        if self._cleanup_time_days <= 0 and self._period_cleanup_days <= 0:
            return
        await asyncio.sleep(60)   # not during startup
        while True:
            await self.run_cleanup()
            await asyncio.sleep(24 * 3600)

    async def run_cleanup(self) -> None:
        """Once a day: old raw events, and the details of old periods (a setting of 0 keeps them)."""
        jobs = (("events", self.repository.cleanup_events, self._cleanup_time_days),
                ("main stat changes", self.repository.cleanup_stat_changes, self._cleanup_time_days),
                ("period detail rows", self.repository.cleanup_period_details, self._period_cleanup_days))
        for label, job, days in jobs:
            if days <= 0:
                continue
            try:
                deleted = await asyncio.to_thread(job, days)
                if deleted:
                    self.logger.info("Cleanup: deleted %d %s older than %s days", deleted, label, days)
            except Exception:
                self.logger.exception("Cleanup of %s failed", label)

    async def _config_group_loop(self) -> None:
        """Turn the config groups on and off as their schedules say (server/ConfigGroups.py)."""
        while True:
            await asyncio.sleep(CONFIG_GROUP_CHECK_SECONDS)
            for server in list(self.server_manager.servers.values()):
                try:
                    await server.config_groups.check()
                except Exception:
                    self.logger.exception("[%s] config group check failed", server.short_name)

    async def _schedule_loop(self) -> None:
        await asyncio.sleep(60)   # not during startup
        while True:
            for server in list(self.server_manager.servers.values()):
                try:
                    await server.schedule_manager.run_due()
                except Exception:
                    self.logger.exception("[%s] schedule check failed", server.short_name)
            await asyncio.sleep(self._schedule_check_interval_seconds)
