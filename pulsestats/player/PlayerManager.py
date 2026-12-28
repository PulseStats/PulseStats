"""
player/PlayerManager.py

One PlayerManager per SERVER: it knows who is online RIGHT NOW on that server (sessions).
The persistent part (stats, profile) is the Player entity of this server.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Mapping, TYPE_CHECKING

import geoip2

from pulsestats.core.Batch import EVENT_LAG
from pulsestats.Constants import (
    CLAN_ENTITY_TYPE,
    CLAN_HEADLINE_INFO,
    CLAN_MEMBERS_INFO,
    CLAN_NAME_INFO,
    CLAN_TAG_INFO,
    CLAN_URL_INFO,
    COUNTRY_ENTITY_TYPE,
    OFFLINE_PLAYER_TTL_SECONDS,
    PLAYER_CLAN_INFO,
    PLAYER_TEAM_INFO,
)
from pulsestats.player.Player import Player
from pulsestats.resolvers.ContextResolver import LazyView
from pulsestats.utils.common import (
    ANONYMOUS_ID_PREFIX,
    VersionedDict,
    is_anonymous_id,
    is_bot_id,
    steam_account_id,
    utcnow,
)
from pulsestats.utils.geoip import lookup_country

if TYPE_CHECKING:
    from pulsestats.server.Server import Server

# SourceMod reports these instead of a real id; they are NOT unique per person, so never track them.
_UNTRACKABLE_IDS = {"STEAM_ID_PENDING", "STEAM_ID_LAN", "STEAM_ID_STOP_IGNORING_RETVALS", "", "0"}

# How a session's player was known (#737, ServerConfig `UnvalidatedPlayers`). Steam validated the id, or it did not
# and the session is one of the server's choice for such a client: attached by the client's address to the one player
# it belongs to, or counted under the id the client gave. The column pulsestats_player_sessions.identified_by stores
# NULL for the first and the name of the others. `anonymous` is no session: the reply of an `unvalidated` push only.
IDENTITY_STEAM = "steam"
IDENTITY_IP_MATCH = "ip_match"
IDENTITY_UNVALIDATED = "unvalidated"
IDENTITY_ANONYMOUS = "anonymous"

# The values of `UnvalidatedPlayers`: what is done with a human Steam has not validated (pulsestats_core asks 10 s
# after they joined, once they are in game).
UNVALIDATED_OFF = 0             # ignored, as before #737
UNVALIDATED_IP_MATCH = 1        # the default: attached to the one recent, visible, offline player with their address
UNVALIDATED_ANONYMOUS = 2       # no profile, no session; the events they are in count for the others
UNVALIDATED_ID = 3              # counted under the SteamID their client gave (spoofable)
UNVALIDATED_MODES = (UNVALIDATED_OFF, UNVALIDATED_IP_MATCH, UNVALIDATED_ANONYMOUS, UNVALIDATED_ID)

# An address is somebody's only for so long: a dynamic one is given to somebody else within days or weeks, and the
# player who last had it would then be credited with a stranger's visit. A player not seen for this long is no match.
IP_MATCH_MAX_AGE_DAYS = 30
ANONYMOUS_NAMES_KEPT = 256
# #737: how long the core has to take an id offered for a client Steam has not validated (it answers at once: the
# offer only waits for the reply to reach it and its `connect` to come back)
OFFER_SECONDS = 60.0

# A player's cl_clanid is theirs to set, as often as their client sends it, and every new value was a clan row, a
# clan kept in memory and Steam lookups: a client cycling it flooded all three. A player's clan now changes once
# per this many seconds, reconnects included; a change that comes sooner waits for its turn, the latest one wins.
CLAN_CHANGE_SECONDS = 300.0


def _clan_text(value: Any, limit: int) -> str:
    """A tag or a group name the game sent: printable, trimmed, at most `limit` characters."""
    return "".join(c for c in str(value or "") if ord(c) >= 32).strip()[:limit]


# re-exported: it lives in utils/common so Player can answer `is_bot` without importing this module
__all__ = ["PlayerManager", "PlayerSession", "is_anonymous_id", "is_bot_id", "normalize_unique_id"]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def normalize_unique_id(raw: Any) -> str | None:
    """The player id as a string (a SteamID64 may come as a number), or None when it cannot identify one person."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        raw = str(raw)
    if not isinstance(raw, str):
        return None
    unique_id = raw.strip()
    if unique_id in _UNTRACKABLE_IDS or len(unique_id) > 64:
        return None
    if is_anonymous_id(unique_id):
        return None                 # an unvalidated client named only for the others' sake (#737): nobody's id
    return unique_id


@dataclass
class PlayerSession:
    """A player connected to ONE server right now (connection data, not persistent)."""
    unique_id: str
    name: str
    ip: str
    userid: int | None
    is_bot: bool
    player: Player | None          # None for a bot while IncludeBotsPlayers is off
    connected_at: float
    # session bookkeeping (see pulsestats_player_sessions)
    db_id: int | None = None                                   # row id in pulsestats_player_sessions
    state: str = "active"                                      # active | afk | spec (the plugin pushes changes)
    state_since: float = 0.0                                   # monotonic time the current state began
    # Whether they are alive in the round right now (the plugin pushes it: `player_spawn` and `player_death`).
    # False until a push says otherwise: somebody who just connected is in no round yet, and claiming they are
    # alive would let a rule reward them for a round they are not in. The connect itself says it (`alive`) for
    # somebody announced in the middle of a round.
    is_alive: bool = False
    seconds: dict = field(default_factory=lambda: {"active": 0.0, "afk": 0.0, "spec": 0.0})
    # which side of the game they are on, and since when - the same accounting as `state` above, one level
    # down: active/afk/spec is what they are doing, the team is who they are doing it for. Empty = on none.
    team: str = ""
    team_since: float = 0.0
    team_seconds: dict = field(default_factory=dict)            # target_name -> seconds on it this session
    # What this visit started from, so what it has DONE can be answered without a period (#209). A map period
    # answers "this map", which is not the same question as "since I sat down": a player who joined mid-map and
    # stayed for three has no period that covers their visit. Taken once, at connect, and kept across a resume.
    start_stats: dict = field(default_factory=dict)             # stat_key -> value when they connected
    start_rank: int = 0                                         # their place in the server's ranking then (0: none)
    # the snapshot was taken on a resume (a daemon restart mid-visit), so it covers from there, not from the
    # moment they sat down - `get session` says so rather than overstating what it knows
    start_is_resume: bool = False
    active_counted: int = 0            # its active seconds the open periods have already (PeriodManager.count_active)
    # remove_player() is ending this visit: a second call must not fire its player_disconnect again
    closing: bool = False
    # The ranking pause of an event (#753): its seconds are no part of the visit's. `paused_seconds` is the time
    # of the pauses that ended, `paused_since` the monotonic start of the one on now (None: none). A span (a
    # state, a team) remembers the paused time there was when it began (`*_paused`), so what it adds up is its
    # length minus the pause that fell inside it - whatever it started before, during or after.
    paused_seconds: float = 0.0
    paused_since: float | None = None
    state_paused: float = 0.0
    team_paused: float = 0.0
    # when the pause last began or ended (monotonic, 0: never): paused_clock() is right for any moment after it, so a
    # span is never backdated before it (PlayerManager.set_team, #736)
    pause_changed_at: float = 0.0
    # how this player was known (#737): Steam validated the id, or the session is the server's choice for a client
    # Steam has not validated (IDENTITY_IP_MATCH, IDENTITY_UNVALIDATED), which never rewrites the player's profile
    identity: str = IDENTITY_STEAM

    @property
    def trusted(self) -> bool:
        """Whether Steam validated who this is: only then may the visit change the player's profile."""
        return self.identity == IDENTITY_STEAM

    def paused_clock(self, now: float) -> float:
        """Every paused second of this visit up to `now`, the one going on included."""
        running = max(0.0, now - self.paused_since) if self.paused_since is not None else 0.0
        return self.paused_seconds + running

    def counted_span(self, since: float, paused_then: float, now: float) -> float:
        """The seconds from `since` to `now` the pause did not take (paused_then: paused_clock at `since`)."""
        return max(0.0, (now - since) - (self.paused_clock(now) - paused_then))

    def pause(self, now: float) -> None:
        """The ranking is paused: from `now` on (not before the visit began) nothing of this visit adds up."""
        if self.paused_since is None:
            self.paused_since = self.pause_changed_at = max(now, self.connected_at)

    def resume(self, now: float) -> None:
        if self.paused_since is not None:
            self.paused_seconds += max(0.0, now - self.paused_since)
            self.pause_changed_at = max(now, self.paused_since)
            self.paused_since = None

    def team_totals(self, now: float) -> dict[str, int]:
        """Seconds per team INCLUDING the one they are on right now, which is the whole point while they play."""
        seconds = dict(self.team_seconds)
        if self.team:
            seconds[self.team] = seconds.get(self.team, 0.0) + self.counted_span(self.team_since, self.team_paused, now)
        return {team: int(value) for team, value in seconds.items()}

    def totals(self, now: float) -> dict[str, int]:
        """
        Seconds per state INCLUDING the state the player is in right now. `active` is whatever is not afk/spec.
        The time the ranking was paused is in none of them, `total` included (#753).
        """
        seconds = dict(self.seconds)
        seconds[self.state] += self.counted_span(self.state_since, self.state_paused, now)
        total = max(0, int(now - self.connected_at - self.paused_clock(now)))
        afk, spec = int(seconds["afk"]), int(seconds["spec"])
        return {"total": total, "active": max(0, total - afk - spec), "afk": afk, "spec": spec}

    def to_context(self, now: float) -> dict[str, Any]:
        """
        What a rule reads as `<role>.session`: this visit, as it stands right now.

        A player entity is their whole history; the session is what they are doing on this server at this
        moment, which no stat can answer - alive or dead, active or away, which side, how long so far. It is
        every rule's `player.is_alive` as well as `player.session.state`, and the same object the notifications
        render from, so a message can say it without a stat holding it.

        What is deliberately NOT here:
        * `ip` - a rule's context is what notifications interpolate, and a chat line that prints somebody's
          address is a privacy problem a pack could create by accident. Nothing in a rule needs it.
        * `db_id` - the row id of pulsestats_player_sessions, which means nothing to a pack.
        * the monotonic clocks (`connected_at`, `state_since`, `team_since`) - they are not wall-clock times
          and comparing them to `now` in a rule would be wrong. The seconds below are what they are for, and
          `joined_at` is the wall-clock time worked out from them, the same clock as the rule's `now`.

        What the visit has DONE is here too (`stats`, `start`): the snapshot `get session` answers from, so a rule
        or a listener can say "5 kills since you joined" without a period. `stats` is a LazyView: it is in every
        player context of every event, and working out every stat's gain is only paid by what reads it.
        """
        totals = self.totals(now)
        state_seconds = int(max(0.0, now - self.state_since))
        team_seconds = self.team_totals(now)
        return {
            "unique_id": self.unique_id,
            "name": self.name,
            "userid": self.userid,
            "is_bot": self.is_bot,
            # how they were known (#737): "steam", or "ip_match" / "unvalidated" when Steam has not validated them
            "identity": self.identity,
            # the round: what the plugin pushes
            "is_alive": self.is_alive,
            # what they are doing, as the state machine above has it
            "state": self.state,
            "is_active": self.state == "active",
            "is_afk": self.state == "afk",
            "is_spec": self.state == "spec",
            # which side, and how long on each one this visit ({} when the pack has no teams)
            "team": self.team,
            "team_seconds": team_seconds,
            "current_team_seconds": team_seconds.get(self.team, 0) if self.team else 0,
            # total / active / afk / spec, the state they are in right now included
            "seconds": totals,
            # how long they have been in the state they are in now (afk for 300 s, active since...)
            "state_seconds": state_seconds,
            # when they connected, in unix seconds like the rule's `now` (not the monotonic clock above); from the
            # clock itself, since `total` leaves out a ranking pause
            "joined_at": int(time.time() - max(0.0, now - self.connected_at)),
            # what this visit has done: every numeric stat's gain since they connected (0 when it did not move)
            "stats": LazyView(self.stat_gains),
            # where it started from: the stats and the rank when they connected; `resumed` when the daemon
            # was restarted mid-visit and the numbers count from there instead
            "start": LazyView(lambda: {"stats": dict(self.start_stats), "rank": self.start_rank or None,
                                       "resumed": self.start_is_resume}),
        }

    def stat_gains(self) -> dict[str, Any]:
        """
        `<role>.session.stats`: how much each stored, numeric stat moved since the visit started (start_stats).

        Derived stats are not in the snapshot (they follow the others) and a stat that is not a number (a text,
        a flag) has no gain, so both are left out. A stat the pack added after they connected counts from its
        initial value, which is what it was worth to them before it existed.
        """
        player = self.player
        if player is None:
            return {}
        gains: dict[str, Any] = {}
        for definition in player.type.stats.values():
            if definition.is_derived:
                continue
            key = definition.stat_key
            after = player.get_stat_value(key)
            before = self.start_stats.get(key, definition.initial_value)
            if _is_number(after) and _is_number(before):
                gains[key] = after - before
            elif _is_number(after):
                gains[key] = 0
        return gains

    def moved_stats(self) -> dict[str, dict[str, Any]] | None:
        """
        {stat_key: {"gained", "total"}} of the stats that moved this visit: what its row keeps (session_stats, 038).
        None when there is no snapshot to count from.
        """
        if self.player is None or not self.start_stats:
            return None
        return {key: {"gained": gained, "total": self.player.get_stat_value(key)}
                for key, gained in self.stat_gains().items() if gained}


