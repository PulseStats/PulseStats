"""
entity/links.py

"Most P90 kills" on the P90's page: a ranking of another type's entities by one of their stats, shown on an
entity the stat is about (`links`).

A pack counts many stats on a player that are each really about one entity of another type - `kills_p90` is about
the P90, `ct_time` about the counter-terrorists - and a player's page already says which of them is their
favourite. The other side of the same fact is the P90's page saying who kills the most with it. Nothing about it is
special to weapons, so a link names what it ranks and by what, and the page of the entity it is on draws it:

    {"entity_type": "player", "stat_key": "kills_p90", "display_name": "Most P90 kills"}

A link is declared in one of two places:

* on **one entity**, `data.links` (a pack's `entities` entry takes `links` beside `display_name`): that entity's
  page shows it;
* on **an entity type**, `data.links`: every entity of the type shows it, which is how one line covers every weapon a
  game has. `stat_key` may then name the entity it is shown on - `"kills_{target_name}"` is `kills_p90` on the
  P90's page and `kills_ak47` on the AK-47's - or `category` takes every stat the pack already tagged as being
  about that entity (`value_config.category`, the favourites' tag): `{"category": "weapon"}` on the weapon type
  lists `kills_p90` and `headshots_p90` on the P90 and the AK-47's on the AK-47, with nothing named.

A link whose stat does not exist for the entity it is shown on (`kills_world`: nobody counts kills with the world)
is simply not shown. On a type that keeps a breakdown (the maps, EntityType.breakdown_period; the bosses,
EntityType.breakdown_events), `"source": "breakdown"` ranks the players by what they did **on that entity**: the map's own players ranked by their kills
there, its times played (`periods`) or its time played (`seconds`) - a map is not a category, it is wherever the
server plays, so its links are its breakdown's columns rather than a stat per map.

A stat ranking can be narrowed to the entities that name this one (`"info"`, #777): the bosses whose `map` info is
this map, on the map's page - the other side of a column that links a boss to its map.

Only the shape is checked here (parse_links): a stat is checked where the stats are known - the pack import, which
refuses a link naming a stat its type does not have, and the page, which leaves out one that went away since.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import PLAYER_ENTITY_TYPE
from pulsestats.utils.common import is_identifier

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType
    from pulsestats.entity.stat.stat import EntityStatDefinition

logger = logging.getLogger(__name__)

SOURCES = ("stat", "breakdown")
ORDERS = ("desc", "asc")
MAX_LINKS = 32                 # links one entity or one type can declare: each is a block of a page
DEFAULT_LIMIT = 5              # rows a block shows when the link does not say
MAX_LIMIT = 25
MAX_DISPLAY_NAME = 128
FIELDS = frozenset({"entity_type", "stat_key", "category", "display_name", "source", "order", "limit", "info"})
# what a stat key may say about the entity it is shown on: its target name, as the game names it or in lower case
STAT_PLACEHOLDERS = ("{target_name}", "{target_name_lower}")
# what a breakdown counts itself (entity/breakdown.py COUNTS), named like stats
BREAKDOWN_COUNTS = {"periods": ("Times played", "int"), "seconds": ("Time played", "duration")}


@dataclass(frozen=True)
class LinkSpec:
    """One declared link (`data.links[i]`): what it ranks (`entity_type`), by which stat, and how it is shown."""
    entity_type: str
    stat_key: str | None = None
    category: str | bool | None = None          # a category group, or True for every group
    display_name: str | None = None
    source: str = "stat"
    order: str = "desc"
    limit: int = DEFAULT_LIMIT
    info: str | None = None                     # only the ranked entities whose info of that key names this one (#777)


@dataclass(frozen=True)
class Link:
    """A link as one entity's page shows it: the spec with its stat worked out for that entity."""
    spec: LinkSpec
    entity_type: Any                            # the type it ranks
    stat_key: str
    display_name: str
    definition: Any                             # the stat's definition, None for a breakdown's own counts
    owned: bool                                 # declared on the entity itself rather than on its type

    @property
    def key(self) -> str:
        """What tells two links of one page apart: the same stat ranked the same way twice is one link."""
        key = f"{self.spec.source}:{self.entity_type.code}:{self.stat_key}:{self.spec.order}"
        # narrowed to the ones that name this entity (#777) is another ranking than all of them
        return f"{key}:{self.spec.info}" if self.spec.info else key

    @property
    def stat_display_name(self) -> str:
        if self.definition is not None:
            return self.definition.display_name
        return BREAKDOWN_COUNTS[self.stat_key][0]

    @property
    def stat_type(self) -> str:
        if self.definition is not None:
            return self.definition.stat_type.value
        return BREAKDOWN_COUNTS[self.stat_key][1]


