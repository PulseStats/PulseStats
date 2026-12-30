"""
api/web/routes/players.py

The players of a server. Unlike every other entity type, players have history the daemon does not keep in memory
(profile, sessions, names and IPs they used, awards they won), so this is the one area that reads the database as
its main source — as it should: a player who is offline is not in memory at all.

Who is online right now is the opposite: `server.player_manager.sessions` is the truth, including the state
(active/afk/spec) and how long they have been there. The open rows of `pulsestats_player_sessions` are only used
when the daemon is not connected to that server.

Privacy: `hide_profile` hides a player from the listing and their profile, `hide_rank` keeps them out of the
leaderboards and of the players listing, which is one (their profile stays public). Both are honoured for everyone without `players.view_sensitive`, which also gates IP addresses.
"""
from __future__ import annotations

import asyncio
import functools
import re
import time

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, Collection, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import signature as sig
from pulsestats.api.web import bars, listings, opponents, serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.favourites import favourite_holders
from pulsestats.api.web.dependencies import (
    PERIOD_FILTER,
    NAIVE_UTC,
    Paging,
    can_see_type,
    client_ip,
    extra_columns,
    get_context,
    get_paging,
    get_server,
    get_viewer,
    require,
    restricted_allowed,
    SORT_INFO,
    sortable_info,
    web_repository,
    split_period_filter,
)
from pulsestats.api.web.repository import (HEAD_TO_HEAD_ATTACKER, HEAD_TO_HEAD_SCAN_MAX, HEAD_TO_HEAD_VICTIM,
                                          WebRepository)
from pulsestats.api.web.routes import breakdowns, website
from pulsestats.api.web.routes.events import with_server_roles, without_unseen_types
from pulsestats.Constants import HIDDEN_PLAYER_NAME
from pulsestats.core.Repository import RankingRules
from pulsestats.entity import breakdown
from pulsestats.period.PeriodManager import is_part
from pulsestats.utils.common import parse_steam_id, search_steam64, steam_ids, utcnow
from pulsestats.api.web.schemas import Body, PlayerPrivacyBody

router = APIRouter(prefix="/api/servers", tags=["players"])
# the players of every server at once: the global search (search_everywhere)
search_router = APIRouter(prefix="/api/players", tags=["players"])
# a global search needs this many characters: one letter matches half of every server's players
SEARCH_MIN_LENGTH = 2
SEARCH_DEFAULT_LIMIT = 20
SEARCH_MAX_LIMIT = 50
# rows read per person asked for: a regular plays on a few servers, and each of them is a row
SEARCH_ROWS_PER_PERSON = 4
# a player's activity (#296): on how many of the last this-many days they connected (the bar's tooltip)
ACTIVITY_DAYS = 14
# and the bar itself (#315): 100% for anyone seen in the last ACTIVITY_GRACE_DAYS days, then this much less for
# every further day away - three days away is 95%, a week 75%, three weeks and more 0%
ACTIVITY_GRACE_DAYS = 2
ACTIVITY_DECAY_PER_DAY = 5
# How long the players page keeps its total (WebRepository.players_total): it counts every player the filters keep,
# ~200 ms on a server of 139k players, at every page (18/12/2026)
PLAYERS_TOTAL_SECONDS = 60.0


def activity_percent(last_seen: datetime | None, online: bool, now: datetime, grace_days: int = ACTIVITY_GRACE_DAYS,
                     decay_per_day: int = ACTIVITY_DECAY_PER_DAY) -> int:
    """
    How active a player is, from how long ago they were last here (#315). The grace days and the fall per day are the
    Website page's (Website.ActivityGraceDays, Website.ActivityDecayPerDay); these defaults are theirs.
    """
    if online:
        return 100
    if last_seen is None:
        return 0
    away = max(0, (now - last_seen).days)
    return max(0, min(100, 100 - decay_per_day * max(0, away - grace_days)))


def ranking_rules_summary(server: Any) -> dict[str, Any]:
    """The server's ranking rules as a page says them: whether bots are left out, after how many days away."""
    rules = server.ranking_rules()
    try:
        days = int(server.config.get("RankingInactiveDays", 90) or 0)
    except (TypeError, ValueError):
        days = 90
    return {"hide_bots": rules.hide_bots, "inactive_days": days if rules.active_since is not None else 0}


def _group_filter(server: Any, viewer: Viewer, country: str | None, clan: str | None, group_type: str | None = None,
                  group: str | None = None) -> tuple[int | None, str | None]:
    """
    The info filter of `?group_type=&group=` (#319): the player info a group's rule reads, and the value it has
    to hold. Any grouping sub-type of the players is one - a country and a clan by default, whatever a pack adds
    - and `?country=` / `?clan=` are the short forms of those two (#152, #304). A group's page is this listing
    with that one filter, so a type the viewer may not see is no group either.
    """
    asked = [(code, value) for code, value in (("country", country), ("clan", clan), (group_type, group))
             if value is not None]
    if group_type is not None and group is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "?group_type= needs ?group= to say which one")
    if not asked:
        return None, None
    if len(asked) > 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Narrow by one group at a time")
    code, value = asked[0]
    em = server.entity_manager
    group_entity_type = em.get_entity_type_by_code(code or "")
    if group_entity_type is not None and not can_see_type(server, group_entity_type, viewer):
        group_entity_type = None
    link = ser.group_link(em, group_entity_type) if group_entity_type is not None else None
    if link is None or link[0] is not em.player_entity_type:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"This server's players have no '{code}': no such type is a group of players "
                            f"(its data.subtype rule, #319)")
    return link[1].id, value


def _sensitive(viewer: Viewer) -> bool:
    return viewer.can(perms.PERM_PLAYERS_VIEW_SENSITIVE)


# the start of an address (#778): "203.0.", "10.1.2.3", "2001:db8:" - a dot or two colons, so a plain number or a
# word is a name and nothing else
_IPV4_START = re.compile(r"^\d{1,3}(?:\.\d{0,3}){1,3}$")
_IPV6_START = re.compile(r"^[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}$", re.IGNORECASE)


def looks_like_ip(text: str | None) -> bool:
    """Whether a search could be (the start of) an IP address: what an admin's search also looks for (#778)."""
    text = (text or "").strip()
    return bool(text) and bool(_IPV4_START.match(text) or _IPV6_START.match(text))


