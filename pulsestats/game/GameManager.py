"""
game/GameManager.py
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from pulsestats.game.Game import Game

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler
    from pulsestats.server.Server import Server


class GameManager:
    def __init__(self, pulsestats_handler: PulseStatsHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.games: dict[int, Game] = {}

    def fetch_games(self) -> None:
        rows = self.pulsestats_handler.repository.load_games()
        for row in rows:
            game = Game(
                self.pulsestats_handler, id=row["id"], name=row["name"], short_name=row["short_name"],
                hidden=bool(row["hidden"]), image=row["image"],
            )
            self.games[game.id] = game
        self.logger.info("%d game(s) loaded", len(self.games))

    def get_game_by_id(self, game_id: int) -> Game | None:
        return self.games.get(game_id)

    def get_game_by_short_name(self, short_name: str) -> Game | None:
        for game in self.games.values():
            if game.short_name == short_name:
                return game
        return None

    async def flush_all(self) -> None:
        for game in self.games.values():
            for server in game.servers.values():
                try:
                    await server.flush()
                except Exception:
                    self.logger.exception("[%s] flush failed (will retry)", server.short_name)
