"""
entity/EntityManager.py

One EntityManager per SERVER. It owns the entity
types of that server, their definitions (through the stat/info managers) and the in-memory entity cache.
Two servers never share definitions or entities, even when they run the same game.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any, TYPE_CHECKING

from pulsestats.Constants import (
    BUILTIN_ENTITY_TYPES,
    BUILTIN_TYPE_IMAGES,
    COUNTRY_DEFAULT_IMAGE,
    BUILTIN_SUBTYPES,
    COUNTRY_ENTITY_TYPE,
    OFFLINE_PLAYER_TTL_SECONDS,
    PLAYER_ENTITY_TYPE,
    SERVER_ENTITY_TYPE,
    Operation,
    ValueType,
)
from pulsestats.core.Batch import RANKING_PAUSED
from pulsestats.entity.Entity import Entity
from pulsestats.entity.EntityType import PACK_DEFAULTS, EntityType, stored_pack_data
from pulsestats.entity.info.manager import EntityInfoManager
from pulsestats.entity.stat.manager import EntityStatManager
from pulsestats.player.Player import Player
from pulsestats.resolvers.Evaluator import decay
from pulsestats.utils.common import is_anonymous_id, valid_target_name, validate_data

# a player info that is a ladder's rung: `from_stats: entity_manager.highest_earned('<the ladder's type>', stats)`
_LADDER_FROM_STATS = re.compile(r"highest_earned\(\s*['\"]([A-Za-z0-9_]+)['\"]")

if TYPE_CHECKING:
    from pulsestats.core.Batch import FlushBatch
    from pulsestats.core.Repository import Repository
    from pulsestats.entity.info.info import EntityInfoDefinition
    from pulsestats.server.Server import Server


class EntityManager:
    def __init__(self, server: Server, repository: Repository):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.server = server
        self.repository = repository

        self.entity_types: dict[int, EntityType] = {}
        self._types_by_code: dict[str, EntityType] = {}

        self.info_manager = EntityInfoManager(self)
        self.stat_manager = EntityStatManager(self)

        self.dirty_entities: set[Entity] = set()
        # (type_id, target_name, create) -> Task currently loading that entity (see get_or_create_entity)
        self._loading: dict[tuple[int, str, bool], asyncio.Future] = {}

    # ----------------------------------------------------------------------------------
    # Startup (synchronous, runs before the event loop serves anyone)
    # ----------------------------------------------------------------------------------
    def load(self) -> None:
        for row in self.repository.load_entity_types(self.server.id):
            self._apply_entity_type(row["id"], row["code"], row["display_name"], row["data"])
        self._ensure_builtin_types()
        self.info_manager.fetch_definitions()
        self.stat_manager.fetch_definitions()
        loaded = self._load_all_entities()
        self.logger.info("[%s] %d entity types, %d entities loaded", self.server.short_name, len(self.entity_types), loaded)

    def _load_all_entities(self) -> int:
        """
        Every entity worth caching is loaded now, with its stats and infos (weapons, maps, the server...): there
        are few of them, and events and requests then find them in memory instead of asking the database. Players
        are loaded when they connect or an event names them, and leave the cache once offline
        (evict_offline_players); a type with keep_in_memory=false (EntityType.keep_in_memory, e.g. chat messages)
        is skipped here too, for the same reason: it is not worth bulk-loading, nothing revisits it in memory.
        Three queries per server, whatever the number of entities.
        """
        skip = {self.player_entity_type.id} | {t.id for t in self.entity_types.values() if not t.keep_in_memory}
        stat_rows: dict[int, list[dict]] = {}
        for row in self.repository.load_server_stat_values(self.server.id, skip):
            stat_rows.setdefault(row["entity_id"], []).append(row)
        info_rows: dict[int, list[dict]] = {}
        for row in self.repository.load_server_info_values(self.server.id, skip):
            info_rows.setdefault(row["entity_id"], []).append(row)

        loaded = 0
        for row in self.repository.load_entities(self.server.id, skip):
            entity_type = self.entity_types.get(row["type_id"])
            if entity_type is None:
                continue
            entity = entity_type.create_entity(row["id"], row["target_name"], row.get("data"))
            self.stat_manager.populate_entity(entity, stat_rows.get(row["id"], []))
            self.info_manager.populate_entity(entity, info_rows.get(row["id"], []))
            loaded += 1
        return loaded

    def _ensure_builtin_types(self) -> None:
        """
        Every game has player, server, and country types, created automatically (and persisted). They always
        auto-create: EntityType.auto_create defaults to False (a pack must opt in), but these three are not pack
        definitions a plugin could abuse, they are the daemon's own invariants (a connecting player, this server,
        a player's GeoIP country all need their entity to exist) -- enforced here even over a stored row that
        says otherwise (e.g. a defaults clone written before auto_create existed, or before a pack's own fix:
        tools/import_pack_to_defaults.py writes {"auto_create": true} for these two now, but an older clone may
        still have {}).
        """
        for code, display_name in BUILTIN_ENTITY_TYPES.items():
            existing = self._types_by_code.get(code)
            # a group type stored before sub-types (#319) gets what it is a part of, once
            needs_subtype = code in BUILTIN_SUBTYPES and (existing is None or "subtype" not in existing.data)
            if existing is not None and existing.auto_create and not needs_subtype:
                continue
            data = dict(existing.data) if existing is not None else {}
            data["auto_create"] = True
            if needs_subtype:
                data["subtype"] = dict(BUILTIN_SUBTYPES[code])
            if existing is None:
                # A type the daemon makes gets its icon, the same way a new country type gets its flags: these
                # three are not a pack's, so nothing else was ever going to give them one, and "Players" was a
                # blank square on every server until a pack was applied over it (#193). An existing type keeps
                # whatever it has, which may be an admin's own choice - migrations/007 and /010 gave the older
                # ones theirs, once.
                if code == COUNTRY_ENTITY_TYPE:
                    data["image"] = COUNTRY_DEFAULT_IMAGE
                data["type_image"] = BUILTIN_TYPE_IMAGES[code]
            type_id = self.repository.upsert_entity_type(self.server.id, code, display_name, data)
            self._apply_entity_type(type_id, code, display_name, data)

    # ----------------------------------------------------------------------------------
    # Entity types
    # ----------------------------------------------------------------------------------
    def _apply_entity_type(
        self, id: int, code: str, display_name: str, data: dict[str, Any] | None
    ) -> EntityType:
        """Memory-only part of "add or update an entity type". Keeps stats/entities of an existing type."""
        existing = self._types_by_code.get(code)
        if existing is not None:
            existing.id = id
            existing.update(display_name=display_name, data=data if data is not None else existing.data)
            self.entity_types[id] = existing
            return existing

        entity_type = EntityType(
            id=id, code=code, display_name=display_name, data=data,
            # the player type creates Player objects (profile fields), every other type plain Entity
            entity_class=Player if code == PLAYER_ENTITY_TYPE else Entity,
        )
        entity_type.dirty_callback = self.mark_dirty
        if code == PLAYER_ENTITY_TYPE:
            # a player's rule context carries their live session (#181): the manager that owns the sessions
            # answers it, so an Entity needs no path back to the server
            entity_type.context_callback = self._player_context
        self.entity_types[id] = entity_type
        self._types_by_code[code] = entity_type
        return entity_type

    def _player_context(self, entity: Entity) -> dict[str, Any]:
        """
        A player's live session for their rule context, looked up through the server rather than bound once:
        the PlayerManager is built after this manager, and a Server under test may swap it.
        """
        player_manager = getattr(self.server, "player_manager", None)
        return player_manager.entity_context(entity) if player_manager is not None else {}

    def get_entity_type(self, id: int | None = None, code: str | None = None) -> EntityType | None:
        if code is not None:
            return self._types_by_code.get(code)
        if id is not None:
            return self.entity_types.get(id)
        return None

    def get_entity_type_by_code(self, code: str) -> EntityType | None:
        return self._types_by_code.get(code)

    # ----------------------------------------------------------------------------------
    # Sub-types (#319, entity/subtype.py)
    # ----------------------------------------------------------------------------------
    async def ensure_builtin_infos(self) -> int:
        """
        Add the infos clans need (Constants.BUILTIN_INFOS) to the types that lack them, and nothing else: a pack's
        own definition of one is kept as it is. Returns how many were added.
        """
        from pulsestats.Constants import BUILTIN_INFOS

        added = 0
        for spec in BUILTIN_INFOS:
            entity_type = self._types_by_code.get(spec["entity_type"])
            if entity_type is None or spec["info_key"] in entity_type.infos:
                continue
            value_type = spec.get("value_type") or spec["value_config"]["type"]
            if value_type.startswith("entity_") and value_type.removeprefix("entity_") not in self._types_by_code:
                continue
            try:
                await self.info_manager.manage_info_registry(dict(spec))
                added += 1
            except ValueError as error:
                self.logger.warning("Could not add the built-in info %s.%s: %s", spec["entity_type"],
                                    spec["info_key"], error)
        return added

    def subtype_link(self, entity_type: EntityType) -> tuple[EntityType, Any] | None:
        """
        (the super type, the info of its members the rule reads) for a sub-type whose both ends exist: a
        country's players and their `country` info. None for a type that is nobody's part, or whose rule names a
        type or an info this server does not have (yet: a pack registers them after the type).
        """
        subtype = entity_type.subtype
        if subtype is None:
            return None
        super_type = self._types_by_code.get(subtype.of)
        if super_type is None or super_type is entity_type:
            return None
        if subtype.source == "stat":                     # #329: a stored stat, the database can compare it
            stat = super_type.stats.get(subtype.info_key)
            return (super_type, stat) if stat is not None and not stat.is_derived else None
        info = super_type.infos.get(subtype.info_key)
        if info is None:
            return None
        return super_type, info

    def group_types(self, super_type: EntityType | None = None) -> list[EntityType]:
        """The grouping sub-types (a country, a clan) of `super_type`, or of any type, that are linked."""
        found = []
        for entity_type in self._types_by_code.values():
            subtype = entity_type.subtype
            if subtype is None or not subtype.groups or self.subtype_link(entity_type) is None:
                continue
            if super_type is None or subtype.of == super_type.code:
                found.append(entity_type)
        return found

    def subtypes_of(self, entity: Entity) -> list[EntityType]:
        """The filter sub-types `entity` is one of: the Nemesis maps, for a map whose `type` is Nemesis."""
        return [entity_type for entity_type in self._types_by_code.values()
                if entity_type.subtype is not None and not entity_type.subtype.groups
                and entity_type.subtype.of == entity.type.code and entity_type.subtype.holds(entity)]

    @property
    def player_entity_type(self) -> EntityType:
        return self._types_by_code[PLAYER_ENTITY_TYPE]

    @property
    def server_entity_type(self) -> EntityType:
        return self._types_by_code[SERVER_ENTITY_TYPE]

    async def register_entity_type(
        self, code: str, display_name: str, data: dict[str, Any] | None = None
    ) -> EntityType:
        existing = self._types_by_code.get(code)
        # re-registering without `data` keeps what is stored (an admin may have set auto_create=false)
        new_data = dict(data) if data is not None else (dict(existing.data) if existing else {})
        EntityType.check_data(new_data)
        type_id = await asyncio.to_thread(
            self.repository.upsert_entity_type, self.server.id, code, display_name, new_data
        )
        return self._apply_entity_type(type_id, code, display_name, new_data)

    def remove_entity_type(self, entity_type: EntityType) -> None:
        """
        Forget a type the panel deleted. Its row and its definitions are already gone; what is left is this
        manager's two indexes and the event indexes, which still hold the definitions' rules.
        """
        self.entity_types.pop(entity_type.id, None)
        if self._types_by_code.get(entity_type.code) is entity_type:
            del self._types_by_code[entity_type.code]
        entity_type.stats.clear()
        entity_type.infos.clear()
        self.stat_manager.rebuild_index()
        self.info_manager.rebuild_index()

    async def manage_entity_type_registry(self, data: Mapping[str, Any]) -> int:
        """
        A plugin registering a type, which it does on every connect with its pack's definition.

        The pack's `data` replaces what is stored - it is the pack's - except for the default `image` when the
        pack names none: a picture is set in the panel or by the daemon (a country's flags), and a pack written
        before either knew about it would otherwise wipe it on every reconnect. A pack that does name one still
        wins, exactly as it does for every other key.
        """
        validate_data(EntityType.FIELDS, data)
        type_data = data.get("data")
        existing = self._types_by_code.get(data["code"])
        if isinstance(type_data, Mapping) and "image" not in type_data and existing is not None \
                and existing.data.get("image"):
            type_data = {**type_data, "image": existing.data["image"]}
        # ...and what the type is a part of (#319): a pack written before sub-types must not undo them
        if isinstance(type_data, Mapping) and "subtype" not in type_data and existing is not None \
                and existing.data.get("subtype") is not None:
            type_data = {**type_data, "subtype": existing.data["subtype"]}
        if isinstance(type_data, Mapping):
            # ...and what an admin chooses in the panel: the tiles of its pages (#545), the columns of its ranking
            # tables, the stat it is ranked by. The pack's is the default (`pack_overview_tiles`...), and the admin's
            # stays on top of it whatever the pack says. On a type stored before the two were kept apart, the same
            # value is the pack's and no choice.
            type_data = stored_pack_data(type_data)
            for key in PACK_DEFAULTS:
                chosen = existing.data.get(key) if existing is not None else None
                if chosen is not None and (chosen != type_data.get(f"pack_{key}") or f"pack_{key}" in existing.data):
                    type_data[key] = chosen
            # ...and who may see it: an admin hiding the chat or keeping it for staff must not see a reconnect
            # publish it again. A pack that names the flag still wins.
            for flag in ("hidden", "restricted"):
                if flag not in type_data and existing is not None and existing.data.get(flag) is not None:
                    type_data[flag] = existing.data[flag]
            # the daemon's own types always auto-create (_ensure_builtin_types), whatever the pack says or leaves
            # out: without it a player seen for the first time gets no entity and no session until a restart
            if data["code"] in BUILTIN_ENTITY_TYPES:
                type_data["auto_create"] = True
        entity_type = await self.register_entity_type(data["code"], data["display_name"], type_data)
        return entity_type.id

    # ----------------------------------------------------------------------------------
    # Entities
    # ----------------------------------------------------------------------------------
    @staticmethod
    def _valid_target_name(name: Any) -> str | None:
        return valid_target_name(name)

    async def get_or_create_entity(self, entity_type: EntityType | str, target_name: Any, create: bool = True) -> Entity | None:
        """
        Return the (cached) entity, creating it in the database on first sight.
        Returns None for an invalid name, or for an unknown name when the type has
        auto_create disabled or `create` is False (reads must not create rows).
        """
        if isinstance(entity_type, str):
            resolved = self._types_by_code.get(entity_type)
            if resolved is None:
                return None
            entity_type = resolved

        name = self._valid_target_name(target_name)
        if name is None:
            return None
        if entity_type.is_player and is_anonymous_id(name):
            return None         # #737: an unvalidated client's stand-in name, never a player (a push, a late event)

        cached = entity_type.get_entity_by_targetname(name)
        if cached is not None:
            cached.last_used = time.monotonic()
            return cached

        # Two events can ask for the same new entity at the same time. They share ONE
        # loading task, otherwise both would create it and one of them would use an entity whose
        # stats are not loaded yet.
        create = create and entity_type.auto_create
        key = (entity_type.id, name, create)
        task = self._loading.get(key)
        if task is None:
            task = asyncio.ensure_future(self._load_entity(entity_type, name, create))
            self._loading[key] = task
            task.add_done_callback(lambda _t, k=key: self._loading.pop(k, None))
        entity = await task
        if entity is not None:
            entity.last_used = time.monotonic()
        return entity

    async def _load_entity(self, entity_type: EntityType, name: str, create: bool) -> Entity | None:
        if create:
            entity_id = await asyncio.to_thread(self.repository.get_or_create_entity, self.server.id, entity_type.id, name)
        else:
            entity_id = await asyncio.to_thread(self.repository.find_entity, entity_type.id, name)
            if entity_id is None:
                return None

        # `data` too: who reads it writes it back whole (a player's Steam picture, the panel's edit, declare_entity)
        data, stat_rows, info_rows = await asyncio.to_thread(self._load_rows, entity_id)
        entity = entity_type.create_entity(entity_id, name, data)
        self.stat_manager.populate_entity(entity, stat_rows)
        self.info_manager.populate_entity(entity, info_rows)
        if isinstance(entity, Player):
            profile = await asyncio.to_thread(self.repository.load_player_profile, entity_id)
            entity.apply_profile(profile)
        return entity

    def _load_rows(self, entity_id: int) -> tuple[dict[str, Any], list[dict], list[dict]]:
        return (self.repository.load_entity_data(entity_id), self.repository.load_stat_values(entity_id),
                self.repository.load_info_values(entity_id))

    async def declare_entity(self, entity_type: EntityType, target_name: Any,
                             data: dict[str, Any] | None = None, overwrite: bool = False) -> tuple[Entity, bool]:
        """
        "This thing exists, and here is what it is called." Returns `(entity, created)`.

        The gap this fills: a plugin could push a stat or an info for an entity, which creates a nameless row
        when the type has `auto_create`, and it could do nothing at all when the type does not. Neither way
        could it say *what the entity is* - a boss's display name, a shop item's icon - so a pack that knows
        "ze_boss_mako" should read "Mako" had no way to tell us, and the panel was the only place a name could
        be set. `push entity` is that missing request, and this is what it calls.

        Unlike `get_or_create_entity` it does not consult `auto_create`: that flag exists to stop *events* from
        creating rows for every unknown name they mention, which is a guess. A plugin naming an entity outright
        is a statement, and it is already authenticated.

        `overwrite` decides what happens to an entity that already exists: by default the stored `data` wins, so
        a plugin re-sending its pack on every connect cannot undo a display name somebody edited in the panel.
        """
        if entity_type.code == SERVER_ENTITY_TYPE:
            raise ValueError("the server entity already exists: use 'push info' or 'edit entity' to change it")
        name = self._valid_target_name(target_name)
        if name is None:
            raise ValueError("Invalid or unknown target_name")
        if entity_type.is_player:
            raise ValueError("players are created when they connect, not declared: use 'push player'")

        fields = {key: value for key, value in (data or {}).items() if value not in (None, "")}
        cached = entity_type.get_entity_by_targetname(name)
        if cached is None:
            entity_id, created = await asyncio.to_thread(
                self.repository.create_entity_with_data, self.server.id, entity_type.id, name, fields)
            if created:
                entity = entity_type.create_entity(entity_id, name, dict(fields))
                self.stat_manager.populate_entity(entity, [])
                self.info_manager.populate_entity(entity, [])
                return entity, True
            # it was in the database but not in memory (an uncached type, or a restart): load it properly, then
            # fall through to the merge below so `overwrite` still decides
            loaded = await self.get_or_create_entity(entity_type, name)
            if loaded is None:
                raise ValueError("Invalid or unknown target_name")
            cached = loaded

        if fields:
            merged = dict(cached.data)
            changed = False
            for key, value in fields.items():
                if overwrite or key not in merged:
                    if merged.get(key) != value:
                        merged[key] = value
                        changed = True
            if changed:
                cached.data = merged
                await asyncio.to_thread(self.repository.set_entity_data, cached.id, merged)
        return cached, False

    async def get_target_entity(self, entity_type: EntityType, target_name: Any) -> Entity:
        """
        The entity a `push entity_stat`, `push info` or `edit entity` request names (created on first sight when its
        type allows it). For the `server` type it is always THIS server's entity, so target_name can be left out:
        another name would create a second "server" entity that nothing else ever reads.
        """
        if entity_type.code == SERVER_ENTITY_TYPE:
            if target_name not in (None, self.server.short_name) or self.server.entity is None:
                raise ValueError("a game server can only change its own server entity: leave 'target_name' out")
            return self.server.entity
        entity = await self.get_or_create_entity(entity_type, target_name)
        if entity is None:
            raise ValueError("Invalid or unknown target_name")
        return entity

    async def check_info_value(self, definition: EntityInfoDefinition, value: Any) -> Any:
        """
        The value to store for an info, or ValueError. An entity info stores a target name, and the entity it names
        is loaded now (created when its type allows it), so expressions can read it: `server.infos.current_map.stats`.
        """
        if definition.value_type is not ValueType.ENTITY:
            try:
                return definition.value_type.coerce(value)
            except ValueError:
                raise ValueError(f"info '{definition.info_key}' must be a {definition.value_type_str}") from None
        target_name = self._valid_target_name(value)
        if target_name is None:
            raise ValueError(f"info '{definition.info_key}' must be a valid target_name")
        target_type = definition.value_entity_type
        if target_type is None or await self.get_or_create_entity(target_type, target_name) is None:
            raise ValueError(f"info '{definition.info_key}': unknown {definition.value_entity_type_code} '{target_name}'")
        return target_name

    async def edit_values(
        self, entity_type_code: Any, target_name: Any, stats: Mapping[str, Any], infos: Mapping[str, Any],
        config_context: Mapping[str, Any],
    ) -> Entity:
        """
        Set stat and info values of one entity (`edit` request, type "entity"). Everything is checked before anything
        changes: one invalid value and nothing is applied. Stats keep their min/max limits. These are corrections, not
        gameplay: no event is logged and the period counters do not change.
        """
        entity_type = self.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{entity_type_code}'")
        entity = await self.get_target_entity(entity_type, target_name)

        new_stats: dict[str, Any] = {}
        for key, value in stats.items():
            definition = entity_type.stats.get(key)
            if definition is None or definition.is_derived:
                raise ValueError(f"Unknown (or derived) stat '{key}'")
            new = definition.handle_operation(Operation.ABSOLUTE, entity.get_stat_value(key), value)
            new_stats[key] = definition.apply_limits(new, {"config": dict(config_context)})
        new_infos: dict[str, Any] = {}
        for key, value in infos.items():
            definition = entity_type.infos.get(key)
            if definition is None:
                raise ValueError(f"Unknown info '{key}'")
            new_infos[key] = await self.check_info_value(definition, value)

        for key, value in new_stats.items():
            entity.set_stat_value(key, value)
        for key, value in new_infos.items():
            entity.set_info_value(key, value)
        return entity

    # ----------------------------------------------------------------------------------
    # Dirty tracking, flushing
    # ----------------------------------------------------------------------------------
    def mark_dirty(self, entity: Entity) -> None:
        self.dirty_entities.add(entity)

    def collect_dirty(self, batch: FlushBatch) -> list[tuple[Entity, set[str], set[str]]]:
        """
        Move every modified value into `batch` and clear the dirty flags. Runs in the event-loop
        thread, so it is a consistent snapshot. Returns what is needed to undo it if the database
        write fails (see restore_dirty).
        """
        restore: list[tuple[Entity, set[str], set[str]]] = []
        entities = list(self.dirty_entities)
        self.dirty_entities.clear()

        for entity in entities:
            stat_keys, info_keys = entity.dirty_stats, entity.dirty_infos
            entity.dirty_stats, entity.dirty_infos = set(), set()
            for key in stat_keys:
                stat = entity.stats.get(key)
                if stat is not None:
                    batch.stat_values.append(
                        (entity.id, stat.stat.id, stat.stat.stat_type, stat.value, stat.modified_at)
                    )
            for key in info_keys:
                info = entity.infos.get(key)
                if info is not None:
                    batch.info_values.append((entity.id, info.info.id, info.value))
            restore.append((entity, stat_keys, info_keys))
        return restore

    def restore_dirty(self, restore: list[tuple[Entity, set[str], set[str]]]) -> None:
        """The DB write failed: mark everything dirty again so the next flush retries it."""
        for entity, stat_keys, info_keys in restore:
            entity.dirty_stats |= stat_keys
            entity.dirty_infos |= info_keys
            self.dirty_entities.add(entity)

    def evict_offline_players(self, is_online: Callable[[str], bool], now: float | None = None) -> int:
        """
        Remove from the cache the players that are offline, have nothing left to write and were not used for
        OFFLINE_PLAYER_TTL_SECONDS. Server.flush() calls it after a successful write, so the database has their values
        and the next event or connection that needs them loads them again. Returns how many were removed.
        """
        now = time.monotonic() if now is None else now
        players = self.player_entity_type
        evicted = 0
        for target_name, player in list(players.entities.items()):
            if (is_online(target_name) or player in self.dirty_entities or player.dirty_stats or player.dirty_infos
                    or now - player.last_used < OFFLINE_PLAYER_TTL_SECONDS):
                continue
            players.remove_entity(player)
            evicted += 1
        return evicted

    def evict_transient_entities(self) -> int:
        """
        Remove from the cache every clean entity of a keep_in_memory=false type (EntityType.keep_in_memory, e.g.
        chat messages). Unlike evict_offline_players there is no TTL and no "is it in use" check beyond dirty
        tracking: nothing about this kind of entity is ever revisited once it is written, so it leaves the cache
        the moment it has nothing left to write. Server.flush() calls it after a successful write.
        """
        evicted = 0
        for entity_type in self.entity_types.values():
            if entity_type.keep_in_memory:
                continue
            for entity in list(entity_type.entities.values()):
                if entity in self.dirty_entities or entity.dirty_stats or entity.dirty_infos:
                    continue
                entity_type.remove_entity(entity)
                evicted += 1
        return evicted

    @property
    def cached_entity_count(self) -> int:
        return sum(len(t.entities) for t in self.entity_types.values())

    # ----------------------------------------------------------------------------------
    # Namespace functions: what a rule may do to an entity that is not its own
    # ----------------------------------------------------------------------------------
    # A rule changes the stat it belongs to, and nothing else. These are the way past that, called from a rule
    # as `entity_manager.set_entity_stat('player', '7656...', 'skill', 'increment', 10)`: the chain infection
    # that rewards whoever started it, the player event that moves the map's counter.
    #
    # They are SYNCHRONOUS, because an expression is, and that is what fixes their one limit: they work on an
    # entity the daemon is already holding. Every entity but a player is loaded at startup and stays, and a
    # player is held while they are online, so in practice that is "anything a rule has any business touching".
    # An entity that is not there is `false`, not an error: a player who left mid-round must not fail the event
    # for everybody else. A MISTAKE - an unknown type, an unknown stat, a value of the wrong kind - does raise,
    # because that is a pack to fix and the rule engine logs it once against the stat.
    def _namespace_entity(self, entity_type_code: Any, target_name: Any) -> tuple[Any, Entity | None]:
        entity_type = self.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"unknown entity type '{entity_type_code}'")
        if isinstance(target_name, Mapping):
            # an entity's own context names it as well as its target_name does: the item of a loop over
            # `server.online_players`, or a role, passed as it is (`set_entity_stat('player', player, ...)`)
            if target_name.get("type") not in (None, entity_type.code):
                raise ValueError(f"a '{target_name.get('type')}' was given where a '{entity_type.code}' is expected")
            target_name = target_name.get("target_name")
        if entity_type.code == SERVER_ENTITY_TYPE and target_name in (None, "", self.server.short_name):
            return entity_type, self.server.entity
        if not isinstance(target_name, str):
            raise ValueError(f"'{entity_type.code}' target_name must be a string")
        return entity_type, entity_type.get_entity_by_targetname(target_name)

    def entity_exists(self, entity_type_code: Any, target_name: Any) -> bool:
        """Whether the daemon is holding that entity, which is what the other functions need to work on one."""
        return self._namespace_entity(entity_type_code, target_name)[1] is not None

    def set_entity_stat(self, entity_type_code: Any, target_name: Any, stat_key: Any,
                        operation: Any = "absolute", value: Any = None) -> bool:
        """
        Change one stat of one entity: `('player', '7656...', 'skill', 'increment', 10)` adds 10 to their skill.

        `operation` is `increment`, `decrement` or `absolute` - the same three a rule has, and the reason this
        takes it rather than only setting a value: a rule that wants to give points would otherwise have to
        read the stat, add to it and write it back, which is three expressions and a race with the rules of the
        same event.

        The stat's `min` / `max` are applied and the period counters are told, so a change made this way is the
        same kind of change as one a rule makes to its own stat. False when the entity is not held; True when
        the value changed (False too when it was already what it would become).

        False, and nothing changed, for a listener of an event played while the ranking was paused (#753).
        """
        if RANKING_PAUSED.get():
            return False
        entity_type, entity = self._namespace_entity(entity_type_code, target_name)
        if entity is None:
            return False
        definition = entity_type.stats.get(stat_key) if isinstance(stat_key, str) else None
        if definition is None:
            raise ValueError(f"unknown stat '{stat_key}' of '{entity_type.code}'")
        if definition.is_derived:
            raise ValueError(f"'{stat_key}' is computed from other stats, it cannot be set")

        old = entity.get_stat_value(definition.stat_key)
        new = definition.handle_operation(operation, old, value)
        new = definition.apply_limits(new, {"config": self.server.config.to_context()})
        if new == old and definition.stat_key in entity.stats:
            return False
        entity.set_stat_value(definition.stat_key, new)
        self.server.count_stat_change(entity, definition.stat_key, old, new)
        self.server.event_manager.note_stat_change(entity, definition.stat_key, old, new)
        return True

    def set_entity_info(self, entity_type_code: Any, target_name: Any, info_key: Any,
                        operation: Any = "absolute", value: Any = None) -> bool:
        """
        Change one info of one entity, the same way as set_entity_stat.

        An info that names another entity (`entity_<type>`) can only be set to one the daemon already holds,
        for the same reason these functions are synchronous: loading it would mean waiting. `absolute` is the
        only operation such an info has, as everywhere else.
        """
        entity_type, entity = self._namespace_entity(entity_type_code, target_name)
        if entity is None:
            return False
        definition = entity_type.infos.get(info_key) if isinstance(info_key, str) else None
        if definition is None:
            raise ValueError(f"unknown info '{info_key}' of '{entity_type.code}'")

        if definition.value_type is ValueType.ENTITY:
            target = self._valid_target_name(value)
            referenced = definition.value_entity_type
            if target is None or referenced is None or referenced.get_entity_by_targetname(target) is None:
                raise ValueError(f"info '{definition.info_key}': '{value}' is not a "
                                 f"{definition.value_entity_type_code} the daemon is holding")
            new = definition.handle_operation(operation, entity.get_info_value(definition.info_key), target)
        else:
            new = definition.handle_operation(operation, entity.get_info_value(definition.info_key), value)
        return entity.set_info_value(definition.info_key, new)

    def get_entity_stat(self, entity_type_code: Any, target_name: Any, stat_key: Any) -> Any:
        """
        One stat of one entity, a derived one computed: how a rule reads something its roles do not name.

        `null` when the entity is not held, so `entity_manager.get_entity_stat(...) or 0` is the shape of a
        rule that wants a number whatever happens.
        """
        entity_type, entity = self._namespace_entity(entity_type_code, target_name)
        if entity is None:
            return None
        if not isinstance(stat_key, str) or stat_key not in entity_type.stats:
            raise ValueError(f"unknown stat '{stat_key}' of '{entity_type.code}'")
        return self.stat_manager.read_value(entity, stat_key, self.server.config.to_context())

    def highest_reached(self, entity_type_code: Any, info_key: Any, value: Any) -> str:
        """
        The entity of a type whose number in `info_key` is the highest one `value` has reached - the target name,
        "" when it reaches none: `highest_reached('rank', 'min_skill', stats.skill)`, each rank saying the skill it
        takes. A ladder over several stats (the badges) is `highest_earned`. Read-only, over the
        entities the daemon holds (a pack's badges are declared, so they are).
        """
        if not isinstance(entity_type_code, str) or not isinstance(info_key, str):
            raise ValueError("highest_reached(type, info, value) takes a type code, an info key and a number")
        entity_type = self.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"unknown entity type '{entity_type_code}'")
        if info_key not in entity_type.infos:
            raise ValueError(f"unknown info '{info_key}' of '{entity_type.code}'")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return ""
        best, best_needed = "", None
        for entity in list(entity_type.entities.values()):
            needed = entity.get_info_value(info_key)
            if isinstance(needed, bool) or not isinstance(needed, (int, float)) or needed > value:
                continue
            if best_needed is None or needed > best_needed:
                best, best_needed = entity.target_name, needed
        return best

    def badge_ladders(self) -> list[tuple[Any, EntityType]]:
        """
        The ladders a player climbs, as (the player info that holds the rung they are on, the ladder's type), in the
        order the infos are defined: their `badge` (the skill badges), their `playtime_badge` - any player info
        worked out by `highest_earned('<type>', stats)`, whose type says what each rung `needed`. Nothing in the
        daemon names a ladder: a pack adds one with a type, its rungs and that info. A pack written before this
        (a `badge` info and type, no from_stats) still has its one ladder.
        """
        try:
            player_type = self.player_entity_type
        except KeyError:                                    # no player type yet: nothing to climb
            return []
        ladders: list[tuple[Any, EntityType]] = []
        for definition in list(player_type.infos.values()):
            source = (getattr(definition, "value_config", None) or {}).get("from_stats")
            match = _LADDER_FROM_STATS.search(source) if isinstance(source, str) else None
            ladder = self.get_entity_type(code=match.group(1)) if match else None
            if ladder is not None and "needed" in ladder.infos and all(ladder is not other for _d, other in ladders):
                ladders.append((definition, ladder))
        if not ladders:
            badge = self.get_entity_type(code="badge")
            if badge is not None and "needed" in badge.infos and "badge" in player_type.infos:
                ladders.append((player_type.infos["badge"], badge))
        return ladders

    def highest_earned(self, entity_type_code: Any, stats: Any, stat_info: Any = "stat", needed_info: Any = "needed",
                       order_info: Any = "order") -> str:
        """
        The highest entity of a ladder that `stats` have earned - the target name, "" when none: a player's badge is
        `highest_earned('badge', stats)`. Each step says which of the player's stats it is about (`stat_info`,
        "skill" when empty), the value of it that it takes (`needed_info`) and its place on the ladder
        (`order_info`), so one ladder can mix them - Recruit to Legend by skill, a "Regular" for ten hours played.
        Of the steps reached, the one furthest up the ladder wins (the higher need on a tie). A step whose stat the
        player has no number for (unknown, or a formula) is not reached. Read-only, over the entities the daemon
        holds (a pack's badges are declared, so they are).
        """
        if not isinstance(entity_type_code, str) or not all(isinstance(key, str)
                                                             for key in (stat_info, needed_info, order_info)):
            raise ValueError("highest_earned(type, stats, stat info, needed info, order info) takes a type code, "
                             "the stats and info keys")
        entity_type = self.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"unknown entity type '{entity_type_code}'")
        if needed_info not in entity_type.infos:
            raise ValueError(f"unknown info '{needed_info}' of '{entity_type.code}'")
        if not isinstance(stats, dict):
            return ""
        def number(value: Any) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool)

        best, best_key = "", None
        for entity in list(entity_type.entities.values()):
            needed = entity.get_info_value(needed_info)
            stat_key = entity.get_info_value(stat_info) if stat_info in entity_type.infos else None
            value = stats.get(stat_key if isinstance(stat_key, str) and stat_key else "skill")
            if not number(needed) or not number(value) or value < needed:
                continue
            order = entity.get_info_value(order_info) if order_info in entity_type.infos else None
            key = (order if number(order) else 0, needed)
            if best_key is None or key > best_key:
                best, best_key = entity.target_name, key
        return best

    def _ranked_values(self, entity_type_code: Any, stat_key: Any, time_stat: Any, half_life: Any) -> dict[str, float]:
        """target name -> its value of `stat_key`, faded by `time_stat` / `half_life`, of the entities above 0."""
        entity_type = self.get_entity_type(code=entity_type_code) if isinstance(entity_type_code, str) else None
        if entity_type is None:
            raise ValueError(f"unknown entity type '{entity_type_code}'")
        if entity_type.is_player:
            # only the players online are held: a rank among them would not be the player's rank
            raise ValueError("entity_rank() and ranked_count() are not for players, only the online ones are held")
        for key in (stat_key,) if time_stat is None else (stat_key, time_stat):
            definition = entity_type.stats.get(key) if isinstance(key, str) else None
            if definition is None:
                raise ValueError(f"unknown stat '{key}' of '{entity_type.code}'")
            if definition.is_derived:
                raise ValueError(f"'{key}' is computed from other stats, it cannot rank here")

        now = time.time()
        values: dict[str, float] = {}
        for entity in list(entity_type.entities.values()):
            value = entity.get_stat_value(stat_key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                continue
            if time_stat is not None:
                value = decay(value, now - (entity.get_stat_value(time_stat) or 0), half_life)
            values[entity.target_name] = value
        return values

    def entity_rank(self, entity_type_code: Any, target_name: Any, stat_key: Any, time_stat: Any = None,
                    half_life: Any = 0) -> int:
        """
        The place of one entity among its type by a stat, 1 for the highest, ties sharing it: the most played map is
        `entity_rank('map', map, 'played')` == 1. 0 when it has none: the entity is not held, or its value is not
        above 0.

        With `time_stat` (the stat holding when the value was last touched) and `half_life` (seconds), every value is
        first faded by its own age, as `decay()` does: a map nobody has played for months falls down the ranking
        although nothing has written to it since. Read-only, over the entities the daemon holds, so not for players.
        """
        _entity_type, entity = self._namespace_entity(entity_type_code, target_name)
        values = self._ranked_values(entity_type_code, stat_key, time_stat, half_life)
        if entity is None or entity.target_name not in values:
            return 0
        own = values[entity.target_name]
        return 1 + sum(1 for value in values.values() if value > own)

    def ranked_count(self, entity_type_code: Any, stat_key: Any) -> int:
        """How many entities of a type `entity_rank` gives a place by that stat: the ones whose value is above 0."""
        return len(self._ranked_values(entity_type_code, stat_key, None, 0))

    def get_entity_info(self, entity_type_code: Any, target_name: Any, info_key: Any) -> Any:
        """One info of one entity; `null` when the entity is not held."""
        entity_type, entity = self._namespace_entity(entity_type_code, target_name)
        if entity is None:
            return None
        if not isinstance(info_key, str) or info_key not in entity_type.infos:
            raise ValueError(f"unknown info '{info_key}' of '{entity_type.code}'")
        return entity.get_info_value(info_key)
