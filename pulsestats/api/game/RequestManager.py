"""
api/RequestManager.py

[FIX] Nothing ever called `register()`, so create() always returned None and every request was
"Unknown request". The handler now registers the request types (see PulseStatsHandler.__init__).
[FIX] `from src2.pulsestats...` imports (package root typo) -> `pulsestats`.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pulsestats.api.game.Request import Request

if TYPE_CHECKING:
    from pulsestats.server.Server import Server


class RequestManager:
    def __init__(self, pulsestats_handler):
        self.pulsestats_handler = pulsestats_handler
        self.logger = logging.getLogger(self.__class__.__name__)
        self._requests: dict[str, type[Request]] = {}

    def register(self, method: str, request_type: type[Request]) -> None:
        method = method.lower()
        if method in self._requests:
            raise ValueError(f"Request method '{method}' is already registered.")
        self._requests[method] = request_type

    def create(self, request_id: int, server: Server, data: dict) -> Request | None:
        method = data.get("method")
        if not isinstance(method, str):
            return None
        request_type = self._requests.get(method.lower())
        if request_type is None:
            return None
        return request_type(request_id, server, data)
