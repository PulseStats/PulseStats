/**
 * A server's overview: who is online right now, its entity types (the menu of everything it tracks), the periods
 * that are running, and the totals behind it.
 *
 * The online list and the open periods come from the daemon's memory, so this page polls; the totals are counts
 * and do not.
 */
import { Link, useParams } from "react-router-dom";

import type { OnlinePlayer, ServerDetail } from "../api/types";
import { serverPath } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { ServerHeader } from "../components/Layout";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Spinner,
  Stat,
  Table,
  formatDuration,
} from "../components/ui";

interface OnlinePayload {
  source: "daemon" | "database";
  players_online: number;
  items: OnlinePlayer[];
}

export default function ServerPage() {
  const { serverRef = "" } = useParams();
  const server = useApi<ServerDetail>(serverPath(serverRef), undefined, { refreshMs: 15000 });
  const { can } = useAuth();
  // the online list is a players.view endpoint: without it, do not poll a 403 every ten seconds
  const canSeePlayers = can("players.view");
  const online = useApi<OnlinePayload>(canSeePlayers ? serverPath(serverRef, "/players/online") : null, undefined, {
    refreshMs: 10000,
  });

  if (server.loading && !server.data) return <Spinner />;
  if (server.error) return <ErrorBox error={server.error} onRetry={server.reload} />;
  if (!server.data) return <Empty />;
  const detail = server.data;
  const totals = detail.totals ?? {};

  return (
    <>
      <ServerHeader server={detail}>
        <Can permission="servers.manage">
          <Link className="button ghost small" to={`/servers/${serverRef}/config`}>
            Configuration
          </Link>
        </Can>
        <button type="button" className="button ghost small" onClick={server.reload}>
          Refresh
        </button>
      </ServerHeader>

      <div className="stats-row">
        <Stat label="Players online" value={detail.is_online ? detail.players_online : "—"} />
        <Stat label="Players known" value={(totals.players ?? 0).toLocaleString()} />
        <Stat label="Entities" value={(totals.entities ?? 0).toLocaleString()} hint={`${detail.cached_entities} cached`} />
        <Stat label="Events logged" value={(totals.events ?? 0).toLocaleString()} hint={`${detail.buffered_events} buffered`} />
        <Stat label="Sessions" value={(totals.sessions ?? 0).toLocaleString()} />
      </div>

      {canSeePlayers && (
        <Card
          title="Online now"
          action={
            <span className="muted">
              {online.data?.source === "database" ? "from the last known sessions (server offline)" : "live from the daemon"}
            </span>
          }
        >
          {online.error ? (
            <ErrorBox error={online.error} onRetry={online.reload} />
          ) : (
            <Table align={[undefined, undefined, "right"]} head={["Player", "State", "Session", "SteamID"]} empty={(online.data?.items ?? []).length === 0}>
              {(online.data?.items ?? []).map((player) => (
                <tr key={player.target_name}>
                  <td>
                    <Link to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`}>
                      {player.name}
                    </Link>
                    {player.is_bot && <Badge>bot</Badge>}
                  </td>
                  <td>
                    <Badge tone={player.state === "active" ? "online" : "warn"}>{player.state}</Badge>
                  </td>
                  <td className="numeric">{formatDuration(player.seconds?.total)}</td>
                  <td className="muted">{player.target_name}</td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}

      <div className="grid wide">
        <Card
          title="What this server tracks"
          action={
            <Link className="button ghost small" to={`/servers/${serverRef}/types`}>
              All types
            </Link>
          }
        >
          <Table align={[undefined, "right", "right", "right"]} head={["Type", "Entities", "Stats", "Infos"]} empty={detail.entity_types.length === 0}>
            {detail.entity_types.map((type) => (
              <tr key={type.id}>
                <td>
                  <Link to={`/servers/${serverRef}/types/${type.code}`}>{type.display_name}</Link>{" "}
                  <span className="muted">({type.code})</span>
                </td>
                <td className="numeric">{(type.entities_count ?? type.cached_entities).toLocaleString()}</td>
                <td className="numeric">{type.stats_count}</td>
                <td className="numeric">{type.infos_count}</td>
              </tr>
            ))}
          </Table>
        </Card>

        <Card
          title="Periods"
          action={
            <Link className="button ghost small" to={`/servers/${serverRef}/periods`}>
              History
            </Link>
          }
        >
          {detail.open_periods.length === 0 ? (
            <Empty>No period is running.</Empty>
          ) : (
            <Table align={[undefined, undefined, "right", "right"]} head={["Kind", "Scope", "Players", "Counters"]}>
              {detail.open_periods.map((period) => (
                <tr key={period.id}>
                  <td>
                    <Link to={`/servers/${serverRef}/periods/${period.id}`}>{period.display_name}</Link>
                  </td>
                  <td className="muted">{period.scope_target_name ?? "—"}</td>
                  <td className="numeric">{period.players_count}</td>
                  <td className="numeric">{period.counters_count}</td>
                </tr>
              ))}
            </Table>
          )}
          {detail.period_types.length > 0 && (
            <p className="muted flush-bottom">
              Configured kinds:{" "}
              {detail.period_types
                .map((type) => `${type.display_name}${type.is_active ? "" : " (inactive)"}`)
                .join(", ")}
            </p>
          )}
        </Card>
      </div>

      <Can permission="definitions.view">
        <Card title="Events this server knows" action={<span className="muted">{detail.event_types.length} type(s)</span>}>
          <Table head={["Event", "Roles", "Fields", "State"]} empty={detail.event_types.length === 0}>
            {detail.event_types.map((event) => (
              <tr key={event.id}>
                <td>
                  <code>{event.event_name}</code> <span className="muted">{event.display_name}</span>
                </td>
                <td className="muted wrap">
                  {Object.entries(event.roles)
                    .map(([role, type]) => `${role}: ${type}`)
                    .join(", ") || "—"}
                </td>
                <td className="muted wrap">{Object.keys(event.fields).join(", ") || "any"}</td>
                <td>
                  {event.builtin && <Badge tone="info">built-in</Badge>}
                  {!event.is_active && <Badge tone="warn">inactive</Badge>}
                  {event.overridden && <Badge tone="warn">overridden</Badge>}
                </td>
              </tr>
            ))}
          </Table>
        </Card>
      </Can>
    </>
  );
}
