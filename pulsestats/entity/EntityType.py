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
from typing import Any, Callable

from pulsestats.Constants import PLAYER_ENTITY_TYPE, ValueType
from pulsestats.entity.Entity import Entity
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.utils.common import is_identifier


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

        self.stats: dict[str, EntityStatDefinition] = {}
        self.infos: dict[str, EntityInfoDefinition] = {}

        self.entities: dict[str, Entity] = {}
        self.entities_by_id: dict[int, Entity] = {}

        self.dirty_callback: Callable[[Entity], None] | None = None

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
    def main_stat_key(self) -> str | None:
        """
        The stat this type is ranked by, when somebody has chosen one: `{"main_stat": "kills"}` in `data`.

        Every type needs this, not only players. Ranking was configurable for players alone (the server's
        `main_player_stat` column), so a leaderboard of weapons or of maps fell back to "whichever rankable stat
        happens to be first", which is an arbitrary answer to a question the pack author has an opinion about -
        maps by rounds played, weapons by kills, bosses by wins.

        It is only a *preference*: `Server.main_stat` ignores it when it does not name a stat that can actually
        be ranked (hidden, derived, not a leaderboard stat, deleted since), because a pack is loaded before its
        stats are registered and a stale key must not leave a type with no ranking at all.
        """
        value = self.data.get("main_stat")
        return value.strip() or None if isinstance(value, str) else None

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
            if not isinstance(config, dict) or set(config) != {"period"} or not isinstance(config["period"], str) \
                    or not is_identifier(config["period"]):
                raise ValueError('data.breakdown must be {"period": "<period kind>"}')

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
        One entity's favourite in each of its type's category groups: its favourite team, its favourite weapon.

        `values` reads one stat of the entity being asked about - `entity.get_stat_value` for a cached entity,
        a lookup in a row for one that is not. Each group's totals are the weighted sum of its stats per
        category entity, and the favourite is the largest; everything at zero means there is no favourite yet
        rather than an arbitrary one, so a player who has never played reads as nothing instead of as the
        alphabetically first team.

        The daemon does not know what a team is here. It knows that these stats were tagged as being about one,
        which is the whole point of #147: the pack decides what the groups are and the answer follows.
        """
        results = []
        for group, definitions in sorted(self.category_groups.items()):
            entity_type_code = definitions[0].category.entity_type       # type: ignore[union-attr]
            totals: dict[str, float] = {}
            contributors: dict[str, list[str]] = {}
            for definition in definitions:
                category = definition.category
                assert category is not None
                value = values(definition)
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    continue
                totals[category.target_name] = totals.get(category.target_name, 0.0) + value * category.weight
                contributors.setdefault(category.target_name, []).append(definition.stat_key)
            ranking = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
            best = ranking[0] if ranking and ranking[0][1] > 0 else None
            results.append({
                "group": group,
                "entity_type": entity_type_code,
                "target_name": best[0] if best else None,
                "value": best[1] if best else None,
                "stat_keys": contributors.get(best[0], []) if best else [],
                "ranking": [{"target_name": name, "value": total} for name, total in ranking],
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