class PlayerManager:
    def __init__(self, server: Server):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        # versioned (#263): who is counted is asked twice per event (MinPlayers, then server.players), and the
        # answer only changes when somebody connects or leaves, or when IncludeBotsPlayers is toggled
        self.sessions: VersionedDict = VersionedDict()
        self._counted: tuple[tuple[int, bool], list[PlayerSession]] | None = None
        # who MinPlayers counts (MinPlayersActive, MinPlayersBot) also changes when somebody goes AFK or to the
        # spectators: set_state moves _state_version, and the count is worked out again only then
        self._state_version = 0
        self._min_players: tuple[tuple[int, int, bool, bool], int] | None = None
        self._by_userid: dict[int, str] = {}
        # avatar lookups in flight: a task nothing holds a reference to can be garbage collected mid-await
        self._avatar_tasks: set[asyncio.Task] = set()
        # clans (#304): when each player's clan last changed (CLAN_CHANGE_SECONDS), the change waiting for its turn
        # and the task that applies it, and the clans being looked up on Steam right now (evict_unused_clans)
        self._clan_changed: dict[str, float] = {}
        self._clan_left: dict[str, str] = {}               # the clan each of them left since, for none
        self._clan_pending: dict[str, Any] = {}
        self._clan_tasks: set[asyncio.Task] = set()
        self._clan_lookups: set[str] = set()
        # bot sessions that started while IncludeBotsPlayers was off, so they have no player entity. The setting
        # can be turned on while the server is running: adopt_bots() gives them one without a daemon restart.
        self._bots_without_entity: set[str] = set()
        # #737, UnvalidatedPlayers 2: the names of the clients Steam has not validated that the events name
        # `ANON_<userid>` - no session, no entity, only what a rule or a message reads in their place
        # (anonymous_standin). Kept after they leave, the last ANONYMOUS_NAMES_KEPT of them: their last events can
        # come after their disconnect (the core sends events and player pushes on their own).
        self._anonymous: dict[str, str] = {}
        # #737: the ids offered for a client Steam has not validated (modes 1 and 3), by userid, until the core
        # takes one with its `connect`: {userid: (unique_id, identity, generation of the setting, monotonic time)}.
        # The generation (ServerConfig.generation_of) moves at every change of UnvalidatedPlayers' value, so an offer
        # made under 1 is not takeable after 1 -> 3 -> 1.
        self._offers: dict[int, tuple[str, str, int, float]] = {}
        # #737: the ids whose guessed session here ended because that player connected validated on another server
        # (release_guess): the client still under it on this server is not them, and its events are not credited
        # to them (EventManager._resolve_role) until that id has a session here again. The last 256 are kept.
        self._released: dict[str, None] = {}
        # the closes the database refused (it was down): the arguments of close_player_session, for retry_closes()
        self._unclosed: list[tuple[int, datetime, dict, dict | None]] = []
        self._warned_mode: Any = None

    # ----------------------------------------------------------------------------------
    @property
    def counted_count(self) -> int:
        """
        How many players are on the server, which is not the same as how many sessions there are.

        A bot counts only when `IncludeBotsPlayers` is on. With it off a bot has no player entity, nothing it
        does is recorded and nobody can look it up afterwards, so counting it would announce "12/64 players" for
        a server one person is alone on - and `counted_players` below leaves those bots out of who is online for
        the same reason, so the number and the list always agree.
        """
        return len(self._counted_sessions())

    @property
    def min_players_count(self) -> int:
        """
        How many players `MinPlayers` is compared with - not the same answer as `counted_count`.

        `MinPlayersBot` (off by default) decides whether a bot is one, whatever `IncludeBotsPlayers` says: a bot
        with stats of its own is still not somebody a quiet server is waiting for, and filling a server with bots
        must not be what turns its stats on. `MinPlayersActive` (on by default) counts only those who are playing:
        somebody AFK or spectating is on the server, but nobody is playing against them.
        """
        config = self.server.config
        active_only = bool(config.get("MinPlayersActive", True))
        with_bots = bool(config.get("MinPlayersBot", False))
        key = (self.sessions.version, self._state_version, active_only, with_bots)
        if self._min_players is None or self._min_players[0] != key:
            count = sum(1 for session in self.sessions.values()
                        if (with_bots or not session.is_bot) and (not active_only or session.state == "active"))
            self._min_players = (key, count)
        return self._min_players[1]

    def counted_players(self) -> list[PlayerSession]:
        """The sessions `counted_count` counts, oldest connection first - who is on the server, in order."""
        return list(self._counted_sessions())

    def _counted_sessions(self) -> list[PlayerSession]:
        """
        The sorted list itself, rebuilt only when it can have changed (#263): a session added or removed (the
        dict's version) or IncludeBotsPlayers flipped. Before, every event filtered and sorted every session twice.
        Callers outside get a copy (counted_players), because this one is shared.
        """
        include_bots = bool(self.server.config.get("IncludeBotsPlayers", False))
        key = (self.sessions.version, include_bots)
        if self._counted is None or self._counted[0] != key:
            sessions = [s for s in self.sessions.values() if not s.is_bot or include_bots]
            self._counted = (key, sorted(sessions, key=lambda session: session.connected_at))
        return self._counted[1]

    def find(self, raw: Any) -> PlayerSession | None:
        """`raw` is a unique_id (str) or a userid (int), as events may send either."""
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            unique_id = self._by_userid.get(raw)
            return self.sessions.get(unique_id) if unique_id else None
        if isinstance(raw, str):
            return self.sessions.get(raw)
        return None

    def get_player(self, unique_id: str) -> Player | None:
        session = self.sessions.get(unique_id)
        return session.player if session else None

    def is_online(self, unique_id: str) -> bool:
        return unique_id in self.sessions

    def is_guessed(self, unique_id: str) -> bool:
        """
        #737: whether that player's session here was opened without Steam's word (an IP match, an unvalidated id).
        Somebody else may be playing under their id: it does not make the player themself "active" (the panel's
        activity) - their last validated visit does.
        """
        session = self.sessions.get(unique_id)
        return session is not None and not session.trusted

    # ----------------------------------------------------------------------------------
    async def add_player(
        self, unique_id: Any, name: Any, ip: Any = "", userid: int | None = None, is_bot: bool = False,
        resumed: bool = False, clan_id: Any = None, clan_tag: Any = None, clan_name: Any = None,
        alive: bool = False, identity: str = IDENTITY_STEAM,
    ) -> PlayerSession | None:
        """
        Called when the plugin reports a client as connected+authorized. Returns None if rejected.

        `resumed` is the plugin announcing again somebody it had already announced: the daemon restarted, the
        connection dropped and came back, or the plugin was reloaded. Their session ended with the old connection
        and a new one opens exactly as for a join - the session row, the open periods, the avatar - but nobody
        connected, so the built-in `player_connect` is not fired: no connection is counted, no greeting is sent to
        the chat again and no rule that resets a player on joining runs in the middle of their visit.

        `alive` is how the session starts. Somebody announced in the middle of a round is alive already, and the
        plugin only pushes a change: without it they were dead here, in every round, until they died and spawned
        again. It is not a change, so it does not fire `player_alive`.

        `identity` is how the player is known (#737): IDENTITY_STEAM, or the id the server's `UnvalidatedPlayers`
        offered for a client Steam has not validated (add_unvalidated), which the core takes with this connect.
        It opens only on such an offer, still valid, for that userid, and while that player is online nowhere.
        Such a session never rewrites the player's profile - name, address, alias history, country, clan,
        picture - nor their `last_seen`, because it is a guess or an id nobody checked; a player seen for the
        first time still gets a name.
        """
        raw_id, unique_id = unique_id, normalize_unique_id(unique_id)
        if unique_id is None:
            self.logger.debug("Ignoring untrackable player id %r", raw_id)
            return None

        name = "".join(c for c in str(name or "") if ord(c) >= 32)[:128] or unique_id
        try:
            ip = str(ipaddress.ip_address(str(ip or "").split(":")[0] if str(ip).count(":") == 1 else str(ip or "")))
        except ValueError:
            ip = ""
        if isinstance(userid, bool) or not isinstance(userid, int):
            userid = None
        is_bot = bool(is_bot) or is_bot_id(unique_id)

        trusted = identity == IDENTITY_STEAM
        if trusted:
            if userid is not None:
                self._offers.pop(userid, None)      # Steam validated them before the core took an offered id
            if not is_bot:
                # whoever another server guessed was this player is not them: that session ends there
                for other in self._other_servers():
                    await other.player_manager.release_guess(unique_id)
        elif not self._take_offer(unique_id, userid, identity):
            return None
        self._released.pop(unique_id, None)

        # a reconnect before the old disconnect was processed: drop the old session first
        if unique_id in self.sessions:
            await self.remove_player(unique_id)

        include_bots = bool(self.server.config.get("IncludeBotsPlayers", False))
        player: Player | None = None
        if not is_bot or include_bots:
            player = await self._load_player(unique_id, name, ip, trusted=trusted)
            if player is None:
                return None

        # Set the player's country.
        geoip_reader = self.server.pulsestats_handler.geoip_reader
        if trusted and not is_bot and ip and player is not None and geoip_reader is not None:
            try:
                geoip = await asyncio.to_thread(lookup_country, geoip_reader, ip)
                country_code = geoip.country.iso_code or ""
                country_name = geoip.country.name or ""
                if country_code:
                    entity_manager = self.server.entity_manager
                    country = await entity_manager.get_or_create_entity(COUNTRY_ENTITY_TYPE, country_code)
                    if country is None:
                        self.logger.warning("Could not create country entity %s", country_code)
                    else:
                        periods = self.server.period_manager
                        old_name, old_country = country.get_info_value("name"), player.get_info_value("country")
                        if not country.set_info_value("name", country_name):
                            self.logger.warning("Country entity type has no writable 'name' info")
                        else:
                            periods.count_info_change(country, "name", old_name, country_name)
                        if not player.set_info_value("country", country_code):
                            self.logger.warning("Player entity type has no writable 'country' info")
                        else:
                            periods.count_info_change(player, "country", old_country, country_code)
            except geoip2.errors.AddressNotFoundError:
                self.logger.debug("Could not look up the country of %s: address not found", ip)
            except Exception:
                self.logger.exception("Could not look up the country of %s", ip)

        # their clan (#304): the Steam group they wear the tag of. None is a plugin that does not say, and then
        # whatever they had stays; "0" is no clan at all. The tag and the group's name are what the game says
        # (its ClanTagChanged): the clan's name while Steam does not answer.
        if trusted and player is not None and not is_bot and clan_id is not None:
            await self.change_clan(player, clan_id, clan_tag, clan_name)

        session = PlayerSession(unique_id, name, ip, userid, is_bot, player, time.monotonic())
        session.state_since = session.connected_at
        session.is_alive = alive
        session.identity = identity
        if self.server.stats_paused():
            session.pause(session.connected_at)               # #753: a visit that starts during it counts from its end
        if player is not None:                                  # one row per connection (humans only)
            try:
                session.db_id = await asyncio.to_thread(self.server.repository.open_player_session, self.server.id,
                                                        player.id, utcnow(), None if trusted else identity)
            except Exception:
                self.logger.exception("Could not write the session of %s", unique_id)
        self.sessions[unique_id] = session
        if userid is not None:
            self._by_userid[userid] = unique_id
        if player is not None:
            # it plays in every open period - not during a ranking pause, whose end adds who is still there (#753)
            # (#753) both sides: the daemon's own pause too, which the resume ends by adding who is still there
            if not self.server.ranking_paused and not self.server.stats_paused():
                self.server.period_manager.add_player(player)
        else:
            # a bot nobody is counting yet: remember it, IncludeBotsPlayers may still be turned on mid-map
            self._bots_without_entity.add(unique_id)

        # Their Steam picture, if this installation looks them up. Started and forgotten on purpose: it is an
        # HTTP request to Steam, and a player joining a game server must not wait for one.
        if trusted and player is not None and not is_bot:
            task = asyncio.create_task(self.apply_steam_avatar(player), name=f"steam-avatar-{unique_id}")
            self._avatar_tasks.add(task)
            task.add_done_callback(self._avatar_tasks.discard)

        if resumed:
            # Announced again in the middle of a visit (a daemon restart, a dropped connection, a plugin
            # reload). What they did before that is unknowable - nothing stored a snapshot - so the session
            # counts from here and says so, which is better than counting from zero and calling it the visit.
            self.snapshot_session(session, await self.rank_of(player), resumed=True)
            await self.server.notify_counting()          # #254: one more player may be one enough to count
            return session
        # the built-in player_connect event (the session exists now, so the role resolves). The rank is the one
        # the session keeps as its starting place: computing it twice would be two queries for one number.
        rank = await self.rank_of(player)
        self.snapshot_session(session, rank)
        await self.server.event_manager.fire_builtin(
            "player_connect",
            {"player": unique_id, "name": name, "is_bot": is_bot, "rank": rank},
        )
        # #254: after the event, so a plugin that reacts to the connect sees the state it will push under
        await self.server.notify_counting()
        return session

    def snapshot_session(self, session: PlayerSession, rank: int = 0, resumed: bool = False) -> None:
        """
        Remember where this visit started: every stored stat of the player, and their place in the ranking.

        This is what makes `get session` possible (#209) - what somebody has done since they connected, which no
        period answers: a period is a map, a day or a week, and a visit is none of those. Derived stats are left
        out because they are computed from the others on every read, so their movement is already implied by
        the stats that moved.

        Called once per connection, and again when a session is *resumed* - the plugin announcing somebody it
        had already announced, after a daemon restart or a dropped connection. There is nothing to carry over
        then, so the snapshot is taken again and `start_is_resume` says the answer covers from there rather than
        from the moment they sat down.
        """
        player = session.player
        if player is None:
            return
        session.start_rank = max(0, int(rank or 0))
        session.start_is_resume = resumed
        session.start_stats = {definition.stat_key: player.get_stat_value(definition.stat_key)
                               for definition in player.type.stats.values() if not definition.is_derived}

    # ----------------------------------------------------------------------------------
    # A human Steam has not validated (#737, ServerConfig `UnvalidatedPlayers`)
    # ----------------------------------------------------------------------------------
    def unvalidated_mode(self) -> int:
        """
        This server's `UnvalidatedPlayers` right now: 0, 1 (the default), 2 or 3. Anything else reads as 0, the one
        value that gives nobody a profile or a count they would not have had before #737, and is logged once.
        """
        value = self.server.config.get("UnvalidatedPlayers", UNVALIDATED_IP_MATCH)
        if not isinstance(value, bool) and isinstance(value, (int, float)) and value in UNVALIDATED_MODES:
            return int(value)
        if value != self._warned_mode:
            self._warned_mode = value
            self.logger.warning("[%s] UnvalidatedPlayers is %r: it must be 0, 1, 2 or 3, read as 0 (ignored)",
                                self.server.short_name, value)
        return UNVALIDATED_OFF

    async def add_unvalidated(self, info: Mapping[str, Any]) -> dict[str, Any]:
        """
        The `unvalidated` push of pulsestats_core: a human is in game and Steam has not validated their id. What
        happens is this server's `UnvalidatedPlayers`, read now, and the reply says it, so the core takes the id the
        daemon chose for their events without knowing the rules:

          {"accepted": 1, "mode": 1, "identity": "ip_match", "unique_id": "7656..."}   offered: that player
          {"accepted": 1, "mode": 2, "identity": "anonymous", "unique_id": "ANON_12"}  a name for events, no session
          {"accepted": 1, "mode": 3, "identity": "unvalidated", "unique_id": "7656..."} offered: the id they gave
          {"accepted": 0, "mode": 1, "reason": "ambiguous"}                            nothing: they stay ignored

        An offered id is only a session once the core takes it, with a `connect` that says the identity
        (add_player): if Steam validates the client while this answer is on its way, the core announces who they
        really are instead, and nothing was opened, counted or written under the offer - not a connection, not
        a session row.

        `info`: {"userid", "name", "ip" (mode 1), "steamid" (the id the client announced, which Steam has not
        checked: mode 3's identity, and mode 1's counter-evidence), "alive", "resumed"}. A bot is never one of them.
        """
        mode = self.unvalidated_mode()
        reply: dict[str, Any] = {"accepted": 0, "mode": mode}
        userid = info.get("userid")
        if isinstance(userid, bool) or not isinstance(userid, int) or userid <= 0:
            return {**reply, "reason": "invalid"}
        if info.get("bot") is True:
            return {**reply, "reason": "bot"}
        if userid in self._by_userid:
            return {**reply, "reason": "online"}            # that client already has a session
        name = "".join(c for c in str(info.get("name") or "") if ord(c) >= 32)[:128]
        raw_ip = str(info.get("ip") or "")
        try:
            ip = str(ipaddress.ip_address(raw_ip.split(":")[0] if raw_ip.count(":") == 1 else raw_ip))
        except ValueError:
            ip = ""
        raw_id = info.get("steamid")
        text = raw_id.strip() if isinstance(raw_id, str) else ""
        # a SteamID64 and nothing else (never STEAM_ID_PENDING, STEAM_ID_LAN, a bot's name)
        announced = text if steam_account_id(text) is not None and str(int(text)) == text else None
        self._prune_offers()

        if mode == UNVALIDATED_OFF:
            return {**reply, "reason": "off"}
        if mode == UNVALIDATED_ANONYMOUS:
            unique_id = f"{ANONYMOUS_ID_PREFIX}{userid}"
            self._anonymous.pop(unique_id, None)
            self._anonymous[unique_id] = name or unique_id
            while len(self._anonymous) > ANONYMOUS_NAMES_KEPT:
                del self._anonymous[next(iter(self._anonymous))]
            return {**reply, "accepted": 1, "identity": IDENTITY_ANONYMOUS, "unique_id": unique_id}
        if mode == UNVALIDATED_IP_MATCH:
            if not ip:
                return {**reply, "reason": "no_address"}
            unique_id, reason = await self._ip_match(ip, announced)
            identity = IDENTITY_IP_MATCH
        else:
            unique_id, reason = (announced, None) if announced is not None else (None, "no_id")
            if unique_id is not None:
                reason = self._online_anywhere(unique_id) or await self._hidden(unique_id)
                if reason is not None:
                    unique_id = None
            identity = IDENTITY_UNVALIDATED
        if unique_id is None:
            self.logger.info("[%s] userid %d: Steam has not validated them and UnvalidatedPlayers %d does not count "
                             "them (%s)", self.server.short_name, userid, mode, reason)
            return {**reply, "reason": reason}
        self._offers[userid] = (unique_id, identity, self._setting_generation(), time.monotonic())
        self.logger.info("[%s] userid %d: Steam has not validated them, offered %s (%s)", self.server.short_name,
                         userid, unique_id, identity)
        return {**reply, "accepted": 1, "identity": identity, "unique_id": unique_id}

    def _prune_offers(self) -> None:
        limit = time.monotonic() - OFFER_SECONDS
        for userid in [userid for userid, offer in self._offers.items() if offer[3] < limit]:
            del self._offers[userid]

    def _take_offer(self, unique_id: str, userid: int | None, identity: str) -> bool:
        """
        Whether a `connect` that says an identity other than Steam may open (add_player): it takes the offer made
        for that userid (add_unvalidated) - the same id and identity, under the same value of the setting, less
        than OFFER_SECONDS ago - and that player is online nowhere since.
        """
        offer = self._offers.pop(userid, None) if userid is not None else None
        if offer is None or (offer[0], offer[1]) != (unique_id, identity) or offer[2] != self._setting_generation() \
                or offer[3] < time.monotonic() - OFFER_SECONDS:
            self.logger.info("[%s] userid %s: no valid offer of %s (%s), not opened", self.server.short_name, userid,
                             unique_id, identity)
            return False
        reason = self._online_anywhere(unique_id)
        if reason is not None:
            self.logger.info("[%s] userid %s: %s is %s since it was offered, not opened", self.server.short_name,
                             userid, unique_id, reason)
            return False
        return True

    def _setting_generation(self) -> int:
        """How many times UnvalidatedPlayers' value changed on this server (ServerConfig.generation_of)."""
        return self.server.config.generation_of("UnvalidatedPlayers")

    def _other_servers(self) -> list[Any]:
        servers = getattr(self.server.pulsestats_handler.server_manager, "servers", {}) or {}
        return [other for other in servers.values() if other is not self.server]

    async def release_guess(self, unique_id: str) -> bool:
        """
        That player connected validated on another server of this daemon (#737): a session here that only guessed
        it was them (an IP match, an unvalidated id) ends now, and the events the client still sends under that id
        here are no longer credited to them (`is_released`). The core of this server is not told: its client keeps
        the id until it leaves, Steam validates it, or the setting changes, and those events count for nobody.
        """
        session = self.sessions.get(unique_id)
        if session is None or session.trusted:
            return False
        await self.remove_player(unique_id)
        self._released.pop(unique_id, None)
        self._released[unique_id] = None
        while len(self._released) > ANONYMOUS_NAMES_KEPT:
            del self._released[next(iter(self._released))]
        self.logger.info("[%s] %s connected validated on another server: the session that guessed it here ended",
                         self.server.short_name, unique_id)
        return True

    def is_released(self, unique_id: str) -> bool:
        """Whether events naming that id here must not be credited to them (release_guess)."""
        return unique_id in self._released

    def _online_anywhere(self, unique_id: str) -> str | None:
        """'online' when that player has a session on this server or on another one of this daemon, else None."""
        for server in [self.server, *self._other_servers()]:
            if unique_id in server.player_manager.sessions:
                return "online"
        return None

    async def _hidden(self, unique_id: str) -> str | None:
        """'hidden' when that player hid their rank or their profile on this server, else None."""
        player_type = self.server.entity_manager.player_entity_type
        entity = await self.server.entity_manager.get_or_create_entity(player_type, unique_id, create=False) \
            if player_type is not None else None
        if entity is None:
            return None
        try:
            profile = await asyncio.to_thread(self.server.repository.load_player_profile, entity.id)
        except Exception:
            self.logger.exception("[%s] could not read a profile", self.server.short_name)
            return "error"
        return "hidden" if profile and (profile.get("hide_rank") or profile.get("hide_profile")) else None

    async def _ip_match(self, ip: str, announced: str | None = None) -> tuple[str | None, str | None]:
        """
        (the player a client with this address is, None) or (None, why there is none). The rules (#737):
          * exactly one player of this server has it as their last address: two or more is a shared address (a
            family, a flat, a LAN party, a carrier's NAT) and nobody can tell which of them it is;
          * that player has not hidden their rank or their profile: they chose not to be seen, and a guess must not
            put anybody else's play under their name;
          * their last Steam-validated visit is less than IP_MATCH_MAX_AGE_DAYS days old: an address is somebody
            else's after a while (`last_seen`, which only a validated visit writes);
          * they are online on no server of this daemon: then this client is somebody else on the same network;
          * the client announced no SteamID, or announced theirs: an announced id that is somebody else's (a
            sibling, a flatmate, a second account) is never attached to the owner of the address. The announced
            id is only ever a reason to refuse here, never the identity.
        A player's last address is only written by a visit Steam validated (_sync_profile), so a match is never
        made on an address a guess or an unvalidated id left.
        """
        player_type = self.server.entity_manager.player_entity_type
        if player_type is None:
            return None, "no_player_type"
        try:
            rows = await asyncio.to_thread(self.server.repository.players_with_ip, player_type.id, ip, 2)
        except Exception:
            self.logger.exception("[%s] could not look up a player by address", self.server.short_name)
            return None, "error"
        rows = [row for row in rows if not is_bot_id(row["target_name"])]
        if not rows:
            return None, "no_match"
        if len(rows) > 1:
            return None, "ambiguous"
        row = rows[0]
        if row.get("hide_rank") or row.get("hide_profile"):
            return None, "hidden"
        last_seen = row.get("last_seen")
        if not isinstance(last_seen, datetime) or \
                utcnow() - last_seen.replace(tzinfo=None) > timedelta(days=IP_MATCH_MAX_AGE_DAYS):
            return None, "stale"
        target_name = str(row["target_name"])
        if announced is not None and announced != target_name:
            return None, "other_account"
        reason = self._online_anywhere(target_name)
        if reason is not None:
            return None, reason
        return target_name, None

    async def confirm_validated(self, unique_id: Any) -> bool:
        """
        The `validated` push: Steam validated the client of a session opened by `UnvalidatedPlayers` after all,
        as the very account it was counted under. The visit goes on as it is - no second connection, nothing
        counted twice - and from now on it is a Steam-validated one: the session says so, and the profile takes
        the name and the address it was kept from. (Validated as ANOTHER account, the core ends this session and
        announces that one instead.)
        """
        session = self.sessions.get(normalize_unique_id(unique_id) or "")
        if session is None or session.trusted:
            return False
        previous, session.identity = session.identity, IDENTITY_STEAM
        try:
            if session.db_id is not None:
                await asyncio.to_thread(self.server.repository.set_session_identified_by, session.db_id, None)
            if session.player is not None and not session.is_bot:
                await self._sync_profile(session.player, session.name, session.ip)
        except Exception:
            self.logger.exception("Could not record that Steam validated %s", session.unique_id)
        self.logger.info("[%s] %s: Steam validated them as the account they were counted under (%s)",
                         self.server.short_name, session.unique_id, previous)
        return True

    def anonymous_standin(self, raw: Any) -> Player | None:
        """
        What the rules read for a role that names an unvalidated client (`ANON_<userid>`, UnvalidatedPlayers 2), or
        None when `raw` is not such a name.

        The event counts for everybody else it names, so the rules of the other side need somebody to read where
        this player would be: `victim.stats.skill` in a kill's skill formula, `victim.current_name` in its chat
        line, `variables.attacker_skill_delta` in the victim's. It is a fresh player of the player type with its
        initial values (the skill of a newcomer) that belongs to nobody: not cached in the type, no database row,
        never marked dirty. The rules of its role run on it and move its stats so that their variables and the
        messages of the others read right, and it is thrown away with the event (standin_context).

        Whatever UnvalidatedPlayers is now: an event played while it was 2 is still that, sent after a change or
        after the player left. Only the core of this server ever names somebody so.
        """
        if not is_anonymous_id(raw):
            return None
        unique_id = raw.strip()
        if not unique_id[len(ANONYMOUS_ID_PREFIX):].isdigit():
            return None
        player_type = self.server.entity_manager.player_entity_type
        if player_type is None:
            return None
        standin = Player(None, player_type, unique_id)
        standin.current_name = self._anonymous.get(unique_id, unique_id)
        return standin

    @staticmethod
    def standin_context(standin: Player) -> dict[str, Any]:
        """A stand-in as a rule reads it: a player context, `anonymous: true`, online when the event was played."""
        context = standin.to_context()
        context.update(anonymous=True, is_online=True)
        return context

    # ----------------------------------------------------------------------------------
    async def apply_steam_avatar(self, player: Player, force: bool = False) -> str | None:
        """
        Give a player their own Steam picture, and return the URL that was stored (None if nothing changed).

        The picture lives in the entity's `data.image`, which is the field the website draws and the field the
        panel edits by hand - so the two have to agree on who owns it:

        * `data.image_source` says who wrote it. `"manual"` is somebody with `entities.manage` choosing a picture
          in the panel, and the daemon never touches it again; `"steam"` is this.
        * `data.image_checked_at` is when Steam was last asked. A stored avatar is kept for
          `Steam.AvatarRefreshDays` (0 = for ever) rather than looked up on every connect, because a player who
          plays every evening is the same face every evening.

        `force` is the panel's refresh button: ask Steam now, whatever is stored and whoever wrote it.

        Returns None and changes nothing when there is no key, when the lookup fails, when Steam has no picture,
        or when the stored one is still current - all of which are normal, and none of which is worth a log line
        on a connect.
        """
        handler = self.server.pulsestats_handler
        avatars = handler.steam_avatars
        if not avatars.enabled or not (force or handler.config.get("Steam.Avatars", True)):
            return None
        if not str(player.target_name).isdigit():                  # a bot, or an id Steam cannot be asked about
            return None

        data = dict(player.data or {})
        if not force:
            if data.get("image_source") == "manual":
                return None
            if data.get("image") and not self._avatar_is_stale(data.get("image_checked_at")):
                return None
        if force:
            avatars.forget(player.target_name)

        url = await avatars.url(player.target_name)
        # read again: somebody may have chosen a picture in the panel while Steam was answering
        data = dict(player.data or {})
        if not force and data.get("image_source") == "manual":
            return None
        if not url:
            # remember that it was asked, so a player Steam has nothing for is not looked up on every connect
            data["image_checked_at"] = utcnow().isoformat()
            await self._store_entity_data(player, data)
            return None
        if data.get("image") == url and data.get("image_source") == "steam":
            data["image_checked_at"] = utcnow().isoformat()
            await self._store_entity_data(player, data)
            return url

        data.update({"image": url, "image_source": "steam", "image_checked_at": utcnow().isoformat()})
        await self._store_entity_data(player, data)
        return url

    def _avatar_is_stale(self, checked_at: Any) -> bool:
        """Whether a stored avatar is old enough to ask about again. `Steam.AvatarRefreshDays` 0 = never."""
        days = float(self.server.pulsestats_handler.config.get("Steam.AvatarRefreshDays", 14) or 0)
        if days <= 0:
            return False
        if not isinstance(checked_at, str):
            return True                                            # stored before this existed: ask once
        try:
            checked = datetime.fromisoformat(checked_at)
        except ValueError:
            return True
        return (utcnow() - checked.replace(tzinfo=None)).total_seconds() >= days * 86400

    async def _store_entity_data(self, player: Player, data: dict[str, Any]) -> None:
        """
        Write the entity's `data` column and the cached object together.

        `data` is the one column a flush never writes (it only writes stat and info values), so this UPDATE
        cannot be overwritten by one - the same reasoning the panel's own "name and image" edit relies on.
        """
        try:
            await asyncio.to_thread(self.server.repository.set_entity_data, player.id, data)
        except Exception:
            self.logger.exception("Could not store the picture of %s", player.target_name)
            return
        player.data = data

    # ----------------------------------------------------------------------------------
    async def rank_of(self, player: Player | None) -> int:
        """
        Where a player stands in this server's own leaderboard, for the `rank` of player_connect/player_disconnect.

        **0 means there is no rank**, not first place: a bot nobody counts, or a player type the pack gave no
        rankable stat at all. A notification has to say "welcome back, #42" only when there is a 42, so it
        reads `if event.rank` first.

        A first-time player is given the position their value *would* take rather than 0, which is the same
        answer their profile page shows: their stat already has the pack's initial value, so "where does this
        player stand" has a real answer before they have earned anything.

        The ranking is the one `get leaderboard` answers with - the server's `main_player_stat`, players hidden
        from the leaderboards left out - so the number somebody is greeted with is the number `!top` shows them.
        It is counted against the database plus this player's own in-memory value, the way the website counts a
        rank: a position as of the last flush rather than one that flushes every pending stat on the server
        because somebody joined.
        """
        if player is None:
            return 0
        definition = self.server.main_stat(player.type)
        if definition is None:
            return 0
        value = player.get_stat_value(definition.stat_key)
        if value is None:
            return 0
        # a bot the ranking leaves out (RankingShowBots) has no rank; a player who connects is active again
        rules = self.server.ranking_rules()
        if not rules.keeps(player.target_name, None):
            return 0
        try:
            return int(await asyncio.to_thread(
                self.server.repository.stat_rank, definition.id, definition.stat_type, value, player.id,
                rules=rules))
        except Exception:
            self.logger.exception("Could not read the rank of %s", player.target_name)
            return 0

    async def _load_player(self, unique_id: str, name: str, ip: str, trusted: bool = True) -> Player | None:
        """The player entity behind a session, with its profile row and alias history brought up to date."""
        entity_manager = self.server.entity_manager
        # #737: whether the server knew this id before this connect (see _sync_profile's untrusted branch)
        known = trusted or await entity_manager.get_or_create_entity(
            entity_manager.player_entity_type, unique_id, create=False) is not None
        entity = await entity_manager.get_or_create_entity(entity_manager.player_entity_type, unique_id)
        if not isinstance(entity, Player):
            return None
        await self._sync_profile(entity, name, ip, trusted, new_id=not known)
        return entity

    @property
    def has_bots_to_adopt(self) -> bool:
        """
        Whether `adopt_bots` has anything to look at: a bot session that started without a player entity.

        The event path asks this before every event (#264). Awaiting `adopt_bots` itself cost a coroutine and a
        config lookup on every event of every server, about 2% of the event, to find out in almost every case that
        there was nothing to do. This is one set's truthiness.
        """
        return bool(self._bots_without_entity)

    # ----------------------------------------------------------------------------------
    async def adopt_bots(self) -> int:
        """
        Give the connected bots that have no player entity the one IncludeBotsPlayers now says they should have.

        Every other place reads the setting live, so turning it on while the server was running used to do
        nothing for the bots already on it: their session was created with `player = None`, which left a kill
        with an unresolvable victim and silently dropped the stats until the daemon was restarted (issue #95).
        The event path calls this first, so the next event after the change already counts them.

        Only this direction needs doing: turning the setting back off is honoured by itself, because a bot is
        skipped by the role resolution whether or not it has an entity.
        """
        if not self._bots_without_entity or not self.server.config.get("IncludeBotsPlayers", False):
            return 0
        adopted = 0
        for unique_id in sorted(self._bots_without_entity):
            session = self.sessions.get(unique_id)
            if session is None or session.player is not None:
                self._bots_without_entity.discard(unique_id)
                continue
            player = await self._load_player(unique_id, session.name, session.ip)
            if player is None:
                self.logger.warning("Could not create the player entity of bot %s", unique_id)
                continue
            session.player = player
            self._bots_without_entity.discard(unique_id)
            # ...and what their visit started from, which until now was nothing at all (#209)
            self.snapshot_session(session, await self.rank_of(player))
            # the same two things a connect does once the entity exists: a session row and the open periods
            try:
                session.db_id = await asyncio.to_thread(
                    self.server.repository.open_player_session, self.server.id, player.id, utcnow())
            except Exception:
                self.logger.exception("Could not write the session of %s", unique_id)
            self.server.period_manager.add_player(player)
            adopted += 1
        if adopted:
            self.logger.info("[%s] %d bot(s) are counted from now on (IncludeBotsPlayers was turned on)",
                             self.server.short_name, adopted)
        return adopted

    async def _sync_profile(self, player: Player, name: str, ip: str, trusted: bool = True,
                            new_id: bool = False) -> None:
        """
        Update the profile row and the alias history (all database work in ONE worker-thread call).

        Not `trusted` (#737: Steam has not validated the client): nothing is written. The name, the address, the
        alias history and `last_seen` stay what Steam-validated visits left - an IP match is a guess and an
        unvalidated id can be anybody's, and neither may rename a player, give them somebody else's address (the
        address the next IP match would go by) or keep them "seen" (the IP match's 30 days, RankingInactiveDays
        and the activity read last_seen). Only an id the server never knew before this connect (`new_id`: no
        entity at all, so no player's name to protect) gets a profile row, with the client's name and no address.
        An id it knows with no profile row yet (an entity a late event created: a real player who has not played
        here validated) gets none: a client nobody vouched for does not name a player it is not proven to be; the
        row is that player's first validated visit's, or confirm_validated's.
        """
        repo = self.server.repository
        entity_id, known_ip = player.id, player.current_ip

        if not trusted:
            def untrusted() -> dict[str, Any] | None:
                profile = repo.load_player_profile(entity_id)
                if profile is None and new_id:
                    repo.upsert_player_profile(entity_id, name, "")
                return profile

            profile = await asyncio.to_thread(untrusted)
            player.apply_profile(profile)
            if profile is None and new_id:
                player.current_name = name
                player.last_seen = utcnow()
            return

        def work() -> dict[str, Any] | None:
            profile = repo.load_player_profile(entity_id)
            # ORDER MATTERS: the alias rows have a foreign key to the profile row, so the profile must
            # exist first (a first-time player would otherwise fail the foreign key).
            repo.upsert_player_profile(entity_id, name, ip or known_ip or (profile or {}).get("current_ip", "") or "")
            # alias history: every connect counts (times_used + 1), new names/ips create a row
            repo.record_player_change(entity_id, "name", name)
            if ip:
                repo.record_player_change(entity_id, "ip", ip)
            return profile

        profile = await asyncio.to_thread(work)
        player.apply_profile(profile)
        # the row was read BEFORE upsert_player_profile wrote last_seen = now: its date is their previous visit.
        # Kept, it told RankingRules.keeps (!rank) that a player back after RankingInactiveDays was still away.
        player.last_seen = utcnow()
        player.current_name = name
        if ip:
            player.current_ip = ip

    async def set_privacy(self, unique_id: Any, hide_rank: Any, hide_profile: Any) -> bool:
        """Persist a connected player's leaderboard and profile visibility preferences."""
        session = self.find(unique_id)
        if session is None or session.player is None or not session.trusted:
            return False            # #737: a client Steam has not validated does not choose for the profile
        if not isinstance(hide_rank, bool) or not isinstance(hide_profile, bool):
            raise ValueError("hide_rank and hide_profile must be booleans")

        await asyncio.to_thread(
            self.server.repository.update_player_privacy,
            session.player.id,
            hide_rank,
            hide_profile,
        )
        session.player.hide_rank = hide_rank
        session.player.hide_profile = hide_profile
        return True

    async def set_clan(self, unique_id: Any, userid: Any, clan_id: Any, clan_tag: Any = None,
                       clan_name: Any = None) -> bool:
        """
        A connected player changed the clan they wear the tag of (the plugin's `clan` push, #304), or the game told
        the plugin what that clan's tag and name are.
        """
        session = self.find(unique_id) if unique_id is not None else self.find(userid)
        if session is None or session.player is None or session.is_bot or not session.trusted:
            return False
        return await self.change_clan(session.player, clan_id, clan_tag, clan_name)

    async def change_clan(self, player: Player, clan_id: Any, clan_tag: Any = None, clan_name: Any = None) -> bool:
        """
        apply_clan, at most once per CLAN_CHANGE_SECONDS for each player. A change that comes sooner is kept and
        applied when its turn comes, if they are still connected; a later one replaces it. The clan they already
        have is not a change (it is looked up again at once, as before), and neither is leaving their clan: no row,
        no lookup, nothing to limit. Nor is coming back to the clan they just left: a game client can say it has none
        while it loads a map, then its clan again.
        """
        from pulsestats.utils.steam import clan_gid

        key = player.target_name
        gid = clan_gid(clan_id)
        old = player.get_info_value(PLAYER_CLAN_INFO)
        if gid is None or gid == (old or self._clan_left.get(key)):
            self._clan_pending.pop(key, None)              # what waited is moot: this is the latest
            if gid is None and old and key in self._clan_changed:
                self._clan_left[key] = old
            return await self.apply_clan(player, clan_id, clan_tag, clan_name)
        now = time.monotonic()
        last = self._clan_changed.get(key)
        if last is not None and now - last < CLAN_CHANGE_SECONDS:
            if key not in self._clan_pending:
                task = asyncio.create_task(self._apply_pending_clan(key, CLAN_CHANGE_SECONDS - (now - last)),
                                           name=f"clan-change-{key}")
                self._clan_tasks.add(task)
                task.add_done_callback(self._clan_tasks.discard)
            self._clan_pending[key] = (clan_id, clan_tag, clan_name)
            return False
        self._clan_changed[key] = now
        self._clan_left.pop(key, None)
        if len(self._clan_changed) > 256:                  # only the recent ones matter
            self._clan_changed = {k: t for k, t in self._clan_changed.items() if now - t < CLAN_CHANGE_SECONDS}
            self._clan_left = {k: gid for k, gid in self._clan_left.items() if k in self._clan_changed}
        return await self.apply_clan(player, clan_id, clan_tag, clan_name)

    async def _apply_pending_clan(self, key: str, delay: float) -> None:
        await asyncio.sleep(delay)
        if key not in self._clan_pending:
            return
        clan_id, clan_tag, clan_name = self._clan_pending.pop(key)
        session = self.sessions.get(key)
        if session is None or session.player is None:
            return                                         # they left: their next connect says which clan it is
        try:
            await self.change_clan(session.player, clan_id, clan_tag, clan_name)
        except Exception:
            self.logger.exception("Could not change the clan of %s", key)

    async def apply_clan(self, player: Player, clan_id: Any, clan_tag: Any = None, clan_name: Any = None) -> bool:
        """
        Point a player's `clan` info at their Steam group, creating the clan the first time anybody wears it,
        and have Steam fill in its name, link and picture in the background. Returns whether the info changed.

        `clan_tag` and `clan_name` are what the game says the group is called (apply_game_clan): the clan's name
        until Steam answers, and for good when it never does - the HLstats way, a clan called by its tag.

        A pack with no `clan` info on players has no clans: nothing is created for it.
        """
        from pulsestats.utils.steam import clan_gid

        definition = player.type.infos.get(PLAYER_CLAN_INFO)
        if definition is None and clan_gid(clan_id) is not None:
            # a schema made before clans has the clan type and nothing pointing at it: add what clans need, once
            if await self.server.entity_manager.ensure_builtin_infos():
                self.logger.info("[%s] added the infos clans need to this server's schema", self.server.short_name)
            definition = player.type.infos.get(PLAYER_CLAN_INFO)
        if definition is None:
            return False
        gid = clan_gid(clan_id)
        old = player.get_info_value(PLAYER_CLAN_INFO)
        periods = self.server.period_manager
        if gid is None:
            if not old:
                return False
            if player.set_info_value(PLAYER_CLAN_INFO, ""):
                periods.count_info_change(player, PLAYER_CLAN_INFO, old, "")
                return True
            return False

        clan = await self.server.entity_manager.get_or_create_entity(CLAN_ENTITY_TYPE, gid)
        if clan is None:
            self.logger.warning("Could not create the clan %s", gid)
            return False
        changed = False
        if old != gid and player.set_info_value(PLAYER_CLAN_INFO, gid):
            periods.count_info_change(player, PLAYER_CLAN_INFO, old, gid)
            changed = True
        await self.apply_game_clan(clan, clan_tag, clan_name)
        # Steam is asked again on every member's connect, so a clan the game named is named by Steam as soon as
        # Steam answers (SteamGroups keeps a failure for FAILURE_CACHE_SECONDS, not for good)
        task = asyncio.create_task(self.apply_clan_details(clan), name=f"steam-group-{gid}")
        self._avatar_tasks.add(task)
        task.add_done_callback(self._avatar_tasks.discard)
        return changed

    async def apply_game_clan(self, clan: Any, clan_tag: Any, clan_name: Any) -> bool:
        """
        Name a clan with what the game says: the tag its members wear and its Steam group's name, which a CS:S or
        CS:GO client sends the server itself (ClanTagChanged). A clan Steam never named - steamcommunity.com
        unreachable, a private group, an installation that cannot go out - is then called something rather than
        a SteamID64 everywhere.

        Steam has the last word: nothing here touches a clan Steam named (`steam_name`), a name or a tag Steam
        wrote, or a name somebody gave the clan by hand; and the next lookup that works replaces all of it
        (_apply_clan_details). Returns whether anything changed.
        """
        tag, name = _clan_text(clan_tag, 32), _clan_text(clan_name, 128)
        if not tag and not name:
            return False
        data = dict(clan.data or {})
        if data.get("steam_name"):
            return False
        periods = self.server.period_manager
        changed = False
        for key, value, mine in ((CLAN_NAME_INFO, name, "game_name"), (CLAN_TAG_INFO, tag, "game_tag")):
            if not value or key not in clan.type.infos:
                continue
            old = clan.get_info_value(key)
            # only a value nobody else wrote: empty, or the game's own from before
            if old in (None, "", data.get(mine)) and old != value and clan.set_info_value(key, value):
                periods.count_info_change(clan, key, old, value)
                changed = True
        shown = name or tag
        written = False
        if data.get("display_name") in (None, "", data.get("game_name")) and data.get("display_name") != shown:
            data["display_name"] = shown
            written = True
        if data.get("game_name") != shown or data.get("game_tag", "") != tag:
            data.update({"game_name": shown, "game_tag": tag})
            written = True
        if written:
            await self._store_entity_data(clan, data)
        return changed or written

    def refresh_clans(self) -> int:
        """
        Look every clan this server knows up on Steam again, in the background (one task per clan, which
        SteamGroups caches and never runs twice at once): the daemon's start, so a clan gets the infos a newer
        version keeps - its tag - without waiting for one of its members to connect. Returns how many.
        """
        clan_type = self.server.entity_manager.get_entity_type_by_code(CLAN_ENTITY_TYPE)
        if clan_type is None:
            return 0
        # one task per clan, but Steam is asked about SteamGroups.MAX_LOOKUPS of them at a time
        clans = [clan for clan in clan_type.entities.values() if str(clan.target_name).isdigit()]
        for clan in clans:
            task = asyncio.create_task(self.apply_clan_details(clan), name=f"steam-group-{clan.target_name}")
            self._avatar_tasks.add(task)
            task.add_done_callback(self._avatar_tasks.discard)
        return len(clans)

    async def apply_clan_details(self, clan: Any) -> None:
        """
        A clan's name and link from its Steam group, and its picture when this installation has a Web API key
        and nobody chose one by hand. Quiet on every failure: the clan keeps what it had.
        """
        groups = getattr(self.server.pulsestats_handler, "steam_groups", None)
        if groups is None:
            return
        self._clan_lookups.add(clan.target_name)
        try:
            await self._apply_clan_details(clan, groups)
        finally:
            self._clan_lookups.discard(clan.target_name)

    async def _apply_clan_details(self, clan: Any, groups: Any) -> None:
        # a clan type from before its tag, headline and member count were kept gets those infos here, the first
        # time a clan is looked up (a no-op once they exist): otherwise only a pack being applied added them
        await self.server.entity_manager.ensure_builtin_infos()
        details = None
        # Steam failing now is not Steam failing for good: a clan without its name shows its id everywhere, so
        # try again a few times (SteamGroups keeps a failure for only FAILURE_CACHE_SECONDS)
        for attempt in range(4):
            if attempt:
                await asyncio.sleep(groups.FAILURE_CACHE_SECONDS + 5)
            try:
                details = await groups.details(clan.target_name)
            except Exception:
                self.logger.exception("Could not look up the Steam group %s", clan.target_name)
                return
            if details or self._named_by_steam(clan):
                break                                    # found, or it already has a name from an earlier lookup
        if not details:
            return
        periods = self.server.period_manager
        members = details.get("members")
        for key, value in ((CLAN_NAME_INFO, details.get("name")), (CLAN_URL_INFO, details.get("url")),
                           (CLAN_TAG_INFO, details.get("tag")), (CLAN_HEADLINE_INFO, details.get("headline")),
                           (CLAN_MEMBERS_INFO, int(members) if str(members or "").isdigit() else None)):
            if key not in clan.type.infos:
                continue
            old = clan.get_info_value(key)
            if value not in (None, "") and old != value and clan.set_info_value(key, value):
                periods.count_info_change(clan, key, old, value)

        data = dict(clan.data or {})
        changed = False
        # its name everywhere a name is shown (a leaderboard, a menu), unless somebody named it by hand: a name
        # the daemon wrote is the one Steam gave last time, so a renamed group follows its new name
        name = details.get("name")
        # ...and the name the game gave it (apply_game_clan) is only standing in for this one
        if (name and data.get("display_name") in (None, "", data.get("steam_name"), data.get("game_name"))
                and (data.get("display_name") != name or data.get("steam_name") != name)):
            data.update({"display_name": name, "steam_name": name})
            changed = True
        handler = self.server.pulsestats_handler
        avatar = details.get("avatar")
        if (avatar and handler.steam_avatars.enabled and data.get("image_source") != "manual"
                and data.get("image") != avatar):
            data.update({"image": avatar, "image_source": "steam", "image_checked_at": utcnow().isoformat()})
            changed = True
        if changed:
            await self._store_entity_data(clan, data)

    @staticmethod
    def _named_by_steam(clan: Any) -> bool:
        """Whether an earlier lookup named the clan: a name the game gave it (apply_game_clan) is not Steam's."""
        name = clan.get_info_value(CLAN_NAME_INFO)
        return bool(name) and name != (clan.data or {}).get("game_name")

    def evict_unused_clans(self, now: float | None = None) -> int:
        """
        Drop from the cache the clans nothing needs: no name from Steam nor anything set by hand, no stat, worn by
        no player in memory, no lookup running and nothing left to write - an id a client put in cl_clanid and
        that Steam does not know. Every other entity type is kept for good (EntityType.keep_in_memory), and such
        a clan was too. It stays in the database: a member connecting loads it again. Server.flush() calls it.
        """
        em = self.server.entity_manager
        clan_type = em.get_entity_type_by_code(CLAN_ENTITY_TYPE)
        if clan_type is None or not clan_type.entities:
            return 0
        now = time.monotonic() if now is None else now
        worn = {player.get_info_value(PLAYER_CLAN_INFO) for player in em.player_entity_type.entities.values()}
        evicted = 0
        for clan in list(clan_type.entities.values()):
            if (clan.target_name in worn or clan.target_name in self._clan_lookups or clan.data
                    or clan.get_info_value(CLAN_NAME_INFO) or any(stat.value for stat in clan.stats.values())
                    or clan in em.dirty_entities or clan.dirty_stats or clan.dirty_infos
                    or now - clan.last_used < OFFLINE_PLAYER_TTL_SECONDS):
                continue
            clan_type.remove_entity(clan)
            evicted += 1
        return evicted

    async def change_name(self, unique_id: Any, name: Any) -> bool:
        """Update a connected player's profile and alias history after an in-session rename."""
        session = self.find(unique_id)
        if session is None:
            return False

        name = "".join(c for c in str(name or "") if ord(c) >= 32)[:128] or session.unique_id
        old_name = session.name
        if name == old_name:
            return False

        player = session.player
        if player is not None and session.trusted:      # #737: the profile keeps the name Steam-validated visits gave
            await asyncio.to_thread(
                self._record_player_name_change, player.id, name, player.current_ip
            )
            player.current_name = name

        session.name = name
        await self.server.event_manager.fire_builtin(
            "player_changename",
            {"player": session.unique_id, "oldname": old_name, "newname": name},
        )
        return True

    def _record_player_name_change(self, entity_id: int, name: str, ip: str) -> None:
        repo = self.server.repository
        repo.upsert_player_profile(entity_id, name, ip)
        repo.record_player_change(entity_id, "name", name)

    async def remove_player(self, unique_id: Any = None, userid: int | None = None) -> PlayerSession | None:
        if is_anonymous_id(unique_id):
            return None             # #737: counted around, they had no session (their name stays for late events)
        if unique_id is None and userid is not None:
            unique_id = self._by_userid.get(userid)
        unique_id = normalize_unique_id(unique_id)          # the same id as add_player() stored (a number becomes a string)
        session = self.sessions.get(unique_id) if unique_id is not None else None
        if session is None:
            return None
        if session.closing:
            # Another call is already ending this visit and waits for its events (a disconnect push while a
            # reconnection clears the old sessions). Both used to fire player_disconnect and player_team_time, so
            # the playtime and every counter of the visit were counted twice.
            return session
        session.closing = True       # claimed before the first await
        try:
            totals = await self._fire_disconnect(session)
        except BaseException:
            session.closing = False      # nothing was removed: a later call may still end the visit
            raise
        if self.sessions.get(session.unique_id) is not session:
            await self._close_row(session, totals)
            return session    # replaced while the event was processed (the player connected again)
        self.server.period_manager.count_active([session])       # the last of what they played on this map
        del self.sessions[session.unique_id]
        self._bots_without_entity.discard(session.unique_id)
        if session.userid is not None and self._by_userid.get(session.userid) == session.unique_id:
            del self._by_userid[session.userid]
        if session.player is not None:
            player_id = session.player.id
            try:
                # #737: a visit Steam has not vouched for is not the player's: their last_seen stays their own
                # last validated visit (RankingInactiveDays, the activity, the IP match's 30 days read it)
                if session.trusted:
                    await asyncio.to_thread(self.server.repository.touch_player, player_id)
                    session.player.last_seen = utcnow()      # what touch_player wrote, while they stay cached
            except Exception:
                self.logger.exception("Could not write when player %s was last seen", unique_id)
            await self._close_row(session, totals)
        await self.server.notify_counting()              # #254: one fewer player may be one too few to count
        return session

    async def _close_row(self, session: PlayerSession, totals: dict) -> None:
        """
        Close the row of a visit whose player_disconnect was counted. A row left open would be taken for a visit
        nobody ended, and the next start would add its seconds to the player's stats again (close_stale_sessions):
        what the database refuses is kept for retry_closes().
        """
        if session.db_id is None:
            return
        close = (session.db_id, utcnow(), totals, session.moved_stats())
        try:
            await asyncio.to_thread(self.server.repository.close_player_session, *close)
        except Exception:
            self.logger.exception("Could not close the session of player %s, it is tried again", session.unique_id)
            self._unclosed.append(close)

    async def retry_closes(self) -> None:
        """Close the rows _close_row() could not. Server.flush() calls it, under its lock, once its write worked."""
        while self._unclosed:
            close = self._unclosed[0]
            try:
                await asyncio.to_thread(self.server.repository.close_player_session, *close)
            except Exception as e:
                # behind the others, so that one row alone cannot hold them back
                self._unclosed.append(self._unclosed.pop(0))
                self.logger.warning("Could not close %d player session(s) yet: %s", len(self._unclosed), e)
                return
            self._unclosed.pop(0)

    async def _fire_disconnect(self, session: PlayerSession) -> dict:
        """The events that end a visit (player_team_time, player_disconnect). Returns the session's totals."""
        # the built-in player_disconnect event, fired while the session still exists. `playtime` is the
        # seconds of this session spent playing (not AFK, not spectating) and `session_time` all of them, so an
        # "active_playtime" stat is `increment: event.playtime` and a "playtime" one `increment: event.session_time`.
        now = time.monotonic()
        totals = session.totals(now)
        team_totals = session.team_totals(now)
        # the side they were on when they left is a span like any other: it ends here, and its own event
        # carries it, so "how long was I a zombie" is answered for the last team too and not only the others.
        # Read before closing, which is what clears it.
        last_team = session.team
        await self._close_team_span(session, now)
        await self.server.event_manager.fire_builtin(
            "player_disconnect",
            {"player": session.unique_id, "name": session.name, "playtime": totals["active"], "session_time": totals["total"],
             "afk_time": totals["afk"], "spec_time": totals["spec"], "rank": await self.rank_of(session.player),
             # the side they finished on and how long they were on it, for a message that wants it in one
             # line. The per-team totals leave as player_team_time events, one per team they were on.
             "team": last_team, "team_time": team_totals.get(last_team, 0)},
        )
        return totals

    async def set_state(self, unique_id: Any = None, userid: Any = None, state: str = "active") -> bool:
        """
        The plugin reports what a player is doing: active, afk (no input) or spec (spectating). The daemon adds up
        the seconds per state, so a plugin reload or a missed message cannot lose the totals.
        """
        if state not in ("active", "afk", "spec"):
            return False
        session = self.find(unique_id if unique_id is not None else userid)
        if session is None:
            return False
        if session.state != state:
            now = time.monotonic()
            seconds = session.counted_span(session.state_since, session.state_paused, now)
            session.seconds[session.state] += seconds
            previous, session.state, session.state_since = session.state, state, now
            session.state_paused = session.paused_clock(now)
            self._state_version += 1
            if session.db_id is not None:
                try:
                    await asyncio.to_thread(self.server.repository.update_session_state, session.db_id, state, utcnow(),
                                            session.totals(now))
                except Exception:
                    # the heartbeat writes the same seconds within a minute; the span below is announced only once
                    self.logger.exception("Could not write the state of player %s", session.unique_id)
            # The span that just closed, announced the way _close_team_span() announces a team's: the number is
            # final when the state is LEFT, so a pack can keep an `afk_time` of its own instead of waiting for
            # the disconnect to learn how long somebody was away.
            await self.server.event_manager.fire_builtin(
                "player_state",
                {"player": session.unique_id, "state": state, "previous": previous, "seconds": int(seconds)},
            )
            # MinPlayersActive: somebody going AFK or coming back may be the one that stops or starts the counting
            await self.server.notify_counting()
        return True

    async def set_alive(self, unique_id: Any = None, userid: Any = None, alive: Any = False) -> bool:
        """
        The plugin reports whether a player is alive right now (#181): `player_spawn` says they are, a
        `player_death` says they are not.

        Unlike the state machine above there is nothing to add up - being alive is not a duration a pack wants
        a total of, it is a question a rule asks while it runs ("only the living get this") - so this keeps the
        flag and fires `player_alive` for the packs that do want to count spawns or deaths themselves.

        Idempotent: a push that repeats what is already true is accepted and changes nothing, because a plugin
        that re-sends on a reload must not have its message refused.
        """
        if not isinstance(alive, bool):
            return False
        session = self.find(unique_id if unique_id is not None else userid)
        if session is None:
            return False
        if session.is_alive != alive:
            previous, session.is_alive = session.is_alive, alive
            await self.server.event_manager.fire_builtin(
                "player_alive",
                {"player": session.unique_id, "alive": alive, "previous": previous},
            )
        return True

    def entity_context(self, entity: Any) -> dict[str, Any]:
        """
        The session half of a player's rule context (EntityType.context_callback, set by EntityManager).

        An Entity knows nothing about connections on purpose - a weapon and a map have no session - so the
        player type is handed this callback instead of giving every entity a path back to the server. A player
        who is not on the server right now has `session: null` and is not alive, so a rule can ask either
        question of anybody without checking first.
        """
        session = self.sessions.get(entity.target_name)
        if session is None:
            return {"session": None, "is_alive": False, "is_online": False}
        context = session.to_context(time.monotonic())
        # `player.is_alive` as the issue asks for it, next to the whole session: the flag rules reach for
        # constantly should not need a detour, and it is the same value, read from the same place
        return {"session": context, "is_alive": context["is_alive"], "is_online": True}

    async def set_team(self, session: PlayerSession, team: Any) -> bool:
        """
        They moved to another side of the game: close the span on the old one and open one on the new.

        A session has always counted active/afk/spec seconds; what it could not say is how long somebody was a
        human and how long a zombie, which on a game whose two sides play differently is the more interesting
        half of the same question. Nothing but the daemon can count it: the plugin reports the change and the
        clock belongs here, so a plugin reload or a missed message cannot lose the total.

        The seconds leave as a `player_team_time` event rather than as a field on the disconnect, because the
        number is final when the team is LEFT - somebody who is a human for two maps and a zombie for one has
        three answers, not one - and a pack keeps the stat per team by reading `event.team`.

        The change happened when the event that made it was played, which is not now for an event the game server
        queued (#736: the start hold, a reconnection, a backlog): it is timed back by the event's lag (EVENT_LAG),
        and never to before the visit began, the span it closes began, or the pause last began or ended - the
        seconds on each side stay what the pause clock says. A plugin's direct `push info` happens now.
        """
        team = team.strip() if isinstance(team, str) else ""
        if team == session.team:
            return False
        now = time.monotonic()
        at = now
        lag = EVENT_LAG.get()
        if lag > 0.0:
            at = min(now, max(now - lag, session.connected_at, session.team_since, session.pause_changed_at))
        await self._close_team_span(session, at)
        session.team, session.team_since = team, at
        session.team_paused = session.paused_clock(at)
        return True

    async def _close_team_span(self, session: PlayerSession, now: float) -> None:
        """Add the open span to the session's totals and announce it. Does nothing when they are on no team."""
        if not session.team:
            return
        seconds = session.counted_span(session.team_since, session.team_paused, now)
        session.team_seconds[session.team] = session.team_seconds.get(session.team, 0.0) + seconds
        left, session.team = session.team, ""
        await self.server.event_manager.fire_builtin(
            "player_team_time",
            {"player": session.unique_id, "team": left, "seconds": int(seconds)},
        )

    async def note_info_change(self, entity: Any, info_key: str, value: Any) -> None:
        """
        An info of an entity changed: if it is the one that says which team a player is on, time it.

        Every write of it comes through here - the `push info` of a plugin and an info rule of a pack alike -
        because a team change is a fact about the session, and which of the two wrote it is not.
        """
        if info_key != PLAYER_TEAM_INFO or entity is None or not entity.type.is_player:
            return
        session = self.sessions.get(entity.target_name)
        if session is not None:
            await self.set_team(session, value)

    async def heartbeat(self) -> None:
        """
        Refresh last_seen and the seconds per state of every open session: after a crash the sessions are closed at
        this time, with these seconds.
        """
        self.server.period_manager.count_active()
        now = time.monotonic()
        seconds = {s.db_id: s.totals(now) for s in self.sessions.values() if s.db_id is not None}
        if seconds:
            await asyncio.to_thread(self.server.repository.touch_sessions, utcnow(), seconds)

    def pause_sessions(self, now: float) -> None:
        """The ranking was paused at `now` (monotonic, #753): no visit adds seconds until resume_sessions()."""
        for session in self.sessions.values():
            session.pause(now)

    def resume_sessions(self, now: float) -> None:
        for session in self.sessions.values():
            session.resume(now)

    async def clear(self) -> None:
        """The server disconnected: nobody is online on it any more (their stats stay in memory until flushed)."""
        for unique_id in list(self.sessions):
            await self.remove_player(unique_id)