@router.get("/{server_ref}/players")
async def list_players(
    search: str | None = Query(None, max_length=128, description="Name or SteamID"),
    sort: str = Query("last_seen", pattern="^(last_seen|first_joined|name|stat|playtime|active_playtime|activity)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    stat: str | None = Query(None, description="Rank by this stat (with sort=stat); defaults to the main one"),
    trend_days: int = Query(7, ge=1, le=365, description="Over how many days a non-player trend is measured (players use their last session)"),
    seen_since: Annotated[datetime | None, NAIVE_UTC,
                          Query(description="Only players last seen at or after this moment")] = None,
    seen_before: Annotated[datetime | None, NAIVE_UTC,
                           Query(description="Only players last seen at or before this moment")] = None,
    online: bool | None = Query(None, description="true: only players with an open session; false: only the rest"),
    min_sessions: int | None = Query(None, ge=1, description="Only players with at least this many sessions"),
    joined_since: Annotated[datetime | None, NAIVE_UTC,
                            Query(description="Only players who first joined at or after this moment: the new "
                                              "players of the last days (#340)")] = None,
    joined_before: Annotated[datetime | None, NAIVE_UTC,
                             Query(description="Only players who first joined at or before this moment")] = None,
    around: str | None = Query(None, max_length=64,
                               description="Open the ranking (sort=stat, no search or filter) at the page that "
                                           "holds this player, by target name: a search's \"Go to page\" (#342). "
                                           "Answers that page's offset"),
    bots: str | None = Query(None, pattern="^(with|without|only)$",
                             description="with: everybody; without: no bots; only: only the bots (#300). Unset: "
                                         "the server's RankingShowBots (no bots by default)"),
    country: str | None = Query(None, max_length=128,
                                description="Only the players of this country (its ISO code, as GeoIP writes it)"),
    group_type: str | None = Query(None, max_length=64,
                                   description="Only the members of one group of players (#319): its type, any "
                                               "type whose data.subtype groups players (with ?group=)"),
    group: str | None = Query(None, max_length=128, description="The group's target name (with ?group_type=)"),
    clan: str | None = Query(None, max_length=128,
                             description="Only the members of this clan (its Steam group's SteamID64, #304)"),
    favourite: str | None = Query(None, max_length=200,
                                  description="Only the players whose favourite this is, as <favourite>:<target name> "
                                              "(weapon:ak47, map:de_dust2): the ones GET .../players/favourites lists"),
    sort_info: str | None = SORT_INFO,
    extra: list[tuple[str, str]] = Depends(extra_columns),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    One page of the players of a server, from the database. Everything but `limit`/`offset` is the panel's search:
    the name or SteamID, the column to sort by, a `last_seen` range, whether they are playing right now, a
    minimum number of sessions ("who actually plays here" rather than "who connected once"), and the country
    they are from.

    Every row carries the player's main stats - their skill first, the one the server ranks by - each with what
    it did during that player's **last session**, so the listing says how their last sitting went instead of
    only saying who connected most recently. `trend` describes that window (`basis`, `period_kind`); `trend_days`
    does not apply to players and comes back null. `sort=stat` ranks the page by that stat (`?stat=` names one).

    `?country=FR` is what a country's own page asks for. A country has no stat of its own - nothing in a game
    increments one - so its content is its people, and showing them is this page with one filter rather than a
    second listing that would have to repeat the columns, the trends, the privacy and the ranking.
    """
    player_type = server.entity_manager.player_entity_type
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    by_info = sortable_info(player_type, sort_info, include_hidden)
    if by_info is not None:
        extra = [*extra, ("info", by_info.info_key)]
    # the columns: the admin's choice for the players' ranking table (data.ranking_columns), or the defaults
    definitions, shown_infos, columns = ser.listing_columns(player_type, server, include_hidden, extra=extra)

    group_id, group_value = _group_filter(server, viewer, country, clan, group_type, group)

    ranked = None
    if sort == "stat" and by_info is None:
        main = server.main_stat(player_type)
        ranked = player_type.stats.get(stat) if stat else (main if main is not None and not main.is_derived else next(
            (definition for definition in definitions if not definition.is_derived), None))
        if ranked is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{stat}' is not a stat of this server's players" if stat
                                else "These players have no stat to rank by")
        if ranked.is_hidden and not include_hidden:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{stat}' is not a stat of this server's players")
        # asked to rank by a stat the table does not show (a weapon page's "See all": kills_p90): it is a column
        # too, right after the player, so the page shows what it is ranked by. Without ?stat= the admin's columns
        # are exactly what they chose
        if stat and all(definition.stat_key != ranked.stat_key for definition in definitions):
            definitions = [*definitions, ranked]
            names = [index for index, column in enumerate(columns)
                     if column["kind"] == "builtin" and column["key"] in ("rank", "image", "name", "target_name")]
            at = names[-1] + 1 if names else 0
            columns = [*columns[:at], {"kind": "stat", "key": ranked.stat_key}, *columns[at:]]

    # The server's ranking rules (RankingShowBots, RankingInactiveDays): no bots unless the visitor asked about
    # them, and nobody away for too long - unless the visitor is looking for somebody: a search finds anyone, and a
    # date filter is its own question about who was here when
    server_rules = server.ranking_rules()
    looking = bool(search) or any(value is not None for value in (seen_since, seen_before, joined_since,
                                                                  joined_before, favourite))
    preferring = await _players_preferring(context, server, viewer, favourite) if favourite else None
    rules = RankingRules(hide_bots=bots is None and server_rules.hide_bots,
                         active_since=None if looking else server_rules.active_since)
    offset = paging.offset
    if around is not None:
        narrowed = [name for name, value in (("search", search), ("seen_since", seen_since),
                                             ("seen_before", seen_before), ("online", online),
                                             ("min_sessions", min_sessions), ("joined_since", joined_since),
                                             ("joined_before", joined_before),
                                             ("favourite", favourite)) if value not in (None, "")]
        if bots not in (None, "with"):
            narrowed.append("bots")
        if narrowed or ranked is None or ranked.is_derived:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "?around= opens the ranking at one player: send it with sort=stat and without "
                                + ", ".join(f"?{name}=" for name in narrowed or ["another sort"]))
        found = await context.run(repository.get_entity_row, player_type.id, around.strip())
        position = None if found is None else await context.run(
            repository.player_position, server.id, player_type.id, int(found["id"]), ranked.id,
            ranked.stat_type.column, order == "desc", _sensitive(viewer), group_id, group_value, rules)
        if position is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                f"{around} is not in this ranking (a bot, or not seen for too long, are not ranked)")
        offset = position // paging.limit * paging.limit
    # a computed stat (a KPD) has no column to order by: the order is worked out apart from the listing
    # - and so is the playtime's, a sum over every session
    ordered_by = by_info or (sort if sort in ("playtime", "active_playtime") else ranked)
    by_formula = by_info is not None or isinstance(ordered_by, str) or (ranked is not None and ranked.is_derived)
    stored = ranked if ranked is not None and not by_formula else None
    # an old name always finds them; an address only for who may see addresses, and only when it is one (#778)
    search_ips = bool(search) and _sensitive(viewer) and looks_like_ip(search)
    # the page is the players' ranking: who is kept out of the leaderboards is not on it either, unless staff looks
    filters = dict(search=search, include_hidden=_sensitive(viewer), exclude_hidden_ranks=not _sensitive(viewer), seen_since=seen_since, seen_before=seen_before,
                   online=online, min_sessions=min_sessions, info_id=group_id, info_value=group_value,
                   bots={None: None, "with": None, "without": False, "only": True}[bots],
                   joined_since=joined_since, joined_before=joined_before, rules=rules, search_ips=search_ips,
                   entity_ids=preferring)
    listing = functools.partial(repository.list_players, server.id, player_type.id,
                                sort="last_seen" if by_formula else sort, descending=order == "desc",
                                sort_stat_id=stored.id if stored else None,
                                sort_column=stored.stat_type.column if stored else None, **filters)
    if by_formula:
        rows, total = await listings.page_by_formula(context, repository, player_type, ordered_by, listing,
                                                     order == "desc", offset, paging.limit)
    else:
        # the total counts every player the filters keep: kept a minute, by the filters (the rules' active_since
        # moves with the clock: the same minute is the same total). Not a search's: every text typed would be a key
        # of its own in the cache it shares with the other pages
        total = None
        if not search:
            since = rules.active_since.replace(second=0, microsecond=0) if rules.active_since else None
            counted = {name: value for name, value in filters.items() if name not in ("rules", "entity_ids")}
            total = await context.cached(("players_total", server.id, player_type.id, repr(sorted(counted.items())),
                                          favourite, rules.hide_bots, since), PLAYERS_TOTAL_SECONDS,
                                         functools.partial(repository.players_total, server.id, player_type.id,
                                                           **filters))
        rows, total = await context.run(listing, limit=paging.limit, offset=offset, total=total)
        # a total kept from a minute ago can be behind the rows read now
        total = max(total, offset + len(rows))
    items = [ser.player_row(row, _sensitive(viewer), player_type) for row in rows]
    # who the server's ranking leaves out (a search still lists them): the page marks them and offers no place
    for row, item in zip(rows, items, strict=False):
        item["ranked"] = server_rules.keeps(row["target_name"], row.get("last_seen"))
    for item in items:                            # memory knows better than the "is_online" column
        item["is_online"] = server.player_manager.is_online(item["target_name"]) or item["is_online"]
    # playtime and how active they have been (#296): the closed sessions from one query for the page, plus the
    # sitting an online player is in right now (its seconds are only written on disconnect)
    # the Activity bar's numbers, as the Website page set them
    activity_days, grace_days, decay_per_day = await website.activity(context, repository)
    activity = await context.run(repository.players_activity, [item["id"] for item in items], activity_days)
    now = time.monotonic()
    last_seen = {int(row["id"]): row.get("last_seen") for row in rows}
    today = utcnow()
    for item in items:
        found = activity.get(item["id"]) or {}
        live = server.player_manager.sessions.get(item["target_name"])
        totals = live.totals(now) if live is not None else {}
        item["playtime"] = int(found.get("playtime") or 0) + int(totals.get("total") or 0)
        # the seconds they were PLAYING (not AFK, not spectating): who is active, not who idles in spec
        item["active_playtime"] = int(found.get("active_playtime") or 0) + int(totals.get("active") or 0)
        active_days = int(found.get("active_days") or 0)
        item["active_days"] = active_days
        # #737: a session nobody validated is maybe somebody else: their activity is their last validated visit
        item["activity"] = activity_percent(last_seen.get(item["id"]), bool(item["is_online"])
                                            and not server.player_manager.is_guessed(item["target_name"]), today,
                                            grace_days, decay_per_day)

    trend = await listings.attach_stats(context, repository, server, player_type, definitions, rows, items,
                                        trend_days)
    await listings.attach_infos(context, repository, server, player_type, shown_infos, rows, items,
                                _sensitive(viewer))
    # the bars an admin drew in the table (data.ranking_bars), each row's counted here
    drawn = await bars.attach_bars(context, repository, server, player_type, columns, rows, items)
    payload = ser.page(items, total, paging.limit, offset)
    payload["bars"] = drawn
    payload["stats"] = listings.stat_columns(definitions)
    payload["infos"] = ser.info_columns(shown_infos)
    payload["columns"] = columns
    payload["ranked_by"] = ranked.stat_key if ranked else None
    payload["sorted_by_info"] = by_info.info_key if by_info is not None else None
    payload["country"] = country
    payload["clan"] = clan
    payload["trend"] = trend
    payload["trend_days"] = trend["days"]
    payload["activity_days"] = activity_days
    # what the server's ranking leaves out, so the page can say so
    payload["ranking_rules"] = ranking_rules_summary(server)
    return payload


async def _players_preferring(context: WebContext, server: Any, viewer: Viewer, favourite: str) -> list[int]:
    """The ids of the players whose favourite is `<favourite>:<target name>` (?favourite=)."""
    group, _, target_name = favourite.partition(":")
    found = next((one for one in await favourite_holders(context, server) if one.group == group), None)
    entity_type = server.entity_manager.get_entity_type_by_code(found.entity_type) if found is not None else None
    if not target_name or entity_type is None or not can_see_type(server, entity_type, viewer):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{favourite}' is not a favourite of this server's players: ?favourite= takes "
                            f"<favourite>:<target name>, as weapon:ak47")
    return found.players.get(target_name, [])


@router.get("/{server_ref}/players/favourites")
async def players_favourites(
    entity_type: str | None = Query(None, max_length=64, description="Only the favourites that name one of this type"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    How many players have each weapon, team or map as their favourite, the most first: one item per favourite the
    pack declares, with the `entities` anybody prefers. `GET .../players?favourite=weapon:ak47` lists who they are.
    Kept ten minutes. Whoever keeps out of the rankings and the bots are not counted.
    """
    em = server.entity_manager
    items = []
    for one in await favourite_holders(context, server):
        about = em.get_entity_type_by_code(one.entity_type)
        if about is None or not can_see_type(server, about, viewer) or entity_type not in (None, one.entity_type):
            continue
        # a map nobody has played since the start is not in memory: its own name and picture are read then
        unknown = [(about.id, name) for name in one.players if about.get_entity_by_targetname(name) is None]
        names = await context.run(repository.entity_names_for, unknown) if unknown else {}
        entities = []
        for name, ids in sorted(one.players.items(), key=lambda entry: (-len(entry[1]), entry[0])):
            cached = about.get_entity_by_targetname(name)
            entities.append({
                "target_name": name,
                "name": cached.display_name if cached is not None else names.get((about.id, name), name),
                "image": ser.entity_image(cached.data if cached is not None else None, about, name),
                "players": len(ids),
            })
        items.append({"group": one.group, "display_name": one.display_name, "entity_type": one.entity_type,
                      "entity_type_display_name": about.display_name, "image_fit": ser.entity_image_fit(about),
                      "players": sum(entity["players"] for entity in entities), "entities": entities})
    return {"items": items}


@router.get("/{server_ref}/players/online")
async def online_players(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Who is on the server right now, from the daemon's own player manager (with their state and session seconds).
    When the server is not connected, the open session rows are returned instead and `source` says so.

    Bots are here only when `IncludeBotsPlayers` is on, because with it off they have no player entity and
    nothing they do is recorded: they are not players, and `players_online` has never counted them.

    Each player carries the `team` they are on when the pack has teams (their `current_team` info, resolved to
    its name, its colour and its score), and `teams` lists those teams once in the order the pack declared
    them - so the overview can show one list per team instead of one flat list of everybody. Both are empty on
    a pack without teams, and the open session rows of an offline server know nothing about them.

    `scoreboard` lists the columns of the scoreboard - the player stats and infos whose `value_config` has
    `scoreboard` (true, or a number for the column's place), or `current_score`, `current_deaths` and the
    ranked stat when the pack flags none - and each row's `scoreboard` holds its values, keyed by column.

    A player who hides their rank or their profile is listed for everybody, without a stat or an info of theirs
    (`hidden`: ser.online_player) unless the viewer has `players.view_sensitive`.
    """
    # the columns the pack chose (`value_config.scoreboard`), or the score, the deaths and the ranked stat
    scoreboard = ser.scoreboard_definitions(server, server.entity_manager.player_entity_type,
                                            viewer.can(perms.PERM_HIDDEN_VIEW))
    columns = [ser.scoreboard_column(definition) for definition in scoreboard]
    if server.is_online:
        # counted_players, not every session: a bot is on the list only when IncludeBotsPlayers counts it, so
        # the list and `players_online` are the same answer
        sessions = server.player_manager.counted_players()
        items = [ser.online_player(session, _sensitive(viewer), server, scoreboard) for session in sessions]
        return {
            "source": "daemon",
            "server": {"short_name": server.short_name, "is_online": True, "current_map": ser.current_map(server)},
            "players_online": server.current_players_count,
            "scoreboard": columns,
            "teams": ser.online_teams(items),
            "items": items,
        }
    rows = await context.run(repository.online_players, server.id)
    return {
        "source": "database",
        "server": {"short_name": server.short_name, "is_online": False, "current_map": ser.current_map(server)},
        "players_online": 0,
        # the same columns, with no values: the last known sessions of a lost server have no live scoreboard
        "scoreboard": columns,
        "teams": [],
        "items": [_last_known(row, _sensitive(viewer)) for row in rows],
    }


def _last_known(row: dict[str, Any], sensitive: bool) -> dict[str, Any]:
    """An open session of a server that is not connected, with the privacy of the live list (ser.online_player)."""
    nameless = bool(row.get("hide_profile")) and not sensitive
    return {"target_name": None if nameless else row["target_name"],
            "name": row.get("current_name") or (HIDDEN_PLAYER_NAME if nameless else row["target_name"]),
            "state": row["state"], "connected_at": ser.iso(row["connected_at"]), "team": None, "scoreboard": {},
            "hidden": not sensitive and bool(row.get("hide_rank") or row.get("hide_profile"))}


DAILY_RANKING_DAYS = 28        # how far back the day picker goes: today and the 28 days before it


@router.get("/{server_ref}/players/daily")
async def daily_ranking(
    day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                            description="YYYY-MM-DD (UTC); the most recent day with a period by default"),
    stat: str | None = Query(None, description="Rank by what this stat gained; defaults to the server's own"),
    sort: Literal["stat", "playtime", "active_playtime", "sessions", "activity", "last_seen", "first_joined", "name"]
    = Query("stat", description="stat: what `stat` gained that day; the times and the sessions are that day's own"),
    order: Literal["desc", "asc"] = Query("desc", description="desc: the highest first; asc: the lowest"),
    search: str | None = Query(None, max_length=128, description="Name or SteamID"),
    country: str | None = Query(None, max_length=128,
                                description="Only the players of this country (its ISO code, as GeoIP writes it)"),
    group_type: str | None = Query(None, max_length=64,
                                   description="Only the members of one group of players (#319): its type, any "
                                               "type whose data.subtype groups players (with ?group=)"),
    group: str | None = Query(None, max_length=128, description="The group's target name (with ?group_type=)"),
    clan: str | None = Query(None, max_length=128,
                             description="Only the members of this clan (its Steam group's SteamID64, #304)"),
    who: Literal["moved", "all", "unchanged"] = Query(
        "moved", description="moved: who gained or lost the stat that day; all: everybody who played; unchanged: who "
                             "played and ended the day where they began it"),
    sort_info: str | None = SORT_INFO,
    extra: list[tuple[str, str]] = Depends(extra_columns),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The players of one day, ranked by what they gained in it - today, or any of the 28 days before.

    A profile already says what one player did day by day (`.../entities/player/{id}/daily`). This is the same
    rows read across: one day, everybody, best first. They come from the pack's one-day period type (the kind
    with `interval_days` 1, `ser.daily_kind`), and a day is a DATE rather than a period row - a day that was
    closed by hand and opened again is two rows, and both count. Today is the open period, read from what the
    last flush wrote (`PulseStats.FlushIntervalSeconds` behind the game at most).

    `days` lists the dates there is a period for, newest first, so the panel offers only days that exist; a day
    the daemon was not running is absent rather than an empty table. A pack with no daily window answers with a
    null `daily_kind` and nothing in it.

    The privacy and the columns are the leaderboard's: `hide_rank` and `hide_profile` keep a player out for
    anyone without `players.view_sensitive`, the ranked stat leads, the type's other main stats follow - each
    the value it GAINED that day. A derived stat (a KPD) is computed from the day's gains, and ranks by that.

    `sort` and `order` are any of the table's columns, from the highest or the lowest; `who` stays about the
    ranked stat, so "everyone who played" by playtime is `?sort=playtime&who=all`.

    `?country=FR` narrows it to that country's people, the way the all-time listing does. The country's own
    page is the players page with that one filter, and a day of it has to be the same day of the same people:
    without this, picking "Today" on a country answered with the whole server's ranking (#231). `days` is the
    server's own either way - which dates there is a period for is not a property of a country.

    The table is the all-time listing's: `columns`, `stats` and `infos` are the admin's ranking columns (or the
    defaults), each row's stats are what they GAINED that day (a formula is computed from those gains), and
    `playtime`, `active_playtime` and `sessions_count` are that day's own - a sitting that crossed midnight
    counts the share of it inside the day. `activity` is the player's, as on the all-time listing.
    """
    player_type = server.entity_manager.player_entity_type
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    daily = ser.daily_kind(server)
    empty = {**ser.page([], 0, paging.limit, paging.offset), "daily_kind": daily, "day": None, "days": [],
             "ranked_by": None, "stat": None, "stats": [], "country": country, "clan": clan}
    group_id, group_value = _group_filter(server, viewer, country, clan, group_type, group)
    if daily is None:
        return empty

    main_definitions = [definition for definition in ser.main_stat_definitions(player_type, server, include_hidden)
                        if not definition.is_derived]
    ranked = player_type.stats.get(stat) if stat else (main_definitions[0] if main_definitions else None)
    if ranked is None or (ranked.is_hidden and not include_hidden):
        raise HTTPException(status.HTTP_404_NOT_FOUND if stat else status.HTTP_400_BAD_REQUEST,
                            f"'{stat}' is not a stat of this server's players" if stat
                            else "These players have no stat to rank by")
    # who played is read by a stored stat's counters: a formula has none, so by one everybody is read first
    counted = ranked if not ranked.is_derived else next(
        (one for one in [*main_definitions, *player_type.stats.values()] if not one.is_derived), None)
    if counted is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "These players have no stat to rank by")
    by_info = sortable_info(player_type, sort_info, include_hidden)
    if by_info is not None:
        extra = [*extra, ("info", by_info.info_key)]
    activity_days, grace_days, decay_per_day = await website.activity(context, repository)
    # the table is the all-time one's: the admin's columns (data.ranking_columns) or the defaults, in their order -
    # every stat being what it gained that day, and the playtime, sessions and the rest being that day's
    definitions, shown_infos, columns = ser.listing_columns(player_type, server, include_hidden, extra=extra)

    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    periods, _total = await context.run(repository.list_periods, server.id, kind=daily["kind"], limit=500,
                                        since=today - timedelta(days=DAILY_RANKING_DAYS))
    by_day: dict[str, list[dict[str, Any]]] = {}
    for period in periods:
        label = ser.period_day(period)["day"]
        if label is not None:
            by_day.setdefault(label, []).append(period)
    days = [{"day": label, "is_open": any(period.get("ended_at") is None for period in rows),
             "period_ids": sorted(int(period["id"]) for period in rows)}
            for label, rows in sorted(by_day.items(), reverse=True)]
    chosen = day or (days[0]["day"] if days else None)
    selected = next((entry for entry in days if entry["day"] == chosen), None)
    payload = {**empty, "days": days, "day": chosen, "ranked_by": ranked.stat_key, "sort": sort, "order": order,
               "sorted_by_info": by_info.info_key if by_info is not None else None,
               "stat": ser.stat_definition(ranked), "stats": listings.stat_columns(definitions),
               "infos": ser.info_columns(shown_infos), "columns": columns, "activity_days": activity_days}
    if selected is None:
        if day is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no day {day} to rank")
        return payload

    period_ids = selected["period_ids"]
    # the server's ranking rules: no bots unless shown (nobody away for months gained anything today anyway)
    descending = order == "desc"
    in_sql = sort == "stat" and not ranked.is_derived and by_info is None
    ranking = functools.partial(repository.period_ranking, period_ids, counted.id, player_type.id,
                                exclude_hidden_players=not _sensitive(viewer), search=search, info_id=group_id,
                                info_value=group_value,
                                rules=RankingRules(hide_bots=server.ranking_rules().hide_bots))
    day_start = datetime.strptime(str(chosen), "%Y-%m-%d")
    day_end = day_start + timedelta(days=1)
    if in_sql:
        rows, total = await context.run(ranking, limit=paging.limit, offset=paging.offset, who=who,
                                        descending=descending)
    else:
        # any other column is worked out for everybody of the day (a day is a few thousand players), then cut
        rows, _count = await context.run(ranking, limit=None, who="all" if ranked.is_derived else who)
        if ranked.is_derived:
            await _day_formula(context, repository, player_type, ranked, period_ids, rows)
            if who != "all":
                rows = [row for row in rows if bool(row["value"]) is (who == "moved")]
        if by_info is not None:
            places = {entity_id: place for place, entity_id in enumerate(
                await listings.info_order(context, repository, player_type, by_info, descending))}
            rows = sorted(rows, key=lambda row: (places.get(int(row["id"]), len(places)), int(row["id"])))
        else:
            rows = await _day_order(context, repository, server, rows, sort, descending, day_start, day_end)
        rows, total = rows[paging.offset:paging.offset + paging.limit], len(rows)
    entity_ids = [int(row["id"]) for row in rows]
    # a formula column (a KPD) is worked out from the day's own gains, so every stored stat it could read is asked for
    derived = any(definition.is_derived for definition in definitions)
    stored = [definition for definition in (player_type.stats.values() if derived else definitions)
              if not definition.is_derived]
    gains = await context.run(repository.period_gains_for, period_ids, entity_ids,
                              sorted({definition.id for definition in stored} | {counted.id}))
    spent = await _day_spent(context, repository, server, rows, day_start, day_end)
    activity = await context.run(repository.players_activity, entity_ids, activity_days)
    wall = utcnow()
    items = []
    for index, row in enumerate(rows):
        entity_id = int(row["id"])
        target = str(row["target_name"])
        online = server.player_manager.is_online(target)
        gained = gains.get(entity_id) or {}
        # a stat they never moved that day gained nothing on it, which is a zero, not a gap - nor its initial value
        day_rows = {definition.id: {definition.stat_type.column: gained.get(definition.id, 0.0)}
                    for definition in stored}
        entity = ser.detached_entity(player_type, entity_id, target, row.get("data"), day_rows) if derived else None
        stats = ser.listed_stats(definitions, entity_id, {entity_id: day_rows}, None, entity)
        day_spent = spent[entity_id]
        item = {
            "rank": paging.offset + index + 1,
            "id": entity_id,
            "target_name": row["target_name"],
            "name": row.get("current_name") or row["target_name"],
            "image": ser.entity_image(row.get("data"), player_type),
            "value": float(row.get("value") or 0.0),
            "first_joined": ser.iso(row.get("first_joined")),
            "last_seen": ser.iso(row.get("last_seen")),
            "is_online": online,
            "hide_rank": bool(row.get("hide_rank")),
            "hide_profile": bool(row.get("hide_profile")),
            # that day's: the seconds they were here, the ones they were playing, and the sittings they had
            "playtime": int(day_spent.get("playtime") or 0),
            "active_playtime": int(day_spent.get("active_playtime") or 0),
            "sessions_count": int(day_spent.get("sessions") or 0),
            "active_days": int((activity.get(entity_id) or {}).get("active_days") or 0),
            "activity": activity_percent(row.get("last_seen"), online and not server.player_manager.is_guessed(target),
                                         wall, grace_days, decay_per_day),
            "stats": [{**entry, "trend": None} for entry in stats],
        }
        if _sensitive(viewer):
            item["ip"] = row.get("current_ip") or ""
        items.append(item)
    await listings.attach_infos(context, repository, server, player_type, shown_infos, rows, items,
                                _sensitive(viewer))
    # the table's bars too (data.ranking_bars): a stat's "ratio" bar counts what it gained that day
    payload["bars"] = await bars.attach_bars(context, repository, server, player_type, columns, rows, items)
    payload.update(ser.page(items, total, paging.limit, paging.offset))
    return payload


async def _day_spent(context: WebContext, repository: WebRepository, server: Any, rows: list[dict[str, Any]],
                     day_start: datetime, day_end: datetime) -> dict[int, dict[str, int]]:
    """entity id -> the {playtime, active_playtime, sessions} of that day, for every row, the sitting going on included."""
    found = await context.run(repository.players_day_activity, [int(row["id"]) for row in rows], day_start, day_end)
    now, wall = time.monotonic(), utcnow()
    spent: dict[int, dict[str, int]] = {}
    for row in rows:
        day_spent = spent[int(row["id"])] = {"playtime": 0, "active_playtime": 0, "sessions": 0,
                                             **(found.get(int(row["id"])) or {})}
        # the sitting they are in right now: its seconds are only written on disconnect, so memory adds them
        live = server.player_manager.sessions.get(str(row["target_name"]))
        if live is None:
            continue
        totals = live.totals(now)
        length = int(totals.get("total") or 0)
        share = _overlap_share(wall - timedelta(seconds=length), wall, day_start, day_end)
        if share > 0:
            day_spent["playtime"] += round(length * share)
            day_spent["active_playtime"] += round(int(totals.get("active") or 0) * share)
            day_spent["sessions"] += 1
    return spent


async def _day_formula(context: WebContext, repository: WebRepository, player_type: Any, definition: Any,
                       period_ids: list[int], rows: list[dict[str, Any]]) -> None:
    """The `value` of each row by a derived stat: the formula over what the day's own counters gained."""
    stored = [one for one in player_type.stats.values() if not one.is_derived]
    gains = await context.run(repository.period_gains_for, period_ids, [int(row["id"]) for row in rows],
                              [one.id for one in stored])
    for row in rows:
        entity_id = int(row["id"])
        gained = gains.get(entity_id) or {}
        day_rows = {one.id: {one.stat_type.column: gained.get(one.id, 0.0)} for one in stored}
        entity = ser.detached_entity(player_type, entity_id, str(row["target_name"]), row.get("data"), day_rows)
        value = ser.listed_stats([definition], entity_id, {entity_id: day_rows}, None, entity)[0]["value"]
        row["value"] = value if isinstance(value, (int, float)) else 0.0


async def _day_order(context: WebContext, repository: WebRepository, server: Any, rows: list[dict[str, Any]],
                     sort: str, descending: bool, day_start: datetime, day_end: datetime) -> list[dict[str, Any]]:
    """Every row of a day in the order of a column that is no stored stat of it, ties by id."""
    if sort in ("playtime", "active_playtime", "sessions"):
        spent = await _day_spent(context, repository, server, rows, day_start, day_end)

        def key(row: dict[str, Any]) -> Any:
            return spent[int(row["id"])][sort]
    elif sort == "activity":
        manager = server.player_manager

        def key(row: dict[str, Any]) -> Any:
            # as the bar counts it: who is on now first (#737: not under a guessed id), then who was here last
            target = str(row["target_name"])
            here = manager.is_online(target) and not manager.is_guessed(target)
            return here, row.get("last_seen") or datetime.min
    elif sort in ("last_seen", "first_joined"):
        def key(row: dict[str, Any]) -> Any:
            return row.get(sort) or datetime.min
    elif sort == "name":
        def key(row: dict[str, Any]) -> Any:
            return str(row.get("current_name") or row["target_name"]).casefold()
    else:
        def key(row: dict[str, Any]) -> Any:
            return row["value"]
    rows = sorted(rows, key=lambda row: int(row["id"]))
    return sorted(rows, key=key, reverse=descending)


def _overlap_share(start: datetime, end: datetime, window_start: datetime, window_end: datetime) -> float:
    """How much of [start, end) falls inside the window, as a share of it: a sitting that crossed midnight is split."""
    length = (end - start).total_seconds()
    if length <= 0:
        return 1.0 if window_start <= start < window_end else 0.0
    inside = (min(end, window_end) - max(start, window_start)).total_seconds()
    return max(0.0, min(1.0, inside / length))


async def _player_entity(context: WebContext, repository: WebRepository, player_type: Any, row: dict[str, Any],
                         profile: dict[str, Any] | None) -> tuple[Any, dict | None, dict | None]:
    """
    The player as an entity the serializers can read: the cached one while they are online (the values the game
    server is working with), or a throw-away one filled with their stored values. Returns (entity, stat rows,
    info rows); the rows are None for the cached one.
    """
    entity = player_type.get_entity_by_targetname(row["target_name"])
    if entity is not None:
        return entity, None, None
    stat_rows, info_rows = await asyncio.gather(context.run(repository.stat_values, int(row["id"])),
                                                context.run(repository.info_values, int(row["id"])))
    detached = player_type.entity_class(id=int(row["id"]), type=player_type, target_name=row["target_name"],
                                        data=row["data"])
    for definition in player_type.stats.values():
        stored = stat_rows.get(definition.id)
        if stored is not None and not definition.is_derived:
            detached.set_stat_value(definition.stat_key, ser.value_from_row(definition.stat_type, stored),
                                    mark_dirty=False)
    if profile is not None and hasattr(detached, "apply_profile"):
        detached.apply_profile(profile)
    return detached, stat_rows, info_rows


@router.get("/{server_ref}/players/{target_name}/sessions")
async def list_player_sessions(
    target_name: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Every session of a player, newest first, a page at a time (#299), with what each one gained: the Daily tab's table
    with a visit for a day. `stats` at the top are the columns (every stat that moved in a session of the page), each
    item's `stats` is stat_key -> {gained, total}, and `totals` is the page's. A session from before the daemon kept
    its gains is `estimated`, from the periods it overlaps: a map two visits fell in counts in both, and there is no
    `total`. `played` is what the visit was spent on - its maps, in the order they were played - and `available` every
    stat a session can say the gain of, for a page that lets its reader choose.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")
    live = server.player_manager.sessions.get(target_name)
    live_seconds = live.totals(time.monotonic()) if live is not None else None
    rows = await context.run(repository.player_sessions, int(row["id"]), paging.limit, paging.offset)
    total = await context.run(repository.count_player_sessions, int(row["id"]))
    shown = {definition.stat_key: definition for definition in player_type.stats.values()
             if not definition.is_derived and (viewer.can(perms.PERM_HIDDEN_VIEW) or not definition.is_hidden)}
    gains, estimated = await _session_gains(context, repository, server, player_type, rows, live)
    gains = {session_id: {key: entry for key, entry in moved.items() if key in shown}
             for session_id, moved in gains.items()}
    played = await _session_scopes(context, repository, server, viewer, [int(session["id"]) for session in rows])
    totals: dict[str, float] = {}
    for moved in gains.values():
        for key, entry in moved.items():
            totals[key] = totals.get(key, 0) + entry["gained"]
    items = [
        {
            "id": int(session["id"]),
            "stats": gains.get(int(session["id"])) or {},
            "played": played.get(int(session["id"])) or [],
            "estimated": int(session["id"]) in estimated,
            "connected_at": ser.iso(session["connected_at"]),
            "disconnected_at": ser.iso(session["disconnected_at"]),
            "state": session["state"],
            # the open one has no stored seconds until it ends: the daemon's live count, as on the profile
            "seconds": (live_seconds if session["disconnected_at"] is None and live_seconds is not None
                        else session["session_seconds"]),
            "identity": session.get("identified_by") or "steam",          # #737
        }
        for session in rows
    ]
    main = server.main_stat(player_type)
    columns = [{"stat_key": key, "display_name": definition.display_name, "type": definition.stat_type.value,
                "is_main": definition.is_main,
                # what leads a session until its reader chooses: the ranked stats, but not one per weapon
                "is_headline": (definition.is_main or definition.is_leaderboard) and definition.category is None}
               for key, definition in shown.items() if key in totals or definition.stat_type.is_cumulative]
    return {"items": items, "total": total, "limit": paging.limit, "offset": paging.offset,
            "stats": [column for column in columns if column["stat_key"] in totals], "available": columns,
            # the stat a session is summed up by: what the server ranks its players by
            "main_stat": main.stat_key if main is not None and main.stat_key in shown else None,
            "totals": totals}


async def _session_scopes(context: WebContext, repository: WebRepository, server: Any, viewer: Viewer,
                          session_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """session id -> the maps it was played on (the scopes of the finest period kind), of the types the viewer sees."""
    kind = listings.trend_kind(server)
    if kind is None:
        return {}
    found = await context.run(repository.sessions_scopes, session_ids, kind)
    types = {entity_type.id: entity_type for entity_type in server.entity_manager.entity_types.values()
             if can_see_type(server, entity_type, viewer)}
    out: dict[int, list[dict[str, Any]]] = {}
    for session_id, scopes in found.items():
        for scope in scopes:
            entity_type = types.get(scope["type_id"])
            if entity_type is None:
                continue
            cached = entity_type.get_entity_by_targetname(scope["target_name"])
            out.setdefault(session_id, []).append({
                "entity_type": entity_type.code, "target_name": scope["target_name"],
                "name": cached.display_name if cached is not None else scope["target_name"]})
    return out


async def _session_gains(context: WebContext, repository: WebRepository, server: Any, player_type: Any,
                         rows: list[dict[str, Any]], live: Any) -> tuple[dict[int, dict[str, Any]], set[int]]:
    """({session id: {stat_key: {gained, total}}}, the ids that are an estimate) of a page of sessions."""
    gains: dict[int, dict[str, Any]] = {}
    unknown = []
    for session in rows:
        moved = session.get("session_stats")
        if moved is None and live is not None and session["id"] == live.db_id:
            moved = live.moved_stats()                        # the visit going on: its row is written when it ends
        if moved is None:
            unknown.append(int(session["id"]))
        else:
            gains[int(session["id"])] = moved
    kind = listings.trend_kind(server)
    if unknown and kind is not None:
        keys = {definition.id: definition.stat_key for definition in player_type.stats.values()}
        for session_id, found in (await context.run(repository.sessions_period_gains, unknown, kind)).items():
            gains[session_id] = {keys[stat_id]: {"gained": value, "total": None}
                                 for stat_id, value in found.items() if stat_id in keys and value}
    return gains, set(unknown)


@dataclass
class StatChangeSearch:
    """What a stat changes log is narrowed to (#500): the same for a player, any entity and a group."""
    reason: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    period: int | str | None = None
    direction: str | None = None
    order: str = "newest"
    player: str | None = None


def stat_change_search(
    reason: str | None = Query(None, max_length=64, description="Only the changes of this reason (an event's name)"),
    since: Annotated[datetime | None, NAIVE_UTC, Query(description="Only the changes from this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC, Query(description="Only the changes before this moment")] = None,
    period: str | None = Query(None, max_length=200, pattern=PERIOD_FILTER,
                               description="Only the changes made while this period was open: its id, or "
                                           "<kind>:<scope> for every period of a kind about one thing (map:ze_mako)"),
    direction: Literal["gained", "lost"] | None = Query(None, description="Only the gains, or only the losses"),
    order: Literal["newest", "oldest", "gained", "lost"] = Query(
        "newest", description="newest or oldest first, or the biggest gains / losses first"),
    player: str | None = Query(None, max_length=128,
                               description="A group's log: only the changes of this member (their target name)"),
) -> StatChangeSearch:
    return StatChangeSearch(reason or None, since, until, period, direction, order, player or None)


@router.get("/{server_ref}/players/{target_name}/stat-changes")
async def list_player_stat_changes(
    target_name: str,
    search: StatChangeSearch = Depends(stat_change_search),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    Why this player's main stat is what it is (#363): every gameplay change of it, newest first, with the event
    that caused it, and `reasons`, what each event added up to ("+2 an infection" x 300 = +600). Searchable
    (#500): a reason, a time range or a period, gains or losses only, and the order; `reasons` follows the same
    search (but for the reason).
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")
    return await stat_changes_payload(context, repository, server, player_type, int(row["id"]), search, paging)


def reason_label(server: Any, key: str) -> str:
    """What a stat change's reason is called: its event's display name, or what a plugin's push said."""
    event = server.event_manager.get_event_by_name(key)
    if event is not None:
        return event.event_displayname
    return "Pushed by a plugin" if key == "push" else key


def period_summary(row: dict[str, Any] | None, kinds: dict[str, str]) -> dict[str, Any] | None:
    """{id, kind, kind_name, label, started_at, ended_at} of the period a stat change happened in, or None."""
    if row is None:
        return None
    started = row.get("started_at")
    label = row.get("scope_target_name") or (
        started.strftime("%Y-%m-%d %H:%M") if isinstance(started, datetime) else str(row.get("kind")))
    # `key` is the filter that asked for it: the id, or "map:ze_mako" for every map period on ze_mako (`id` null)
    period_id = int(row["id"]) if row.get("id") is not None else None
    summary = {"id": period_id, "key": row.get("key") or str(period_id), "kind": row.get("kind"),
               "kind_name": kinds.get(row.get("kind"), row.get("kind")), "label": label,
               "started_at": ser.iso(started), "ended_at": ser.iso(row.get("ended_at"))}
    if "periods" in row:
        summary["periods"] = row["periods"]
    return summary


async def _named_periods(context: WebContext, repository: WebRepository, server: Any,
                         ids: list[int | None]) -> dict[int, dict[str, Any]]:
    """
    period id -> the period to name for it: itself, or the map it is a part of. A change made during a round is
    stored with the round, the finest period there is, but the map is where it happened (`is_part`, #535).
    """
    types = server.period_manager.types
    periods = await context.run(repository.periods_by_ids, ids)
    parts = {period_id: period for period_id, period in periods.items()
             if period.get("parent_id") and period["kind"] in types
             and is_part(types[period["kind"]], types.values())}
    if not parts:
        return periods
    parents = await context.run(repository.periods_by_ids, [period["parent_id"] for period in parts.values()])
    for period_id, period in parts.items():
        parent = parents.get(int(period["parent_id"]))
        # a round that opened while no map was open is inside the day: that one keeps its own name
        if parent is not None and parent["kind"] in types and is_part(types[period["kind"]], [types[parent["kind"]]]):
            periods[period_id] = parent
    return periods


async def stat_changes_payload(context: WebContext, repository: WebRepository, server: Any, player_type: Any,
                               subject: int | list[int], search: StatChangeSearch | None, paging: Paging,
                               viewer: Viewer | None = None) -> dict:
    """
    The main stat's changes of one entity of `player_type` (`subject` an id: a player, or since then any type's
    entity, a weapon or a map), or of a group's members together (#385, a list of ids):
    then each change also says whose it was (`player`), null for a member who hid their profile from `viewer`.
    `search` narrows it (#500), and `search` in the answer says the period it was narrowed to.
    """
    search = search or StatChangeSearch()
    reason = search.reason
    main = server.main_stat(player_type)
    empty = {"stat": None, "reasons": [], "items": [], "total": 0, "limit": paging.limit, "offset": paging.offset,
             "search": {"period": None}}
    if main is None or main.id is None:
        return empty

    def reason_name(key: str) -> str:
        return reason_label(server, key)

    kinds = {entry["kind"]: entry["display_name"] for entry in ser.period_kinds(server)}
    since, until, period, period_ids = await period_window(context, repository, server, search.period, search.since,
                                                           search.until)
    filters = {"since": since, "until": until, "direction": search.direction, "period_ids": period_ids}
    searched = {"period": period_summary(period, kinds) if period else None}

    if not isinstance(subject, int) and search.player:
        # one member of a group: still a group's log (each row says whose it is), of that member only. A member
        # who hid their profile is no member to a viewer who may not see them, or the filter would say which
        # rows are theirs.
        found = await context.run(repository.get_entity_row, player_type.id, search.player)
        member = int(found["id"]) if found else None
        if member is not None and (viewer is None or not _sensitive(viewer)):
            profile = await context.run(repository.get_player, member)
            if profile and profile.get("hide_profile"):
                member = None
        if member is None or member not in set(subject):
            return {**empty, "stat": {"stat_key": main.stat_key, "display_name": main.display_name},
                    "search": searched}
        subject = [member]

    if isinstance(subject, int) or len(subject) == 1 and search.player:
        rows, total = await context.run(repository.player_stat_changes, server.id, subject, int(main.id),
                                        paging.limit, paging.offset, reason or None, True,
                                        order=search.order, **filters)
        reasons = await context.run(repository.player_stat_change_reasons, server.id, subject, int(main.id),
                                    **filters)
    else:
        # A group's members (#385): what each reason added up to reads every change of all of them (8 s for a
        # country of 20k players over 2M changes, on a public page), so it is kept a minute, and the page's total
        # is the reasons' count instead of a second pass over the same rows (4.8 s). Only the page is read anew.
        key = ("group_stat_change_reasons", server.id, int(main.id), tuple(subject), since, until, search.direction,
               tuple(period_ids or ()))
        reasons = await context.cached(key, 60.0, _group_reasons, repository, server.id, subject, int(main.id),
                                       filters)

        def read_page() -> Any:
            return context.run(repository.player_stat_changes, server.id, subject, int(main.id),
                               paging.limit, paging.offset, reason or None, False,
                               order=search.order, **filters)

        if search.order in ("gained", "lost"):     # no index gives these: every change of all of them is sorted (3.5 s)
            rows, _ = await context.cached_async((*key, reason, search.order, paging.limit, paging.offset), 60.0,
                                                 read_page)
        else:
            rows, _ = await read_page()
        total = sum(int(entry["changes"] or 0) for entry in reasons if not reason or entry["reason"] == reason)
    # where each happened: the finest period open then - the map it was played on - with a link to it
    periods = await _named_periods(context, repository, server, [change.get("period_id") for change in rows])
    items = [{"id": int(change["id"]), "reason": change["reason"], "name": reason_name(change["reason"]),
              "delta": float(change["delta"]), "value": float(change["value"]),
              "changed_at": ser.iso(change["changed_at"]),
              "period": period_summary(periods.get(int(change["period_id"])) if change.get("period_id") else None,
                                       kinds)}
             for change in rows]
    if not isinstance(subject, int):
        ids = sorted({int(change["entity_id"]) for change in rows})
        names = await context.run(repository.entity_rows_by_ids, ids)
        # the page's rows already say whose profile is hidden: no get_player() per member
        hidden: set[int] = set()
        if viewer is None or not _sensitive(viewer):
            hidden = {entity_id for entity_id, found in names.items() if found.get("hide_profile")}
        for item, change in zip(items, rows, strict=True):
            entity_id = int(change["entity_id"])
            found = names.get(entity_id)
            item["player"] = None if found is None or entity_id in hidden else {
                "target_name": found["target_name"], "name": found.get("current_name") or found["target_name"]}
    return {
        "stat": {"stat_key": main.stat_key, "display_name": main.display_name},
        "reasons": [{"reason": entry["reason"], "name": reason_name(entry["reason"]),
                     "total": float(entry["total"] or 0), "changes": int(entry["changes"] or 0),
                     "gained": float(entry["gained"] or 0), "lost": float(entry["lost"] or 0)} for entry in reasons],
        **ser.page(items, total, paging.limit, paging.offset),
        "search": searched,
    }


# How far a change's own time may be from its period's: the period's is the game server's clock when the event
# happened, the change's is the daemon's when it counted it (two clocks, and events sent late after a drop).
PERIOD_CLOCK_MARGIN = timedelta(minutes=10)


async def _keeps_its_changes(context: WebContext, repository: WebRepository, server: Any,
                             period: dict[str, Any]) -> bool:
    """
    Whether every change made during `period` is stored with it or with a period inside it. A change is stored with
    the finest period open (PeriodManager.finest_open), so that is a map, and a round inside its map. Not a day (a
    map can go on past midnight) nor an event (its first map may have started before it).
    """
    types = server.period_manager.types
    ptype = types.get(period.get("kind"))
    if ptype is None or ptype.level is None or ptype.interval_days:
        return False
    if any(other is not ptype and other.level is not None and other.level <= ptype.level
           and not is_part(other, [ptype]) for other in types.values()):
        return False
    if not is_part(ptype, types.values()):
        return True
    # the rounds from before #536 were not inside their map, and their changes are stored with the map
    parent = await context.run(repository.get_period, period["parent_id"]) if period.get("parent_id") else None
    return parent is not None and parent["kind"] in types and is_part(ptype, [types[parent["kind"]]])


async def period_window(
    context: WebContext, repository: WebRepository, server: Any, period_id: int | str | None,
    since: datetime | None, until: datetime | None,
) -> tuple[datetime | None, datetime | None, dict[str, Any] | None, list[int] | None]:
    """
    The changes made during a period (#500) - a map, but also the day or the week it was part of - laid over a
    `since`/`until` range: (since, until, the period's row or None, the period ids the changes are stored with or
    None when the time says it). A period of another server is a 404.
    """
    if period_id is None:
        return since, until, None, None
    if isinstance(period_id, str) and not period_id.isdigit():
        # every period of a kind about one thing - each time ze_mako was played - and what ran inside them: the
        # changes are stored with the period they were made in
        kind, scope = split_period_filter(server, period_id)
        spans = await context.run(repository.scope_periods, server.id, kind, scope)
        ids = await context.run(repository.period_family_ids, [int(span["id"]) for span in spans]) if spans else []
        row = {"id": None, "key": period_id, "kind": kind, "scope_target_name": scope, "started_at": None,
               "ended_at": None, "periods": len(spans)}
        return since, until, row, ids or [0]
    period_id = int(period_id)
    period = await context.run(repository.get_period, period_id)
    if period is None or int(period.get("server_id") or 0) != int(server.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No period {period_id} on {server.short_name}")
    started, ended = period.get("started_at"), period.get("ended_at")
    ids = None
    if await _keeps_its_changes(context, repository, server, period):
        ids = await context.run(repository.period_family_ids, period_id)
        # the time only bounds what is read
        started = started and started - PERIOD_CLOCK_MARGIN
        ended = ended and ended + PERIOD_CLOCK_MARGIN
    elif ended and getattr(server.period_manager.types.get(period.get("kind")), "close_event", None):
        # an event's time is in whole seconds: the kill that ends a round is in the second the round ended in
        ended += timedelta(seconds=1)
    since = max(since, started) if since and started else (since or started)
    until = min(until, ended) if until and ended else (until or ended)
    return since, until, period, ids


def _group_reasons(repository: WebRepository, server_id: int, ids: list[int], stat_id: int,
                   filters: dict[str, Any]) -> list[dict[str, Any]]:
    return repository.player_stat_change_reasons(server_id, ids, stat_id, **filters)


# How many players one comparison takes: two is the head-to-head people ask for, four is a squad, and
# every one of them is a profile's worth of reads.
COMPARE_MAX = 4


@router.get("/{server_ref}/players/compare")
async def compare_players(
    players: str = Query(..., max_length=512,
                         description=f"2 to {COMPARE_MAX} target names (SteamID64s), comma separated, in the "
                                     f"order to show them"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Two to four players side by side: "am I better than my friend" is the question a profile cannot
    answer, because it only ever shows one of them.

    Every player is read exactly the way their profile reads them - the cached entity while they are online,
    their stored values otherwise (`_player_entity`) - so the numbers here and on each profile are the same
    numbers. Per player: their stats, their rank by the stat the server ranks by, their playtime (the sitting
    they are in included), their awards (all of them, and how many they won outright) and when they were here.

    Per stat, `best` names who leads it: the **highest** value, the way every leaderboard of the server orders
    it (`stat_rank`, `!top`). A pack has no "lower is better" for a stat, so the comparison does not invent
    one; a tie for everybody leads nobody.

    Privacy is the profile's, player by player: a `hide_profile` player is a 404 for whoever could not open their
    profile (the same message), and a `hide_rank` player keeps their stats but shows no position.

    `head_to_head` is what they did **to each other**: for every event type whose roles are an attacker and a
    victim who are both players (a kill, an infection, a backstab), how many times each of them was the
    attacker against each other one. It reads the participant rows of the players themselves, newest first and
    at most `HEAD_TO_HEAD_SCAN_MAX` of them each (`WebRepository.head_to_head`): an indexed, bounded read and
    never an aggregate over the events table (#410). `capped` says when a player has more events than that
    kept, i.e. the counts are of their most recent ones. Events are only kept `CleanupTimeDays`, which is the
    window these counts cover.
    """
    names = [name.strip() for name in players.split(",") if name.strip()]
    if len(set(names)) != len(names):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The same player is in the comparison twice")
    if not 2 <= len(names) <= COMPARE_MAX:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Compare 2 to {COMPARE_MAX} players, not {len(names)}")

    player_type = server.entity_manager.player_entity_type
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    sensitive = _sensitive(viewer)
    main = server.main_stat(player_type)
    compared: list[dict[str, Any]] = []
    values: dict[str, dict[str, Any]] = {}            # stat_key -> target_name -> value
    for target_name in names:
        row = await context.run(repository.get_entity_row, player_type.id, target_name)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
        profile = await context.run(repository.get_player, int(row["id"]))
        # exactly the profile's rule (get_player): one hidden profile is enough to refuse the comparison, so it
        # cannot be read a column at a time through somebody else's
        if profile and profile["hide_profile"] and not sensitive:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")
        entity, stat_rows, info_rows = await _player_entity(context, repository, player_type, row, profile)
        payload = (ser.entity(entity, include_hidden, entity_manager=server.entity_manager) if stat_rows is None
                   else ser.entity(entity, include_hidden, stat_rows, info_rows, server.entity_manager))
        for stat in payload["stats"]:
            values.setdefault(stat["stat_key"], {})[target_name] = stat["value"]

        online = server.player_manager.is_online(target_name)
        playtime = await context.run(repository.player_playtime_seconds, int(row["id"]))
        live = server.player_manager.sessions.get(target_name)
        if live is not None:
            for key, value in live.totals(time.monotonic()).items():
                playtime[key] = int(playtime.get(key, 0)) + int(value)

        rank = None
        if main is not None and not main.is_derived:
            value = values.get(main.stat_key, {}).get(target_name)
            hidden_rank = bool((profile or {}).get("hide_rank")) and not sensitive
            # the server's ranking rules: a bot or a player away too long has no place, and takes nobody's
            rules = server.ranking_rules()
            hidden_rank = hidden_rank or not rules.keeps(row["target_name"], (profile or {}).get("last_seen"))
            rank = {"stat_key": main.stat_key, "display_name": main.display_name, "value": value,
                    "position": None if hidden_rank else await context.run(
                        repository.stat_rank, main.id, main.stat_type.column, value, int(row["id"]), True, rules)}
        _awards, awards_total = await context.run(repository.list_awards, server.id, int(row["id"]), None, 1, 0)
        _firsts, awards_first = await context.run(repository.list_awards, server.id, int(row["id"]), None, 1, 0,
                                                  rank=1)
        compared.append({
            "target_name": target_name,
            "entity_id": int(row["id"]),
            "name": (profile or {}).get("current_name") or payload["name"],
            "image": payload["image"],
            "online": online,
            "first_joined": ser.iso((profile or {}).get("first_joined")),
            "last_seen": ser.iso((profile or {}).get("last_seen")),
            "playtime": playtime,
            "rank": rank,
            "awards_total": awards_total,
            "awards_first": awards_first,
        })

    # the stats in the order a listing of players leads with (the ranked one first), then the rest as defined
    leading = ser.main_stat_definitions(player_type, server, include_hidden, limit=len(player_type.stats))
    ordered = leading + [definition for definition in player_type.stats.values()
                         if definition not in leading and (include_hidden or not definition.is_hidden)]
    stats = []
    for definition in ordered:
        by_player = values.get(definition.stat_key)
        if by_player is None:
            continue
        stats.append({
            "stat_key": definition.stat_key,
            "display_name": definition.display_name,
            "type": definition.stat_type.value,
            "is_main": definition.is_main or definition is main,
            "is_leaderboard": definition.is_leaderboard,
            "is_derived": definition.is_derived,
            "values": [by_player.get(name) for name in names],
            "best": _leaders(by_player, names),
        })

    return {
        "server": {"id": server.id, "short_name": server.short_name, "name": server.name},
        "players": compared,
        "stats": stats,
        "ranked_by": ({"stat_key": main.stat_key, "display_name": main.display_name}
                      if main is not None and not main.is_derived else None),
        "head_to_head": await _head_to_head(context, repository, server, compared),
    }


def _leaders(by_player: dict[str, Any], names: list[str]) -> list[str]:
    """
    Who leads one stat of a comparison: the highest value, as the server's leaderboards order it. Nobody when
    there is nothing to tell apart - everybody tied, or fewer than two numbers - since highlighting all four of
    a row of zeros would say "best" about nothing.
    """
    numbers = {name: by_player.get(name) for name in names
               if isinstance(by_player.get(name), (int, float)) and not isinstance(by_player.get(name), bool)}
    if len(numbers) < 2 or len(set(numbers.values())) == 1:
        return []
    top = max(numbers.values())
    return [name for name in names if numbers.get(name) == top]


async def _head_to_head(context: WebContext, repository: WebRepository, server: Any,
                        compared: list[dict[str, Any]]) -> dict[str, Any]:
    """
    What the compared players did to each other, per event type with an attacker and a victim who are
    both players. See compare_players for the bound; the event types are the server's own, so a pack whose
    kill is called something else, or that adds an infection, is counted without anybody listing it.
    """
    player_code = server.entity_manager.player_entity_type.code
    duels = {event.id: event for event in server.event_manager.events.values()
             if not event.dont_save
             and all(key in event.roles and event.roles[key].entity_type.code == player_code
                     for key in (HEAD_TO_HEAD_ATTACKER, HEAD_TO_HEAD_VICTIM))}
    by_id = {player["entity_id"]: player["target_name"] for player in compared}
    rows, capped = await context.run(repository.head_to_head, server.id, list(by_id), list(duels),
                                     HEAD_TO_HEAD_ATTACKER, HEAD_TO_HEAD_VICTIM)
    events: dict[int, dict[str, Any]] = {}
    for found in rows:
        event = duels.get(int(found["event_type_id"]))
        attacker, victim = by_id.get(int(found["attacker_id"])), by_id.get(int(found["victim_id"]))
        if event is None or attacker is None or victim is None:
            continue
        entry = events.setdefault(event.id, {"event_name": event.event_name,
                                             "display_name": event.event_displayname or event.event_name,
                                             "counts": []})
        entry["counts"].append({"attacker": attacker, "victim": victim, "times": int(found["times"])})
    ordered = sorted(events.values(),
                     key=lambda entry: (-sum(count["times"] for count in entry["counts"]), entry["event_name"]))
    return {"events": ordered, "capped": capped, "scan_max": HEAD_TO_HEAD_SCAN_MAX}



@router.get("/{server_ref}/players/{target_name}")
async def get_player(
    target_name: str,
    sessions: int = Query(10, ge=0, le=100, description="How many recent sessions to include"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    A player's profile: the stats of their player entity (live values when they are online), their playtime, the
    names and IPs they used, their recent sessions and the awards they won.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")

    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    entity, stat_rows, info_rows = await _player_entity(context, repository, player_type, row, profile)
    if stat_rows is None:
        payload = ser.entity(entity, include_hidden, entity_manager=server.entity_manager)
    else:
        payload = ser.entity(entity, include_hidden, stat_rows, info_rows, server.entity_manager)
        payload["cached"] = False

    # Everything below reads by the player's id alone, so it is read at once: one after the other it was sixteen
    # round trips to the database, which a database on another host makes a second or two (#652). The rank needs
    # the main stat's value, which the entity above already gave.
    entity_id = int(row["id"])
    sensitive = _sensitive(viewer)
    main = server.main_stat(player_type)
    ranked = main is not None and not main.is_derived
    main_value = next((stat["value"] for stat in payload["stats"] if stat["stat_key"] == main.stat_key), None) \
        if ranked else None
    hidden_rank = bool((profile or {}).get("hide_rank")) and not sensitive
    # the server's ranking rules (RankingShowBots, RankingInactiveDays): a bot or a player away for too long is not
    # ranked - their profile says so - and nobody counts them in front of them
    rules = server.ranking_rules()
    not_ranked = not rules.keeps(target_name, (profile or {}).get("last_seen"))
    # the Activity bar's numbers, as the Website page set them
    activity_days, grace_days, decay_per_day = await website.activity(context, repository)
    (player_number, counts, playtime, activity_rows, names, ips, session_rows, (awards, awards_total), position,
     favourites, _named) = await asyncio.gather(
        context.run(repository.entity_number, player_type.id, entity_id),
        context.run(repository.count_entities_by_type, [player_type.id]),
        context.run(repository.player_playtime_seconds, entity_id),
        context.run(repository.players_activity, [entity_id], activity_days),
        context.run(repository.player_changes, entity_id, "name", 25),
        context.run(repository.player_changes, entity_id, "ip", 25) if sensitive else _given([]),
        context.run(repository.player_sessions, entity_id, sessions) if sessions else _given([]),
        context.run(repository.list_awards, server.id, entity_id, None, 25, 0),
        context.run(repository.stat_rank, main.id, main.stat_type.column, main_value, entity_id, True, rules)
        if ranked and not hidden_rank and not not_ranked else _given(None),
        breakdowns.player_favourites(context, server, entity_id),
        # their clan and their country by name, not by the Steam group's id or a code
        listings.name_entity_infos(context, repository, server, player_type, payload.get("infos") or [], sensitive),
    )

    payload["profile"] = {
        "target_name": target_name,
        "name": (profile or {}).get("current_name") or target_name,
        # the same account in the spellings people paste elsewhere: STEAM_X:... as this game writes it, [U:1:...], the bare
        # account id. Derived, never stored - the SteamID64 is the identity - and null for a bot.
        "steam_ids": steam_ids(target_name, server.game.short_name),
        "first_joined": ser.iso((profile or {}).get("first_joined")),
        # the how-manieth player of the server they are (#302), next to how long ago they first joined
        "player_number": player_number,
        "players_total": counts.get(player_type.id, 0),
        "last_seen": ser.iso((profile or {}).get("last_seen")),
        "hide_rank": bool((profile or {}).get("hide_rank")),
        "hide_profile": bool((profile or {}).get("hide_profile")),
        "ip": (profile or {}).get("current_ip", "") if sensitive else None,
        "created_at": ser.iso(row.get("created_at")),
        "updated_at": ser.iso(row.get("updated_at")),
    }
    payload["online"] = server.player_manager.is_online(target_name)
    # Playtime, including the sitting they are in right now. `player_playtime_seconds` sums the sessions that
    # have *ended* (the open row's `session_seconds` is written on disconnect), so a player three hours into an
    # evening had a profile that said nothing about those three hours and then jumped when they left. The live
    # part comes from the daemon's own PlayerSession - the same `totals()` the online list shows, so the two
    # pages agree - and nothing is counted twice, because the open row contributes nothing to the query.
    payload["playtime"] = playtime
    live = server.player_manager.sessions.get(target_name)
    payload["session"] = None
    if live is not None:
        current = live.totals(time.monotonic())
        payload["session"] = {"state": live.state, "is_alive": bool(live.is_alive), "seconds": current,
                              "connected_at": ser.iso(utcnow() - timedelta(seconds=current["total"])),
                              "identity": live.identity}
        for key, value in current.items():
            payload["playtime"][key] = int(payload["playtime"].get(key, 0)) + int(value)
    # how active they are (#339), the same bar and percentage the players listing shows
    found = activity_rows.get(entity_id) or {}
    payload["activity"] = activity_percent((profile or {}).get("last_seen"),
                                           payload["online"] and not server.player_manager.is_guessed(target_name),
                                           utcnow(), grace_days, decay_per_day)
    payload["active_days"] = int(found.get("active_days") or 0)
    payload["activity_days"] = activity_days
    payload["names"] = [ser.with_iso(change, "first_seen", "last_seen") for change in names]
    payload["ips"] = [ser.with_iso(change, "first_seen", "last_seen") for change in ips]
    if sessions:
        payload["sessions"] = [
            {
                "connected_at": ser.iso(session["connected_at"]),
                "disconnected_at": ser.iso(session["disconnected_at"]),
                "state": session["state"],
                # the session they are in right now has no stored seconds yet (they are written on disconnect):
                # the daemon's live count, so the row is not a blank line on the profile of somebody playing
                "seconds": (payload["session"]["seconds"]
                            if session["disconnected_at"] is None and payload["session"] is not None
                            else session["session_seconds"]),
                # #737: "steam", or how a client Steam had not validated was counted (ip_match, unvalidated)
                "identity": session.get("identified_by") or "steam",
            }
            for session in session_rows
        ]
    # with the definitions: without them every trophy on a profile was labelled with its raw key and had no
    # picture, because the display name and the image live on the definition and not on the awarded row
    award_definitions = {definition.award_key: definition
                         for definitions_of_kind in server.period_manager.awards.values()
                         for definition in definitions_of_kind}
    types_by_id = {entity_type.id: entity_type for entity_type in server.entity_manager.entity_types.values()}
    payload["awards"] = [ser.award_row(award, award_definitions, types_by_id) for award in awards]
    payload["awards_total"] = awards_total
    # their trophies are shown grouped by the kind of period that gave them, finest first: an award's row carries
    # the kind but not its name or its nesting, which live on the server's period types
    payload["period_kinds"] = ser.period_kinds(server)

    if ranked:
        payload["rank"] = {
            "stat_key": main.stat_key,
            "display_name": main.display_name,
            "value": main_value,
            "position": position,
            # left out by the server's ranking rules (a bot, not seen for too long): why there is no position
            "not_ranked": not_ranked,
        }
    # their favourite map, next to their favourite team and weapon, and the per-map sections the page can open
    payload["favourites"] = breakdown.order_favourites(
        server.entity_manager.player_entity_type,
        payload["favourites"] + favourites)
    payload["favourites"] = ser.visible_favourites(server, payload["favourites"], include_hidden,
                                                   restricted_allowed(viewer))
    # the badge they wear on each ladder they climb, the way `infos` names it
    infos_by_key = {info["info_key"]: info for info in payload.get("infos") or []}
    payload["badges"] = [
        {"entity_type": ladder.code, "label": definition.display_name, "target_name": worn["value"],
         "name": worn.get("display") or worn["value"], "image": worn.get("image")}
        for definition, ladder in server.entity_manager.badge_ladders()
        if can_see_type(server, ladder, viewer) and (worn := infos_by_key.get(definition.info_key)) and worn.get("value")]
    payload["breakdowns"] = breakdowns.describe_types(server, viewer)
    # the logs that are about this player - their chat history (#202). The rows are already an entity type with
    # an info pointing here, so the profile only has to say which types those are; the listing of one narrowed
    # to this player is what the section reads.
    payload["logs"] = (ser.log_types_about(server, player_type, viewer.can(perms.PERM_HIDDEN_VIEW),
                                           restricted_allowed(viewer))
                       if viewer.can(perms.PERM_ENTITIES_VIEW) else [])
    # What a signature draws when nobody has picked anything, and how many columns it has room for (#245).
    # The panel's picker starts from these rather than guessing them: the defaults are `main_stat_definitions`,
    # which leads with the stat THIS SERVER ranks by (`Server.main_stat`) - something no browser can work out
    # from a stats array. Guessing them was the bug this replaces: picking a fifth stat would silently have
    # redrawn the other four as well.
    defaults = signature_defaults(player_type)
    payload["signature"] = {
        "stats": [f"@{column}" if isinstance(column, str) else column.stat_key
                  for column in _signature_stats(player_type, server, None, include_hidden, defaults["stats"],
                                                 defaults["favourites"])],
        # how many favourites the card has to show: its size is worked out from it
        "favourites": min(sig.MAX_FAVOURITES, sum(1 for one in payload["favourites"] if one["target_name"])),
        "max_stats": sig.MAX_STATS,
        # what the card draws when its link does not say: the manager's choice (data.signature)
        "defaults": {key: defaults[key] for key in ("theme", "bars", "activity", "activity_days", "favourites")},
        "themes": [{"value": key, "label": sig.THEME_LABELS.get(key, key)} for key in sig.THEMES],
        # the ranking's own columns a card can show besides the stats, and the columns that have a bar
        "builtins": [{"key": f"@{key}", "label": label} for key, label in SIGNATURE_BUILTINS.items()],
        "bars": sorted(player_type.ranking_bars),
    }
    # the tiles the profile leads with: the admin's choice (data.overview_tiles, #545) or the defaults
    payload["tiles"] = ser.overview_tiles(player_type, "player", include_hidden)
    # whether the profile has an Opponents tab: an admin can switch it off (the player type's data.opponents)
    payload["opponents_tab"] = opponents.settings(player_type)[0]
    payload["server"] = {"id": server.id, "short_name": server.short_name, "name": server.name}
    payload["entity_id"] = entity_id
    # ...each with the bar its column has in the ranking tables (data.ranking_bars): Activity the admin's way
    await bars.tile_bars(context, repository, server, player_type, target_name, payload)
    return payload


@router.get("/{server_ref}/players/{target_name}/opponents")
async def player_opponents(
    target_name: str,
    limit: int = Query(opponents.MAX_OPPONENTS, ge=1, le=50, description="How many opponents each stat names"),
    stat: str | None = Query(None, description="Only this stat's section (its stat_key)"),
    show_all: bool = Query(False, alias="all",
                           description="Name every opponent of each section instead of the first `limit`"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Who this player's kills, deaths, infections and other two-sided stats were against (#?): per stat, the players
    they did most of it to and the players who did most of it to them.

    What a stat counts is the stat's own rules, not a list here: `kills` is counted for the event's `attacker`, so
    its opponents are the `victim`s; `deaths` is counted for the `victim`, so its opponents are the `attacker`s.
    A pack that calls an infection something else, or adds one, is answered by its own rules. The read is the
    bounded one public pages use (#410): the player's newest `HEAD_TO_HEAD_SCAN_MAX` events of the types these
    stats count, then participants by primary key, never an aggregation over the events table.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")

    main = server.main_stat(player_type)
    main_payload = ({"stat_key": main.stat_key, "display_name": main.display_name,
                     "type": main.stat_type.value} if main is not None else None)
    # what the admin chose for the tab (the player type's data.opponents): shown or not, which stats, their order.
    # `available` is every stat the rules allow, which the panel's editor picks from
    show, keys = opponents.settings(player_type)
    every = opponents.plan(server, viewer.can(perms.PERM_HIDDEN_VIEW))
    extra = {
        "settings": {"show": show, "stats": keys},
        # every stat the rules allow, the variants (kills_ak47) too: `default` false is "not shown unless added"
        "available": [{"stat_key": one.definition.stat_key, "display_name": one.definition.display_name,
                       "default": one.default,
                       "group": one.definition.category.group if one.definition.category is not None else None}
                      for one in every],
    }
    if not show:
        # hidden by an admin: nobody reads it, the admin still gets the settings to turn it back on
        return {"sections": [], "capped": False, "scan_max": HEAD_TO_HEAD_SCAN_MAX,
                "main_stat": main_payload, "hidden": True, **extra}
    stats = opponents.chosen(every, keys)
    if stat is not None:
        stats = [section for section in stats if section.definition.stat_key == stat]
    if not stats:
        return {"sections": [], "capped": False, "scan_max": HEAD_TO_HEAD_SCAN_MAX,
                "main_stat": main_payload, **extra}
    event_type_ids = sorted({event_type_id for stat in stats for event_type_id in stat.rules})
    entity_id = int(row["id"])
    events, capped = await context.run(repository.player_events, server.id, entity_id, event_type_ids)
    participants = await context.run(repository.event_participants,
                                     [int(found["id"]) for found in events]) if events else {}
    sections = await context.run(opponents.aggregate, server, stats, entity_id, events, participants,
                                 None if show_all else limit)
    if not _sensitive(viewer):
        # an opponent who hid their profile keeps their row, so the shares and the total hold, without saying who
        for section in sections:
            for one in section["opponents"]:
                if one["hidden"]:
                    one.update(entity_id=None, target_name=None, name=HIDDEN_PLAYER_NAME)
    # their picture, resolved like every other player's: only the named opponents are looked up, in one query
    wanted = {(player_type.id, str(one["target_name"])) for section in sections for one in section["opponents"]
              if one["target_name"] is not None}
    pictures = await context.run(repository.entity_data_for, wanted) if wanted else {}
    # the stat this server ranks players by (skill, by default): the table shows how each opponent stands in it
    opponent_ids = sorted({int(one["entity_id"]) for section in sections for one in section["opponents"]
                           if one["entity_id"] is not None})
    main_values = await context.run(repository.stat_values_for, opponent_ids, [main.id]) \
        if main is not None and opponent_ids else {}
    for section in sections:
        for one in section["opponents"]:
            del one["hidden"]
            if one["target_name"] is None:
                one["image"] = one["main_stat_value"] = None
                continue
            data = pictures.get((player_type.id, str(one["target_name"])))
            one["image"] = ser.entity_image(data, player_type, one["target_name"])
            if main is not None:
                stored = (main_values.get(int(one["entity_id"])) or {}).get(main.id)
                one["main_stat_value"] = (ser.value_from_row(main.stat_type, stored) if stored is not None
                                          else main.initial_value)
            else:
                one["main_stat_value"] = None
    return {"sections": sections, "capped": capped, "scan_max": HEAD_TO_HEAD_SCAN_MAX,
            "main_stat": main_payload, **extra}



async def _given(value: Any) -> Any:
    """An awaitable of `value`: the place, in a gather, of a read that is not made."""
    return value

# what a signature can show besides the stats: the Players ranking's own columns (@activity...), named as it names them
SIGNATURE_BUILTINS = {"activity": "Activity", "playtime": "Playtime", "active_playtime": "Active playtime"}


def signature_defaults(player_type: Any) -> dict[str, Any]:
    """
    What a signature draws when its link does not say (the player type's data.signature, set by a manager on a
    profile's share card): its theme, its columns, whether their bars, the last days and the player's favourites are
    drawn. A key nobody set: dark, the server's own columns, no bars, no chart, with the favourites.
    """
    raw = player_type.data.get("signature") if isinstance(player_type.data.get("signature"), dict) else {}
    theme = raw.get("theme") if raw.get("theme") in sig.THEMES else sig.DEFAULT_THEME
    stats = [key for key in raw.get("stats") or [] if isinstance(key, str)][:sig.MAX_STATS]
    days = raw.get("activity_days")
    return {"theme": theme, "stats": stats, "bars": bool(raw.get("bars")), "activity": bool(raw.get("activity")),
            "favourites": bool(raw.get("favourites", True)),
            "activity_days": days if isinstance(days, int) and 7 <= days <= 31 else 14}


def _signature_stats(player_type: Any, server: Any, requested: str | None, include_hidden: bool,
                     defaults: list[str] | None = None, with_favourites: bool = False) -> list[Any]:
    """
    Which columns a signature draws: the ones asked for, else the manager's (data.signature.stats), else the
    ones a listing of players leads with. A column is a stat definition, or the name of one of the ranking's own
    columns ("activity", see SIGNATURE_BUILTINS) asked for as @activity.

    ?stats=kills,deaths is somebody choosing what their own card says (#238). The order is theirs too - it is
    the order they typed - because "put my K/D first" is most of the reason to choose at all. Up to
    sig.MAX_STATS of them: the card wraps into rows of four and grows (#245).

    Unknown keys are **dropped, not refused**, and a request whose keys all vanish falls back to the defaults.
    That is deliberate for an endpoint whose whole job is to be an <img> in somebody else's page: a pack that
    renames a stat would otherwise turn every signature pasted before the rename into a broken-image icon in a
    forum nobody can edit. A hidden stat is dropped the same way rather than named in an error, since the
    viewer here is usually nobody at all and a 400 would confirm the key exists.
    """
    available = {definition.stat_key: definition for definition in player_type.stats.values()
                 if include_hidden or not definition.is_hidden}

    def pick(keys: list[str]) -> list[Any]:
        chosen: list[Any] = []
        for key in keys:
            key = key.strip()
            column = (key[1:] if key[1:] in SIGNATURE_BUILTINS else None) if key.startswith("@") else available.get(key)
            if column is not None and column not in chosen:
                chosen.append(column)
            if len(chosen) >= sig.MAX_STATS:
                break
        return chosen

    # the card with the favourites leads with what the profile does: the tiles the pack or an admin chose for it
    tiles = [f"@{key}" if kind == "builtin" else key for kind, key in player_type.overview_tiles or []
             if kind in ("stat", "builtin")] if with_favourites else []
    # server matters to the last fallback: it is what puts the stat this server RANKS by first (Server.main_stat)
    return (pick((requested or "").split(",")) or pick(defaults or []) or pick(tiles)
            or ser.main_stat_definitions(player_type, server, include_hidden, limit=sig.MAX_STATS))


@router.get("/{server_ref}/players/{target_name}/signature.svg")
async def player_signature(
    target_name: str,
    theme: str | None = Query(None, pattern="^(" + "|".join(sig.THEMES) + ")$",
                              description="Which of the website's themes to draw it in; none = the server's default"),
    stats: str | None = Query(None, max_length=1024,
                              description=f"Up to {sig.MAX_STATS} columns, comma separated, in the order to draw "
                                          f"them: stat keys, or @activity, @playtime, @active_playtime. Unknown "
                                          f"keys are ignored; empty = the server's default"),
    activity: bool | None = Query(None, description="Draw a bar per day of activity_days under the stats"),
    activity_days: int | None = Query(None, ge=7, le=31, description="How many days that chart covers"),
    show_bars: bool | None = Query(None, alias="bars",
                                   description="Draw each column's bar, the one the Players ranking draws for it"),
    show_favourites: bool | None = Query(None, alias="favourites",
                                         description="Draw the player's favourites (team, weapon, map...) beside the stats, "
                                                     "on a wider card; none = the server's default"),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> Response:
    """
    A player's stats as one picture, to paste somewhere else (#238): a forum signature, a clan page.

    It is an **image**, not a page: `<img src=".../signature.svg">` and nothing more, which is what makes it
    embeddable at all. `GET /api/servers/{ref}/players/{target}` already answers everything on it, but a forum
    post cannot run a fetch and build a card - it can put an `<img>` in a signature, and that is the whole
    point of this route existing next to that one.

    It is a **public read**, because the browser that loads it is a stranger's on somebody else's site, with no
    session and no CSRF header. So it carries only what the public profile carries: the player's name, their
    main stats, their rank and their playtime. Never an IP, never a hidden stat, and a `hide_profile` player is
    a 404 here exactly as they are on their profile - the one place a privacy flag must not leak is the one
    that renders on a page we do not control.

    `Cache-Control` is a minute. A signature in a busy thread is requested by every reader who scrolls past it,
    and a stat that is sixty seconds old is not wrong in a forum post; without it, one popular thread is a
    request per view per reader.

    Their avatar is **embedded**, not linked: a sealed SVG has no network, so a Steam URL in an `<image>` would
    draw nothing. `context.avatars` turns the stored picture into a `data:` URI - off the event loop, cached,
    and None whenever it cannot (no picture, a dead URL, something that is not an image), where the card falls
    back to their initials.

    `?stats=kills,deaths` picks what it says and in which order; without it, the columns are the ones a listing
    of players leads with. See `_signature_stats` for why an unknown key is ignored rather than refused. Four
    stats is one row and the card is 150 units tall as it always was; the fifth starts a second row and the
    card grows with it, up to `sig.MAX_STATS` (#245) - so a snippet pasted before this change draws exactly
    the picture it drew then, and one pasted after it is as tall as what somebody chose to put on it.

    `?activity=1` adds a bar per day of `activity_days` (a fortnight by default): how long they played each
    day, scaled to their own busiest day. "Do they still play here" is the question a signature on a clan page
    is really asked, and no column of totals answers it - a player with 400 hours who stopped in March looks
    exactly like one who is there every night.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")

    # what the link does not say is the server's default (a manager's choice on a profile's share card)
    defaults = signature_defaults(player_type)
    theme = theme or defaults["theme"]
    activity = defaults["activity"] if activity is None else activity
    activity_days = activity_days or defaults["activity_days"]
    want_bars = defaults["bars"] if show_bars is None else show_bars
    want_favourites = defaults["favourites"] if show_favourites is None else show_favourites

    # hidden stats stay hidden: the viewer here is usually nobody at all, so this is the public set
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    entity, stat_rows, info_rows = await _player_entity(context, repository, player_type, row, profile)
    payload = (ser.entity(entity, include_hidden, entity_manager=server.entity_manager) if stat_rows is None
               else ser.entity(entity, include_hidden, stat_rows, info_rows, server.entity_manager))
    by_key = {stat["stat_key"]: stat for stat in payload["stats"]}
    # what they chose, else the manager's, else the columns a listing of players leads with
    chosen_columns = _signature_stats(player_type, server, stats, include_hidden, defaults["stats"], want_favourites)

    # the rank, unless they hid it. A hidden rank draws nothing rather than "unranked": the flag means the
    # position is not public, not that they have none.
    rank: int | None = None
    rank_label: str | None = None
    main = server.main_stat(player_type)
    hidden_rank = bool((profile or {}).get("hide_rank")) and not _sensitive(viewer)
    rules = server.ranking_rules()
    hidden_rank = hidden_rank or not rules.keeps(row["target_name"], (profile or {}).get("last_seen"))
    if main is not None and not main.is_derived and not hidden_rank:
        value = (by_key.get(main.stat_key) or {}).get("value")
        position = await context.run(repository.stat_rank, main.id, main.stat_type.column, value, int(row["id"]),
                                     True, rules)
        if position:
            rank, rank_label = int(position), main.display_name

    playtime = await context.run(repository.player_playtime_seconds, int(row["id"]))
    seconds = playtime.get("total") if isinstance(playtime, dict) else playtime
    online = server.player_manager.is_online(target_name)
    if online:
        live = server.player_manager.sessions.get(target_name)
        if live is not None:
            seconds = int(seconds or 0) + int(live.totals(time.monotonic()).get("total") or 0)

    # the columns as the card draws them: a stat's value, or one of the ranking's own (activity, playtime)
    active_seconds = playtime.get("active") if isinstance(playtime, dict) else None
    if online:
        live = server.player_manager.sessions.get(target_name)
        if live is not None:
            active_seconds = int(active_seconds or 0) + int(live.totals(time.monotonic()).get("active") or 0)
    _window, grace_days, decay_per_day = await website.activity(context, repository)
    activity_value = activity_percent((profile or {}).get("last_seen"),
                                      online and not server.player_manager.is_guessed(target_name),
                                      utcnow(), grace_days, decay_per_day)
    columns: list[dict[str, Any]] = []
    for column in chosen_columns:
        if isinstance(column, str):
            figure = {"activity": f"{activity_value}%", "playtime": sig.format_duration(seconds),
                      "active_playtime": sig.format_duration(active_seconds)}[column]
            columns.append({"key": f"@{column}", "kind": "builtin", "column": column,
                            "display_name": SIGNATURE_BUILTINS[column], "figure": figure})
        elif column.stat_key in by_key:
            columns.append({**by_key[column.stat_key], "key": column.stat_key, "kind": "stat"})
    if want_bars and columns:
        # each column's bar is the one the Players ranking draws for it (data.ranking_bars, api/web/bars.py)
        item: dict[str, Any] = {"stats": payload["stats"], "infos": payload.get("infos") or [],
                                "playtime": seconds, "active_playtime": active_seconds,
                                "activity": activity_value, "rank": rank}
        specs = await bars.attach_bars(
            context, repository, server, player_type,
            [{"kind": cell["kind"], "key": cell.get("column") or cell["key"]} for cell in columns],
            [{"id": int(row["id"]), "target_name": target_name}], [item])
        for cell in columns:
            key = cell["key"]
            percent = (item.get("bars") or {}).get(key)
            if key in specs and percent is not None:
                cell.update(bar=percent, bar_high=specs[key].get("high"), bar_low=specs[key].get("low"))

    avatar = await context.run(context.avatars.data_uri, payload.get("image"))
    # their last days, only when the card asks for them: it is a query of its own, and a signature in a busy
    # thread is loaded once per reader (the minute of Cache-Control is what keeps that bearable either way)
    days = (await context.run(repository.player_activity, int(row["id"]), activity_days)) if activity else None
    favourites = []
    if want_favourites:
        # as the profile lists them: by their stats, and their favourite map from its breakdown
        rows = breakdown.order_favourites(player_type, payload["favourites"] + await breakdowns.player_favourites(
            context, server, int(row["id"])))
        rows = [one for one in ser.visible_favourites(server, rows, include_hidden, restricted_allowed(viewer))
                if one["target_name"]][:sig.MAX_FAVOURITES]
        for one in rows:
            favourites.append({"label": one["display_name"] or one["entity_type_display_name"] or one["group"],
                               "name": one["name"], "image_fit": one.get("image_fit"),
                               "image": await context.run(context.avatars.data_uri, one.get("image"))})
    document = sig.render(
        name=(profile or {}).get("current_name") or target_name,
        server_name=server.name,
        avatar=avatar,
        stats=columns,
        playtime_seconds=seconds,
        rank=rank,
        rank_label=rank_label,
        online=online,
        theme=theme,
        activity=days,
        favourites=favourites,
    )
    return Response(
        document,
        media_type="image/svg+xml; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=60",
            "X-Content-Type-Options": "nosniff",
            # defence in depth for the case this is OPENED rather than embedded: an SVG reached directly is a
            # document, and a document may run script. This one has none - every value is escaped - and the
            # policy says so, so a hole in the escaping is not also a stored XSS on our own origin.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )


class SignatureDefaultsBody(Body):
    theme: str = Field(sig.DEFAULT_THEME, description="One of the website's themes")
    stats: list[str] = Field(default_factory=list, max_length=sig.MAX_STATS,
                             description="Columns: stat keys or @activity, @playtime, @active_playtime; [] = the server's own")
    bars: bool = False
    activity: bool = False
    activity_days: int = Field(14, ge=7, le=31)
    favourites: bool = True


@router.put("/{server_ref}/players/signature-defaults")
async def set_signature_defaults(
    body: SignatureDefaultsBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    What every player's signature draws when its link does not say (the player type's `data.signature`): the
    theme, the columns, their bars and the chart of the last days. A pasted card that names none of them follows
    this, so changing it changes every such card; one that named its own keeps them.
    """
    if body.theme not in sig.THEMES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown theme '{body.theme}': {', '.join(sig.THEMES)}")
    player_type = server.entity_manager.player_entity_type
    known = set(player_type.stats) | {f"@{key}" for key in SIGNATURE_BUILTINS}
    unknown = [key for key in body.stats if key not in known]
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Not a column of a signature: {', '.join(unknown)}")
    choice = {"theme": body.theme, "stats": list(dict.fromkeys(body.stats)), "bars": body.bars,
              "activity": body.activity, "activity_days": body.activity_days, "favourites": body.favourites}
    data = {**player_type.data, "signature": choice}
    await server.entity_manager.register_entity_type(player_type.code, player_type.display_name, data)
    await context.audit(viewer, "player.signature_defaults", f"server:{server.short_name}", choice,
                        client_ip(request))
    return {"success": True, "defaults": signature_defaults(server.entity_manager.player_entity_type)}


@router.get("/{server_ref}/players/{target_name}/favourites/{group}")
async def player_favourite(
    target_name: str,
    group: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    One of a player's favourites in full: the winner, the podium and the whole ranking, each entry with the
    stats its score was made of (`ranking[].stats`: value and weight), and how the favourite is decided
    (`score`, `source`). The profile's tiles carry the answer; this is the page behind one of them.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"]))
    if profile and profile["hide_profile"] and not _sensitive(viewer):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That player hid their profile")

    entity, stat_rows, _info_rows = await _player_entity(context, repository, player_type, row, profile)
    # every stat, hidden ones included, exactly as the profile adds them up (serializers.entity)
    context_values = entity.to_context()
    values = {definition.stat_key: ser.stat_value(entity, definition, context_values, stat_rows)["value"]
              for definition in player_type.stats.values()}
    hidden = set() if viewer.can(perms.PERM_HIDDEN_VIEW) else {
        definition.stat_key for definition in player_type.stats.values() if definition.is_hidden}
    rows = ser.describe_favourites(player_type.favourites(lambda definition: values.get(definition.stat_key)),
                                   server.entity_manager, with_stats=True, hidden=hidden)
    rows += await breakdowns.player_favourites(context, server, int(row["id"]), with_stats=True, hidden=hidden)
    rows = ser.visible_favourites(server, rows, viewer.can(perms.PERM_HIDDEN_VIEW), restricted_allowed(viewer))
    return favourite_page(server, player_type, player_type, breakdown.order_favourites(player_type, rows), group, hidden, {
        "target_name": target_name, "name": (profile or {}).get("current_name") or entity.display_name,
        "image": ser.entity_image(entity.data, player_type, target_name)})


def favourite_page(server: Any, entity_type: Any, counted_type: Any, rows: list[dict[str, Any]], group: str,
                   hidden: Collection[str], owner: dict[str, Any]) -> dict[str, Any]:
    """
    The favourite `group` among the `rows` of one entity (`owner`, of `entity_type`), for its page: with the others it
    has, and the columns of its score - stats of `counted_type`, the members' type on a group's.
    """
    favourite = next((one for one in rows if one["group"] == group), None)
    if favourite is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"{entity_type.display_name} of {server.short_name} have no favourite '{group}'")
    favourite["others"] = [{"group": one["group"], "display_name": one["display_name"],
                            "entity_type_display_name": one["entity_type_display_name"]}
                           for one in rows]
    favourite["owner"] = {"type": entity_type.code, **owner}
    if entity_type.is_player:
        favourite["player"] = owner
    # what the score is made of, as the page's columns: a breakdown's own counts, or the stats it adds up
    def column(key: str) -> dict[str, Any]:
        if "breakdown" in favourite["source"] and key in breakdown.COUNTS:
            return dict(breakdown.COUNTS[key])
        definition = counted_type.stats.get(key)
        return ({"display_name": definition.display_name, "type": definition.stat_type.value}
                if definition is not None else {"display_name": key, "type": "float"})

    favourite["score_columns"] = [{"stat_key": key, "weight": weight, **column(key)}
                                  for key, weight in favourite["score"].items() if key not in hidden]
    favourite["score_columns"] += [{"stat_key": key, "weight": weight, "multiplies": True, **column(key)}
                                   for key, weight in (favourite.get("multiply") or {}).items() if key not in hidden]
    return favourite


@router.get("/{server_ref}/players/{target_name}/events")
async def player_events(
    target_name: str,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_EVENTS_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """The raw events this player took part in, in any role (from pulsestats_event_participants)."""
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    rows, total = await context.run(repository.list_events, server.id, None, int(row["id"]),
                                    paging.limit, paging.offset)
    with_server_roles(server, rows)     # an award_given still says which server gave it (#265)
    without_unseen_types(server, rows, viewer)
    return ser.page([ser.event_row(event) for event in rows], total, paging.limit, paging.offset)


@router.patch("/{server_ref}/players/{target_name}/privacy")
async def set_privacy(
    target_name: str,
    body: PlayerPrivacyBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Set a player's privacy flags (what the plugin's privacy command does). The cached player object is updated too,
    so the daemon applies it without waiting for a reconnect.
    """
    if body.hide_rank is None and body.hide_profile is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    profile = await context.run(repository.get_player, int(row["id"])) or {}

    hide_rank = bool(profile.get("hide_rank")) if body.hide_rank is None else body.hide_rank
    hide_profile = bool(profile.get("hide_profile")) if body.hide_profile is None else body.hide_profile
    await context.run(context.repository.update_player_privacy, int(row["id"]), hide_rank, hide_profile)
    cached = player_type.get_entity_by_targetname(target_name)
    if cached is not None:
        cached.hide_rank, cached.hide_profile = hide_rank, hide_profile
    await context.audit(viewer, "player.privacy", f"server:{server.short_name}/{target_name}",
                        {"hide_rank": hide_rank, "hide_profile": hide_profile}, client_ip(request))
    return {"success": True, "hide_rank": hide_rank, "hide_profile": hide_profile}


@router.post("/{server_ref}/players/{target_name}/avatar")
async def refresh_avatar(
    target_name: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_ENTITIES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Ask Steam for this player's picture now, and store it as their `data.image`.

    The daemon does this by itself when somebody connects (`Steam.Avatars`), keeps it for
    `Steam.AvatarRefreshDays` and never touches a picture an admin chose by hand. This is the panel's way to say
    "that is out of date" (somebody changed their Steam picture this afternoon), and to take a picture back from
    manual to Steam's: it ignores both the cache and the `manual` marker.

    `success` is false with a `reason` rather than an error for the two ordinary outcomes - no Web API key, and
    Steam having no picture for that account - because neither is something the panel did wrong.
    """
    player_type = server.entity_manager.player_entity_type
    row = await context.run(repository.get_entity_row, player_type.id, target_name)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No player '{target_name}' on {server.short_name}")
    if not server.pulsestats_handler.steam_avatars.enabled:
        return {"success": False, "reason": "This installation has no Steam Web API key (Steam.WebAPIKey).",
                "image": (row.get("data") or {}).get("image")}

    # the cached object when the daemon has one (an online player), else a throw-away with the stored data: both
    # end in the same UPDATE, and the cached one keeps the daemon's copy in step
    player = player_type.get_entity_by_targetname(target_name)
    detached = player is None
    if detached:
        player = player_type.entity_class(id=int(row["id"]), type=player_type,
                                          target_name=row["target_name"], data=row.get("data") or {})
    url = await server.player_manager.apply_steam_avatar(player, force=True)
    await context.audit(viewer, "player.avatar", f"server:{server.short_name}/{target_name}",
                        {"image": url}, client_ip(request))
    if not url:
        return {"success": False, "reason": "Steam has no picture for this account.",
                "image": (player.data or {}).get("image")}
    return {"success": True, "image": url, "image_source": "steam"}


@router.get("/{server_ref}/activity")
async def activity(
    days: int = Query(14, ge=1, le=120),
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Sessions and distinct players per day: the server page's activity chart."""
    if not viewer.can(perms.PERM_PLAYERS_VIEW) and not viewer.can(perms.PERM_SERVERS_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot see this server's activity")
    rows = await context.run(repository.activity, server.id, days)
    return {"items": [{"day": str(row["day"]), "sessions": int(row["sessions"]), "players": int(row["players"])}
                      for row in rows], "days": days}


# ======================================================================================
# The global search: one box for every server
# ======================================================================================
@search_router.get("/search")
async def search_everywhere(
    q: str = Query(..., max_length=128, description="A name (at least 2 characters), or a SteamID in any spelling"),
    game: str | None = Query(None, max_length=64, description="Only the servers of this game (short_name or id)"),
    server: str | None = Query(None, max_length=64, description="Only this server (short_name or id)"),
    limit: int = Query(SEARCH_DEFAULT_LIMIT, ge=1, le=SEARCH_MAX_LIMIT, description="How many people at most"),
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_PLAYERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    A player on every server at once: the search box in the website's header. A community with a CS:S server,
    a TF2 server and a zombie-escape one used to have three Players pages and no way to ask "where does Dolly
    play"; this is that question, answered once.

    `q` is a name (at least SEARCH_MIN_LENGTH characters) or a SteamID in any spelling people
    paste - `STEAM_1:0:123`, `[U:1:246]`, a SteamID64, a steamcommunity.com/profiles/ URL - which is turned into
    the SteamID64 and matched exactly (utils.common.parse_steam_id). A name is their current one, then any name
    they used before (#778); with `players.view_sensitive`, text that is the start of an IP address also finds
    whoever has or had that address. Each item's `matched_on` says which ("name", "old_name", "ip",
    "steam_id") and `matched_value` the old name or the address that matched.

    The answer is grouped by **person**: the same SteamID on three servers is one item with three `servers`,
    each with the server, its game, when they were last seen there, whether they are on it now and their value
    of that server's main stat. Items are ordered by how well they matched (`match`: exact, then a name that
    starts with `q`, then one that contains it), then by who was seen most recently.

    The servers searched are the ones /api/servers lists for this viewer (a hidden server or game only with
    `hidden.view`); `?game=` and `?server=` narrow them. Privacy is the per-server listing's: a
    `hide_profile` player is only found with `players.view_sensitive`. The query is bounded (#410): a
    SteamID is an index probe per server, a name is read prefix first from idx_players_name
    (WebRepository.search_players) and never more than `limit` x SEARCH_ROWS_PER_PERSON rows.
    """
    text = q.strip()
    steam64 = parse_steam_id(text)
    if steam64 is None and len(text) < SEARCH_MIN_LENGTH:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Type at least {SEARCH_MIN_LENGTH} characters of a name, or a SteamID")
    if not viewer.can(perms.PERM_SERVERS_VIEW):
        if not viewer.is_authenticated:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Sign in to use this ({perms.PERM_SERVERS_VIEW})")
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"Your role ({viewer.role_name}) is missing '{perms.PERM_SERVERS_VIEW}'")
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    servers = context.servers(include_hidden)
    if game:
        found_game = context.find_game(game)
        if found_game is None or (found_game.hidden and not include_hidden):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No game '{game}'")
        servers = [one for one in servers if one.game.id == found_game.id]
    if server:
        found_server = context.find_server(server)
        if found_server is None or not context.server_visible(found_server, include_hidden):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No server '{server}'")
        servers = [one for one in servers if one.id == found_server.id]

    by_type = {one.entity_manager.player_entity_type.id: one for one in servers
               if one.entity_manager.player_entity_type is not None}
    sensitive = _sensitive(viewer)
    # an address is searched for whoever may see addresses (#778), beside the name it could also be
    ip = text if sensitive and steam64 is None and looks_like_ip(text) else None
    # a bare account id (301015813) is not a sure SteamID: it is looked up as one AND as a name (search_steam64)
    account = search_steam64(text) if steam64 is None else None
    rows = await context.run(repository.search_players, list(by_type), None if steam64 else text, steam64 or account,
                             sensitive, limit * SEARCH_ROWS_PER_PERSON, ip)

    # each server's main stat, the number its Players page ranks by: one query for every row of the answer
    mains = {}
    for type_id, one in by_type.items():
        main = one.main_stat(one.entity_manager.player_entity_type)
        if main is not None and (include_hidden or not main.is_hidden):
            mains[type_id] = main
    stored = await context.run(repository.stat_values_for, [int(row["id"]) for row in rows if row["type_id"] in mains],
                               {main.id for main in mains.values()})

    now = utcnow()
    people: dict[Any, dict[str, Any]] = {}
    for row in rows:
        one = by_type.get(int(row["type_id"]))
        if one is None:
            continue
        player_type = one.entity_manager.player_entity_type
        target = row["target_name"]
        online = one.player_manager.is_online(target)
        main = mains.get(int(row["type_id"]))
        main_stat = None
        if main is not None:
            cached = player_type.get_entity_by_targetname(target)
            value_row = (stored.get(int(row["id"])) or {}).get(main.id)
            if cached is not None and main.stat_key in cached.stats:
                value = cached.stats[main.stat_key].value          # memory is ahead of the last flush
            else:
                value = ser.value_from_row(main.stat_type, value_row) if value_row else main.initial_value
            main_stat = {"stat_key": main.stat_key, "display_name": main.display_name,
                         "type": main.stat_type.value, "value": value}
        seen = now if online else row.get("last_seen")
        # one person per SteamID; anything else (a bot's "BOT_Jerry") is only itself on its own server
        key = target if steam_ids(target) is not None else (one.id, target)
        person = people.get(key)
        if person is None:
            person = people[key] = {"target_name": target, "name": row.get("current_name") or target,
                                    "image": None, "steam_ids": None, "match": None,
                                    "matched_on": None, "matched_value": None,
                                    "online": False, "servers": [], "_rank": 4, "_seen": None}
        image = ser.entity_image(row.get("data") or {}, player_type, target)
        newer = person["_seen"] is None or (seen is not None and seen > person["_seen"])
        if newer:
            # the name, the picture and the SteamID spelling of where they were seen last: the freshest
            person["steam_ids"] = steam_ids(target, one.game.short_name)
            person["name"] = row.get("current_name") or target
            person["_seen"] = seen
        if image and (newer or not person["image"]):
            person["image"] = image
        rank = int(row.get("match_rank") or 0)
        if rank < person["_rank"]:
            # what found them, from their best match: a name they used before or an address says which (#778)
            person["_rank"] = rank
            person["matched_on"] = row.get("matched_on") or (
                "steam_id" if row["target_name"] == (steam64 or account) else "name")
            person["matched_value"] = row.get("matched_value")
        person["online"] = person["online"] or online
        person["servers"].append({
            "server_id": one.id,
            "server": one.short_name,
            "server_name": one.name,
            "game": one.game.short_name,
            "game_name": one.game.name,
            "last_seen": ser.iso(row.get("last_seen")),
            "online": online,
            "main_stat": main_stat,
            **({"hide_profile": bool(row.get("hide_profile"))} if sensitive else {}),
        })

    ranks = ("exact", "prefix", "contains")
    ordered = sorted(people.values(), key=lambda person: (
        person["_rank"], -(person["_seen"].timestamp() if person["_seen"] is not None else 0.0)))
    items = []
    for person in ordered[:limit]:
        rank, seen = person.pop("_rank"), person.pop("_seen")
        person["match"] = ranks[min(rank, 2)]
        person["last_seen"] = ser.iso(seen)
        # where they are right now first, then where they were seen most recently
        person["servers"].sort(key=lambda entry: entry["last_seen"] or "", reverse=True)
        person["servers"].sort(key=lambda entry: not entry["online"])
        items.append(person)
    return {
        "query": text,
        "matched_by": "steam_id" if steam64 else "name",
        # the text was an address too, and the viewer may search addresses (#778)
        "searched_ips": ip is not None,
        "steam64": steam64,
        "min_length": SEARCH_MIN_LENGTH,
        "limit": limit,
        "items": items,
        # more people matched than were shown: a longer name narrows it
        "more": len(ordered) > limit or len(rows) >= limit * SEARCH_ROWS_PER_PERSON,
        "servers_searched": len(by_type),
    }
