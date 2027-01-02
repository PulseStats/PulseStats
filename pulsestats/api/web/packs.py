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

Two folders, one list of packs: the ones that ship with the code (`games/`, `PACKS_DIR`) and the ones written from the
panel (`CUSTOM_PACKS_DIR`). The shipped folder belongs to the code that runs, so it is replaced by every image, every
`git pull` and every update from the website (which runs from `updates/<version>/`): nothing is ever written there.
Every write goes to the custom folder, a volume in Docker, and a custom pack with the name of a shipped one is the
one that counts (saving a shipped pack writes its custom copy; deleting that copy brings the shipped one back).

And the files themselves, from the panel (#293): one read (`read_file`), a new one (`create`, blank, built on another
one, or given whole), a copy (`copy` / an `extends` child of it), a save (`save`), a delete (`delete`), and a pack made
out of what a running server has (`generate`). Every write goes through `_write`, which refuses a file that is not a
pack (not an object, an `extends` that does not resolve) and answers what the defaults import would say about it.
"""
from __future__ import annotations

import asyncio
import copy
import importlib.util
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from pulsestats.api.web.schemas import AwardDefinitionBody, PeriodTypeBody
from pulsestats.updater import origin_root
from pulsestats.period.PeriodManager import award_config, parse_award_config
from pulsestats.Constants import PLAYER_ENTITY_TYPE, SERVER_ENTITY_TYPE
from pulsestats.entity.EntityType import PACK_DEFAULTS
from pulsestats.entity.links import parse_links
from pulsestats.resolvers.Evaluator import check_config_branches, ternary_to_branches
from pulsestats.server.ServerConfig import NOTIFICATION, clean_formula, kind_of, pack_meta
from pulsestats.utils.packfile import EXTENDS, PackInheritanceError, read_pack, resolve

logger = logging.getLogger(__name__)

# the repository's own games/ folder: api/web/packs.py -> api/web -> api -> pulsestats -> the root
PACKS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "games"
# the packs made from the panel: next to the installation, not in the code tree (origin_root() is the installation
# also when an update from the website runs the code from updates/<version>/), /app/packs in Docker (a volume)
CUSTOM_PACKS_DIR = Path(os.environ.get("PULSESTATS_PACKS_DIR") or origin_root() / "packs")
MAX_PACK_BYTES = 8 * 1024 * 1024


def _folders() -> tuple[Path, ...]:
    """Where a pack is looked up, the custom one first."""
    return CUSTOM_PACKS_DIR, PACKS_DIR


def _find(name: str) -> Path | None:
    """The file a pack name stands for (a bare file name): the custom one, else the shipped one, else None."""
    for folder in _folders():
        if (folder / name).is_file():
            return folder / name
    return None


def exists(name: str) -> bool:
    return _find(pack_name(name)) is not None


def available() -> list[dict[str, Any]]:
    """Every pack file, shipped and custom, with the game it declares, so the panel can name them."""
    names = sorted({path.name for folder in _folders() if folder.is_dir() for path in folder.glob("*.json")})
    items = []
    for name in names:
        path = _find(name)
        if path is None:                          # gone between the listing and now
            continue
        entry: dict[str, Any] = {"pack": path.name, "bytes": path.stat().st_size,
                                 "game": None, "display_name": _title_of(path.stem), "description": None,
                                 # custom: written from the panel (it can be deleted); shipped: comes with the code
                                 "custom": (CUSTOM_PACKS_DIR / name).is_file(),
                                 "shipped": (PACKS_DIR / name).is_file()}
        try:
            bundle = read_pack(path, folders=_folders())  # a pack that extends another one is counted resolved (#291)
            # a pack file is a bundle, not a game record: the ones that ship here carry no `game` key at all,
            # so the file name is the name, and a pack that does name a game says so as well
            game = bundle.get("game")
            if isinstance(game, dict):
                entry["game"] = game.get("code")
                entry["display_name"] = game.get("display_name") or entry["display_name"]
            elif isinstance(game, str):
                entry["game"] = game
            comment = bundle.get("_comment")
            if isinstance(comment, str):
                entry["description"] = comment
            entry["counts"] = {key: len(bundle.get(key) or []) for key in
                               ("entity_types", "infos", "stats", "events", "entities",
                                "period_types", "awards")}
            entry["counts"]["server_config"] = len(bundle.get("server_config") or {})
            entry["extends"] = _raw_extends(path)
        except (OSError, ValueError) as e:
            entry["error"] = str(e)                   # a broken file is listed as broken, not hidden
            entry["extends"] = _raw_extends(path)
        items.append(entry)
    children: dict[str, list[str]] = {}
    for entry in items:
        if entry.get("extends"):
            children.setdefault(entry["extends"], []).append(entry["pack"])
    for entry in items:
        entry["extended_by"] = children.get(entry["pack"], [])
    return items


def _raw_extends(path: Path) -> str | None:
    """The `extends` a file itself names (not resolved): what the panel shows as its parent."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    parent = raw.get(EXTENDS) if isinstance(raw, dict) else None
    return Path(parent).name if isinstance(parent, str) and parent else None


