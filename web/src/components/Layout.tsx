/**
 * The frame around every page: the sidebar (servers + navigation), the theme picker and who is signed in.
 *
 * The navigation is built from permissions, so a Moderator simply does not see Settings or Users. The sidebar
 * lists the servers of the game being browsed and the pages of the server being looked at. With more than one
 * server, neither is picked for the visitor: the sidebar shows a game once they open it (or one of its servers)
 * and a server's pages once they open that server (#364), so no game is shown first as if it mattered more. On a phone the sidebar is an off-canvas drawer behind a
 * menu button in a compact top bar.
 *
 * There used to be a <select> of every server at the top of the sidebar, with the chosen server repeated in a
 * card under it - two controls for one thing, and the card's name ran into its own status line (#217). The
 * servers are now nav entries like everything else: one click, the current one highlighted, and only the ones
 * of the game the visitor is in (another game's servers are one click away on Games).
 */
import { Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useMatch, useNavigate } from "react-router-dom";

import CurrentMap from "./CurrentMap";
import { serverPath } from "../api/client";
import Footer from "./Footer";
import GlobalSearch from "./GlobalSearch";
import Masthead from "./Masthead";
import SignInDialog from "./SignInDialog";
import { SignInButton, SignInProvider } from "../auth/SignIn";
import ThemePicker from "./ThemePicker";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { useUiMode } from "../hooks/useUiMode";
import { DEFAULT_ICON, useSite } from "../site/SiteContext";
import { findTheme, SIDEBAR_KEY } from "../site/themes";
import type { EntityTypeSummary, Game, ServerSummary, WebsiteSettings } from "../api/types";
import {
  IconAudit,
  IconAwards,
  IconClose,
  IconCode,
  IconConfig,
  IconDashboard,
  IconEvents,
  IconFormula,
  IconGames,
  IconMenu,
  IconPause,
  IconPeriods,
  IconPlayers,
  IconRoles,
  IconSearch,
  IconChevronDown,
  IconCountdown,
  IconAnnounce,
  IconSchedules,
  IconServer,
  IconSettings,
  IconSidebar,
  IconSignIn,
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

export interface NavItem {
  to: string;
  label: string;
  icon: ReactNode;
  /** One permission, or a list of which any one is enough. */
  permission?: string | string[];
  /** `end` on a route that is also the prefix of its children (a server's overview). */
  end?: boolean;
  /** A nested list under this item: the server's entity types under "Entity types". */
  children?: NavChild[];
}

/** An entry under a nav item; the sub-types of a type (#328) are entries under it in their turn, behind a toggle. */
export interface NavChild {
  to: string;
  label: string;
  image?: string | null;
  children?: NavChild[];
}

/** The sidebar's last choice in this browser: with the names unless the visitor folded it to icons. */
function readIconsOnly(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === "icons";
  } catch {
    return false;
  }
}

