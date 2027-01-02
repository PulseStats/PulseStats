"""
api/web/serializers.py

Daemon objects -> JSON. These functions are the only place that knows what the website sees of a Game, a Server,
an EntityType, a definition, an Entity or a Period, so a field is renamed in one place.

Two rules:

* **Live values come from the object, not the database.** `server.is_online`, `server.current_players_count`,
  `server.config.merged()`, `server.entity_manager`'s types and definitions and `server.period_manager.open` are
  the truth while the daemon runs; the database is a flush behind.
* **`include_hidden` is a permission, not an option.** The routes pass `viewer.can(PERM_HIDDEN_VIEW)`: hidden
  games, servers, stats and infos are simply absent for everyone else, so the public pages cannot leak them.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from urllib.parse import quote
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from pulsestats.Constants import HIDDEN_PLAYER_NAME, SERVER_ENTITY_TYPE, ValueType
from pulsestats.entity.sections import GENERAL
from pulsestats.entity.Entity import Entity
from pulsestats.entity.EntityType import IMAGE_FIT_DEFAULT, EntityType
from pulsestats.entity.combined import combined_aggregate, combined_inputs, combined_stats  # noqa: F401
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.game.Game import Game
from pulsestats.period.PeriodManager import PeriodType, is_part
from pulsestats.server.Server import Server
from pulsestats.utils.common import json_loads_maybe, utcnow
from pulsestats.utils.webhooks import mask_url, parse_kinds


def iso(moment: Any) -> str | None:
    """Datetimes are naive UTC everywhere in the daemon (utils.common.utcnow), so say so to the browser."""
    if isinstance(moment, datetime):
        return moment.isoformat() + ("" if moment.tzinfo else "Z")
    return None if moment is None else str(moment)


def with_iso(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    """A copy of a raw SQL row with its datetime columns in iso() form (FastAPI alone would drop the 'Z')."""
    return {**row, **{key: iso(row.get(key)) for key in keys if key in row}}


# ======================================================================================
# Games and servers
# ======================================================================================
def game(game_object: Game, include_hidden: bool = False, with_servers: bool = True) -> dict[str, Any]:
    """
    One game. `servers` is the list the UI shows, and `single_server` is the short_name when the game has exactly
    one visible server: the panel then links straight to that server instead of showing a list of one.
    """
    servers = [server for server in game_object.servers.values() if include_hidden or not server.hidden]
    servers.sort(key=lambda s: (not s.is_online, s.name.lower()))
    payload: dict[str, Any] = {
        "id": game_object.id,
        "name": game_object.name,
        "short_name": game_object.short_name,
        "hidden": game_object.hidden,
        "image": game_object.image,
        "thumbnail": game_object.thumbnail,
        "servers_count": len(servers),
        "players_online": sum(server.current_players_count for server in servers if server.is_online),
        "servers_online": sum(1 for server in servers if server.is_online),
        "single_server": servers[0].short_name if len(servers) == 1 else None,
    }
    if with_servers:
        payload["servers"] = [server_summary(server) for server in servers]
    return payload


def server_summary(server: Server) -> dict[str, Any]:
    """
    What a list of servers shows. Everything here is in memory: no query.

    `uptime_seconds` is how long it has been online, as of this response (#236). The panel ticks it from there
    rather than asking again every second - which is also why `connected_since` travels with it: a page open for
    ten minutes can re-derive the figure without a request, and a reader who leaves a tab open overnight is not
    looking at a number from last night.
    """
    return {
        "id": server.id,
        "game_id": server.game.id,
        "game_short_name": server.game.short_name,
        "name": server.name,
        # whether the name follows the game server's `hostname`, and what that is (null until its plugin said it)
        "name_from_hostname": server.name_from_hostname,
        "hostname": server.hostname,
        "short_name": server.short_name,
        "ip": server.ip,
        "port": server.port,
        "address": f"{server.ip}:{server.port}",
        "hidden": server.hidden,
        "disabled": server.disabled,
        # the ranking pause of an event (#753), as the game server last said it
        "ranking_paused": server.ranking_paused,
        "ranking_paused_since": iso(server.ranking_paused_since) if server.ranking_paused else None,
        # a stat pause of the panel holds it now (the Stat pauses page)
        "stats_held": bool(getattr(server, "stats_held", False)),
        "is_online": server.is_online,
        "connected_since": iso(server.connected_since) if server.is_online else None,
        "uptime_seconds": server_uptime(server),
        "players_online": server.current_players_count if server.is_online else 0,
        "max_players": server.max_players_count,
        "main_player_stat": server.main_player_stat,
        "image": server.image,
        "thumbnail": server.thumbnail,
        "current_map": current_map(server),
        # the type its page is under, so the map can be a link: null when the pack keeps it as plain text
        "current_map_type": current_map_type(server),
    }


def server_uptime(server: Server) -> float | None:
    """
    How many seconds this server has been online, or None when it is not (and when it is online but the daemon
    was started while it already was - there is nothing to count from, and 0 would read as "it just came up").
    """
    if not server.is_online or server.connected_since is None:
        return None
    return max(0.0, (utcnow() - server.connected_since).total_seconds())


def current_map(server: Server) -> str | None:
    """The server entity's `current_map` info, when the game pack defines one (CS:S does)."""
    if server.entity is None:
        return None
    value = server.entity.get_info_value("current_map")
    if isinstance(value, str) and value:
        return value
    return None


def current_map_type(server: Server) -> str | None:
    """The code of the entity type `current_map` names one of, None when it is not an entity info."""
    if server.entity is None:
        return None
    definition = server.entity.type.infos.get("current_map")
    return definition.value_entity_type.code if definition is not None and definition.value_entity_type is not None else None


# Conventions of the game packs, the way `current_map` above is one: the daemon hard-codes no team, it only
# knows where to look when a pack does have them. A player's team is an `entity_<team type>` info called
# `current_team` (games/css_ze.json), and that team entity carries its colour and - once a pack counts one -
# its score for the round being played.
TEAM_INFO = "current_team"
TEAM_COLOR_INFO = "color"
TEAM_SCORE_INFO = "current_score"
# The other half of a scoreboard row. A score alone is not a performance: 30 kills is a good map with 5 deaths
# and a bad one with 40, and the number the game shows beside the score is the one that says which. Only a
# player has it - a team's scoreboard line in CS:S is its score and nothing else.
PLAYER_DEATHS_INFO = "current_deaths"
# Where a team belongs on a scoreboard: 1 is the first side, 2 the second (CT then T, Humans then Zombies). 0 -
# the default - means "not a side", which is what the spectators and the no-team entity are, and what every team
# of a pack that never sets it is: then nothing is ordered and the pack's own order is used, as it always was.
TEAM_ORDER_INFO = "order"
# Where a player is from, the same convention again: an `entity_country` info on the player (games/css_ze.json)
# naming a country entity, which carries the country's full name under `name`. The daemon fills it in from GeoIP
# on a connect (player/PlayerManager.py), so it is already in memory for everybody online.
COUNTRY_INFO = "country"
COUNTRY_NAME_INFO = "name"
# A player's clan, the same way (#304): an `entity_clan` info on the player naming the clan entity (named by its
# Steam group's SteamID64), which carries the group's `name` and `url`.
CLAN_INFO = "clan"
CLAN_URL_INFO = "url"
CLAN_TAG_INFO = "tag"


def player_team(player: Any) -> dict[str, Any] | None:
    """
    The team a player is on right now, resolved to something a page can draw: its name, its colour, its score.

    None when the pack has no teams, when the info names no entity type, or when the player is simply on no
    team - all three mean the same thing to a reader ("not on a team"), so they are not worth telling apart.

    `color` is whatever the pack wrote, which for a CS:S pack is a MultiColors name ("olive") rather than a hex
    code, because the same info is what the in-game chat messages are coloured with. Translating it is the
    panel's job: the daemon must not invent a palette the game does not use.

    `score` is the team's `current_score` info, so the overview can show it next to the team's name as soon as
    a pack starts counting one, and null until then.

    `order` is the team's `order` info: which side of a scoreboard it is (1, then 2), or 0 for a team that is
    not a side at all. It is what lets the overview draw Humans and Zombies in the same two places on every
    page load instead of in whatever order the pack's entities happen to have been inserted in.
    """
    if player is None:
        return None
    definition = player.type.infos.get(TEAM_INFO)
    if definition is None or definition.value_entity_type is None:
        return None
    target_name = player.get_info_value(TEAM_INFO)
    if not isinstance(target_name, str) or not target_name:
        return None

    entity = definition.value_entity_type.get_entity_by_targetname(target_name)
    payload: dict[str, Any] = {
        "entity_type": definition.value_entity_type.code,
        "entity_id": entity.id if entity is not None else None,
        "target_name": target_name,
        # a team the daemon is not holding in memory is still a team: its own name beats showing nothing
        "display_name": entity.display_name if entity is not None else target_name,
        "color": None,
        "score": None,
        "order": 0,
    }
    if entity is not None:
        color = entity.get_info_value(TEAM_COLOR_INFO)
        if isinstance(color, str) and color.strip():
            payload["color"] = color.strip()
        payload["score"] = entity_score(entity)          # the team's own current_score, like a player's
        order = entity.get_info_value(TEAM_ORDER_INFO)
        if isinstance(order, (int, float)) and not isinstance(order, bool) and order > 0:
            payload["order"] = int(order)
    return payload


def group_link(entity_manager: Any, entity_type: Any) -> tuple[Any, Any] | None:
    """
    (the super type, the info of its members that names the group) when `entity_type` is a grouping sub-type
    (#319, entity/subtype.py) - a country's players and their `country` info, a clan's and their `clan` info, or
    whatever a pack makes one of. None otherwise, and then that type has no members.
    """
    if entity_manager is None or entity_type is None:
        return None
    subtype = entity_type.subtype
    if subtype is None or not subtype.groups:
        return None
    return entity_manager.subtype_link(entity_type)


def group_info(entity_manager: Any, entity_type: Any) -> Any:
    """The info of the members that names the group, of group_link: None for a type that is no group."""
    link = group_link(entity_manager, entity_type)
    return link[1] if link is not None else None


def clan_info(player_type: Any) -> Any:
    """The `clan` info definition of a type of players, when it points at an entity type (#304)."""
    if player_type is None:
        return None
    definition = player_type.infos.get(CLAN_INFO)
    if definition is None or definition.value_entity_type is None:
        return None
    return definition


def player_clan(player: Any) -> dict[str, Any] | None:
    """
    The clan a player wears the tag of, resolved the way `player_country` resolves a country: the clan's
    SteamID64, its name (the id while Steam has not answered), its Steam group link and its picture. None when
    the pack has no clans or the player is in none.
    """
    if player is None:
        return None
    definition = clan_info(player.type)
    if definition is None:
        return None
    target = player.get_info_value(CLAN_INFO)
    if not isinstance(target, str) or not target.strip():
        return None
    target = target.strip()
    clan_type = definition.value_entity_type
    entity = clan_type.get_entity_by_targetname(target)
    name = entity.get_info_value(COUNTRY_NAME_INFO) if entity is not None else None
    url = entity.get_info_value(CLAN_URL_INFO) if entity is not None and CLAN_URL_INFO in clan_type.infos else None
    # the tag its members wear in game (ΣỚĐ |, EOD): what a clan is called in the server, its group name aside
    tag = entity.get_info_value(CLAN_TAG_INFO) if entity is not None and CLAN_TAG_INFO in clan_type.infos else None
    return {
        "entity_type": clan_type.code,
        "entity_id": entity.id if entity is not None else None,
        "target_name": target,
        "name": name.strip() if isinstance(name, str) and name.strip() else target,
        "url": url if isinstance(url, str) and url.startswith("https://") else None,
        "tag": tag.strip() if isinstance(tag, str) and tag.strip() else None,
        "image": entity_image(entity.data if entity is not None else None, clan_type, target),
    }


# ======================================================================================
# What the players of one country did together
# ======================================================================================
# combined_aggregate, combined_inputs and combined_stats live in entity/combined.py (in game reads them too)


def player_country(player: Any) -> dict[str, Any] | None:
    """
    Where a player is from, read exactly as `player_team` reads a team: their `country` info, resolved to the
    country entity it names.

    `code` is the two-letter ISO code the info holds, which is what draws a flag, and `name` is the country's
    full name for everything that has to be read rather than recognised (a tooltip, a screen reader). A country
    the daemon is not holding in memory keeps the code as its name, the way an unheld team keeps its target
    name - a flag with no label beats no flag.

    `image` is the country's picture, resolved like any entity's (entity_image): the country type's default is
    the flags pattern (Constants.COUNTRY_DEFAULT_IMAGE), so it is the flag file for this code. It is there
    because a flag drawn from the code alone is an emoji, and Windows draws a flag emoji as the two letters - so
    on most visitors' screens the scoreboard read "FR" where a flag was meant. Null when nothing gives one.

    None when the pack declares no country info, when nothing points it at a country type, or when GeoIP never
    placed this player - a bot, a LAN address, an installation with no GeoIP database. All of them mean the
    same "we do not know", so they are not worth telling apart.
    """
    if player is None:
        return None
    definition = player.type.infos.get(COUNTRY_INFO)
    if definition is None or definition.value_entity_type is None:
        return None
    code = player.get_info_value(COUNTRY_INFO)
    if not isinstance(code, str) or not code.strip():
        return None

    code = code.strip()
    country_type = definition.value_entity_type
    entity = country_type.get_entity_by_targetname(code)
    name = entity.get_info_value(COUNTRY_NAME_INFO) if entity is not None else None
    return {
        "entity_type": country_type.code,
        "entity_id": entity.id if entity is not None else None,
        "code": code,
        "name": name.strip() if isinstance(name, str) and name.strip() else code,
        # an unheld country still has the type's pattern to draw its flag from
        "image": entity_image(entity.data if entity is not None else None, country_type, code),
        "image_fit": entity_image_fit(country_type),
    }


def entity_score(entity: Any) -> int | float | None:
    """
    An entity's `current_score` info: the score the game's own scoreboard shows for it, right now.

    The same info key on a team and on a player, because it is the same number from the same push (the plugins'
    `team_score` / `player_score`), and null for a pack that counts none.
    """
    if entity is None:
        return None
    value = entity.get_info_value(TEAM_SCORE_INFO)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def entity_deaths(entity: Any) -> int | float | None:
    """
    A player's `current_deaths` info: how many times the game's own scoreboard says they have died, right now.

    Read exactly like `entity_score`, and null the same way for a pack that counts none, because the plugins
    push the two together in one `player_score` event.
    """
    if entity is None:
        return None
    value = entity.get_info_value(PLAYER_DEATHS_INFO)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def player_main_stat(server: Server | None, player: Any) -> dict[str, Any] | None:
    """
    The stat this server ranks players by, with one player's value - `Server.main_stat`, so it is the stat `!top`
    and the player listing already agree on, and a derived one is computed here like everywhere else.
    """
    if server is None or player is None:
        return None
    definition = server.main_stat(player.type)
    if definition is None:
        return None
    return stat_value(player, definition)


def scoreboard_definitions(server: Server | None, player_type: EntityType | None,
                           include_hidden: bool = False) -> list[EntityStatDefinition | EntityInfoDefinition]:
    """
    The columns of the online scoreboard: the player stats and infos whose `value_config.scoreboard` asks for one.

    A number is a place (1 first), `true` is "after the numbered ones", and a tie keeps the pack's own order -
    the stats before the infos, each in the order they were declared - so a pack that writes `true` everywhere
    gets its columns in the order it wrote them.

    **A pack that flags nothing keeps the scoreboard it always had**: the `current_score` and `current_deaths`
    infos when the pack has them, then the stat the server ranks players by (`Server.main_stat`). That is what
    every server showed before a pack could choose, so installing this changes no page until a pack does.
    Hidden definitions are columns only for a viewer allowed to see them, as everywhere else.
    """
    if player_type is None:
        return []

    def visible(definition: Any) -> bool:
        return include_hidden or not definition.is_hidden

    flagged = [definition for definition in [*player_type.stats.values(), *player_type.infos.values()]
               if definition.scoreboard is not None and visible(definition)]
    if any(definition.scoreboard is not None for definition in
           [*player_type.stats.values(), *player_type.infos.values()]):
        # sorted() is stable: equal places keep the declaration order the list above was built in
        return sorted(flagged, key=lambda d: (d.scoreboard is True, 0 if d.scoreboard is True else d.scoreboard))

    columns: list[Any] = []
    for info_key in (TEAM_SCORE_INFO, PLAYER_DEATHS_INFO):
        definition = player_type.infos.get(info_key)
        if definition is not None and visible(definition):
            columns.append(definition)
    ranked = server.main_stat(player_type) if server is not None else None
    if ranked is not None and visible(ranked):
        columns.append(ranked)
    return columns


def scoreboard_column(definition: EntityStatDefinition | EntityInfoDefinition) -> dict[str, Any]:
    """
    One column of the online scoreboard, for the page to label and format it.

    `key` is the value's name in a rule (`stats.kills`, `infos.round_mz`) and what each row's `scoreboard` object
    is keyed by. `type` is the value type, so a duration reads `3h 12m` and a bool can be drawn as a badge
    rather than as the word "true"; an `entity_<type>` info is an `entity` here and its value is the named
    entity's display name.
    """
    if isinstance(definition, EntityStatDefinition):
        return {"key": f"stats.{definition.stat_key}", "source": "stat", "name": definition.stat_key,
                "display_name": definition.display_name, "description": definition.description,
                "type": definition.stat_type.value}
    return {"key": f"infos.{definition.info_key}", "source": "info", "name": definition.info_key,
            "display_name": definition.display_name, "description": definition.description,
            "type": definition.value_type.value}


def scoreboard_values(definitions: Sequence[EntityStatDefinition | EntityInfoDefinition],
                      player: Any) -> dict[str, Any]:
    """
    One online player's values for the scoreboard's columns, keyed like `scoreboard_column`.

    Read from the player in memory, which is a flush newer than the database; a derived stat is computed like
    on a profile. An entity info is resolved to the entity's name, and keeps its target name when the daemon is
    not holding that entity - a name beats a blank.
    """
    values: dict[str, Any] = {}
    if player is None:
        return values
    for definition in definitions:
        if isinstance(definition, EntityStatDefinition):
            values[f"stats.{definition.stat_key}"] = stat_value(player, definition)["value"]
            continue
        value = player.get_info_value(definition.info_key)
        if definition.value_type is ValueType.ENTITY:
            entity = (definition.value_entity_type.get_entity_by_targetname(value)
                      if definition.value_entity_type is not None and isinstance(value, str) and value else None)
            value = entity.display_name if entity is not None else (value or None)
        values[f"infos.{definition.info_key}"] = value
    return values


def online_teams(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """
    The teams the players online are on, one entry each, so a page can draw a list per team.

    Ordered by each team's `order` info first (1 is the first side, 2 the second: Humans then Zombies, CT then
    T), so the two sides of a game are always in the same two places. A team with no order - the spectators, and
    every team of a pack that sets none - follows them in the order the pack declared them (their entity id),
    which is what the whole list used to be sorted by. Empty when nothing online is on a team, and then the page
    shows one plain list.
    """
    teams: dict[str, dict[str, Any]] = {}
    for item in items:
        team = item.get("team")
        if not team:
            continue
        entry = teams.get(team["target_name"])
        if entry is None:
            entry = teams[team["target_name"]] = {**team, "players_online": 0}
        entry["players_online"] += 1
    return sorted(teams.values(), key=lambda team: (not team.get("order"), team.get("order") or 0,
                                                    team["entity_id"] is None, team["entity_id"] or 0,
                                                    team["display_name"]))


def period_kinds(server: Server) -> list[dict[str, Any]]:
    """
    The period kinds of a server, finest first: a map before a round before a day before a week.

    `level` is the nesting the pack gave them, which is what "finest" means - and it is the order anything
    grouped by period kind is read in, because a map is the period a player notices and a week is the one they
    hear about. A round is finer than its map but a part of it (`is_part`, #535), so it follows the map. A kind
    with no level follows the ones that have one.

    Used by the charts (whose default is the finest kind, the one that moves), by the award wall and by a
    player's trophies, so all four agree on what comes first.
    """
    types = list(server.period_manager.types.values())

    def fineness(period_type: PeriodType) -> tuple[Any, ...]:
        whole = max((other.level for other in types if is_part(period_type, [other])), default=None)
        level = period_type.level or 0
        return (period_type.level is None, level if whole is None else whole, whole is not None, level,
                period_type.kind)

    return [
        {"kind": period_type.kind, "display_name": period_type.display_name,
         "level": period_type.level, "is_active": bool(period_type.is_active),
         # what its periods are about, when they are about anything: a `map` role makes every period the map
         # that was played, which is what lets a caller ask for the last period of each one
         "scope_role": period_type.scope_role}
        for period_type in sorted(types, key=fineness)
    ]


def daily_kind(server: Server) -> dict[str, Any] | None:
    """
    The period kind that is one day long, or None when the server has none.

    "A day" is data here, the way a team's colour is: a pack says a period is a day by giving its type
    `interval_days` of 1, not by calling it "day", and a pack that calls its daily window "today" is still
    answering the same question. The narrowest one wins when a pack somehow declares two.
    """
    candidates = [period_type for period_type in server.period_manager.types.values()
                  if period_type.interval_days == 1]
    if not candidates:
        return None
    chosen = min(candidates, key=lambda period_type: (period_type.level is None, period_type.level or 0))
    return {"kind": chosen.kind, "display_name": chosen.display_name,
            "level": chosen.level, "is_active": bool(chosen.is_active)}


def period_day(row: Mapping[str, Any]) -> dict[str, Any]:
    """
    One period as a day of a calendar: its date, and whether it is the one running now.

    The label is the date alone, with no time of day, because that is the whole point of reading a period as a
    day - a fixed window opens at midnight UTC, so the date it opened on IS the day.
    """
    started = row.get("started_at")
    return {
        "period_id": int(row["id"]),
        "day": started.strftime("%Y-%m-%d") if isinstance(started, datetime) else None,
        "started_at": iso(started),
        "ended_at": iso(row.get("ended_at")),
        "is_open": row.get("ended_at") is None,
        "duration_seconds": json_data(row).get("duration_seconds") if row.get("data") is not None else None,
    }


def badges_summary(server: Server) -> dict[str, Any]:
    """
    What the overview's ladders of badges need beyond the badges' own listings: whether the server shows them
    (`ShowBadgesOnOverview`), which ladders there are (`ladders`: the badges, the playtime badges, each its type), and
    the name and type of every player stat a badge is about - a badge's `stat`
    info is a stat key ("playtime"), and the ladder says "10h playtime", not "36000 playtime", to a visitor who
    cannot read the definitions.
    """
    player_type = server.entity_manager.player_entity_type
    stats: dict[str, Any] = {}
    ladders = []
    # every ladder a player climbs (EntityManager.badge_ladders): the badges, the playtime badges - one section each
    for _definition, badge_type in server.entity_manager.badge_ladders():
        ladders.append({"entity_type": badge_type.code, "display_name": badge_type.display_name,
                        "info_key": _definition.info_key})
        if "stat" not in badge_type.infos:
            continue
        for badge in list(badge_type.entities.values()):
            key = badge.get_info_value("stat") or "skill"
            definition = player_type.stats.get(key) if isinstance(key, str) else None
            if definition is not None and not definition.is_hidden:
                stats[key] = {"display_name": definition.display_name, "type": definition.stat_type.value}
    return {"on_overview": bool(server.config.get("ShowBadgesOnOverview", True)), "stats": stats, "ladders": ladders}


def server_detail(server: Server, include_hidden: bool = False, include_restricted: bool | None = None) -> dict[str, Any]:
    payload = server_summary(server)
    payload.update({
        "last_seq": server.last_seq,
        "flushed_seq": server.flushed_seq,
        "buffered_events": len(server.event_buffer),
        "cached_entities": server.entity_manager.cached_entity_count,
        "entity_types": [entity_type_summary(entity_type, server=server)
                         for entity_type in sorted_types(server, include_hidden, include_restricted)],
        "open_periods": [open_period(server, period) for period in server.period_manager.open.values()],
        "period_types": [
            {
                "kind": period_type.kind,
                "display_name": period_type.display_name,
                "open_event": period_type.open_event,
                "close_event": period_type.close_event,
                "scope_role": period_type.scope_role,
                "interval_days": period_type.interval_days,
                "level": period_type.level,
                "is_active": period_type.is_active,
                "is_open": period_type.kind in server.period_manager.open,
            }
            for period_type in server.period_manager.types.values()
        ],
        "event_types": [event_type(event) for event in server.event_manager.events.values()],
    })
    payload["badges"] = badges_summary(server)
    if server.entity is not None:
        payload["entity"] = entity(server.entity, include_hidden=include_hidden)
        payload["entity"]["favourites"] = visible_favourites(server, payload["entity"]["favourites"], include_hidden,
                                                             include_restricted)
    return payload


def type_visible(entity_type: EntityType, include_hidden: bool = False, include_restricted: bool | None = None,
                 entity_manager: Any = None) -> bool:
    """
    Whether a viewer sees an entity type at all: a hidden one needs `hidden.view` (`include_hidden`), a staff-only
    one (`data.restricted`) `entities.view_restricted` (`include_restricted`) - or `hidden.view`, which sees
    everything. `include_restricted` left out is `include_hidden`.

    A filter sub-type (the Nemesis maps, #347) has no entities of its own, it lists its super type's: with
    `entity_manager` it is only seen by whoever sees that type too.
    """
    if include_restricted is None:
        include_restricted = include_hidden
    if entity_type.is_hidden and not include_hidden:
        return False
    if entity_type.is_restricted and not include_restricted and not include_hidden:
        return False
    subtype = entity_type.subtype
    if entity_manager is None or subtype is None or subtype.groups:
        return True
    super_type = entity_manager.get_entity_type_by_code(subtype.of)
    return super_type is None or type_visible(super_type, include_hidden, include_restricted)


def sorted_types(server: Server, include_hidden: bool = False,
                 include_restricted: bool | None = None) -> list[EntityType]:
    """
    The entity types of a server the viewer sees (type_visible): player first, then the server itself, then the
    rest alphabetically.
    """
    types = [entity_type for entity_type in server.entity_manager.entity_types.values()
             if type_visible(entity_type, include_hidden, include_restricted, server.entity_manager)]

    def key(entity_type: EntityType) -> tuple:
        rank = 0 if entity_type.is_player else (1 if entity_type.code == SERVER_ENTITY_TYPE else 2)
        return rank, entity_type.display_name.lower()

    return sorted(types, key=key)


# ======================================================================================
# Entity types and definitions
# ======================================================================================
def entity_type_summary(entity_type: EntityType, entities_count: int | None = None,
                        server: Server | None = None) -> dict[str, Any]:
    """
    One entity type as a listing row.

    `main_stat` is the stat this type is actually ranked by — what its leaderboard opens on. With `server` it is
    resolved the way the daemon resolves it (`Server.main_stat`: the configured choice, then the type's is_main
    stat, then the first rankable one), which is the only answer that cannot disagree with the ranking the page
    then shows. Without a server it falls back to the type's own is_main stat, as it always did.

    `main_stat_choice` is the *configured* key (`data.main_stat`) or null: the difference matters to an editor,
    because "ranked by kills because somebody chose it" and "ranked by kills because it happened to be first"
    are the same word and not the same fact.
    """
    resolved = server.main_stat(entity_type) if server is not None else None
    main = resolved or next((d for d in entity_type.stats.values()
                             if d.is_main and d.is_leaderboard and not d.is_hidden), None)
    by_players = players_ranking_stat(entity_type, server)
    by_info = entity_type.ranked_by_info
    return {
        "id": entity_type.id,
        "code": entity_type.code,
        "display_name": entity_type.display_name,
        "data": entity_type.data,
        "auto_create": entity_type.auto_create,
        "keep_in_memory": entity_type.keep_in_memory,
        "is_player": entity_type.is_player,
        # The server's own type is infrastructure, not a thing a visitor browses: one entity, which is the
        # server whose page they are already on. The panel needs to be able to tell, so it is a flag here
        # rather than a hardcoded "server" string in the browser.
        "is_server": entity_type.code == SERVER_ENTITY_TYPE,
        # A log (chat messages) is browsed as a stream of records, not as a listing of named things: see
        # EntityType.is_log. The panel cannot work it out on its own - it never sees the hidden definitions -
        # and a type wrongly read as a log loses its names, its links and its editing.
        "is_log": entity_type.is_log,
        # the badges of a ladder: the menu has one Badges page for all of them
        "is_badge_ladder": server is not None and any(ladder is entity_type for _info, ladder in
                                                      server.entity_manager.badge_ladders()),
        "hidden": entity_type.is_hidden,
        # staff only: seen with entities.view_restricted (or hidden.view), see type_visible
        "restricted": entity_type.is_restricted,
        # the default image of this type's ENTITIES (an entity's own data.image wins); the panel shows it as a
        # fallback behind each row. A pattern that names the entity (`{target_name}`) is one picture per entity
        # and none for the type, so it is null here; `image_setting` is what is stored, for the type's editor.
        "image": image_for(entity_type.data.get("image")),
        "image_setting": entity_type.data.get("image") or None,
        # The picture of the TYPE ITSELF - the icon beside "Weapons" in the listing and at the top of its page.
        # It is its own setting because the two are not the same picture: a pattern drawing every weapon draws
        # nothing for the type, and an icon for "Weapons" is not a weapon. It falls back to the entities'
        # default when that one IS a single picture, which is what the panel drew before there was a field for
        # it, so a type that set only `image` keeps the icon it had.
        "type_image": image_for(entity_type.data.get("type_image")) or image_for(entity_type.data.get("image")),
        "type_image_setting": entity_type.data.get("type_image") or None,
        # how its entities' pictures sit in the box the panel draws them in: see entity_image_fit (#196)
        "image_fit": entity_type.image_fit,
        "stats_count": len(entity_type.stats),
        "infos_count": len(entity_type.infos),
        "cached_entities": len(entity_type.entities),
        "entities_count": entities_count,
        "main_stat": main.stat_key if main else None,
        "main_stat_display_name": main.display_name if main else None,
        "main_stat_choice": entity_type.data.get("main_stat") or None,
        # A country or a clan has no stat of its own: it is ranked by what its players did together in the stat
        # this server ranks players by (#318) - the default order of its listing. Null for every other type.
        "players_main_stat": by_players.stat_key if by_players else None,
        # ...as their average (the default) or their total (data.group_ranking, #318), and what an admin chose
        "players_ranking_how": players_ranking_how(entity_type, by_players) if by_players else None,
        "group_ranking": entity_type.data.get("group_ranking") or None,
        # ...or neither: a group ranked by how many members it has, or by an info of its own (what a badge needs)
        "ranked_by_players": entity_type.ranked_by_players,
        "ranked_by_info": ({"info_key": by_info.info_key, "display_name": by_info.display_name,
                            "type": by_info.value_type.value} if by_info is not None else None),
        # what this type is a part of (#319): {"of", "rule", "info_key", "value", "groups"}, or null
        "subtype": entity_type.subtype.to_json() if entity_type.subtype is not None else None,
        "players_main_stat_display_name": by_players.display_name if by_players else None,
        # the categories its stats and infos are shown in, in order (entity/sections.py), General among them
        "sections": entity_type.sections,
    }


def players_ranking_stat(entity_type: EntityType, server: Server | None) -> EntityStatDefinition | None:
    """
    The stat of its members a grouping sub-type (a country, a clan: #319) is ranked by when nobody chose one: the
    main stat of the type it is a part of (Server.main_stat - for players, the server's own), added up over its
    members. It follows whatever the pack and the server say, so nothing is set for it by hand. None when the
    type is no group, its rule links nothing, or that stat does not add up (a derived one, a string).
    """
    if server is None:
        return None
    link = group_link(server.entity_manager, entity_type)
    if link is None:
        return None
    if entity_type.ranked_by_players or entity_type.ranked_by_info is not None:
        return None                       # ranked by their number of members, or by a number of their own
    # the admin's choice (data.group_ranking.stat) when it names a stat of the members that adds up, else theirs
    chosen_key, _how = entity_type.group_ranking
    chosen = link[0].stats.get(chosen_key) if chosen_key else None
    if chosen is not None and not chosen.is_hidden and combined_aggregate(chosen) in ("sum", "max"):
        return chosen
    main = server.main_stat(link[0])
    if main is None or combined_aggregate(main) not in ("sum", "max"):
        return None
    return main


def players_ranking_how(entity_type: EntityType, stat: EntityStatDefinition | None) -> str:
    """
    How a group is ranked by `stat` of its members (data.group_ranking.how): "average" - the default, what one of
    them holds on average, so forty newcomers do not out-rank three regulars - or "total", all of it added up.
    A point in time has no average (the average of last-seen dates is nobody's), so it is always "total": its latest.
    """
    _stat, how = entity_type.group_ranking
    if stat is not None and combined_aggregate(stat) != "sum":
        return "total"
    return how


def entity_type_detail(entity_type: EntityType, entities_count: int | None = None,
                       include_hidden: bool = False, server: Server | None = None) -> dict[str, Any]:
    payload = entity_type_summary(entity_type, entities_count, server)
    payload["stats"] = [stat_definition(d) for d in entity_type.stats.values() if include_hidden or not d.is_hidden]
    payload["infos"] = [info_definition(d) for d in entity_type.infos.values() if include_hidden or not d.is_hidden]
    return payload


def stat_definition(definition: EntityStatDefinition) -> dict[str, Any]:
    return {
        "id": definition.id,
        "stat_key": definition.stat_key,
        "display_name": definition.display_name,
        "description": definition.description,
        "type": definition.stat_type.value,
        "initial": definition.initial_value,
        "is_main": definition.is_main,
        "is_leaderboard": definition.is_leaderboard,
        "is_hidden": definition.is_hidden,
        "is_derived": definition.is_derived,
        "formula": definition.formula,
        # what the stat is ABOUT, when the pack said so: {"entity_type": "team", "target_name": "zombies", ...}
        "category": definition.category.to_json() if definition.category is not None else None,
        # value_config.period_tracked: true / false, or null for the default (main and ranked stats are kept)
        "period_tracked": definition.period_tracked,
        # true or a column number when the online scoreboard shows it (value_config.scoreboard), else null
        "scoreboard": definition.scoreboard,
        "value_config": definition.value_config,
        # the category it is shown in (entity/sections.py): its own when its type has it, else General
        "section": section_of(definition),
    }


def section_of(definition: Any) -> str:
    """The section a stat or info is shown in, for a definition that may not be bound to its type yet."""
    entity_type = getattr(definition, "entity_type", None)
    if entity_type is not None:
        return entity_type.section_of(definition)
    return (getattr(definition, "value_config", None) or {}).get("section") or GENERAL


def info_definition(definition: EntityInfoDefinition) -> dict[str, Any]:
    return {
        "id": definition.id,
        "info_key": definition.info_key,
        "display_name": definition.display_name,
        "description": definition.description,
        "type": definition.value_type_str,
        "entity_type_code": definition.value_entity_type_code,
        "default": definition.default_value,
        "is_hidden": definition.is_hidden,
        "scoreboard": definition.scoreboard,
        # true or a column number when the type's listing and leaderboard show it (value_config.ranking), else null
        "ranking": definition.ranking,
        "value_config": definition.value_config,
        "section": section_of(definition),
    }


def event_type(event: Any) -> dict[str, Any]:
    """An Event of event/Event.py (its roles and payload fields are what the panel shows)."""
    return {
        "id": event.id,
        "event_name": event.event_name,
        "display_name": event.event_displayname,
        "description": event.description,
        "is_active": bool(event.is_active),
        "dont_save": bool(event.dont_save),     # #253: processed, never kept in pulsestats_events
        "ignore_min_players": bool(event.ignore_min_players),    # #254: counted however empty the server is
        "builtin": bool(event.builtin),
        "override_name": event.event_override_name,
        "overridden": event.overridden_by is not None,
        "scope_entity_type": event.event_entity_type.code if event.event_entity_type else None,
        "roles": {key: role.entity_type.code for key, role in event.roles.items() if role.entity_type is not None},
        "fields": event.event_data,
        # exactly what a PUT of this event takes back: the panel's JSON view shows it, developers read it to learn
        # the shape, and "edit as JSON" round-trips it without the panel having to rebuild it
        "definition": {"event_name": event.event_name, **event.persisted_fields()},
    }


# ======================================================================================
# Entities
# ======================================================================================
# `{target_name}` in a stored image, and its two cased forms: see image_for().
_IMAGE_PLACEHOLDER = re.compile(r"\{target_name(_lower|_upper)?\}")


def image_for(pattern: Any, target_name: Any = None) -> str | None:
    """
    A stored image as the one picture of one entity: `{target_name}` (or `{target_name_lower}`,
    `{target_name_upper}`) replaced by the entity's own name.

    A type's default image used to be one picture for all of its entities, which is right for a weapon
    silhouette and useless for a country: two hundred flags are two hundred files, and the name that picks one
    is already the entity's target name (`FR`, from GeoIP). `/api/images/flags/h32/{target_name_lower}.png` on
    the country type draws every flag without anybody setting one by hand, and a URL works the same way
    (`https://flagcdn.com/h40/{target_name_lower}.png`). The cased forms are there because GeoIP says `FR` and
    the files are called `fr.png`.

    The name is URL-encoded, so a target name with a `/` or a `?` in it (they are free text a plugin pushes)
    stays one path segment instead of walking somewhere else. A pattern with nothing to fill it - no entity
    named - is no picture rather than a link to `.../{target_name}.png`.
    """
    if not isinstance(pattern, str) or not pattern:
        return None
    if _IMAGE_PLACEHOLDER.search(pattern) is None:
        return pattern
    if target_name is None or str(target_name) == "":
        return None
    name = str(target_name)
    forms = {None: name, "_lower": name.lower(), "_upper": name.upper()}
    return _IMAGE_PLACEHOLDER.sub(lambda match: quote(forms[match.group(1)], safe=""), pattern)


def entity_image(data: Mapping[str, Any] | None, entity_type: EntityType, target_name: Any = None) -> str | None:
    """
    The picture the website shows for an entity: its own `data.image` (a weapon icon, a map screenshot), or the
    one its type sets for all of them. Only ever a path or URL the panel was given - the daemon stores no files.

    Either may name the entity (`{target_name}`, see image_for()), which is how one default on a type gives
    every entity its own picture. `target_name` is the entity's; without it such a pattern draws nothing.
    """
    own = image_for((data or {}).get("image"), target_name)
    if own:
        return own
    return image_for(entity_type.data.get("image"), target_name)


def entity_image_fit(entity_type: EntityType | None) -> str:
    """
    How the panel should fit an entity's picture into the box it draws it in: the type's `data.image_fit`.

    It travels beside `image` on every payload that carries one, because the panel cannot work it out: a map's
    16:9 screenshot and a weapon's 2.67:1 silhouette are the same shape and want opposite treatment - crop the
    first to the middle, letterbox the second or it stops being a recognisable silhouette (#196).
    """
    return entity_type.image_fit if entity_type is not None else IMAGE_FIT_DEFAULT


def entity(entity_object: Entity, include_hidden: bool = False, stat_rows: Mapping[int, Any] | None = None,
           info_rows: Mapping[int, Any] | None = None, entity_manager: Any = None) -> dict[str, Any]:
    """
    One entity with every stat and info of its type. Values come from the object when it is cached; `stat_rows` /
    `info_rows` (from the database, keyed by definition id) fill in for an entity that is not in memory.

    Derived stats (`formula`) are computed here, the same way a `get` request computes them, so the website shows
    the same number as the game server.

    `favourites` is what its categorised stats add up to (entity_favourites); `entity_manager` is only needed to
    name and picture the favourite, so a caller without one still gets the target names.
    """
    context = entity_object.to_context()
    stats = []
    # every stat, hidden ones included: a favourite is the sum of a group and leaving one out would change it
    all_values: dict[str, Any] = {}
    for definition in entity_object.type.stats.values():
        payload_stat = stat_value(entity_object, definition, context, stat_rows)
        all_values[definition.stat_key] = payload_stat["value"]
        if definition.is_hidden and not include_hidden:
            continue
        stats.append(payload_stat)
    infos = []
    for definition in entity_object.type.infos.values():
        if definition.is_hidden and not include_hidden:
            continue
        value = entity_object.get_info_value(definition.info_key)
        if info_rows is not None and definition.id in info_rows:
            value = info_rows[definition.id]
        infos.append({
            "info_key": definition.info_key,
            "display_name": definition.display_name,
            "type": definition.value_type_str,
            "value": value,
            "section": section_of(definition),
        })
    payload: dict[str, Any] = {
        "id": entity_object.id,
        "type": entity_object.type.code,
        "type_display_name": entity_object.type.display_name,
        "target_name": entity_object.target_name,
        "name": entity_object.display_name,
        "data": entity_object.data,
        "image": entity_image(entity_object.data, entity_object.type, entity_object.target_name),
        "image_fit": entity_image_fit(entity_object.type),
        "cached": True,
        "stats": stats,
        "infos": infos,
        # the categories the page shows them in, in order: a tab each (entity/sections.py)
        "sections": entity_object.type.sections,
        # the stat its type is ranked by (a player's skill): in no section, shown above them
        "main_stat": _main_stat_key(entity_manager, entity_object.type),
        "favourites": entity_favourites(entity_object, all_values, entity_manager),
    }
    return payload


def _main_stat_key(entity_manager: Any, entity_type: EntityType) -> str | None:
    server = getattr(entity_manager, "server", None)
    main = server.main_stat(entity_type) if server is not None and hasattr(server, "main_stat") else None
    return main.stat_key if main is not None else None


def entity_favourites(entity_object: Entity, values: Mapping[str, Any],
                      entity_manager: Any = None) -> list[dict[str, Any]]:
    """
    What this entity's categorised stats say it prefers: its favourite team, its favourite weapon, its
    favourite map (see entity/stat/stat.py StatCategory and EntityType.favourites).

    One row per category group, each naming the category entity whose stats in that group add up highest.
    `target_name` is null when every total is zero - a player who has never played has no favourite anything,
    and the alphabetically first team would be a made-up answer.

    `entity_manager` is what turns a target name into something a page can show (the team's display name, the
    weapon's icon). Without it the rows still name the entity, which is all a game server needs.
    """
    return describe_favourites(entity_object.type.favourites(lambda definition: values.get(definition.stat_key)),
                               entity_manager)


def describe_favourites(rows: list[dict[str, Any]], entity_manager: Any = None, with_stats: bool = False,
                        hidden: Collection[str] = ()) -> list[dict[str, Any]]:
    """
    Favourite rows (EntityType.favourites, entity/breakdown.py favourite) as a page shows them: each winner and
    each ranked entity with its display name and picture, and the type's own label.

    `with_stats` keeps, on every ranked entity, the stats its total was made of - the favourite's own page
    shows them; a profile's row of tiles does not, and a player with three hundred maps would carry them all.
    `hidden` are stat keys the viewer may not see: their values are left out of those stats (the totals keep
    them, as a favourite is the sum of its group whoever looks).
    """
    def described(category_type: Any, target_name: Any) -> dict[str, Any]:
        """A target name as a page shows it: the entity's own name and picture when its type is at hand."""
        if not isinstance(target_name, str) or category_type is None:
            return {"name": target_name, "image": None}
        cached = category_type.get_entity_by_targetname(target_name)
        return {
            "name": cached.display_name if cached is not None else target_name,
            "image": entity_image(cached.data if cached is not None else None, category_type, target_name),
            "image_fit": entity_image_fit(category_type),
        }

    for row in rows:
        category_type = (entity_manager.get_entity_type_by_code(row["entity_type"])
                         if entity_manager is not None else None)
        row["entity_type_display_name"] = category_type.display_name if category_type is not None else None
        row.update(described(category_type, row["target_name"]))
        for ranked in row["ranking"]:
            ranked.update(described(category_type, ranked["target_name"]))
            # the unit of a score that is one stat counted once ("2h 05m"), whatever multiplies it; any other is a number
            made_of = [stat for stat in ranked.get("stats") or [] if "factor" not in stat]
            ranked["type"] = made_of[0]["type"] if len(made_of) == 1 and made_of[0]["weight"] == 1 else None
            if not with_stats:
                ranked.pop("stats", None)
            elif hidden:
                ranked["stats"] = [stat for stat in ranked.get("stats", []) if stat["stat_key"] not in hidden]
    return rows


def visible_favourites(server: Server, rows: list[dict[str, Any]], include_hidden: bool = False,
                       include_restricted: bool | None = None) -> list[dict[str, Any]]:
    """The favourite rows whose entity type the viewer sees (type_visible): a favourite names one of its entities."""
    def visible(code: str) -> bool:
        entity_type = server.entity_manager.get_entity_type_by_code(code)
        return entity_type is None or type_visible(entity_type, include_hidden, include_restricted,
                                                   server.entity_manager)

    return [row for row in rows if visible(row["entity_type"])]


def stat_value(entity_object: Entity, definition: EntityStatDefinition, context: Mapping[str, Any] | None = None,
               stat_rows: Mapping[int, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "stat_key": definition.stat_key,
        "display_name": definition.display_name,
        "type": definition.stat_type.value,
        "is_leaderboard": definition.is_leaderboard,
        "is_main": definition.is_main,
        "is_derived": definition.is_derived,
        # what the stat is ABOUT, when the pack said so: a page groups its stats by `category.group` instead of
        # listing fifty of them in one table (#166)
        "category": definition.category.to_json() if definition.category is not None else None,
        # the category (section) it is shown in on the page: a tab each (entity/sections.py)
        "section": section_of(definition),
        "updated_at": None,
    }
    if definition.is_derived:
        # a formula that cannot be computed is the stat's `initial`, not a hole in the page (formula_value())
        payload["value"] = definition.formula_value(context or entity_object.to_context())
        return payload

    if stat_rows is not None and definition.id in stat_rows:
        row = stat_rows[definition.id]
        payload["value"] = value_from_row(definition.stat_type, row)
        payload["updated_at"] = iso(row.get("updated_at")) if isinstance(row, Mapping) else None
        return payload

    stat = entity_object.stats.get(definition.stat_key)
    payload["value"] = stat.value if stat is not None else definition.initial_value
    payload["updated_at"] = iso(stat.modified_at) if stat is not None else None
    return payload


def value_from_row(value_type: ValueType, row: Any) -> Any:
    """A pulsestats_stat_values row -> the python value of that type (bools are stored as 0/1)."""
    if not isinstance(row, Mapping):
        return row
    raw = row.get(value_type.column)
    if raw is None:
        return None
    if value_type is ValueType.BOOL:
        return bool(raw)
    # a duration is seconds and a point in time is a unix timestamp: both are ints on the wire, and the panel
    # formats them from the definition's `type` (web/src/components/ui.tsx formatTypedValue)
    if value_type in (ValueType.INT, ValueType.DURATION, ValueType.TIME):
        return int(raw)
    if value_type is ValueType.FLOAT:
        return float(raw)
    return raw


def json_data(row: Mapping[str, Any], column: str = "data") -> dict[str, Any]:
    """
    A row's `data` column as a dict, whether the driver handed it back parsed or as text. `column` names it for
    a query that carries somebody else's data too (a period's scope entity: `scope_data`).
    """
    data = json_loads_maybe(row.get(column), {})
    return dict(data) if isinstance(data, Mapping) else {}


def entity_row(row: Mapping[str, Any], entity_type: EntityType) -> dict[str, Any]:
    """A database row of an entity that is not in memory (the listings use it)."""
    return {
        "id": int(row["id"]),
        "type": entity_type.code,
        "target_name": row["target_name"],
        "name": row.get("current_name") or (row.get("data") or {}).get("display_name") or row["target_name"],
        "data": row.get("data") or {},
        "image": entity_image(row.get("data"), entity_type, row["target_name"]),
        "image_fit": entity_image_fit(entity_type),
        "created_at": iso(row.get("created_at")),
        "updated_at": iso(row.get("updated_at")),
        "last_seen": iso(row.get("last_seen")),
        "cached": entity_type.get_entity_by_targetname(str(row["target_name"])) is not None,
    }


def listed_infos(definitions: Sequence[EntityInfoDefinition], entity_id: int,
                 info_rows: Mapping[int, Mapping[int, Any]],
                 entity: Entity | None = None,
                 names: Mapping[str, Mapping[str, str]] | None = None,
                 images: Mapping[str, Mapping[str, str | None]] | None = None) -> list[dict[str, Any]]:
    """
    One listing row's info values, the way `listed_stats` does its stats.

    A cached entity answers from memory, because that is the value the game server is working with right now;
    everything else comes from the page's single `info_values_for` query.

    An `entity_<code>` info stores another entity's **target name**, which for a player is their SteamID - and
    a SteamID is not what a reader of a chat log wants to see in the "Sent by" column. `names` is the resolved
    display name per target name (one query for the whole page, `entity_names_for`), so each value carries both:
    `value` stays the target name, because that is the identity and what a link needs, and `display` is the name
    to actually print. `entity_type` says whose page to link to.
    """
    values = []
    for definition in definitions:
        if entity is not None:
            value = entity.get_info_value(definition.info_key)
        else:
            stored = (info_rows.get(entity_id) or {})
            value = stored.get(definition.id, definition.default_value)
        entry = {
            "info_key": definition.info_key,
            "display_name": definition.display_name,
            "type": definition.value_type_str,
            "entity_type": definition.value_entity_type_code,
            "value": value,
            "display": None,
            "section": section_of(definition),
        }
        if definition.value_entity_type_code and isinstance(value, str) and value:
            resolved = (names or {}).get(definition.value_entity_type_code, {}).get(value)
            # the target name itself is the last resort, not the first: an entity the page could not resolve
            # (deleted since, or never created) is better shown as its raw name than as nothing
            entry["display"] = resolved or value
            # ...and its picture, drawn beside the name: a player's badge, a country's flag
            entry["image"] = (images or {}).get(definition.value_entity_type_code, {}).get(value)
        values.append(entry)
    return values


def log_types_about(server: Server, entity_type: EntityType, include_hidden: bool = False,
                    include_restricted: bool | None = None) -> list[dict[str, Any]]:
    """
    The log types whose rows are ABOUT entities of this type: a profile's chat history (#202).

    A chat message is already an entity of a log type (`data.is_log`) with an info pointing at the player who
    sent it, which is how the type's own listing can be narrowed to one player
    (`?info=player&info_value=<steamid>`). Nothing said so on the profile, so the messages a player sent were
    only reachable by going to the Chat type and filtering it by hand.

    Derived from the schema rather than from a list of codes: any pack that logs something per player - a chat
    line, a command, a report - gets the section without the daemon or the panel knowing what it is. Each entry
    names the type, the info that points here, and what to label the section with.
    """
    found = []
    for candidate in server.entity_manager.entity_types.values():
        if not candidate.is_log or candidate is entity_type:
            continue
        if not type_visible(candidate, include_hidden, include_restricted, server.entity_manager):
            continue
        info = next((definition for definition in candidate.infos.values()
                     if definition.value_entity_type_code == entity_type.code
                     and (include_hidden or not definition.is_hidden)), None)
        if info is None:
            continue
        found.append({"entity_type": candidate.code, "display_name": candidate.display_name,
                      "info_key": info.info_key,
                      "image": image_for(candidate.data.get("type_image")) or image_for(candidate.data.get("image"))})
    return found


def listed_info_definitions(entity_type: EntityType, include_hidden: bool = False,
                            limit: int = 6) -> list[EntityInfoDefinition]:
    """
    The infos a listing of this type shows as its own columns, in the order the pack defined them.

    Capped, because a column per info of a type that has twenty is a table nobody can read. Six is enough for
    the case this exists for - a type whose content *is* its infos, like a chat message (who said it, what they
    said) - without turning a weapon listing into a spreadsheet.

    **Who comes before what.** An `entity_<code>` info names the subject of the row, so those lead and the rest
    follow in pack order: a chat log reads "Alice / hello everyone", never "hello everyone / Alice". The pack's
    own order is kept inside each group, so nothing else is reshuffled.
    """
    shown = [definition for definition in entity_type.infos.values()
             if include_hidden or not definition.is_hidden]
    shown.sort(key=lambda definition: 0 if definition.value_entity_type_code else 1)
    return shown[:limit]


def ranking_info_definitions(entity_type: EntityType, include_hidden: bool = False) -> list[EntityInfoDefinition]:
    """
    The infos a pack put in this type's ranking with `value_config.ranking` (#274): a map's `level` beside its
    rounds played, on the leaderboard and on the listing alike.

    Numbered ones first, at their place, then the `true` ones; a tie keeps the pack's order. Hidden ones only for
    a viewer allowed to see them. Empty when nothing is flagged.
    """
    flagged = [definition for definition in entity_type.infos.values()
               if definition.ranking is not None and (include_hidden or not definition.is_hidden)]
    return sorted(flagged, key=lambda d: (d.ranking is True, 0 if d.ranking is True else d.ranking))


def shown_info_definitions(entity_type: EntityType, include_hidden: bool = False) -> list[EntityInfoDefinition]:
    """
    The info columns of a listing: exactly the flagged ones once any info of the type has `value_config.ranking`
    (#274), and otherwise the first ones of listed_info_definitions, which is what every listing showed before a
    pack could choose. A flag that only a hidden info carries still counts as a choice: the public sees no info
    column rather than a different set than the pack picked.
    """
    if any(definition.ranking is not None for definition in entity_type.infos.values()):
        return ranking_info_definitions(entity_type, include_hidden)
    repeated = _REPEATED_INFOS.get(entity_type.code, frozenset())
    return [definition for definition in listed_info_definitions(entity_type, include_hidden, limit=6 + len(repeated))
            if definition.info_key not in repeated][:6]


# What the daemon writes into a built-in group's own name (#352): a clan's Steam group name is its name, and its
# link is on its page - as listing columns they only repeated the row. A pack that flags them still gets them.
_REPEATED_INFOS: dict[str, frozenset[str]] = {
    "clan": frozenset({"name", "url"}),
    "country": frozenset({"name"}),
}


def info_columns(definitions: Sequence[EntityInfoDefinition]) -> list[dict[str, Any]]:
    """What the listing's `infos` columns are, so a page can render a header without guessing."""
    return [{"info_key": definition.info_key, "display_name": definition.display_name,
             "type": definition.value_type_str, "entity_type": definition.value_entity_type_code}
            for definition in definitions]


# ======================================================================================
# The columns of a ranking table
# ======================================================================================
# The row's own columns each table can show (EntityType.RANKING_BUILTINS); a choice keeps the ones its table has.
TABLE_BUILTINS = {
    "players": ("rank", "image", "name", "target_name", "created", "last_seen", "playtime", "active_playtime",
                "activity", "sessions", "ip"),
    # "players": a group's head count (a country, a clan), the column its members' stats come after
    "entities": ("image", "name", "target_name", "created", "updated", "last_seen", "players"),
    "leaderboard": ("rank", "image", "name", "target_name", "created", "updated", "last_seen"),
}
_IDENTITY = ("image", "name", "target_name")


def listing_columns(entity_type: EntityType, server: Server | None = None, include_hidden: bool = False,
                    leaderboard: bool = False, table: str | None = None, extra: Iterable[tuple[str, str]] = (),
                    ) -> tuple[list[EntityStatDefinition], list[EntityInfoDefinition], list[dict[str, Any]]]:
    """
    (stats, infos, columns) of a type's ranking table: `table` is "players" (the players page), "entities" (a
    type's listing) or "leaderboard" (its Ranking tab; `leaderboard` says the same).

    `data.ranking_columns` is the admin's choice (EntityType.ranking_columns): exactly those, in that order -
    stats (derived ones too), infos and the row's own columns (its picture, name, target name, rank, dates, and the
    players page's playtime / activity / sessions / IP), each table keeping the ones it has. A choice that names
    none of the picture, the name or the target name (one saved before those could be chosen) gets the table's
    default ones in front, so a row always says what it is. Without a choice, the defaults every table had.

    `extra` are the columns the reader asked for on top (?columns=), after the others: the same (kind, key) as a choice.

    `columns` is the order, [{"kind": "stat" | "info" | "builtin", "key"}], for the page to lay the row out by; a
    stat or an info that is gone, or hidden from this viewer, is left out of it.
    """
    table = table or ("leaderboard" if leaderboard else "players" if entity_type.is_player else "entities")
    allowed = TABLE_BUILTINS[table]
    player = entity_type.is_player

    def builtin(*keys: str) -> list[dict[str, Any]]:
        return [{"kind": "builtin", "key": key} for key in keys if key in allowed]

    # the target name (an entity's id: a weapon's "ak47", a clan's SteamID64) is not shown by default: the name
    # says what the row is; an admin who wants it picks the column
    identity = builtin("rank", "image", "name") if table != "entities" else builtin("image", "name")
    # A group (a country, a clan) counts nothing of its own: its listing's columns are its head count and what
    # its members did, all of them together ("member:<their stat>"), chosen like any other column.
    link = group_link(server.entity_manager, entity_type) if server is not None and table == "entities" else None

    def member(key: str, average: bool = False) -> bool:
        definition = link[0].stats.get(key) if link is not None else None
        if definition is None or (definition.is_hidden and not include_hidden):
            return False
        how = combined_aggregate(definition)
        # an average is only one of a stat that adds up: a point in time or a formula has none
        return how == "sum" if average else how is not None

    def add(kind: str, key: str) -> None:
        """One chosen column, unless it is gone, hidden from this viewer, not this table's or there already."""
        if {"kind": kind, "key": key} in columns:
            return
        if kind == "stat":
            stat = entity_type.stats.get(key)
            if stat is None or (stat.is_hidden and not include_hidden):
                return
            stats.append(stat)
        elif kind == "info":
            info = entity_type.infos.get(key)
            if info is None or (info.is_hidden and not include_hidden):
                return
            infos.append(info)
        elif kind in ("member", "member_avg"):
            if not member(key, kind == "member_avg"):
                return
        elif key not in allowed or (key == "players" and link is None):
            return
        columns.append({"kind": kind, "key": key})

    chosen = entity_type.ranking_columns
    if chosen is None:
        stats = main_stat_definitions(entity_type, server, include_hidden)
        # a player's infos are their profile (team, score, country...), never ranking columns of their own: only
        # the ones a pack flagged with `ranking` (#274) - what the players page always showed, which is none
        infos = (ranking_info_definitions(entity_type, include_hidden) if table == "leaderboard" or player
                 else shown_info_definitions(entity_type, include_hidden))
        stat_refs = [{"kind": "stat", "key": definition.stat_key} for definition in stats]
        info_refs = [{"kind": "info", "key": definition.info_key} for definition in infos]
        if table == "players":
            # active playtime by default: the time spent playing ranks who is active, not who sits in spec
            # sessions and the IP are there to be chosen (Columns), not shown to everybody by default
            columns = [*identity, *stat_refs[:1], *builtin("active_playtime", "activity"), *stat_refs[1:], *info_refs,
                       *builtin("last_seen")]
        elif table == "leaderboard":
            columns = [*identity, *stat_refs, *info_refs, *builtin("last_seen")]
        else:
            # a group's members' main stats, as the players page leads with them, after its head count: each one per
            # member when the type ranks its groups by their average (the default), else all of them added up
            averaged = players_ranking_how(entity_type, None) == "average"
            members = [] if link is None else [
                {"kind": "member_avg" if averaged and member(definition.stat_key, True) else "member",
                 "key": definition.stat_key}
                for definition in listing_columns(link[0], server, include_hidden)[0] if member(definition.stat_key)]
            group = [*builtin("players"), *members] if link is not None else []
            columns = [*identity, *stat_refs, *info_refs, *group, *builtin("created", "updated")]
        stats, infos = list(stats), list(infos)
        for kind, key in extra:
            add(kind, key)
        return stats, infos, columns
    stats, infos, columns = [], [], []
    for kind, key in chosen:
        add(kind, key)
    if not any(column["kind"] == "builtin" and column["key"] in _IDENTITY for column in columns):
        # a choice made before the row's own columns could be chosen: the ones the table always had stay, the
        # picture and the name in front, and what used to close the row after it
        chosen_builtins = {column["key"] for column in columns if column["kind"] == "builtin"}
        tail = {"players": (), "entities": ("created", "updated"), "leaderboard": ("last_seen",)}
        front = [column for column in identity if column["key"] not in chosen_builtins]
        back = [column for column in builtin(*tail[table]) if column["key"] not in chosen_builtins]
        columns = [*front, *columns, *back]
    for kind, key in extra:
        add(kind, key)
    return stats, infos, columns


# ======================================================================================
# The tiles at the top of one entity's page (#545)
# ======================================================================================
# The page's own tiles each page can show (EntityType.OVERVIEW_BUILTINS); a choice keeps the ones its page has.
OVERVIEW_BUILTINS_OF = {
    "player": ("rank", "playtime", "active_playtime", "activity", "last_seen", "created", "awards"),
    "entity": ("rank",),
    "group": ("players", "playtime"),
}


def overview_tiles(entity_type: EntityType, page: str, include_hidden: bool = False,
                   members_type: EntityType | None = None, members_main: Sequence[str] = ()) -> list[dict[str, Any]]:
    """
    The tiles of one entity's page, in their order: [{"kind": "stat" | "info" | "builtin", "key"}]. `page` is
    "player" (a profile), "entity" (a map, a weapon) or "group" (a country, a clan).

    `data.overview_tiles` is the admin's choice, else the pack's order (EntityType.overview_tiles): exactly those,
    leaving out a stat or an info that is gone or hidden from this viewer, and a tile its page does not have. Without
    one, the defaults: an entity's rank then its first main or ranked stats; a profile's first main or ranked stats,
    playtime, active playtime, activity and last seen.

    A group counts nothing of its own, so its stats are its members' (`members_type`), added up: one that does not
    add up (a text, a yes/no) is no tile. Its defaults are its members' main stats, `members_main`.
    """
    allowed = OVERVIEW_BUILTINS_OF[page]
    if members_type is not None and not members_type.is_player:
        allowed = tuple(key for key in allowed if key != "playtime")
    stats_type = members_type or entity_type
    stats = {definition.stat_key for definition in stats_type.stats.values()
             if (include_hidden or not definition.is_hidden)
             and (members_type is None or combined_aggregate(definition) is not None)}

    chosen = entity_type.overview_tiles
    if chosen is None:
        if page == "group":
            chosen = [("builtin", "players"), ("builtin", "playtime"), *(("stat", key) for key in members_main)] \
                if stats else []
        else:
            main = [definition.stat_key for definition in stats_type.stats.values()
                    if definition.stat_key in stats and (definition.is_main or definition.is_leaderboard)]
            # the main one first (a player's skill), wherever the pack declares it: five others are not in its way
            main.sort(key=lambda key: not stats_type.stats[key].is_main)
            chosen = [("stat", key) for key in main[:5]]
            if page == "entity":
                # where it stands comes first: "#3 by kills" is what a map's or a weapon's page is read for
                chosen.insert(0, ("builtin", "rank"))
            if page == "player":
                chosen += [("builtin", "playtime"), ("builtin", "active_playtime"), ("builtin", "activity"),
                           ("builtin", "last_seen")]
    infos = {definition.info_key for definition in entity_type.infos.values()
             if include_hidden or not definition.is_hidden}
    shown = {"stat": stats, "info": infos, "builtin": allowed}
    return [{"kind": kind, "key": key} for kind, key in chosen if key in shown[kind]]


def overview_chart_definitions(entity_type: EntityType, stats_type: EntityType, server: Server,
                               include_hidden: bool = False) -> list[EntityStatDefinition]:
    """
    The stats an entity's page charts under its tiles: the ones chosen as tiles (#545) that the periods count, or
    the main ones when nobody chose - or chose only what has no history (infos, computed stats, untracked ones).
    `stats_type` is the type they are stats of: a group's members', its own otherwise.
    """
    chosen = [stats_type.stats.get(key) for kind, key in entity_type.overview_tiles or [] if kind == "stat"]
    charted = [definition for definition in chosen
               if definition is not None and (include_hidden or not definition.is_hidden)
               and definition.can_be_ranked and not definition.is_derived and server.period_manager.tracks(definition)]
    return charted or main_stat_definitions(stats_type, server, include_hidden)


# ======================================================================================
# The stats a listing shows
# ======================================================================================
def main_stat_definitions(entity_type: EntityType, server: Server | None = None,
                          include_hidden: bool = False, limit: int = 4) -> list[EntityStatDefinition]:
    """
    The stats a listing of this type shows as its own columns.

    The ranked stat comes first - the one the daemon itself ranks by (`Server.main_stat`: a player's skill), so a
    listing of players leads with their skill - then the type's other `is_main` stats, then its remaining
    leaderboard stats, until `limit`. Derived stats are included: a listing computes them like any other read.
    A listing with no main stat at all falls back to nothing, and the page shows only its columns.
    """
    visible = [definition for definition in entity_type.stats.values()
               if include_hidden or not definition.is_hidden]
    ranked = server.main_stat(entity_type) if server is not None else None
    ordered: list[EntityStatDefinition] = [ranked] if ranked is not None and ranked in visible else []
    for group in (lambda d: d.is_main, lambda d: d.is_leaderboard):
        for definition in visible:
            if definition not in ordered and group(definition):
                ordered.append(definition)
    return ordered[:limit]


def listed_stats(definitions: Sequence[EntityStatDefinition], entity_id: int,
                 stat_rows: Mapping[int, Mapping[int, Any]],
                 trends: Mapping[int, Mapping[int, float]] | None = None,
                 entity: Entity | None = None) -> list[dict[str, Any]]:
    """
    One listing row's values for `definitions`: the value, and which way it has been going.

    The value comes from `entity` when there is one - the cached object the game server is working with right
    now, which can be a flush newer than the database, or a detached one filled with the stored values - and
    from the page's single stat-values query otherwise. Derived stats are computed the same way a profile
    computes them, so a listing and a profile never disagree.

    `trend` is the stat's movement over the window the route asked `stat_trends` for: positive is up, negative
    is down, and `None` means no period recorded a change, which the panel shows as no arrow rather than as a
    zero. A derived stat has no trend of its own: nothing increments it.
    """
    context = entity.to_context() if entity is not None else None
    values = []
    for definition in definitions:
        trend = None
        if definition.is_derived:
            # as on a profile: the stat's `initial` when the formula cannot be computed (formula_value())
            value = definition.formula_value(context) if context is not None else None
        elif entity is not None:
            value = entity.get_stat_value(definition.stat_key)
            trend = (trends or {}).get(entity_id, {}).get(definition.id)
        else:
            row = (stat_rows.get(entity_id) or {}).get(definition.id)
            value = value_from_row(definition.stat_type, row) if row is not None else definition.initial_value
            trend = (trends or {}).get(entity_id, {}).get(definition.id)
        values.append({
            "stat_key": definition.stat_key,
            "display_name": definition.display_name,
            "type": definition.stat_type.value,
            "value": value,
            "is_main": definition.is_main,
            "is_leaderboard": definition.is_leaderboard,
            "is_derived": definition.is_derived,
            "trend": trend,
        })
    return values


def detached_entity(entity_type: EntityType, entity_id: int, target_name: str, data: Any,
                    stat_rows: Mapping[int, Any], stat_keys: Collection[str] | None = None) -> Entity:
    """
    A throw-away entity of a type, filled with the stored values of one row: the shape a listing needs when the
    daemon has nothing cached for it, and the only way a derived stat can be computed for an offline player.
    With `stat_keys`, only those stats are filled (the ones a formula reads, for to_context(stat_keys)).
    """
    # the `data` column as a query hands it over: JSON text from mysql.connector, a dict from anywhere else
    parsed = json_loads_maybe(data, {})
    detached = entity_type.entity_class(id=int(entity_id), type=entity_type, target_name=str(target_name),
                                        data=parsed if isinstance(parsed, dict) else {})
    definitions = entity_type.stats.values() if stat_keys is None else \
        [entity_type.stats[key] for key in stat_keys if key in entity_type.stats]
    for definition in definitions:
        if definition.is_derived:
            continue
        stored = stat_rows.get(definition.id)
        if stored is not None:
            detached.set_stat_value(definition.stat_key, value_from_row(definition.stat_type, stored),
                                    mark_dirty=False)
    return detached


# ======================================================================================
# Players
# ======================================================================================
def online_player(session: Any, include_sensitive: bool = False, server: Server | None = None,
                  scoreboard: Sequence[EntityStatDefinition | EntityInfoDefinition] = ()) -> dict[str, Any]:
    """
    A PlayerSession of player/PlayerManager.py: who is on the server right now, straight from memory. `connected_at`
    is a monotonic clock, so the browser gets the seconds of the session instead of a wall-clock time.

    With `server` the row also carries the two numbers a scoreboard is read for:

    * `main_stat` - the stat this server ranks players by, with this player's live value. A list of names is a
      list of names; "who is online" is really "who is online and how good are they", and the value in memory is
      a flush newer than anything a query would answer with.
    * `score` and `deaths` - their `current_score` and `current_deaths` infos, the two numbers the game's own
      scoreboard shows for them (the plugin pushes both with each team's score). Null until a pack counts them.

    `country` is where they are from - the code that draws a flag and the country's full name - which the
    daemon looked up from their address when they connected. Null for anybody it could not place.

    `scoreboard` is their value for each of the scoreboard's columns (`scoreboard_definitions`), keyed by the
    column's `key`: the generic form of `main_stat`, `score` and `deaths`, which stay for older pages.

    A player who hides their rank or their profile is on the list for everybody - they are on the server - but
    without `include_sensitive` nothing is said about them: `hidden` is true, and every stat and info (the ranked
    stat, the score, the country, the clan) is empty. One who hides their profile has no id either: it opens nothing.
    """
    now = time.monotonic()
    payload: dict[str, Any] = {
        "target_name": session.unique_id,
        "name": session.player.display_name if session.player is not None else session.name,
        "userid": session.userid,
        "state": session.state,
        # alive in the round right now (#181): the same flag a rule reads as `player.is_alive`
        "is_alive": bool(session.is_alive),
        "seconds": session.totals(now),
        "is_bot": bool(session.is_bot),
        "entity_id": session.player.id if session.player is not None else None,
        # their picture, which with a Steam Web API key is their own Steam avatar: the online list is part of
        # the website too, and a row of initials next to a row of faces looks like a bug
        "image": (entity_image(session.player.data, session.player.type, session.player.target_name)
                  if session.player is not None else None),
        "team": player_team(session.player),
        "country": player_country(session.player),
        "clan": player_clan(session.player),
        "main_stat": player_main_stat(server, session.player),
        "score": entity_score(session.player),
        "deaths": entity_deaths(session.player),
        "scoreboard": scoreboard_values(scoreboard, session.player),
        "hidden": False,
    }
    if include_sensitive:
        payload["ip"] = session.ip
    elif session.player is not None and (session.player.hide_rank or session.player.hide_profile):
        payload.update(hidden=True, country=None, clan=None, main_stat=None, score=None, deaths=None, scoreboard={})
        if session.player.hide_profile:
            payload.update(target_name=None, entity_id=None)
    return payload


def player_row(row: Mapping[str, Any], include_sensitive: bool = False,
               player_type: EntityType | None = None) -> dict[str, Any]:
    """
    One row of the players listing.

    `image` is their picture - their own Steam avatar once the daemon has looked one up (utils/steam.py), or
    whatever an admin set by hand - resolved exactly as every other listing resolves an entity's picture, with
    the player type's default behind it. Without it the one page that is *only* players was the one page drawing
    initials beside a site full of faces.
    """
    data = json_data(row)
    payload = {
        "id": int(row["id"]),
        "target_name": row["target_name"],
        "name": row.get("current_name") or row["target_name"],
        "image": (entity_image(data, player_type, row["target_name"]) if player_type is not None
                  else image_for(data.get("image"), row["target_name"])),
        "first_joined": iso(row.get("first_joined")),
        "last_seen": iso(row.get("last_seen")),
        "hide_rank": bool(row.get("hide_rank")),
        "hide_profile": bool(row.get("hide_profile")),
        "sessions_count": int(row.get("sessions_count") or 0),
        "is_online": bool(row.get("is_online")),
    }
    if include_sensitive:
        payload["ip"] = row.get("current_ip") or ""
    return payload


# ======================================================================================
# Periods, awards and schedules
# ======================================================================================
def open_period(server: Server, period: Any) -> dict[str, Any]:
    """An in-memory Period (period/PeriodManager.py) that is running right now."""
    period_type = server.period_manager.types.get(period.kind)
    return {
        "id": period.id,
        "kind": period.kind,
        "display_name": period_type.display_name if period_type else period.kind,
        "started_at": iso(period.started_at),
        "ended_at": None,
        "scope_type": period.scope_type,
        "scope_target_name": period.scope_target,
        "parent_id": period.parent_id,
        "parent_kind": period.parent_kind,
        "players_count": len(period.players),
        "counters_count": len(period.counters),
        # a window of days (a day, a week) ends when its days are up: the panel draws how far through it is
        "interval_days": period_type.interval_days if period_type else None,
        "is_open": True,
    }


def period_row(row: Mapping[str, Any], display_name: str | None = None) -> dict[str, Any]:
    data = row.get("data") or {}
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "display_name": display_name or row["kind"],
        "parent_id": row.get("parent_id"),
        "scope_target_name": row.get("scope_target_name"),
        "started_at": iso(row.get("started_at")),
        "ended_at": iso(row.get("ended_at")),
        "is_open": row.get("ended_at") is None,
        "duration_seconds": data.get("duration_seconds"),
        # how long its players were playing in it, together (a map); null where it is not counted
        "active_seconds": data.get("active_seconds"),
        "players_count": int(row.get("players_count") or data.get("players") or 0),
        "awards_count": int(row.get("awards_count") or 0),
        # how many sub-periods it has (the maps of a day, the days of a week): the panel only fetches them when
        # one is expanded, so this is what tells it there is anything to expand
        "children_count": int(row.get("children_count") or 0),
        "aborted": bool(data.get("aborted")),
        "data": data,
    }


def without_hidden_winners(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Award rows as everybody may read them: a player who hid their rank or their profile keeps the placing and the
    value - the podium stays the one that was given - without the name, the SteamID, the id or the picture.
    """
    return [{**row, "entity_id": None, "target_name": None, "current_name": HIDDEN_PLAYER_NAME, "entity_data": None,
             "data": None} if row.get("hide_rank") or row.get("hide_profile") else row for row in rows]


def award_row(row: Mapping[str, Any], definitions: Mapping[str, Any] | None = None,
              types_by_id: Mapping[int, EntityType] | None = None) -> dict[str, Any]:
    """
    One row of the award log.

    `entity_type` and `image` are here because not every award is won by a player - a pack can rank maps, teams
    or bosses - and the panel linked every winner to a player profile regardless, which 404s for all of them.
    With the type code it can link to the right page, and with the image it can show the winner's face.

    Two different pictures live on one row and they are not interchangeable: `image` is the **winner's** (a
    player's avatar, a map's screenshot) and `award_image` is the **award's** (a trophy, a medal). A profile
    showing what somebody won wants the trophy; a wall showing who holds it wants the face.
    """
    definition = (definitions or {}).get(row["award_key"])
    entity_type = (types_by_id or {}).get(int(row["type_id"])) if row.get("type_id") else None
    data = json_loads_maybe(row.get("entity_data"), {}) or {}
    return {
        "award_key": row["award_key"],
        "display_name": getattr(definition, "display_name", None) or row["award_key"],
        "description": getattr(definition, "description", None),
        "award_image": getattr(definition, "image", None),
        "rank": int(row["rank_position"]),
        "value": row["value"],
        # what the value is, so a time played reads as one and not as its seconds
        "value_type": getattr(definition, "value_type", None),
        "entity_id": int(row["entity_id"]) if row.get("entity_id") is not None else None,
        "entity_type": entity_type.code if entity_type is not None else None,
        "target_name": row.get("target_name"),
        "name": row.get("current_name") or data.get("display_name") or row.get("target_name"),
        "image": entity_image(data, entity_type, row.get("target_name")) if entity_type is not None else None,
        "image_fit": entity_image_fit(entity_type),
        "period_id": int(row["period_id"]) if row.get("period_id") is not None else None,
        "period_kind": row.get("kind"),
        "period_started_at": iso(row.get("started_at")),
        "period_ended_at": iso(row.get("ended_at")),
        "period_scope_target_name": row.get("scope_target_name"),
    }


def config_group_row(row: Mapping[str, Any], active: bool) -> dict[str, Any]:
    """One config group (server/ConfigGroups.py), and whether it is on right now."""
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "description": row.get("description"),
        "config_values": row.get("config_values") or {},
        "mode": row.get("mode") or "schedule",
        "starts_at": iso(row.get("starts_at")),
        "ends_at": iso(row.get("ends_at")),
        "yearly": bool(row.get("yearly")),
        "weekdays": row.get("weekdays"),
        "daily_from": row.get("daily_from"),
        "daily_until": row.get("daily_until"),
        "priority": int(row.get("priority") or 0),
        "active": active,
        "created_at": iso(row.get("created_at")),
    }


def schedule_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "entity_type": row["entity_type"],
        "action": row["action"],
        "target_name": row.get("target_name"),
        "stat_keys": row.get("stat_keys"),
        "older_than_days": row.get("older_than_days"),
        "interval_hours": row.get("interval_hours"),
        "is_active": bool(row.get("is_active")),
        "last_run_at": iso(row.get("last_run_at")),
        "created_at": iso(row.get("created_at")),
    }


def countdown_row(row: Mapping[str, Any], resolved: Mapping[str, Any],
                  target: Mapping[str, Any] | None = None,
                  source_name: str | None = None,
                  period_id: int | None = None) -> dict[str, Any]:
    """
    One countdown, as the overview and the editor read it (#232).

    The stored row says what to count down to and the reader's words for it; `resolved` is the arithmetic from
    api/web/countdowns.py - the moment itself is never stored, because it belongs to the schedule or the period
    the row points at. `target` is the entity the countdown is ABOUT, when it names one, so the card can carry
    that map's screenshot instead of being a bare clock; `source_name` is what to call the thing it is reading
    ("Daily reset", "Day") rather than the code the row holds.

    `period_id` is the OPEN period a `period` countdown is reading, so the card can link to it. A clock that
    says "the day ends in four hours" and cannot be opened to see what happened in that day is a fact with no
    way in; the period page is where the counters, the players and the awards of it already are. It is null the
    moment nothing of that kind is open, which is also when the state stops being a clock.
    """
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "title": row["title"],
        "description": row.get("description"),
        "source": row.get("source") or "manual",
        "source_name": source_name,
        "schedule_id": int(row["schedule_id"]) if row.get("schedule_id") is not None else None,
        "period_kind": row.get("period_kind"),
        "period_id": int(period_id) if period_id is not None else None,
        "repeat_hours": row.get("repeat_hours"),
        "entity_type": row.get("entity_type"),
        "target_name": row.get("target_name"),
        "target": dict(target) if target else None,
        "show_on_overview": bool(row.get("show_on_overview")),
        "is_active": bool(row.get("is_active")),
        "created_at": iso(row.get("created_at")),
        # the stored date of a `manual` countdown, before `repeat_hours` rolls it forward: what the editor edits
        "set_for": iso(row.get("ends_at")),
        "ends_at": iso(resolved.get("ends_at")),
        "started_at": iso(resolved.get("started_at")),
        "seconds_left": resolved.get("seconds_left"),
        "state": resolved.get("state"),
    }


def webhook_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """
    One webhook, as the panel reads it. Without its URL: `url_masked` (the host and the last four characters) is
    the whole of what the API ever says about it, because a Discord webhook URL is the key to post in that channel.
    Replacing it means typing a new one; nobody needs to read the old one back to do that.
    """
    last_ok = row.get("last_ok")
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "url_masked": mask_url(row.get("url")),
        "format": row.get("format") or "discord",
        "period_kinds": parse_kinds(row.get("period_kinds")),
        "is_active": bool(row.get("is_active")),
        "last_sent_at": iso(row.get("last_sent_at")),
        "last_ok": None if last_ok is None else bool(last_ok),
        "last_error": row.get("last_error"),
        "created_at": iso(row.get("created_at")),
    }


def countdown_target(entity_type: EntityType, target_name: str,
                     data: Mapping[str, Any] | None) -> dict[str, Any]:
    """
    The entity a countdown is about, named and pictured: enough for a card and a link, and nothing else.

    It takes `data` rather than an Entity because the thing a countdown is about is usually NOT cached - the map
    they are going to play on Friday is not the map running now - so the caller passes either the cached
    object's data or the stored row's, and both come out the same.
    """
    data = dict(data or {})
    return {
        "type": entity_type.code,
        "type_display_name": entity_type.display_name,
        "target_name": target_name,
        "name": str(data.get("display_name") or target_name),
        "image": entity_image(data, entity_type, target_name),
        "image_fit": entity_image_fit(entity_type),
    }


def event_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "event_name": row.get("event_name"),
        "display_name": row.get("event_displayname") or row.get("event_name"),
        "server_seq": row.get("server_seq"),
        "data": row.get("event_data") or {},
        "participants": row.get("participants") or {},
        "occurred_at": iso(row.get("occurred_at")),
        "received_at": iso(row.get("received_at")),
    }


def page(items: Iterable[Any], total: int, limit: int, offset: int) -> dict[str, Any]:
    """The shape every paged endpoint answers with."""
    items = list(items)
    return {"items": items, "total": int(total), "limit": int(limit), "offset": int(offset),
            "has_more": offset + len(items) < int(total)}
