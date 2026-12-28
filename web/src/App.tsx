/**
 * The routes. Every page is reachable by URL (people bookmark a player's profile and a leaderboard), and the
 * server-scoped ones carry the server in the path (`/servers/css1/players`) rather than in a hidden state, so a
 * link always says which server it is about.
 *
 * Each one also carries the permission it needs. The sidebar already leaves out what a role may not use, but a
 * link is not a lock: without the guard, typing `/servers/css1/config` mounted the configuration editor and
 * only replaced it once the API answered 403. `RequirePermission` is what makes "you cannot see this" true of
 * the page and not only of the menu — the API checks every request regardless.
 */
import { lazy, type ComponentType, type ReactElement } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import Layout from "./components/Layout";
import { SignInRoute } from "./components/SignInDialog";
import RequirePermission from "./components/RequirePermission";
import DashboardPage from "./pages/DashboardPage";

/**
 * Every page but the front one is its own bundle, loaded the first time it is opened: a visitor reading the
 * rankings no longer downloads the configuration editor, the pack editor and the rest of the staff pages with
 * them (one bundle of 776 kB before). Layout draws the Suspense fallback while one loads.
 *
 * An update replaces the bundles, and their names with them: a tab opened before it asks for a file that is gone.
 * It reloads, once, to get the new ones; a second failure in a row is shown as the error it is.
 */
const RELOADED = "pulsestats.chunk-reload";
function page(load: () => Promise<{ default: ComponentType }>) {
  return lazy(() =>
    load().then(
      (module) => {
        sessionStorage.removeItem(RELOADED);
        return module;
      },
      (error: unknown) => {
        if (!sessionStorage.getItem(RELOADED)) {
          sessionStorage.setItem(RELOADED, "1");
          window.location.reload();
          return new Promise<never>(() => {});
        }
        throw error;
      },
    ),
  );
}

const AuditPage = page(() => import("./pages/AuditPage"));
const AwardPage = page(() => import("./pages/AwardPage"));
const AwardsPage = page(() => import("./pages/AwardsPage"));
const ComparePage = page(() => import("./pages/ComparePage"));
const ConfigPage = page(() => import("./pages/ConfigPage"));
const EntityPage = page(() => import("./pages/EntityPage"));
const EntityTypePage = page(() => import("./pages/EntityTypePage"));
const EntityTypesPage = page(() => import("./pages/EntityTypesPage"));
const FavouritePage = page(() => import("./pages/FavouritePage"));
const FormulasPage = page(() => import("./pages/FormulasPage"));
const NotificationsPage = page(() => import("./pages/NotificationsPage"));
const EventsPage = page(() => import("./pages/EventsPage"));
const GamesPage = page(() => import("./pages/GamesPage"));
const HlstatsImportPage = page(() => import("./pages/HlstatsImportPage"));
const PacksPage = page(() => import("./pages/PacksPage"));
const PeriodPage = page(() => import("./pages/PeriodPage"));
const PeriodsPage = page(() => import("./pages/PeriodsPage"));
const StatPausesPage = page(() => import("./pages/StatPausesPage"));
const PlayerPage = page(() => import("./pages/PlayerPage"));
const PlayersPage = page(() => import("./pages/PlayersPage"));
const RolesPage = page(() => import("./pages/RolesPage"));
const SearchPage = page(() => import("./pages/SearchPage"));
const BadgesPage = page(() => import("./pages/BadgesPage"));
const CountdownsPage = page(() => import("./pages/CountdownsPage"));
const WebhooksPage = page(() => import("./pages/WebhooksPage"));
const SchedulesPage = page(() => import("./pages/SchedulesPage"));
const ServerPage = page(() => import("./pages/ServerPage"));
const SettingsPage = page(() => import("./pages/SettingsPage"));
const StatChangeRankingPage = page(() => import("./pages/StatChangeRankingPage"));
const SummaryPage = page(() => import("./pages/SummaryPage"));
const UsersPage = page(() => import("./pages/UsersPage"));
const WebsitePage = page(() => import("./pages/WebsitePage"));

