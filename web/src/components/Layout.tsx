/**
 * The frame around every page: the sidebar (server picker + navigation), the theme toggle and who is signed in.
 *
 * The navigation is built from permissions, so a Moderator simply does not see Settings or Users. The server
 * picker remembers the last server in localStorage: the server-scoped pages are the ones people live in.
 */
import type { ReactNode } from "react";
import { NavLink, Outlet, useNavigate, useParams } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { useApi, useStored } from "../hooks/useApi";
import type { ServerSummary } from "../api/types";
import { OnlineDot, Spinner } from "./ui";

interface NavItem {
  to: string;
  label: string;
  permission?: string;
}

export default function Layout() {
  const { me, signedIn, can, logout } = useAuth();
  const navigate = useNavigate();
  const params = useParams();
  const [theme, setTheme] = useStored<"light" | "dark">("pulsestats.theme", "dark");
  const [lastServer, setLastServer] = useStored<string | null>("pulsestats.server", null);

  const servers = useApi<{ items: ServerSummary[] }>(can("servers.view") ? "/api/servers" : null, undefined, {
    refreshMs: 30000,
  });

  document.documentElement.dataset.theme = theme;

  const current = params.serverRef ?? lastServer ?? servers.data?.items[0]?.short_name ?? null;
  const serverItems: NavItem[] = current
    ? [
        { to: `/servers/${current}`, label: "Overview", permission: "servers.view" },
        { to: `/servers/${current}/players`, label: "Players", permission: "players.view" },
        { to: `/servers/${current}/types`, label: "Entity types", permission: "definitions.view" },
        { to: `/servers/${current}/periods`, label: "Periods", permission: "periods.view" },
        { to: `/servers/${current}/awards`, label: "Awards", permission: "periods.view" },
        { to: `/servers/${current}/events`, label: "Events", permission: "events.view" },
        { to: `/servers/${current}/schedules`, label: "Schedules", permission: "schedules.view" },
        { to: `/servers/${current}/config`, label: "Configuration", permission: "servers.view" },
      ]
    : [];

  const adminItems: NavItem[] = [
    { to: "/settings", label: "Settings", permission: "settings.view" },
    { to: "/users", label: "Panel users", permission: "users.view" },
    { to: "/roles", label: "Roles", permission: "roles.view" },
    { to: "/audit", label: "Audit log", permission: "audit.view" },
  ];

  const allowed = (items: NavItem[]) => items.filter((item) => !item.permission || can(item.permission));

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <NavLink to="/">
            <strong>PulseStats</strong>
          </NavLink>
        </div>

        <nav>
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
              <Spinner label="" />
            ) : (
              <select
                id="server-picker"
                className="input"
                value={current ?? ""}
                onChange={(event) => {
                  setLastServer(event.target.value);
                  navigate(`/servers/${event.target.value}`);
                }}
              >
                {(servers.data?.items ?? []).map((server) => (
                  <option key={server.id} value={server.short_name}>
                    {server.is_online ? "● " : "○ "}
                    {server.name}
                  </option>
                ))}
              </select>
            )}
            <nav>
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
            <nav>
              {allowed(adminItems).map((item) => (
                <NavLink key={item.to} to={item.to} className="nav-item">
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </>
        )}

        <div className="sidebar-foot">
          <button className="button ghost small" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          {signedIn ? (
            <div className="who">
              <span>
                <strong>{me?.display_name}</strong>
                <br />
                <span className="muted">{me?.role}</span>
              </span>
              <button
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
            <NavLink to="/login" className="button small">
              Sign in
            </NavLink>
          )}
        </div>
      </aside>

      <main className="content">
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
