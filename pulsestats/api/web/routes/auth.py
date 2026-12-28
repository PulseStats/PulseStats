"""
api/web/routes/auth.py

Signing in and out, and what the panel asks for first: `GET /api/auth/me` tells it who the viewer is and which
permissions to render (the anonymous visitor included, so the public pages know what they may show).

A login creates a row in `pulsestats_web_sessions` and sets the session cookie. The token is also returned in the
body for a script that cannot keep cookies; only its SHA-256 is stored, so a stolen database cannot be used to
sign in. Failed logins are counted per address and per address and username (`WebAPI.MaxLoginAttemptsPerMinute`,
security.LoginThrottle); a username under attack from many addresses never locks its owner out. The current password
asked for by a password change is counted the same way: a session left open is not a way to search for it.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web import serializers as ser
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, get_viewer, session_token, web_repository
from pulsestats.api.web.repository import WebRepository
from pulsestats.api.web.schemas import LoginBody, PasswordChangeBody
from pulsestats.api.web.security import (
    hash_password,
    needs_rehash,
    new_session_token,
    verify_password,
    verify_password_or_dummy,
)
from pulsestats.utils.common import hash_token, utcnow

logger = logging.getLogger("pulsestats.webapi")

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me")
async def me(viewer: Viewer = Depends(get_viewer)) -> dict:
    """Who is asking, and everything their role grants (the panel renders itself from `permissions`)."""
    return viewer.to_dict()


@router.get("/permissions")
async def permission_catalog() -> dict:
    """The permission catalog, so the panel's role editor is never out of sync with the API."""
    return {"groups": perms.CATALOG, "all": list(perms.ALL_PERMISSIONS)}


@router.post("/login")
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    context: WebContext = Depends(get_context),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    ip = client_ip(request)
    # counted before the first await, so parallel requests see each other (LoginThrottle)
    attempt = context.throttle.begin(ip, body.username)
    if attempt is None:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-ins, try again in a minute")
    try:
        # A couple of sign-ins at a time (context.login_slots): a burst queues here instead of filling the panel's
        # threads and connections with PBKDF2, which would stall every other page of the website meanwhile.
        async with context.login_slots:
            user = await context.run(repository.get_user_by_username, body.username)
            # MySQL ignores spaces at the end of a name (and more, depending on the column's collation), the throttle
            # does not: a name it counts apart must not open the account, or each spelling buys more guesses at it.
            if user is not None and user["username"].lower() != body.username.lower():
                user = None
            # The same message and the same work (PBKDF2 against a dummy hash) for "no such user" and "wrong
            # password": a caller cannot probe usernames, by the answer or by its timing. The hashing runs off the
            # event loop.
            stored = user["password_hash"] if user is not None else None
            valid = await context.run(verify_password_or_dummy, body.password, stored)
        if not valid:
            attempt.failed()
            logger.info("Panel: failed sign-in for '%s' from %s", body.username, ip)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password")
        if not user["is_active"]:
            attempt.failed()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled")
        if not perms.has_permission(user["role_permissions"], perms.PERM_PANEL_VIEW):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"The role '{user['role_name']}' cannot use the panel")
        attempt.succeeded()
    finally:
        attempt.release()                   # an error, or the role above: not a guess, the count is taken back

    if needs_rehash(user["password_hash"]):
        await context.run(repository.set_password, int(user["id"]), await context.run(hash_password, body.password))

    token, token_hash = new_session_token()
    expires_at = utcnow() + context.session_ttl
    session_id = await context.run(repository.create_session, int(user["id"]), token_hash, expires_at, ip,
                                   request.headers.get("user-agent", ""))
    await context.run(repository.touch_login, int(user["id"]), utcnow())

    max_age = int(context.session_ttl.total_seconds()) if body.remember else None
    # Secure whenever the browser came over HTTPS: directly, or through a reverse proxy listed in
    # WebAPI.TrustedProxies, whose X-Forwarded-Proto uvicorn has already turned into the request's scheme.
    # SessionCookieSecure forces it for a proxy that does not say.
    response.set_cookie(
        context.cookie_name, token, max_age=max_age, httponly=True, samesite="lax",
        secure=bool(context.setting("SessionCookieSecure", False)) or request.url.scheme == "https",
    )
    viewer = Viewer(
        username=user["username"], role_name=user["role_name"], granted=list(user["role_permissions"]),
        user_id=int(user["id"]), session_id=session_id, display_name=user.get("display_name") or user["username"],
        email=user.get("email"), steam_id=user.get("steam_id"),
    )
    await context.audit(viewer, "auth.login", f"user:{user['username']}", ip=ip)
    logger.info("Panel: '%s' signed in from %s", user["username"], ip)
    return {"token": token, "expires_at": expires_at.isoformat() + "Z", "user": viewer.to_dict()}


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    token = session_token(request, context)
    if token:
        await context.run(repository.delete_session, hash_token(token))
    response.delete_cookie(context.cookie_name)
    return {"success": True}


@router.get("/sessions")
async def my_sessions(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """The viewer's own active sessions (where they are signed in), newest activity first."""
    if not viewer.is_authenticated:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first")
    rows = await context.run(repository.list_sessions, viewer.user_id)
    return {"items": [
        {
            "id": int(row["id"]),
            "ip": row["ip"],
            "user_agent": row["user_agent"],
            "created_at": ser.iso(row["created_at"]),
            "last_seen": ser.iso(row["last_seen"]),
            "expires_at": ser.iso(row["expires_at"]),
            "current": int(row["id"]) == viewer.session_id,
        }
        for row in rows
    ]}


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: int,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Sign out one of the viewer's own sessions (another browser, a leftover script)."""
    if not viewer.is_authenticated:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first")
    deleted = await context.run(repository.delete_session_by_id, session_id, viewer.user_id)
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such session")
    return {"success": True}


@router.post("/password")
async def change_password(
    body: PasswordChangeBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(get_viewer),
    repository: WebRepository = Depends(web_repository),
) -> dict:
    """Change the viewer's own password; by default every other session is signed out."""
    if not viewer.is_authenticated:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first")
    ip = client_ip(request)
    # the same limits as a sign-in (login() above): it is the same guess, and the same slow hash
    attempt = context.throttle.begin(ip, viewer.username)
    if attempt is None:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong passwords, try again in a minute")
    try:
        async with context.login_slots:
            user = await context.run(repository.get_user, viewer.user_id)
            valid = user is not None and await context.run(verify_password, body.current_password,
                                                           user["password_hash"])
        if not valid:
            attempt.failed()
            logger.info("Panel: wrong current password for '%s' from %s", viewer.username, ip)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "The current password is wrong")
        attempt.succeeded()
    finally:
        attempt.release()                   # an error: not a guess, the count is taken back
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The new password must be different")

    await context.run(repository.set_password, viewer.user_id, await context.run(hash_password, body.new_password))
    if body.logout_other_sessions:
        await context.run(repository.delete_user_sessions, viewer.user_id, viewer.session_id)
    await context.audit(viewer, "auth.password", f"user:{viewer.username}", ip=ip)
    return {"success": True}
