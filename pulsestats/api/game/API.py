"""
api/game/API.py

Entry point of every request a game server sends after the handshake.
* Every request gets a reply (success or error), unless the plugin sends `"ack": false` (fire-and-forget).
* Only RequestError/ValueError messages are sent back; any other exception is logged with its traceback and answered
  with a generic message.
* A request without a non-negative `request_id` gets the next number of `server.last_request_id`.
"""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

from pulsestats.api.game.Request import RequestError, Response
from pulsestats.core.Batch import PUSHED_PAUSE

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

        # #753: the pause a push or a trigger was sent under. Anything but a unix time is no answer at all.
        pushed = data.get("paused_since")
        token = PUSHED_PAUSE.set(pushed if isinstance(pushed, int) and not isinstance(pushed, bool)
                                 and 0 <= pushed < 2 ** 31 else None)
        try:
            await server.catch_up_resume()
            response = await request.run()
        except (RequestError, ValueError) as e:
            self.logger.warning("Request %s failed for server %s: %s", request_id, server, e)
            return self._error(request_id, str(e)) if wants_reply else None
        except Exception:
            self.logger.exception("Request %s crashed for server %s", request_id, server)
            return self._error(request_id, "Internal server error") if wants_reply else None
        finally:
            PUSHED_PAUSE.reset(token)

        if not wants_reply:
            return None
        if response is None:
            response = Response(request_id, True, {})
        return response.to_dict()

    @staticmethod
    def _error(request_id: int, message: str) -> dict[str, Any]:
        return Response(request_id, False, error={"message": message}).to_dict()
