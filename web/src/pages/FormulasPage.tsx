/**
 * A server's formulas: the config keys its rules score with (`config.skill.player_death.attacker`), each with a
 * name to search by and a category (Player, Team, Round, Boss...). A formula is a number, or an expression worked
 * out on each event in the context of the rule that reads it (#294).
 *
 * The page is a view of the configuration, so every change is an override of this server, applied at once:
 *
 * - a **pack** formula is edited (it then reads *modified*, with the pack's value under it) and reset; never
 *   deleted, its pack's rules read it, and its name and category are the pack's;
 * - a formula of this server's **own** is added, edited (value, name, category, description) and deleted, unless
 *   something still reads it — the API says what does;
 * - any of them is copied to other servers of the game.
 *
 * "Read by" is what makes the page answer "where do kill points come from": every rule, listener and formula that
 * reads the key. The editor works the value out on a sample event while it is typed, so a formula is seen working
 * before it is saved.
 */
import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { FormulaItem, FormulaListing, FormulaReader, ServerSummary } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { IconCopy, IconEdit, IconPlus, IconTrash } from "../components/icons";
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
  errorText,
  formatValue,
  useConfirm,
  useToast,
} from "../components/ui";

type Show = "" | "modified" | "own" | "unused";

const SEARCH = { q: "", category: "", show: "" };
const UNCATEGORISED = "Other";

function categoryOf(item: FormulaItem) {
  return item.category || UNCATEGORISED;
}

function readerLabel(reader: FormulaReader): string {
  if (reader.kind === "formula") return `formula ${reader.key}`;
  if (reader.kind === "listener") return `${reader.event} listeners`;
  const what = `${reader.name ?? reader.key}${reader.entity_type && reader.entity_type !== "player" ? ` (${reader.entity_type})` : ""}`;
  return reader.event ? `${what} on ${reader.event}` : what;
}

/** What was typed, as the value it is: a number, true / false, or the expression as text. */
function typedValue(raw: string): string | number | boolean {
  const text = raw.trim();
  if (text === "true" || text === "false") return text === "true";
  if (text !== "" && /^-?\d+(\.\d+)?$/.test(text)) return Number(text);
  return text;
}

function shownValue(value: unknown): string {
  return typeof value === "string" ? value : formatValue(value);
}

