/**
 * A server's formulas: the values its rules score with (`config.skill.player_death.attacker`), each with a name and a
 * category (Player, Team, Round, Boss...). A formula is a number, an expression, or if / elif / else branches worked
 * out on each event in the context of the rule that reads it (#294). They are listed here only, not on the
 * Configuration page.
 *
 * The page follows the panel's mode (useUiMode):
 *
 * - **Normal**: a list of names, what each does and its value; "Change" opens a side panel with only the numbers to
 *   change (SimpleValueEditor), and a pack formula that was changed can be reset.
 * - **Advanced**: also the keys, what reads each formula, the filters, adding / deleting a formula of the server's
 *   own, copying one to other servers, and the full editor (number, if / elif / else, expression).
 *
 * Every change is an override of this server, applied at once; a pack formula is reset, never deleted.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { FormulaItem, FormulaListing, FormulaReader, ServerSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useUiMode } from "../hooks/useUiMode";
import { useUrlState } from "../hooks/useUrlState";
import FormulaValueEditor, {
  SimpleValueEditor,
  branchesJson,
  isBranches,
  simplyEditable,
  valueProblem,
  valueText,
  type FormulaValue,
} from "../components/FormulaValueEditor";
import { IconCopy, IconEdit, IconPlus, IconTrash } from "../components/icons";
import { MessageField, MessagePreview, SimpleMessageEditor } from "../components/MessageEditor";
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

/** The value for a developer: the expression, or the branches as the pack's JSON. */
function CodeValue({ value }: { value: unknown }) {
  return <pre className="formula-lines">{isBranches(value) ? branchesJson(value) : valueText(value)}</pre>;
}

type Kind = "formula" | "notification";

/** The words of one kind of page: the Formulas page, the Notifications page. */
function wordsOf(kind: Kind) {
  return kind === "notification"
    ? { base: "/notifications", noun: "notification", title: "Notifications", keyPrefix: "notify.custom.",
        keyHint: "notify.mine.welcome" }
    : { base: "/formulas", noun: "formula", title: "Formulas", keyPrefix: "custom.", keyHint: "points.boss_kill" };
}

/**
 * What a table shows of a value, instead of the value written out: the number, the message as the chat shows it,
 * "Conditions · 3 cases" for if / elif / else branches, "Expression" for a formula worked out on each event.
 */
function ValueSummary({ value, kind }: { value: unknown; kind: Kind }) {
  if (typeof value === "number" || typeof value === "boolean") return <strong className="formula-number">{valueText(value)}</strong>;
  if (isBranches(value)) {
    return (
      <Badge tone="info">
        Conditions · {value.length} {value.length === 1 ? "case" : "cases"}
      </Badge>
    );
  }
  if (kind === "notification") return <MessagePreview text={valueText(value)} compact />;
  return <Badge>Expression</Badge>;
}

export default function FormulasPage() {
  return <ConfigKeysPage kind="formula" />;
}

