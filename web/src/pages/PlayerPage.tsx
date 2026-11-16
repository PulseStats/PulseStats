/**
 * A player's profile: their stats (live when they are online), their playtime, the names and IPs they used, their
 * recent sessions and the awards they won. The privacy flags are editable with `players.manage`.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  errorText,
  formatAgo,
  formatDate,
  formatDuration,
  formatValue,
} from "../components/ui";

export default function PlayerPage() {
  const { serverRef = "", targetName = "" } = useParams();
  const { can } = useAuth();
  const path = serverPath(serverRef, `/players/${encodeURIComponent(targetName)}`);
  const { data, error, loading, reload } = useApi<EntityDetail>(path, { sessions: 15 });
  const [message, setMessage] = useState<string | null>(null);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;
  const profile = data.profile;

  async function setPrivacy(field: "hide_rank" | "hide_profile", value: boolean) {
    try {
      await api.patch(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/privacy`), { [field]: value });
      setMessage("Privacy updated.");
      reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  const leaderboardStats = data.stats.filter((stat) => stat.is_leaderboard);
  const otherStats = data.stats.filter((stat) => !stat.is_leaderboard);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{profile?.name ?? data.name}</h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/players`}>players</Link> · <code>{data.target_name}</code> ·{" "}
            <OnlineDot online={data.online} />
            {profile?.first_joined && ` · first joined ${formatDate(profile.first_joined, false)}`}
            {profile?.ip && ` · ${profile.ip}`}
          </p>
        </div>
        <div className="row">
          {data.rank?.position && (
            <Badge tone="info">
              #{data.rank.position} by {data.rank.display_name}
            </Badge>
          )}
          {can("events.view") && (
            <Link className="button ghost small" to={`/servers/${serverRef}/events?target=${encodeURIComponent(targetName)}`}>
              Their events
            </Link>
          )}
        </div>
      </header>

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}

      <div className="stats-row">
        {leaderboardStats.slice(0, 5).map((stat) => (
          <Stat key={stat.stat_key} label={stat.display_name} value={formatValue(stat.value)} />
        ))}
        <Stat label="Playtime" value={formatDuration(data.playtime?.total)} hint={`active ${formatDuration(data.playtime?.active)}`} />
        <Stat label="Last seen" value={formatAgo(profile?.last_seen)} />
      </div>

      <Can permission="players.manage">
        <Card title="Privacy">
          <div className="row gap-lg">
            <label className="checkbox">
              <input
                type="checkbox"
                checked={Boolean(profile?.hide_rank)}
                onChange={(event) => setPrivacy("hide_rank", event.target.checked)}
              />
              Keep out of the leaderboards (<code>hide_rank</code>)
            </label>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={Boolean(profile?.hide_profile)}
                onChange={(event) => setPrivacy("hide_profile", event.target.checked)}
              />
              Hide the profile entirely (<code>hide_profile</code>)
            </label>
          </div>
        </Card>
      </Can>

      <div className="grid wide">
        <Card title="Stats">
          <Table align={[undefined, "right"]} head={["Stat", "Value", "Changed"]} empty={data.stats.length === 0}>
            {[...leaderboardStats, ...otherStats].map((stat) => (
              <tr key={stat.stat_key}>
                <td className="wrap">
                  {stat.display_name} <span className="muted">({stat.stat_key})</span>
                  {stat.is_derived && <Badge tone="warn">derived</Badge>}
                </td>
                <td className="numeric">{formatValue(stat.value)}</td>
                <td className="muted">{stat.updated_at ? formatAgo(stat.updated_at) : "—"}</td>
              </tr>
            ))}
          </Table>
        </Card>

        <div>
          <Card title="Recent sessions">
            <Table align={[undefined, "right", "right"]} head={["Connected", "Duration", "Active", "State"]} empty={(data.sessions ?? []).length === 0}>
              {(data.sessions ?? []).map((session, index) => (
                <tr key={index}>
                  <td className="muted">{formatDate(session.connected_at)}</td>
                  <td className="numeric">{formatDuration(session.seconds?.total)}</td>
                  <td className="numeric">{formatDuration(session.seconds?.active)}</td>
                  <td>
                    {session.disconnected_at === null ? <Badge tone="online">open</Badge> : <span className="muted">{session.state}</span>}
                  </td>
                </tr>
              ))}
            </Table>
          </Card>

          <Card title="Names used">
            <Table align={[undefined, "right"]} head={["Name", "Times", "Last seen"]} empty={(data.names ?? []).length === 0}>
              {(data.names ?? []).map((entry) => (
                <tr key={entry.changed_value}>
                  <td>{entry.changed_value}</td>
                  <td className="numeric">{entry.times_used}</td>
                  <td className="muted">{formatAgo(entry.last_seen)}</td>
                </tr>
              ))}
            </Table>
          </Card>

          {can("players.view_sensitive") && (data.ips ?? []).length > 0 && (
            <Card title="IP addresses">
              <Table align={[undefined, "right"]} head={["IP", "Times", "Last seen"]}>
                {(data.ips ?? []).map((entry) => (
                  <tr key={entry.changed_value}>
                    <td className="muted">{entry.changed_value}</td>
                    <td className="numeric">{entry.times_used}</td>
                    <td className="muted">{formatAgo(entry.last_seen)}</td>
                  </tr>
                ))}
              </Table>
            </Card>
          )}
        </div>
      </div>

      <Card title={`Awards (${data.awards_total ?? 0})`}>
        <Table align={[undefined, "right", "right"]} head={["Award", "Rank", "Value", "Period", "When"]} empty={(data.awards ?? []).length === 0}>
          {(data.awards ?? []).map((award, index) => (
            <tr key={index}>
              <td>{award.display_name}</td>
              <td className="numeric">#{award.rank}</td>
              <td className="numeric">{formatValue(award.value)}</td>
              <td className="muted">
                {award.period_kind}
                {award.period_scope_target_name ? ` · ${award.period_scope_target_name}` : ""}
              </td>
              <td className="muted">
                {award.period_id ? (
                  <Link to={`/servers/${serverRef}/periods/${award.period_id}`}>{formatAgo(award.period_ended_at)}</Link>
                ) : (
                  formatAgo(award.period_ended_at)
                )}
              </td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
