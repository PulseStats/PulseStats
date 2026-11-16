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
  AdvancedSearch,
  Badge,
  Can,
  Card,
  ErrorBox,
  Field,
  Pager,
  Spinner,
  Table,
  formatAgo,
  formatDate,
  formatDuration,
  useConfirm,
  useToast,
} from "../components/ui";

interface PeriodsPayload extends Page<Period> {
  open: OpenPeriod[];
  kinds: { kind: string; display_name: string; is_active: boolean }[];
}

/** A date-time field gives a local moment; the API takes an instant and the daemon stores UTC. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export default function PeriodsPage() {
  const { serverRef = "" } = useParams();
  const [kind, setKind] = useState("");
  const [state, setState] = useState<"any" | "open" | "closed">("any");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [offset, setOffset] = useState(0);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<PeriodsPayload>(serverPath(serverRef, "/periods"), {
    kind: kind || undefined,
    state,
    since: asMoment(since),
    until: asMoment(until),
    limit: 50,
    offset,
  });
  const activeFilters = [state === "any" ? "" : state, since, until].filter(Boolean).length;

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
      toast.success(`The ${periodKind} period was closed`, "Its awards were computed as if it had ended normally.");
      reload();
    } catch (caught) {
      toast.failure(`Could not close the ${periodKind} period`, caught);
    }
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Periods</h1>
          <p>Every window {serverRef} counted stats in, newest first.</p>
        </div>
      </header>

      <div className="toolbar">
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
        <AdvancedSearch
          activeCount={activeFilters}
          onClear={() => {
            setState("any");
            setSince("");
            setUntil("");
            setOffset(0);
          }}
        >
          <Field label="State" hint="Only the closed ones also hides the live list above.">
            <select
              className="input"
              value={state}
              onChange={(event) => {
                setState(event.target.value as typeof state);
                setOffset(0);
              }}
            >
              <option value="any">Open and closed</option>
              <option value="open">Only the open ones</option>
              <option value="closed">Only the closed ones</option>
            </select>
          </Field>
          <Field label="Started after">
            <input
              className="input"
              type="datetime-local"
              value={since}
              onChange={(event) => {
                setSince(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
          <Field label="Started before">
            <input
              className="input"
              type="datetime-local"
              value={until}
              onChange={(event) => {
                setUntil(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
        </AdvancedSearch>
        <span className="spacer" />
        <button type="button" className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </div>

      {confirmDialog}

      {(data?.open ?? []).length > 0 && (
        <Card title="Running now" bodyClassName="flush">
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

      <Card title="History" bodyClassName="flush">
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