def _title_of(stem: str) -> str:
    """`css_ze` -> "Css ze": a name for the picker when the file does not carry one."""
    return stem.replace("_", " ").replace("-", " ").strip().capitalize() or stem


def load(name: str) -> dict[str, Any]:
    """
    One pack by file name, with or without its `.json`. `FileNotFoundError` when there is no such pack, `ValueError` when it is not a pack.

    The name is reduced to a bare file name and looked up only inside the two pack folders, so nothing a caller sends
    can read a file somewhere else on the machine.
    """
    safe = Path(str(name)).name
    # the bare name, the way the pack picker and GET .../packs show it, is the same file: "css_default"
    if safe and "." not in safe:
        safe += ".json"
    if not safe.endswith(".json"):
        raise ValueError("a pack is a .json file")
    path = _find(safe)
    if path is None:
        raise FileNotFoundError(safe)
    if path.stat().st_size > MAX_PACK_BYTES:
        raise ValueError(f"{safe} is larger than {MAX_PACK_BYTES // 1024 // 1024} MB")
    return read_pack(path, folders=_folders())        # its `extends` resolved (#291); ValueError when broken


# ---- the files (#293) ---------------------------------------------------------------------------------------------
# a file name a pack may be written under: no folder, no dot first (no hidden file), and .json
_PACK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}\.json")


class PackExists(ValueError):
    """There is already a pack under that name (a create or a copy never overwrites one)."""


class PackInUse(ValueError):
    """Other packs extend this one: deleting it would break them."""


class PackShipped(ValueError):
    """A pack that ships with the code: it is not the panel's to delete (it would come back with the next update)."""


def pack_name(name: Any) -> str:
    """`css_ze` or `css_ze.json` -> "css_ze.json"; ValueError for anything that is not a plain file name."""
    text = str(name or "").strip()
    if text and not text.endswith(".json"):
        text += ".json"
    if not _PACK_NAME.fullmatch(text) or ".." in text:
        raise ValueError("a pack name is letters, digits, '_', '-' and '.', like my_pack.json")
    return text


def read_file(name: str, resolved: bool = False) -> dict[str, Any]:
    """The file as it is written (its own `extends` / `remove`), or with `resolved` the whole pack it stands for."""
    name = pack_name(name)
    path = _find(name)
    if path is None:
        raise FileNotFoundError(name)
    if path.stat().st_size > MAX_PACK_BYTES:
        raise ValueError(f"{path.name} is larger than {MAX_PACK_BYTES // 1024 // 1024} MB")
    if resolved:
        return read_pack(path, folders=_folders())
    content = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(content, dict):
        raise ValueError(f"{path.name} is not an object")
    return content


