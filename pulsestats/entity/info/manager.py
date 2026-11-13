"""
entity/info/manager.py

Owns the INFO DEFINITIONS of one server. Infos are descriptive attributes (a weapon's slot, a map's
display name) as opposed to stats, which events change.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping, TYPE_CHECKING

from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.resolvers.ContextResolver import ContextResolver
from pulsestats.resolvers.Evaluator import EvaluationError
from pulsestats.utils.common import check_patch_keys, merge_patch, validate_data
from pulsestats.utils.common import now_ts

if TYPE_CHECKING:
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityManager import EntityManager


class EntityInfoManager:
    def __init__(self, entity_manager: EntityManager):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.entity_manager = entity_manager
        self.event_index: dict[str, list[tuple[EntityInfoDefinition, Any]]] = {}
        self._warned: set[tuple[str, str, str]] = set()

    def fetch_definitions(self) -> None:
        rows = self.entity_manager.repository.load_info_definitions(self.entity_manager.server.id)
        for row in rows:
            entity_type = self.entity_manager.get_entity_type(code=row["entity_type_code"])
            if entity_type is None:
                self.logger.warning("Info '%s' belongs to unknown entity type '%s'", row["info_key"], row["entity_type_code"])
                continue
            try:
                candidate = EntityInfoDefinition(
                    id=row["id"], info_key=row["info_key"], display_name=row["display_name"],
                    description=row["description"], value_type=row["value_type"],
                    default_value=row["default_value"], is_hidden=row["is_hidden"],
                    value_config=row.get("value_config"),
                )
                self._bind_value_entity_type(candidate)
                entity_type.add_or_modify_entity_info(
                    id=row["id"], info_key=row["info_key"], display_name=row["display_name"],
                    description=row["description"], value_type=row["value_type"],
                    default_value=row["default_value"], is_hidden=row["is_hidden"],
                    value_config=row.get("value_config"),
                )
                entity_type.infos[row["info_key"]].set_value_entity_type(candidate.value_entity_type)
            except ValueError as e:
                self.logger.error("Skipping invalid info definition '%s': %s", row["info_key"], e)
        self.rebuild_index()

    @staticmethod
    def normalize(data: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(data)
        if "entity_type" not in data and "entity_type_code" in data:
            data["entity_type"] = data.pop("entity_type_code")
        return data

    async def manage_info_registry(self, data: Mapping[str, Any]) -> int:
        data = self.normalize(data)
        data = dict(data)
        legacy_registration = "value_config" not in data
        if legacy_registration:
            if "value_type" not in data or "default_value" not in data:
                raise ValueError("Info needs 'value_config' or both 'value_type' and 'default_value'")
            data["value_config"] = {"type": data["value_type"], "initial": data["default_value"]}
        value_config = data["value_config"]
        if not isinstance(value_config, Mapping) or "type" not in value_config or "initial" not in value_config:
            raise ValueError("value_config must be an object with 'type' and 'initial' keys")
        data["value_type"], data["default_value"] = value_config["type"], value_config["initial"]
        validate_data(EntityInfoDefinition.FIELDS, data)

        em = self.entity_manager
        entity_type = em.get_entity_type(code=data["entity_type"])
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{data['entity_type']}', register it first")

        info_key = data["info_key"]
        existing = entity_type.infos.get(info_key)
        if legacy_registration and existing is not None:
            # type + default carry no rules: a plugin registering them on every connect must not erase the stored ones
            value_config = {**existing.value_config, **value_config}
        fields = {
            "display_name": data["display_name"],
            "description": data.get("description"),
            "value_type": data["value_type"],
            "default_value": data["default_value"],
            "value_config": dict(value_config),
            "is_hidden": data.get("is_hidden", False),
        }

        candidate = EntityInfoDefinition(0, info_key, entity_type=None, **fields)
        self._bind_value_entity_type(candidate)
        if existing is not None and existing.persisted_fields() == candidate.persisted_fields():
            return existing.id

        definition_id = await asyncio.to_thread(
            em.repository.upsert_info_definition, em.server.id, entity_type.id, info_key,
            fields["display_name"], fields["description"], candidate.value_type_str,
            candidate.default_value, fields["is_hidden"], candidate.value_config,
        )
        entity_type.add_or_modify_entity_info(id=definition_id, info_key=info_key, **fields)
        entity_type.infos[info_key].set_value_entity_type(candidate.value_entity_type)
        self.rebuild_index()
        return definition_id

    def _bind_value_entity_type(self, definition: EntityInfoDefinition) -> None:
        code = definition.value_entity_type_code
        if code is None:
            return
        entity_type = self.entity_manager.get_entity_type(code=code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{code}' referenced by info value type")
        definition.set_value_entity_type(entity_type)

    async def edit_info(self, entity_type_code: Any, info_key: Any, patch: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """Same as EntityStatManager.edit_stat() for an info definition."""
        entity_type = self.entity_manager.get_entity_type(code=entity_type_code)
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{entity_type_code}'")
        existing = entity_type.infos.get(info_key)
        if existing is None:
            raise ValueError(f"Unknown info '{entity_type.code}.{info_key}' (use register to create it)")
        check_patch_keys(patch, EntityInfoDefinition.UPDATABLE, "info")
        merged = merge_patch(existing.persisted_fields(), patch)
        if "value_config" in patch:
            config = merged.get("value_config")
            if not isinstance(config, Mapping) or "type" not in config or "initial" not in config:
                raise ValueError("value_config must be an object with 'type' and 'initial' keys")
            merged["value_type"], merged["default_value"] = config["type"], config["initial"]
        elif "value_type" in patch or "default_value" in patch:
            if "value_type" not in merged or "default_value" not in merged:
                raise ValueError("value_type and default_value cannot be removed from an info")
            merged["value_config"] = {**existing.value_config, "type": merged["value_type"], "initial": merged["default_value"]}
        definition_id = await self.manage_info_registry({"entity_type": entity_type.code, "info_key": existing.info_key, **merged})
        return definition_id, entity_type.infos[existing.info_key].persisted_fields()

    def rebuild_index(self) -> None:
        index: dict[str, list[tuple[EntityInfoDefinition, Any]]] = {}
        for entity_type in self.entity_manager.entity_types.values():
            for definition in entity_type.infos.values():
                for event_name, rules in definition.value_resolver.event_rules.items():
                    index.setdefault(event_name, []).extend((definition, rule) for rule in rules)
        self.event_index = index

    def rules_for_event(self, event_name: str) -> list[tuple[EntityInfoDefinition, Any]]:
        return self.event_index.get(event_name, [])

    async def apply_event_rules(self, event: Any, payload: Mapping[str, Any], participants: Mapping[str, Entity]) -> None:
        rules = self.rules_for_event(event.event_name)
        if not rules:
            return

        # Same contract as EventManager._apply_rules(): every rule reads the values from before the event, then
        # they are applied. The blocks of one event share their variables.
        resolver = ContextResolver({"now": now_ts()})
        resolver.add_object("event", {"name": event.event_name, **payload})
        for key, participant in participants.items():
            resolver.add_object(key, participant)
        resolver.add_object("server", self.entity_manager.server)
        resolver.add_object("config", self.entity_manager.server.config.to_context())
        context = {**resolver.build(), "variables": {}}

        pending: list[tuple[Entity, EntityInfoDefinition, Any, Any]] = []
        for definition, rule in rules:
            if rule.role == "this":
                if not definition.entity_type.is_player:
                    self._warn_once(event.event_name, definition.info_key, "role 'this' only works for player infos")
                    continue
                targets = self.entity_manager.server.event_manager.player_targets(event)
                if targets is None:
                    self._warn_once(event.event_name, definition.info_key,
                                    f"role 'this' cannot be used on event '{event.event_name}' (it has a player role)")
                    continue
            else:
                try:
                    role_key = rule.role or event.infer_role(definition.entity_type)
                except ValueError as e:
                    self._warn_once(event.event_name, definition.info_key, str(e))
                    continue
                if role_key is None:
                    continue  # event has no participant of this info's entity type
                role = event.roles.get(role_key)
                if role is None or role.entity_type is not definition.entity_type:
                    self._warn_once(event.event_name, definition.info_key, f"invalid role '{role_key}'")
                    continue
                entity = participants.get(role_key)
                targets = [entity] if entity is not None else []

            for entity in targets:
                rule_context = {**context, "this": entity.to_context()}
                if rule.role == "this":
                    # one variables scope per player, otherwise the 2nd player fails with "Duplicate variable"
                    rule_context["variables"] = dict(context["variables"])
                try:
                    operations = definition.value_resolver.evaluate_rule(rule, rule_context)
                except (ValueError, EvaluationError, TypeError, ArithmeticError) as e:
                    self._warn_once(event.event_name, definition.info_key, str(e))
                    continue
                pending.extend((entity, definition, operation, operand) for operation, operand in operations)

        for entity, definition, operation, operand in pending:
            try:
                old = entity.get_info_value(definition.info_key)
                value = definition.handle_operation(operation, old, operand)
                value = await self.entity_manager.check_info_value(definition, value)
                if value != old and entity.set_info_value(definition.info_key, value):
                    self.entity_manager.server.period_manager.count_info_change(entity, definition.info_key, old, value)
            except (ValueError, TypeError, ArithmeticError) as e:
                self._warn_once(event.event_name, definition.info_key, str(e))

    def _warn_once(self, event_name: str, info_key: str, message: str) -> None:
        key = (event_name, info_key, message)
        if key in self._warned:
            return
        if len(self._warned) > 5000:
            self._warned.clear()
        self._warned.add(key)
        self.logger.warning("Info '%s' on event '%s': %s", info_key, event_name, message)

    def populate_entity(self, entity: Entity, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            definition = entity.type.get_info_by_id(row["info_id"])
            if definition is None:
                continue
            value = row["info_value"]
            if not definition.check_value(value):
                try:
                    value = definition.value_type.coerce(value)
                except ValueError:
                    value = definition.default_value
            entity.add_info(definition, value)
