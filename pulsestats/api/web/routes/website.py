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

The themes an operator imports (#229) are here too: `Website.CustomThemes` holds their source, `GET /api/website`
lists them (id, name, base) and `GET /api/website/themes.css` serves them compiled, for everybody. What a theme
file may say, and how it is kept to its theme, is api/web/themes.py.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_viewer, require, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web import themes as custom_themes
from pulsestats.api.web.schemas import (
    SYSTEM_THEME,
    WEBSITE_THEMES,
    CustomThemeBody,
    CustomThemePreviewBody,
    WebsiteSettingsBody,
)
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
    "page_sections": "Website.PageSections",
    "fold_game_servers": "Website.FoldGameServers",
    "activity_days": "Website.ActivityDays",
    "activity_grace_days": "Website.ActivityGraceDays",
    "activity_decay_per_day": "Website.ActivityDecayPerDay",
}

# the Activity bar's numbers (#315), each within what makes a bar: a window of at least a day, a grace of none to a
# year, and a fall of 0 (never empties) to 100 percent a day
ACTIVITY_LIMITS = {"activity_days": (1, 365), "activity_grace_days": (0, 365), "activity_decay_per_day": (0, 100)}


def _bounded(value: Any, default: int, low: int, high: int) -> int:
    """A stored number of the Activity bar, or its default when the row holds something else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(max(low, min(high, value)))


def activity_settings(stored: dict[str, Any]) -> tuple[int, int, int]:
    """(days, grace days, percent lost per day away) of the players' Activity bar, from the Website.* rows."""
    defaults = Config.flat_defaults()
    out = []
    for field, (low, high) in ACTIVITY_LIMITS.items():
        key = _FIELDS[field]
        out.append(_bounded(stored.get(key, defaults.get(key)), int(defaults.get(key) or 0), low, high))
    return out[0], out[1], out[2]


async def activity(context: WebContext, repository: WebRepository) -> tuple[int, int, int]:
    """The Activity bar's numbers as the admin set them (Website page), read with the site's other settings."""
    return activity_settings(await context.cached(("website_settings",), 5.0, _sync_stored, repository))

# The pages whose sections an operator arranges, and how each section can be shown. Which sections exist is the
# panel's business (it draws them): the daemon only checks the shape, so a panel with a new section needs no
# daemon change, and the panel drops an id it does not know.
_SECTION_PAGES = ("dashboard", "server")
_SECTION_MODES = ("shown", "folded", "hidden")
_SECTION_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _page_sections(raw: Any) -> dict[str, list[dict[str, str]]]:
    """`Website.PageSections` as the panel reads it; anything else (a row written by hand) is {}."""
    try:
        return _check_page_sections(raw)
    except ValueError:
        return {}


def _check_page_sections(raw: Any) -> dict[str, list[dict[str, str]]]:
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict) or not set(raw) <= set(_SECTION_PAGES):
        raise ValueError(f"page_sections is an object of {', '.join(_SECTION_PAGES)}")
    checked: dict[str, list[dict[str, str]]] = {}
    for page, sections in raw.items():
        if not isinstance(sections, list) or len(sections) > 40:
            raise ValueError(f"page_sections.{page} is a list of at most 40 sections")
        seen: set[str] = set()
        rows = []
        for section in sections:
            if not isinstance(section, dict) or set(section) != {"id", "mode"} \
                    or not isinstance(section["id"], str) or not _SECTION_ID.match(section["id"]) \
                    or section["mode"] not in _SECTION_MODES or section["id"] in seen:
                raise ValueError(f'page_sections.{page}: each section is {{"id": "<id>", "mode": '
                                 f'"{"|".join(_SECTION_MODES)}"}}, once each')
            seen.add(section["id"])
            rows.append({"id": section["id"], "mode": section["mode"]})
        checked[page] = rows
    return checked


_HEX_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _payload(stored: dict[str, Any]) -> dict[str, Any]:
    """The stored rows (falling back to the defaults) in the shape the panel reads."""
    defaults = Config.flat_defaults()

    def value(key: str) -> Any:
        return stored.get(key, defaults.get(key))

    # A theme that is not one any more (a panel that dropped it, a row written by hand) is "system" rather than
    # an id the stylesheet has no block for - which would paint the default dark theme under another name -
    # and it is not forced either: forcing a theme nobody can see is forcing nothing.
    imported = custom_themes.stored_themes(stored.get(custom_themes.SETTING_KEY))
    theme = str(value("Website.Theme") or SYSTEM_THEME)
    known = theme in _theme_ids(imported)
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
        # which sections the dashboard and a server page show, in what order, folded or not; {} = the panel's defaults
        "page_sections": _page_sections(value("Website.PageSections")),
        "fold_game_servers": bool(value("Website.FoldGameServers")),
        # the players' Activity bar (#315): its window, its grace days and what it loses every day away
        **dict(zip(ACTIVITY_LIMITS, activity_settings(stored), strict=True)),
        # the imported themes (#229): what the picker and the Website page list; their CSS is themes.css, and
        # the version tells the panel whether the copy it cached is still that
        "custom_themes": [custom_themes.summary(entry) for entry in imported],
        "custom_themes_version": custom_themes.version(imported),
    }


def _theme_ids(imported: list[dict[str, Any]]) -> set[str]:
    """Every id `Website.Theme` may hold: system, the built-in themes and the imported ones."""
    return {SYSTEM_THEME, *WEBSITE_THEMES, *(entry["id"] for entry in imported)}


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

    if "theme" in fields:
        imported = custom_themes.stored_themes((await _stored(context, repository)).get(custom_themes.SETTING_KEY))
        if fields["theme"] not in _theme_ids(imported):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"There is no theme '{fields['theme']}': system, a built-in theme or an imported one")

    accent = fields.get("accent")
    if accent not in (None, "") and not _HEX_COLOUR.match(str(accent).strip()):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "The accent colour is a hex colour like #4c8dff, or empty for the built-in one")

    for field, (low, high) in ACTIVITY_LIMITS.items():
        if field in fields and fields[field] is not None and not low <= fields[field] <= high:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{field} is a whole number from {low} to {high}")

    if "page_sections" in fields:
        try:
            fields["page_sections"] = _check_page_sections(fields["page_sections"])
        except ValueError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error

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


