/**
 * A server's configuration (`pulsestats_servers_config`): the values rules read as `config.*` plus the daemon's
 * own per-server switches (MinPlayers, bot handling).
 *
 * Each row says where its value comes from — an override, the `ServerConfig_Default.*` settings, or a default a
 * plugin registered — because "why is this 2?" is the whole point of the page. Saving applies to the running
 * server immediately; clearing an override puts the default back.
 */
import { useState } from "react";
import { useParams } from "react-router-dom";

import { ApiError, api, serverPath } from "../api/client";
import type { ConfigRow, ServerSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, Table, formatValue } from "../components/ui";

export default function ConfigPage() {
  const { serverRef = "" } = useParams();
  const config = useApi<{ items: ConfigRow[] }>(serverPath(serverRef, "/config"));
  const server = useApi<ServerSummary>(serverPath(serverRef));
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  async function save() {
    setMessage(null);
    const values: Record<string, unknown> = {};
    for (const [key, raw] of Object.entries(edits)) {
      if (raw === "") {
        values[key] = null;                      // null removes the override
      } else if (raw === "true" || raw === "false") {
        values[key] = raw === "true";
      } else if (raw.trim() !== "" && !Number.isNaN(Number(raw))) {
        values[key] = Number(raw);
      } else {
        values[key] = raw;
      }
    }
    try {
      await api.put(serverPath(serverRef, "/config"), { values });
      setEdits({});
      setMessage("Saved and applied to the running server.");
      config.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function rotateToken() {
    if (!window.confirm("Generate a new token? The game server stops being able to connect until you update its config.")) return;
    try {
      const response = await api.post<{ token: string }>(serverPath(serverRef, "/token"));
      setToken(response.token);
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  const rows = (config.data?.items ?? []).filter((row) => row.key.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Configuration</h1>
          <p className="muted">
            {server.data?.name ?? serverRef} · values rules read as <code>config.*</code>, plus the daemon's own
            per-server switches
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
          <Can permission="servers.manage">
            <button className="button" onClick={save} disabled={Object.keys(edits).length === 0}>
              Save {Object.keys(edits).length || ""} change(s)
            </button>
            <button className="button ghost small" onClick={rotateToken}>
              New token
            </button>
          </Can>
        </div>
      </header>

      {message && <div className="notice">{message}</div>}
      {token && (
        <div className="notice warn">
          <strong>New token (shown once):</strong> <code>{token}</code>
          <div className="muted">
            Set it as <code>sm_pulsestats_token</code> on the game server. The old token no longer works.
          </div>
        </div>
      )}

      <Card>
        {config.error ? (
          <ErrorBox error={config.error} onRetry={config.reload} />
        ) : config.loading && !config.data ? (
          <Spinner />
        ) : (
          <Table head={["Key", "Effective value", "Source", "Default", "Override with"]} empty={rows.length === 0}>
            {rows.map((row) => (
              <tr key={row.key}>
                <td>
                  <code>{row.key}</code>
                </td>
                <td className="numeric">{formatValue(row.value)}</td>
                <td>
                  <Badge tone={row.source === "override" ? "info" : "neutral"}>{row.source}</Badge>
                </td>
                <td className="muted numeric">{formatValue(row.default)}</td>
                <td>
                  <Can permission="servers.manage" fallback={<span className="muted">—</span>}>
                    <input
                      className="input"
                      style={{ maxWidth: 160 }}
                      placeholder={row.source === "override" ? "empty = remove override" : "set an override"}
                      value={edits[row.key] ?? ""}
                      onChange={(event) => setEdits({ ...edits, [row.key]: event.target.value })}
                    />
                  </Can>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
