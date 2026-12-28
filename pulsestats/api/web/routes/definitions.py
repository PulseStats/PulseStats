"""
api/web/routes/definitions.py

Editing a server's SCHEMA from the panel: entity types, their stat and info definitions, and event types. Until
now this was the game pack's job (`tools/import_pack_to_defaults.py`) or a plugin's `register` request; these
routes are the same operations, reached by an administrator with `definitions.manage`.

    POST   /api/servers/{ref}/entity-types                            add a type (weapons, maps, chat messages...)
    PATCH  /api/servers/{ref}/entity-types/{code}                     rename it, change its flags
    DELETE /api/servers/{ref}/entity-types/{code}                     only while it owns no entity
    POST   /api/servers/{ref}/entity-types/{code}/stats               add a stat, rules included
    PUT    /api/servers/{ref}/entity-types/{code}/stats/{key}         replace it (the whole value_config)
    DELETE /api/servers/{ref}/entity-types/{code}/stats/{key}         with its values and its history
    POST   /api/servers/{ref}/entity-types/{code}/infos               the same three for infos
    POST   /api/servers/{ref}/event-types                             add an event (roles + payload fields)
    PUT    /api/servers/{ref}/event-types/{name}                      replace it
    DELETE /api/servers/{ref}/event-types/{name}                      only while nothing was logged for it
    GET    /api/servers/{ref}/rule-reference                          everything a rule may name, for the editor
    POST   /api/servers/{ref}/rule-check                              validate a value_config without saving it

Three rules shaped this module:

* **The daemon's own registries do the work.** `entity_manager.register_entity_type`,
  `stat_manager.manage_stat_registry`, `info_manager.manage_info_registry` and `event_manager.manage_event_registry`
  are what a plugin's `register` goes through: they validate (ValueResolver compiles every rule), write the row and
  update the live managers in one step. A route that wrote SQL itself would leave the running server with a schema
  the database no longer has.
* **Definitions are replaced, never merge-patched.** A PUT carries the whole `value_config` / event definition, so
  removing one event from a rule really removes it. (`PATCH` on an entity type is the exception: it has no nested
  structure, only flags.)
* **A delete that would destroy history is refused, not done quietly.** An entity type with entities, an event
  with logged events: the answer says what holds it and what to do instead (deactivate the event, delete the
  entities first). Deleting a stat does destroy its values - the panel asks before it calls this.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import Field

from pulsestats.Constants import COUNTRY_ENTITY_TYPE, PLAYER_ENTITY_TYPE, SERVER_ENTITY_TYPE, Operation, ValueType
from pulsestats.api.web import permissions as perms
from pulsestats.api.web import opponents
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.entity.EntityType import IMAGE_FIT_DEFAULT
from pulsestats.api.web.dependencies import (
    client_ip,
    get_context,
    get_entity_type,
    get_server,
    require,
    restricted_allowed,
    web_repository,
)
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import (
    Body,
    EntityTypeCreateBody,
    EntityTypeUpdateBody,
    EventTypeBody,
    InfoDefinitionBody,
    StatDefinitionBody,
)
from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.entity.sections import GENERAL, MAX_SECTIONS, NAME_MAX, parse_sections
from pulsestats.entity.stat.stat import EntityStatDefinition
from pulsestats.event.Event import RESERVED_NAMES
from pulsestats.resolvers.Evaluator import Evaluator
from pulsestats.resolvers.ValueResolver import COLOR_TAGS, TRUSTED_PREFIXES

router = APIRouter(prefix="/api/servers", tags=["schema"])

# The three types the daemon creates itself (EntityManager._ensure_builtin_types) and keeps re-creating: they can
# be renamed, not deleted, and their auto_create is not an admin's to turn off.
BUILTIN_TYPES = (PLAYER_ENTITY_TYPE, SERVER_ENTITY_TYPE, COUNTRY_ENTITY_TYPE)


def _bad_request(error: Exception) -> HTTPException:
    """Every registry raises ValueError with a message meant to be read: that message IS the API's answer."""
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(error))


