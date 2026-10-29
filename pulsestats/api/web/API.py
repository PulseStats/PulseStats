"""
[Planned]
Still in progress, unfinished...
"""
from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING, Any

import fastapi
import uvicorn
from pydantic import BaseModel

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler


app = fastapi.FastAPI()


DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 5000,
    "reload": False
}

pulsestats_handler: PulseStatsHandler | None = None


def start_api(handler: PulseStatsHandler) -> asyncio.Task | None:
    if handler is None:
        return None

    global pulsestats_handler, app
    pulsestats_handler = handler

    config = pulsestats_handler.config.get("WebAPI") or DEFAULT_CONFIG

    host: str = config.get("host", DEFAULT_CONFIG.get("host"))
    port: int = config.get("port", DEFAULT_CONFIG.get("port"))
    reload: bool = config.get("reload", DEFAULT_CONFIG.get("reload"))

    app_target = "API:app" if reload else app

    uvicorn_config = uvicorn.Config(
        app=app_target,
        host=host,
        port=port,
        reload=reload
    )

    app_server = uvicorn.Server(uvicorn_config)
    return asyncio.create_task(app_server.serve(), name="webapi")
