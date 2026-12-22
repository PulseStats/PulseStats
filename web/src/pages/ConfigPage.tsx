/**
 * A server's configuration (`pulsestats_servers_config`): the values rules read as `config.*` plus the daemon's
 * own per-server switches (MinPlayers, bot handling).
 *
 * Each row says where its value comes from — an override, the `ServerConfig_Default.*` settings, or a default a
 * plugin registered — because "why is this 2?" is the whole point of the page. Saving applies to the running
 * server immediately, since rules read `config.*` on every event.
 *
 * A value keeps the type it has (a number stays a number, `true` a boolean; text for a string key needs no
 * quotes) and what does not parse is flagged here instead of being sent as a string. A formula (#294) and the
 * number or boolean it works out to may replace each other, in a key rules read. Clearing a field is "no
 * change"; "Remove override" is the explicit action that sends `null`, which the API reads as "delete the
 * override row, back to the default".
 *
 * A key that no plugin registered can be added too: that is how a rule gets a knob of its own
 * (`config.css_zescape.boss_points`) before any plugin knows about it. Its default for *every* server is a
 * `ServerConfig_Default.*` setting, which the settings page can now add.
 *
 * The table is four columns: the effective value and the default are two readings of one thing and sat in two
 * `white-space: nowrap` columns next to a text field and a button, which pushed the table far wider than the
 * page. The default now sits under the value, and only when it differs from it.
 */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { ConfigRow, ServerSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import ConfigGroups from "../components/ConfigGroups";
import { IconCopy, IconPlus } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  ErrorBox,
  Field,
  Modal,
  SearchInput,
  Spinner,
  SwitchRow,
  Table,
  Tabs,
  formatValue,
  jsonKind,
  parseTyped,
  useConfirm,
  useToast,
} from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";

function expectedKind(row: ConfigRow) {
  // a formula is a string, but 5 typed over it is the number: "unknown" takes the type of what is typed
  if (row.is_formula) return "unknown";
  const kind = jsonKind(row.value);
  return kind === "unknown" ? jsonKind(row.default) : kind;
}

/** Whether this server has a value of its own, in force now or waiting for a config group to go off. */
function hasOverride(row: ConfigRow) {
  return row.override !== null && row.override !== undefined;
}

type Source = "" | "group" | "override" | "default" | "game" | "plugin";

const CONFIG_SEARCH = { q: "", source: "", tab: "values" };