export default function Layout() {
  const auth = useAuth();
  // Advanced (developer) mode gathers the pages that hold a server's rules' values under one Developer entry
  const [uiMode] = useUiMode();
  const { me, signedIn, can, logout } = auth;
  const { site, visitorTheme, setVisitorTheme, theme, themes } = useSite();
  // A theme laid out across the top (Horizon) has a header with the navigation instead of a sidebar, on a
  // computer; a phone gets the drawer in every theme (Masthead.tsx).
  const across = findTheme(theme, themes)?.layout === "top";
  const navigate = useNavigate();
  const location = useLocation();
  const serverMatch = useMatch("/servers/:serverRef/*");
  const gameMatch = useMatch("/games/:gameRef");
  const [menuOpen, setMenuOpen] = useState(false);
  // Signing in is a dialog over the page (SignInDialog.tsx): every SignInButton below opens it, and a /login link
  // arrives here with location state asking for it (SignInRoute), which is then dropped so Back does not reopen it.
  const [signInOpen, setSignInOpen] = useState(false);
  const openSignIn = useCallback(() => setSignInOpen(true), []);
  const askedToSignIn = (location.state as { signIn?: boolean } | null)?.signIn === true;
  useEffect(() => {
    if (!askedToSignIn) return;
    setSignInOpen(true);
    navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  }, [askedToSignIn, location.pathname, location.search, navigate]);
  // The sidebar with its names (the default) or folded to a rail of icons, in every theme, as the visitor chooses
  // with the button at its foot; remembered in this browser. A phone always gets the drawer, with the names.
  const [iconsOnly, setIconsOnly] = useState(readIconsOnly);
  const rail = iconsOnly;
  // the rail's names, shown beside it as the pointer or the keyboard reaches an icon (RailTip)
  const [tip, setTip] = useState<{ text: string; top: number } | null>(null);
  const showTip = (target: EventTarget | null) => {
    const element = target instanceof Element ? target.closest<HTMLElement>("[data-tip]") : null;
    if (!rail || !element?.dataset.tip) {
      setTip(null);
      return;
    }
    const box = element.getBoundingClientRect();
    setTip({ text: element.dataset.tip, top: box.top + box.height / 2 });
  };
  useEffect(() => setTip(null), [rail, location.pathname]);
  const toggleRail = () => {
    setIconsOnly(!iconsOnly);
    try {
      localStorage.setItem(SIDEBAR_KEY, iconsOnly ? "names" : "icons");
    } catch {
      /* a private window refuses to store: the choice lasts until the page is closed */
    }
  };

  // the search box for a player on every server (GlobalSearch): the API reads every server's players for it
  const findPlayers = can("players.view") && can("servers.view");

  const servers = useApi<{ items: ServerSummary[] }>(can("servers.view") ? "/api/servers" : null, undefined, {
    refreshMs: 30000,
  });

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

  // The game being browsed: the one of the server on screen, or the one whose page this is. Nothing else picks
  // one (#364) - a community with two games would see the first one's servers as if it were THE game - except
  // when there is only the one server, which is then the only thing to show. Its servers are the sidebar's list.
  const only = items.length === 1 ? items[0] : undefined;
  const gameRef = gameMatch?.params.gameRef ?? null;
  const currentGame =
    routeServer?.game_short_name ??
    (gameRef !== null
      ? (items.find((server) => server.game_short_name === gameRef || String(server.game_id) === gameRef)
          ?.game_short_name ?? gameRef)
      : only?.game_short_name ?? null);
  const gameServers = items.filter((server) => server.game_short_name === currentGame);

  // ...and the server whose pages the sidebar links to: the one on screen, else the only one there is
  const current = routeRef ?? only?.short_name ?? null;
  const currentServer = routeServer ?? find(current);

  // The game's name is only worth a request when there is more than one game to tell apart: most communities
  // have one, and "Servers" says everything then.
  const severalGames = new Set(items.map((server) => server.game_short_name)).size > 1;
  const games = useApi<{ items: Game[] }>(severalGames && can("games.view") ? "/api/games" : null);
  const gameName = games.data?.items.find((game) => game.short_name === currentGame)?.name ?? currentGame;

  // The entity types of the server being looked at, so the sidebar can list them instead of only pointing at
  // the page that lists them. A pack's types ARE the server's menu — maps, weapons, teams, bosses — and hiding
  // them one click away behind the words "Entity types" made the most interesting part of the site invisible.
  const types = useApi<{ items: EntityTypeSummary[] }>(
    current && can("definitions.view") ? serverPath(current, "/entity-types") : null,
  );
  const schemaEditor = can("definitions.manage");
  // `server` is never here (one entity, the one you are looking at) and `player` only for a schema
  // editor, who needs it to define their stats: see isBrowsableType
  const allTypes = types.data?.items ?? [];
  const typeItems = allTypes.filter((type) => isBrowsableType(type, schemaEditor));
  // A sub-type (#319) is listed under what it is a part of, the way the types are under "Entity types" (#328):
  // the countries and the clans under Players, the Nemesis maps under Maps. One whose super type is not listed
  // here stays at the top, so it is never lost.
  const playerType = allTypes.find((type) => type.is_player)?.code;
  const typeChild = (type: EntityTypeSummary): NavChild => ({
    to: `/servers/${current}/types/${type.code}`,
    label: type.display_name,
    image: type.type_image,
    children: typeItems.filter((part) => part.subtype?.of === type.code).map(typeChild),
  });
  const playerParts = typeItems.filter((type) => playerType && type.subtype?.of === playerType && !type.is_player);
  // every ladder of badges is one entry, the Badges page: which has them all, however many an admin made
  const badgeTypes = playerParts.filter((type) => type.is_badge_ladder);
  const playerChildren: NavChild[] = [
    ...(badgeTypes.length > 0 || (schemaEditor && playerType)
      ? [{ to: `/servers/${current}/badges`, label: "Badges", image: badgeTypes[0]?.type_image ?? "/api/images/types/badge.svg",
           children: [] }]
      : []),
    ...playerParts.filter((type) => !type.is_badge_ladder).map(typeChild),
  ];
  const listedCodes = new Set(typeItems.map((type) => type.code));
  const topTypes = typeItems.filter(
    (type) => !playerParts.includes(type) && !(type.subtype && listedCodes.has(type.subtype.of)),
  );

  const serverItems: NavItem[] = current
    ? [
        { to: `/servers/${current}`, label: "Overview", icon: <IconServer />, permission: "servers.view", end: true },
        { to: `/servers/${current}/players`, label: "Players", icon: <IconPlayers />, permission: "players.view",
          children: playerChildren },
        { to: `/servers/${current}/types`, label: "Entity types", icon: <IconTypes />, permission: "definitions.view",
          end: true, children: topTypes.map(typeChild) },
        { to: `/servers/${current}/periods`, label: "Periods", icon: <IconPeriods />, permission: "periods.view" },
        // the periods no stat counts in: an operator's, like closing a period by hand
        { to: `/servers/${current}/stat-pauses`, label: "Stat pauses", icon: <IconPause />, permission: "periods.manage" },
        { to: `/servers/${current}/awards`, label: "Awards", icon: <IconAwards />, permission: "periods.view" },
        { to: `/servers/${current}/events`, label: "Events", icon: <IconEvents />,
          // the schema half is a schema author's, the log half a moderator's: a visitor reads neither (#224)
          permission: ["definitions.manage", "events.view"] },
        { to: `/servers/${current}/schedules`, label: "Schedules", icon: <IconSchedules />, permission: "schedules.view" },
        // next to Schedules on purpose: a countdown is usually the reading of one (#232)
        { to: `/servers/${current}/countdowns`, label: "Countdowns", icon: <IconCountdown />,
          permission: "countdowns.view" },
        // the API reads and writes the configuration with servers.manage (it holds the token's page too)
        { to: `/servers/${current}/config`, label: "Configuration", icon: <IconConfig />, permission: "servers.manage" },
        // the config keys the rules score with and the messages they send, by name and category: views of the
        // configuration, same permission. In Advanced mode they are the Developer entry's; in Normal mode two entries
        ...(uiMode === "advanced"
          ? [{ to: `/servers/${current}/formulas`, label: "Developer", icon: <IconCode />, permission: "servers.manage",
               children: [
                 { to: `/servers/${current}/formulas`, label: "Formulas" },
                 { to: `/servers/${current}/notifications`, label: "Notifications" },
               ] }]
          : [
              { to: `/servers/${current}/formulas`, label: "Formulas", icon: <IconFormula />, permission: "servers.manage" },
              { to: `/servers/${current}/notifications`, label: "Notifications", icon: <IconAnnounce />,
                permission: "servers.manage" },
            ]),
        // a webhook URL is a secret like the token, so it sits with the configuration under servers.manage
        { to: `/servers/${current}/webhooks`, label: "Webhooks", icon: <IconAnnounce />, permission: "servers.manage" },
      ]
    : [];

  const adminItems: NavItem[] = [
    // the files of games/ belong to no server (#293)
    { to: "/packs", label: "Game packs", icon: <IconCode />, permission: "definitions.manage" },
    // an HLstats server's stats into a PulseStats server: the credentials of a database, an admin's errand
    { to: "/hlstats", label: "Import from HLstats", icon: <IconServer />, permission: "servers.manage" },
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

  // the first /me decides what the whole panel shows: wait for it instead of flashing the visitor's view
  if (auth.loading && !me) {
    return (
      <div className="splash">
        <Spinner label={`Loading ${site.title}…`} />
      </div>
    );
  }

  return (
    <SignInProvider value={openSignIn}>
    <div
      className="shell"
      data-layout={across ? "top" : "side"}
      data-sidebar={across ? undefined : iconsOnly ? "icons" : "names"}
    >
      {across && (
        <Masthead
          site={site}
          mark={<SiteMark site={site} />}
          servers={can("servers.view") ? gameServers : []}
          serversLabel={severalGames ? (gameName ?? "Servers") : "Servers"}
          currentServer={can("servers.view") ? currentServer : undefined}
          serverItems={allowed(serverItems)}
          adminItems={allowed(adminItems)}
          search={findPlayers}
          themePicker={
            <>
              {can("servers.manage") && <UiModeSwitch />}
              {!site.theme_forced && (
                <ThemePicker value={visitorTheme} siteDefault={site.theme} onChange={setVisitorTheme} />
              )}
            </>
          }
          account={{
            signedIn,
            name: me?.display_name || me?.username || "",
            role: me?.role ?? "",
            onSignOut: async () => {
              await logout();
              navigate("/");
            },
          }}
        />
      )}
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
          <span className="muted truncate topbar-server">
            <OnlineDot online={currentServer.is_online} label="" /> {currentServer.name}
          </span>
        )}
      </header>

      {menuOpen && <div className="sidebar-overlay" onClick={() => setMenuOpen(false)} aria-hidden="true" />}

      <aside
        id="sidebar"
        className={`sidebar${menuOpen ? " open" : ""}`}
        onMouseOver={(event) => showTip(event.target)}
        onMouseLeave={() => setTip(null)}
        onFocus={(event) => showTip(event.target)}
        onBlur={() => setTip(null)}
        onScroll={() => setTip(null)}
      >
        <div className="brand">
          <NavLink to="/" data-tip={site.title}>
            <SiteMark site={site} />
            <span className="truncate nav-label">{site.title}</span>
          </NavLink>
        </div>

        <nav aria-label="Main">
          <NavLink to="/" end className="nav-item" data-tip="Dashboard">
            <IconDashboard />
            <span className="nav-label">Dashboard</span>
          </NavLink>
          <NavLink to="/games" className="nav-item" data-tip="Games">
            <IconGames />
            <span className="nav-label">Games</span>
          </NavLink>
          {/* the rail has no room for the search box: its magnifier opens the same page */}
          {findPlayers && (
            <NavLink to="/search" className="nav-item nav-search-link" data-tip="Find a player">
              <IconSearch />
              <span className="nav-label">Find a player</span>
            </NavLink>
          )}
        </nav>
        {findPlayers && <GlobalSearch className="sidebar-search" />}

        {can("servers.view") && (servers.loading && !servers.data ? (
          <Spinner label="Loading servers…" />
        ) : gameServers.length > 0 && (
          <div className="sidebar-section">
            <span className="side-label side-label-row">
              <span className="truncate">{severalGames ? gameName : "Servers"}</span>
              <span className="nav-count">{gameServers.length}</span>
            </span>
            <nav aria-label={severalGames ? `Servers of ${gameName}` : "Servers"}>
              {gameServers.map((server) => (
                <NavLink
                  key={server.id}
                  to={`/servers/${server.short_name}`}
                  className="nav-item nav-server"
                  // not `end`: the server's own pages light it up too, it is "where you are"
                  title={rail ? undefined : server.name}
                  data-tip={server.is_online ? `${server.name} · ${server.players_online} online` : `${server.name} · offline`}
                >
                  <span className="nav-server-thumb">
                    <Thumb src={server.thumbnail ?? server.image} name={server.name} size="xs" />
                    <span className={`nav-server-dot${server.is_online ? " online" : ""}`} aria-hidden="true" />
                  </span>
                  <span className="truncate nav-label">{server.name}</span>
                  <span className="nav-server-state">
                    <OnlineDot online={server.is_online} label="" />
                    {server.is_online && <span className="nav-server-players">{server.players_online}</span>}
                  </span>
                </NavLink>
              ))}
            </nav>
          </div>
        ))}

        {can("servers.view") && currentServer && (
          <div className="sidebar-section">
            <span className="side-label truncate" title={currentServer.name}>
              {currentServer.name}
            </span>
            <nav aria-label="Server">
              {allowed(serverItems).map((item) => (
                <div key={item.to} className="nav-group">
                  <NavLink
                    to={item.to}
                    end={item.end}
                    className="nav-item"
                    data-tip={item.label}
                  >
                    {item.icon}
                    <span className="truncate nav-label">{item.label}</span>
                    {item.children && item.children.length > 0 && (
                      <span className="nav-count">{item.children.length}</span>
                    )}
                  </NavLink>
                  {item.children && item.children.length > 0 && (
                    <div className="nav-children">
                      {item.children.map((child) => (
                        <NavChildItem key={child.to} child={child} rail={rail} />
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
                <NavLink key={item.to} to={item.to} className="nav-item" data-tip={item.label}>
                  {item.icon}
                  <span className="nav-label">{item.label}</span>
                </NavLink>
              ))}
            </nav>
          </div>
        )}

        <div className="sidebar-foot">
          <button
            type="button"
            className="nav-item sidebar-mode"
            aria-pressed={iconsOnly}
            data-tip="Show the names"
            onClick={toggleRail}
          >
            <IconSidebar />
            <span className="nav-label">Icons only</span>
          </button>
          {can("servers.manage") && <UiModeSwitch />}
          {/* a forced theme is the operator's decision for everybody: nothing to pick */}
          {!site.theme_forced && (
            <ThemePicker value={visitorTheme} siteDefault={site.theme} onChange={setVisitorTheme} />
          )}
          {signedIn ? (
            <div className="who" data-tip={me?.display_name || me?.username || undefined}>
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
            <SignInButton className="button small sidebar-signin" data-tip="Sign in">
              <IconSignIn />
              <span className="nav-label">Sign in</span>
            </SignInButton>
          )}
        </div>
      </aside>

      <main className="content">
        {auth.sessionExpired && (
          <div className="notice warn row" role="alert">
            <span>Your session has ended: you are now browsing as {me?.role || "a visitor"}.</span>
            <SignInButton>Sign in again</SignInButton>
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
          {/* the pages are loaded when first opened (App.tsx) */}
          <Suspense fallback={<Spinner />}>
            {/* each page arrives with one short rise and fade (.page-enter), keyed by the address so it plays per page */}
            <div className="page-enter" key={location.pathname}>
              <Outlet />
            </div>
          </Suspense>
        </PageErrorBoundary>
        <Footer />
      </main>
      {rail && tip && (
        <div className="rail-tip" style={{ top: tip.top }} aria-hidden="true">
          {tip.text}
        </div>
      )}
      <SignInDialog open={signInOpen} onClose={() => setSignInOpen(false)} />
    </div>
    </SignInProvider>
  );
}

/**
 * The site's logo, or the PulseStats logo when nobody set one (#498).
 *
 * Most installations never set a logo, so "no logo" shows the project's own mark (web/public/favicon.svg). The
 * first letter of the title is only the last resort, for a picture that fails to load.
 */
function SiteMark({ site }: { site: WebsiteSettings }) {
  const [broken, setBroken] = useState<string | null>(null);
  const href = imageSource(site.logo) || DEFAULT_ICON;
  if (broken !== href) {
    return <img className="mark-image" src={href} alt="" onError={() => setBroken(href)} />;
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
          {server.current_map && (
            <>
              {" · "}
              <CurrentMap server={server} />
            </>
          )}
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


/**
 * One entry under a nav item, and its own entries behind a toggle (#328): the sub-types of a type. The toggle
 * starts open when the page being looked at is one of them, so where you are is never hidden.
 */
function NavChildItem({ child, rail = false }: { child: NavChild; rail?: boolean }) {
  const location = useLocation();
  const parts = child.children ?? [];
  const inside = parts.some((part) => location.pathname === part.to || location.pathname.startsWith(`${part.to}/`));
  const [open, setOpen] = useState(inside);
  useEffect(() => {
    if (inside) setOpen(true);
  }, [inside]);
  if (parts.length === 0) {
    return (
      <NavLink to={child.to} className="nav-item nav-child" data-tip={child.label}>
        <Thumb src={child.image} name={child.label} size="xs" />
        <span className="truncate nav-label">{child.label}</span>
      </NavLink>
    );
  }
  return (
    <div className="nav-group">
      <div className="nav-child-row">
        <NavLink to={child.to} className="nav-item nav-child" data-tip={child.label}>
          <Thumb src={child.image} name={child.label} size="xs" />
          <span className="truncate nav-label">{child.label}</span>
        </NavLink>
        <button
          type="button"
          className={`nav-toggle${open ? " open" : ""}`}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} the sub-types of ${child.label}`}
          title={`${parts.length} sub-type${parts.length === 1 ? "" : "s"}`}
          onClick={() => setOpen(!open)}
        >
          <IconChevronDown />
        </button>
      </div>
      {/* the rail has no room for the toggle, so its sub-types are always there */}
      {(open || rail) && (
        <div className="nav-children">
          {parts.map((part) => (
            <NavChildItem key={part.to} child={part} rail={rail} />
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Normal / Advanced (developer) mode, for whoever manages a server: Normal shows names and numbers, Advanced the keys,
 * expressions and if / elif / else conditions (useUiMode). Remembered by the browser; Normal until switched.
 */
function UiModeSwitch() {
  const [mode, setMode] = useUiMode();
  const advanced = mode === "advanced";
  return (
    <button
      type="button"
      className="nav-item sidebar-mode"
      role="switch"
      aria-checked={advanced}
      data-tip={advanced ? "Advanced mode: keys, expressions and conditions" : "Normal mode: names and numbers"}
      title={advanced ? "Switch to Normal mode" : "Switch to Advanced (developer) mode"}
      onClick={() => setMode(advanced ? "normal" : "advanced")}
    >
      <IconCode />
      <span className="nav-label">{advanced ? "Advanced mode" : "Normal mode"}</span>
      <span className={`mode-pill${advanced ? " on" : ""}`} aria-hidden="true" />
    </button>
  );
}
