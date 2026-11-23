/**
 * One period: what every entity gained while it was open, and the awards it gave.
 *
 * An open period shows its live counters and what the awards WOULD be if it closed now (`pending_awards`), which
 * is the interesting view while a map is being played.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { PeriodDetail } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Card, Empty, ErrorBox, Spinner, Stat, Table, formatDate, formatDuration, formatValue } from "../components/ui";

export default function PeriodPage() {
  const { serverRef = "", periodId = "" } = useParams();
  const [stat, setStat] = useState("");
  const { data, error, loading, reload } = useApi<PeriodDetail>(serverPath(serverRef, `/periods/${periodId}`), {
    stat: stat || undefined,
  });

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const statKeys = Array.from(new Set(data.counters.map((row) => row.stat_key).filter(Boolean) as string[])).sort();

  return (
    <>
      <header className="page-head">
        <div>
          <h1>
            {data.display_name}
            {data.scope_target_name ? ` · ${data.scope_target_name}` : ""}
          </h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/periods`}>periods</Link> · started {formatDate(data.started_at)}
            {data.ended_at ? ` · ended ${formatDate(data.ended_at)}` : ""}
            {data.is_open && " · still running"}
          </p>
        </div>
        <div className="row">
          {data.is_open && <Badge tone="online">open</Badge>}
          {data.aborted && <Badge tone="warn">aborted</Badge>}
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      <div className="stats-row">
        <Stat label="Players" value={data.players_count} />
        <Stat label="Duration" value={formatDuration(data.duration_seconds)} />
        <Stat label="Counters" value={data.counters.length.toLocaleString()} />
        <Stat label="Awards" value={(data.awards?.length ?? data.pending_awards?.length ?? 0).toLocaleString()} />
      </div>

      <Card
        title={data.is_open ? "Awards if it closed now" : "Awards"}
        action={data.is_open ? <span className="muted">computed from the live counters</span> : null}
      >
        {data.is_open ? (
          <Table align={[undefined, "right", undefined, "right"]} head={["Award", "Rank", "Who", "Value"]} empty={(data.pending_awards ?? []).length === 0}>
            {(data.pending_awards ?? []).map((award, index) => (
              <tr key={index}>
                <td>{award.display_name ?? award.award_key}</td>
                <td className="numeric">#{award.rank}</td>
                <td>
                  {award.target_name && award.entity_type ? (
                    <Link to={`/servers/${serverRef}/types/${award.entity_type}/${encodeURIComponent(award.target_name)}`}>
                      {award.name ?? award.target_name}
                    </Link>
                  ) : (
                    (award.name ?? award.target_name ?? "—")
                  )}
                </td>
                <td className="numeric">{formatValue(award.value)}</td>
              </tr>
            ))}
          </Table>
        ) : (
          <Table align={[undefined, "right", undefined, "right"]} head={["Award", "Rank", "Who", "Value"]} empty={(data.awards ?? []).length === 0}>
            {(data.awards ?? []).map((award, index) => (
              <tr key={index}>
                <td>{award.display_name}</td>
                <td className="numeric">#{award.rank}</td>
                <td>
                  {award.target_name ? (
                    <Link to={`/servers/${serverRef}/players/${encodeURIComponent(award.target_name)}`}>
                      {award.name ?? award.target_name}
                    </Link>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="numeric">{formatValue(award.value)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>

      <Card
        title="Counters"
        action={
          <select
            className="input input-filter"
            aria-label="Stat"
            value={stat}
            onChange={(event) => setStat(event.target.value)}
          >
            <option value="">All stats</option>
            {statKeys.map((key) => (
              <option key={key} value={key}>
                {key}
              </option>
            ))}
          </select>
        }
      >
        <Table align={[undefined, undefined, undefined, "right", "right", "right"]} head={["Entity", "Type", "Stat", "Gained", "Before", "After"]} empty={data.counters.length === 0}>
          {data.counters.map((row, index) => (
            <tr key={index}>
              <td>
                {row.target_name && row.entity_type ? (
                  <Link to={`/servers/${serverRef}/types/${row.entity_type}/${encodeURIComponent(row.target_name)}`}>
                    {row.name ?? row.target_name}
                  </Link>
                ) : (
                  (row.name ?? "—")
                )}
              </td>
              <td className="muted">{row.entity_type ?? "—"}</td>
              <td>
                <code>{row.stat_key ?? "?"}</code>
              </td>
              <td className="numeric">{formatValue(row.value)}</td>
              <td className="numeric muted">{formatValue((row as { start_value?: unknown }).start_value)}</td>
              <td className="numeric muted">{formatValue((row as { end_value?: unknown }).end_value)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
