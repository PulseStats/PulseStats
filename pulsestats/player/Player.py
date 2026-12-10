"""
player/Player.py

A Player is an Entity of the built-in "player" type plus profile data (name, ip, first_joined, last_seen).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Collection, Mapping

from pulsestats.entity.Entity import Entity
from pulsestats.utils.common import is_bot_id


class Player(Entity):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.current_name: str = ""
        self.current_ip: str = ""
        self.first_joined: datetime | None = None
        self.last_seen: datetime | None = None
        self.hide_rank: bool = False
        self.hide_profile: bool = False

    @property
    def unique_id(self) -> str:
        """The player's key is the entity target_name (SteamID64 string)."""
        return self.target_name

    @property
    def display_name(self) -> str:
        return self.current_name or self.target_name

    @property
    def is_bot(self) -> bool:
        """
        Whether this player is a bot, which its id says: SourceMod authorizes one as "BOT".

        Derived rather than stored, the same way EventManager resolves a role it has no session for - a bot's
        id is the only thing that tells it apart, and an entity outlives the session that created it.
        """
        return is_bot_id(self.target_name)

    def apply_profile(self, row: Mapping[str, Any] | None) -> None:
        """Copy the `pulsestats_players` row onto this object."""
        if not row:
            return
        self.current_name = row.get("current_name") or self.current_name
        self.current_ip = row.get("current_ip") or self.current_ip
        self.first_joined = row.get("first_joined") or self.first_joined
        self.last_seen = row.get("last_seen") or self.last_seen
        self.hide_rank = bool(row.get("hide_rank", self.hide_rank))
        self.hide_profile = bool(row.get("hide_profile", self.hide_profile))

    def _base_context(self, stat_keys: Collection[str] | None = None) -> dict[str, Any]:
        context = super()._base_context(stat_keys)
        context["current_name"] = self.current_name or self.target_name
        context["unique_id"] = self.unique_id
        # so any rule or notification with a player role can say `not player.is_bot` / `attacker.is_bot`,
        # instead of each event having to carry a flag of its own (player_connect's `is_bot` payload field is
        # only on that one event) or a pack spelling out startswith(player.target_name, 'BOT')
        context["is_bot"] = self.is_bot
        return context
