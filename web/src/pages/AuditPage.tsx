/**
 * The audit log: every write the panel made, with who did it and from where. A deleted user keeps their history,
 * because the username is copied into the row.
 */
import { useState } from "react";

import type { AuditEntry } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import { Card, ErrorBox, Pager, Spinner, Table, formatDate } from "../components/ui";

export default function AuditPage() {
  const [action, setAction] = useState("");
  const [username, setUsername] = useState("");
  const [offset, setOffset] = useState(0);
  const debouncedUser = useDebounced(username);
  const { data, error, loading, reload } = useApi<{ items: AuditEntry[]; total: number; limit: number }>("/api/audit", {
    action: action || undefined,
    username: debouncedUser || undefined,
    limit: 50,
    offset,
  });

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Audit log</h1>
          <p className="muted">{(data?.total ?? 0).toLocaleString()} entries</p>
        </div>
        <div className="row">
          <input
            className="input"
            type="search"
            aria-label="Filter by action prefix"
            placeholder="Action prefix (server., user.)"
            value={action}
            onChange={(event) => {
              setAction(event.target.value);
              setOffset(0);
            }}
          />
          <input
            className="input input-narrow"
            type="search"
            aria-label="Filter by username"
            placeholder="Username"
            value={username}
            onChange={(event) => {
              setUsername(event.target.value);
              setOffset(0);
            }}
          />
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      <Card>
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table head={["When", "Who", "Action", "Target", "Detail", "IP"]} empty={(data?.items ?? []).length === 0}>
              {(data?.items ?? []).map((entry) => (
                <tr key={entry.id}>
                  <td className="muted">{formatDate(entry.created_at)}</td>
                  <td>{entry.username}</td>
                  <td>
                    <code>{entry.action}</code>
                  </td>
                  <td className="muted">{entry.target || "—"}</td>
                  <td className="muted wrap">
                    {entry.detail ? <code>{JSON.stringify(entry.detail)}</code> : "—"}
                  </td>
                  <td className="muted">{entry.ip || "—"}</td>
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