/** The Formulas page and the Notifications page: the same page over the two kinds of named config keys. */
export function ConfigKeysPage({ kind }: { kind: Kind }) {
  const words = wordsOf(kind);
  const { serverRef = "" } = useParams();
  const listing = useApi<FormulaListing>(serverPath(serverRef, words.base));
  const server = useApi<ServerSummary>(serverPath(serverRef));
  const [mode] = useUiMode();
  const advanced = mode === "advanced";
  const [url, setUrl] = useUrlState(SEARCH);
  const show = (advanced ? url.show : "") as Show;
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
          (advanced && item.key.toLowerCase().includes(needle)) ||
          (item.description ?? "").toLowerCase().includes(needle)) &&
        (!url.category || categoryOf(item) === url.category) &&
        (!show ||
          (show === "modified" && item.modified) ||
          (show === "own" && !item.is_pack) ||
          (show === "unused" && item.used_by.length === 0)),
    );
  }, [items, url.q, url.category, show, advanced]);

  async function reset(item: FormulaItem) {
    const ok = await confirm({
      title: `Reset ${item.display_name}?`,
      body: advanced ? (
        <>
          This server goes back to its pack's value from the next event on:
          <CodeValue value={item.pack} />
        </>
      ) : (
        "This server goes back to the value its game came with, from the next event on."
      ),
      confirmLabel: "Reset to the default",
    });
    if (!ok) return;
    try {
      await api.post(serverPath(serverRef, `${words.base}/${encodeURIComponent(item.key)}/reset`));
      toast.success(`${item.display_name} reset`, "Back to its default value.");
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
      await api.delete(serverPath(serverRef, `${words.base}/${encodeURIComponent(item.key)}`));
      toast.success(`${item.display_name} deleted`);
      listing.reload();
    } catch (caught) {
      toast.failure("Could not delete it", caught);
    }
  }

  // the category tabs slide their list in from the side of the tab that was picked: right for one further along,
  // left for one before it
  const tabAt = ["", ...categories].indexOf(url.category);
  const previousTab = useRef(tabAt);
  const direction = tabAt < previousTab.current ? "back" : "forward";
  useEffect(() => {
    previousTab.current = tabAt;
  }, [tabAt]);

  const grouped = categories
    .map((category) => ({ category, rows: shown.filter((item) => categoryOf(item) === category) }))
    .filter((group) => group.rows.length > 0);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{words.title}</h1>
          <p>
            {server.data?.name ?? serverRef} ·{" "}
            {kind === "notification" ? (
              advanced ? (
                <>
                  the messages the rules send, named by their notification (<code>{"{"}"key": "notify..."{"}"}</code>):
                  a text, or if / elif / else branches of texts
                </>
              ) : (
                "the chat messages this server sends. Change the words and colours, it applies at once."
              )
            ) : advanced ? (
              <>
                what the rules score with, read as <code>config.*</code>: a number, if / elif / else branches or an
                expression worked out on each event
              </>
            ) : (
              "the points and values this server's stats are counted with. Change a number, it applies at once."
            )}
          </p>
        </div>
        {/* in both modes: Normal adds a number with a name, Advanced writes its key and its rule too */}
        <div className="row">
          <Can permission="servers.manage">
            <button type="button" className="button" onClick={() => setEditing("new")}>
              <IconPlus /> Add a {words.noun}
            </button>
          </Can>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput
          value={url.q}
          onChange={(q) => setUrl({ q })}
          placeholder={advanced ? `Search a ${words.noun}, its key or what it does` : "Search: kill, bomb, round..."}
        />
        {advanced && (
          <AdvancedSearch activeCount={show ? 1 : 0} onClear={() => setUrl({ show: "" })}>
            <Field label="Show" hint="Modified: a pack formula this server changed. Unused: nothing reads it.">
              <select className="input" value={show} onChange={(event) => setUrl({ show: event.target.value })}>
                <option value="">Every {words.noun}</option>
                <option value="modified">Modified from the pack</option>
                <option value="own">This server's own</option>
                <option value="unused">Read by nothing</option>
              </select>
            </Field>
          </AdvancedSearch>
        )}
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

      <div key={url.category} className="tab-panel-in" data-direction={direction}>
      {listing.error ? (
        <ErrorBox error={listing.error} onRetry={listing.reload} />
      ) : listing.loading && !listing.data ? (
        <Spinner />
      ) : grouped.length === 0 ? (
        <Card>
          <p className="muted">
            {items.length === 0
              ? `This server has no ${words.noun}s yet: load a game pack, or add one.`
              : `No ${words.noun} matches the search.`}
          </p>
        </Card>
      ) : (
        grouped.map(({ category, rows }) => (
          <Card key={category} title={category} bodyClassName="flush">
            <Table head={advanced ? [kind === "notification" ? "Notification" : "Formula", kind === "notification" ? "Message" : "Value", "Read by", ""]
              : [kind === "notification" ? "Notification" : "Formula", kind === "notification" ? "Message" : "Value", ""]}>
              {rows.map((item) => (
                <tr key={item.key}>
                  <td className="cell-wide">
                    <strong>{item.display_name}</strong>{" "}
                    {item.modified && <Badge tone="warn">{advanced ? "modified" : "changed"}</Badge>}
                    {advanced && !item.is_pack && <Badge tone="info">this server's</Badge>}
                    {item.group && <Badge tone="online">{advanced ? `group: ${item.group}` : item.group}</Badge>}
                    {advanced && (
                      <div>
                        <code className="wrap">config.{item.key}</code>
                      </div>
                    )}
                    {item.description && <div className="muted wrap">{item.description}</div>}
                  </td>
                  <td className="cell-value">
                    <ValueSummary value={item.value} kind={kind} />
                    {advanced && item.modified && (
                      <div className="muted wrap">
                        pack: <ValueSummary value={item.pack} kind={kind} />
                      </div>
                    )}
                    {item.group && (
                      <div className="muted wrap">
                        then back to <ValueSummary value={item.base} kind={kind} />
                      </div>
                    )}
                  </td>
                  {advanced && (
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
                  )}
                  <td>
                    <Can permission="servers.manage">
                      <div className="row nowrap end">
                        {(advanced || kind === "notification" || simplyEditable(item.value)) && (
                          <button type="button" className="button ghost small" onClick={() => setEditing(item)}>
                            <IconEdit /> {advanced ? "Edit" : "Change"}
                          </button>
                        )}
                        {item.modified && (
                          <button type="button" className="button ghost small" onClick={() => reset(item)}>
                            Reset
                          </button>
                        )}
                        {advanced && (
                          <button
                            type="button"
                            className="button ghost small"
                            aria-label={`Copy ${item.display_name} to other servers`}
                            title="Copy to other servers"
                            onClick={() => setCopying(item)}
                          >
                            <IconCopy />
                          </button>
                        )}
                        {advanced && !item.is_pack && (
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
      </div>

      {!advanced && kind === "formula" && items.some((item) => !simplyEditable(item.value)) && (
        <p className="muted">
          A value "worked out" is calculated on each event from the players and the game. To change how, switch to
          Advanced mode (at the bottom of the menu).
        </p>
      )}

      {editing && (
        <FormulaDialog
          kind={kind}
          serverRef={serverRef}
          item={editing === "new" ? null : editing}
          simple={!advanced}
          categories={listing.data?.categories ?? []}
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
          kind={kind}
          serverRef={serverRef}
          gameId={server.data.game_id}
          item={copying}
          onClose={() => setCopying(null)}
        />
      )}
    </>
  );
}

const NEW_CATEGORY = "__new";

/**
 * A formula's category: one of the server's, none, or a new one named right here ("+ New category…"). A new
 * category is simply the name the formula is saved with - the next formula lists it with the others.
 */
function CategoryPicker({
  id,
  value,
  categories,
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  categories: string[];
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const known = categories.includes(value) || value === "";
  const [creating, setCreating] = useState(!known);
  return (
    <>
      <Field label="Category" htmlFor={id} hint="Where it is listed: Player, Team, Round, Boss...">
        <select
          id={id}
          className="input"
          disabled={disabled}
          value={creating ? NEW_CATEGORY : value}
          onChange={(event) => {
            if (event.target.value === NEW_CATEGORY) {
              setCreating(true);
              onChange("");
            } else {
              setCreating(false);
              onChange(event.target.value);
            }
          }}
        >
          <option value="">No category (Other)</option>
          {categories.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
          <option value={NEW_CATEGORY}>+ New category…</option>
        </select>
      </Field>
      {creating && !disabled && (
        <Field label="New category" htmlFor={`${id}-new`} hint="Its name: the formulas page lists it with the others.">
          <input
            id={`${id}-new`}
            className="input"
            required
            maxLength={64}
            autoFocus
            placeholder="Bosses"
            value={value}
            onChange={(event) => onChange(event.target.value)}
          />
        </Field>
      )}
    </>
  );
}

/**
 * Add a formula, or change one, in a panel along the right edge. In Normal mode (`simple`) only its numbers; in
 * Advanced mode its value as a number, branches or an expression, and the name, category and description of a
 * formula of the server's own. The API refuses a value that does not parse or reads a name no event has, and says why.
 */
function FormulaDialog({
  kind,
  serverRef,
  item,
  simple,
  categories,
  existingKeys,
  onClose,
  onSaved,
}: {
  kind: Kind;
  serverRef: string;
  item: FormulaItem | null;
  simple: boolean;
  categories: string[];
  existingKeys: Set<string>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const adding = item === null;
  const words = wordsOf(kind);
  const message = kind === "notification";
  const pack = Boolean(item?.is_pack);
  const [key, setKey] = useState("");
  const [displayName, setDisplayName] = useState(item?.display_name ?? "");
  const [category, setCategory] = useState(item?.category ?? "");
  const [description, setDescription] = useState(item?.description ?? "");
  const [value, setValue] = useState<FormulaValue | "">(item ? (item.value as FormulaValue) : "");
  const [problem, setProblem] = useState<string | null>(() =>
    item ? (message ? null : valueProblem(item.value)) : message ? null : "Write a value.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  // Normal mode names no key: it is made from the name (custom.boss_kill_points), the first one not taken
  const autoKey = (() => {
    const slug = displayName.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60);
    const base = `${words.keyPrefix}${/^[a-z_]/.test(slug) ? slug : `f_${slug}`}`;
    if (!slug) return "";
    let candidate = base;
    for (let index = 2; existingKeys.has(candidate); index++) candidate = `${base}_${index}`;
    return candidate;
  })();
  const formulaKey = adding ? (simple ? autoKey : key.trim()) : item!.key;
  const keyError =
    adding && key && !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/.test(key.trim())
      ? "Dotted identifiers: letters, digits and underscores, separated by dots (points.boss_kill)."
      : adding && existingKeys.has(key.trim())
        ? "This server already has that key."
        : null;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (adding) {
        await api.post(serverPath(serverRef, words.base), {
          key: formulaKey,
          display_name: displayName.trim(),
          category: category.trim() || null,
          description: description.trim() || null,
          value,
        });
        toast.success(`${displayName.trim()} added`, `A rule reads it as config.${formulaKey}.`);
      } else {
        const body: Record<string, unknown> = {};
        if (JSON.stringify(item!.value) !== JSON.stringify(value)) body.value = value;
        if (!pack && !simple) {
          if (displayName.trim() !== item!.display_name) body.display_name = displayName.trim();
          if (category.trim() !== item!.category) body.category = category.trim() || null;
          if (description.trim() !== (item!.description ?? "")) body.description = description.trim() || null;
        }
        if (Object.keys(body).length === 0) {
          onClose();
          return;
        }
        await api.patch(serverPath(serverRef, `${words.base}/${encodeURIComponent(item!.key)}`), body);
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
      side
      onClose={onClose}
      title={adding ? `Add a ${words.noun}` : simple ? item!.display_name : `Edit ${item!.display_name}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="submit"
            form="formula-form"
            className="button"
            disabled={busy || Boolean(problem) || !displayName.trim() || Boolean(keyError) || (adding && !formulaKey)}
          >
            {busy ? "Saving…" : adding ? `Add the ${words.noun}` : "Save"}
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
        {simple && adding ? (
          <>
            <Field label="Name" htmlFor="formula-simple-name" hint="What it is called on this page: Points for a boss kill.">
              <input
                id="formula-simple-name"
                className="input"
                required
                maxLength={128}
                placeholder="Points for a boss kill"
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
              />
            </Field>
            <CategoryPicker id="formula-simple-category" value={category} categories={categories} onChange={setCategory} />
            <Field label="Description" htmlFor="formula-simple-description" hint="Optional: what it gives and when.">
              <input
                id="formula-simple-description"
                className="input"
                maxLength={255}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            </Field>
            {message ? (
              <MessageField
                id="formula-simple-message"
                label="Message"
                value={typeof value === "string" ? value : ""}
                source=""
                onChange={(text) => {
                  setValue(text);
                  setProblem(null);
                }}
              />
            ) : (
            <Field label="Value" htmlFor="formula-simple-value" hint="A number. Negative takes points away.">
              <input
                id="formula-simple-value"
                className="input"
                inputMode="decimal"
                required
                value={typeof value === "number" ? String(value) : (value as string)}
                onChange={(event) => {
                  const text = event.target.value;
                  const ok = /^-?\d+(\.\d+)?$/.test(text.trim());
                  setValue(ok ? Number(text.trim()) : text);
                  setProblem(ok ? null : "A number, such as 10 or -2.5.");
                }}
              />
            </Field>
            )}
            {formulaKey && (
              <p className="field-hint">
                A developer reads it in a rule as <code>config.{formulaKey}</code> (Advanced mode shows it).
              </p>
            )}
          </>
        ) : simple ? (
          <>
            {item?.description && <p className="muted">{item.description}</p>}
            {message ? (
              <SimpleMessageEditor
                value={item!.value as FormulaValue}
                packValue={item!.is_pack ? item!.pack : item!.value}
                onChange={(next, missing) => {
                  setValue(next);
                  setProblem(missing);
                }}
              />
            ) : (
              <SimpleValueEditor
                value={item!.value as FormulaValue}
                onChange={(next, missing) => {
                  setValue(next);
                  setProblem(missing);
                }}
              />
            )}
          </>
        ) : (
          <>
            {adding ? (
              <Field
                label="Key"
                htmlFor="formula-key"
                error={keyError}
                hint={
                  message ? (
                    <>A rule's notification names it: <code>{"{"}"key": "{formulaKey || words.keyHint}"{"}"}</code>.</>
                  ) : (
                    <>A rule reads it as <code>config.{formulaKey || words.keyHint}</code>.</>
                  )
                }
              >
                <input
                  id="formula-key"
                  className="input mono"
                  required
                  maxLength={128}
                  placeholder={words.keyHint}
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
              <CategoryPicker
                id="formula-category"
                value={category}
                categories={categories}
                disabled={pack}
                onChange={setCategory}
              />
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
            <FormulaValueEditor
              value={value}
              text={message}
              packValue={item?.is_pack ? item.pack : undefined}
              onChange={(next, missing) => {
                setValue(next);
                setProblem(missing);
              }}
            />
          </>
        )}
        {problem && value !== "" && <p className="field-error">{problem}</p>}
      </form>
    </Modal>
  );
}

/** This server's value of one formula onto other servers of the same game, as their own. */
function CopyFormulaDialog({
  kind,
  serverRef,
  gameId,
  item,
  onClose,
}: {
  kind: Kind;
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
        serverPath(serverRef, `${wordsOf(kind).base}/${encodeURIComponent(item.key)}/copy`),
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
        <div className="field-hint">
          <CodeValue value={item.value} />
          becomes the value of <code>config.{item.key}</code> on each server picked here.
        </div>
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
