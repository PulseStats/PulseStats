/**
 * The landing page: what the daemon is doing right now, in one request (`GET /api/overview`).
 *
 * It refreshes every ten seconds because that is the point of this page — the numbers come from the daemon's
 * memory, so they are the live state of every server, not the last flush.
 */
import { Link } from "react-router-dom";

import type { Overview } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, OnlineDot, Spinner, Stat, Table } from "../components/ui";

export default function DashboardPage() {
  const { me, signedIn } = useAuth();
  const { data, error, loading, reload } = useApi<Overview>("/api/overview", undefined, { refreshMs: 10000 });

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const totals = data.totals ?? {};
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Dashboard</h1>
          <p className="muted">
            {signedIn ? `Signed in as ${me?.display_name} (${me?.role})` : `Browsing as ${me?.role || "a visitor"}`}
          </p>
        </div>
        <button className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </header>

      <div className="stats-row">
        <Stat label="Players online" value={(totals.players_online ?? 0).toLocaleString()} />
        <Stat label="Servers online" value={`${totals.servers_online ?? 0} / ${totals.servers ?? 0}`} />
        <Stat label="Games" value={totals.games ?? 0} />
        <Stat label="Entities cached" value={(totals.entities_cached ?? 0).toLocaleString()} hint="in the daemon's memory" />
      </div>

      <Card title="Servers">
        <Table head={["Server", "Game", "Status", "Players", "Map", "Address"]} empty={data.servers.length === 0}>
          {data.servers.map((server) => (
            <tr key={server.id}>
              <td>
                <Link to={`/servers/${server.short_name}`}>{server.name}</Link>
                {server.disabled && <span className="badge warn" style={{ marginLeft: 6 }}>disabled</span>}
                {server.hidden && <span className="badge" style={{ marginLeft: 6 }}>hidden</span>}
              </td>
              <td className="muted">{server.game_short_name}</td>
              <td>
                <OnlineDot online={server.is_online} />
              </td>
              <td className="numeric">
                {server.is_online ? `${server.players_online}${server.max_players ? ` / ${server.max_players}` : ""}` : "—"}
              </td>
              <td className="muted">{server.current_map ?? "—"}</td>
              <td className="muted">{server.address}</td>
            </tr>
          ))}
        </Table>
      </Card>

      {data.games.length > 1 && (
        <Card title="Games">
          <div className="grid">
            {data.games.map((game) => (
              <div className="stat" key={game.id}>
                <span className="stat-label">{game.short_name}</span>
                <span className="stat-value">
                  <Link to={game.single_server ? `/servers/${game.single_server}` : `/games/${game.short_name}`}>
                    {game.name}
                  </Link>
                </span>
                <span className="stat-hint">
                  {game.servers_online}/{game.servers_count} server(s) online · {game.players_online} player(s)
                </span>
              </div>
            ))}
          </div>
        </Card>
      )}
    </>
  );
}
