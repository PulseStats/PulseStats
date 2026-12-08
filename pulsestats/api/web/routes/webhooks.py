"""
api/web/routes/webhooks.py

A server's webhooks: where its closed periods' awards are posted - a community's Discord channel, or any URL that
takes JSON (utils/webhooks.py does the posting; the daemon does it the moment a period closes).

Everything here needs `servers.manage`, the permission that already holds a server's other secret (its token):
a webhook URL is a credential - whoever has it posts in that channel - so it is written here and never read back.
Every answer carries `url_masked` instead (serializers.webhook_row), and the audit log names a webhook the same way.

`POST .../webhooks/{id}/test` sends a made-up week with one award through the webhook's own format, so an operator
sees the real layout in their channel before the first real week ends. It answers 200 either way, with `ok` and
the `error` Discord gave, because "your webhook was deleted" is the answer the button is for, not a failure of it.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_server, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import WebhookCreateBody, WebhookUpdateBody
from pulsestats.api.web.serializers import webhook_row
from pulsestats.utils import webhooks

router = APIRouter(prefix="/api/servers", tags=["webhooks"])


def _check_kinds(server: Any, kinds: list[str] | None, stored: Any = None) -> str | None:
    """
    The kinds as stored (NULL: every kind), refusing a kind the server does not declare: it would never post.
    Those the webhook already has (`stored`) are kept: its period type may have been deleted since, and that must
    not block a new name or a new URL.
    """
    if not kinds:
        return None
    known = {*server.period_manager.types, *webhooks.parse_kinds(stored)}
    unknown = [kind for kind in kinds if kind not in known]
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"[{server.short_name}] has no period type {', '.join(repr(k) for k in unknown)}")
    return webhooks.stored_kinds(kinds)


async def _assert_name_free(context: WebContext, repository: WebRepository, server_id: int, name: str,
                            webhook_id: int | None = None) -> None:
    """uq_webhook_name: a clear 409 instead of the IntegrityError (500) of the INSERT/UPDATE."""
    rows = await context.run(repository.list_webhooks, server_id)
    if any(row["name"] == name and int(row["id"]) != webhook_id for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A webhook named '{name}' already exists")


async def _webhook(context: WebContext, repository: WebRepository, server: Any, webhook_id: int) -> dict[str, Any]:
    row = await context.run(repository.get_webhook, webhook_id, server.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such webhook")
    return row


@router.get("/{server_ref}/webhooks")
async def list_webhooks(
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Every webhook of the server, by name, with the result of its last post. URLs masked."""
    rows = await context.run(repository.list_webhooks, server.id)
    return {"items": [webhook_row(row) for row in rows], "formats": list(webhooks.FORMATS)}


@router.post("/{server_ref}/webhooks", status_code=status.HTTP_201_CREATED)
async def create_webhook(
    body: WebhookCreateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    fields = body.model_dump()
    fields["period_kinds"] = _check_kinds(server, body.period_kinds)
    await _assert_name_free(context, repository, server.id, body.name)
    webhook_id = await context.run(repository.create_webhook, server.id, **fields)
    await context.audit(viewer, "webhook.create", f"server:{server.short_name}/{body.name}",
                        {"url": webhooks.mask_url(body.url), "format": body.format,
                         "period_kinds": fields["period_kinds"]}, client_ip(request))
    return webhook_row(await _webhook(context, repository, server, webhook_id))


@router.patch("/{server_ref}/webhooks/{webhook_id}")
async def update_webhook(
    webhook_id: int,
    body: WebhookUpdateBody,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Change what was sent. `url` left out keeps the stored one - the panel never has it to send back - and
    `period_kinds: []` is "every kind", the same as on a create.
    """
    row = await _webhook(context, repository, server, webhook_id)
    fields = body.model_dump(exclude_unset=True)
    nulls = [key for key in ("name", "url", "format", "is_active") if key in fields and fields[key] is None]
    if nulls:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{', '.join(nulls)} cannot be null")
    if "period_kinds" in fields:
        fields["period_kinds"] = _check_kinds(server, fields["period_kinds"], row.get("period_kinds"))
    if "name" in fields and fields["name"] != row["name"]:
        await _assert_name_free(context, repository, server.id, fields["name"], webhook_id)
    await context.run(repository.update_webhook, webhook_id, **fields)
    detail = {key: value for key, value in fields.items() if key != "url"}
    if "url" in fields:
        detail["url"] = webhooks.mask_url(fields["url"])
    await context.audit(viewer, "webhook.update", f"server:{server.short_name}/{row['name']}", detail,
                        client_ip(request))
    return webhook_row(await _webhook(context, repository, server, webhook_id))


@router.delete("/{server_ref}/webhooks/{webhook_id}")
async def delete_webhook(
    webhook_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    row = await _webhook(context, repository, server, webhook_id)
    await context.run(repository.delete_webhook, webhook_id)
    await context.audit(viewer, "webhook.delete", f"server:{server.short_name}/{row['name']}",
                        {"url": webhooks.mask_url(row.get("url"))}, client_ip(request))
    return {"deleted": True}


@router.post("/{server_ref}/webhooks/{webhook_id}/test")
async def test_webhook(
    webhook_id: int,
    request: Request,
    context: WebContext = Depends(get_context),
    server: Any = Depends(get_server),
    viewer: Viewer = Depends(require(perms.PERM_SERVERS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Post a test message now, whether the webhook is on or not (testing one before turning it on is the point).
    The result is stored like a real post's, so the list says "worked" or why not afterwards too.
    """
    row = await _webhook(context, repository, server, webhook_id)
    announcement = webhooks.sample_announcement(server.name, server.short_name)
    ok, error = await context.run(webhooks.send, row["url"], webhooks.payload(row.get("format"), announcement))
    await context.run(repository.record_webhook_result, webhook_id, ok, error)
    await context.audit(viewer, "webhook.test", f"server:{server.short_name}/{row['name']}",
                        {"ok": ok, "error": error}, client_ip(request))
    return {"ok": ok, "error": error, "webhook": webhook_row(await _webhook(context, repository, server, webhook_id))}
