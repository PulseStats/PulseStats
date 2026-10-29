"""
api/API.py

[FIX] handle_server_request() returned `request.run()` directly and the caller only answered when it
returned something -> requests that returned None (push/get/trigger) never got a reply. Now EVERY request
gets a reply (success or error) unless the plugin explicitly sends `"ack": false` (fire-and-forget).
[FIX] If request_id was present but negative, `request_id` stayed -1 and no auto id was generated.
[FIX] Unexpected exceptions leaked their text to the game server ("{e}"). Now only RequestError/ValueError
messages are sent back; anything else is logged with a traceback and answered with a generic message.
[CHANGED] async (requests touch the database through worker threads).
[KEPT] your auto-increment id (`server.last_request_id`) for requests that don't carry a request_id.
"""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

from pulsestats.api.game.Request import RequestError, Response

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.server.Server import Server


class API:
    def __init__(self, pulsestats_handler: PulseStatsHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler: PulseStatsHandler = pulsestats_handler

    async def handle_server_request(self, server: Server, data: dict) -> dict | None:
        """Returns the response dict to send, or None when the plugin asked for no reply."""
        raw_id = data.get("request_id")
        if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id >= 0:
            request_id = raw_id
            server.last_request_id = request_id
        else:
            request_id = server.last_request_id + 1
            server.last_request_id = request_id

        wants_reply = data.get("ack", True) is not False

        request = self.pulsestats_handler.request_manager.create(request_id, server, data)
        if request is None:
            self.logger.warning("Server %s sent an unknown request.", server)
            return self._error(request_id, "Unknown request") if wants_reply else None

        try:
            response = await request.run()
        except (RequestError, ValueError) as e:
            self.logger.warning("Request %s failed for server %s: %s", request_id, server, e)
            return self._error(request_id, str(e)) if wants_reply else None
        except Exception:
            self.logger.exception("Request %s crashed for server %s", request_id, server)
            return self._error(request_id, "Internal server error") if wants_reply else None

        if not wants_reply:
            return None
        if response is None:
            response = Response(request_id, True, {})
        return response.to_dict()

    @staticmethod
    def _error(request_id: int, message: str) -> dict[str, Any]:
        return Response(request_id, False, error={"message": message}).to_dict()
