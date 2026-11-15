/**
 * Periods: the maps, days, weeks and events a server has played, with the open ones on top (those come from the
 * daemon's memory and are still counting).
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { OpenPeriod, Page, Period } from "../api/types";
import { useApi } from "../hooks/useApi";
import {
  Badge,
  Can,
  Card,
  ErrorBox,
  Pager,
  Spinner,
  Table,
  errorText,
  formatAgo,
  formatDate,
  formatDuration,
  useConfirm,
} from "../components/ui";

interface PeriodsPayload extends Page<Period> {
  open: OpenPeriod[];
  kinds: { kind: string; display_name: string; is_active: boolean }[];
}

export default function PeriodsPage() {
  const { serverRef = "" } = useParams();
  const [kind, setKind] = useState("");
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const { data, error, loading, reload } = useApi<PeriodsPayload>(serverPath(serverRef, "/periods"), {
    kind: kind || undefined,
    limit: 50,
    offset,
  });

  async function close(periodKind: string) {
    const confirmed = await confirm({
      title: `Close the open ${periodKind} period now?`,
      body: "It ends now and its awards are computed as if it had ended normally. A closed period cannot be reopened.",
      confirmLabel: "Close the period",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.post(serverPath(serverRef, `/periods/${encodeURIComponent(periodKind)}/close`));
      setMessage(`The ${periodKind} period was closed.`);
      reload();
    } catch (caught) {
      setMessage(errorText(caught));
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
          className="input input-filter"
          aria-label="Period kind"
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

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}
      {confirmDialog}

      {(data?.open ?? []).length > 0 && (
        <Card title="Running now">
          <Table head={["Kind", "Scope", "Started", "Players", "Counters", ""]} align={[undefined, undefined, undefined, "right", "right"]}>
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
                    <button type="button" className="button ghost small" onClick={() => close(period.kind)}>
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
            <Table
              head={["Kind", "Scope", "Started", "Ended", "Duration", "Players", "Awards"]}
              align={[undefined, undefined, undefined, undefined, "right", "right", "right"]}
              empty={(data?.items ?? []).length === 0}
            >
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
