/**
 * The routes. Every page is reachable by URL (people bookmark a player's profile and a leaderboard), and the
 * server-scoped ones carry the server in the path (`/servers/css1/players`) rather than in a hidden state, so a
 * link always says which server it is about.
 */
import { Navigate, Route, Routes } from "react-router-dom";

import Layout from "./components/Layout";
import AuditPage from "./pages/AuditPage";
import AwardsPage from "./pages/AwardsPage";
import ConfigPage from "./pages/ConfigPage";
import DashboardPage from "./pages/DashboardPage";
import EntityPage from "./pages/EntityPage";
import EntityTypePage from "./pages/EntityTypePage";
import EntityTypesPage from "./pages/EntityTypesPage";
import EventsPage from "./pages/EventsPage";
import GamesPage from "./pages/GamesPage";
import LoginPage from "./pages/LoginPage";
import PeriodPage from "./pages/PeriodPage";
import PeriodsPage from "./pages/PeriodsPage";
import PlayerPage from "./pages/PlayerPage";
import PlayersPage from "./pages/PlayersPage";
import RolesPage from "./pages/RolesPage";
import SchedulesPage from "./pages/SchedulesPage";
import ServerPage from "./pages/ServerPage";
import SettingsPage from "./pages/SettingsPage";
import UsersPage from "./pages/UsersPage";

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="games" element={<GamesPage />} />
        <Route path="games/:gameRef" element={<GamesPage />} />

        <Route path="servers/:serverRef" element={<ServerPage />} />
        <Route path="servers/:serverRef/players" element={<PlayersPage />} />
        <Route path="servers/:serverRef/players/:targetName" element={<PlayerPage />} />
        <Route path="servers/:serverRef/types" element={<EntityTypesPage />} />
        <Route path="servers/:serverRef/types/:code" element={<EntityTypePage />} />
        <Route path="servers/:serverRef/types/:code/:targetName" element={<EntityPage />} />
        <Route path="servers/:serverRef/periods" element={<PeriodsPage />} />
        <Route path="servers/:serverRef/periods/:periodId" element={<PeriodPage />} />
        <Route path="servers/:serverRef/awards" element={<AwardsPage />} />
        <Route path="servers/:serverRef/events" element={<EventsPage />} />
        <Route path="servers/:serverRef/schedules" element={<SchedulesPage />} />
        <Route path="servers/:serverRef/config" element={<ConfigPage />} />

        <Route path="settings" element={<SettingsPage />} />
        <Route path="users" element={<UsersPage />} />
        <Route path="roles" element={<RolesPage />} />
        <Route path="audit" element={<AuditPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