def _resolve_unsaved(name: str, content: dict[str, Any]) -> dict[str, Any]:
    """The pack `content` would stand for under `name`, read before anything is written."""
    name = pack_name(name)
    # both files the name can stand for: a parent that comes back to either is a circle once this one is written
    own = tuple((folder / name).resolve() for folder in _folders())

    def load_parent(parent: str) -> dict[str, Any]:
        if Path(parent).name == name:
            raise PackInheritanceError(f"{name} cannot extend itself")
        path = _find(Path(parent).name)
        if path is None:
            raise PackInheritanceError(f"{name} extends {parent}, which is not a pack")
        return read_pack(path, _seen=own, folders=_folders())

    return resolve(content, load_parent)


def problems_of(bundle: dict[str, Any]) -> list[str] | None:
    """
    What `tools/import_pack_to_defaults.py --dry-run` says about a resolved pack: the daemon's own checks of every
    definition, expression and reference. None when the tool is not there to ask (a deployment without tools/).

    They are reported, not enforced: a pack being written from the panel is unfinished most of the time it exists,
    and a save that refused every half-written rule could never get it finished.
    """
    validate = _validator()
    if validate is None:
        return None
    try:
        # a copy: the checks build the daemon's definitions out of the items, and those fill in their defaults
        return list(validate(copy.deepcopy(bundle)))
    except Exception as e:                            # noqa: BLE001 - a crash of the checker is a finding too
        return [f"the check failed: {e}"]


_VALIDATOR: Any = None


def _validator() -> Any:
    global _VALIDATOR
    if _VALIDATOR is None:
        tool = PACKS_DIR.parent / "tools" / "import_pack_to_defaults.py"
        if not tool.is_file():
            tool = Path(__file__).resolve().parent.parent.parent.parent / "tools" / "import_pack_to_defaults.py"
        if not tool.is_file():
            return None
        spec = importlib.util.spec_from_file_location("pulsestats_pack_validator", tool)
        module = importlib.util.module_from_spec(spec)              # type: ignore[arg-type]
        spec.loader.exec_module(module)                             # type: ignore[union-attr]
        _VALIDATOR = module.validate_pack
    return _VALIDATOR


def _write(name: str, content: Any, *, must_exist: bool | None) -> dict[str, Any]:
    """
    Write one pack file. `must_exist`: True for a save (404 when there is nothing to save over), False for a create or
    a copy (never over another pack), None for either.

    The content must be an object whose `extends` resolves: that is what makes it a pack every reader can open, and
    a file that is not would break the picker, *Load a pack*, the import and every pack built on it. It is written to
    a temporary file and moved into place, so a reader never sees half of it. The packs that extend it are read
    again afterwards: a change here that breaks one of them is said, by name.

    It is always written to the custom folder, a shipped pack included: that copy is the one that counts from then on.
    """
    name = pack_name(name)
    path = CUSTOM_PACKS_DIR / name
    if must_exist is True and _find(name) is None:
        raise FileNotFoundError(name)
    if must_exist is False and (path.exists() or _find(name) is not None):
        raise PackExists(f"there is already a pack called {name}")
    if not isinstance(content, dict):
        raise ValueError("a pack is a JSON object")
    text = json.dumps(content, indent=4, ensure_ascii=False) + "\n"
    if len(text.encode("utf-8")) > MAX_PACK_BYTES:
        raise ValueError(f"a pack is at most {MAX_PACK_BYTES // 1024 // 1024} MB")
    bundle = _resolve_unsaved(name, content)

    CUSTOM_PACKS_DIR.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".pack-", suffix=".tmp", dir=CUSTOM_PACKS_DIR)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    broken = []
    for entry in available():
        if entry.get("extends") == name and entry.get("error"):
            broken.append(f"{entry['pack']} (it extends {name}): {entry['error']}")
    return {"pack": name, "problems": problems_of(bundle), "broken_children": broken,
            "counts": counts_of(bundle)}


def counts_of(bundle: dict[str, Any]) -> dict[str, int]:
    counts = {key: len(bundle.get(key) or []) for key in
              ("entity_types", "infos", "stats", "events", "entities", "period_types", "awards")}
    counts["server_config"] = len(bundle.get("server_config") or {})
    return counts


