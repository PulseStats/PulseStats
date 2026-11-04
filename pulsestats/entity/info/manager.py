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
from pulsestats.utils.common import check_patch_keys, merge_patch, validate_data

if TYPE_CHECKING:
    from pulsestats.entity.Entity import Entity
    from pulsestats.entity.EntityManager import EntityManager


class EntityInfoManager:
    def __init__(self, entity_manager: EntityManager):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.entity_manager = entity_manager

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
                )
                self._bind_value_entity_type(candidate)
                entity_type.add_or_modify_entity_info(
                    id=row["id"], info_key=row["info_key"], display_name=row["display_name"],
                    description=row["description"], value_type=row["value_type"],
                    default_value=row["default_value"], is_hidden=row["is_hidden"],
                )
                entity_type.infos[row["info_key"]].set_value_entity_type(candidate.value_entity_type)
            except ValueError as e:
                self.logger.error("Skipping invalid info definition '%s': %s", row["info_key"], e)

    @staticmethod
    def normalize(data: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(data)
        if "entity_type" not in data and "entity_type_code" in data:
            data["entity_type"] = data.pop("entity_type_code")
        return data

    async def manage_info_registry(self, data: Mapping[str, Any]) -> int:
        data = self.normalize(data)
        validate_data(EntityInfoDefinition.FIELDS, data)

        em = self.entity_manager
        entity_type = em.get_entity_type(code=data["entity_type"])
        if entity_type is None:
            raise ValueError(f"Unknown entity type '{data['entity_type']}', register it first")

        info_key = data["info_key"]
        fields = {
            "display_name": data["display_name"],
            "description": data.get("description"),
            "value_type": data["value_type"],
            "default_value": data["default_value"],
            "is_hidden": data.get("is_hidden", False),
        }

        candidate = EntityInfoDefinition(0, info_key, entity_type=None, **fields)
        self._bind_value_entity_type(candidate)
        existing = entity_type.infos.get(info_key)
        if existing is not None and existing.persisted_fields() == candidate.persisted_fields():
            return existing.id

        definition_id = await asyncio.to_thread(
            em.repository.upsert_info_definition, em.server.id, entity_type.id, info_key,
            fields["display_name"], fields["description"], candidate.value_type_str,
            candidate.default_value, fields["is_hidden"],
        )
        entity_type.add_or_modify_entity_info(id=definition_id, info_key=info_key, **fields)
        entity_type.infos[info_key].set_value_entity_type(candidate.value_entity_type)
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
        definition_id = await self.manage_info_registry({"entity_type": entity_type.code, "info_key": existing.info_key, **merged})
        return definition_id, entity_type.infos[existing.info_key].persisted_fields()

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

    def get_info_value(self, entity: Entity, info_key: str) -> Any:
        definition = entity.type.infos.get(info_key)
        if definition is None:
            raise ValueError(f"Unknown info '{entity.type.code}.{info_key}'")
        return entity.get_info_value(info_key)
