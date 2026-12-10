"""
entity/stat/manager.py

Owns the STAT DEFINITIONS of one server and the "which stat reacts to which event" index.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from typing import Any, Iterator, Mapping, TYPE_CHECKING

from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.resolvers.ValueResolver import EventValueRule
from pulsestats.utils.common import check_patch_keys, merge_patch, validate_data

if TYPE_CHECKING:
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityManager import EntityManager


class EntityStatManager:
    def __init__(self, entity_manager: EntityManager):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.entity_manager = entity_manager
        # event_name -> [(definition, that definition's rule for the event)]
        self.event_index: dict[str, list[tuple[EntityStatDefinition, EventValueRule]]] = {}
        # a formula is read on every profile and every listing: one mistake in it is logged once, not per read
        self._warned_formulas: set[tuple[str, str]] = set()
        # inside deferred(): how deep, and whether a stat changed since it began
        self._deferred = 0
        self._changed_while_deferred = False

    # ----------------------------------------------------------------------------------
    # Loading (startup, synchronous)
    # ----------------------------------------------------------------------------------
    def fetch_definitions(self) -> None:
        rows = self.entity_manager.repository.load_stat_definitions(self.entity_manager.server.id)
        for row in rows:
            entity_type = self.entity_manager.get_entity_type(code=row["entity_type_code"])
            if entity_type is None:
                self.logger.warning("Stat '%s' belongs to unknown entity type '%s'", row["stat_key"], row["entity_type_code"])
                continue
            try:
                candidate = EntityStatDefinition(
                    id=row["id"], stat_key=row["stat_key"], entity_type=entity_type,
                    display_name=row["display_name"], description=row["description"], value_config=row["value_config"],
                    is_main=row["is_main"], is_leaderboard=row["is_leaderboard"], is_hidden=row["is_hidden"],
                )
                self._validate_variable_names(candidate, entity_type)
                entity_type.add_or_modify_entity_stat(
                    id=row["id"], stat_key=row["stat_key"], display_name=row["display_name"],
                    description=row["description"], value_config=row["value_config"],
                    is_main=row["is_main"], is_leaderboard=row["is_leaderboard"], is_hidden=row["is_hidden"],
                )
            except ValueError as e:
                # one broken row must not stop the daemon (and the other stats keep working)
                self.logger.error("Skipping invalid stat definition '%s': %s", row["stat_key"], e)
        self.rebuild_index()

    # ----------------------------------------------------------------------------------
    # Registry (a game server / game pack registers a stat)
    # ----------------------------------------------------------------------------------
    @staticmethod
    def normalize(data: Mapping[str, Any]) -> dict[str, Any]:
        """Accept the old `entity_type_code` spelling for `entity_type`."""
        data = dict(data)
        if "entity_type" not in data and "entity_type_code" in data:
            data["entity_type"] = data.pop("entity_type_code")
        return data

    async def manage_stat_registry(self, data: Mapping[str, Any], from_pack: bool = False) -> int:
        """
        Create or update a stat definition. Returns its database id. Raises ValueError if invalid.

        `from_pack`: a pack or a plugin registers it, so its `is_main` is only the default: the stat the type was
        chosen to be ranked by (EntityType.main_stat_key) stays the main one.
        """
        data = self.normalize(data)
        validate_data(EntityStatDefinition.FIELDS, data)

        em = self.entity_manager
        entity_type = em.get_entity_type(code=data["entity_type"])
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{data['entity_type']}', register it first")

        stat_key = data["stat_key"]
        existing = entity_type.stats.get(stat_key)
        fields = {
            "display_name": data["display_name"],
            "description": data.get("description"),
            "value_config": data["value_config"],
            "is_main": data.get("is_main", False),
            "is_leaderboard": data.get("is_leaderboard", False),
            # an admin hiding a stat in the panel must not see the next pack or plugin that leaves the flag out
            # publish it again; a pack that names it still wins (as a type's `hidden`)
            "is_hidden": data.get("is_hidden", existing.is_hidden if existing is not None else False),
        }
        chosen = entity_type.main_stat_key if from_pack else None
        if chosen is not None and (chosen == stat_key or chosen in entity_type.stats):
            fields["is_main"] = chosen == stat_key

        candidate = EntityStatDefinition(0, stat_key, entity_type=None, **fields)
        if candidate.is_main:
            # the main stat is the one the type is ranked by: computed, it has nothing stored to rank by, and
            # whatever it is, it can be ranked
            if candidate.is_derived or not candidate.can_be_ranked:
                self.logger.warning("Stat '%s.%s' cannot be the main one: it is computed, or not a number",
                                    entity_type.code, stat_key)
                fields["is_main"] = False
            else:
                fields["is_leaderboard"] = True
            candidate = EntityStatDefinition(0, stat_key, entity_type=None, **fields)
        self._validate_variable_names(candidate, entity_type)

        if existing is not None and existing.persisted_fields() == candidate.persisted_fields():
            return existing.id
        if existing is not None:
            self.logger.info("Stat '%s.%s' definition changed", entity_type.code, stat_key)

        definition_id = await asyncio.to_thread(
            em.repository.upsert_stat_definition, em.server.id, entity_type.id, stat_key, **fields
        )
        # memory is modified here, in the event-loop thread (never from the worker thread)
        entity_type.add_or_modify_entity_stat(id=definition_id, stat_key=stat_key, **fields)
        if self._deferred:
            self._changed_while_deferred = True
        else:
            self._stats_changed()
        if fields["is_main"]:
            await self._only_main(entity_type, stat_key, keep_choice=from_pack)
        return definition_id

    def _stats_changed(self) -> None:
        # the candidate was validated against every other stat just before it was stored: the same set, so the
        # index is rebuilt without checking it all a second time
        self.rebuild_index(validate=False)
        self.entity_manager.server.period_manager.refresh_awards()      # an award may be waiting for this stat

    @contextmanager
    def deferred(self) -> Iterator[None]:
        """
        Register many stats (a pack, a plugin's bundle) and rebuild the event index and the awards ONCE, at the end.

        Each registration rebuilt both from every stat of every type: a pack of 150 stats was 150 of each, which
        was most of the time it took to apply. Every registration is still validated against every stat already
        stored, the ones of this pack included, so the set is as checked as before; only the index waits. An event
        processed meanwhile (the registrations await the database) reads the index as it was before the pack.
        """
        self._deferred += 1
        try:
            yield
        finally:
            self._deferred -= 1
            if self._deferred == 0 and self._changed_while_deferred:
                self._changed_while_deferred = False
                self._stats_changed()

    async def _only_main(self, entity_type: Any, stat_key: str, keep_choice: bool = False) -> None:
        """
        A type has ONE main stat, and it is the one the type is ranked by.

        Two of them was the mess: the players' `kills` flagged main while the ranking said skill, a "main" badge
        on one stat and "ranked by" on another. So the stat that becomes main takes it from the others, and the
        type's ranking choice (`data.main_stat`, the panel's "Ranked by") follows it when it named another one -
        but not a pack's (`keep_choice`), which may register the chosen stat after this one.
        """
        em = self.entity_manager
        for other in list(entity_type.stats.values()):
            if other.stat_key == stat_key or not other.is_main:
                continue
            fields = {**{key: getattr(other, key) for key in ("display_name", "description", "value_config",
                                                              "is_leaderboard", "is_hidden")}, "is_main": False}
            definition_id = await asyncio.to_thread(
                em.repository.upsert_stat_definition, em.server.id, entity_type.id, other.stat_key, **fields
            )
            entity_type.add_or_modify_entity_stat(id=definition_id, stat_key=other.stat_key, **fields)
        chosen = entity_type.main_stat_key
        if chosen and chosen != stat_key and not keep_choice:
            await em.register_entity_type(entity_type.code, entity_type.display_name,
                                          {**entity_type.data, "main_stat": stat_key})

    async def set_main_stat(self, entity_type: Any, stat_key: str) -> None:
        """The type's ranking was set to `stat_key` (the panel's "Ranked by"): it is its main stat from now on."""
        definition = entity_type.stats.get(stat_key)
        if definition is None or definition.is_derived or not definition.can_be_ranked:
            return
        if definition.is_main and definition.is_leaderboard and all(
                not other.is_main for other in entity_type.stats.values() if other is not definition):
            return
        await self.manage_stat_registry({"entity_type": entity_type.code, "stat_key": stat_key,
                                         **{**definition.persisted_fields(), "is_main": True}})

    async def edit_stat(self, entity_type_code: Any, stat_key: Any, patch: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """
        Change part of an existing stat definition (`edit` request): `patch` is a JSON Merge Patch over its stored
        fields, then the result is validated and saved like a `register`. Returns (id, the fields after the edit).
        """
        entity_type = self.entity_manager.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{entity_type_code}'")
        existing = entity_type.stats.get(stat_key)
        if existing is None:
            raise ValueError(f"Unknown stat '{entity_type.code}.{stat_key}' (use register to create it)")
        check_patch_keys(patch, EntityStatDefinition.UPDATABLE, "stat")
        merged = merge_patch(existing.persisted_fields(), patch)
        definition_id = await self.manage_stat_registry({"entity_type": entity_type.code, "stat_key": existing.stat_key, **merged})
        return definition_id, entity_type.stats[existing.stat_key].persisted_fields()

    # ----------------------------------------------------------------------------------
    # Entity values
    # ----------------------------------------------------------------------------------
    def populate_entity(self, entity: Entity, rows: list[dict[str, Any]]) -> None:
        """Attach the stored values (rows of pulsestats_stat_values) to a freshly loaded entity."""
        for row in rows:
            definition = entity.type.get_stat_by_id(row["stat_id"])
            if definition is None or definition.is_derived:
                continue  # stat was deleted, or the row belongs to another type
            raw = row.get(definition.stat_type.column)
            if raw is None:
                value = definition.initial_value
            else:
                try:
                    value = definition.stat_type.coerce(raw)
                except ValueError:
                    value = definition.initial_value
            entity.add_stat(definition, value, row.get("updated_at"))

    def read_value(self, entity: Entity, stat_key: str, config_context: Mapping[str, Any] | None = None) -> Any:
        """
        Value of a stat as a player would see it. Stored stats are returned as they are;
        a DERIVED stat (value_config.formula) is computed now, e.g.
            "formula": "stats.damage_total // config.css_zescape.human_damage_required"
        """
        definition = entity.type.stats.get(stat_key)
        if definition is None:
            return None
        if not definition.is_derived:
            return entity.get_stat_value(stat_key)
        context = entity.to_context()
        try:
            return definition.compute_formula({
                "this": context,
                "stats": context["stats"],
                "infos": context["infos"],
                "config": dict(config_context or {})
            })
        except ValueError as e:     # EvaluationError, or a result that does not fit the stat's type
            # A mistake in the formula is a definition that stays wrong until somebody fixes it, and the stat
            # is read on every profile and every listing, so log it once instead of on every read. The value
            # is the stat's `initial`: what it is worth before anything happened to it (see formula_value()).
            key = (stat_key, str(e))
            if key not in self._warned_formulas:
                if len(self._warned_formulas) > 5000:
                    self._warned_formulas.clear()
                self._warned_formulas.add(key)
                self.logger.warning("Formula of '%s' failed: %s", stat_key, e)
            return definition.initial_value

    # ----------------------------------------------------------------------------------
    # Event index
    # ----------------------------------------------------------------------------------
    def _validate_variable_names(
        self,
        candidate: EntityStatDefinition | None = None,
        candidate_type: Any | None = None,
    ) -> None:
        definitions = []
        for entity_type in self.entity_manager.entity_types.values():
            for definition in entity_type.stats.values():
                if (
                    candidate is not None
                    and entity_type is candidate_type
                    and definition.stat_key == candidate.stat_key
                ):
                    continue
                definitions.append(definition)
        if candidate is not None:
            definitions.append(candidate)

        variables_by_event: dict[str, set[str]] = {}
        for definition in definitions:
            if "this" in definition.value_resolver.notification:
                definition_type = definition.entity_type or candidate_type
                if definition_type is None or not definition_type.is_player:
                    raise ValueError(f"Notification recipient 'this' in stat '{definition.stat_key}' needs a player stat")
            for event_name, rules in definition.value_resolver.event_rules.items():
                names = variables_by_event.setdefault(event_name, set())
                for rule in rules:
                    event = self.entity_manager.server.event_manager.get_event_by_name(event_name)
                    if event is not None:
                        for name in rule.loop_variables():
                            if name in event.roles:
                                raise ValueError(f"Stat '{definition.stat_key}': the loop variable '{name}' would "
                                                 f"hide the role '{name}' of event '{event_name}'")
                        for recipient in rule.notification:
                            if recipient == "broadcast":
                                continue
                            # Allow "this" if this was a player entity.
                            if recipient == "this":
                                definition_type = definition.entity_type or candidate_type
                                if definition_type is None or not definition_type.is_player:
                                    raise ValueError(f"Notification recipient 'this' in stat '{definition.stat_key}' needs a player stat")
                                continue
                            role = event.roles.get(recipient)
                            if role is None or not role.entity_type.is_player:
                                raise ValueError(
                                    f"Notification recipient '{recipient}' in stat '{definition.stat_key}' "
                                    f"must be a player role of event '{event_name}' or 'broadcast'"
                                )
                    for name in rule.variables:
                        if name in names:
                            raise ValueError(f"Duplicate variable '{name}' in event '{event_name}'")
                        names.add(name)
                    for operation in rule.operations:
                        if operation.variable is None:
                            continue
                        if operation.variable in names:
                            raise ValueError(f"Duplicate variable '{operation.variable}' in event '{event_name}'")
                        names.add(operation.variable)

    def rebuild_index(self, validate: bool = True) -> None:
        index: dict[str, list[tuple[EntityStatDefinition, EventValueRule]]] = {}
        if validate:
            self._validate_variable_names()
        for entity_type in self.entity_manager.entity_types.values():
            for definition in entity_type.stats.values():
                for event_name, rules in definition.value_resolver.event_rules.items():
                    for rule in rules:   # one entry per rule block (a stat can react per role)
                        index.setdefault(event_name, []).append((definition, rule))
        self.event_index = index

    def rules_for_event(self, event_name: str) -> list[tuple[EntityStatDefinition, EventValueRule]]:
        return self.event_index.get(event_name, [])

    def has_notifications_for_event(self, event_name: str) -> bool:
        return any(rule.notification for _, rule in self.rules_for_event(event_name))

    def notification_events(self) -> list[str]:
        """The events `has_notifications_for_event` is true of, sorted."""
        return sorted(name for name, rules in self.event_index.items() if any(rule.notification for _, rule in rules))
