"""
api/web/routes/hlstats.py

**Import from HLstats** (the panel's admin page): move an HLstats server's stats into a PulseStats server.

1. `POST /api/hlstats/servers` connects to the HLstats database the form describes and lists its servers - id,
   name, address:port, game, how many servers share that game - and what kind of HLstats it is. Every kind
   works (pulsestats/importers/hlstats.py reads the tables and columns each one has).
2. `POST /api/hlstats/imports` starts the import of ONE of them (`hlstats_server_id`) into one PulseStats
   server (`server`), in the background: it answers the job at once.
3. `GET /api/hlstats/imports/{id}` is that job: running / done / failed / cancelled, its progress, its log and
   its report. `POST .../cancel` stops it between two players.

The HLstats credentials are used for the request and never stored. Connecting to a database server of the
form's choosing is an admin's errand: listing needs `servers.manage`, importing also `players.manage` and
`entities.manage`.

The daemon keeps running. The entities it holds in memory (weapons, maps, the server, online players) would
be written back by its next flush, so they get their new values in memory, through `edit_values` like any
panel edit; everything else is written to the database. A player who connects WHILE the import runs is loaded
with what the database had then: what they have not changed since is refreshed at the end. Best run while the
server is empty, all the same.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, require
from pulsestats.api.web.schemas import HLstatsConnectionBody, HLstatsImportBody
from pulsestats.importers.hlstats import HLstatsImporter, HLstatsSource, ImportOptions, ImportReport, list_servers
from pulsestats.utils.common import utcnow

router = APIRouter(prefix="/api/hlstats", tags=["hlstats"])
logger = logging.getLogger("pulsestats.hlstats")

LIVE_TYPES = ("player", "weapon", "map", "server")
MAX_JOBS = 20                          # finished jobs kept for the page to read back
CONNECT_TIMEOUT = 10
# What the page is told when the HLstats database cannot be reached or read. Never the driver's own message: the
# host and port are the form's choice, and "connection refused" against a timeout against "not MySQL" would map
# what the daemon can reach on its network. The daemon's log has the detail.
CONNECT_FAILED = ("Could not connect to the HLstats database or read it: check the host, port, user, password and "
                  "database (the daemon's log has the exact error)")

# The connects (up to CONNECT_TIMEOUT each) and the imports run on these two threads, not on the event loop's
# default executor: the daemon does its own database work there, and a slow HLstats host or a long import must not
# delay a flush. Two, so a listing still answers while one import runs; more work waits its turn.
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hlstats")


async def _in_thread(function: Any, *args: Any) -> Any:
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, functools.partial(function, *args))


@dataclass
class ImportJob:
    id: str
    server_id: int
    server: str
    hlstats_server_id: int
    options: dict[str, Any]
    started_by: str
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    status: str = "running"            # running | done | failed | cancelled
    error: str | None = None
    log: list[str] = field(default_factory=list)
    report: ImportReport | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        report = self.report
        return {
            "id": self.id, "server": self.server, "hlstats_server_id": self.hlstats_server_id,
            "options": self.options, "started_by": self.started_by, "status": self.status, "error": self.error,
            "started_at": ser.iso(self.started_at), "finished_at": ser.iso(self.finished_at),
            "progress": {"done": report.players_done, "total": report.players_total} if report else None,
            "log": self.log[-200:],
            "report": report.as_dict() if report is not None and self.status != "running" else None,
        }


JOBS: dict[str, ImportJob] = {}
_TASKS: set[asyncio.Task] = set()      # a running import's task, so it is not garbage collected mid-way


# ---- the HLstats database (tests replace these two) -------------------------------------------------
def connect(connection: HLstatsConnectionBody) -> Any:
    """A connection pool of one to the HLstats database. Blocking."""
    from pulsestats.core.Config import Config
    from pulsestats.core.DatabaseHandler import DatabaseHandler

    config = Config.from_dict(database={
        "host": connection.host, "port": connection.port, "user": connection.user,
        "password": connection.password, "database": connection.database, "pool_size": 1,
        "connection_timeout": CONNECT_TIMEOUT,
    })
    return DatabaseHandler(config, pool_name=f"hlstats_{uuid.uuid4().hex[:12]}", pool_size=1)


def close(db: Any) -> None:
    closer = getattr(db, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:                                   # noqa: BLE001 - closing is best effort
            logger.debug("Closing the HLstats connection failed", exc_info=True)


def _servers(connection: HLstatsConnectionBody) -> dict[str, Any]:
    db = connect(connection)
    try:
        return list_servers(db, connection.prefix)
    finally:
        close(db)


def _target(context: WebContext, reference: str | int) -> Any:
    server = context.find_server(str(reference))
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No PulseStats server '{reference}'")
    return server


# ---- routes -------------------------------------------------------------------------------------------
@router.post("/servers")
async def hlstats_servers(
    body: HLstatsConnectionBody,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
) -> dict:
    """The servers of an HLstats database (and what kind of HLstats it is), for the page to pick one from."""
    try:
        found = await _in_thread(_servers, body)
    except ValueError as error:                             # ours: a bad prefix, no HLstats tables there
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    except Exception as error:                              # noqa: BLE001 - a database of the form's choosing
        logger.warning("HLstats: could not read %s:%s/%s for %s: %s", body.host, body.port, body.database,
                       viewer.username, error)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, CONNECT_FAILED) from None
    # the PulseStats servers to import into, with their game, so the page can say when the games differ
    found["targets"] = [{"id": server.id, "short_name": server.short_name, "name": server.name,
                         "game": getattr(server.game, "short_name", None), "is_online": server.is_online,
                         "players_online": server.current_players_count}
                        for server in context.servers(include_hidden=True)]
    return found


@router.post("/imports", status_code=status.HTTP_202_ACCEPTED)
async def start_import(
    body: HLstatsImportBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
) -> dict:
    """Start importing one HLstats server into one PulseStats server; the answer is the job to follow."""
    for permission in (perms.PERM_PLAYERS_MANAGE, perms.PERM_ENTITIES_MANAGE):
        if not viewer.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({viewer.role_name}) is missing '{permission}'")
    server = _target(context, body.server)
    if any(job.server_id == server.id and job.status == "running" for job in JOBS.values()):
        raise HTTPException(status.HTTP_409_CONFLICT, f"An import into {server.short_name} is already running")

    options = {"existing": body.existing, "player_scope": body.player_scope, "with_ips": body.with_ips,
               "with_events": body.with_events, "dry_run": body.dry_run}
    job = ImportJob(id=uuid.uuid4().hex[:12], server_id=server.id, server=server.short_name,
                    hlstats_server_id=body.hlstats_server_id, options=options, started_by=viewer.username)
    _remember(job)
    await context.audit(viewer, "hlstats.import", f"server:{server.short_name}",
                        {"hlstats_server": body.hlstats_server_id, "host": body.host, "database": body.database,
                         **options}, client_ip(request))
    job_task = asyncio.ensure_future(_run(context, server, body, job))
    _TASKS.add(job_task)
    job_task.add_done_callback(_TASKS.discard)
    return job.to_dict()


@router.get("/imports")
async def list_imports(viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE))) -> dict:
    """The imports of this daemon's run, newest first (they are not kept across a restart)."""
    jobs = sorted(JOBS.values(), key=lambda job: job.started_at, reverse=True)
    return {"items": [{**job.to_dict(), "log": [], "report": None} for job in jobs]}


