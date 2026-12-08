/**
 * The header of a theme laid out across the top (a theme whose definition says `layout: "top"`, themes.ts): in
 * place of the sidebar on a computer, the same navigation as two rows.
 *
 *   the site · Dashboard · Games · Servers ▾ · Administration ▾   [Find a player]  [account ▾]
 *   [the server] Overview · Players ▾ · Entity types ▾ · Periods · Awards · ...
 *
 * The first row is where the visitor can go; the second, when a server is being looked at, is that server's
 * pages as tabs, the nested lists (its clans and countries, its entity types and their sub-types) behind the
 * small arrow beside the tab. The account menu holds who is signed in, the theme picker and signing out. A
 * phone gets the drawer with the sidebar in it, whatever the theme: there is no room for a row of tabs.
 *
 * Every menu is a disclosure button with its list under it, closed by a click elsewhere, Escape (which gives
 * the focus back to the button) or following a link.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";

import type { ServerSummary, WebsiteSettings } from "../api/types";
import { SignInButton } from "../auth/SignIn";
import { IconChevronDown, IconTheme } from "./icons";
import GlobalSearch from "./GlobalSearch";
import type { NavChild, NavItem } from "./Layout";
import { OnlineDot, Thumb } from "./ui";

interface MastheadProps {
  site: WebsiteSettings;
  mark: ReactNode;
  /** The servers of the game being browsed, and what to call them ("Servers", or the game's name). */
  servers: ServerSummary[];
  serversLabel: string;
  currentServer?: ServerSummary;
  /** Only what the visitor may open: the caller filters by permission. */
  serverItems: NavItem[];
  adminItems: NavItem[];
  /** Whether the visitor may search the players of every server (the box beside the account menu). */
  search?: boolean;
  /** The theme picker, or null when the operator forced a theme. */
  themePicker: ReactNode;
  account: { signedIn: boolean; name: string; role: string; onSignOut: () => void };
}

export default function Masthead({
  site,
  mark,
  servers,
  serversLabel,
  currentServer,
  serverItems,
  adminItems,
  search = false,
  themePicker,
  account,
}: MastheadProps) {
  const location = useLocation();
  const inServers = location.pathname.startsWith("/servers/");
  const inAdmin = adminItems.some((item) => location.pathname.startsWith(item.to));

  return (
    <header className="masthead">
      <div className="mh-row">
        <Link to="/" className="mh-brand">
          {mark}
          <span className="truncate">{site.title}</span>
        </Link>
        <nav className="mh-nav" aria-label="Main">
          <NavLink to="/" end className="mh-link">
            Dashboard
          </NavLink>
          <NavLink to="/games" className="mh-link">
            Games
          </NavLink>
          {servers.length > 0 && (
            <Menu label={serversLabel} active={inServers}>
              {servers.map((server) => (
                <NavLink key={server.id} to={`/servers/${server.short_name}`} className="mh-item">
                  <Thumb src={server.thumbnail ?? server.image} name={server.name} size="xs" />
                  <span className="truncate">{server.name}</span>
                  <span className="mh-item-meta">
                    <OnlineDot online={server.is_online} label="" />
                    {server.is_online ? server.players_online : "offline"}
                  </span>
                </NavLink>
              ))}
            </Menu>
          )}
          {adminItems.length > 0 && (
            <Menu label="Administration" active={inAdmin}>
              {adminItems.map((item) => (
                <NavLink key={item.to} to={item.to} className="mh-item">
                  {item.icon}
                  <span>{item.label}</span>
                </NavLink>
              ))}
            </Menu>
          )}
        </nav>
        <div className="mh-end">
          {search && <GlobalSearch className="mh-search" />}
          {account.signedIn ? (
            <Menu
              label={account.name}
              className="mh-account"
              icon={<Thumb src={null} name={account.name || "?"} size="xs" rounded />}
              align="end"
            >
              <div className="mh-who">
                <strong className="truncate">{account.name}</strong>
                <span className="muted">{account.role}</span>
              </div>
              {themePicker && <div className="mh-themes">{themePicker}</div>}
              <button type="button" className="mh-item" onClick={account.onSignOut}>
                Sign out
              </button>
            </Menu>
          ) : (
            <>
              {themePicker && (
                <Menu label="Theme" icon={<IconTheme />} align="end" iconOnly>
                  <div className="mh-themes">{themePicker}</div>
                </Menu>
              )}
              <SignInButton className="button mh-signin" />
            </>
          )}
        </div>
      </div>

      {currentServer && serverItems.length > 0 && (
        <div className="mh-sub">
          <div className="mh-row">
            <Link to={`/servers/${currentServer.short_name}`} className="mh-server" title={currentServer.name}>
              <Thumb src={currentServer.thumbnail ?? currentServer.image} name={currentServer.name} size="xs" />
              <span className="truncate">{currentServer.name}</span>
              <OnlineDot online={currentServer.is_online} label="" />
            </Link>
            <nav className="mh-tabs" aria-label="Server">
              {serverItems.map((item) =>
                item.children && item.children.length > 0 ? (
                  <Menu key={item.to} label={item.label} to={item.to} end={item.end}>
                    <NavLink to={item.to} end={item.end} className="mh-item mh-item-all">
                      {item.icon}
                      <span>All {item.label.toLowerCase()}</span>
                    </NavLink>
                    <ChildLinks items={item.children} />
                  </Menu>
                ) : (
                  <NavLink key={item.to} to={item.to} end={item.end} className="mh-tab">
                    {item.label}
                  </NavLink>
                ),
              )}
            </nav>
          </div>
        </div>
      )}
    </header>
  );
}