export default function ConfigPage() {
  const { serverRef = "" } = useParams();
  const config = useApi<{ items: ConfigRow[] }>(serverPath(serverRef, "/config"));
  const server = useApi<ServerSummary>(serverPath(serverRef));
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [removals, setRemovals] = useState<string[]>([]);
  const [token, setToken] = useState<string | null>(null);
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(CONFIG_SEARCH);
  const filter = url.q;
  const setFilter = (value: string) => setUrl({ q: value });
  const source = url.source as Source;
  const setSource = (value: Source) => setUrl({ source: value });
  const tab = url.tab === "groups" ? "groups" : "values";
  const [adding, setAdding] = useState(false);
  const [describing, setDescribing] = useState<ConfigRow | null>(null);
  const [copying, setCopying] = useState(false);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const byKey = new Map((config.data?.items ?? []).map((row) => [row.key, row]));
  const parsed = Object.fromEntries(
    Object.entries(edits).map(([key, raw]) => {
      const row = byKey.get(key);
      return [key, parseTyped(raw, row ? expectedKind(row) : "unknown", { scalarOnly: true, formulas: row?.takes_formula })];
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
    const values: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsed)) {
      if ("value" in result) values[key] = result.value;
    }
    for (const key of removals) values[key] = null;          // null deletes the override row
    try {
      await api.put(serverPath(serverRef, "/config"), { values });
      setEdits({});
      setRemovals([]);
      toast.success("Saved", "Applied to the running server: rules read it from the next event on.");
      config.reload();
    } catch (caught) {
      toast.failure("Could not save the configuration", caught);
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
      toast.failure("Could not rotate the token", caught);
    }
  }

  // a formula is listed and edited on the Formulas page, under its name: listing it here too, under its key, made
  // two pages with the same values
  const values = useMemo(() => (config.data?.items ?? []).filter((row) => !row.formula_name), [config.data]);
  const formulaCount = (config.data?.items.length ?? 0) - values.length;

  const rows = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return values.filter(
      (row) =>
        (!needle ||
          row.key.toLowerCase().includes(needle) ||
          (row.description ?? "").toLowerCase().includes(needle)) &&
        (!source || (source === "override" ? hasOverride(row) : row.source === source)),
    );
  }, [values, filter, source]);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Configuration</h1>
          <p>
            {server.data?.name ?? serverRef} · values rules read as <code>config.*</code>, plus the daemon's own
            per-server switches
          </p>
        </div>
        <div className="row">
          <Can permission="servers.manage">
            {tab === "values" && (
              <>
                <button type="button" className="button ghost" onClick={() => setCopying(true)}>
                  <IconCopy /> Copy from a server
                </button>
                <button type="button" className="button ghost" onClick={() => setAdding(true)}>
                  <IconPlus /> Add a key
                </button>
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
                  Save{count ? ` ${count} change(s)` : ""}
                </button>
              </>
            )}
          </Can>
        </div>
      </header>

      <Tabs
        label="Values or config groups"
        idPrefix="config"
        value={tab}
        onChange={(next) => setUrl({ tab: next })}
        options={[
          { value: "values", label: "Values", count: values.length },
          { value: "groups", label: "Groups (seasonal values)" },
        ]}
      />

      {tab === "groups" && (
        <ConfigGroups serverRef={serverRef} configRows={config.data?.items ?? []} onChanged={config.reload} />
      )}

      {tab === "values" && (
        <>
          <div className="toolbar">
            <SearchInput value={filter} onChange={setFilter} placeholder="Search a key or what it does" />
            <AdvancedSearch activeCount={source ? 1 : 0} onClear={() => setSource("")}>
              <Field
                label="Where the value comes from"
                hint="An override is a row of this server's own; a default comes from the settings, the game's pack or a plugin."
              >
                <select className="input" value={source} onChange={(event) => setSource(event.target.value as Source)}>
                  <option value="">Anywhere</option>
                  <option value="group">A config group that is on now</option>
                  <option value="override">This server's override</option>
                  <option value="default">The ServerConfig_Default settings</option>
                  <option value="game">The game's defaults (its pack)</option>
                  <option value="plugin">A default a plugin registered</option>
                </select>
              </Field>
            </AdvancedSearch>
            <span className="spacer" />
            <span className="muted">
              {rows.length} of {values.length}
            </span>
            <Can permission="servers.manage">
              <button type="button" className="button ghost small" onClick={rotateToken}>
                New token
              </button>
            </Can>
          </div>

          {formulaCount > 0 && (
            <div className="notice">
              {formulaCount} scoring value{formulaCount === 1 ? " is" : "s are"} not listed here: they are on the{" "}
              <Link to={`/servers/${serverRef}/formulas`}>Formulas page →</Link>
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

          <Card bodyClassName="flush">
            {config.error ? (
              <ErrorBox error={config.error} onRetry={config.reload} />
            ) : config.loading && !config.data ? (
              <Spinner />
            ) : (
              <Table
                head={["Key", "Value", "Source", "Override with"]}
                empty={rows.length === 0}
              >
                {rows.map((row) => {
                  const result = parsed[row.key];
                  const error = result && "error" in result ? result.error : null;
                  const errorId = `config-error-${row.key}`;
                  const removing = removals.includes(row.key);
                  return (
                    <tr key={row.key}>
                      <td className="cell-wide">
                        <code className="wrap">{row.key}</code>
                        {row.description && <div className="muted wrap">{row.description}</div>}
                      </td>
                      <td className="cell-value">
                        <code className="wrap">{formatValue(row.value)}</code>
                        {formatValue(row.default) !== formatValue(row.value) && (
                          <div className="muted wrap">
                            default: <code>{formatValue(row.default)}</code>
                          </div>
                        )}
                      </td>
                      <td>
                        <Badge tone={row.source === "override" ? "info" : row.source === "group" ? "online" : "neutral"}>
                          {row.source === "group" ? `group: ${row.group}` : row.source}
                        </Badge>
                        {row.source === "group" && (
                          <div className="muted wrap">
                            then back to <code>{formatValue(row.base)}</code>
                          </div>
                        )}
                      </td>
                      <td>
                        <Can permission="servers.manage" fallback={<span className="muted">—</span>}>
                          <div className="row nowrap">
                            <input
                              className="input input-value"
                              aria-label={`Override for ${row.key} (${row.is_formula ? "formula" : expectedKind(row)})`}
                              aria-invalid={Boolean(error)}
                              aria-describedby={error ? errorId : undefined}
                              disabled={removing}
                              placeholder={removing ? "override removed on save" : "set an override"}
                              value={edits[row.key] ?? ""}
                              onChange={(event) => edit(row.key, event.target.value)}
                            />
                            {hasOverride(row) && (
                              <>
                                <button
                                  type="button"
                                  className="button ghost small"
                                  disabled={removing}
                                  onClick={() => setDescribing(row)}
                                >
                                  Describe
                                </button>
                                <button
                                  type="button"
                                  className="button ghost small"
                                  aria-pressed={removing}
                                  onClick={() => toggleRemoval(row.key)}
                                >
                                  {removing ? "Keep override" : "Remove override"}
                                </button>
                              </>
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
      )}

      {copying && (
        <CopyConfigDialog
          serverRef={serverRef}
          onClose={() => setCopying(false)}
          onCopied={() => {
            setCopying(false);
            config.reload();
          }}
        />
      )}

      {describing && (
        <DescribeConfigKeyDialog
          serverRef={serverRef}
          row={describing}
          onClose={() => setDescribing(null)}
          onSaved={() => {
            setDescribing(null);
            config.reload();
          }}
        />
      )}

      {adding && (
        <AddConfigKeyDialog
          serverRef={serverRef}
          existingKeys={new Set((config.data?.items ?? []).map((row) => row.key))}
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            config.reload();
          }}
        />
      )}
    </>
  );
}

/**
 * Add a configuration key this server did not have.
 *
 * The daemon accepts any dotted key of identifiers: a rule reads `config.<section>.<key>`, and the section is
 * free (`css_zescape.boss_points`). It becomes an override row, so it applies to the running server at once and
 * only to this server.
 */
function AddConfigKeyDialog({
  serverRef,
  existingKeys,
  onClose,
  onSaved,
}: {
  serverRef: string;
  existingKeys: Set<string>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [key, setKey] = useState("");
  const [raw, setRaw] = useState("");
  const [kind, setKind] = useState<"number" | "string" | "boolean">("number");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const keyError =
    key && !/^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$/.test(key)
      ? "Dotted identifiers only: letters, digits and underscores, separated by dots."
      : existingKeys.has(key)
        ? "This server already has that key — edit it in the table instead."
        : null;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const parsed = parseTyped(raw, kind, { scalarOnly: true });
    if ("error" in parsed) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const text = description.trim();
      await api.put(serverPath(serverRef, "/config"), {
        values: { [key]: parsed.value },
        ...(text ? { descriptions: { [key]: text } } : {}),
      });
      toast.success(`${key} added`, "It is an override of this server, applied immediately.");
      onSaved();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      toast.failure("Could not add the key", caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Add a configuration key"
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="config-form" className="button" disabled={busy || Boolean(keyError) || !key}>
            {busy ? "Saving…" : "Add the key"}
          </button>
        </>
      }
    >
      <form id="config-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint">
          It becomes an override of this server, so it applies at once and only here. A rule then reads it as{" "}
          <code>config.{key || "section.key"}</code>.
        </p>
        <Field
          label="Key"
          htmlFor="config-key"
          error={keyError}
          hint="Dotted: a section and a name, like css_zescape.boss_points."
        >
          <input
            id="config-key"
            className="input mono"
            required
            maxLength={128}
            placeholder="css_zescape.boss_points"
            value={key}
            onChange={(event) => setKey(event.target.value)}
          />
        </Field>
        <div className="field-row">
          <Field label="Type" htmlFor="config-kind" hint="A value keeps its type: 0 and &quot;0&quot; are different things.">
            <select
              id="config-kind"
              className="input"
              value={kind}
              onChange={(event) => setKind(event.target.value as typeof kind)}
            >
              <option value="number">Number</option>
              <option value="string">Text</option>
              <option value="boolean">true / false</option>
            </select>
          </Field>
          <Field label="Value" htmlFor="config-value">
            {kind === "boolean" ? (
              <select id="config-value" className="input" value={raw} onChange={(event) => setRaw(event.target.value)}>
                <option value="">—</option>
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            ) : (
              <input
                id="config-value"
                className="input"
                required
                inputMode={kind === "number" ? "decimal" : "text"}
                value={raw}
                onChange={(event) => setRaw(event.target.value)}
              />
            )}
          </Field>
        </div>
        <Field
          label="Description"
          htmlFor="config-description"
          hint="Optional: what the key is for and what its values mean, shown under it in the table."
        >
          <textarea
            id="config-description"
            className="input"
            rows={2}
            maxLength={255}
            placeholder="Points a human gets for killing the boss: 0 turns it off."
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
      </form>
    </Modal>
  );
}

/**
 * Say what one of this server's own keys is for (or change / clear it). The description is stored with the
 * override, so only an override row has the button; it shows under the key and wins over the game's or a plugin's.
 */
function DescribeConfigKeyDialog({
  serverRef,
  row,
  onClose,
  onSaved,
}: {
  serverRef: string;
  row: ConfigRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [description, setDescription] = useState(row.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.put(serverPath(serverRef, "/config"), { descriptions: { [row.key]: description.trim() || null } });
      toast.success(description.trim() ? `${row.key} described` : `${row.key}'s description cleared`);
      onSaved();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Describe ${row.key}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="config-describe-form" className="button" disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <form id="config-describe-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <Field
          label="Description"
          htmlFor="config-describe"
          hint="What the key is for and what its values mean. Empty: back to the game's or a plugin's, if any."
        >
          <textarea
            id="config-describe"
            className="input"
            rows={3}
            maxLength={255}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
      </form>
    </Modal>
  );
}


/**
 * Copy another server's configuration onto this one (#170).
 *
 * Setting up the second server of a game meant reading one Config page and retyping it into the other, which
 * is where a typo in a point value comes from. Only the **overrides** travel — the rows somebody set on the
 * source — because the defaults are already shared: copying the merged values would turn every inherited
 * default into an override here and freeze it against later changes. The API does that part; this says so.
 *
 * By default a key this server has already set is kept, so the copy fills in what is missing rather than
 * undoing a deliberate local choice. The answer names what it copied and what it left, and the page reloads
 * onto the result rather than claiming success in the abstract.
 */
function CopyConfigDialog({
  serverRef,
  onClose,
  onCopied,
}: {
  serverRef: string;
  onClose: () => void;
  onCopied: () => void;
}) {
  const servers = useApi<{ items: ServerSummary[] }>("/api/servers");
  const [source, setSource] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const others = (servers.data?.items ?? []).filter((server) => server.short_name !== serverRef);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<{ source: string; copied: Record<string, unknown>; skipped: string[] }>(
        serverPath(serverRef, "/config/copy"),
        { source, overwrite },
      );
      const copied = Object.keys(result.copied).length;
      toast.success(
        copied ? `${copied} value(s) copied from ${result.source}` : `Nothing to copy from ${result.source}`,
        result.skipped.length
          ? `${result.skipped.length} key(s) this server had already set were kept: ${result.skipped.join(", ")}`
          : "Applied to the running server: rules read them from the next event on.",
      );
      onCopied();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Copy a configuration"
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="config-copy-form" className="button" disabled={busy || !source}>
            {busy ? "Copying…" : "Copy the values"}
          </button>
        </>
      }
    >
      <form id="config-copy-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint">
          Only the other server&rsquo;s own overrides are copied — not the values it inherits from the settings or
          from a plugin, which this server already shares. They apply to the running server at once.
        </p>
        <Field
          label="Copy from"
          htmlFor="config-copy-source"
          hint={others.length === 0 ? "There is no other server to copy from." : undefined}
        >
          <select
            id="config-copy-source"
            className="input"
            required
            value={source}
            onChange={(event) => setSource(event.target.value)}
          >
            <option value="">Pick a server…</option>
            {others.map((server) => (
              <option key={server.id} value={server.short_name}>
                {server.name} ({server.short_name})
              </option>
            ))}
          </select>
        </Field>
        <SwitchRow
          label="Replace what this server has already set"
          hint="Off, a key with an override here keeps it and is reported as kept. On, the source's value wins."
          checked={overwrite}
          onChange={setOverwrite}
        />
      </form>
    </Modal>
  );
}