@router.get("/imports/{job_id}")
async def get_import(job_id: str, viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE))) -> dict:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such import (they are forgotten when the daemon restarts)")
    return job.to_dict()


@router.post("/imports/{job_id}/cancel")
async def cancel_import(job_id: str, viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE))) -> dict:
    """Stop a running import between two players: what was imported so far stays."""
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such import")
    job.cancel.set()
    return job.to_dict()


# ---- the job ------------------------------------------------------------------------------------------
def _remember(job: ImportJob) -> None:
    JOBS[job.id] = job
    finished = sorted((one for one in JOBS.values() if one.status != "running"), key=lambda one: one.started_at)
    for old in finished[:max(0, len(JOBS) - MAX_JOBS)]:
        JOBS.pop(old.id, None)


def _snapshot(server: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """The values the daemon holds in memory of every entity an import may write, read on the event loop."""
    live: dict[tuple[str, str], dict[str, Any]] = {}
    for code in LIVE_TYPES:
        entity_type = server.entity_manager.get_entity_type(code=code)
        if entity_type is None:
            continue
        for target, entity in list(entity_type.entities.items()):
            live[(code, target)] = {key: stat.value for key, stat in entity.stats.items()}
    return live


async def _apply_live(server: Any, items: list[tuple[str, str, str, str, Any]]) -> list[str]:
    """The new values of the entities in memory, set there like a panel edit (the next flush writes them)."""
    grouped: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for kind, code, target, key, value in items:
        stats, infos = grouped.setdefault((code, target), ({}, {}))
        (stats if kind == "stat" else infos)[key] = value
    errors = []
    for (code, target), (stats, infos) in grouped.items():
        try:
            await server.entity_manager.edit_values(code, target, stats, infos, server.config.to_context())
        except ValueError as error:
            errors.append(f"{code} {target}: {error}")
    return errors


async def _refresh_loaded_meanwhile(context: WebContext, server: Any, before: set[tuple[str, str]]) -> int:
    """
    The entities loaded while the import ran read the database before it was written: what they have not changed
    since is read again, so their next flush does not write the old values back.
    """
    loaded: list[tuple[dict[int, str], Any]] = []
    for code in LIVE_TYPES:
        entity_type = server.entity_manager.get_entity_type(code=code)
        if entity_type is None:
            continue
        by_id = {definition.id: key for key, definition in entity_type.stats.items()}
        loaded += [(by_id, entity) for target, entity in list(entity_type.entities.items()) if (code, target) not in before]
    if not loaded:
        return 0
    # all of them in one read, not a query per entity
    values = await context.run(context.repository.load_stat_values_for, [entity.id for _, entity in loaded])
    refreshed = 0
    for by_id, entity in loaded:
        for row in values.get(entity.id, []):
            key = by_id.get(int(row["stat_id"]))
            value = next((row.get(column) for column in ("value_int", "value_real", "value_text")
                          if row.get(column) is not None), None)
            if key is None or value is None or key in entity.dirty_stats:
                continue
            entity.set_stat_value(key, value, mark_dirty=False)
        refreshed += 1
    return refreshed


async def _run(context: WebContext, server: Any, body: HLstatsImportBody, job: ImportJob) -> None:
    db = None
    try:
        job.log.append(f"Connecting to {body.host}:{body.port}/{body.database}")
        try:
            db = await _in_thread(connect, body)
            source = await _in_thread(HLstatsSource, db, body.hlstats_server_id, body.prefix, body.player_scope)
        except ValueError:
            raise
        except Exception as error:                          # noqa: BLE001 - the same rule as the listing
            logger.warning("HLstats import %s: could not read %s:%s/%s: %s", job.id, body.host, body.port,
                           body.database, error)
            raise RuntimeError(CONNECT_FAILED) from None
        job.log.append(f"HLstats server {body.hlstats_server_id}, game '{source.game}' ({source.schema.version()})")
        live = _snapshot(server)
        options = ImportOptions(existing=body.existing, with_ips=body.with_ips, with_events=body.with_events,
                                dry_run=body.dry_run, live=live)
        importer = await _in_thread(HLstatsImporter, context.repository, server.id, server.short_name,
                                    source, options, job.log.append, job.cancel)
        job.report = importer.report
        report = await _in_thread(importer.run)
        if not body.dry_run:
            errors = await _apply_live(server, report.live)
            job.log.extend(errors)
            if report.live:
                job.log.append(f"{len(report.live)} value(s) set in memory (loaded entities)")
            refreshed = await _refresh_loaded_meanwhile(context, server, set(live))
            if refreshed:
                job.log.append(f"{refreshed} entity/entities loaded during the import read again")
            server.entity_manager.info_manager.ladders_stale = True     # the players' badges follow with the next flush
        else:
            job.log.append("Dry run: nothing was written")
        job.status = "cancelled" if job.cancel.is_set() else "done"
    except Exception as error:                              # noqa: BLE001 - the job says what failed
        logger.exception("HLstats import %s failed", job.id)
        job.status = "failed"
        job.error = str(error)
        job.log.append(f"Failed: {error}")
    finally:
        job.finished_at = utcnow()
        if db is not None:
            await _in_thread(close, db)
