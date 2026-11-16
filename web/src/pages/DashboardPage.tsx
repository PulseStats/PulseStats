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
import { IconRefresh } from "../components/icons";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  Thumb,
  Tile,
} from "../components/ui";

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
          <p>
            {signedIn ? `Signed in as ${me?.display_name} (${me?.role})` : `Browsing as ${me?.role || "a visitor"}`}
          </p>
        </div>
        <button type="button" className="button ghost small" onClick={reload}>
          <IconRefresh /> Refresh
        </button>
      </header>

      <div className="stats-row">
        <Stat label="Players online" value={(totals.players_online ?? 0).toLocaleString()} />
        <Stat label="Servers online" value={`${totals.servers_online ?? 0} / ${totals.servers ?? 0}`} />
        <Stat label="Games" value={totals.games ?? 0} />
        <Stat
          label="Entities cached"
          value={(totals.entities_cached ?? 0).toLocaleString()}
          hint="in the daemon's memory"
        />
      </div>

      <Card title="Servers" bodyClassName="flush">
        <Table
          align={[undefined, undefined, undefined, "right"]}
          head={["Server", "Game", "Status", "Players", "Map", "Address"]}
          empty={data.servers.length === 0}
        >
          {data.servers.map((server) => (
            <tr key={server.id}>
              <td>
                <span className="cell-main">
                  <Thumb src={server.thumbnail ?? server.image} name={server.name} size="xs" />
                  <Link to={`/servers/${server.short_name}`} className="truncate">
                    {server.name}
                  </Link>
                  {server.disabled && <Badge tone="warn">disabled</Badge>}
                  {server.hidden && <Badge>hidden</Badge>}
                </span>
              </td>
              <td className="muted">{server.game_short_name}</td>
              <td>
                <OnlineDot online={server.is_online} />
              </td>
              <td className="numeric">
                {server.is_online
                  ? `${server.players_online}${server.max_players ? ` / ${server.max_players}` : ""}`
                  : "—"}
              </td>
              <td className="muted">{server.current_map ?? "—"}</td>
              <td className="muted mono">{server.address}</td>
            </tr>
          ))}
        </Table>
      </Card>

      {data.games.length > 1 && (
        <>
          <h3>Games</h3>
          <div className="grid">
            {data.games.map((game) => (
              <Tile key={game.id}>
                <div className="tile-head">
                  <Thumb src={game.thumbnail ?? game.image} name={game.name} size="md" />
                  <div style={{ minWidth: 0 }}>
                    <div className="tile-title">
                      <Link to={game.single_server ? `/servers/${game.single_server}` : `/games/${game.short_name}`}>
                        {game.name}
                      </Link>
                    </div>
                    <code className="muted">{game.short_name}</code>
                  </div>
                </div>
                <div className="tile-foot">
                  <strong className="big-number">{game.players_online}</strong>
                  <span>player(s) online</span>
                  <span className="spacer" />
                  <span>
                    {game.servers_online}/{game.servers_count} server(s)
                  </span>
                </div>
              </Tile>
            ))}
          </div>
        </>
      )}
    </>
  );
}
