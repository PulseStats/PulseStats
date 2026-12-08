"""
api/web/routes/users.py

Panel users, roles and the audit log.

Two guards exist so the panel cannot lock itself out, and both are deliberate:
  * the last active Administrator cannot be deleted, disabled or moved to another role;
  * the Administrator role keeps "*" and no role marked `is_system` can be deleted.
A user also cannot delete or disable their own account (ask another administrator).
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import NAIVE_UTC, Paging, client_ip, get_context, get_paging, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.routes.admin import masked_audit_detail
from pulsestats.api.web.schemas import RoleCreateBody, RoleUpdateBody, UserCreateBody, UserUpdateBody
from pulsestats.api.web.security import hash_password

router = APIRouter(prefix="/api", tags=["users"])


def _user_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row.get("display_name") or row["username"],
        "email": row.get("email"),
        "steam_id": row.get("steam_id"),
        "is_active": bool(row.get("is_active")),
        "role_id": int(row["role_id"]),
        "role": row.get("role_name"),
        "last_login_at": ser.iso(row.get("last_login_at")),
        "created_at": ser.iso(row.get("created_at")),
    }


def _role_payload(row: dict[str, Any]) -> dict[str, Any]:
    granted = list(row.get("permissions") or [])
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "description": row.get("description"),
        "permissions": granted,
        "effective_permissions": perms.expand(granted),
        "is_system": bool(row.get("is_system")),
        "users_count": int(row["users_count"]) if row.get("users_count") is not None else None,
        "created_at": ser.iso(row.get("created_at")),
        "updated_at": ser.iso(row.get("updated_at")),
    }


async def _resolve_role(context: WebContext, repository: WebRepository, reference: Any) -> dict[str, Any]:
    """A role given by name or id in a request body."""
    role = None
    if isinstance(reference, int) or (isinstance(reference, str) and reference.isdigit()):
        role = await context.run(repository.get_role, int(reference))
    if role is None and isinstance(reference, str):
        role = await context.run(repository.get_role_by_name, reference)
    if role is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"No role '{reference}'")
    return role


def _assert_covers(viewer: Viewer, permissions: Any, what: str) -> None:
    """Refuse handing out (or acting on) more than the viewer holds: see permissions.covers."""
    if not perms.covers(viewer.granted, list(permissions or [])):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"You cannot {what}: it grants permissions your role does not have")


async def _assert_not_last_administrator(context: WebContext, repository: WebRepository, user: dict[str, Any],
                                         what: str) -> None:
    administrator = await context.run(repository.get_role_by_name, perms.ADMINISTRATOR_ROLE)
    if administrator is None or int(user["role_id"]) != int(administrator["id"]) or not user["is_active"]:
        return
    if await context.run(repository.count_users_with_role, int(administrator["id"]), True) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot {what} the last active administrator (create another one first)")


# ======================================================================================
# Users
# ======================================================================================
@router.get("/users")
async def list_users(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_USERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    rows = await context.run(repository.list_users)
    return {"items": [_user_payload(row) for row in rows]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_USERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    if await context.run(repository.get_user_by_username, body.username) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The username '{body.username}' is taken")
    role = await _resolve_role(context, repository, body.role)
    _assert_covers(viewer, role["permissions"], f"give the role '{role['name']}'")
    password_hash = await context.run(hash_password, body.password)
    user_id = await context.run(
        repository.create_user, body.username, password_hash, int(role["id"]),
        body.display_name or body.username, body.email, body.steam_id, body.is_active,
    )
    await context.audit(viewer, "user.create", f"user:{body.username}", {"role": role["name"]}, client_ip(request))
    row = await context.run(repository.get_user, user_id)
    return _user_payload(row) if row else {"id": user_id}


@router.get("/users/{user_id}")
async def get_user(
    user_id: int,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_USERS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await context.run(repository.get_user, user_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    return _user_payload(row)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: int,
    body: UserUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_USERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    # one change of users at a time: the last-administrator check and the write must not interleave with another one
    async with context.users_lock:
        return await _update_user(user_id, body, request, context, viewer, repository)


async def _update_user(user_id: int, body: UserUpdateBody, request: Request, context: WebContext, viewer: Viewer,
                       repository: WebRepository) -> dict:
    user = await context.run(repository.get_user, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    current_role = await context.run(repository.get_role, int(user["role_id"]))
    _assert_covers(viewer, current_role["permissions"] if current_role else [], f"change '{user['username']}'")

    fields = body.model_dump(exclude_none=True)
    if "role" in fields:
        role = await _resolve_role(context, repository, fields.pop("role"))
        _assert_covers(viewer, role["permissions"], f"give the role '{role['name']}'")
        if int(role["id"]) != int(user["role_id"]):
            await _assert_not_last_administrator(context, repository, user, "change the role of")
        fields["role_id"] = int(role["id"])
    if fields.get("is_active") is False:
        if user_id == viewer.user_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "You cannot disable your own account")
        await _assert_not_last_administrator(context, repository, user, "disable")
    if "username" in fields and fields["username"] != user["username"]:
        if await context.run(repository.get_user_by_username, fields["username"]) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"The username '{fields['username']}' is taken")

    password = fields.pop("password", None)
    if password:
        await context.run(repository.set_password, user_id, await context.run(hash_password, password))
        # a new password invalidates the sessions opened with the old one
        await context.run(repository.delete_user_sessions, user_id, None)
    if fields:
        await context.run(repository.update_user, user_id, **fields)
    if fields.get("is_active") is False:
        await context.run(repository.delete_user_sessions, user_id, None)

    await context.audit(viewer, "user.update", f"user:{user['username']}",
                        {**{k: v for k, v in fields.items()}, "password_changed": bool(password)}, client_ip(request))
    row = await context.run(repository.get_user, user_id)
    return _user_payload(row) if row else {"id": user_id}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_USERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    user = await context.run(repository.get_user, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")
    if user_id == viewer.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot delete your own account")
    role = await context.run(repository.get_role, int(user["role_id"]))
    _assert_covers(viewer, role["permissions"] if role else [], f"delete '{user['username']}'")
    async with context.users_lock:
        await _assert_not_last_administrator(context, repository, user, "delete")
        await context.run(repository.delete_user, user_id)
    await context.audit(viewer, "user.delete", f"user:{user['username']}", ip=client_ip(request))
    return {"success": True}


# ======================================================================================
# Roles
# ======================================================================================
@router.get("/roles")
async def list_roles(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_ROLES_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    rows = await context.run(repository.list_roles)
    return {"items": [_role_payload(row) for row in rows], "catalog": perms.CATALOG}


@router.get("/roles/permissions")
async def role_permissions(viewer: Viewer = Depends(require(perms.PERM_ROLES_VIEW))) -> dict:
    """The catalog the role editor renders: groups, permissions and what each one allows."""
    return {"groups": perms.CATALOG, "all": list(perms.ALL_PERMISSIONS), "wildcard": perms.WILDCARD}


@router.post("/roles", status_code=status.HTTP_201_CREATED)
async def create_role(
    body: RoleCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_ROLES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    if await context.run(repository.get_role_by_name, body.name) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The role '{body.name}' already exists")
    unknown = perms.unknown_permissions(body.permissions)
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown permissions: {', '.join(unknown)}")
    _assert_covers(viewer, body.permissions, f"create the role '{body.name}'")
    role_id = await context.run(repository.create_role, body.name, body.description,
                                perms.normalize(body.permissions))
    await context.audit(viewer, "role.create", f"role:{body.name}", {"permissions": body.permissions},
                        client_ip(request))
    role = await context.run(repository.get_role, role_id)
    return _role_payload(role) if role else {"id": role_id}


@router.patch("/roles/{role_id}")
async def update_role(
    role_id: int,
    body: RoleUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_ROLES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    role = await context.run(repository.get_role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such role")
    fields = body.model_dump(exclude_none=True)
    _assert_covers(viewer, role["permissions"], f"edit the role '{role['name']}'")

    if "name" in fields and fields["name"] != role["name"]:
        if role["is_system"]:
            raise HTTPException(status.HTTP_409_CONFLICT, "A built-in role cannot be renamed")
        if await context.run(repository.get_role_by_name, fields["name"]) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"The role '{fields['name']}' already exists")
    if "permissions" in fields:
        unknown = perms.unknown_permissions(fields["permissions"])
        if unknown:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown permissions: {', '.join(unknown)}")
        fields["permissions"] = perms.normalize(fields["permissions"])
        _assert_covers(viewer, fields["permissions"], f"edit the role '{role['name']}'")
        if role["name"] == perms.ADMINISTRATOR_ROLE and perms.WILDCARD not in fields["permissions"]:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"The {perms.ADMINISTRATOR_ROLE} role must keep '{perms.WILDCARD}'")
    await context.run(repository.update_role, role_id, **fields)
    context.forget_anonymous_role()                 # the anonymous visitor may use this very role
    await context.audit(viewer, "role.update", f"role:{role['name']}", fields, client_ip(request))
    updated = await context.run(repository.get_role, role_id)
    return _role_payload(updated) if updated else {"id": role_id}


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_ROLES_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    role = await context.run(repository.get_role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such role")
    if role["is_system"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "A built-in role cannot be deleted (edit it instead)")
    _assert_covers(viewer, role["permissions"], f"delete the role '{role['name']}'")
    if await context.run(repository.count_users_with_role, role_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Move its users to another role first")
    await context.run(repository.delete_role, role_id)
    context.forget_anonymous_role()
    await context.audit(viewer, "role.delete", f"role:{role['name']}", ip=client_ip(request))
    return {"success": True}


# ======================================================================================
# Audit log
# ======================================================================================
@router.get("/audit")
async def list_audit(
    action: str | None = Query(None, description="Only entries whose action starts with this"),
    username: str | None = Query(None),
    target: str | None = Query(None, description="Only entries whose target contains this"),
    since: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only entries written at or after this moment")] = None,
    until: Annotated[datetime | None, NAIVE_UTC,
                     Query(description="Only entries written at or before this moment")] = None,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_AUDIT_VIEW)),
    repository: WebRepository = Depends(web_repository),
    paging: Paging = Depends(get_paging),
) -> dict:
    """
    The panel's audit log, newest first. `action` is a prefix, so "entity." is every entity action and
    "entity.delete" only the deletions; `target`, `username` and the date range narrow it further.
    """
    rows, total = await context.run(repository.list_audit, paging.limit, paging.offset, action, username, target,
                                    since, until)
    items = [{**ser.with_iso(row, "created_at"), "detail": masked_audit_detail(row.get("target") or "", row["detail"])}
             for row in rows]
    return {"items": items, "total": total, "limit": paging.limit, "offset": paging.offset}
