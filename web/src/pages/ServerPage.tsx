/**
 * A server's overview: who is online right now, the entity types (the menu of everything it tracks), the periods
 * that are running, and the totals behind it.
 *
 * The online list and the open periods come from the daemon's memory, so this page polls; the totals are counts
 * and do not.
 */
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityTypeDetail, OnlinePlayer, ServerDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { ServerHeader } from "../components/Layout";
import { ServerDialog } from "../components/AdminForms";
import { IconEdit, IconRefresh, IconTrash } from "../components/icons";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Spinner,
  Stat,
  Table,
  Thumb,
  Tile,
  formatDuration,
  useConfirm,
  useToast,
} from "../components/ui";

interface OnlinePayload {
  source: "daemon" | "database";
  players_online: number;
  items: OnlinePlayer[];
}

export default function ServerPage() {
  const { serverRef = "" } = useParams();
  const navigate = useNavigate();
  const server = useApi<ServerDetail>(serverPath(serverRef), undefined, { refreshMs: 15000 });
  const { can } = useAuth();
  // the online list is a players.view endpoint: without it, do not poll a 403 every ten seconds
  const canSeePlayers = can("players.view");
  const online = useApi<OnlinePayload>(canSeePlayers ? serverPath(serverRef, "/players/online") : null, undefined, {
    refreshMs: 10000,
  });

  const [editing, setEditing] = useState(false);
  // only while the dialog is open: it is the one place that needs the player type's ranked stats
  const playerType = useApi<EntityTypeDetail>(editing ? serverPath(serverRef, "/entity-types/player") : null);
  const games = useApi<{ items: { short_name: string; name: string }[] }>(editing ? "/api/games" : null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  async function remove(detail: ServerDetail) {
    const confirmed = await confirm({
      title: `Delete ${detail.name}?`,
      body: (
        <>
          <p>
            The database refuses it while the server still owns entities, stats or events — which is the point:
            deleting a server must not silently wipe its history.
          </p>
          <p className="muted">To stop it from counting instead, edit it and turn it off.</p>
        </>
      ),
      confirmLabel: "Delete the server",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/servers/${encodeURIComponent(detail.short_name)}`);
      toast.success(`${detail.name} deleted`);
      navigate("/games");
    } catch (caught) {
      toast.failure(`Could not delete ${detail.name}`, caught);
    }
  }

  if (server.loading && !server.data) return <Spinner />;
  if (server.error) return <ErrorBox error={server.error} onRetry={server.reload} />;
  if (!server.data) return <Empty />;
  const detail = server.data;
  const totals = detail.totals ?? {};

  return (
    <>
      <ServerHeader server={detail}>
        <Can permission="servers.manage">
          <button type="button" className="button ghost small" onClick={() => setEditing(true)}>
            <IconEdit /> Edit
          </button>
          <Link className="button ghost small" to={`/servers/${serverRef}/config`}>
            Configuration
          </Link>
          <button type="button" className="button ghost small" onClick={() => void remove(detail)}>
            <IconTrash /> Delete
          </button>
        </Can>
        <button type="button" className="button ghost small" onClick={server.reload}>
          <IconRefresh /> Refresh
        </button>
      </ServerHeader>

      <div className="stats-row">
        <Stat label="Players online" value={detail.is_online ? detail.players_online : "—"} />
        <Stat label="Players known" value={(totals.players ?? 0).toLocaleString()} />
        <Stat
          label="Entities"
          value={(totals.entities ?? 0).toLocaleString()}
          hint={`${detail.cached_entities} cached`}
        />
        <Stat
          label="Events logged"
          value={(totals.events ?? 0).toLocaleString()}
          hint={`${detail.buffered_events} buffered`}
        />
        <Stat label="Sessions" value={(totals.sessions ?? 0).toLocaleString()} />
      </div>

      {canSeePlayers && (
        <Card
          title="Online now"
          action={
            <span className="muted">
              {online.data?.source === "database"
                ? "from the last known sessions (server offline)"
                : "live from the daemon"}
            </span>
          }
          bodyClassName="flush"
        >
          {online.error ? (
            <ErrorBox error={online.error} onRetry={online.reload} />
          ) : (
            <Table
              align={[undefined, undefined, "right"]}
              head={["Player", "State", "Session", "SteamID"]}
              empty={(online.data?.items ?? []).length === 0}
            >
              {(online.data?.items ?? []).map((player) => (
                <tr key={player.target_name}>
                  <td>
                    <span className="cell-main">
                      <Thumb src={null} name={player.name} size="xs" rounded />
                      <Link
                        to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`}
                        className="truncate"
                      >
                        {player.name}
                      </Link>
                      {player.is_bot && <Badge>bot</Badge>}
                    </span>
                  </td>
                  <td>
                    <Badge tone={player.state === "active" ? "online" : "warn"}>{player.state}</Badge>
                  </td>
                  <td className="numeric">{formatDuration(player.seconds?.total)}</td>
                  <td className="muted mono">{player.target_name}</td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}

      <Can permission="definitions.view">
        <div className="row between" style={{ marginBottom: "0.75rem" }}>
          <h3 className="flush">What this server tracks</h3>
          <Link className="button ghost small" to={`/servers/${serverRef}/types`}>
            All types
          </Link>
        </div>
        <div className="grid narrow">
          {detail.entity_types.map((type) => (
            <Tile key={type.id}>
              <div className="tile-head">
                <Thumb src={type.image} name={type.display_name} size="sm" />
                <div style={{ minWidth: 0 }}>
                  <div className="tile-title">
                    <Link to={`/servers/${serverRef}/types/${type.code}`}>{type.display_name}</Link>
                  </div>
                  <code className="muted">{type.code}</code>
                </div>
              </div>
              <div className="tile-foot">
                <strong className="big-number">
                  {(type.entities_count ?? type.cached_entities).toLocaleString()}
                </strong>
                <span>
                  {type.stats_count} stat(s) · {type.infos_count} info(s)
                </span>
              </div>
            </Tile>
          ))}
        </div>
      </Can>

      <div className="grid wide" style={{ marginTop: "1rem" }}>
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
            <p className="muted flush-bottom" style={{ marginTop: "0.75rem" }}>
              Configured kinds:{" "}
              {detail.period_types
                .map((type) => `${type.display_name}${type.is_active ? "" : " (inactive)"}`)
                .join(", ")}
            </p>
          )}
        </Card>

        <Can permission="definitions.view">
          <Card
            title="Events this server knows"
            action={
              <Link className="button ghost small" to={`/servers/${serverRef}/events`}>
                {detail.event_types.length} type(s)
              </Link>
            }
            bodyClassName="flush"
          >
            <Table head={["Event", "Roles", "State"]} empty={detail.event_types.length === 0}>
              {detail.event_types.slice(0, 12).map((event) => (
                <tr key={event.id}>
                  <td>
                    <code>{event.event_name}</code>
                  </td>
                  <td className="muted wrap">
                    {Object.entries(event.roles)
                      .map(([role, type]) => `${role}: ${type}`)
                      .join(", ") || "—"}
                  </td>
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
      </div>

      {confirmDialog}
      {editing && (
        <ServerDialog
          existing={detail}
          games={games.data?.items ?? [{ short_name: detail.game_short_name, name: detail.game_short_name }]}
          playerStats={(playerType.data?.stats ?? []).filter((stat) => stat.is_leaderboard && !stat.is_derived)}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            server.reload();
          }}
        />
      )}
    </>
  );
}
