"""
Every route of the web API says who may use it. A route that forgets `Depends(require(...))` answers everybody, and
nothing else notices: here it has to be in NO_PERMISSION, with the reason.
"""
from __future__ import annotations

import re
from typing import Any, Iterator

from fastapi.routing import APIRoute

from pulsestats.api.web.API import ROUTERS
from tests.WebClient import WebClient
from tests.test_web_api import WebBase

# The routes with no permission of their own, and why.
NO_PERMISSION = {
    ("POST", "/api/auth/login"): "it is how one gets a role",
    ("POST", "/api/auth/logout"): "it only ends the session of whoever asks, and there may be none",
    ("GET", "/api/auth/me"): "it says what the visitor may do, so the website knows what to draw",
    ("GET", "/api/auth/permissions"): "the names of the permissions, the same in every installation",
    ("GET", "/api/auth/sessions"): "one's own sessions, whatever the role: the route asks for an account",
    ("DELETE", "/api/auth/sessions/{session_id}"): "one's own sessions, whatever the role: the route asks for an account",
    ("POST", "/api/auth/password"): "one's own password, whatever the role: the route asks for an account",
    ("GET", "/api/health"): "for a monitor: a status and counts over the servers the viewer sees",
    ("GET", "/api/overview"): "the route asks for games.view or servers.view itself",
    ("GET", "/api/overview/charts"): "the route asks for servers.view or players.view itself",
    ("GET", "/api/website"): "the name, logo and theme of the site, needed before anybody signs in",
    ("GET", "/api/website/themes.css"): "the stylesheet of the site, needed before anybody signs in",
}
# The writes a visitor may send.
OPEN_WRITES = {("POST", "/api/auth/login"), ("POST", "/api/auth/logout")}
# A body is read before a route asks for an account by itself: these need one that is well formed.
BODIES = {"/api/auth/password": {"current_password": "a-password", "new_password": "a-new-password"}}
READS = {"GET", "HEAD"}


def api_routes() -> Iterator[tuple[str, str, APIRoute]]:
    for router in ROUTERS:
        for route in router.routes:
            for method in route.methods:
                yield method, route.path, route


def asks_for_a_permission(dependant: Any) -> bool:
    """Whether require() or require_any() is among the dependencies, or theirs (get_server asks for servers.view)."""
    return (getattr(dependant.call, "__qualname__", "").startswith(("require.", "require_any."))
            or any(asks_for_a_permission(inner) for inner in dependant.dependencies))


class RoutePermissionTests(WebBase):
    async def test_every_route_declares_a_permission_or_is_listed(self):
        without = {(method, path) for method, path, route in api_routes() if not asks_for_a_permission(route.dependant)}
        self.assertEqual(without, set(NO_PERMISSION))

    async def test_no_route_is_added_beside_the_routers(self):
        """What the test above reads is all the API serves."""
        served = {(method.upper(), path) for path, methods in self.app.openapi()["paths"].items() for method in methods
                  if path.startswith("/api/")}
        self.assertEqual(served, {(method, path) for method, path, route in api_routes() if route.include_in_schema})

    async def test_a_visitor_writes_nothing(self):
        """Really asked for: a public permission (servers.view) on a write would pass the first test."""
        visitor = WebClient(self.app)
        writes = [(method, path) for method, path, _route in api_routes()
                  if method not in READS and (method, path) not in OPEN_WRITES]
        self.assertGreater(len(writes), 50)
        for method, path in writes:
            url = re.sub(r"{(\w+)[^}]*}", lambda name: {"server_ref": "test1", "game_ref": "css", "code": "player"}
                         .get(name[1], "1"), path)
            with self.subTest(route=f"{method} {path}"):
                response = await visitor.request(method, url, json_body=BODIES.get(path, {}))
                self.assertIn(response.status, (401, 403), response.text[:200])
