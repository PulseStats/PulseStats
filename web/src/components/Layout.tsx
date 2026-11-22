/**
 * The frame around every page: the sidebar (server picker + navigation), the theme toggle and who is signed in.
 *
 * The navigation is built from permissions, so a Moderator simply does not see Settings or Users. The server
 * picker remembers the last server in localStorage: the server-scoped pages are the ones people live in. On a
 * phone the sidebar is an off-canvas drawer behind a menu button in a compact top bar.
 */
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useMatch, useNavigate } from "react-router-dom";

import { serverPath } from "../api/client";
import Footer from "./Footer";
import { useAuth } from "../auth/AuthContext";
import { useApi, useStored } from "../hooks/useApi";
import { useSite } from "../site/SiteContext";
import type { EntityTypeSummary, ServerSummary, WebsiteSettings } from "../api/types";
import {
  IconAudit,
  IconAwards,
  IconClose,
  IconConfig,
  IconDashboard,
  IconEvents,
  IconGames,
  IconMenu,
  IconPeriods,
  IconPlayers,
  IconRoles,
  IconSchedules,
  IconServer,
  IconSettings,
  IconTheme,
  IconTypes,
  IconUsers,
  IconWebsite,
} from "./icons";
import {
  Badge,
  Banner,
  imageSource,
  isBrowsableType,
  OnlineDot,
  PageErrorBoundary,
  Spinner,
  Thumb,
} from "./ui";

interface NavItem {
  to: string;
  label: string;
  icon: ReactNode;
  /** One permission, or a list of which any one is enough. */
  permission?: string | string[];
  /** `end` on a route that is also the prefix of its children (a server's overview). */
  end?: boolean;
  /** A nested list under this item: the server's entity types under "Entity types". */
  children?: { to: string; label: string; image?: string | null }[];
}

type Theme = "light" | "dark" | null;     // null = follow the system (prefers-color-scheme)
const THEME_LABEL = { system: "Default", light: "Light", dark: "Dark" } as const;
const NEXT_THEME: Record<string, Theme> = { system: "light", light: "dark", dark: null };

/** `/login?next=<here>`, so signing in comes back to the page that needed it. */
export function loginHref(location: { pathname: string; search: string }): string {
  const here = `${location.pathname}${location.search}`;
  return here === "/" || here.startsWith("/login") ? "/login" : `/login?next=${encodeURIComponent(here)}`;
}

