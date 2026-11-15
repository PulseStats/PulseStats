/**
 * The frame around every page: the sidebar (server picker + navigation), the theme toggle and who is signed in.
 *
 * The navigation is built from permissions, so a Moderator simply does not see Settings or Users. The server
 * picker remembers the last server in localStorage: the server-scoped pages are the ones people live in. On a
 * phone the sidebar is an off-canvas drawer behind a menu button in a compact top bar.
 */
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useMatch, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { useApi, useStored } from "../hooks/useApi";
import type { ServerSummary } from "../api/types";
import { OnlineDot, Spinner } from "./ui";

interface NavItem {
  to: string;
  label: string;
  permission?: string;
}

type Theme = "light" | "dark" | null;     // null = follow the system (prefers-color-scheme)
const THEME_LABEL = { system: "System", light: "Light", dark: "Dark" } as const;
const NEXT_THEME: Record<string, Theme> = { system: "light", light: "dark", dark: null };

/** `/login?next=<here>`, so signing in comes back to the page that needed it. */
export function loginHref(location: { pathname: string; search: string }): string {
  const here = `${location.pathname}${location.search}`;
  return here === "/" || here.startsWith("/login") ? "/login" : `/login?next=${encodeURIComponent(here)}`;
}

export default function Layout() {
  const auth = useAuth();
  const { me, signedIn, can, logout } = auth;
  const navigate = useNavigate();
  const location = useLocation();
  const serverMatch = useMatch("/servers/:serverRef/*");
  const [theme, setTheme] = useStored<Theme>("pulsestats.theme", null);
  const [lastServer, setLastServer] = useStored<string | null>("pulsestats.server", null);
  const [menuOpen, setMenuOpen] = useState(false);

  const servers = useApi<{ items: ServerSummary[] }>(can("servers.view") ? "/api/servers" : null, undefined, {
    refreshMs: 30000,
  });

  // the theme lives on <html> (index.html sets it before the first paint; this keeps it in sync afterwards)
  useEffect(() => {
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
  }, [theme]);

  // the drawer closes when a link is followed and on Escape
  useEffect(() => setMenuOpen(false), [location.pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setMenuOpen(false);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  const items = servers.data?.items ?? [];
  const find = (reference: string | null) =>
    reference === null ? undefined : items.find((server) => server.short_name === reference || String(server.id) === reference);
  const routeRef = serverMatch?.params.serverRef ?? null;
  const routeServer = find(routeRef);

  // the remembered server follows the one being looked at...
  useEffect(() => {
    if (routeServer && routeServer.short_name !== lastServer) setLastServer(routeServer.short_name);
  }, [routeServer, lastServer, setLastServer]);

  // ...and is only trusted when it still exists and is visible: otherwise the first visible server
  const fallback = items.find((server) => !server.hidden) ?? items[0];
  const current = routeRef ?? (servers.data ? (find(lastServer)?.short_name ?? fallback?.short_name ?? null) : null);
  const pickerValue = (routeServer ?? find(current))?.short_name ?? "";

  const serverItems: NavItem[] = current
    ? [
        { to: `/servers/${current}`, label: "Overview", permission: "servers.view" },
        { to: `/servers/${current}/players`, label: "Players", permission: "players.view" },
        { to: `/servers/${current}/types`, label: "Entity types", permission: "definitions.view" },
        { to: `/servers/${current}/periods`, label: "Periods", permission: "periods.view" },
        { to: `/servers/${current}/awards`, label: "Awards", permission: "periods.view" },
        { to: `/servers/${current}/events`, label: "Events", permission: "events.view" },
        { to: `/servers/${current}/schedules`, label: "Schedules", permission: "schedules.view" },
        // the API reads and writes the configuration with servers.manage (it holds the token's page too)
        { to: `/servers/${current}/config`, label: "Configuration", permission: "servers.manage" },
      ]
    : [];

  const adminItems: NavItem[] = [
    { to: "/settings", label: "Settings", permission: "settings.view" },
    { to: "/users", label: "Panel users", permission: "users.view" },
    { to: "/roles", label: "Roles", permission: "roles.view" },
    { to: "/audit", label: "Audit log", permission: "audit.view" },
  ];

  const allowed = (navItems: NavItem[]) => navItems.filter((item) => !item.permission || can(item.permission));
  const themeKey = theme ?? "system";

  // the first /me decides what the whole panel shows: wait for it instead of flashing the visitor's view
  if (auth.loading && !me) {
    return (
      <div className="splash">
        <Spinner label="Loading PulseStats…" />
      </div>
    );
  }

  return (
    <div className="shell">
      <header className="topbar">
        <button
          type="button"
          className="button ghost small"
          aria-expanded={menuOpen}
          aria-controls="sidebar"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          {menuOpen ? "Close menu" : "Menu"}
        </button>
        <Link to="/" className="topbar-brand">
          PulseStats
        </Link>
      </header>

      {menuOpen && <div className="sidebar-overlay" onClick={() => setMenuOpen(false)} aria-hidden="true" />}

      <aside id="sidebar" className={`sidebar${menuOpen ? " open" : ""}`}>
        <div className="brand">
          <NavLink to="/">
            <strong>PulseStats</strong>
          </NavLink>
        </div>

        <nav aria-label="Main">
          <NavLink to="/" end className="nav-item">
            Dashboard
          </NavLink>
          <NavLink to="/games" className="nav-item">
            Games
          </NavLink>
        </nav>

        {can("servers.view") && (
          <>
            <label className="side-label" htmlFor="server-picker">
              Server
            </label>
            {servers.loading && !servers.data ? (
              <Spinner label="Loading servers…" />
            ) : (
              <select
                id="server-picker"
                className="input"
                value={pickerValue}
                onChange={(event) => {
                  setLastServer(event.target.value);
                  navigate(`/servers/${event.target.value}`);
                }}
              >
                {pickerValue === "" && <option value="">Pick a server…</option>}
                {items.map((server) => (
                  <option key={server.id} value={server.short_name}>
                    {server.name}
                    {server.is_online ? "" : " (offline)"}
                  </option>
                ))}
              </select>
            )}
            <nav aria-label="Server">
              {allowed(serverItems).map((item) => (
                <NavLink key={item.to} to={item.to} end={item.label === "Overview"} className="nav-item">
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </>
        )}

        {allowed(adminItems).length > 0 && (
          <>
            <span className="side-label">Administration</span>
            <nav aria-label="Administration">
              {allowed(adminItems).map((item) => (
                <NavLink key={item.to} to={item.to} className="nav-item">
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </>
        )}

        <div className="sidebar-foot">
          <button
            type="button"
            className="button ghost small"
            aria-label={`Theme: ${THEME_LABEL[themeKey]}. Switch to ${THEME_LABEL[NEXT_THEME[themeKey] ?? "system"]}`}
            onClick={() => setTheme(NEXT_THEME[themeKey])}
          >
            Theme: {THEME_LABEL[themeKey]}
          </button>
          {signedIn ? (
            <div className="who">
              <span>
                <strong>{me?.display_name}</strong>
                <br />
                <span className="muted">{me?.role}</span>
              </span>
              <button
                type="button"
                className="button small"
                onClick={async () => {
                  await logout();
                  navigate("/");
                }}
              >
                Sign out
              </button>
            </div>
          ) : (
            <Link to={loginHref(location)} className="button small">
              Sign in
            </Link>
          )}
        </div>
      </aside>

      <main className="content">
        {auth.sessionExpired && (
          <div className="notice warn row" role="alert">
            <span>Your session has ended: you are now browsing as {me?.role || "a visitor"}.</span>
            <Link to={loginHref(location)} className="button small">
              Sign in again
            </Link>
            <button type="button" className="button ghost small" onClick={auth.dismissSessionExpired}>
              Dismiss
            </button>
          </div>
        )}
        {auth.error && (
          <div className="notice warn row" role="alert">
            <span>Could not check your session: {auth.error}</span>
            <button type="button" className="button ghost small" onClick={() => void auth.refresh()}>
              Try again
            </button>
          </div>
        )}
        <Outlet />
      </main>
    </div>
  );
}

/** The server a server-scoped page works on, with the live summary the header shows. */
export function ServerHeader({ server, children }: { server: ServerSummary; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <h1>{server.name}</h1>
        <p className="muted">
          {server.address} · {server.game_short_name} · <OnlineDot online={server.is_online} />
          {server.is_online && ` · ${server.players_online} player(s)`}
          {server.current_map && ` · ${server.current_map}`}
          {server.disabled && " · disabled"}
          {server.hidden && " · hidden"}
        </p>
      </div>
      <div className="row">{children}</div>
    </header>
  );
}
