/**
 * Periods: the maps, days, weeks and events a server has played, with the open ones on top (those come from the
 * daemon's memory and are still counting).
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, api, serverPath } from "../api/client";
import type { OpenPeriod, Page, Period } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Pager, Spinner, Table, formatAgo, formatDate, formatDuration } from "../components/ui";

interface PeriodsPayload extends Page<Period> {
  open: OpenPeriod[];
  kinds: { kind: string; display_name: string; is_active: boolean }[];
}

export default function PeriodsPage() {
  const { serverRef = "" } = useParams();
  const [kind, setKind] = useState("");
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const { data, error, loading, reload } = useApi<PeriodsPayload>(serverPath(serverRef, "/periods"), {
    kind: kind || undefined,
    limit: 50,
    offset,
  });

  async function close(periodKind: string) {
    if (!window.confirm(`Close the open ${periodKind} period now? Its awards are computed as if it ended normally.`)) return;
    try {
      await api.post(serverPath(serverRef, `/periods/${encodeURIComponent(periodKind)}/close`));
      setMessage(`The ${periodKind} period was closed.`);
      reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Periods</h1>
          <p className="muted">Every window {serverRef} counted stats in, newest first.</p>
        </div>
        <select
          className="input"
          style={{ maxWidth: 200 }}
          value={kind}
          onChange={(event) => {
            setKind(event.target.value);
            setOffset(0);
          }}
        >
          <option value="">All kinds</option>
          {(data?.kinds ?? []).map((item) => (
            <option key={item.kind} value={item.kind}>
              {item.display_name}
            </option>
          ))}
        </select>
      </header>

      {message && <div className="notice">{message}</div>}

      {(data?.open ?? []).length > 0 && (
        <Card title="Running now">
          <Table head={["Kind", "Scope", "Started", "Players", "Counters", ""]}>
            {(data?.open ?? []).map((period) => (
              <tr key={period.id}>
                <td>
                  <Link to={`/servers/${serverRef}/periods/${period.id}`}>{period.display_name}</Link>
                </td>
                <td className="muted">{period.scope_target_name ?? "—"}</td>
                <td className="muted">{formatAgo(period.started_at)}</td>
                <td className="numeric">{period.players_count}</td>
                <td className="numeric">{period.counters_count}</td>
                <td>
                  <Can permission="periods.manage">
                    <button className="button ghost small" onClick={() => close(period.kind)}>
                      Close now
                    </button>
                  </Can>
                </td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      <Card title="History">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table head={["Kind", "Scope", "Started", "Ended", "Duration", "Players", "Awards"]} empty={(data?.items ?? []).length === 0}>
              {(data?.items ?? []).map((period) => (
                <tr key={period.id}>
                  <td>
                    <Link to={`/servers/${serverRef}/periods/${period.id}`}>{period.display_name}</Link>
                    {period.is_open && <Badge tone="online">open</Badge>}
                    {period.aborted && <Badge tone="warn">aborted</Badge>}
                  </td>
                  <td className="muted">{period.scope_target_name ?? "—"}</td>
                  <td className="muted">{formatDate(period.started_at)}</td>
                  <td className="muted">{period.ended_at ? formatAgo(period.ended_at) : "—"}</td>
                  <td className="numeric">{formatDuration(period.duration_seconds)}</td>
                  <td className="numeric">{period.players_count}</td>
                  <td className="numeric">{period.awards_count}</td>
                </tr>
              ))}
            </Table>
            <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