def blank(description: str | None = None, extends: str | None = None) -> dict[str, Any]:
    """A new pack: every section there and empty, or only what a child adds when it `extends` another one."""
    content: dict[str, Any] = {}
    if description:
        content["_comment"] = description
    if extends:
        parent = pack_name(extends)
        if _find(parent) is None:
            raise FileNotFoundError(parent)
        content[EXTENDS] = parent
        return content
    for key in ("entity_types", "infos", "events", "stats", "period_types", "awards", "entities"):
        content[key] = []
    content["server_config"] = {}
    return content


def create(name: str, content: dict[str, Any] | None = None, description: str | None = None,
           extends: str | None = None) -> dict[str, Any]:
    """A new pack file: `content` as it is given (an upload, a generated pack), or a blank one."""
    if content is None:
        content = blank(description, extends)
    return _write(name, content, must_exist=False)


def save(name: str, content: dict[str, Any]) -> dict[str, Any]:
    """An existing pack, replaced by `content`."""
    return _write(name, content, must_exist=True)


def duplicate(source: str, name: str, mode: str = "copy") -> dict[str, Any]:
    """
    `source` under a new name. "copy": the same file, its own `extends` included, to be changed apart from it.
    "extend": a child of it that changes nothing yet, so it follows every later change of `source` and only says
    what it does differently (#291) - usually what a copy was wanted for.
    """
    content = read_file(source)
    if mode == "extend":
        content = {"_comment": f"Built on {pack_name(source)}: only what differs from it is written here.",
                   EXTENDS: pack_name(source)}
    elif mode != "copy":
        raise ValueError("mode is 'copy' or 'extend'")
    return _write(name, content, must_exist=False)


def delete(name: str) -> None:
    """
    Delete a custom pack file. One that other packs extend is refused (PackInUse): they would stop resolving. A
    shipped pack is refused (PackShipped); the custom copy of one can go, and the shipped one counts again.
    """
    name = pack_name(name)
    path = CUSTOM_PACKS_DIR / name
    if not path.is_file():
        if (PACKS_DIR / name).is_file():
            raise PackShipped(f"{name} ships with PulseStats: it cannot be deleted, it would come back with the next "
                              "update")
        raise FileNotFoundError(name)
    # the packs built on the custom copy of a shipped pack are built on the shipped one again: they still resolve
    # (unless they remove something only the copy had, which the next listing shows as broken)
    children = [] if (PACKS_DIR / name).is_file() else \
        [entry["pack"] for entry in available() if entry.get("extends") == name]
    if children:
        raise PackInUse(f"{', '.join(children)} extend{'s' if len(children) == 1 else ''} {name}: "
                        f"change or delete {'it' if len(children) == 1 else 'them'} first")
    path.unlink()


# ---- a pack out of a running server (#293) ---------------------------------------------------------------------
# a type with thousands of entities (every map ever played) is not a pack's business past this many
MAX_GENERATED_ENTITIES = 1000


def default_entity_types(server: Any) -> list[str]:
    """
    The types whose entities a generated pack carries unless told otherwise: the ones that do not auto-create.

    Their entities exist only because somebody declared them (a pack's hit groups, a boss), so a pack without them
    could never make them again. The others are made by the events themselves - a weapon the first time it kills -
    and carrying every one a server has met would make a pack of somebody's history rather than of a game.
    """
    return [entity_type.code for entity_type in server.entity_manager.entity_types.values()
            if entity_type.code not in (PLAYER_ENTITY_TYPE, SERVER_ENTITY_TYPE) and not entity_type.auto_create]


def _pack_type_data(entity_type: Any) -> dict[str, Any]:
    """
    A type's `data` as a pack writes it: the order of its pages' tiles is one `overview_tiles` there - the admin's
    choice when there is one, else the pack's (`pack_overview_tiles`, see EntityManager.manage_entity_type_registry) -
    and so are the columns of its ranking tables and the stat it is ranked by.
    """
    data = dict(entity_type.data)
    for key in PACK_DEFAULTS:
        pack_value = data.pop(f"pack_{key}", None)
        if data.get(key) is None and pack_value is not None:
            data[key] = pack_value
    # the sections are the pack's with the admin's laid over them: the pack written is what the panel shows
    data["sections"] = {section["key"]: {"name": section["name"], "order": section["order"]}
                        for section in entity_type.sections}
    return data


