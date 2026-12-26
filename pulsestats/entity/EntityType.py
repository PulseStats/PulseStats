"""
entity/EntityType.py

An EntityType ("player", "weapon", "map", "server") owns:
  * its stat definitions and info definitions,
  * the in-memory cache of its entities.

Entity types belong to ONE SERVER (server.entity_manager): two servers never
share definitions or entities
"""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable

from pulsestats.Constants import PLAYER_ENTITY_TYPE, ValueType
from pulsestats.entity.Entity import Entity
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.links import LinkSpec, parse_links
from pulsestats.entity.sections import GENERAL, merged_sections, parse_sections
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.entity.subtype import Subtype, parse_subtype
from pulsestats.utils.common import VersionedDict, is_identifier


MAX_FAVOURITES = 32           # favourites a type can declare: each one is a block of a profile
MAX_RANKING_COLUMNS = 24      # columns of a type's ranking table an admin can choose
# a row's own columns, not stats or infos: what `data.ranking_columns` names them with ("@image", "@playtime").
# The picture, the name, the target name, the rank number and the dates are every table's; playtime, activity,
# sessions and IP are the players page's.
RANKING_BUILTINS = ("rank", "image", "name", "target_name", "created", "updated", "last_seen",
                    "playtime", "active_playtime", "activity", "sessions", "ip", "players")
# A group's (a country, a clan) table also shows its members' stats: all of them added up, "member:kills", or what
# one member holds on average, "member_avg:kills". Each column is the figure it names, whatever the group is ranked by.

MAX_OVERVIEW_TILES = 16       # tiles at the top of an entity's page an admin can choose (#545)
# the page's own tiles, not stats or infos: what `data.overview_tiles` names them with ("@playtime"). Which page has
# which is serializers.OVERVIEW_BUILTINS_OF.
OVERVIEW_BUILTINS = ("rank", "players", "playtime", "active_playtime", "activity", "last_seen", "created", "awards")

# What an admin chooses in the panel and a pack may name too. The pack's value is kept beside the choice, as
# `data.pack_<key>`, so loading the pack again never undoes it (EntityManager.manage_entity_type_registry).
PACK_DEFAULTS = ("overview_tiles", "ranking_columns", "main_stat", "links", "ranking_bars", "sections", "group_ranking")

# How this type's pictures sit in the box the panel draws them in (`data.image_fit`, #196).
#
# `contain` letterboxes, which is right for a drawing whose edges are the picture: a weapon silhouette is
# 2.67:1 and has to stay a recognisable silhouette at 22px, and a flag cropped to a square is another
# country's flag. `cover` fills the box and crops to the middle, which is the only sensible thing to do with
# a **screenshot** - a map's 16:9 picture letterboxed into a square avatar is a thin band with empty space
# above and below it, and the middle of the shot is what somebody recognises the map by.
#
# A setting rather than a guess from the image's own aspect ratio, because the two cases above are the same
# shape and want opposite treatment.
IMAGE_FITS = ("contain", "cover")
IMAGE_FIT_DEFAULT = "contain"


@dataclass(frozen=True)
class FavouriteSpec:
    """
    How one favourite is decided (`data.favourites.<key>` of the type whose favourites they are, see
    EntityType.favourite_specs): from a category `group` of its own stats, or from the `breakdown` another type
    keeps of them (the maps), scored by `score` - a weight per stat key - when it is given. `multiply`, a breakdown's
    only, is what that score is then multiplied by: 1 + its weight x log2(1 + the value), for each one it names.
    """
    key: str
    group: str | None = None
    breakdown: str | None = None
    score: dict[str, float] | None = None
    display_name: str | None = None
    multiply: dict[str, float] | None = None


def parse_ranking_columns(raw: Any) -> list[tuple[str, str]]:
    """
    `data.ranking_columns`: the columns of the type's ranking tables, in their order - its listing and its
    leaderboard on the website. Each entry is a stat key (`"kills"`, or `"stat:kills"`; a derived one too), an
    info (`"info:country"`) or one of the row's own columns: `"@rank"`, `"@image"`, `"@name"`,
    `"@target_name"`, `"@created"`, `"@updated"`, `"@last_seen"`, and the players page's `"@playtime"`,
    `"@activity"`, `"@sessions"`, `"@ip"`. Returns [(kind, key)] with kind stat / info / builtin; ValueError says what
    is wrong. Whether the stats and infos exist is checked where they are shown: one deleted later is skipped.
    """
    return _parse_choice(raw, "ranking_columns", "column", MAX_RANKING_COLUMNS, RANKING_BUILTINS)


# A ranking table's column can be drawn with a bar (data.ranking_bars): how full it is, counted one of three ways
#   "ratio"           - the column's value against a maximum: (value - min) / (max - min) * 100
#   "active_playtime" - the seconds spent PLAYING (not AFK, not spectating) over the last `days` days, against
#                       `target` seconds: a player's own, a group's (a clan, a country) its members' together
#   "formula"         - `value`, an operand that IS the percentage
# Every operand (max, min, target, value) is anything a value_config takes: a number, an expression reading
# `value` (the column's), `stats.*`, `infos.*`, `row.*` (the row's playtime, active playtime, activity,
# sessions, players, rank), `config.*`, `server.*` and `now`, an if / elif / else list, a loop.
RANKING_BAR_MODES = ("ratio", "active_playtime", "formula")
_RANKING_BAR_KEYS = {"mode", "max", "min", "target", "days", "value", "show_value", "high", "low"}
RANKING_BAR_DEFAULT_DAYS = 14
RANKING_BAR_MAX_DAYS = 365


