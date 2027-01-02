"""
api/web/dependencies.py

The FastAPI dependencies every route uses:

    context: WebContext         = Depends(get_context)        the daemon + the panel's SQL
    viewer: Viewer              = Depends(get_viewer)          who is asking (signed in, or the anonymous role)
    _: None                     = Depends(require("x.manage")) 403 unless the viewer's role grants it
    server: Server              = Depends(get_server)          the {server_ref} of the path (id or short_name)
    paging: Paging              = Depends(get_paging)          ?limit= / ?offset=, clamped by the settings

A session token arrives either in the cookie (`WebAPI.SessionCookieName`, what the panel uses) or as
`Authorization: Bearer <token>` (what a script uses). Both are the same opaque token; only its SHA-256 is stored.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import Depends, HTTPException, Path, Query, Request, status
from pydantic import AfterValidator

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.entity.EntityType import parse_ranking_columns
from pulsestats.utils.common import hash_token


def to_naive_utc(moment: datetime | None) -> datetime | None:
    """
    Every datetime in the daemon and in the database is naive UTC (utils.common.utcnow, MySQL DATETIME). A query
    string can say anything - `2026-01-31T00:00:00Z`, `+02:00`, or no offset at all - so an offset is converted
    to UTC and dropped here, at the edge. Without it a tz-aware value would reach a comparison against a naive
    column: python raises, and MySQL would silently compare the wrong instant.
    """
    if moment is None or moment.tzinfo is None:
        return moment
    try:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError:                       # year 1 or 9999, and the offset goes past the calendar: a 422
        raise ValueError("this date is out of range") from None


# What every `?since=` / `?until=` filter is declared with:
#
#     since: Annotated[datetime | None, NAIVE_UTC, Query(description="...")] = None
#
# The Query() has to be inside the Annotated next to it. With `since: Moment = Query(None, ...)` FastAPI keeps
# the default as the parameter's only metadata and the validator never runs, which is exactly the silent failure
# this guards against.
NAIVE_UTC = AfterValidator(to_naive_utc)


def get_context(request: Request) -> WebContext:
    context: WebContext | None = getattr(request.app.state, "context", None)
    if context is None:                      # the app was built without a daemon: nothing can be served
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The web API is not attached to a running daemon")
    return context


def session_token(request: Request, context: WebContext) -> str | None:
    cookie = request.cookies.get(context.cookie_name)
    if cookie:
        return cookie
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


async def get_viewer(request: Request, context: WebContext = Depends(get_context)) -> Viewer:
    """
    The viewer of this request. An unknown or expired token is NOT an error: the request continues as the
    anonymous visitor, and the permission check decides. That is what lets the public pages work with the same
    routes as the panel.
    """
    token = session_token(request, context)
    if token:
        viewer = await context.viewer_for_token(hash_token(token))
        if viewer is not None:
            return viewer
    return await context.anonymous()


def require(permission: str) -> Callable[..., Any]:
    """`Depends(require("servers.manage"))`: 401 when nobody is signed in, 403 when the role does not grant it."""

    async def dependency(viewer: Viewer = Depends(get_viewer)) -> Viewer:
        if viewer.can(permission):
            return viewer
        if not viewer.is_authenticated:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Sign in to use this ({permission})")
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({viewer.role_name}) is missing '{permission}'")

    return dependency


def require_any(*permissions: str) -> Callable[..., Any]:
    """
    `Depends(require_any("entities.manage", "servers.manage"))`: any ONE of them is enough.

    For a route that serves several editors rather than one. Uploading a picture is the case: the file ends up
    on an entity, a type, an award, a server or a game, and a role that may edit any of those has to be able to
    put the file somewhere - asking for `entities.manage` to set a server's banner would be an unrelated grant.
    """

    async def dependency(viewer: Viewer = Depends(get_viewer)) -> Viewer:
        if any(viewer.can(permission) for permission in permissions):
            return viewer
        wanted = " or ".join(permissions)
        if not viewer.is_authenticated:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Sign in to use this ({wanted})")
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({viewer.role_name}) is missing '{wanted}'")

    return dependency


def client_ip(request: Request) -> str:
    """
    The client address. Behind a reverse proxy listed in WebAPI.TrustedProxies, uvicorn has already replaced it
    with the one from X-Forwarded-For; the header itself is never read here, since the client controls it.
    """
    return (request.client.host if request.client else "")[:45]


@dataclass
class Paging:
    limit: int
    offset: int


# Deep OFFSETs make MySQL read and throw away every row before them: past this, use a filter or a search instead.
MAX_OFFSET = 10_000


def get_paging(context: WebContext = Depends(get_context), limit: int | None = Query(None, ge=1),
               offset: int = Query(0, ge=0, le=MAX_OFFSET)) -> Paging:
    return Paging(limit=context.clamp_limit(limit), offset=max(0, int(offset)))


async def get_server(
    server_ref: str = Path(..., description="Server id or short_name"),
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_VIEW)),
) -> Any:
    """
    The Server object of `{server_ref}`. A hidden server, or one of a hidden game, is a 404 (not a 403) without
    `hidden.view`: a visitor cannot tell whether it exists.
    """
    server = context.find_server(server_ref)
    if server is None or not context.server_visible(server, viewer.can(perms.PERM_HIDDEN_VIEW)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No server '{server_ref}'")
    return server


def restricted_allowed(viewer: Viewer) -> bool:
    """Whether the viewer sees the staff-only entity types (data.restricted): `hidden.view` sees them too."""
    return viewer.can(perms.PERM_ENTITIES_VIEW_RESTRICTED) or viewer.can(perms.PERM_HIDDEN_VIEW)


def can_see_type(server: Any, entity_type: Any, viewer: Viewer) -> bool:
    """Whether the viewer sees an entity type, its pages and its entities (serializers.type_visible)."""
    return ser.type_visible(entity_type, viewer.can(perms.PERM_HIDDEN_VIEW), restricted_allowed(viewer),
                            server.entity_manager)


def unseen_types(server: Any, viewer: Viewer) -> list[Any]:
    """The entity types the viewer may not see: what a page about every type at once (a period, the awards) leaves out."""
    return [entity_type for entity_type in server.entity_manager.entity_types.values()
            if not can_see_type(server, entity_type, viewer)]


def get_entity_type(server: Any, code: str, viewer: Viewer | None = None) -> Any:
    """
    The entity type `code` of `server`. Given the viewer, a hidden type is a 404 without `hidden.view`, like a
    hidden server, and a staff-only one (data.restricted) without `entities.view_restricted`: the listing leaves
    them out (serializers.sorted_types), and their URLs must not serve them either.
    """
    entity_type = server.entity_manager.get_entity_type(code=code)
    if entity_type is None or (viewer is not None and not can_see_type(server, entity_type, viewer)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"[{server.short_name}] has no entity type '{code}'")
    return entity_type


def web_repository(context: WebContext = Depends(get_context)) -> Any:
    if context.web_repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The panel has no database connection")
    return context.web_repository


# columns of a ranking table a reader may add at once
MAX_EXTRA_COLUMNS = 12


def extra_columns(
    columns: list[str] | None = Query(None, max_length=MAX_EXTRA_COLUMNS,
                                      description="Columns to add to the table, named as data.ranking_columns names "
                                                  "them: a stat (damage), info:country, @playtime, and for a group "
                                                  "member:kills or member_avg:kills. Repeat it. One the table does not "
                                                  "have, or that is hidden, is left out"),
) -> list[tuple[str, str]]:
    """?columns=: what a reader adds to a ranking table for themselves, after the columns everybody sees."""
    try:
        return parse_ranking_columns(columns or [])
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e).replace("data.ranking_columns", "columns")) from None


SORT_INFO = Query(None, max_length=64, description="Rank by this info instead of a stat: a map's cooldown, a player's "
                                                   "country. A number by its size, a text by its letters, a badge by its "
                                                   "place on the ladder; the ones without it come last")


SORT_FAVOURITE = Query(None, max_length=64, description="Rank by how many players have each one as their favourite: the "
                                                        "favourite's name (`group` of GET .../players/favourites: weapon, "
                                                        "map), one that is about this type")


def sortable_info(entity_type: Any, info_key: str | None, include_hidden: bool) -> Any:
    """The info ?sort_info= names, None without one; a hidden one is none of the viewer's."""
    if not info_key:
        return None
    definition = entity_type.infos.get(info_key)
    if definition is None or (definition.is_hidden and not include_hidden):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{info_key}' is not an info of '{entity_type.code}'")
    return definition


# a period filter (#500): a period's id, or <kind>:<what it was about> for every period of that kind about it -
# "map:ze_mako", each time ze_mako was played
PERIOD_FILTER = r"^(\d+|[A-Za-z0-9_.-]+:.+)$"


def split_period_filter(server: Any, value: str) -> tuple[str, str]:
    """('map', 'ze_mako') of "map:ze_mako"; a kind the server does not have is a 400."""
    kind, _, scope = value.partition(":")
    if kind not in server.period_manager.types or not scope:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No period kind '{kind}' on {server.short_name}")
    return kind, scope