def parse_links(raw: Any, where: str = "data.links") -> list[LinkSpec]:
    """
    `data.links` of a type or of one entity: a list of links, each

        {"entity_type": "player", "stat_key": "kills_{target_name}", "display_name": "Most kills with the {name}"}
        {"entity_type": "player", "category": "weapon"}
        {"source": "breakdown", "stat_key": "kills", "display_name": "Most kills on {name}"}

    - `entity_type` is what it ranks: `player` when left out (and always for a breakdown, which is the players').
    - exactly one of `stat_key` (a stat of that type; `{target_name}` / `{target_name_lower}` are the entity it is
      shown on) and `category` (every stat of that type the pack tagged as being about this entity: a category
      group, or `true` for any group).
    - `source`: `stat` (its ranking, the type's leaderboard by that stat) or `breakdown` (the players ranked by what
      they did on this entity: a breakdown column - `periods`, `seconds` or a player stat that adds up).
    - `display_name`: the block's title. `{name}` is the entity's name, `{target_name}` its target name, `{stat}` the
      stat's name. Without one it is "Most <stat>" ("Least <stat>" with `"order": "asc"`).
    - `order`: `desc` (the most first, the default) or `asc`; `limit`: rows shown, 1-25 (5).
    - `info` (a stat ranking only): only the ranked entities whose info of that key names the entity it is shown
      on - `{"entity_type": "boss", "stat_key": "fights_started", "info": "map"}` on a map is the bosses whose `map`
      is that map (#777). The info must point at entities of the type the link is shown on (`entity_<type>`).

    Raises ValueError saying what is wrong, like every other setting of a type's `data` (EntityType.check_data).
    """
    if not isinstance(raw, list) or len(raw) > MAX_LINKS:
        raise ValueError(f'{where} must be a list of at most {MAX_LINKS} links: '
                         '[{"entity_type": "player", "stat_key": "kills_{target_name}"}]')
    return [parse_link(entry, f"{where}[{index}]") for index, entry in enumerate(raw)]


def parse_link(entry: Any, where: str) -> LinkSpec:
    if not isinstance(entry, Mapping):
        raise ValueError(f"{where} must be an object")
    unknown = set(entry) - FIELDS
    if unknown:
        raise ValueError(f"{where} has unknown keys: {', '.join(sorted(map(str, unknown)))} "
                         f"(it takes {', '.join(sorted(FIELDS))})")
    source = entry.get("source", "stat")
    if source not in SOURCES:
        raise ValueError(f"{where}.source must be one of {', '.join(SOURCES)}")
    entity_type = entry.get("entity_type", PLAYER_ENTITY_TYPE)
    if not is_identifier(entity_type):
        raise ValueError(f"{where}.entity_type must be an entity type code")
    if source == "breakdown" and entity_type != PLAYER_ENTITY_TYPE:
        raise ValueError(f"{where}: a breakdown ranks the players, so its entity_type is '{PLAYER_ENTITY_TYPE}'")

    stat_key, category = entry.get("stat_key"), entry.get("category")
    if (stat_key is None) == (category is None):
        raise ValueError(f"{where} needs exactly one of stat_key (a stat) or category (the stats about this entity)")
    if stat_key is not None and not is_identifier(fill_stat_key(stat_key, "x") if isinstance(stat_key, str) else None):
        raise ValueError(f"{where}.stat_key must be a stat key, which may say {{target_name}} or {{target_name_lower}}")
    if category is not None:
        if source != "stat":
            raise ValueError(f"{where}: a breakdown's columns are named with stat_key, not category")
        if category is not True and not is_identifier(category):
            raise ValueError(f"{where}.category must be a category group or true (every group)")

    display_name = entry.get("display_name")
    if display_name is not None and (not isinstance(display_name, str) or not display_name.strip()
                                     or len(display_name) > MAX_DISPLAY_NAME):
        raise ValueError(f"{where}.display_name must be a non-empty string (max {MAX_DISPLAY_NAME})")
    info = entry.get("info")
    if info is not None:
        if source != "stat":
            raise ValueError(f"{where}.info narrows a ranking by a stat: a breakdown's players are already this entity's")
        if not is_identifier(info):
            raise ValueError(f"{where}.info must be an info key of the ranked type")
    order = entry.get("order", "desc")
    if order not in ORDERS:
        raise ValueError(f"{where}.order must be one of {', '.join(ORDERS)}")
    limit = entry.get("limit", DEFAULT_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"{where}.limit must be a whole number from 1 to {MAX_LIMIT}")
    return LinkSpec(entity_type, stat_key, category, display_name.strip() if display_name else None, source, order,
                    limit, info)


def fill_stat_key(stat_key: str, target_name: str) -> str:
    """A stat key with the entity it is shown on put in: `kills_{target_name}` on the P90 is `kills_p90`."""
    return (stat_key.replace("{target_name_lower}", target_name.lower())
            .replace("{target_name}", target_name))



