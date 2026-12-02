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
 *
 * The table is four columns, not six. A setting's stored value, the value in use and its default are three
 * readings of one thing, and giving each a column of its own — with `white-space: nowrap`, next to a text field
 * and a button — pushed the table several screens wide for the sake of three values that are usually identical.
 * They live in one cell now: the value in use, with the other two under it only when they differ from it.
 */
import { useState } from "react";

import { api } from "../api/client";
import type { Setting } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus } from "../components/icons";
import UpdateCard from "../components/UpdateCard";
import {
  Badge,
  Can,
  Card,
  ErrorBox,
  Field,
  Modal,
  SearchInput,
  Spinner,
  Table,
  errorText,
  formatAgo,
  jsonKind,
  parseTyped,
  useToast,
} from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";

function expectedKind(row: Setting) {
  const kind = jsonKind(row.default);
  return kind === "unknown" ? jsonKind(row.value) : kind;
}

/** The one open-ended family: the per-server defaults a rule reads as `config.<name>` (see routes/admin.py). */
const OPEN_PREFIX = "ServerConfig_Default.";

const SETTINGS_SEARCH = { q: "" };

export default function SettingsPage() {
  const { data, error, loading, reload } = useApi<{ items: Setting[] }>("/api/settings");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(SETTINGS_SEARCH);
  const filter = url.q;
  const setFilter = (value: string) => setUrl({ q: value });
  const [adding, setAdding] = useState(false);
  const toast = useToast();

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
      const response = await api.put<{ restart_required: string[]; applied_now: string[] }>("/api/settings", {
        values,
      });
      setEdits({});
      // What was saved and what is actually in effect are two different answers, and saying only the first is
      // how somebody ends up believing a Steam Web API key is live when it is not (#193). The daemon now takes
      // the Steam settings immediately and says which keys those were.
      const appliedNow = response.applied_now ?? [];
      const pending = Object.keys(values).filter((key) => !appliedNow.includes(key));
      setMessage(
        pending.length === 0
          ? `Saved and applied to the running daemon: ${appliedNow.join(", ")}.`
          : response.restart_required.length
            ? `Saved. Restart the daemon to apply: ${response.restart_required.join(", ")}.`
            : "Saved. Restart the daemon to apply the change.",
      );
      toast.success(`${Object.keys(values).length} setting(s) saved`);
      reload();
    } catch (caught) {
      setMessage(errorText(caught));
      toast.failure("Could not save the settings", caught);
    }
  }

  const needle = filter.trim().toLowerCase();
  const rows = (data?.items ?? []).filter(
    (row) => row.key.toLowerCase().includes(needle) || (row.description ?? "").toLowerCase().includes(needle),
  );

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
            <button type="button" className="button ghost" onClick={() => setAdding(true)}>
              <IconPlus /> Add a setting
            </button>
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

      <UpdateCard />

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
          <Table
            head={["Setting", "Value", "New value (JSON)", "Changed"]}
            align={[undefined, undefined, undefined, undefined]}
            empty={rows.length === 0}
          >
            {rows.map((row) => {
              const result = parsed[row.key];
              const error = result && "error" in result ? result.error : null;
              const errorId = `setting-error-${row.key}`;
              const stored = JSON.stringify(row.value);
              const inUse = JSON.stringify(row.effective_value);
              const fallback = JSON.stringify(row.default);
              const isDefault = stored === fallback;
              return (
                <tr key={row.key}>
                  <td className="cell-wide">
                    <code className="wrap">{row.key}</code>
                    {row.description && <div className="muted wrap">{row.description}</div>}
                    {(row.from_environment || row.restart_required) && (
                      <div className="row">
                        {row.from_environment && <Badge tone="warn">from the environment</Badge>}
                        {row.restart_required && <Badge tone="info">restart needed</Badge>}
                      </div>
                    )}
                  </td>
                  <td className="cell-value">
                    <code className="wrap">{inUse}</code>
                    {inUse !== stored && (
                      <div className="muted wrap">
                        stored: <code>{stored}</code>
                      </div>
                    )}
                    {!isDefault && (
                      <div className="muted wrap">
                        default: <code>{fallback}</code>
                      </div>
                    )}
                  </td>
                  <td>
                    <Can permission="settings.manage" fallback={<span className="muted">—</span>}>
                      <div className="row nowrap">
                        <input
                          className="input input-value"
                          aria-label={`New value for ${row.key} (${expectedKind(row)})`}
                          aria-invalid={Boolean(error)}
                          aria-describedby={error ? errorId : undefined}
                          placeholder={stored}
                          value={edits[row.key] ?? ""}
                          onChange={(event) => edit(row.key, event.target.value)}
                        />
                        {!isDefault && (
                          <button
                            type="button"
                            className="button ghost small"
                            title={`Fill in the default: ${fallback}`}
                            onClick={() => edit(row.key, fallback)}
                          >
                            Default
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

      {adding && (
        <AddSettingDialog
          existing={(data?.items ?? []).map((row) => row.key)}
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            reload();
          }}
        />
      )}
    </>
  );
}

/**
 * Add a row for a setting that has none.
 *
 * The API takes two kinds of key and this says which in the dialog rather than letting somebody find out from a
 * 400: a known setting the daemon has not seeded (added in a newer version than the one that wrote the table),
 * and a new `ServerConfig_Default.*` knob — the per-server defaults, which a rule reads as `config.<name>`
 * before any plugin registers a default for it. The daemon reads settings at startup, so the dialog says the
 * row needs a restart before anything uses it.
 */
function AddSettingDialog({
  existing,
  onClose,
  onSaved,
}: {
  existing: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [key, setKey] = useState(OPEN_PREFIX);
  const [raw, setRaw] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const trimmed = key.trim();
  const parsed = parseTyped(raw, "unknown");
  const clash = existing.includes(trimmed);
  const parseError = raw !== "" && "error" in parsed ? parsed.error : null;
  const ready = Boolean(trimmed) && !trimmed.endsWith(".") && !clash && raw !== "" && !parseError;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/settings", {
        key: trimmed,
        value: "value" in parsed ? parsed.value : raw,
        description: description.trim() || null,
      });
      toast.success(`${trimmed} added`, "Restart the daemon to apply it.");
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
      toast.failure("Could not add the setting", caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Add a setting"
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="add-setting" className="button" disabled={busy || !ready}>
            {busy ? "Adding…" : "Add the setting"}
          </button>
        </>
      }
    >
      <form id="add-setting" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="muted">
          Two kinds of key can be added: a setting this daemon knows but has no row for yet, and a new{" "}
          <code>{OPEN_PREFIX}*</code> knob — the fallback every server's configuration reads, which a rule names
          as <code>config.&lt;name&gt;</code>. Anything else is refused, because a typo would become a row
          nothing ever reads.
        </p>
        <Field
          label="Key"
          htmlFor="setting-key"
          hint="Dotted, no spaces."
          error={clash ? `${trimmed} already has a row: edit it in the table instead.` : undefined}
        >
          <input
            id="setting-key"
            className="input mono"
            required
            maxLength={128}
            value={key}
            aria-invalid={clash || undefined}
            onChange={(event) => setKey(event.target.value)}
          />
        </Field>
        <Field
          label="Value (JSON)"
          htmlFor="setting-value"
          hint='A number stays a number, true/false a boolean, a list a list; text needs no quotes.'
          error={parseError ?? undefined}
        >
          <input
            id="setting-value"
            className="input mono"
            required
            value={raw}
            aria-invalid={Boolean(parseError) || undefined}
            onChange={(event) => setRaw(event.target.value)}
          />
        </Field>
        <Field label="Description" htmlFor="setting-description" hint="Optional: what it is for, shown in this table.">
          <input
            id="setting-description"
            className="input"
            maxLength={255}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
        <p className="muted">The daemon reads its settings when it starts: restart it to apply the new row.</p>
      </form>
    </Modal>
  );
}