export default function FormulasPage() {
  const { serverRef = "" } = useParams();
  const listing = useApi<FormulaListing>(serverPath(serverRef, "/formulas"));
  const server = useApi<ServerSummary>(serverPath(serverRef));
  const [url, setUrl] = useUrlState(SEARCH);
  const show = url.show as Show;
  const [editing, setEditing] = useState<FormulaItem | "new" | null>(null);
  const [copying, setCopying] = useState<FormulaItem | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const items = listing.data?.items ?? [];
  const categories = useMemo(() => {
    const names = [...new Set(items.map(categoryOf))];
    return names.sort((a, b) => (a === UNCATEGORISED ? 1 : b === UNCATEGORISED ? -1 : a.localeCompare(b)));
  }, [items]);

  const shown = useMemo(() => {
    const needle = url.q.trim().toLowerCase();
    return items.filter(
      (item) =>
        (!needle ||
          item.display_name.toLowerCase().includes(needle) ||
          item.key.toLowerCase().includes(needle) ||
          (item.description ?? "").toLowerCase().includes(needle)) &&
        (!url.category || categoryOf(item) === url.category) &&
        (!show ||
          (show === "modified" && item.modified) ||
          (show === "own" && !item.is_pack) ||
          (show === "unused" && item.used_by.length === 0)),
    );
  }, [items, url.q, url.category, show]);

  async function reset(item: FormulaItem) {
    const ok = await confirm({
      title: `Reset ${item.display_name}?`,
      body: (
        <>
          This server goes back to its pack's value, <code className="wrap">{shownValue(item.pack)}</code>, from the
          next event on.
        </>
      ),
      confirmLabel: "Reset to the pack's value",
    });
    if (!ok) return;
    try {
      await api.post(serverPath(serverRef, `/formulas/${encodeURIComponent(item.key)}/reset`));
      toast.success(`${item.display_name} reset`, "Back to its pack's value.");
      listing.reload();
    } catch (caught) {
      toast.failure("Could not reset it", caught);
    }
  }

  async function remove(item: FormulaItem) {
    const ok = await confirm({
      title: `Delete ${item.display_name}?`,
      body: (
        <>
          <code>config.{item.key}</code> is removed from this server. Nothing reads it now; a rule that reads it later
          would fail.
        </>
      ),
      confirmLabel: "Delete the formula",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.delete(serverPath(serverRef, `/formulas/${encodeURIComponent(item.key)}`));
      toast.success(`${item.display_name} deleted`);
      listing.reload();
    } catch (caught) {
      toast.failure("Could not delete it", caught);
    }
  }

  const grouped = categories
    .map((category) => ({ category, rows: shown.filter((item) => categoryOf(item) === category) }))
    .filter((group) => group.rows.length > 0);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Formulas</h1>
          <p>
            {server.data?.name ?? serverRef} · what the rules score with, read as <code>config.*</code>: a number, or
            an expression worked out on each event
          </p>
        </div>
        <div className="row">
          <Can permission="servers.manage">
            <button type="button" className="button" onClick={() => setEditing("new")}>
              <IconPlus /> Add a formula
            </button>
          </Can>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput value={url.q} onChange={(q) => setUrl({ q })} placeholder="Search a formula, its key or what it does" />
        <AdvancedSearch activeCount={show ? 1 : 0} onClear={() => setUrl({ show: "" })}>
          <Field label="Show" hint="Modified: a pack formula this server changed. Unused: nothing reads it.">
            <select className="input" value={show} onChange={(event) => setUrl({ show: event.target.value })}>
              <option value="">Every formula</option>
              <option value="modified">Modified from the pack</option>
              <option value="own">This server's own</option>
              <option value="unused">Read by nothing</option>
            </select>
          </Field>
        </AdvancedSearch>
        <span className="spacer" />
        <span className="muted">
          {shown.length} of {items.length}
        </span>
      </div>

      {categories.length > 1 && (
        <Tabs
          asSwitch
          wrap
          label="Category"
          value={url.category}
          onChange={(category) => setUrl({ category })}
          options={[
            { value: "", label: "All", count: items.length },
            ...categories.map((category) => ({
              value: category,
              label: category,
              count: items.filter((item) => categoryOf(item) === category).length,
            })),
          ]}
        />
      )}

      {confirmDialog}

      {listing.error ? (
        <ErrorBox error={listing.error} onRetry={listing.reload} />
      ) : listing.loading && !listing.data ? (
        <Spinner />
      ) : grouped.length === 0 ? (
        <Card>
          <p className="muted">
            {items.length === 0
              ? "This server has no formulas yet: load a pack, or add one."
              : "No formula matches the search."}
          </p>
        </Card>
      ) : (
        grouped.map(({ category, rows }) => (
          <Card key={category} title={category} bodyClassName="flush">
            <Table head={["Formula", "Value", "Read by", ""]}>
              {rows.map((item) => (
                <tr key={item.key}>
                  <td className="cell-wide">
                    <strong>{item.display_name}</strong>{" "}
                    {item.modified && <Badge tone="warn">modified</Badge>}
                    {!item.is_pack && <Badge tone="info">this server's</Badge>}
                    {item.group && <Badge tone="online">group: {item.group}</Badge>}
                    <div>
                      <code className="wrap">config.{item.key}</code>
                    </div>
                    {item.description && <div className="muted wrap">{item.description}</div>}
                  </td>
                  <td className="cell-value">
                    <code className="wrap">{shownValue(item.value)}</code>
                    {item.modified && (
                      <div className="muted wrap">
                        pack: <code>{shownValue(item.pack)}</code>
                      </div>
                    )}
                    {item.group && (
                      <div className="muted wrap">
                        then back to <code>{shownValue(item.base)}</code>
                      </div>
                    )}
                  </td>
                  <td>
                    {item.used_by.length === 0 ? (
                      <span className="muted">nothing</span>
                    ) : (
                      <ul className="plain-list">
                        {item.used_by.slice(0, 3).map((reader, index) => (
                          <li key={index} className="muted wrap">
                            {readerLabel(reader)}
                          </li>
                        ))}
                        {item.used_by.length > 3 && (
                          <li className="muted" title={item.used_by.slice(3).map(readerLabel).join("\n")}>
                            and {item.used_by.length - 3} more
                          </li>
                        )}
                      </ul>
                    )}
                  </td>
                  <td>
                    <Can permission="servers.manage">
                      <div className="row nowrap end">
                        <button type="button" className="button ghost small" onClick={() => setEditing(item)}>
                          <IconEdit /> Edit
                        </button>
                        {item.modified && (
                          <button type="button" className="button ghost small" onClick={() => reset(item)}>
                            Reset
                          </button>
                        )}
                        <button
                          type="button"
                          className="button ghost small"
                          aria-label={`Copy ${item.display_name} to other servers`}
                          title="Copy to other servers"
                          onClick={() => setCopying(item)}
                        >
                          <IconCopy />
                        </button>
                        {!item.is_pack && (
                          <button
                            type="button"
                            className="button ghost small"
                            aria-label={`Delete ${item.display_name}`}
                            title={item.used_by.length ? "Something still reads it" : "Delete"}
                            disabled={item.used_by.length > 0}
                            onClick={() => remove(item)}
                          >
                            <IconTrash />
                          </button>
                        )}
                      </div>
                    </Can>
                  </td>
                </tr>
              ))}
            </Table>
          </Card>
        ))
      )}

      {editing && (
        <FormulaDialog
          serverRef={serverRef}
          item={editing === "new" ? null : editing}
          categories={listing.data?.categories ?? []}
          sample={listing.data?.sample ?? {}}
          existingKeys={new Set(items.map((item) => item.key))}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            listing.reload();
          }}
        />
      )}

      {copying && server.data && (
        <CopyFormulaDialog
          serverRef={serverRef}
          gameId={server.data.game_id}
          item={copying}
          onClose={() => setCopying(null)}
        />
      )}
    </>
  );
}

