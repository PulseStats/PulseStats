"""
api/web/routes/packs.py

The pack files (#293), the shipped ones of `games/` and the custom ones written from here (api/web/packs.py):
list, read, create, save, copy, delete. They belong to no server - a pack is applied to one with `POST /api/servers/<ref>/apply-pack`, and made out of one with
`POST /api/servers/<ref>/packs/generate` (routes/servers.py) - so they have their own prefix.

Reading and writing both need definitions.manage, the permission that applies one (#365): definitions.view
is public, and the files are an admin's business. Every write is audited.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pulsestats.api.web import packs
from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, require
from pulsestats.api.web.schemas import PackCopyBody, PackCreateBody, PackSaveBody

router = APIRouter(prefix="/api/packs", tags=["packs"])


def _http(error: Exception) -> HTTPException:
    """The one reading of what the file functions raise."""
    if isinstance(error, FileNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, f"No pack '{error.args[0] if error.args else ''}'")
    if isinstance(error, (packs.PackExists, packs.PackInUse, packs.PackShipped)):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    if isinstance(error, PermissionError):
        return HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"the packs folder is not writable: {error}")
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(error))


@router.get("")
async def list_packs(viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE))) -> dict:
    """Every pack file, with what it holds, the pack it extends and the ones that extend it."""
    return {"items": packs.available()}


@router.get("/{name}")
async def read_pack(
    name: str,
    resolved: bool = Query(False, description="The whole pack it stands for, its extends applied"),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """One pack file: as it is written (what the editor edits), or resolved (what a server would get)."""
    try:
        content = packs.read_file(name, resolved)
        return {"pack": packs.pack_name(name), "resolved": resolved, "content": content}
    except (OSError, ValueError) as e:
        raise _http(e) from None


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_pack(
    body: PackCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """A new pack file: blank, built on another one (`extends`), or the `content` given (an uploaded file)."""
    try:
        written = packs.create(body.name, body.content, body.description, body.extends)
    except (OSError, ValueError) as e:
        raise _http(e) from None
    await _audit(context, viewer, request, "pack.create", written, {"extends": body.extends,
                                                                    "uploaded": body.content is not None})
    return {"success": True, **written}


@router.put("/{name}")
async def save_pack(
    name: str,
    body: PackSaveBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """Replace a pack file with `content`. A server it was applied to keeps what it got until it is applied again."""
    try:
        written = packs.save(name, body.content)
    except (OSError, ValueError) as e:
        raise _http(e) from None
    await _audit(context, viewer, request, "pack.save", written)
    return {"success": True, **written}


@router.post("/{name}/copy", status_code=status.HTTP_201_CREATED)
async def copy_pack(
    name: str,
    body: PackCopyBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """`name` under a new name: the same file (`copy`), or a child of it that changes nothing yet (`extend`)."""
    try:
        written = packs.duplicate(name, body.name, body.mode)
    except (OSError, ValueError) as e:
        raise _http(e) from None
    await _audit(context, viewer, request, "pack.copy", written, {"from": packs.pack_name(name), "mode": body.mode})
    return {"success": True, **written}


@router.delete("/{name}")
async def delete_pack(
    name: str,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_DEFINITIONS_MANAGE)),
) -> dict:
    """Delete a pack file; one that other packs extend is a 409. A server it was applied to keeps its schema."""
    try:
        packs.delete(name)
    except (OSError, ValueError) as e:
        raise _http(e) from None
    await _audit(context, viewer, request, "pack.delete", {"pack": packs.pack_name(name)})
    return {"success": True, "pack": packs.pack_name(name)}


async def _audit(context: WebContext, viewer: Viewer, request: Request, action: str, written: dict[str, Any],
                 detail: dict[str, Any] | None = None) -> None:
    await context.audit(viewer, action, f"pack:{written['pack']}",
                        {**(detail or {}), "problems": len(written.get("problems") or [])}, client_ip(request))
