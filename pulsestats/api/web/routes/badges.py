"""
api/web/routes/badges.py

A server's badge ladders. A ladder is one stat climbed in steps - Skill, playtime, kills - and a player wears the highest
step they have reached on EACH of them, so a badge for kills never takes the place of a badge for skill.

In the daemon a ladder is an entity type whose entities are the badges (their `stat`, `needed` and `order` infos), and a
player info that names the one they wear (`from_stats: highest_earned('<type>', stats)`). A pack ships two; these routes
make, change and remove any of them as one thing, so nobody has to put the type, its four infos, the player's and each
badge together by hand.

    GET     /api/servers/{ref}/badge-ladders          every ladder, its badges, who wears them, and the stats one can be about
    POST    /api/servers/{ref}/badge-ladders          a new ladder
    PUT     /api/servers/{ref}/badge-ladders/{code}   its name, its stat and all of its badges, as sent
    DELETE  /api/servers/{ref}/badge-ladders/{code}   the ladder and its badges

Reading needs `definitions.view`, as the types' pages do; the rest `definitions.manage`. The players' badges follow a
change with the next flush, the offline ones' too (EntityInfoManager.refresh_ladders).
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import can_see_type, client_ip, get_context, get_server, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes import definitions, entities
from pulsestats.api.web.schemas import BadgeLadderBody
from pulsestats.Constants import ValueType

router = APIRouter(prefix="/api/servers", tags=["badges"])

# what a badge without a picture of its own gets, by its place: the emblems the packs' skill badges wear
EMBLEMS = ("recruit", "soldier", "veteran", "elite", "vanguard", "master", "grandmaster", "champion", "warlord",
           "mythic", "immortal", "legend")
LADDER_STATS = (ValueType.INT, ValueType.FLOAT, ValueType.DURATION)


def _bad_request(message: Any) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(message))


def _slug(text: str, taken: Any, fallback: str) -> str:
    """"Kill badges" as a key: kill_badges, kill_badges_2 when that one is taken."""
    base = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or fallback
    if base[0].isdigit():
        base = f"{fallback}_{base}"
    key, number = base, 2
    while key in taken:
        key, number = f"{base}_{number}", number + 1
    return key


def _stat(server: Any, stat_key: str, include_hidden: bool) -> Any:
    definition = server.entity_manager.player_entity_type.stats.get(stat_key)
    if definition is None or (definition.is_hidden and not include_hidden):
        raise _bad_request(f"'{stat_key}' is not a stat of this server's players")
    if definition.is_derived or definition.stat_type not in LADDER_STATS:
        raise _bad_request(f"A badge is earned by reaching an amount: '{stat_key}' is not one a player adds up")
    return definition


def _find(server: Any, code: str) -> tuple[Any, Any]:
    """(the player info, the type) of one ladder."""
    for definition, ladder in server.entity_manager.badge_ladders():
        if ladder.code == code:
            return definition, ladder
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no badge ladder '{code}'")


def _steps(ladder: Any) -> list[Any]:
    """The badges of a ladder, the first step first."""
    def place(badge: Any) -> tuple[float, float]:
        order, needed = badge.get_info_value("order"), badge.get_info_value("needed")
        return float(order or 0), float(needed or 0)

    return sorted(ladder.entities.values(), key=lambda badge: (place(badge), badge.target_name))


async def _payload(context: WebContext, repository: WebRepository, server: Any, definition: Any, ladder: Any) -> dict[str, Any]:
    stats = server.entity_manager.player_entity_type.stats
    badges = _steps(ladder)
    worn = await context.run(repository.players_per_info_value, definition.id, [badge.target_name for badge in badges])
    keys = {str(badge.get_info_value("stat") or "skill") for badge in badges}
    stat = stats.get(next(iter(keys))) if len(keys) == 1 else None
    return {
        "code": ladder.code,
        "info_key": definition.info_key,
        "display_name": ladder.display_name,
        "badge_name": definition.display_name,
        # the stat it climbs; null when its badges are about several, which a pack can still write
        "stat": stat.stat_key if stat is not None else None,
        "stat_name": stat.display_name if stat is not None else None,
        "stat_type": stat.stat_type.value if stat is not None else None,
        # a pack's: loading the pack again brings back what was removed from it
        "from_pack": not ladder.data.get("badge_ladder"),
        "announced": bool(definition.value_resolver.notification),
        "badges": [{
            "target_name": badge.target_name,
            "name": badge.display_name,
            "image": ser.entity_image(badge.data, ladder, badge.target_name),
            "stat": str(badge.get_info_value("stat") or "skill"),
            "needed": badge.get_info_value("needed") or 0,
            "order": badge.get_info_value("order") or 0,
            "players": int(worn.get(badge.target_name, 0)),
        } for badge in badges],
    }


@router.get("/{server_ref}/badge-ladders")
async def list_ladders(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Every ladder a player climbs, in the order they are shown; `stats` are the ones a new ladder can be about."""
    include_hidden = viewer.can(perms.PERM_HIDDEN_VIEW)
    items = [await _payload(context, repository, server, definition, ladder)
             for definition, ladder in server.entity_manager.badge_ladders() if can_see_type(server, ladder, viewer)]
    stats = [{"stat_key": stat.stat_key, "display_name": stat.display_name, "type": stat.stat_type.value}
             for stat in server.entity_manager.player_entity_type.stats.values()
             if not stat.is_derived and stat.stat_type in LADDER_STATS and (include_hidden or not stat.is_hidden)]
    return {"items": items, "stats": stats}