export default function Layout() {
  const auth = useAuth();
  const { me, signedIn, can, logout } = auth;
  const { site } = useSite();
  const navigate = useNavigate();
  const location = useLocation();
  const serverMatch = useMatch("/servers/:serverRef/*");
  const [theme, setTheme] = useStored<Theme>("pulsestats.theme", null);
  const [lastServer, setLastServer] = useStored<string | null>("pulsestats.server", null);
  const [menuOpen, setMenuOpen] = useState(false);

  const servers = useApi<{ items: ServerSummary[] }>(can("servers.view") ? "/api/servers" : null, undefined, {
    refreshMs: 30000,
  });

  // The theme lives on <html> (index.html sets it before the first paint; this keeps it in sync afterwards).
  // Two layers: the operator's default for anyone who has never chosen, and this visitor's own stored choice,
  // which always wins. Clearing the choice ("System") hands them back to whatever the operator set.
  const effectiveTheme = theme ?? (site.theme === "system" ? null : site.theme);
  useEffect(() => {
    if (effectiveTheme === "light" || effectiveTheme === "dark") {
      document.documentElement.dataset.theme = effectiveTheme;
    } else {
      delete document.documentElement.dataset.theme;
    }
  }, [effectiveTheme]);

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
    reference === null
      ? undefined
      : items.find((server) => server.short_name === reference || String(server.id) === reference);
  const routeRef = serverMatch?.params.serverRef ?? null;
  const routeServer = find(routeRef);

  // the remembered server follows the one being looked at...
  useEffect(() => {
    if (routeServer && routeServer.short_name !== lastServer) setLastServer(routeServer.short_name);
  }, [routeServer, lastServer, setLastServer]);

  // ...and is only trusted when it still exists and is visible: otherwise the first visible server
  const fallback = items.find((server) => !server.hidden) ?? items[0];
  const current = routeRef ?? (servers.data ? (find(lastServer)?.short_name ?? fallback?.short_name ?? null) : null);
  const currentServer = routeServer ?? find(current);
  const pickerValue = currentServer?.short_name ?? "";

  // The entity types of the server being looked at, so the sidebar can list them instead of only pointing at
  // the page that lists them. A pack's types ARE the server's menu — maps, weapons, teams, bosses — and hiding
  // them one click away behind the words "Entity types" made the most interesting part of the site invisible.
  const types = useApi<{ items: EntityTypeSummary[] }>(
    current && can("definitions.view") ? serverPath(current, "/entity-types") : null,
  );
  const schemaEditor = can("definitions.manage");
  // `server` is never here (one entity, the one you are looking at) and `player` only for a schema
  // editor, who needs it to define their stats: see isBrowsableType
  const typeItems = (types.data?.items ?? []).filter((type) => isBrowsableType(type, schemaEditor));

  const serverItems: NavItem[] = current
    ? [
        { to: `/servers/${current}`, label: "Overview", icon: <IconServer />, permission: "servers.view", end: true },
        { to: `/servers/${current}/players`, label: "Players", icon: <IconPlayers />, permission: "players.view" },
        { to: `/servers/${current}/types`, label: "Entity types", icon: <IconTypes />, permission: "definitions.view",
          end: true, children: typeItems.map((type) => ({ to: `/servers/${current}/types/${type.code}`,
                                                          label: type.display_name, image: type.type_image })) },
        { to: `/servers/${current}/periods`, label: "Periods", icon: <IconPeriods />, permission: "periods.view" },
        { to: `/servers/${current}/awards`, label: "Awards", icon: <IconAwards />, permission: "periods.view" },
        { to: `/servers/${current}/events`, label: "Events", icon: <IconEvents />,
          // the page also serves a log-only role (events.view without definitions.view)
          permission: ["definitions.view", "events.view"] },
        { to: `/servers/${current}/schedules`, label: "Schedules", icon: <IconSchedules />, permission: "schedules.view" },
        // the API reads and writes the configuration with servers.manage (it holds the token's page too)
        { to: `/servers/${current}/config`, label: "Configuration", icon: <IconConfig />, permission: "servers.manage" },
      ]
    : [];

  const adminItems: NavItem[] = [
    { to: "/website", label: "Website", icon: <IconWebsite />, permission: "settings.view" },
    { to: "/settings", label: "Settings", icon: <IconSettings />, permission: "settings.view" },
    { to: "/users", label: "Panel users", icon: <IconUsers />, permission: "users.view" },
    { to: "/roles", label: "Roles", icon: <IconRoles />, permission: "roles.view" },
    { to: "/audit", label: "Audit log", icon: <IconAudit />, permission: "audit.view" },
  ];

  const allowed = (navItems: NavItem[]) =>
    navItems.filter(
      (item) => !item.permission || [item.permission].flat().some((permission) => can(permission)),
    );
  const themeKey = theme ?? "system";

  // the first /me decides what the whole panel shows: wait for it instead of flashing the visitor's view
  if (auth.loading && !me) {
    return (
      <div className="splash">
        <Spinner label={`Loading ${site.title}…`} />
      </div>
    );
  }

  return (
    <div className="shell">
      <header className="topbar">
        <button
          type="button"
          className="icon-button"
          aria-expanded={menuOpen}
          aria-controls="sidebar"
          aria-label={menuOpen ? "Close the menu" : "Open the menu"}
          onClick={() => setMenuOpen(!menuOpen)}
        >
          {menuOpen ? <IconClose /> : <IconMenu />}
        </button>
        <Link to="/" className="topbar-brand">
          <SiteMark site={site} />
          <span className="truncate">{site.title}</span>
        </Link>
        {currentServer && (
          <span className="muted truncate" style={{ marginLeft: "auto" }}>
            <OnlineDot online={currentServer.is_online} label="" /> {currentServer.name}
          </span>
        )}
      </header>

      {menuOpen && <div className="sidebar-overlay" onClick={() => setMenuOpen(false)} aria-hidden="true" />}

      <aside id="sidebar" className={`sidebar${menuOpen ? " open" : ""}`}>
        <div className="brand">
          <NavLink to="/">
            <SiteMark site={site} />
            <span className="truncate">{site.title}</span>
          </NavLink>
        </div>

        <nav aria-label="Main">
          <NavLink to="/" end className="nav-item">
            <IconDashboard />
            Dashboard
          </NavLink>
          <NavLink to="/games" className="nav-item">
            <IconGames />
            Games
          </NavLink>
        </nav>

        {can("servers.view") && (
          <div className="sidebar-section">
            <label className="side-label" htmlFor="server-picker">
              Server
            </label>
            {servers.loading && !servers.data ? (
              <Spinner label="Loading servers…" />
            ) : (
              <>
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
                {currentServer && (
                  <Link to={`/servers/${currentServer.short_name}`} className="who">
                    <Thumb src={currentServer.thumbnail ?? currentServer.image} name={currentServer.name} size="sm" />
                    <span className="who-name">
                      <strong className="truncate">{currentServer.name}</strong>
                      <span className="muted">
                        <OnlineDot online={currentServer.is_online} label="" />{" "}
                        {currentServer.is_online ? `${currentServer.players_online} online` : "offline"}
                      </span>
                    </span>
                  </Link>
                )}
              </>
            )}
            <nav aria-label="Server">
              {allowed(serverItems).map((item) => (
                <div key={item.to} className="nav-group">
                  <NavLink to={item.to} end={item.end} className="nav-item">
                    {item.icon}
                    <span className="truncate">{item.label}</span>
                    {item.children && item.children.length > 0 && (
                      <span className="nav-count">{item.children.length}</span>
                    )}
                  </NavLink>
                  {item.children && item.children.length > 0 && (
                    <div className="nav-children">
                      {item.children.map((child) => (
                        <NavLink key={child.to} to={child.to} className="nav-item nav-child">
                          <Thumb src={child.image} name={child.label} size="xs" />
                          <span className="truncate">{child.label}</span>
                        </NavLink>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </nav>
          </div>
        )}

        {allowed(adminItems).length > 0 && (
          <div className="sidebar-section">
            <span className="side-label">Administration</span>
            <nav aria-label="Administration">
              {allowed(adminItems).map((item) => (
                <NavLink key={item.to} to={item.to} className="nav-item">
                  {item.icon}
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </div>
        )}

        <div className="sidebar-foot">
          <button
            type="button"
            className="button ghost small"
            aria-label={`Theme: ${THEME_LABEL[themeKey]}. Switch to ${THEME_LABEL[NEXT_THEME[themeKey] ?? "system"]}`}
            onClick={() => setTheme(NEXT_THEME[themeKey])}
          >
            <IconTheme />
            {THEME_LABEL[themeKey]}
          </button>
          {signedIn ? (
            <div className="who">
              <Thumb src={null} name={me?.display_name || me?.username || "?"} size="sm" rounded />
              <span className="who-name">
                <strong className="truncate">{me?.display_name}</strong>
                <span className="muted">{me?.role}</span>
              </span>
              <button
                type="button"
                className="button quiet small"
                aria-label="Sign out"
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
        <PageErrorBoundary key={location.pathname}>
          <Outlet />
        </PageErrorBoundary>
        <Footer />
      </main>
    </div>
  );
}

/**
 * The site's logo, or the first letter of its name when nobody set one.
 *
 * The letter is not a placeholder to be ashamed of — most installations will never set a logo, so "no logo" has
 * to look deliberate, exactly like `<Thumb>`'s initials. A logo that fails to load falls back to it too.
 */
function SiteMark({ site }: { site: WebsiteSettings }) {
  const [broken, setBroken] = useState(false);
  const href = imageSource(site.logo);
  if (href && !broken) {
    return <img className="mark-image" src={href} alt="" onError={() => setBroken(true)} />;
  }
  return (
    <span className="mark" aria-hidden="true">
      {site.title.trim().charAt(0).toUpperCase() || "P"}
    </span>
  );
}

/**
 * The header of a server-scoped page: its banner (when somebody set an image), the live summary, and whatever
 * actions the page puts next to it.
 */
export function ServerHeader({ server, children }: { server: ServerSummary; children?: ReactNode }) {
  return (
    <Banner src={server.image}>
      <Thumb src={server.thumbnail ?? server.image} name={server.name} size="lg" />
      <div style={{ minWidth: 0, flex: 1 }}>
        <h1 className="truncate">{server.name}</h1>
        <p className="muted">
          <span className="mono">{server.address}</span> · {server.game_short_name} ·{" "}
          <OnlineDot online={server.is_online} />
          {server.is_online && ` · ${server.players_online} player(s)`}
          {server.current_map && ` · ${server.current_map}`}
        </p>
        <div className="row" style={{ marginTop: "0.45rem" }}>
          {server.disabled && <Badge tone="warn">disabled</Badge>}
          {server.hidden && <Badge>hidden</Badge>}
          {children}
        </div>
      </div>
    </Banner>
  );
}