async def generate(context: Any, repository: Any, server: Any, entity_types: list[str] | None = None,
                   description: str | None = None) -> dict[str, Any]:
    """
    Everything a server has, as a pack: what *Load a pack* would need to make another server the same.

    Its entity types, infos, stats and events (the built-in events are the daemon's own and left out), its period
    types and awards, the entities of `entity_types` (`default_entity_types` when None; never players or the server
    itself) with their pictures, names and stored infos - never their stats, which are what this server played - and
    the config its rules read: the game's defaults with this server's own overrides on top. The daemon's own
    settings (`ServerConfig_Default.*`) are a deployment's, not a game's, and stay out.

    Every value that is a default anyway is left out, so the file reads like one somebody wrote.
    """
    em = server.entity_manager
    types = sorted(em.entity_types.values(),
                   key=lambda t: (0 if t.code == PLAYER_ENTITY_TYPE else 1 if t.code == SERVER_ENTITY_TYPE else 2,
                                  t.code))
    pack: dict[str, Any] = {}
    if description:
        pack["_comment"] = description
    pack["entity_types"] = [_compact({"code": t.code, "display_name": t.display_name, "data": _pack_type_data(t)})
                            for t in types]
    pack["infos"] = [
        _compact({"entity_type": t.code, "info_key": d.info_key, "display_name": d.display_name,
                  "description": d.description, "is_hidden": d.is_hidden or None,
                  "value_config": d.value_config})
        for t in types for d in t.infos.values()
    ]
    pack["events"] = [
        # a built-in event is the daemon's, except its listeners: those are the pack's and travel with it
        ({"event_name": event.event_name, "listeners": event.listeners} if event.builtin
         else _compact({"event_name": event.event_name, **_event_fields(event)}))
        for event in sorted(server.event_manager.events.values(), key=lambda e: e.event_name)
        if not event.builtin or event.listeners
    ]
    pack["stats"] = [
        _compact({"entity_type": t.code, "stat_key": d.stat_key, "display_name": d.display_name,
                  "description": d.description, "is_main": d.is_main or None,
                  "is_leaderboard": d.is_leaderboard or None, "is_hidden": d.is_hidden or None,
                  "value_config": d.value_config})
        for t in types for d in t.stats.values()
    ]
    pack["period_types"] = [
        _compact({"kind": p.kind, "display_name": p.display_name, "open_event": p.open_event,
                  "close_event": p.close_event, "scope_role": p.scope_role, "interval_days": p.interval_days,
                  "level": p.level, "requires_kind": p.requires_kind, "is_active": None if p.is_active else False})
        for p in sorted(server.period_manager.types.values(), key=lambda p: (-(p.level or 0), p.kind))
    ]
    rows = await asyncio.to_thread(server.repository.load_award_definitions, server.id)
    pack["awards"] = [_award(row) for row in sorted(rows, key=lambda r: (r["period_kind"], r["award_key"],
                                                                          r.get("scope_target") or ""))]
    codes = default_entity_types(server) if entity_types is None else list(entity_types)
    pack["entities"] = []
    for code in codes:
        entity_type = em.get_entity_type(code=code)
        if entity_type is None or code in (PLAYER_ENTITY_TYPE, SERVER_ENTITY_TYPE):
            raise ValueError(f"'{code}' is not an entity type a pack can carry the entities of")
        pack["entities"] += await _entities(context, repository, entity_type)
    pack["server_config"] = dict(sorted(server.config.pack_values().items()))
    pack["server_config_descriptions"] = dict(sorted(server.config.pack_descriptions().items()))
    formulas = server.config.pack_formulas()
    plain = {key: meta for key, meta in formulas.items() if kind_of(meta) != NOTIFICATION}
    messages = {key: {k: v for k, v in meta.items() if k != "kind"} for key, meta in formulas.items()
                if kind_of(meta) == NOTIFICATION}
    if plain:
        pack["formulas"] = dict(sorted(plain.items()))
    if messages:
        pack["notifications"] = dict(sorted(messages.items()))
    # the definitions' own value_config / data objects are in there: the pack is the caller's to change
    return copy.deepcopy(pack)