def _notification(server: Any, code: str, badge_name: str, stat: Any) -> dict[str, Any]:
    """
    A badge earned, told to everybody the way the packs tell theirs: one higher on the ladder than the one before, never
    one lost. The server's own switch for milestones and its chat tag are used when its packs have them.
    """
    config = server.config.merged()
    new, old = f"variables.this_{code}_new", f"variables.this_{code}_old"
    amount = (f"{{format_duration(this.stats.{stat.stat_key})}}" if stat.stat_type is ValueType.DURATION
              else f"{{format_num(this.stats.{stat.stat_key})}}")
    plain = re.sub(r"[{}]", "", f"{stat.display_name}").lower()
    called = re.sub(r"[{}]", "", badge_name).lower()
    return {
        "enabled": ("config.MilestoneAnnounce and " if "MilestoneAnnounce" in config else "")
        + f"not this.is_bot and {new}.target_name != '' and ({old}.target_name == '' or "
          f"{new}.infos.order > {old}.infos.order)",
        "broadcast": ("{config.ChatTag} " if "ChatTag" in config else "")
        + "{lightgreen}{this.current_name}{default} just earned the {olive}{" + f"{new}.infos.name or {new}.target_name"
        + "}{default} " + called + "! (" + amount + " " + plain + ")",
    }


async def _define(server: Any, code: str, body: BadgeLadderBody, stat: Any, badge_name: str) -> None:
    """The type of a new ladder, what its badges say, and the info of the players who climb it."""
    manager = server.entity_manager
    await manager.register_entity_type(code, body.name, {
        "badge_ladder": True,
        "type_image": "/api/images/types/badge.svg",
        "group_ranking": {"stat": "info:needed"},
        "subtype": {"of": "player", "rule": f"infos.{code}.target_name == entity.target_name"},
        "overview_tiles": ["@players", "info:needed", stat.stat_key],
    })
    register = manager.info_manager.manage_info_registry
    for key, name, description, kind, initial, more in (
            ("name", "Name", "The badge's name", "string", "", {}),
            ("stat", "Stat", "The player stat this ladder is about", "string", stat.stat_key, {}),
            ("needed", "Needed", "How much of its Stat a player needs to wear it", stat.stat_type.value, 0, {"ranking": True}),
            ("order", "Order", "Its place on the ladder, 1 for the first badge", "int", 0, {})):
        await register({"entity_type": code, "info_key": key, "display_name": name, "description": description,
                        "value_config": {"section": "general", "type": kind, "initial": initial, **more}})
    await register({
        "entity_type": manager.player_entity_type.code, "info_key": code, "display_name": badge_name,
        "description": f"The highest of the {body.name} the player has reached, by their {stat.display_name}",
        "value_config": _worn_config(server, code, body, stat, badge_name)})


def _worn_config(server: Any, code: str, body: BadgeLadderBody, stat: Any, badge_name: str) -> dict[str, Any]:
    return {"section": "general", "type": f"entity_{code}", "initial": "",
            "from_stats": f"entity_manager.highest_earned('{code}', stats)",
            **({"notification": _notification(server, code, badge_name, stat)} if body.announce else {})}


def _badge_name(name: str) -> str:
    """What one badge of "Kill badges" is called on a profile: "Kill badge"."""
    return name[:-1] if name.lower().endswith("badges") else name


async def _write_badges(server: Any, ladder: Any, body: BadgeLadderBody, stat: Any) -> None:
    """The badges as sent, lowest first; the ones that are there keep their key, and their picture unless one is sent."""
    manager = server.entity_manager
    taken = set(ladder.entities)
    for order, step in enumerate(sorted(body.badges, key=lambda one: one.needed), start=1):
        target = step.target_name or _slug(step.name, taken, "badge")
        taken.add(target)
        image = step.image or (None if step.target_name else
                               f"/api/images/badges/{EMBLEMS[min(order, len(EMBLEMS)) - 1]}.svg")
        await manager.declare_entity(ladder, target, {"display_name": step.name, "image": image}, overwrite=True)
        needed = int(step.needed) if ladder.infos["needed"].value_type is not ValueType.FLOAT else float(step.needed)
        await manager.edit_values(ladder.code, target, {}, {
            key: value for key, value in (("name", step.name), ("stat", stat.stat_key), ("needed", needed), ("order", order))
            if key in ladder.infos}, server.config.to_context())
    manager.info_manager.ladders_stale = True