# ======================================================================================
# Entity types
# ======================================================================================
def _merged_type_data(body: EntityTypeCreateBody | EntityTypeUpdateBody, current: dict[str, Any]) -> dict[str, Any]:
    """
    The `data` object of an entity type. `body.data` replaces it wholesale (the JSON editor), then the named
    fields that were sent win over it (the form), so the two views of the same thing cannot disagree.
    """
    data = dict(body.data) if body.data is not None else dict(current)
    sent = body.model_dump(exclude_unset=True)
    for field in ("auto_create", "keep_in_memory", "hidden", "restricted"):
        if sent.get(field) is not None:
            data[field] = bool(sent[field])
    # the columns of its ranking tables (data.ranking_columns) and the tiles of its entities' pages
    # (data.overview_tiles, #545): an empty list goes back to the defaults
    # the bars drawn in those tables (data.ranking_bars): column -> how it is counted. {} is the admin's "none",
    # null goes back to the pack's (data.pack_ranking_bars)
    if "ranking_bars" in sent:
        if sent["ranking_bars"] is not None:
            data["ranking_bars"] = dict(sent["ranking_bars"])
        else:
            data.pop("ranking_bars", None)
    for field in ("ranking_columns", "overview_tiles"):
        if field in sent:
            if sent[field]:
                data[field] = list(sent[field])
            else:
                data.pop(field, None)
    # `image` is the default picture of the type's ENTITIES; `type_image` is the type's own icon. They are two
    # different pictures: "/api/images/weapons/{target_name}.svg" draws every weapon and nothing for the type,
    # and a crossed-pistols icon for "Weapons" is not a weapon. Either may be set without the other.
    for field in ("image", "type_image"):
        if field in sent:
            value = (sent[field] or "").strip()
            if value:
                data[field] = value
            else:
                data.pop(field, None)     # an empty image clears it instead of storing ""
    # how the type's pictures sit in their box: a named field like the two images, so the form writes it
    # without replacing the rest of `data` (#196). "contain" is the default, so it is stored as an absence.
    if "image_fit" in sent:
        fit = (sent["image_fit"] or "").strip()
        if fit and fit != IMAGE_FIT_DEFAULT:
            data["image_fit"] = fit
        else:
            data.pop("image_fit", None)
    if "main_stat" in sent:
        main_stat = (sent["main_stat"] or "").strip()
        if main_stat:
            data["main_stat"] = main_stat
        else:
            data.pop("main_stat", None)   # empty = back to "whichever stat the type says is the main one"
    # what the type is a part of (#319): a named field too, so the form sets it without the JSON editor. Its
    # rule is checked where every data object is (EntityType.check_data): a bad one is the 400 the form shows.
    if "subtype" in sent:
        if sent["subtype"]:
            data["subtype"] = sent["subtype"]
        else:
            data.pop("subtype", None)
    # the rankings its entities' pages show (entity/links.py): the admin's choice beside the pack's (pack_links),
    # [] being "none" and null back to the pack's. Checked with the rest of `data` (EntityType.check_data).
    if "links" in sent:
        if sent["links"] is None:
            data.pop("links", None)
        else:
            data["links"] = list(sent["links"])
    # what a profile of this type prefers, in the order it draws them (data.favourites). None declared is the key
    # left out: an empty object is refused with the rest of `data`
    if "favourites" in sent:
        if sent["favourites"]:
            data["favourites"] = sent["favourites"]
        else:
            data.pop("favourites", None)
    # how a group (a country, a clan) is ranked by its members: their average (the default) or their total, of
    # their main stat or another one. Empty goes back to the default; the shape is checked with the rest of data.
    # the player profiles' Opponents tab (opponents.settings): shown or not, and which stats in which order.
    # Empty goes back to the default - shown, with every stat that has a counterpart
    if "opponents" in sent:
        try:
            choice = opponents.normalize_settings(sent["opponents"])
        except ValueError as error:
            raise _bad_request(error) from None
        if choice:
            data["opponents"] = choice
        else:
            data.pop("opponents", None)
    if "group_ranking" in sent:
        choice = {key: value for key, value in (sent["group_ranking"] or {}).items() if value not in (None, "")}
        # "the average of their main stat" is a choice of its own when the pack ranks them by something else
        if choice and (choice != {"how": "average"} or data.get("pack_group_ranking")):
            data["group_ranking"] = choice
        else:
            data.pop("group_ranking", None)
    return data


def _check_main_stat(entity_type: Any, data: dict[str, Any], server: Any = None) -> None:
    """
    Refuse a `main_stat` that names nothing this type can be ranked by - but only once it has stats.

    A type is created empty and a pack registers its stats afterwards, so "unknown stat" is the normal state at
    that moment and rejecting it would make a pack unloadable. Once the stats are there, a typo is a typo: the
    daemon would silently fall back to another stat and the panel would show a ranking nobody asked for.
    """
    chosen = data.get("main_stat")
    ranked = entity_type
    subtype = entity_type.subtype
    if subtype is not None and not subtype.groups and not entity_type.stats and server is not None:
        # a filter sub-type is ranked by a stat of its super type (#347): the Nemesis maps by Nemesis kills
        ranked = server.entity_manager.get_entity_type_by_code(subtype.of) or entity_type
    if not chosen or not ranked.stats:
        return
    definition = ranked.stats.get(str(chosen))
    if definition is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{chosen}' is not a stat of '{entity_type.code}'")
    if definition.is_derived:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{chosen}' is computed from other stats, it cannot be ranked")
    # the next two only for a new choice: the form sends the stored one back with every save, and it must not block
    # every other edit of the type
    new = chosen != entity_type.data.get("main_stat")
    # a stat of the super type does not become its main one because a sub-type is ranked by it, so it has to be
    # rankable already
    if new and ranked is not entity_type and not definition.is_leaderboard:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{chosen}' is not a leaderboard stat of '{ranked.code}': turn its leaderboard flag on "
                            f"first")
    if new and definition.is_hidden:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{chosen}' is hidden, it cannot be ranked")
    # not a leaderboard stat yet is fine: the stat a type is ranked by becomes its main stat, which is always
    # rankable (StatManager.set_main_stat) - as long as it is something a leaderboard can order
    if not definition.is_leaderboard and not definition.can_be_ranked:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{chosen}' is not a number: no leaderboard of '{entity_type.code}' can be ordered by it")