def title(spec: LinkSpec, stat_name: str, name: str, target_name: str) -> str:
    """The block's title: the link's own with its names put in, or "Most <stat>"."""
    if spec.display_name is None:
        return f"{'Most' if spec.order == 'desc' else 'Least'} {stat_name}"
    return (spec.display_name.replace("{name}", name).replace("{target_name}", target_name)
            .replace("{stat}", stat_name))


def own_links(data: Mapping[str, Any] | None) -> list[LinkSpec]:
    """The links one entity declares itself (`data.links`); one that does not parse is none, and is logged."""
    raw = (data or {}).get("links")
    if raw is None:
        return []
    try:
        return parse_links(raw)
    except ValueError as error:
        logger.warning("An entity's links are ignored: %s", error)
        return []


def hidden_keys(data: Mapping[str, Any] | None) -> set[str]:
    """
    The type's links one entity does not show (`data.hidden_links`, their Link.key): a type's rankings are every
    entity's by default, and one entity can take any of them off its own page.
    """
    raw = (data or {}).get("hidden_links")
    return {key for key in raw if isinstance(key, str)} if isinstance(raw, list) else set()


def check_hidden_keys(raw: Any) -> list[str]:
    """`hidden_links` as a write sends it: a list of link keys. ValueError otherwise."""
    if not isinstance(raw, list) or len(raw) > 256 or not all(isinstance(key, str) and 0 < len(key) <= 256
                                                               for key in raw):
        raise ValueError("hidden_links must be a list of the keys of its type's rankings")
    return list(dict.fromkeys(raw))


def resolve(entity_type: EntityType, target_name: str, name: str, data: Mapping[str, Any] | None,
            entity_manager: Any, with_hidden: bool = False) -> list[Link]:
    """
    The links one entity's page shows, in order: its own (`data.links`), then its type's (EntityType.links), each
    worked out for this entity. A link that ranks nothing here is left out rather than shown empty: a type it names
    that does not exist, a stat this entity has no version of, a stat that cannot be ranked (a text, a yes/no), a
    breakdown on a type that keeps none. The same stat ranked the same way twice is shown once, the entity's own
    first - which is how one weapon names its ranking differently from the rest. A type's link the entity hides
    (`data.hidden_links`) is left out, unless `with_hidden` asks for every one (the panel's editor shows them).
    """
    links: list[Link] = []
    seen: set[str] = set()
    hidden = set() if with_hidden else hidden_keys(data)
    specs = [(spec, True) for spec in own_links(data)] + [(spec, False) for spec in entity_type.links]
    for spec, owned in specs:
        for link in _expand(spec, owned, entity_type, target_name, name, entity_manager):
            if link.key not in seen and (owned or link.key not in hidden):
                seen.add(link.key)
                links.append(link)
    return links


def _expand(spec: LinkSpec, owned: bool, entity_type: EntityType, target_name: str, name: str,
            entity_manager: Any) -> list[Link]:
    ranked = entity_manager.get_entity_type_by_code(spec.entity_type)
    if ranked is None:
        return []
    if spec.source == "breakdown":
        if not entity_type.keeps_breakdown or not ranked.is_player:
            return []
        key = fill_stat_key(spec.stat_key or "", target_name)
        if key in BREAKDOWN_COUNTS:
            if entity_type.breakdown_period is None:
                return []                       # a breakdown kept by event (#776) counts no periods
            return [Link(spec, ranked, key, title(spec, BREAKDOWN_COUNTS[key][0], name, target_name), None, owned)]
        definition = ranked.stats.get(key)
        # a breakdown keeps what adds up over a period, and a derived stat is computed per map, never stored; the
        # length of whole visits is not one map's (its own "seconds" is)
        if definition is None or definition.is_derived or not definition.stat_type.is_cumulative \
                or definition.counts_whole_visits:
            return []
        return [Link(spec, ranked, key, title(spec, definition.display_name, name, target_name), definition, owned)]

    if spec.info is not None and not names_type(ranked, spec.info, entity_type.code):
        return []                               # an info that is not there, or names something else
    if spec.category is not None:
        definitions = [definition for definition in ranked.stats.values()
                       if definition.category is not None
                       and definition.category.entity_type == entity_type.code
                       and definition.category.target_name == target_name
                       and (spec.category is True or definition.category.group == spec.category)]
    else:
        found = ranked.stats.get(fill_stat_key(spec.stat_key or "", target_name))
        definitions = [found] if found is not None else []
    return [Link(spec, ranked, definition.stat_key, title(spec, definition.display_name, name, target_name),
                 definition, owned)
            for definition in definitions if _rankable(definition)]


def names_type(ranked: EntityType, info_key: str, code: str) -> bool:
    """Whether `ranked` has an info `info_key` that names an entity of type `code` (`entity_<code>`)."""
    definition = ranked.infos.get(info_key)
    return definition is not None and getattr(definition, "value_entity_type_code", None) == code


def _rankable(definition: EntityStatDefinition) -> bool:
    return definition.can_be_ranked