def _check(body: BadgeLadderBody, stat: Any) -> None:
    needs = [step.needed for step in body.badges]
    if len(set(needs)) != len(needs):
        raise _bad_request("Two badges need the same amount: only one of them could ever be worn")
    names = [step.name.casefold() for step in body.badges]
    if len(set(names)) != len(names):
        raise _bad_request("Two badges have the same name")
    if stat.stat_type is not ValueType.FLOAT and any(need != int(need) for need in needs):
        raise _bad_request(f"{stat.display_name} is counted in whole numbers")


@router.post("/{server_ref}/badge-ladders", status_code=status.HTTP_201_CREATED)
async def create_ladder(
    body: BadgeLadderBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """A new ladder: its name, the stat it climbs and its badges. Players wear one of its badges beside their others."""
    manager = server.entity_manager
    stat = _stat(server, body.stat, viewer.can(perms.PERM_HIDDEN_VIEW))
    _check(body, stat)
    if any(step.target_name for step in body.badges):
        raise _bad_request("A new ladder has only new badges")
    if any(ladder.display_name.casefold() == body.name.casefold() for _definition, ladder in manager.badge_ladders()):
        raise HTTPException(status.HTTP_409_CONFLICT, f"There is a ladder called '{body.name}' already")
    player_type = manager.player_entity_type
    code = _slug(body.name, {*(one.code for one in manager.entity_types.values()), *player_type.infos, *player_type.stats},
                 "badges")
    try:
        await _define(server, code, body, stat, _badge_name(body.name))
        definition, ladder = _find(server, code)
        await _write_badges(server, ladder, body, stat)
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, "badge_ladder.create", f"server:{server.short_name}/{code}", body.model_dump(),
                        client_ip(request))
    return await _payload(context, repository, server, definition, ladder)


@router.put("/{server_ref}/badge-ladders/{code}")
async def replace_ladder(
    code: str,
    body: BadgeLadderBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """The whole ladder as it should be: a badge that is not sent is deleted, one without a `target_name` is new."""
    manager = server.entity_manager
    definition, ladder = _find(server, code)
    stat = _stat(server, body.stat, viewer.can(perms.PERM_HIDDEN_VIEW))
    _check(body, stat)
    kept = [step.target_name for step in body.badges if step.target_name]
    unknown = [target for target in kept if target not in ladder.entities]
    if unknown or len(set(kept)) != len(kept):
        raise _bad_request(f"Not a badge of this ladder: {', '.join(unknown)}" if unknown else "A badge is there twice")
    try:
        if ladder.display_name != body.name:
            await manager.register_entity_type(code, body.name, dict(ladder.data))
        needed = ladder.infos["needed"]
        if needed.value_type is not stat.stat_type and not (needed.value_type is ValueType.FLOAT
                                                            and stat.stat_type is ValueType.INT):
            # a play time is typed and read as one, kills as a number
            await manager.info_manager.manage_info_registry({
                "entity_type": code, "info_key": "needed", "display_name": needed.display_name,
                "description": needed.description,
                "value_config": {**needed.value_config, "type": stat.stat_type.value, "initial": 0}})
        if ladder.data.get("badge_ladder"):
            # a pack's own announcement is a message of the Notifications page: it stays
            await manager.info_manager.manage_info_registry({
                "entity_type": manager.player_entity_type.code, "info_key": definition.info_key,
                "display_name": _badge_name(body.name), "description": definition.description,
                "value_config": _worn_config(server, code, body, stat, _badge_name(body.name))})
        for target in [target for target in list(ladder.entities) if target not in kept]:
            await entities.delete_entity(code, target, request, context, server, viewer, repository)
        definition, ladder = _find(server, code)
        await _write_badges(server, ladder, body, stat)
    except ValueError as error:
        raise _bad_request(error) from None
    await context.audit(viewer, "badge_ladder.edit", f"server:{server.short_name}/{code}", body.model_dump(),
                        client_ip(request))
    return await _payload(context, repository, server, definition, ladder)


@router.delete("/{server_ref}/badge-ladders/{code}")
async def delete_ladder(
    code: str,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """The ladder, its badges and what every player wears of it. No stat is touched: only the badges go."""
    definition, ladder = _find(server, code)
    badges = list(ladder.entities)
    await definitions.delete_info(server.entity_manager.player_entity_type.code, definition.info_key, request, context,
                                  server, viewer, repository)
    for target in badges:
        await entities.delete_entity(code, target, request, context, server, viewer, repository)
    await definitions.delete_entity_type(code, request, context, server, viewer, repository)
    await context.audit(viewer, "badge_ladder.delete", f"server:{server.short_name}/{code}", {"badges": badges},
                        client_ip(request))
    return {"success": True, "code": code}