# ---- imported themes (#229) ---------------------------------------------------------------------------

def _sync_stylesheet(repository: WebRepository) -> tuple[str, str]:
    imported = custom_themes.stored_themes(_sync_stored(repository).get(custom_themes.SETTING_KEY))
    return custom_themes.version(imported), custom_themes.full_stylesheet(imported)


@router.get("/website/themes.css")
async def get_custom_stylesheet(
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> Response:
    """
    Every imported theme, compiled into one stylesheet. Public like `GET /api/website`: a visitor who picked an
    imported theme has to be able to paint it. The ETag is the version `GET /api/website` announces, so a
    browser that has it gets a 304.
    """
    version, css = await context.cached(("website_themes_css",), 5.0, _sync_stylesheet, repository)
    etag = f'"{version or "none"}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(css, media_type="text/css; charset=utf-8", headers=headers)


async def _imported(context: WebContext, repository: WebRepository) -> list[dict[str, Any]]:
    return custom_themes.stored_themes((await _stored(context, repository)).get(custom_themes.SETTING_KEY))


async def _save_imported(context: WebContext, repository: WebRepository, imported: list[dict[str, Any]]) -> None:
    key = custom_themes.SETTING_KEY
    if not await context.run(repository.update_setting, key, imported):
        await context.run(repository.create_setting, key, imported,
                          "The themes imported on the Website page (edit them there, not here).")
    context.invalidate(("website_settings",))
    context.invalidate(("website_themes_css",))


def _checked(body: CustomThemeBody | CustomThemePreviewBody) -> custom_themes.CompiledTheme:
    try:
        return custom_themes.compile_theme(body.css)
    except custom_themes.ThemeError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.post("/website/themes/preview")
async def preview_custom_theme(
    body: CustomThemePreviewBody,
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
) -> dict:
    """
    Check a theme without saving it, and hand back what it compiles to under the id `custom-preview`: the
    Website page shows it on a sample before anybody gets it. A problem is a 400 with its line.
    """
    compiled = _checked(body)
    return {
        "css": custom_themes.stylesheet("custom-preview", "preview", compiled),
        "variables": len(compiled.variables),
        "rules": len(compiled.scoped) + len(compiled.global_rules),
    }


@router.get("/website/themes/{theme_id}")
async def get_custom_theme(
    theme_id: str,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_VIEW)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """An imported theme with its source, to edit it or to download it again."""
    for entry in await _imported(context, repository):
        if entry["id"] == theme_id:
            return entry
    raise HTTPException(status.HTTP_404_NOT_FOUND, "No such theme")


@router.post("/website/themes", status_code=status.HTTP_201_CREATED)
async def create_custom_theme(
    body: CustomThemeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Import a theme. Its id is made from its name (`custom-<name>`) and never changes afterwards."""
    _checked(body)
    imported = await _imported(context, repository)
    if len(imported) >= custom_themes.MAX_THEMES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"There are already {custom_themes.MAX_THEMES} imported themes: delete one first")
    entry = {
        "id": custom_themes.new_id(body.label, {item["id"] for item in imported}),
        "label": body.label.strip(),
        "base": body.base,
        "description": body.description.strip(),
        "css": body.css,
        "updated_at": _now(),
    }
    imported.append(entry)
    await _save_imported(context, repository, imported)
    await context.audit(viewer, "website.theme.create", "website", {"id": entry["id"], "label": entry["label"]},
                        client_ip(request))
    return entry


@router.put("/website/themes/{theme_id}")
async def update_custom_theme(
    theme_id: str,
    body: CustomThemeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Replace an imported theme's name, base, description and CSS. Visitors who use it get the new one."""
    _checked(body)
    imported = await _imported(context, repository)
    for entry in imported:
        if entry["id"] == theme_id:
            entry.update(label=body.label.strip(), base=body.base, description=body.description.strip(),
                         css=body.css, updated_at=_now())
            await _save_imported(context, repository, imported)
            await context.audit(viewer, "website.theme.update", "website", {"id": theme_id, "label": entry["label"]},
                                client_ip(request))
            return entry
    raise HTTPException(status.HTTP_404_NOT_FOUND, "No such theme")


@router.delete("/website/themes/{theme_id}")
async def delete_custom_theme(
    theme_id: str,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require(perms.PERM_SETTINGS_MANAGE)),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """
    Delete an imported theme. When it was the site's default, the default goes back to the shipped one (Armory)
    and is no longer
    forced: forcing a theme that does not exist would force nothing. A visitor who had picked it gets the
    site's default (the panel drops an id it does not know).
    """
    imported = await _imported(context, repository)
    kept = [entry for entry in imported if entry["id"] != theme_id]
    if len(kept) == len(imported):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such theme")
    await _save_imported(context, repository, kept)
    stored = await _stored(context, repository)
    reset = stored.get("Website.Theme") == theme_id
    if reset:
        await context.run(repository.update_setting, "Website.Theme", Config.flat_defaults()["Website.Theme"])
        await context.run(repository.update_setting, "Website.ThemeForced", False)
        context.invalidate(("website_settings",))
    await context.audit(viewer, "website.theme.delete", "website", {"id": theme_id, "default_reset": reset},
                        client_ip(request))
    return {"success": True, "default_reset": reset}