def _compact(item: dict[str, Any]) -> dict[str, Any]:
    """Without the fields that say nothing: None, an empty object."""
    return {key: value for key, value in item.items() if value is not None and value != {}}


def _event_fields(event: Any) -> dict[str, Any]:
    fields = dict(event.persisted_fields())
    for key, default in (("is_active", True), ("dont_save", False), ("ignore_min_players", False),
                         ("event_override_name", None)):
        if fields.get(key) == default:
            fields.pop(key, None)
    if not fields.get("roles"):
        fields.pop("roles", None)
    if not fields.get("listeners"):
        fields.pop("listeners", None)
    return fields


def _award(row: dict[str, Any]) -> dict[str, Any]:
    award = {"period_kind": row["period_kind"], "award_key": row["award_key"], "display_name": row["display_name"],
             "description": row.get("description"), "entity_type": row["entity_type_code"]}
    if row.get("value_expression"):
        award["value_expression"] = row["value_expression"]
    else:
        award["value_config"] = row.get("value_config")
    for key, default in (("image", None), ("sort_order", "desc"), ("min_value", 1.0), ("top_n", 1),
                         ("scope_target", ""), ("is_active", True)):
        value = row.get(key)
        if value is not None and value != default:
            award[key] = int(value) if key == "min_value" and float(value).is_integer() else value
    return _compact(award)


async def _entities(context: Any, repository: Any, entity_type: Any) -> list[dict[str, Any]]:
    """The entities of one type, as a pack declares them: the stored ones, and the cached ones as they are now."""
    rows: list[dict[str, Any]] = []
    while len(rows) < MAX_GENERATED_ENTITIES:
        page, total = await context.run(repository.list_entities, entity_type.id, None, None, None, False,
                                        min(200, MAX_GENERATED_ENTITIES - len(rows)), len(rows))
        rows += page
        if not page or len(rows) >= total:
            break
    keys = {d.id: d.info_key for d in entity_type.infos.values() if getattr(d, "id", None) is not None}
    stored = await context.run(repository.info_values_for, [int(row["id"]) for row in rows], list(keys)) if rows else {}

    out: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: str(r["target_name"])):
        infos = {keys[info_id]: value for info_id, value in (stored.get(int(row["id"])) or {}).items()
                 if info_id in keys and value is not None}
        out[str(row["target_name"])] = _entity(entity_type.code, str(row["target_name"]), row.get("data") or {},
                                               infos)
    for target_name, entity in entity_type.entities.items():
        if target_name in out or len(out) < MAX_GENERATED_ENTITIES:
            infos = {key: info.value for key, info in entity.infos.items() if info.value is not None}
            out[str(target_name)] = _entity(entity_type.code, str(target_name), entity.data, infos)
    return list(out.values())