def parse_ranking_bars(raw: Any) -> dict[str, dict[str, Any]]:
    """
    `data.ranking_bars`: `{"<column>": {"mode": ..., ...}}`, a column written as `data.ranking_columns` writes it
    ("kills", "info:level", "@activity", "member_avg:skill"). Returns the specs with their defaults filled in
    (`show_value` true, `high` 50 and `low` 20 - the percentages the bar turns yellow and red under, `days` 14);
    ValueError says what is wrong. A column the table does not show draws no bar: it is kept for when it does.
    """
    from pulsestats.resolvers.ValueResolver import ValueResolver

    if not isinstance(raw, dict):
        raise ValueError('data.ranking_bars must be an object: {"<column>": {"mode": "ratio", "max": 100}}')
    if len(raw) > MAX_RANKING_COLUMNS:
        raise ValueError(f"data.ranking_bars: at most {MAX_RANKING_COLUMNS} columns have a bar")
    resolver = ValueResolver({})
    parsed: dict[str, dict[str, Any]] = {}
    for column, spec in raw.items():
        where = f"data.ranking_bars.{column}"
        try:
            parse_ranking_columns([column])
        except ValueError as e:
            raise ValueError(f"{where}: not a column ({e})") from None
        if not isinstance(spec, dict):
            raise ValueError(f"{where} must be an object")
        unknown = set(spec) - _RANKING_BAR_KEYS
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
        mode = spec.get("mode")
        if mode not in RANKING_BAR_MODES:
            raise ValueError(f"{where}.mode must be one of {', '.join(RANKING_BAR_MODES)}")
        needed = {"ratio": ("max",), "active_playtime": ("target",), "formula": ("value",)}[mode]
        for key in needed:
            if spec.get(key) is None:
                raise ValueError(f"{where}: a '{mode}' bar needs '{key}'")
        for key in ("max", "min", "target", "value"):
            if spec.get(key) is not None:
                try:
                    resolver.resolve_this_value(spec[key])
                except ValueError as e:
                    raise ValueError(f"{where}.{key}: {e}") from None
        days = spec.get("days", RANKING_BAR_DEFAULT_DAYS)
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= RANKING_BAR_MAX_DAYS:
            raise ValueError(f"{where}.days must be a whole number of days, 1-{RANKING_BAR_MAX_DAYS}")
        if not isinstance(spec.get("show_value", True), bool):
            raise ValueError(f"{where}.show_value must be true or false")
        thresholds = {}
        for key, default in (("high", 50), ("low", 20)):
            value = spec.get(key, default)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 100:
                raise ValueError(f"{where}.{key} must be a percentage, 0-100")
            thresholds[key] = value
        if thresholds["low"] > thresholds["high"]:
            raise ValueError(f"{where}: 'low' cannot be above 'high'")
        parsed[str(column)] = {**{key: spec[key] for key in ("max", "min", "target", "value") if key in spec},
                               "mode": mode, "days": days, "show_value": spec.get("show_value", True),
                               **thresholds}
    return parsed


# how a group of entities is ranked by its members' stat (data.group_ranking): their average, or all of it added up
GROUP_RANKINGS = ("average", "total")
GROUP_RANKING_DEFAULT = "average"
GROUP_BY_PLAYERS = "@players"            # ...or by how many members it has, or by a number of its own ("info:needed")


def parse_group_ranking(raw: Any) -> tuple[str | None, str]:
    """
    `data.group_ranking`: `{"stat": "<a member stat key>" | null, "how": "average" | "total"}`, either key left out
    for its default (the members' main stat, their average). None is the defaults. `stat` may also be "@players", how
    many members the group has, or "info:<key>", a number of the group itself: what a badge needs.
    """
    if raw is None:
        return None, GROUP_RANKING_DEFAULT
    if not isinstance(raw, dict) or not set(raw) <= {"stat", "how"}:
        raise ValueError('data.group_ranking must be {"stat": "<stat key>" | null, "how": "average" | "total"}')
    stat, how = raw.get("stat"), raw.get("how", GROUP_RANKING_DEFAULT)
    if stat is not None and stat != GROUP_BY_PLAYERS and (
            not isinstance(stat, str) or not is_identifier(stat.removeprefix("info:"))):
        raise ValueError("data.group_ranking.stat must be a stat key, \"@players\", \"info:<key>\", or null for the "
                         "members' main stat")
    if how not in GROUP_RANKINGS:
        raise ValueError(f"data.group_ranking.how must be one of {', '.join(GROUP_RANKINGS)}")
    return stat or None, how


def parse_overview_tiles(raw: Any) -> list[tuple[str, str]]:
    """
    `data.overview_tiles` (#545): the tiles at the top of the page of one entity of the type, in their order - a
    player's profile, a map's page, a country's. Written like `data.ranking_columns`: a stat key, an info
    (`"info:country"`), or one of the page's own tiles (OVERVIEW_BUILTINS: `"@playtime"`). On a group's page (a
    country, a clan) a stat is its members', added up.
    """
    return _parse_choice(raw, "overview_tiles", "tile", MAX_OVERVIEW_TILES, OVERVIEW_BUILTINS)


