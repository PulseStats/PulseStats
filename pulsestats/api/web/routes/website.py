"""
api/web/routes/website.py

What the public site looks like: its name, its theme, its accent colour and the notice on the dashboard.

These are rows of `pulsestats_settings` like every other setting, under `Website.*` — but they are the one
family **read from the database on every request** rather than from the configuration the daemon loaded when it
started. That is deliberate: an announcement nobody sees until the daemon is restarted is not an announcement,
and a theme is not worth a restart either. Everything else in `pulsestats_settings` decides how the daemon runs
and is read once, on purpose.

`GET` is public. It has to be: a visitor who is not signed in is exactly who the title, the theme and the notice
are for, and the panel asks for it before it knows who is looking. Nothing here is operator information — it is
the text and the colours of the front page. Writing needs `settings.manage`.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_viewer, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import SYSTEM_THEME, WEBSITE_THEMES, WebsiteSettingsBody
from pulsestats.core.Config import Config

router = APIRouter(prefix="/api", tags=["website"])

PREFIX = "Website."

# field in the body -> its setting key, and what the value has to be for the panel to be able to use it
_FIELDS: dict[str, str] = {
    "title": "Website.Title",
    "tagline": "Website.Tagline",
    "logo": "Website.Logo",
    "icon": "Website.Icon",
    "theme": "Website.Theme",
    "theme_forced": "Website.ThemeForced",
    "accent": "Website.Accent",
    "message": "Website.Message",
    "message_tone": "Website.MessageTone",
    "show_games": "Website.ShowGames",
    "show_charts": "Website.ShowCharts",
}

_HEX_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _payload(stored: dict[str, Any]) -> dict[str, Any]:
    """The stored rows (falling back to the defaults) in the shape the panel reads."""
    defaults = Config.flat_defaults()

    def value(key: str) -> Any:
        return stored.get(key, defaults.get(key))

    # A theme that is not one any more (a panel that dropped it, a row written by hand) is "system" rather than
    # an id the stylesheet has no block for - which would paint the default dark theme under another name -
    # and it is not forced either: forcing a theme nobody can see is forcing nothing.
    theme = str(value("Website.Theme") or SYSTEM_THEME)
    known = theme == SYSTEM_THEME or theme in WEBSITE_THEMES
    return {
        "title": str(value("Website.Title") or "PulseStats"),
        "tagline": str(value("Website.Tagline") or ""),
        "logo": str(value("Website.Logo") or ""),
        "icon": str(value("Website.Icon") or ""),
        "theme": theme if known else SYSTEM_THEME,
        "theme_forced": known and bool(value("Website.ThemeForced")),
        "accent": str(value("Website.Accent") or ""),
        "message": str(value("Website.Message") or ""),
        "message_tone": str(value("Website.MessageTone") or "info"),
        "show_games": bool(value("Website.ShowGames")),
        "show_charts": bool(value("Website.ShowCharts")),
    }


async def _stored(context: WebContext, repository: WebRepository) -> dict[str, Any]:
    rows = await context.run(repository.list_settings)
    return {row["setting_key"]: row["setting_value"] for row in rows if str(row["setting_key"]).startswith(PREFIX)}


@router.get("/website")
async def get_website(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    How the site presents itself. Public, and cached for a few seconds: the panel asks for it on every page
    load, and these rows change about once a month.
    """
    return _payload(await context.cached(("website_settings",), 5.0, _sync_stored, repository))


def _sync_stored(repository: WebRepository) -> dict[str, Any]:
    rows = repository.list_settings()
    return {row["setting_key"]: row["setting_value"] for row in rows if str(row["setting_key"]).startswith(PREFIX)}


@router.put("/website")
async def update_website(
    body: WebsiteSettingsBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Change what the site looks like. Only the fields that were sent are written, and the change is live: the
    next page load reads these rows, with no restart.
    """
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to change")

    accent = fields.get("accent")
    if accent not in (None, "") and not _HEX_COLOUR.match(str(accent).strip()):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "The accent colour is a hex colour like #4c8dff, or empty for the built-in one")

    changed: dict[str, Any] = {}
    for field, raw in fields.items():
        key = _FIELDS.get(field)
        if key is None:
            continue
        value = raw.strip() if isinstance(raw, str) else raw
        # the row may not exist yet (a database written before these settings did): create it rather than
        # answering "restart the daemon once", which for a theme would be an absurd thing to ask
        if not await context.run(repository.update_setting, key, value):
            await context.run(repository.create_setting, key, value, Config.DESCRIPTIONS.get(key))
        changed[key] = value

    context.invalidate(("website_settings",))
    await context.audit(viewer, "website.update", "website", changed, client_ip(request))
    return {"success": True, "changed": changed, **_payload(await _stored(context, repository))}
