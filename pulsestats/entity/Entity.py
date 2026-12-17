"""
entity/Entity.py

An Entity is "anything that can have stats": a player, a weapon, a map, the server itself.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Collection, TYPE_CHECKING

from pulsestats.Constants import ValueType
from pulsestats.entity.info.info import EntityInfo, EntityInfoDefinition
from pulsestats.entity.stat.stat import EntityStat, EntityStatDefinition
from pulsestats.utils.common import utcnow

if TYPE_CHECKING:
    from pulsestats.entity.EntityType import EntityType


class Entity:
    def __init__(self, id: int, type: EntityType, target_name: str, data: dict[str, Any] | None = None):
        self.id: int = id
        self.type: EntityType = type
        self.target_name: str = target_name
        self.data: dict[str, Any] = dict(data or {})

        # stat_key -> EntityStat / info_key -> EntityInfo
        self.stats: dict[str, EntityStat] = {}
        self.infos: dict[str, EntityInfo] = {}

        self.dirty_stats: set[str] = set()
        self.dirty_infos: set[str] = set()
        # the `stats` and `infos` of the rule context, kept across events (#263): (version key, stats, infos).
        # `_values_version` moves with every value attached, changed or removed below, and the type's
        # definitions_version with every definition, so a stale copy is never handed out.
        self._values_version: int = 0
        self._values_context: tuple[Any, dict[str, Any], dict[str, Any]] | None = None
        # the same, for the stats and for the infos apart, and what they were when the infos worked out from stats
        # (value_config.from_stats) last were: an event that left them as they were has nothing new for those
        # (EntityInfoManager.apply_from_stats)
        self.stats_version: int = 0
        self.infos_version: int = 0
        self.from_stats_key: tuple[int, int | None, int] | None = None
        self.last_used: float = time.monotonic()       # EntityManager.evict_offline_players() keeps recently used players

    @property
    def display_name(self) -> str:
        # an empty display_name is "none set", not a nameless entity: a blank name is an unclickable row in the
        # panel and an empty label in game, so it falls back to the target name the same way a missing one does
        return str(self.data.get("display_name") or self.target_name)

    def is_player(self) -> bool:
        return self.type.is_player

    def _mark_dirty(self) -> None:
        self.type.mark_dirty(self)

    # ----------------------------------------------------------------------------------
    # Stats
    # ----------------------------------------------------------------------------------
    def add_stat(self, definition: EntityStatDefinition, value: Any, modified_at: datetime | None = None) -> bool:
        """
        Attach a stat (with its loaded value) to this entity.
        Returns False when the entity already has it (use set_stat_value() to change it).
        """
        if definition.stat_key in self.stats:
            return False
        self.stats[definition.stat_key] = EntityStat(definition, value, modified_at)
        self._values_version += 1
        self.stats_version += 1
        return True

    def remove_stat(self, stat_key: str) -> bool:
        self.dirty_stats.discard(stat_key)
        self._values_version += 1
        self.stats_version += 1
        return self.stats.pop(stat_key, None) is not None

    def get_stat_value(self, stat_key: str) -> Any:
        """Current value, or the definition's initial value when the entity never got one."""
        stat = self.stats.get(stat_key)
        if stat is not None:
            return stat.value
        definition = self.type.stats.get(stat_key)
        return definition.initial_value if definition is not None else None

    def set_stat_value(self, stat_key: str, value: Any, mark_dirty: bool = True) -> bool:
        definition = self.type.stats.get(stat_key)
        if definition is None:
            return False
        stat = self.stats.get(stat_key)
        if stat is None:
            stat = EntityStat(definition, value)
            self.stats[stat_key] = stat
        else:
            stat.value = value
        self._values_version += 1
        self.stats_version += 1
        stat.modified_at = utcnow()
        if mark_dirty:
            self.dirty_stats.add(stat_key)
            self._mark_dirty()
        return True

    # ----------------------------------------------------------------------------------
    # Infos
    # ----------------------------------------------------------------------------------
    def add_info(self, definition: EntityInfoDefinition, value: Any) -> bool:
        if definition.info_key in self.infos:
            return False
        self.infos[definition.info_key] = EntityInfo(definition, value)
        self._values_version += 1
        self.infos_version += 1
        return True

    def remove_info(self, info_key: str) -> bool:
        self.dirty_infos.discard(info_key)
        self._values_version += 1
        self.infos_version += 1
        return self.infos.pop(info_key, None) is not None

    def get_info_value(self, info_key: str) -> Any:
        info = self.infos.get(info_key)
        if info is not None:
            return info.value
        definition = self.type.infos.get(info_key)
        return definition.default_value if definition is not None else None

    def set_info_value(self, info_key: str, value: Any, mark_dirty: bool = True) -> bool:
        definition = self.type.infos.get(info_key)
        if definition is None or not definition.check_value(value):
            return False
        info = self.infos.get(info_key)
        if info is None:
            self.infos[info_key] = EntityInfo(definition, value)
        else:
            info.value = value
        self._values_version += 1
        self.infos_version += 1
        if mark_dirty:
            self.dirty_infos.add(info_key)
            self._mark_dirty()
        return True

    # ----------------------------------------------------------------------------------
    # Expression context
    # ----------------------------------------------------------------------------------
    def _base_context(self, stat_keys: Collection[str] | None = None) -> dict[str, Any]:
        """
        Build this entity's context without expanding entity-valued infos. With `stat_keys`, `stats` holds only
        those (to_context()).

        `type.context_callback` adds what the entity cannot know by itself: for a player, the live session
        (`session`, `is_alive`, `is_online` - PlayerManager.entity_context). It is injected by the owner rather
        than looked up here, because an Entity has no path back to the server and most types have no session.
        """
        if stat_keys is None:
            stats, infos = self._values()
        else:
            definitions = self.type.stats
            stats = {stat_key: self.get_stat_value(stat_key) for stat_key in stat_keys
                     if stat_key in definitions and not definitions[stat_key].is_derived}
            infos = {info_key: self.get_info_value(info_key) for info_key in self.type.infos}
        context = {
            "id": self.id,
            "type": self.type.code,
            "target_name": self.target_name,
            "name": self.display_name,
            # copies: to_context() replaces the entity infos in its own, and a caller may keep what it was given
            "stats": dict(stats),
            "infos": dict(infos),
        }
        if self.type.context_callback is not None:
            # a stat or info of the same name wins: `stats` and `infos` are the pack's own namespaces and
            # nothing here may shadow them
            context = {**self.type.context_callback(self), **context}
        return context

    def _values(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """
        Every non-derived stat and every info of the type, with their value or the initial one (#263).

        Built again only when a value of this entity or a definition of its type changed since the last time.
        A kill dirties the attacker and the victim; the weapon, the map, the server and the teams of that event
        were rebuilt stat by stat on every event all the same, and are now one version check each.
        """
        key = (self._values_version, self.type.definitions_version)
        cached = self._values_context
        if cached is None or cached[0] != key:
            stats = {stat_key: self.get_stat_value(stat_key)
                     for stat_key, d in self.type.stats.items() if not d.is_derived}
            infos = {info_key: self.get_info_value(info_key) for info_key in self.type.infos}
            cached = self._values_context = (key, stats, infos)
        return cached[1], cached[2]

    def to_context(self, stat_keys: Collection[str] | None = None) -> dict[str, Any]:
        """
        The plain dict the Evaluator reads (`attacker.stats.kills`, `weapon.infos.slot`).
        Every non-derived stat of the type is present (value or initial value), so an
        expression never fails just because this entity has no row yet.
        Derived stats are excluded on purpose: they are computed from this very dict.
        `stat_keys` keeps only those stats in `stats`, the rest being the same: what a formula that reads nothing
        else needs (EntityStatDefinition.formula_stat_keys), without building every stat of the type for it.
        Entity-valued infos always expand to an object with "target_name" and "type" so
        a rule can rely on `.target_name` regardless of cache state; "id", "stats" and
        "infos" are added on top when the referenced entity happens to be loaded. That
        entity's own infos remain target names so shared references cannot recursively
        rebuild the graph.
        """
        context = self._base_context(stat_keys)
        infos = context["infos"]
        for info_key, definition in self.type.infos.items():
            if definition.value_type is not ValueType.ENTITY:
                continue
            target_name = infos[info_key]
            entity_type = definition.value_entity_type
            referenced = (
                entity_type.get_entity_by_targetname(target_name)
                if entity_type is not None and isinstance(target_name, str)
                else None
            )
            info_context = {"target_name": target_name, "type": definition.value_entity_type_code}
            if referenced is not None:
                info_context.update(referenced._base_context())
            infos[info_key] = info_context
        return context

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(#{self.id} {self.type.code}:{self.target_name})"
