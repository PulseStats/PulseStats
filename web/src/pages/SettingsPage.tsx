/**
 * The daemon's settings (`pulsestats_settings`). They are read when the daemon starts, so the page says plainly
 * which ones need a restart, and which ones an environment variable is overriding (then editing the row here
 * changes nothing until that variable is removed).
 *
 * Values are JSON: a list stays a list, `false` stays a boolean. The editor takes JSON text, checks it here
 * against the type of the setting's default (a number stays a number, text for a string setting needs no quotes)
 * and refuses to save what does not parse; the API then validates the whole change before writing any of it.
 *
 * Clearing a field means "no change". "Use default" fills in the default value explicitly: the API stores what it
 * is sent, and a `null` would be stored as null (not as "the default"), so the default itself is sent.
 */
import { useState } from "react";

import { api } from "../api/client";
import type { Setting } from "../api/types";
import { useApi } from "../hooks/useApi";
import {
  Badge,
  Can,
  Card,
  ErrorBox,
  SearchInput,
  Spinner,
  Table,
  errorText,
  formatAgo,
  jsonKind,
  parseTyped,
} from "../components/ui";

function expectedKind(row: Setting) {
  const kind = jsonKind(row.default);
  return kind === "unknown" ? jsonKind(row.value) : kind;
}

export default function SettingsPage() {
  const { data, error, loading, reload } = useApi<{ items: Setting[] }>("/api/settings");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  const byKey = new Map((data?.items ?? []).map((row) => [row.key, row]));
  const parsed = Object.fromEntries(
    Object.entries(edits).map(([key, raw]) => {
      const row = byKey.get(key);
      return [key, parseTyped(raw, row ? expectedKind(row) : "unknown")];
    }),
  );
  const invalid = Object.values(parsed).some((result) => "error" in result);
  const count = Object.keys(edits).length;

  function edit(key: string, raw: string) {
    // an emptied field is "no change", never an empty string or a null sent to the API
    setEdits(({ [key]: _previous, ...others }) => (raw === "" ? others : { ...others, [key]: raw }));
  }

  async function save() {
    if (invalid || count === 0) return;
    setMessage(null);
    const values: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsed)) {
      if ("value" in result) values[key] = result.value;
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
      setMessage(errorText(caught));
    }
  }

  const rows = (data?.items ?? []).filter((row) => row.key.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p>
            Stored in the database and read at startup. An environment variable{" "}
            <code>PULSESTATS__Section__key</code> wins over a row here.
          </p>
        </div>
        <div className="row">
          <Can permission="settings.manage">
            {count > 0 && (
              <button type="button" className="button ghost" onClick={() => setEdits({})}>
                Discard
              </button>
            )}
            <button type="button" className="button" onClick={save} disabled={count === 0 || invalid}>
              Save{count ? ` ${count} change(s)` : ""}
            </button>
          </Can>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput value={filter} onChange={setFilter} placeholder="Search a setting" />
        <span className="spacer" />
        <span className="muted">
          {rows.length} of {data?.items.length ?? 0}
        </span>
      </div>

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}
      {invalid && <div className="notice warn">Fix the values marked invalid before saving.</div>}

      <Card bodyClassName="flush">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <Table head={["Key", "Stored value", "In use", "Default", "New value (JSON)", "Changed"]} empty={rows.length === 0}>
            {rows.map((row) => {
              const result = parsed[row.key];
              const error = result && "error" in result ? result.error : null;
              const errorId = `setting-error-${row.key}`;
              const isDefault = JSON.stringify(row.value) === JSON.stringify(row.default);
              return (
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
                      <div className="row nowrap">
                        <input
                          className="input input-value"
                          aria-label={`New value for ${row.key} (${expectedKind(row)})`}
                          aria-invalid={Boolean(error)}
                          aria-describedby={error ? errorId : undefined}
                          placeholder={JSON.stringify(row.value)}
                          value={edits[row.key] ?? ""}
                          onChange={(event) => edit(row.key, event.target.value)}
                        />
                        {!isDefault && (
                          <button
                            type="button"
                            className="button ghost small"
                            title={`Fill in the default: ${JSON.stringify(row.default)}`}
                            onClick={() => edit(row.key, JSON.stringify(row.default))}
                          >
                            Use default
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
                  <td className="muted">{formatAgo(row.updated_at)}</td>
                </tr>
              );
            })}
          </Table>
        )}
      </Card>
    </>
  );
}
