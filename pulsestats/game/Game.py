"""
game/Game.py

A Game ("css", "tf2") is metadata plus the servers that run it.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.server.Server import Server


class Game:
    def __init__(
        self,
        pulsestats_handler: PulseStatsHandler,
        id: int,
        name: str,
        short_name: str,
        hidden: bool = False,
        image: str | None = None,
        thumbnail: str | None = None,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.id = id
        self.name = name
        self.short_name = short_name
        self.hidden = hidden
        # paths/URLs the website renders: `image` is the artwork, `thumbnail` the small logo
        self.image = image
        self.thumbnail = thumbnail
        self.servers: dict[int, Server] = {}

    def add_server(self, server: Server) -> None:
        self.servers[server.id] = server

    def remove_server(self, server: Server) -> None:
        self.servers.pop(server.id, None)

    def __str__(self) -> str:
        return f"{self.name} ({self.short_name})"