def _check_breakdown(server: Any, data: dict[str, Any], current: dict[str, Any]) -> None:
    """
    Refuse a breakdown (EntityType.breakdown_period) that could never count anything: the period kind it names
    must exist on this server and be scoped to an entity, or no period would ever have a map to add itself to.
    Only when it changes: renaming a type must not fail on a setting nobody touched.
    """
    config = data.get("breakdown")
    if config == current.get("breakdown"):
        return
    period = config.get("period") if isinstance(config, dict) else None
    if not isinstance(period, str):
        return
    ptype = server.period_manager.types.get(period)
    if ptype is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{period}' is not a period type of this server")
    if not ptype.scope_role:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{period}' periods are not scoped to an entity (no scope_role): there is "
                            f"nothing to break a player's stats down by")


@router.post("/{server_ref}/entity-types", status_code=status.HTTP_201_CREATED)
async def create_entity_type(
    body: EntityTypeCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Add an entity type. It starts with no stat and no info: add those next, and the game server sees them as soon
    as it reconnects (a running one keeps the schema it was handed at the handshake).
    """
    if server.entity_manager.get_entity_type(code=body.code) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"[{server.short_name}] already has an entity type '{body.code}'")
    data = _merged_type_data(body, {})
    _check_breakdown(server, data, {})
    try:
        entity_type = await server.entity_manager.register_entity_type(body.code, body.display_name, data)
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, "entity_type.create", f"server:{server.short_name}/{body.code}",
                        {"display_name": body.display_name, "data": data}, client_ip(request))
    return ser.entity_type_detail(entity_type, 0, include_hidden=True, server=server)


@router.patch("/{server_ref}/entity-types/{code}")
async def update_entity_type(
    code: str,
    body: EntityTypeUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    entity_type = get_entity_type(server, code)
    sent = body.model_dump(exclude_unset=True)
    if not sent:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")
    data = _merged_type_data(body, entity_type.data)
    if code in BUILTIN_TYPES:
        # the daemon forces auto_create back on for its own three types on every start: accepting "off" here would
        # be a setting that silently undoes itself. A `data` object sent without the key (the JSON editor replaces
        # it wholesale) must not turn it off either: EntityType.auto_create defaults to False.
        if data.get("auto_create") is False:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"'{code}' is a built-in type: the daemon needs it to create entities on sight")
        data["auto_create"] = True
        # evict_transient_entities would drop online players and the server entity after every flush, and the
        # next lookup would load a second copy of the same row
        if not data.get("keep_in_memory", True):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{code}' is a built-in type: it must stay in memory")
    _check_main_stat(entity_type, data, server)
    previous, chosen = entity_type.data.get("main_stat"), data.get("main_stat")
    if entity_type.is_player and chosen and chosen != previous and (server.main_player_stat or chosen) != chosen:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"The server's settings rank its players by '{server.main_player_stat}' (main player "
                            f"stat): change it there")
    _check_breakdown(server, data, entity_type.data)
    display_name = sent.get("display_name") or entity_type.display_name
    try:
        updated = await server.entity_manager.register_entity_type(entity_type.code, display_name, data)
        # "Ranked by" and the main stat are one thing: the chosen stat becomes the type's main stat
        if not chosen and previous:         # back to the default: whatever ranks it now
            default = server.main_stat(updated)
            chosen = default.stat_key if default is not None else None
        if chosen and str(chosen) in updated.stats:
            await server.entity_manager.stat_manager.set_main_stat(updated, str(chosen))
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, "entity_type.update", f"server:{server.short_name}/{code}",
                        {"display_name": display_name, "data": data}, client_ip(request))
    count = await context.run(repository.count_entities_of_type, updated.id)
    return ser.entity_type_detail(updated, count, include_hidden=True, server=server)


class SectionBody(Body):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=NAME_MAX)


class SectionsBody(Body):
    sections: list[SectionBody] = Field(max_length=MAX_SECTIONS)


@router.put("/{server_ref}/entity-types/{code}/sections")
async def replace_sections(
    code: str,
    body: SectionsBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    The categories (sections) a type's stats and infos are shown in, in the order given: added, renamed,
    reordered and removed at once. General stays (it is where a stat with no category goes), and a category a
    stat or info is still in cannot go - 409, naming them. Kept as the admin's `data.sections` over the pack's
    (`data.pack_sections`), so loading the pack again does not undo it: a pack's category left out is `null`.
    """
    entity_type = get_entity_type(server, code)
    keys = [section.key.strip() for section in body.sections]
    if len(set(keys)) != len(keys):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A category is listed twice")
    if GENERAL not in keys:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "General stays: it holds what has no other category")
    current = {section["key"] for section in entity_type.sections}
    gone = current - set(keys)
    main = server.main_stat(entity_type)
    still = [f"{key}" for definitions in (entity_type.stats, entity_type.infos)
             for key, definition in definitions.items()
             if entity_type.section_of(definition) in gone
             and not (definitions is entity_type.stats and main is not None and key == main.stat_key)]
    if still:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Move these out of the categories being removed first: {', '.join(sorted(still)[:15])}")
    admin: dict[str, Any] = {section.key.strip(): {"name": section.name.strip(), "order": index * 10}
                             for index, section in enumerate(body.sections)}
    for key in parse_sections(entity_type.data.get("pack_sections"), "data.pack_sections"):
        admin.setdefault(key, None)            # a pack's category left out: removed, and stays removed
    data = {**entity_type.data, "sections": admin}
    try:
        updated = await server.entity_manager.register_entity_type(entity_type.code, entity_type.display_name, data)
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, "entity_type.sections", f"server:{server.short_name}/{code}",
                        {"sections": keys}, client_ip(request))
    count = await context.run(repository.count_entities_of_type, updated.id)
    return ser.entity_type_detail(updated, count, include_hidden=True, server=server)


