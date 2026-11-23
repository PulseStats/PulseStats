"""
api/web/packs.py

Loading a game pack from `games/` into one server, for `POST .../apply-pack` (issue #170).

A pack file is the same bundle a game plugin registers on connect, plus the parts a plugin does not send:
period types, award definitions and the entities the game always has (its weapons, its hit groups). The daemon
already has a registrar for each of those - `Server.apply_schema_bundle` for the schema,
`PeriodManager.apply_period_type` / `apply_award_definition` for the windows and the trophies - and the panel's
own editors go through exactly the same calls. This module is the glue, so the endpoint stays a few lines and
nothing here invents a second way to write a definition.

Everything REGISTERS: an existing definition is updated, a missing one is added, nothing is deleted. Applying a
pack twice does what applying it once did.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pulsestats.api.web.schemas import AwardDefinitionBody, PeriodTypeBody
from pulsestats.period.PeriodManager import award_config, parse_award_config

logger = logging.getLogger(__name__)

# the repository's own games/ folder: api/web/packs.py -> api/web -> api -> pulsestats -> the root
PACKS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "games"
MAX_PACK_BYTES = 8 * 1024 * 1024


def available() -> list[dict[str, Any]]:
    """Every pack file in `games/`, with the game it declares, so the panel can name them."""
    if not PACKS_DIR.is_dir():
        return []
    items = []
    for path in sorted(PACKS_DIR.glob("*.json")):
        entry: dict[str, Any] = {"pack": path.name, "bytes": path.stat().st_size,
                                 "game": None, "display_name": None}
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
            game = bundle.get("game") if isinstance(bundle, dict) else None
            if isinstance(game, dict):
                entry["game"] = game.get("code")
                entry["display_name"] = game.get("display_name")
            entry["counts"] = {key: len(bundle.get(key) or []) for key in
                               ("entity_types", "infos", "stats", "events", "entities",
                                "period_types", "awards")}
        except (OSError, ValueError) as e:
            entry["error"] = str(e)                   # a broken file is listed as broken, not hidden
        items.append(entry)
    return items


def load(name: str) -> dict[str, Any]:
    """
    One pack by file name. `FileNotFoundError` when there is no such pack, `ValueError` when it is not a pack.

    The name is reduced to a bare file name and looked up only inside `games/`, so nothing a caller sends can
    read a file somewhere else on the machine.
    """
    safe = Path(str(name)).name
    if not safe.endswith(".json"):
        raise ValueError("a pack is a .json file from games/")
    path = PACKS_DIR / safe
    if not path.is_file():
        raise FileNotFoundError(safe)
    if path.stat().st_size > MAX_PACK_BYTES:
        raise ValueError(f"{safe} is larger than {MAX_PACK_BYTES // 1024 // 1024} MB")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(bundle, dict):
        raise ValueError(f"{safe} is not an object")
    return bundle


async def apply_rest(context: Any, repository: Any, server: Any,
                     bundle: dict[str, Any]) -> tuple[dict[str, int], list[str]]:
    """
    The parts `Server.apply_schema_bundle` does not cover: period types, awards, and the pack's own entities.

    Each one goes through the SAME path the panel's own editor uses - the request body model for validation,
    then the repository to store it, then the manager to apply it to the running server. That matters twice
    over: `PeriodManager.apply_period_type` / `apply_award_definition` only update the daemon's memory, so a
    pack applied without the repository call would be gone at the next restart; and the body models are where
    a pack's typo is caught, rather than `PeriodType(**row)` raising TypeError on an unexpected key.

    Order matters the same way it does there - a period type before the awards that name its kind, and the
    types (registered by then) before the entities that belong to them. One bad item is reported and the rest
    still go in: a pack half-applied with a list of what failed is more useful than nothing applied and one
    message.
    """
    counts: dict[str, int] = {"period_types": 0, "awards": 0, "entities": 0}
    errors: list[str] = []

    for row in bundle.get("period_types") or []:
        try:
            fields = PeriodTypeBody(**dict(row)).model_dump()
            await context.run(repository.save_period_type, server.id, fields)
            server.period_manager.apply_period_type(fields)
            counts["period_types"] += 1
        except Exception as e:                      # noqa: BLE001 - a pack entry may fail any number of ways
            errors.append(f"period_types[{_label(row, 'kind')}]: {_message(e)}")

    for row in bundle.get("awards") or []:
        try:
            await _apply_award(context, repository, server, dict(row))
            counts["awards"] += 1
        except Exception as e:                      # noqa: BLE001
            errors.append(f"awards[{_label(row, 'award_key')}]: {_message(e)}")

    for row in bundle.get("entities") or []:
        try:
            counts["entities"] += 1 if await _apply_entity(server.entity_manager, row) else 0
        except Exception as e:                      # noqa: BLE001
            errors.append(f"entities[{_label(row, 'target_name')}]: {_message(e)}")

    return counts, errors


async def _apply_award(context: Any, repository: Any, server: Any, row: dict[str, Any]) -> None:
    """One award definition, stored and applied the way routes/periods.py `_save_award` does it."""
    body = AwardDefinitionBody(**row)
    if body.period_kind not in server.period_manager.types:
        raise ValueError(f"no '{body.period_kind}' period to give it")
    entity_type = server.entity_manager.get_entity_type(code=body.entity_type)
    if entity_type is None:
        raise ValueError(f"unknown entity type '{body.entity_type}'")
    fields = {
        "period_kind": body.period_kind, "award_key": body.award_key, "display_name": body.display_name,
        "description": body.description, "entity_type_code": entity_type.code,
        "value_expression": body.value_expression, "value_config": body.value_config,
        "image": (body.image or "").strip() or None, "sort_order": body.sort_order,
        "min_value": float(body.min_value), "top_n": int(body.top_n),
        "scope_target": body.scope_target, "is_active": body.is_active,
    }
    # a value that cannot be parsed at all will never become valid; one that names a stat nothing has
    # registered yet is the normal state of a pack whose plugin has not connected, and is stored
    parse_award_config(award_config(fields))
    await context.run(repository.save_award_definition, server.id, entity_type.id, fields)
    server.period_manager.apply_award_definition(fields)


async def _apply_entity(entity_manager: Any, row: Any) -> bool:
    """
    One of the pack's named entities (a weapon, a hit group): created if missing, and its `data` filled in
    where it is missing if it is already there.

    Its STATS are never touched - those are what the server has played for - and a key the entity already has
    keeps its value, so a picture somebody set by hand in the panel survives the pack being applied again.
    """
    if not isinstance(row, dict):
        raise ValueError("an entity must be an object")
    code, target_name = row.get("entity_type"), row.get("target_name")
    entity_type = entity_manager.get_entity_type(code=code)
    if entity_type is None:
        raise ValueError(f"unknown entity type '{code}'")
    if not isinstance(target_name, str) or not target_name:
        raise ValueError("an entity needs a target_name")

    data = dict(row.get("data") or {})
    if row.get("display_name"):
        data.setdefault("display_name", row["display_name"])
    entity = await entity_manager.get_or_create_entity(entity_type, target_name)
    if entity is None:
        raise ValueError("could not be created")
    if data:
        merged = {**data, **entity.data}      # the entity's own values win: the pack fills in, it does not wipe
        if merged != entity.data:
            entity.data = merged
            entity_manager.mark_dirty(entity)
    return True


def _label(row: Any, key: str) -> str:
    return str(row.get(key, "?")) if isinstance(row, dict) else "?"


def _message(error: Exception) -> str:
    """A pydantic ValidationError prints its whole model; a pack's error list wants one line per item."""
    text = str(error).strip().splitlines()
    return text[0] if text else error.__class__.__name__