def stored_pack_data(data: Mapping[str, Any]) -> dict[str, Any]:
    """
    A type's `data` as a pack writes it, the way it is stored: for each of PACK_DEFAULTS the pack's value is the
    default (`pack_overview_tiles`...), and `overview_tiles` is only what an admin chose (#545).
    """
    data = dict(data)
    for key in PACK_DEFAULTS:
        pack_value = data.pop(key, None)
        if pack_value is not None:
            data[f"pack_{key}"] = pack_value
    return data


def _parse_choice(raw: Any, setting: str, noun: str, limit: int, builtins: tuple[str, ...]) -> list[tuple[str, str]]:
    """An ordered choice of stats, infos and a page's own values: [(stat / info / builtin, key)], without repeats."""
    if not isinstance(raw, list) or len(raw) > limit:
        raise ValueError(f'data.{setting} must be a list of at most {limit} {noun}s: '
                         '["skill", "kills", "info:country", "@playtime"]')
    columns: list[tuple[str, str]] = []
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError(f"data.{setting}: every {noun} is a string")
        text = entry.strip()
        if text.startswith("@"):
            kind, key = "builtin", text[1:]
            if key not in builtins:
                raise ValueError(f"data.{setting}: '{text}' is none of " + ", ".join(f"@{name}" for name in builtins))
        elif text.startswith("info:"):
            kind, key = "info", text[5:]
        elif text.startswith("stat:"):
            kind, key = "stat", text[5:]
        elif text.startswith("member:") and setting.endswith("ranking_columns"):
            kind, key = "member", text[7:]
        elif text.startswith("member_avg:") and setting.endswith("ranking_columns"):
            kind, key = "member_avg", text[11:]
        else:
            kind, key = "stat", text
        if not is_identifier(key):
            raise ValueError(f"data.{setting}: '{text}' does not name a stat or an info")
        if (kind, key) not in columns:
            columns.append((kind, key))
    return columns


def parse_favourites(raw: Any) -> list[FavouriteSpec]:
    """`data.favourites` as specs, in the order they were written; ValueError says what is wrong with it."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("data.favourites must be an object: {\"<name>\": {\"group\": ...} or {\"breakdown\": ...}}")
    if len(raw) > MAX_FAVOURITES:
        raise ValueError(f"data.favourites: at most {MAX_FAVOURITES} favourites")
    specs = []
    for key, entry in raw.items():
        label = f"data.favourites.{key}"
        if not is_identifier(key):
            raise ValueError(f"{label}: the name must be an identifier")
        if not isinstance(entry, dict) or not set(entry) <= {"group", "breakdown", "score", "multiply", "display_name"}:
            raise ValueError(f"{label} must be an object with group or breakdown, and optional score, multiply and "
                             "display_name")
        group, breakdown = entry.get("group"), entry.get("breakdown")
        if (group is None) == (breakdown is None):
            raise ValueError(f"{label} needs exactly one of group (a category group) or breakdown (a type)")
        source = group if group is not None else breakdown
        if not isinstance(source, str) or not is_identifier(source):
            raise ValueError(f"{label}: group / breakdown must be an identifier")
        if entry.get("multiply") is not None and breakdown is None:
            raise ValueError(f"{label}.multiply is only for a favourite decided by a breakdown")
        score, multiply = (_parse_weights(entry.get(part), f"{label}.{part}") for part in ("score", "multiply"))
        display_name = entry.get("display_name")
        if display_name is not None and (not isinstance(display_name, str) or not 0 < len(display_name) <= 128):
            raise ValueError(f"{label}.display_name must be a non-empty string (max 128)")
        specs.append(FavouriteSpec(key, group, breakdown, score, display_name, multiply))
    return specs


def _parse_weights(raw: Any, label: str) -> dict[str, float] | None:
    """`{"<stat key>": <weight>}` of a favourite's `score` or `multiply`; None without one."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{label} must be an object of stat key: weight")
    for stat_key, weight in raw.items():
        if not is_identifier(stat_key) or isinstance(weight, bool) or not isinstance(weight, (int, float)) \
                or not math.isfinite(weight):
            raise ValueError(f"{label}.{stat_key} must be a stat key with a finite number")
    return {stat_key: float(weight) for stat_key, weight in raw.items()}