/** `guarded(["servers.manage"], <ConfigPage />)` — the permission belongs next to the route, not inside the page. */
function guarded(anyOf: string[], element: ReactElement): ReactElement {
  return <RequirePermission anyOf={anyOf}>{element}</RequirePermission>;
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        {/* a bookmark or an old link: the page it names, with the sign-in dialog open over it */}
        <Route path="login" element={<SignInRoute />} />
        <Route index element={<DashboardPage />} />
        <Route path="games" element={guarded(["games.view"], <GamesPage />)} />
        <Route path="games/:gameRef" element={guarded(["games.view"], <GamesPage />)} />
        {/* a player on every server at once (the search box of the sidebar and the header) */}
        <Route path="search" element={guarded(["players.view"], <SearchPage />)} />

        <Route path="servers/:serverRef" element={guarded(["servers.view"], <ServerPage />)} />
        <Route path="servers/:serverRef/summary" element={guarded(["players.view"], <SummaryPage />)} />
        <Route path="servers/:serverRef/players" element={guarded(["players.view"], <PlayersPage />)} />
        <Route path="servers/:serverRef/players/:targetName" element={guarded(["players.view"], <PlayerPage />)} />
        <Route path="servers/:serverRef/compare" element={guarded(["players.view"], <ComparePage />)} />
        <Route
          path="servers/:serverRef/players/:targetName/favourites/:group"
          element={guarded(["players.view"], <FavouritePage />)}
        />
        <Route
          path="servers/:serverRef/types/:code/:targetName/favourites/:group"
          element={guarded(["entities.view", "players.view"], <FavouritePage />)}
        />
        <Route path="servers/:serverRef/badges" element={guarded(["definitions.view"], <BadgesPage />)} />
        <Route path="servers/:serverRef/types" element={guarded(["definitions.view"], <EntityTypesPage />)} />
        <Route path="servers/:serverRef/types/:code" element={guarded(["definitions.view"], <EntityTypePage />)} />
        <Route
          path="servers/:serverRef/types/:code/reasons"
          element={guarded(["players.view", "entities.view"], <StatChangeRankingPage />)}
        />
        <Route
          path="servers/:serverRef/types/:code/:targetName"
          element={guarded(["entities.view", "players.view"], <EntityPage />)}
        />
        <Route path="servers/:serverRef/periods" element={guarded(["periods.view"], <PeriodsPage />)} />
        <Route path="servers/:serverRef/periods/:periodId" element={guarded(["periods.view"], <PeriodPage />)} />
        <Route path="servers/:serverRef/stat-pauses" element={guarded(["periods.manage"], <StatPausesPage />)} />
        <Route path="servers/:serverRef/awards" element={guarded(["periods.view"], <AwardsPage />)} />
        {/* one trophy: whose it is and every time it was given, which no list of awards or periods answers */}
        <Route path="servers/:serverRef/awards/:awardKey" element={guarded(["periods.view"], <AwardPage />)} />
        {/* both halves are staff-only: the schema is a schema author's (definitions.manage), the log is a
            moderator's (events.view). Neither is something a visitor reads (#224). */}
        <Route path="servers/:serverRef/events" element={guarded(["definitions.manage", "events.view"], <EventsPage />)} />
        <Route path="servers/:serverRef/schedules" element={guarded(["schedules.view"], <SchedulesPage />)} />
        <Route path="servers/:serverRef/countdowns" element={guarded(["countdowns.view"], <CountdownsPage />)} />
        <Route path="servers/:serverRef/webhooks" element={guarded(["servers.manage"], <WebhooksPage />)} />
        {/* the API reads and writes a server's configuration with servers.manage (its token lives on that page) */}
        <Route path="servers/:serverRef/config" element={guarded(["servers.manage"], <ConfigPage />)} />
        <Route path="servers/:serverRef/formulas" element={guarded(["servers.manage"], <FormulasPage />)} />
        <Route path="servers/:serverRef/notifications" element={guarded(["servers.manage"], <NotificationsPage />)} />

        <Route path="packs" element={guarded(["definitions.manage"], <PacksPage />)} />
        <Route path="hlstats" element={guarded(["servers.manage"], <HlstatsImportPage />)} />
        <Route path="website" element={guarded(["settings.view"], <WebsitePage />)} />
        <Route path="settings" element={guarded(["settings.view"], <SettingsPage />)} />
        <Route path="users" element={guarded(["users.view"], <UsersPage />)} />
        <Route path="roles" element={guarded(["roles.view"], <RolesPage />)} />
        <Route path="audit" element={guarded(["audit.view"], <AuditPage />)} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
