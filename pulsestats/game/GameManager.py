"""
game/GameManager.py
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pulsestats.game.Game import Game

if TYPE_CHECKING:
    from pulsestats.core.PulseStatsHandler import PulseStatsHandler


class GameManager:
    def __init__(self, pulsestats_handler: PulseStatsHandler):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.pulsestats_handler = pulsestats_handler
        self.games: dict[int, Game] = {}

    def fetch_games(self, rows: list[dict] | None = None) -> None:
        """
        Load the games table. Called again on a running daemon (the web API, after creating a game, passes the rows
        it read in a worker thread), it only ADDS the games that are new and refreshes the metadata of the others in
        place: replacing a Game object would orphan the servers registered on it (flush_all walks game.servers).
        """
        if rows is None:
            rows = self.pulsestats_handler.repository.load_games()
        added = 0
        for row in rows:
            fields = dict(name=row["name"], short_name=row["short_name"], hidden=bool(row["hidden"]),
                          image=row["image"], thumbnail=row.get("thumbnail"))
            game = self.games.get(row["id"])
            if game is not None:
                for key, value in fields.items():
                    setattr(game, key, value)
                continue
            self.games[row["id"]] = Game(self.pulsestats_handler, id=row["id"], **fields)
            added += 1
        self.logger.info("%d game(s) loaded (%d new)", len(self.games), added)

    def get_game_by_id(self, game_id: int) -> Game | None:
        return self.games.get(game_id)

    def get_game_by_short_name(self, short_name: str) -> Game | None:
        for game in self.games.values():
            if game.short_name == short_name:
                return game
        return None

    async def flush_all(self) -> None:
        # snapshots: the web API can add or remove a game or a server while a flush awaits
        for game in list(self.games.values()):
            for server in list(game.servers.values()):
                try:
                    await server.flush()
                except Exception:
                    self.logger.exception("[%s] flush failed (will retry)", server.short_name)
