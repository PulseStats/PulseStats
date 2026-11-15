/**
 * A server's configuration (`pulsestats_servers_config`): the values rules read as `config.*` plus the daemon's
 * own per-server switches (MinPlayers, bot handling).
 *
 * Each row says where its value comes from — an override, the `ServerConfig_Default.*` settings, or a default a
 * plugin registered — because "why is this 2?" is the whole point of the page. Saving applies to the running
 * server immediately.
 *
 * A value keeps the type it has (a number stays a number, `true` a boolean; text for a string key needs no quotes)
 * and what does not parse is flagged here instead of being sent as a string. Clearing a field is "no change";
 * "Remove override" is the explicit action that sends `null`, which the API reads as "delete the override row,
 * back to the default".
 */
import { useState } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { ConfigRow, ServerSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, Table, errorText, formatValue, jsonKind, parseTyped, useConfirm } from "../components/ui";

function expectedKind(row: ConfigRow) {
  const kind = jsonKind(row.value);
  return kind === "unknown" ? jsonKind(row.default) : kind;
}

export default function ConfigPage() {
  const { serverRef = "" } = useParams();
  const config = useApi<{ items: ConfigRow[] }>(serverPath(serverRef, "/config"));
  const server = useApi<ServerSummary>(serverPath(serverRef));
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [removals, setRemovals] = useState<string[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [confirmDialog, confirm] = useConfirm();

  const byKey = new Map((config.data?.items ?? []).map((row) => [row.key, row]));
  const parsed = Object.fromEntries(
    Object.entries(edits).map(([key, raw]) => {
      const row = byKey.get(key);
      return [key, parseTyped(raw, row ? expectedKind(row) : "unknown", { scalarOnly: true })];
    }),
  );
  const invalid = Object.values(parsed).some((result) => "error" in result);
  const count = Object.keys(edits).length + removals.length;

  function edit(key: string, raw: string) {
    // an emptied field is "no change": only "Remove override" sends a null
    setEdits(({ [key]: _previous, ...others }) => (raw === "" ? others : { ...others, [key]: raw }));
  }

  function toggleRemoval(key: string) {
    setRemovals((previous) => (previous.includes(key) ? previous.filter((item) => item !== key) : [...previous, key]));
    edit(key, "");
  }

  async function save() {
    if (invalid || count === 0) return;
    setMessage(null);
    const values: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsed)) {
      if ("value" in result) values[key] = result.value;
    }
    for (const key of removals) values[key] = null;          // null deletes the override row
    try {
      await api.put(serverPath(serverRef, "/config"), { values });
      setEdits({});
      setRemovals([]);
      setMessage("Saved and applied to the running server.");
      config.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function rotateToken() {
    const confirmed = await confirm({
      title: "Generate a new token?",
      body: "The current token stops working at once: the game server cannot connect until sm_pulsestats_token is updated on it.",
      confirmLabel: "Generate a new token",
      danger: true,
    });
    if (!confirmed) return;
    try {
      const response = await api.post<{ token: string }>(serverPath(serverRef, "/token"));
      setToken(response.token);
    } catch (caught) {
      setMessage(errorText(caught));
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
            type="search"
            aria-label="Filter configuration keys"
            placeholder="Filter keys"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
          <Can permission="servers.manage">
            {count > 0 && (
              <button
                type="button"
                className="button ghost"
                onClick={() => {
                  setEdits({});
                  setRemovals([]);
                }}
              >
                Discard
              </button>
            )}
            <button type="button" className="button" onClick={save} disabled={count === 0 || invalid}>
              Save {count || ""} change(s)
            </button>
            <button type="button" className="button ghost small" onClick={rotateToken}>
              New token
            </button>
          </Can>
        </div>
      </header>

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}
      {invalid && <div className="notice warn">Fix the values marked invalid before saving.</div>}
      {confirmDialog}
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
          <Table
            head={["Key", "Effective value", "Source", "Default", "Override with"]}
            align={[undefined, "right", undefined, "right"]}
            empty={rows.length === 0}
          >
            {rows.map((row) => {
              const result = parsed[row.key];
              const error = result && "error" in result ? result.error : null;
              const errorId = `config-error-${row.key}`;
              const removing = removals.includes(row.key);
              return (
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
                      <div className="row nowrap">
                        <input
                          className="input input-value"
                          aria-label={`Override for ${row.key} (${expectedKind(row)})`}
                          aria-invalid={Boolean(error)}
                          aria-describedby={error ? errorId : undefined}
                          disabled={removing}
                          placeholder={removing ? "override removed on save" : "set an override"}
                          value={edits[row.key] ?? ""}
                          onChange={(event) => edit(row.key, event.target.value)}
                        />
                        {row.source === "override" && (
                          <button
                            type="button"
                            className="button ghost small"
                            aria-pressed={removing}
                            onClick={() => toggleRemoval(row.key)}
                          >
                            {removing ? "Keep override" : "Remove override"}
                          </button>
                        )}
                      </div>
                      {error && (
                        <span id={errorId} className="field-error">
                          {error}
                        </span>
                      )}
                    </Can>
                  </td>
                </tr>
              );
            })}
          </Table>
        )}
      </Card>
    </>
  );
}