/**
 * Add a formula, or edit one. The value is worked out on the sample event as it is typed (the sample is the
 * page's, editable as JSON), so what it gives is on screen before it is saved; the API refuses an expression that
 * does not parse or that reads a name no event has.
 */
function FormulaDialog({
  serverRef,
  item,
  categories,
  sample,
  existingKeys,
  onClose,
  onSaved,
}: {
  serverRef: string;
  item: FormulaItem | null;
  categories: string[];
  sample: Record<string, unknown>;
  existingKeys: Set<string>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const adding = item === null;
  const pack = Boolean(item?.is_pack);
  const [key, setKey] = useState("");
  const [displayName, setDisplayName] = useState(item?.display_name ?? "");
  const [category, setCategory] = useState(item?.category ?? "");
  const [description, setDescription] = useState(item?.description ?? "");
  const [raw, setRaw] = useState(item ? shownValue(item.value) : "");
  const [sampleText, setSampleText] = useState(() => JSON.stringify(sample, null, 2));
  const [result, setResult] = useState<{ value?: unknown; error?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const formulaKey = adding ? key.trim() : item!.key;
  const keyError =
    adding && key && !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/.test(key.trim())
      ? "Dotted identifiers: letters, digits and underscores, separated by dots (points.boss_kill)."
      : adding && existingKeys.has(key.trim())
        ? "This server already has that key."
        : null;
  const parsedSample = useMemo(() => {
    try {
      const value = JSON.parse(sampleText);
      return value && typeof value === "object" && !Array.isArray(value) ? { value } : { error: "An object { ... }" };
    } catch (caught) {
      return { error: caught instanceof Error ? caught.message : String(caught) };
    }
  }, [sampleText]);

  const previewInput = useDebounced({ raw, sample: sampleText, key: formulaKey }, 400);
  useEffect(() => {
    if (!previewInput.raw.trim() || "error" in parsedSample) {
      setResult(null);
      return;
    }
    let cancelled = false;
    api
      .post<{ value?: unknown; error?: string }>(serverPath(serverRef, "/formulas/preview"), {
        value: typedValue(previewInput.raw),
        key: previewInput.key && !keyError ? previewInput.key : null,
        sample: parsedSample.value,
      })
      .then((answer) => !cancelled && setResult(answer))
      .catch((caught) => !cancelled && setResult({ error: errorText(caught) }));
    return () => {
      cancelled = true;
    };
    // parsedSample follows sampleText, which previewInput carries
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewInput, serverRef]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const value = typedValue(raw);
    try {
      if (adding) {
        await api.post(serverPath(serverRef, "/formulas"), {
          key: formulaKey,
          display_name: displayName.trim(),
          category: category.trim() || null,
          description: description.trim() || null,
          value,
        });
        toast.success(`${displayName.trim()} added`, `A rule reads it as config.${formulaKey}.`);
      } else {
        const body: Record<string, unknown> = {};
        if (shownValue(item!.value) !== raw) body.value = value;
        if (!pack) {
          if (displayName.trim() !== item!.display_name) body.display_name = displayName.trim();
          if (category.trim() !== item!.category) body.category = category.trim() || null;
          if (description.trim() !== (item!.description ?? "")) body.description = description.trim() || null;
        }
        if (Object.keys(body).length === 0) {
          onClose();
          return;
        }
        await api.patch(serverPath(serverRef, `/formulas/${encodeURIComponent(item!.key)}`), body);
        toast.success(`${displayName.trim() || item!.display_name} saved`, "Applied to the running server.");
      }
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={adding ? "Add a formula" : `Edit ${item!.display_name}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="submit"
            form="formula-form"
            className="button"
            disabled={busy || !raw.trim() || !displayName.trim() || Boolean(keyError) || (adding && !key.trim())}
          >
            {busy ? "Saving…" : adding ? "Add the formula" : "Save"}
          </button>
        </>
      }
    >
      <form id="formula-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {adding ? (
          <Field
            label="Key"
            htmlFor="formula-key"
            error={keyError}
            hint={<>A rule reads it as <code>config.{formulaKey || "points.boss_kill"}</code>.</>}
          >
            <input
              id="formula-key"
              className="input mono"
              required
              maxLength={128}
              placeholder="points.boss_kill"
              value={key}
              onChange={(event) => setKey(event.target.value)}
            />
          </Field>
        ) : (
          <p className="field-hint">
            <code>config.{item!.key}</code>
            {pack && " · its name, category and description come from its pack"}
          </p>
        )}
        <div className="field-row">
          <Field label="Name" htmlFor="formula-name" hint="What it is searched by.">
            <input
              id="formula-name"
              className="input"
              required
              maxLength={128}
              disabled={pack}
              placeholder="Points for a boss kill"
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </Field>
          <Field label="Category" htmlFor="formula-category" hint="Player, Team, Round, Boss... or a new one.">
            <input
              id="formula-category"
              className="input"
              maxLength={64}
              list="formula-categories"
              disabled={pack}
              value={category}
              onChange={(event) => setCategory(event.target.value)}
            />
            <datalist id="formula-categories">
              {categories.map((name) => (
                <option key={name} value={name} />
              ))}
            </datalist>
          </Field>
        </div>
        {!pack && (
          <Field label="Description" htmlFor="formula-description" hint="Optional: what it gives and when.">
            <textarea
              id="formula-description"
              className="input"
              rows={2}
              maxLength={255}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          </Field>
        )}
        {pack && item?.description && <p className="muted">{item.description}</p>}
        <Field
          label="Value"
          htmlFor="formula-value"
          hint={
            <>
              A number, true / false, or an expression: <code>2 if event.headshot else 1</code>,{" "}
              <code>min(int(victim.stats.skill / max(attacker.stats.skill, 1) * 5), config.SkillMaxChange)</code>.
              {item?.is_pack && (
                <>
                  {" "}
                  The pack's: <code className="wrap">{shownValue(item.pack)}</code>
                </>
              )}
            </>
          }
        >
          <textarea
            id="formula-value"
            className="input mono"
            rows={4}
            required
            spellCheck={false}
            value={raw}
            onChange={(event) => setRaw(event.target.value)}
          />
        </Field>
        <div className="notice" aria-live="polite">
          <strong>On the sample event:</strong>{" "}
          {result === null ? (
            <span className="muted">type a value</span>
          ) : result.error ? (
            <span className="field-error">{result.error}</span>
          ) : (
            <code>{shownValue(result.value)}</code>
          )}
        </div>
        <details>
          <summary>The sample event</summary>
          <Field
            label="Sample (JSON)"
            htmlFor="formula-sample"
            error={"error" in parsedSample ? parsedSample.error : null}
            hint="What the expression reads: the roles of the event (attacker, victim, weapon...), event, server and variables. The server's config is added to it."
          >
            <textarea
              id="formula-sample"
              className="input mono"
              rows={10}
              spellCheck={false}
              value={sampleText}
              onChange={(event) => setSampleText(event.target.value)}
            />
          </Field>
        </details>
      </form>
    </Modal>
  );
}

/** This server's value of one formula onto other servers of the same game, as their own. */
function CopyFormulaDialog({
  serverRef,
  gameId,
  item,
  onClose,
}: {
  serverRef: string;
  gameId: number;
  item: FormulaItem;
  onClose: () => void;
}) {
  const servers = useApi<{ items: ServerSummary[] }>("/api/servers");
  const [chosen, setChosen] = useState<string[]>([]);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();
  const others = (servers.data?.items ?? []).filter(
    (server) => server.game_id === gameId && server.short_name !== serverRef && String(server.id) !== serverRef,
  );

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const answer = await api.post<{ copied: string[]; kept: string[] }>(
        serverPath(serverRef, `/formulas/${encodeURIComponent(item.key)}/copy`),
        { servers: chosen, overwrite },
      );
      toast.success(
        answer.copied.length ? `Copied to ${answer.copied.join(", ")}` : "Nothing copied",
        answer.kept.length ? `Kept their own value: ${answer.kept.join(", ")}` : "Applied to the running servers.",
      );
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Copy ${item.display_name}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="formula-copy-form" className="button" disabled={busy || chosen.length === 0}>
            {busy ? "Copying…" : "Copy"}
          </button>
        </>
      }
    >
      <form id="formula-copy-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint">
          <code className="wrap">{shownValue(item.value)}</code> becomes the value of{" "}
          <code>config.{item.key}</code> on each server picked here.
        </p>
        {servers.loading && !servers.data ? (
          <Spinner />
        ) : others.length === 0 ? (
          <p className="muted">There is no other server of this game.</p>
        ) : (
          others.map((server) => (
            <SwitchRow
              key={server.id}
              label={`${server.name} (${server.short_name})`}
              checked={chosen.includes(server.short_name)}
              onChange={(on) =>
                setChosen((previous) =>
                  on ? [...previous, server.short_name] : previous.filter((name) => name !== server.short_name),
                )
              }
            />
          ))
        )}
        <SwitchRow
          label="Replace a value they set themselves"
          hint="Off, a server that already changed this formula keeps its value and is named as kept."
          checked={overwrite}
          onChange={setOverwrite}
        />
      </form>
    </Modal>
  );
}
