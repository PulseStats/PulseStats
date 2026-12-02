"""
entity/stat/manager.py

Owns the STAT DEFINITIONS of one server and the "which stat reacts to which event" index.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping, TYPE_CHECKING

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

    async def manage_stat_registry(self, data: Mapping[str, Any]) -> int:
        """Create or update a stat definition. Returns its database id. Raises ValueError if invalid."""
        data = self.normalize(data)
        validate_data(EntityStatDefinition.FIELDS, data)

        em = self.entity_manager
        entity_type = em.get_entity_type(code=data["entity_type"])
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{data['entity_type']}', register it first")

        stat_key = data["stat_key"]
        fields = {
            "display_name": data["display_name"],
            "description": data.get("description"),
            "value_config": data["value_config"],
            "is_main": data.get("is_main", False),
            "is_leaderboard": data.get("is_leaderboard", False),
            "is_hidden": data.get("is_hidden", False),
        }

        candidate = EntityStatDefinition(0, stat_key, entity_type=None, **fields)
        self._validate_variable_names(candidate, entity_type)

        existing = entity_type.stats.get(stat_key)
        if existing is not None and existing.persisted_fields() == candidate.persisted_fields():
            return existing.id
        if existing is not None:
            self.logger.info("Stat '%s.%s' definition changed", entity_type.code, stat_key)

        definition_id = await asyncio.to_thread(
            em.repository.upsert_stat_definition, em.server.id, entity_type.id, stat_key, **fields
        )
        # memory is modified here, in the event-loop thread (never from the worker thread)
        entity_type.add_or_modify_entity_stat(id=definition_id, stat_key=stat_key, **fields)
        self.rebuild_index()
        em.server.period_manager.refresh_awards()       # an award may be waiting for this stat
        return definition_id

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

    def rebuild_index(self) -> None:
        index: dict[str, list[tuple[EntityStatDefinition, EventValueRule]]] = {}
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