def _entity(code: str, target_name: str, data: dict[str, Any], infos: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    entity: dict[str, Any] = {"entity_type": code, "target_name": target_name}
    if data.get("display_name") is not None:
        entity["display_name"] = data.pop("display_name")
    entity["data"] = data                 # a picture stays in data: `image` is not an entity field of a pack file
    entity["infos"] = infos
    return _compact(entity)


async def apply(context: Any, repository: Any, server: Any, name: str) -> tuple[dict[str, int], list[str]]:
    """
    Load the pack `name` into `server`: its schema (`Server.apply_schema_bundle`), then the rest (`apply_rest`).
    What `POST .../apply-pack` does, and what a server created with a pack gets (#489). `FileNotFoundError` /
    `ValueError` as `load`.
    """
    bundle = load(name)
    counts, errors = await server.apply_schema_bundle(bundle)
    extra, more_errors = await apply_rest(context, repository, server, bundle)
    counts.update(extra)
    return counts, errors + more_errors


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
            counts["entities"] += 1 if await _apply_entity(server, row) else 0
        except Exception as e:                      # noqa: BLE001
            errors.append(f"entities[{_label(row, 'target_name')}]: {_message(e)}")

    counts["server_config"] = 0
    server_config = bundle.get("server_config") or {}
    if not isinstance(server_config, dict):
        errors.append("server_config: must be an object {'key': value}")
        server_config = {}
    descriptions = bundle.get("server_config_descriptions") or {}
    if not isinstance(descriptions, dict):
        errors.append("server_config_descriptions: must be an object {'key': 'what it is for'}")
        descriptions = {}
    for section in ("formulas", "notifications"):
        if not isinstance(bundle.get(section) or {}, dict):
            errors.append(f"{section}: must be an object {{'key': {{'display_name': ..., 'category': ...}}}}")
    # a notification is kept like a formula, marked {"kind": "notification"} (ServerConfig.pack_meta)
    formulas = pack_meta({section: bundle.get(section) if isinstance(bundle.get(section), dict) else {}
                          for section in ("formulas", "notifications")})
    game = getattr(server, "game", None)
    for key, value in server_config.items():
        try:
            await _apply_game_config_default(context, repository, server, game, key, value, descriptions.get(key),
                                             formulas.get(key))
            counts["server_config"] += 1
        except Exception as e:                      # noqa: BLE001
            errors.append(f"server_config[{key}]: {_message(e)}")

    return counts, errors


async def _apply_game_config_default(context: Any, repository: Any, server: Any, game: Any, key: Any,
                                     value: Any, description: Any = None, formula: Any = None) -> None:
    """
    One key of the pack's `server_config`, stored as a default of the server's GAME and applied to every
    running server of that game.

    These are the values the pack's own rules read (`config.SkillMode`, `config.ChatTag`...). Since the game
    plugins stopped registering their pack (#83) nothing else put them anywhere, and every rule that read one
    failed on every event with "Key 'SkillMode' not found" - the skill of a pack applied from the panel never
    moved. They are the game's defaults, not this server's overrides: an override row would freeze them and
    hide a later pack's value, so they go to `pulsestats_servers_config_defaults` and a server's own override
    still wins over them.
    """
    if not isinstance(key, str) or not server.config.valid_key(key):
        raise ValueError("the key must be dotted identifiers")
    message = kind_of(formula) == NOTIFICATION
    if formula and isinstance(value, str) and not message:
        # a formula written on one line, `a if b else c`, is stored as the branches it is (a message is text)
        value = ternary_to_branches(value) or value
    if isinstance(value, list):
        # a formula written as if / elif / else branches, the shape of a rule's `increment`; a message's are texts
        check_config_branches(value, text=message)
    elif not isinstance(value, (str, int, float, bool)):
        raise ValueError("the value must be a string, a number, a boolean or if / elif / else branches")
    if description is not None and (not isinstance(description, str) or len(description) > 255):
        raise ValueError("its description must be a string of at most 255 characters")
    if game is None:
        raise ValueError("the server has no game")
    description = (description or "").strip() or None
    formula = clean_formula(formula)          # a formula of the Formulas page: {display_name, category}
    await context.run(repository.set_game_config_default, game.id, key, value, description, formula)
    for other in context.handler.server_manager.servers.values():
        if getattr(getattr(other, "game", None), "id", None) == game.id:
            other.config.set_game_default(key, value, description, formula)


# the medals the packs ship with (tools/award_images.py)
PACK_MEDALS = "/api/images/awards/"


def _award_image(server: Any, body: AwardDefinitionBody) -> str | None:
    """The picture a pack's award gets: a shipped medal never takes the place of a picture chosen in the panel."""
    image = (body.image or "").strip() or None
    if image is None or not image.startswith(PACK_MEDALS):
        return image
    for row in server.period_manager._award_rows:
        if (row["period_kind"], row["award_key"], row.get("scope_target") or "") == \
                (body.period_kind, body.award_key, body.scope_target or ""):
            return row.get("image") or image
    return image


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
        "image": _award_image(server, body), "sort_order": body.sort_order,
        "min_value": float(body.min_value), "top_n": int(body.top_n),
        "scope_target": body.scope_target, "is_active": body.is_active,
    }
    # a value that cannot be parsed at all will never become valid; one that names a stat nothing has
    # registered yet is the normal state of a pack whose plugin has not connected, and is stored
    parse_award_config(award_config(fields))
    await context.run(repository.save_award_definition, server.id, entity_type.id, fields)
    server.period_manager.apply_award_definition(fields)


