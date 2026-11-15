/**
 * The daemon's settings (`pulsestats_settings`). They are read when the daemon starts, so the page says plainly
 * which ones need a restart, and which ones an environment variable is overriding (then editing the row here
 * changes nothing until that variable is removed).
 *
 * Values are JSON: a list stays a list, `false` stays a boolean. The editor therefore takes JSON text, and the
 * API validates the whole change before writing any of it.
 */
import { useState } from "react";

import { ApiError, api } from "../api/client";
import type { Setting } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, Table, formatAgo } from "../components/ui";

export default function SettingsPage() {
  const { data, error, loading, reload } = useApi<{ items: Setting[] }>("/api/settings");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  async function save() {
    setMessage(null);
    const values: Record<string, unknown> = {};
    for (const [key, raw] of Object.entries(edits)) {
      try {
        values[key] = JSON.parse(raw);
      } catch {
        values[key] = raw;                    // a bare string the user did not quote
      }
    }
    try {
      const response = await api.put<{ restart_required: string[] }>("/api/settings", { values });
      setEdits({});
      setMessage(
        response.restart_required.length
          ? `Saved. Restart the daemon to apply: ${response.restart_required.join(", ")}.`
          : "Saved. Restart the daemon to apply the change.",
      );
      reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  const rows = (data?.items ?? []).filter((row) => row.key.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="muted">
            Stored in the database and read at startup. An environment variable{" "}
            <code>PULSESTATS__Section__key</code> wins over a row here.
          </p>
        </div>
        <div className="row">
          <input
            className="input"
            style={{ maxWidth: 220 }}
            placeholder="Filter keys"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
          <Can permission="settings.manage">
            <button className="button" onClick={save} disabled={Object.keys(edits).length === 0}>
              Save {Object.keys(edits).length || ""} change(s)
            </button>
          </Can>
        </div>
      </header>

      {message && <div className="notice">{message}</div>}

      <Card>
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <Table head={["Key", "Stored value", "In use", "Default", "New value (JSON)", "Changed"]} empty={rows.length === 0}>
            {rows.map((row) => (
              <tr key={row.key}>
                <td className="wrap">
                  <code>{row.key}</code>
                  {row.description && <div className="muted wrap">{row.description}</div>}
                  <div className="row">
                    {row.from_environment && <Badge tone="warn">from the environment</Badge>}
                    {row.restart_required && <Badge tone="info">restart needed</Badge>}
                  </div>
                </td>
                <td className="muted">
                  <code>{JSON.stringify(row.value)}</code>
                </td>
                <td className="muted">
                  <code>{JSON.stringify(row.effective_value)}</code>
                </td>
                <td className="muted">
                  <code>{JSON.stringify(row.default)}</code>
                </td>
                <td>
                  <Can permission="settings.manage" fallback={<span className="muted">—</span>}>
                    <input
                      className="input"
                      style={{ minWidth: 160 }}
                      placeholder={JSON.stringify(row.value)}
                      value={edits[row.key] ?? ""}
                      onChange={(event) => setEdits({ ...edits, [row.key]: event.target.value })}
                    />
                  </Can>
                </td>
                <td className="muted">{formatAgo(row.updated_at)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