class EntityType:
    # Fields Validation
    FIELDS = {
        "code": {
            "essential": True,
            "validator": is_identifier,
            "error_msg": "code must be an identifier (letters, digits, underscore, max 64)",
        },
        "display_name": {
            "essential": True,
            "validator": lambda x: isinstance(x, str) and 0 < len(x) <= 128,
            "error_msg": "display_name must be a non-empty string (max 128)",
        },
        "data": {
            "essential": False,
            "validator": lambda x: isinstance(x, dict),
            "error_msg": "data must be an object",
        },
    }

    UPDATABLE = ("display_name", "data")

    def __init__(
        self,
        id: int,
        code: str,
        display_name: str,
        data: dict[str, Any] | None = None,
        entity_class: type[Entity] = Entity,
    ):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.id: int = id
        self.code: str = code
        self.display_name: str = display_name
        self.data: dict[str, Any] = dict(data or {})
        self.entity_class: type[Entity] = entity_class

        # versioned (#263): an entity caches the stats and infos part of its rule context, and a definition added,
        # replaced or removed changes which keys that context has. `definitions_version` is what it compares.
        self.stats: VersionedDict = VersionedDict()
        self.infos: VersionedDict = VersionedDict()
        self._definitions_changed: int = 0

        self.entities: dict[str, Entity] = {}
        self.entities_by_id: dict[int, Entity] = {}

        self.dirty_callback: Callable[[Entity], None] | None = None
        # Extra context for every entity of this type, merged into Entity._base_context(): what the entity
        # itself cannot know. The player type gets PlayerManager.entity_context (the live session, #181); an
        # Entity has no path back to the server, and a weapon or a map has no session, so the owner injects it
        # here the way it injects dirty_callback above.
        self.context_callback: Callable[[Entity], dict[str, Any]] | None = None

    # ----------------------------------------------------------------------------------
    @property
    def is_player(self) -> bool:
        return self.code == PLAYER_ENTITY_TYPE

    @property
    def auto_create(self) -> bool:
        """
        Whether unknown target_names seen in events create new entities. Off by default: a pack (or a plugin's
        runtime bundle) must opt in with {"auto_create": true} in the type's `data`, so an unreviewed entity_type
        doesn't let a rogue plugin create unlimited entities. The built-in types (player, server, country) set it
        themselves (EntityManager._ensure_builtin_types) and are unaffected by this default.
        """
        return bool(self.data.get("auto_create", False))

    @property
    def is_log(self) -> bool:
        """
        Whether this type is a **log** - a stream of records - rather than a collection of things.

        Chat messages are the case: a row is what was said, by whom and when, its target name is a synthetic id
        the plugin made up, and nothing about one message is worth a page of its own. A kill feed, a ban log or a
        shop purchase log read the same way. The website shows such a type as a log (newest first, the content in
        the columns) instead of as a listing of named entities.

        A pack says so with {"is_log": true}. Without it the shape answers: a type with **no stats at all** whose
        infos point at other entities (`entity_<code>`) is a record *about* something, while a type with no such
        info - teams, countries - is a thing in its own right even when nothing counts a stat for it yet. That
        distinction matters, because a team drawn as a log has no name, no link and no way to be edited.
        """
        flag = self.data.get("is_log")
        if isinstance(flag, bool):
            return flag
        if self.stats:
            return False
        return any(definition.value_type is ValueType.ENTITY for definition in self.infos.values())

    @property
    def ranking_columns(self) -> list[tuple[str, str]] | None:
        """
        The columns of this type's ranking tables: what an admin chose (`data.ranking_columns`), else the pack's
        (`data.pack_ranking_columns`, PACK_DEFAULTS); None when neither says, and then the listing shows its own
        defaults (serializers.listing_columns).
        """
        return self._chosen("ranking_columns", parse_ranking_columns)

    @property
    def ranking_bars(self) -> dict[str, dict[str, Any]]:
        """
        The bars of this type's ranking tables (parse_ranking_bars): column -> spec. What an admin chose
        (`data.ranking_bars`, `{}` being "none"), else the pack's (`data.pack_ranking_bars`, PACK_DEFAULTS: applying
        the pack again never undoes the choice). Empty when neither says - the tables look as they always did - or
        when what is stored does not parse (the writes refuse one).
        """
        for raw in (self.data.get("ranking_bars"), self.data.get("pack_ranking_bars")):
            if raw is None:
                continue
            try:
                return parse_ranking_bars(raw)
            except ValueError:
                continue
        return {}

    @property
    def overview_tiles(self) -> list[tuple[str, str]] | None:
        """
        The tiles of the page of one entity of this type, in their order (#545): what an admin chose
        (`data.overview_tiles`), else the pack's order (`data.pack_overview_tiles`: a pack's `overview_tiles`, kept
        apart so that applying the pack again never undoes the admin's choice, see
        EntityManager.manage_entity_type_registry); None when neither says, and then the page shows its defaults
        (serializers.overview_tiles).
        """
        return self._chosen("overview_tiles", parse_overview_tiles)

    def _chosen(self, key: str, parse: Callable[[Any], list[tuple[str, str]]]) -> list[tuple[str, str]] | None:
        for raw in (self.data.get(key), self.data.get(f"pack_{key}")):
            if raw is None:
                continue
            try:
                return parse(raw)
            except ValueError:
                continue
        return None

    @property
    def is_hidden(self) -> bool:
        """`data.hidden`: only a viewer with `hidden.view` sees the type at all."""
        return bool(self.data.get("hidden"))

    @property
    def is_restricted(self) -> bool:
        """
        `data.restricted`: the type is for staff only - a viewer needs `entities.view_restricted` (or `hidden.view`)
        to see it, its pages and its entities. Chat messages are the case: an admin may want them read by the
        people who moderate, not by every visitor.
        """
        return bool(self.data.get("restricted"))

    @property
    def main_stat_key(self) -> str | None:
        """
        The stat this type is ranked by, when somebody has chosen one: `{"main_stat": "kills"}` in `data`, an admin's
        choice, else the pack's (`data.pack_main_stat`, PACK_DEFAULTS).

        Every type needs this, not only players. Ranking was configurable for players alone (the server's
        `main_player_stat` column), so a leaderboard of weapons or of maps fell back to "whichever rankable stat
        happens to be first", which is an arbitrary answer to a question the pack author has an opinion about -
        maps by rounds played, weapons by kills, bosses by wins.

        It is only a *preference*: `Server.main_stat` ignores it when it does not name a stat that can actually
        be ranked (hidden, derived, not a leaderboard stat, deleted since), because a pack is loaded before its
        stats are registered and a stale key must not leave a type with no ranking at all.
        """
        for value in (self.data.get("main_stat"), self.data.get("pack_main_stat")):
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    @property
    def group_ranking(self) -> tuple[str | None, str]:
        """
        How a group of other entities (a country, a clan: #319) is ranked: `data.group_ranking`, as
        `(stat_key, how)`. `stat_key` is a stat of its members, None for their main one; `how` is "average" (the
        default: a clan of three good players is not out-ranked by forty newcomers) or "total" (every member's
        value added up, the ranking groups always had before). The admin's choice, else the pack's
        (`data.pack_group_ranking`, PACK_DEFAULTS). A value that does not parse is the default.
        """
        for raw in (self.data.get("group_ranking"), self.data.get("pack_group_ranking")):
            if raw is not None:
                try:
                    return parse_group_ranking(raw)
                except ValueError:
                    continue
        return None, GROUP_RANKING_DEFAULT

    @property
    def ranked_by_players(self) -> bool:
        """Whether its groups are ranked by how many members they have ("@players" in group_ranking)."""
        return self.group_ranking[0] == GROUP_BY_PLAYERS

    @property
    def ranked_by_info(self) -> EntityInfoDefinition | None:
        """The number of their own its groups are ranked by ("info:needed" in group_ranking): what each badge needs."""
        key = self.group_ranking[0] or ""
        info = self.infos.get(key.removeprefix("info:")) if key.startswith("info:") else None
        return info if info is not None and info.value_type.column in ("value_int", "value_real") else None

    @property
    def keep_in_memory(self) -> bool:
        """
        Whether entities of this type are worth keeping cached. True for everything by default (weapons, maps,
        players while online...): there are few of them and events read them constantly. Set
        {"keep_in_memory": false} for a type whose rows are written once and never revisited (chat messages):
        EntityManager._load_all_entities skips bulk-loading it at startup, and its entities are evicted from the
        cache right after the flush that writes them (EntityManager.evict_transient_entities) instead of staying
        resident forever. A later `get entity` still works, it just means a database read instead of a cache hit.
        """
        return bool(self.data.get("keep_in_memory", True))

    @property
    def breakdown_period(self) -> str | None:
        """
        The period kind whose periods this type keeps a **per-player breakdown** of: `{"breakdown": {"period": "map"}}`.

        A map is somewhere players play, and "what did this player do on ze_boatescape" is a question about one
        player AND one map that neither entity can answer alone: a player's stats are their whole history, a map's
        are everybody's. The answer is already being counted - a period scoped to the map (`scope_role`) adds up
        every stat every player changes while it is open - but those counters are per *period*, and
        PeriodCleanupTimeDays deletes them after 90 days. So when a period of this kind closes, its players'
        counters are added to a total per (scope entity, player) that is never cleaned
        (Repository.close_period), along with how many of those periods they were in and for how long.

        The daemon does not know what a map is here either: any type a period is scoped to can say so (a boss
        fight period scoped to the boss gives "this player against each boss"). Only the named kind counts, so a
        pack that scopes both its rounds and its maps to the map entity does not count everything twice.
        """
        config = self.data.get("breakdown")
        period = config.get("period") if isinstance(config, dict) else None
        return period if isinstance(period, str) and is_identifier(period) else None

    @property
    def breakdown_events(self) -> bool:
        """
        Whether this type keeps a per-player breakdown **by event** (#776): `{"breakdown": {"events": true}}`.

        A boss is not somewhere a period can be scoped to: two of them can be fought at once, and what a player did
        between their `boss_start` and their end is not all about either. What IS about one boss is what an event it
        takes part in does: the damage a `boss_damage` deals it, the points its `boss_fight_end` gives, the human its
        `boss_kill` kills. So every change an event makes to a player's stats that add up is added to a total per
        (entity of this type in the event, player), straight away rather than when a period closes
        (Server.count_event_breakdowns). The readers are the same as a period breakdown's; there are no periods to
        count, so its "times played" and "time played" columns do not exist.
        """
        config = self.data.get("breakdown")
        return isinstance(config, dict) and config.get("events") is True

    @property
    def breakdown_event_names(self) -> frozenset[str]:
        """
        The events a breakdown by period counts at once as well: `{"breakdown": {"period": "map", "events":
        ["map_nominated"]}}`. A map is nominated while another one is played, so the period open then is not about it:
        what such an event does to a player's stats is added to the entity that takes part in it, as a breakdown by
        event does. Only for the stats the periods do NOT track (`value_config.period_tracked: false`): one they
        track is in the period's counters already, and would be counted for the map being played too.
        """
        config = self.data.get("breakdown")
        events = config.get("events") if isinstance(config, dict) else None
        return frozenset(events) if isinstance(events, list) and all(isinstance(one, str) for one in events) else frozenset()

    @property
    def keeps_breakdown(self) -> bool:
        """Whether this type keeps a breakdown of the players' stats at all: by period (a map) or by event (a boss)."""
        return not self.is_player and (self.breakdown_period is not None or self.breakdown_events)

    @staticmethod
    def check_data(data: Any) -> None:
        """
        Refuse a `data` object whose settings the daemon would silently ignore. Only the shapes are checked here:
        whether the period kind a breakdown names exists is the server's business (period types can be added
        after the type), and an unknown key is somebody else's (the panel keeps its own keys in `data` too).
        """
        if not isinstance(data, dict):
            raise ValueError("data must be an object")
        if "breakdown" in data:
            config = data["breakdown"]
            by_period = (isinstance(config, dict) and set(config) in ({"period"}, {"period", "events"})
                         and isinstance(config["period"], str) and is_identifier(config["period"])
                         and ("events" not in config or (isinstance(config["events"], list)
                                                         and all(is_identifier(one) for one in config["events"]))))
            by_event = isinstance(config, dict) and set(config) == {"events"} and config["events"] is True
            if not by_period and not by_event:
                raise ValueError('data.breakdown must be {"period": "<period kind>"}, with "events": [names] or not, '
                                 'or {"events": true}')
        if "favourites" in data:
            parse_favourites(data["favourites"])
        for key in ("ranking_columns", "pack_ranking_columns"):
            if data.get(key) is not None:
                parse_ranking_columns(data[key])
        for key in ("ranking_bars", "pack_ranking_bars"):
            if data.get(key) is not None:
                parse_ranking_bars(data[key])
        for key in ("overview_tiles", "pack_overview_tiles"):
            if data.get(key) is not None:
                parse_overview_tiles(data[key])
        # the categories its stats and infos are shown in (entity/sections.py); an admin's may remove a pack's
        if data.get("pack_sections") is not None:
            parse_sections(data["pack_sections"], "data.pack_sections")
        if data.get("sections") is not None:
            parse_sections(data["sections"], "data.sections", allow_removal=True)
        # the stats a pack puts on the dashboard, what was gained in each over the last day (#341)
        if "dashboard" in data and (not isinstance(data["dashboard"], list) or len(data["dashboard"]) > 8
                                    or not all(isinstance(key, str) and is_identifier(key) for key in data["dashboard"])):
            raise ValueError('data.dashboard must be a list of at most 8 stat keys: ["kills", "headshots"]')
        if "image_fit" in data and data["image_fit"] not in IMAGE_FITS:
            raise ValueError(f"data.image_fit must be one of {', '.join(IMAGE_FITS)}")
        if data.get("subtype") is not None:
            parse_subtype(data["subtype"])
        for key in ("group_ranking", "pack_group_ranking"):
            if data.get(key) is not None:
                parse_group_ranking(data[key])
        # the rankings every entity of the type shows on its page ("Most P90 kills" on the P90, entity/links.py)
        for key in ("links", "pack_links"):
            if data.get(key) is not None:
                parse_links(data[key], f"data.{key}")

    @property
    def sections(self) -> list[dict[str, Any]]:
        """
        The categories this type's stats and infos are shown in, in order: [{"key", "name", "order"}], General
        always among them (entity/sections.py). The pack's (`data.pack_sections`) with the admin's over them.
        """
        return merged_sections(self.data.get("pack_sections"), self.data.get("sections"))

    def section_of(self, definition: Any) -> str:
        """The section a stat or info is shown in: its own when this type has it, else General."""
        key = (getattr(definition, "value_config", None) or {}).get("section")
        return key if isinstance(key, str) and key in {section["key"] for section in self.sections} else GENERAL

    def sectioned(self, stat_keys: Any, info_keys: Any, main_stat: str | None = None) -> list[dict[str, Any]]:
        """
        `stat_keys` and `info_keys` (in the order given) per section, the sections in their order, the empty
        ones left out: [{"key", "name", "stats": [...], "infos": [...]}]. `main_stat` (the key Server.main_stat
        gives) is in none: it is shown first, above them.
        """
        rows = {section["key"]: {"key": section["key"], "name": section["name"], "stats": [], "infos": []}
                for section in self.sections}
        main = main_stat
        for kind, keys, definitions in (("stats", stat_keys, self.stats), ("infos", info_keys, self.infos)):
            for key in keys:
                if kind == "stats" and key == main:
                    continue                      # the main stat heads the page and !stats, in no section
                definition = definitions.get(key)
                if definition is not None:
                    rows[self.section_of(definition)][kind].append(key)
        return [row for row in rows.values() if row["stats"] or row["infos"]]

    @property
    def links(self) -> list[LinkSpec]:
        """
        The rankings every entity of this type shows on its page (entity/links.py): the players with the most
        kills with each weapon, the most time on each team. What an admin chose (`data.links`, an empty list being
        "none"), else the pack's (`data.pack_links`, PACK_DEFAULTS: applying the pack again never undoes the
        choice). An entity adds its own (its `data.links`) in front of them. A stored value that does not parse is
        skipped (the writes refuse one).
        """
        for raw in (self.data.get("links"), self.data.get("pack_links")):
            if raw is None:
                continue
            try:
                return parse_links(raw)
            except ValueError:
                continue
        return []

    @property
    def subtype(self) -> Subtype | None:
        """
        What this type is a part of, when its `data.subtype` says so (#319): a country of the players, a mode of
        the maps. See entity/subtype.py. None when it is nobody's part, or when what is stored does not parse
        (check_data refuses that on a write; an older row is read as no sub-type rather than an error).
        """
        config = self.data.get("subtype")
        if config is None:
            return None
        try:
            return parse_subtype(config)
        except ValueError:
            return None

    @property
    def image_fit(self) -> str:
        """How this type's pictures sit in the box the panel draws them in: see IMAGE_FITS."""
        fit = self.data.get("image_fit")
        return fit if fit in IMAGE_FITS else IMAGE_FIT_DEFAULT

    @property
    def favourite_specs(self) -> list[FavouriteSpec] | None:
        """
        How this type's favourites are decided, when the pack says so: `data.favourites`, one entry per favourite
        a profile shows, in that order.

            "favourites": {
              "team":   {"group": "playtime", "display_name": "Favourite team"},
              "weapon": {"group": "weapon"},
              "map":    {"breakdown": "map", "score": {"periods": 1, "infections": 1, "damage_total": 0.001}}}

        - `group` is a category group of this type's stats (StatCategory.group): the favourite is the category
          entity they add up highest for. Without `score` every stat of the group counts with its own category
          weight; with it, **only** the stats it names count, each with the weight it gives - which is how a pack
          decides that a favourite team is about time played and not about kills, without retagging the stats.
        - `breakdown` is a type that keeps a breakdown of this type's stats (EntityType.breakdown_period: the
          map): the favourite is the entity of that type whose totals score highest. `score` names the
          breakdown's columns - `periods` (times played), `seconds` (time played) and any stat that adds up -
          and defaults to time played. `multiply` names columns that score is multiplied by, each as 1 +
          the weight x log2(1 + its value): `{"nominations": 1}` doubles a map nominated once, triples one nominated
          three times, and leaves one never nominated as it is.

        None when the pack says nothing: then every category group is a favourite, and every breakdown one scored
        by time played. A stored value of the wrong shape reads as None too (the
        writes refuse one: check_data).
        """
        raw = self.data.get("favourites")
        if raw is None:
            return None
        try:
            return parse_favourites(raw)
        except ValueError:
            return None

    @property
    def category_groups(self) -> dict[str, list[EntityStatDefinition]]:
        """
        This type's categorised stats, grouped by what they are comparable within (StatCategory.group).

        `{"team": [infections, defending], "playtime": [humans_time, zombies_time]}` for a player of a zombie
        pack. Each group answers one question - "which team does this player play?" - and the answer is the
        category entity whose stats in that group add up highest: see favourites().
        """
        groups: dict[str, list[EntityStatDefinition]] = {}
        for definition in self.stats.values():
            if definition.category is not None:
                groups.setdefault(definition.category.group, []).append(definition)
        return groups

    @property
    def favourites_available(self) -> bool:
        """Whether any stat of this type is categorised at all: nothing is computed for a type with none."""
        return any(definition.category is not None for definition in self.stats.values())

    def favourites(self, values: Callable[[EntityStatDefinition], Any]) -> list[dict[str, Any]]:
        """
        One entity's favourite for each category group it is asked about: its favourite team, its favourite weapon.

        `values` reads one stat of the entity being asked about - `entity.get_stat_value` for a cached entity,
        a lookup in a row for one that is not. Each group's totals are the weighted sum of its stats per
        category entity, and the favourite is the largest; everything at zero means there is no favourite yet
        rather than an arbitrary one, so a player who has never played reads as nothing instead of as the
        alphabetically first team.

        Which groups, and with which weights, is favourite_specs (`data.favourites`) when the pack says, every
        group with its stats' own category weights otherwise. A spec whose group has no stat is left out: a
        pack loads its stats after its types, and a favourite of nothing is not one. Breakdown favourites (the
        map) are not here - they need the database (entity/breakdown.py favourite).

        Each entry of the ranking carries the `stats` that made its total, with their value and weight: the
        favourite's own page shows them, so "AK-47: 12,400" says where the number comes from.

        The daemon does not know what a team is here. It knows that these stats were tagged as being about one,
        which is the whole point of #147: the pack decides what the groups are and the answer follows.
        """
        groups = self.category_groups
        specs = self.favourite_specs
        if specs is None:
            specs = [FavouriteSpec(group, group=group) for group in sorted(groups)]
        results = []
        for spec in specs:
            definitions = groups.get(spec.group) if spec.group is not None else None
            if not definitions:
                continue
            entity_type_code = definitions[0].category.entity_type       # type: ignore[union-attr]
            weights = (dict(spec.score) if spec.score is not None
                       else {definition.stat_key: definition.category.weight              # type: ignore[union-attr]
                             for definition in definitions})
            totals: dict[str, float] = {}
            contributors: dict[str, list[dict[str, Any]]] = {}
            for definition in definitions:
                category = definition.category
                assert category is not None
                if definition.stat_key not in weights:
                    continue                                              # the score leaves this one out
                value = values(definition)
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    continue
                weight = weights[definition.stat_key]
                totals[category.target_name] = totals.get(category.target_name, 0.0) + value * weight
                contributors.setdefault(category.target_name, []).append({
                    "stat_key": definition.stat_key, "display_name": definition.display_name,
                    "type": definition.stat_type.value, "value": value, "weight": weight})
            ranking = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
            best = ranking[0] if ranking and ranking[0][1] > 0 else None
            results.append({
                "group": spec.key,
                "display_name": spec.display_name,
                "source": {"group": spec.group},
                "score": weights,
                "entity_type": entity_type_code,
                "target_name": best[0] if best else None,
                "value": best[1] if best else None,
                "stat_keys": [stat["stat_key"] for stat in contributors.get(best[0], [])] if best else [],
                "ranking": [{"target_name": name, "value": total, "stats": contributors.get(name, [])}
                            for name, total in ranking],
            })
        return results

    def mark_dirty(self, entity: Entity) -> None:
        if entity.id not in self.entities_by_id and entity.target_name not in self.entities:
            # it was evicted (EntityManager.evict_offline_players) while something still used it: keep it, so the next
            # lookup finds the object that has the change instead of loading an older copy from the database
            self.entities[entity.target_name] = entity
            self.entities_by_id[entity.id] = entity
        if self.dirty_callback is not None:
            self.dirty_callback(entity)

    def update(self, **fields: Any) -> None:
        unknown = [k for k in fields if k not in self.UPDATABLE]
        if unknown:
            raise ValueError(f"Cannot update fields: {', '.join(unknown)}")
        for key, value in fields.items():
            setattr(self, key, dict(value) if key == "data" else value)

    # ----------------------------------------------------------------------------------
    # Entities (cache)
    # ----------------------------------------------------------------------------------
    def create_entity(self, id: int, target_name: str, data: dict[str, Any] | None = None) -> Entity:
        """Create (or return the already cached) entity. Idempotent."""
        existing = self.entities_by_id.get(id) or self.entities.get(target_name)
        if existing is not None:
            return existing
        entity = self.entity_class(id=id, type=self, target_name=target_name, data=data)
        self.entities[target_name] = entity
        self.entities_by_id[id] = entity
        return entity

    def get_entity_by_targetname(self, target_name: str) -> Entity | None:
        return self.entities.get(target_name)

    def get_entity_by_id(self, id: int) -> Entity | None:
        return self.entities_by_id.get(id)

    def remove_entity(self, entity: Entity) -> None:
        self.entities.pop(entity.target_name, None)
        self.entities_by_id.pop(entity.id, None)

    # ----------------------------------------------------------------------------------
    # Definitions
    # ----------------------------------------------------------------------------------
    def add_or_modify_entity_stat(self, **kwargs: Any) -> EntityStatDefinition:
        """
        Create the stat definition or update the existing one. kwargs are the constructor
        arguments of EntityStatDefinition (id, stat_key, display_name, description,
        value_config, is_main, is_leaderboard, is_hidden).
        Raises ValueError for an invalid definition (nothing is changed in that case).
        """
        stat_key = kwargs.get("stat_key")
        if not stat_key:
            raise ValueError("stat_key is required")

        existing = self.stats.get(stat_key)
        if existing is not None:
            fields = {k: v for k, v in kwargs.items() if k in EntityStatDefinition.UPDATABLE}
            existing.update(**fields)
            if kwargs.get("id"):
                existing.id = kwargs["id"]
            return existing

        definition = EntityStatDefinition(entity_type=self, **kwargs)
        self.stats[stat_key] = definition
        return definition

    def add_or_modify_entity_info(self, **kwargs: Any) -> EntityInfoDefinition:
        """Same as add_or_modify_entity_stat() for infos."""
        info_key = kwargs.get("info_key")
        if not info_key:
            raise ValueError("info_key is required")

        existing = self.infos.get(info_key)
        if existing is not None:
            fields = {k: v for k, v in kwargs.items() if k in EntityInfoDefinition.UPDATABLE}
            existing.update(**fields)
            if kwargs.get("id"):
                existing.id = kwargs["id"]
            return existing

        definition = EntityInfoDefinition(entity_type=self, **kwargs)
        self.infos[info_key] = definition
        return definition

    def definitions_changed(self) -> None:
        """A definition changed in place (its initial value, whether it is derived): the cached contexts are stale."""
        self._definitions_changed += 1

    @property
    def definitions_version(self) -> tuple[int, int, int]:
        """Moves whenever a stat or info definition of this type is added, removed or changed (#263)."""
        return self.stats.version, self.infos.version, self._definitions_changed

    def get_stat_by_id(self, stat_id: int) -> EntityStatDefinition | None:
        for definition in self.stats.values():
            if definition.id == stat_id:
                return definition
        return None

    def get_info_by_id(self, info_id: int) -> EntityInfoDefinition | None:
        for definition in self.infos.values():
            if definition.id == info_id:
                return definition
        return None

    def __repr__(self) -> str:
        return f"EntityType(#{self.id} {self.code})"