async def _apply_entity(server: Any, row: Any) -> bool:
    """
    One of the pack's named entities - a team, a hit group, a boss - exactly as the game plugin's own
    `push entity` declares it: its `data` (its display name, its picture), then its starting `infos` and
    `stats`.

    It goes through `EntityManager.declare_entity` rather than `get_or_create_entity`, which is the whole
    difference between this working and not: `get_or_create_entity` honours `auto_create`, and a type that
    turns it off (a boss, a shop item - anything whose names are not to be invented from events) would never
    get the entities its own pack declares. Declaring one is a statement, not a guess, so it creates it.

    Nothing the server has since made its own is overwritten, which is what lets a pack be applied again:
      * `data` keys the entity already has keep their value (`overwrite=False`), so a picture set by hand
        in the panel survives;
      * an **info** is only filled in where the entity has no stored value - a team's colour corrected in the
        panel stays corrected;
      * a **stat** is only ever set on an entity this call created. They are what the server has played for,
        and a pack's "starting values" applied to a live entity would be a reset.

    The values go through `edit_values`, the same path the panel's own editor uses, so an info's type and a
    stat's limits are checked here too.
    """
    if not isinstance(row, dict):
        raise ValueError("an entity must be an object")
    entity_manager = server.entity_manager
    code, target_name = row.get("entity_type"), row.get("target_name")
    entity_type = entity_manager.get_entity_type(code=code)
    if entity_type is None:
        raise ValueError(f"unknown entity type '{code}'")
    if not isinstance(target_name, str) or not target_name:
        raise ValueError("an entity needs a target_name")

    data = dict(row.get("data") or {})
    for field in ("display_name", "image", "links"):
        if row.get(field) is not None:
            data[field] = row[field]
    if data.get("links") is not None:
        parse_links(data["links"], "links")         # the rankings its page shows (entity/links.py)

    entity, created = await entity_manager.declare_entity(entity_type, target_name, data)
    if not created and data.get("links") is not None and entity.data.get("links") != data["links"] \
            and entity.data.get("links_source") != "manual":
        # ...which are the pack's, so a pack loaded again with other links means them - unless an admin chose this
        # entity's in the panel (`links_source: manual`), which stays chosen like a picture set by hand
        await entity_manager.declare_entity(entity_type, target_name, {"links": data["links"]}, overwrite=True)

    infos = row.get("infos") if isinstance(row.get("infos"), dict) else {}
    stats = row.get("stats") if isinstance(row.get("stats"), dict) else {}
    fresh_infos = {key: value for key, value in infos.items() if key not in entity.infos}
    fresh_stats = dict(stats) if created else {}
    if fresh_infos or fresh_stats:
        await entity_manager.edit_values(entity_type.code, entity.target_name, fresh_stats, fresh_infos,
                                         server.config.to_context())
    return True


def _label(row: Any, key: str) -> str:
    return str(row.get(key, "?")) if isinstance(row, dict) else "?"


def _message(error: Exception) -> str:
    """A pydantic ValidationError prints its whole model; a pack's error list wants one line per item."""
    text = str(error).strip().splitlines()
    return text[0] if text else error.__class__.__name__