@router.delete("/{server_ref}/entity-types/{code}")
async def delete_entity_type(
    code: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete an entity type and the stat/info definitions it owns. Refused while anything else still points at it:
    its entities (delete them first, or let a schedule do it) and the event types that give it a role.
    """
    entity_type = get_entity_type(server, code)
    if code in BUILTIN_TYPES:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{code}' is a built-in type: the daemon re-creates it on every start")

    entities = await context.run(repository.count_entities_of_type, entity_type.id)
    if entities:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{code}' still has {entities} entity(ies): delete them first (its stats would go "
                            f"with them)")
    used_by = sorted(event.event_name for event in server.event_manager.events.values()
                     if event.event_entity_type is entity_type
                     or any(role.entity_type is entity_type for role in event.roles.values()))
    if used_by:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"These event types use '{code}': {', '.join(used_by)}. Change or delete them first")
    # pulsestats_award_definitions RESTRICTs the delete (a 500 otherwise)
    awards = sorted(f"{row['period_kind']}.{row['award_key']}" for row in server.period_manager._award_rows
                    if row.get("entity_type_code") == code)
    if awards:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"These awards rank '{code}': {', '.join(awards)}. Change or delete them first")
    # an entity_<code> info of another type would stay bound to the detached type and create rows for it
    infos = sorted(f"{other.code}.{info.info_key}" for other in server.entity_manager.entity_types.values()
                   if other is not entity_type for info in other.infos.values()
                   if info.value_entity_type_code == code)
    if infos:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"These infos hold a '{code}': {', '.join(infos)}. Change or delete them first")

    await context.run(repository.delete_entity_type, entity_type.id)
    server.entity_manager.remove_entity_type(entity_type)
    await context.audit(viewer, "entity_type.delete", f"server:{server.short_name}/{code}",
                        {"stats": len(entity_type.stats), "infos": len(entity_type.infos)}, client_ip(request))
    return {"success": True, "code": code}


# ======================================================================================
# Stat definitions
# ======================================================================================
def _with_section(entity_type: Any, value_config: Any, existing: Any, what: str) -> dict[str, Any]:
    """
    `value_config` with its section (category) checked: one of the type's (entity/sections.py). A new stat or
    info must name one - the panel makes the admin pick one or create one; a replaced one without it keeps its own.
    """
    config = dict(value_config or {})
    keys = {section["key"] for section in entity_type.sections}
    if config.get("section") is None:
        own = (getattr(existing, "value_config", None) or {}).get("section") if existing is not None else None
        if existing is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pick the category this {what} is shown in (value_config.section): "
                                f"{', '.join(sorted(keys))}, or create one")
        if own is not None:
            config["section"] = own
        return config
    if config["section"] not in keys:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"'{entity_type.code}' has no category '{config['section']}': create it first")
    return config


async def _save_stat(context: WebContext, server: Any, viewer: Viewer, request: Request, entity_type: Any,
                     body: StatDefinitionBody, action: str) -> dict:
    fields = body.model_dump()
    fields["value_config"] = _with_section(entity_type, fields.get("value_config"),
                                           entity_type.stats.get(body.stat_key), "stat")
    try:
        await server.entity_manager.stat_manager.manage_stat_registry({"entity_type": entity_type.code, **fields})
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, action, f"server:{server.short_name}/{entity_type.code}.{body.stat_key}",
                        fields, client_ip(request))
    return ser.stat_definition(entity_type.stats[body.stat_key])


@router.post("/{server_ref}/entity-types/{code}/stats", status_code=status.HTTP_201_CREATED)
async def create_stat(
    code: str,
    body: StatDefinitionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Add a stat. `value_config` is the whole rule: `{"type": "int", "initial": 0, "events": {...}}` for a stat
    events change, or `{"type": "float", "initial": 0, "formula": "..."}` for one computed from the others.
    """
    entity_type = get_entity_type(server, code)
    if body.stat_key in entity_type.stats:
        raise HTTPException(status.HTTP_409_CONFLICT, f"'{code}' already has a stat '{body.stat_key}'")
    return await _save_stat(context, server, viewer, request, entity_type, body, "stat.create")


@router.put("/{server_ref}/entity-types/{code}/stats/{stat_key}")
async def replace_stat(
    code: str,
    stat_key: str,
    body: StatDefinitionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Replace a stat definition. The stored values are kept (they belong to the stat's id, not to its rules), so
    changing a rule changes what happens next, never what already happened - except for `type`, which decides
    which column the values live in: change it and the old values are read as that type or fall back to `initial`.
    """
    entity_type = get_entity_type(server, code)
    if stat_key not in entity_type.stats:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' has no stat '{stat_key}'")
    if body.stat_key != stat_key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "A stat cannot be renamed (its values are stored against it): delete it and add the "
                            "new one")
    return await _save_stat(context, server, viewer, request, entity_type, body, "stat.update")


@router.delete("/{server_ref}/entity-types/{code}/stats/{stat_key}")
async def delete_stat(
    code: str,
    stat_key: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete a stat definition **and every value of it**: its rows in `pulsestats_stat_values`, the period counters
    that recorded it and the awards given for it go with it (ON DELETE CASCADE). There is no undo, so the panel
    asks first.

    Like deleting an entity it runs under the server's flush lock, with what the stat already changed written
    first: otherwise the next flush would write a value for a definition id that no longer exists and keep failing.
    """
    entity_type = get_entity_type(server, code)
    definition = entity_type.stats.get(stat_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' has no stat '{stat_key}'")
    if entity_type.is_player and server.main_player_stat == stat_key:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{stat_key}' is this server's main player stat: pick another one in the server's "
                            f"settings first")
    # whole identifier: deleting `kill` must not trip on a formula that reads `stats.kills`
    reads_it = re.compile(rf"\bstats\.{re.escape(stat_key)}\b")
    derived = sorted(other.stat_key for other in entity_type.stats.values()
                     if other.is_derived and reads_it.search(other.formula or ""))
    if derived:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"These derived stats read '{stat_key}': {', '.join(derived)}. Change them first")

    await server.flush()
    async with server._flush_lock:
        await context.run(repository.delete_stat_definition, definition.id)
        entity_type.stats.pop(stat_key, None)
        for entity in list(entity_type.entities.values()):
            entity.remove_stat(stat_key)
        server.entity_manager.stat_manager.rebuild_index()
        server.period_manager.forget_stat(definition.id)
        server.period_manager.refresh_awards()
    await context.audit(viewer, "stat.delete", f"server:{server.short_name}/{code}.{stat_key}",
                        {"stat_id": definition.id}, client_ip(request))
    return {"success": True, "stat_key": stat_key}


# ======================================================================================
# Info definitions
# ======================================================================================
async def _save_info(context: WebContext, server: Any, viewer: Viewer, request: Request, entity_type: Any,
                     body: InfoDefinitionBody, action: str) -> dict:
    fields = body.model_dump()
    fields["value_config"] = _with_section(entity_type, fields.get("value_config"),
                                           entity_type.infos.get(body.info_key), "info")
    try:
        await server.entity_manager.info_manager.manage_info_registry({"entity_type": entity_type.code, **fields})
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, action, f"server:{server.short_name}/{entity_type.code}.{body.info_key}",
                        fields, client_ip(request))
    return ser.info_definition(entity_type.infos[body.info_key])


@router.post("/{server_ref}/entity-types/{code}/infos", status_code=status.HTTP_201_CREATED)
async def create_info(
    code: str,
    body: InfoDefinitionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Add an info: a descriptive attribute (a weapon's slot, the server's current map). `value_config.type` is
    `int`, `float`, `string`, `bool`, or `entity_<code>` for an info that names another entity.
    """
    entity_type = get_entity_type(server, code)
    if body.info_key in entity_type.infos:
        raise HTTPException(status.HTTP_409_CONFLICT, f"'{code}' already has an info '{body.info_key}'")
    return await _save_info(context, server, viewer, request, entity_type, body, "info.create")


@router.put("/{server_ref}/entity-types/{code}/infos/{info_key}")
async def replace_info(
    code: str,
    info_key: str,
    body: InfoDefinitionBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    entity_type = get_entity_type(server, code)
    if info_key not in entity_type.infos:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' has no info '{info_key}'")
    if body.info_key != info_key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "An info cannot be renamed (its values are stored against it): delete it and add the "
                            "new one")
    return await _save_info(context, server, viewer, request, entity_type, body, "info.update")


@router.delete("/{server_ref}/entity-types/{code}/infos/{info_key}")
async def delete_info(
    code: str,
    info_key: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Delete an info definition and every value of it (the same cascade, and the same flush order, as a stat)."""
    entity_type = get_entity_type(server, code)
    definition = entity_type.infos.get(info_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{code}' has no info '{info_key}'")
    await server.flush()
    async with server._flush_lock:
        await context.run(repository.delete_info_definition, definition.id)
        entity_type.infos.pop(info_key, None)
        for entity in list(entity_type.entities.values()):
            entity.remove_info(info_key)
        server.entity_manager.info_manager.rebuild_index()
        server.period_manager.forget_info(definition.id)
    await context.audit(viewer, "info.delete", f"server:{server.short_name}/{code}.{info_key}",
                        {"info_id": definition.id}, client_ip(request))
    return {"success": True, "info_key": info_key}


# ======================================================================================
# Event types
# ======================================================================================
async def _save_event(context: WebContext, server: Any, viewer: Viewer, request: Request, body: EventTypeBody,
                      action: str) -> dict:
    fields = body.model_dump()
    try:
        await server.event_manager.manage_event_registry(fields)
    except ValueError as error:
        raise _bad_request(error) from None
    event = server.event_manager.get_event_by_name(body.event_name)
    await context.audit(viewer, action, f"server:{server.short_name}/{body.event_name}", fields, client_ip(request))
    return ser.event_type(event)


@router.post("/{server_ref}/event-types", status_code=status.HTTP_201_CREATED)
async def create_event_type(
    body: EventTypeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Add an event type: the thing a game server pushes and a stat's rules react to. `roles` says who takes part
    (`{"attacker": "player", "weapon": "weapon"}`) and `event_data` what the payload carries; an empty
    `event_data` accepts any scalar field, which is handy while prototyping and strict once you declare the fields.
    """
    if server.event_manager.get_event_by_name(body.event_name) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"[{server.short_name}] already has an event '{body.event_name}'")
    return await _save_event(context, server, viewer, request, body, "event_type.create")


@router.put("/{server_ref}/event-types/{event_name}")
async def replace_event_type(
    event_name: str,
    body: EventTypeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Replace an event type. Its logged events keep pointing at it (they reference its id), so renaming is refused
    for the same reason a stat cannot be renamed. Built-in events (the daemon fires them itself) are read-only
    except their `listeners`: a PUT on one saves its `listeners` and nothing else - use a mod event with
    `event_override_name` to replace one.
    """
    existing = server.event_manager.get_event_by_name(event_name)
    if existing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no event '{event_name}'")
    if body.event_name != event_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "An event cannot be renamed (its logged events reference it): add the new one and "
                            "deactivate this one")
    if existing.builtin:
        listeners = body.model_dump().get("listeners") or []
        try:
            await server.event_manager.set_builtin_listeners(event_name, {"listeners": listeners})
        except ValueError as error:
            raise _bad_request(error) from None
        await context.audit(viewer, "event_type.update", f"server:{server.short_name}/{event_name}",
                            {"listeners": listeners}, client_ip(request))
        return ser.event_type(existing)
    return await _save_event(context, server, viewer, request, body, "event_type.update")


@router.delete("/{server_ref}/event-types/{event_name}")
async def delete_event_type(
    event_name: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete an event type. Refused for a built-in event, and refused once anything was logged for it: the raw event
    log is the only record of what happened, so it keeps the type alive (`is_active: false` is what stops an event
    from firing without touching its history).

    The stat and info rules that mention the name are reported, not changed: they simply never fire again. The
    panel shows them so they can be cleaned up.
    """
    event = server.event_manager.get_event_by_name(event_name)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no event '{event_name}'")
    if event.builtin:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"'{event_name}' is a built-in event: deactivate it instead of deleting it")
    logged_message = (f"'{event_name}' has events in the log, which is why they can still be read. Set is_active "
                      f"to false to stop it from firing")
    if await context.run(repository.count_events_of_type, event.id):
        raise HTTPException(status.HTTP_409_CONFLICT, logged_message)

    orphaned = _rules_for_event(server, event_name)
    # Events fired since the last flush are still in server.event_buffer: write them first and count again under
    # the flush lock, or every later write_batch would hit the RESTRICT on pulsestats_events and retry forever.
    await server.flush()
    async with server._flush_lock:
        if (await context.run(repository.count_events_of_type, event.id)
                or any(buffered.event_type_id == event.id for buffered in list(server.event_buffer))):
            raise HTTPException(status.HTTP_409_CONFLICT, logged_message)
        await context.run(repository.delete_event_type, event.id)
        server.event_manager.remove_event(event)
    await context.audit(viewer, "event_type.delete", f"server:{server.short_name}/{event_name}",
                        {"orphaned_rules": orphaned}, client_ip(request))
    return {"success": True, "event_name": event_name, "orphaned_rules": orphaned}


def _rules_for_event(server: Any, event_name: str) -> list[str]:
    """"weapon.kills", "server.current_map": the stats and infos whose rules react to this event."""
    manager = server.entity_manager
    stats = [f"{definition.entity_type.code}.{definition.stat_key}"
             for definition, _rule in manager.stat_manager.rules_for_event(event_name)
             if definition.entity_type is not None]
    infos = [f"{definition.entity_type.code}.{definition.info_key}"
             for definition, _rule in manager.info_manager.rules_for_event(event_name)
             if definition.entity_type is not None]
    return sorted({*stats, *infos})


# ======================================================================================
# What the rule editor needs to know
# ======================================================================================
# What an expression can read, as the panel's help shows it. The names come from EventManager.process_event and
# ContextResolver; keeping the list here (and not in the panel) means one place to change when a scope is added.
CONTEXT_SCOPES: tuple[tuple[str, str], ...] = (
    ("event.<field>", "A field of the event's payload: event.headshot, event.damage."),
    ("event.name", "The name of the event being processed."),
    ("<role>.stats.<key>", "A stat of a participant: attacker.stats.kills."),
    ("<role>.infos.<key>", "An info of a participant: weapon.infos.slot."),
    ("<role>.target_name", "Its identifier: a SteamID for a player, 'ak47' for a weapon."),
    ("<role>.name", "Its display name."),
    ("this.stats.<key>", "The entity the rule is changing (always available, role or not)."),
    ("stats.<key>", "Short for this.stats.<key>; `infos.<key>` likewise. Only in a formula."),
    ("config.<section>.<key>", "A server config value: config.css_zescape.human_damage_points."),
    ("server.players", "The server: players (how many are online), max_players, short_name, name, stats, infos."),
    ("server.online_players", "Who is online, each read like a role: {\"for\": \"player in server.online_players\", "
                              "\"do\": ...} goes through them."),
    ("variables.<name>", "A value an earlier rule of this same event stored."),
    ("now", "The unix timestamp of the event."),
    ("entity_manager.set_entity_stat(type, name, stat, operation, value)",
     "Change a stat of ANOTHER entity: ('player', '7656...', 'skill', 'increment', 10). Only in an event rule."),
    ("entity_manager.set_entity_info(type, name, info, operation, value)", "The same, for an info."),
    ("entity_manager.get_entity_stat(type, name, stat)",
     "Read a stat of another entity; null when the daemon is not holding it. `get_entity_info` likewise."),
    ("entity_manager.entity_exists(type, name)", "Whether the daemon is holding that entity."),
    ("player_manager.is_online(steamid)", "Whether that player is on the server; `players_online()` is how many."),
    ("player_manager.send_notification(recipient, message)",
     "Send a chat message: recipient is 'broadcast' or a player (a SteamID, a role, a loop item). Sent once the "
     "event's rules are done; false when the player is not on the server."),
)

# The change variables EventManager._change_variables builds for a notification template.
CHANGE_VARIABLES: tuple[tuple[str, str], ...] = (
    ("variables.<role>_<stat>_change", "How much that stat moved during this event (new - old)."),
    ("variables.<role>_<stat>_delta", "The same, as a positive number."),
    ("variables.<role>_<stat>_old", "Its value before the event."),
    ("variables.<role>_<stat>_new", "Its value after the event."),
)


@router.get("/{server_ref}/rule-reference")
async def rule_reference(
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
) -> dict:
    """
    Everything a rule on THIS server may name: the events with their roles and payload fields, the entity types
    with their stats and infos, the config keys, the operations, the functions an expression can call and the
    color tags a notification may use.

    The panel's rule builder is generated from this (which event, which role, which stat, which function), and
    its "JSON" tab documents the same thing for someone writing a game pack by hand. It is one request because
    building one rule needs all of it at once.
    """
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    events = sorted(server.event_manager.events.values(), key=lambda event: event.event_name)
    types = ser.sorted_types(server, include_hidden, restricted_allowed(viewer))
    scalar_types = [value.value for value in ValueType if value is not ValueType.ENTITY]
    return {
        "operations": [operation.value for operation in Operation],
        "stat_types": scalar_types,
        "info_types": [*scalar_types, *[f"entity_{entity_type.code}" for entity_type in types]],
        # the built-ins and the namespace functions a rule may call (Evaluator.NAMESPACE_FUNCTIONS)
        "functions": Evaluator.callable_names(),
        "color_tags": sorted(COLOR_TAGS),
        "trusted_prefixes": list(TRUSTED_PREFIXES),
        "reserved_names": sorted(RESERVED_NAMES),
        "context": [{"name": name, "description": description} for name, description in CONTEXT_SCOPES],
        "change_variables": [{"name": name, "description": description} for name, description in CHANGE_VARIABLES],
        "events": [
            {
                "event_name": event.event_name,
                "display_name": event.event_displayname,
                "builtin": bool(event.builtin),
                "is_active": bool(event.is_active),
                "overridden": event.overridden_by is not None,
                "roles": {key: role.entity_type.code for key, role in event.roles.items()},
                "player_roles": [key for key, role in event.roles.items() if role.entity_type.is_player],
                "fields": event.event_data,
            }
            for event in events
        ],
        "entity_types": [
            {
                "code": entity_type.code,
                "display_name": entity_type.display_name,
                "is_player": entity_type.is_player,
                "stats": [{"stat_key": definition.stat_key, "display_name": definition.display_name,
                           "type": definition.stat_type.value, "is_derived": definition.is_derived}
                          for definition in entity_type.stats.values()
                          if include_hidden or not definition.is_hidden],
                "infos": [{"info_key": definition.info_key, "display_name": definition.display_name,
                           "type": definition.value_type_str}
                          for definition in entity_type.infos.values()
                          if include_hidden or not definition.is_hidden],
            }
            for entity_type in types
        ],
        "config_keys": sorted(server.config.merged()),
        "notification_recipients": {
            "broadcast": "Everyone on the server.",
            "this": "The player whose stat changed (player stats only).",
            "<role>": "One player role of the event: attacker, victim...",
        },
    }


@router.post("/{server_ref}/rule-check")
async def rule_check(
    body: dict[str, Any],
    kind: str = Query("stat", pattern="^(stat|info)$", description="Which validator to run"),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """
    Compile a `value_config` and say whether it is valid, without saving anything: the editor's "Check" button,
    so a mistake is one message under the field instead of a failed save.

    It runs exactly the validation a save runs - `EntityStatDefinition` / `EntityInfoDefinition` compile the rules
    through `ValueResolver` - so "valid here" and "accepted there" cannot drift apart. What it does not check is
    whether the events and roles a rule names exist; `rule-reference` is what the editor offers for that.
    """
    value_config = body.get("value_config", body)
    if not isinstance(value_config, dict):
        return {"valid": False, "error": "value_config must be an object with 'type' and 'initial'"}
    try:
        if kind == "info":
            definition = EntityInfoDefinition(
                0, str(body.get("info_key") or "preview"), display_name="preview", description=None,
                value_type=value_config.get("type"), default_value=value_config.get("initial"),
                value_config=value_config,
            )
            events = sorted(definition.value_resolver.event_rules)
        else:
            definition = EntityStatDefinition(
                0, str(body.get("stat_key") or "preview"), display_name="preview", description=None,
                value_config=value_config,
            )
            events = sorted(definition.value_resolver.event_rules)
    except (ValueError, TypeError) as error:
        return {"valid": False, "error": str(error)}
    unknown = [name for name in events if server.event_manager.get_event_by_name(name) is None]
    return {
        "valid": True,
        "events": events,
        # not an error: a pack is often loaded before the plugin that pushes its events registers them
        "unknown_events": unknown,
        "is_derived": bool(value_config.get("formula")),
    }


@router.get("/{server_ref}/schema")
async def export_schema(
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
) -> dict:
    """
    The whole schema of the server as one JSON document: every entity type with its stat and info definitions,
    and every event type. This is the shape a game pack file has (see `games/`), so it is both the panel's "show
    me the JSON" view and a way to copy a working server's schema into a pack.
    """
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    types = ser.sorted_types(server, include_hidden, restricted_allowed(viewer))
    return {
        "server": {"short_name": server.short_name, "name": server.name, "game": server.game.short_name},
        "entity_types": [
            {
                "code": entity_type.code,
                "display_name": entity_type.display_name,
                "data": entity_type.data,
                "stats": [
                    {
                        "stat_key": definition.stat_key,
                        "display_name": definition.display_name,
                        "description": definition.description,
                        "value_config": definition.value_config,
                        "is_main": definition.is_main,
                        "is_leaderboard": definition.is_leaderboard,
                        "is_hidden": definition.is_hidden,
                    }
                    for definition in entity_type.stats.values()
                    if include_hidden or not definition.is_hidden
                ],
                "infos": [
                    {
                        "info_key": definition.info_key,
                        "display_name": definition.display_name,
                        "description": definition.description,
                        "value_config": definition.value_config,
                        "is_hidden": definition.is_hidden,
                    }
                    for definition in entity_type.infos.values()
                    if include_hidden or not definition.is_hidden
                ],
            }
            for entity_type in types
        ],
        "event_types": [
            {"event_name": event.event_name, "builtin": bool(event.builtin), **event.persisted_fields()}
            for event in sorted(server.event_manager.events.values(), key=lambda event: event.event_name)
        ],
    }