/** A nested list in a menu: each entry with its picture, its own entries a step in under it. */
function ChildLinks({ items, depth = 0 }: { items: NavChild[]; depth?: number }) {
  return (
    <>
      {items.map((child) => (
        <div key={child.to} className="mh-group">
          <NavLink to={child.to} className="mh-item" style={{ paddingLeft: `${0.65 + depth * 1.1}rem` }}>
            <Thumb src={child.image} name={child.label} size="xs" />
            <span className="truncate">{child.label}</span>
          </NavLink>
          {child.children && child.children.length > 0 && <ChildLinks items={child.children} depth={depth + 1} />}
        </div>
      ))}
    </>
  );
}

/**
 * A menu of the header. With `to` it is a tab that is a link as well (Players, Entity types): the name opens
 * the page and the arrow beside it the list; without, the whole button opens the list.
 */
function Menu({
  label,
  to,
  end,
  icon,
  active = false,
  align = "start",
  iconOnly = false,
  className = "",
  children,
}: {
  label: string;
  to?: string;
  end?: boolean;
  icon?: ReactNode;
  active?: boolean;
  align?: "start" | "end";
  iconOnly?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const location = useLocation();

  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const list = open && <div className={`mh-pop${align === "end" ? " end" : ""}`}>{children}</div>;

  if (to) {
    return (
      <div className="mh-menu mh-tab-group" ref={box}>
        <NavLink to={to} end={end} className="mh-tab">
          {label}
        </NavLink>
        <button
          ref={button}
          type="button"
          className="mh-tab-caret"
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} what is under ${label}`}
          onClick={() => setOpen(!open)}
        >
          <IconChevronDown />
        </button>
        {list}
      </div>
    );
  }
  return (
    <div className={`mh-menu ${className}`} ref={box}>
      <button
        ref={button}
        type="button"
        className={`mh-link${active ? " active" : ""}${iconOnly ? " icon-only" : ""}`}
        aria-expanded={open}
        aria-label={iconOnly ? label : undefined}
        onClick={() => setOpen(!open)}
      >
        {icon}
        {!iconOnly && <span className="truncate">{label}</span>}
        <IconChevronDown className="mh-caret" />
      </button>
      {list}
    </div>
  );
}
