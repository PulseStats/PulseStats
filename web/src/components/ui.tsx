/**
 * The small pieces every page is built from: permission-aware rendering, loading/error/empty states, tables,
 * pagination, badges and value formatting.
 *
 * `<Can permission="...">` is the rule for anything that writes: the API checks the permission anyway, so hiding
 * a button is only about not offering what would be refused.
 */
import {
  Component,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

import { SignInButton } from "../auth/SignIn";

import { ApiError } from "../api/client";
import type { ListedStat, TrendMeta } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import {
  IconAlert,
  IconCheck,
  IconChevronDown,
  IconClose,
  IconInfo,
  IconConnect,
  IconCopy,
  IconFilter,
  IconSearch,
} from "./icons";

export function Can({
  permission,
  anyOf,
  children,
  fallback = null,
}: {
  permission?: string;
  anyOf?: string[];
  children: ReactNode;
  fallback?: ReactNode;
}) {
  const { can, canAny } = useAuth();
  const allowed = permission ? can(permission) : anyOf ? canAny(...anyOf) : true;
  return <>{allowed ? children : fallback}</>;
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="state" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: ApiError | Error | string; onRetry?: () => void }) {
  const message = typeof error === "string" ? error : error.message;
  const status = error instanceof ApiError ? error.status : undefined;
  if (status === 401) {
    // "Try again" cannot help an anonymous visitor: offer the sign-in, over this very page
    return (
      <div className="state" role="alert">
        <strong>Sign in required</strong>
        <span>{message}</span>
        <SignInButton />
      </div>
    );
  }
  return (
    <div className="state error" role="alert">
      <strong>{status === 403 ? "Not allowed" : status === 404 ? "Not found" : "Something went wrong"}</strong>
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="button small" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

/**
 * The editable name of an entry in an object (a role, a payload field, a rule variable). The name is also the
 * entry's React key, so renaming on every keystroke remounted the row and dropped the focus after one letter:
 * the draft is local and the rename happens on blur or Enter. An empty name or one already in `taken` is
 * refused (renaming onto an existing key silently merged the two entries) and the field goes back to `value`.
 */
export function KeyInput({
  value,
  taken,
  onRename,
  label,
  maxWidth = "12rem",
}: {
  value: string;
  taken: string[];
  onRename: (next: string) => void;
  label: string;
  maxWidth?: string;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const trimmed = draft.trim();
  const clash = trimmed !== value && taken.includes(trimmed);

  function commit() {
    if (!trimmed || trimmed === value || taken.includes(trimmed)) {
      setDraft(value);
      return;
    }
    onRename(trimmed);
  }

  return (
    <input
      className="input mono"
      style={{ maxWidth }}
      aria-label={label}
      aria-invalid={clash || undefined}
      title={clash ? `"${trimmed}" is already used` : undefined}
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();          // not a form submit: Enter only confirms the name
          commit();
        }
      }}
    />
  );
}

/** `role1`, `role2`...: the first name with this prefix that is free (a count reused a name after a delete). */
export function freeKey(prefix: string, taken: string[]): string {
  let index = 1;
  while (taken.includes(`${prefix}${index}`)) index += 1;
  return `${prefix}${index}`;
}

/**
 * A render error in one page shows a message instead of unmounting the whole panel (and every unsaved edit with
 * it). Layout keys it by the path, so moving to another page starts clean.
 */
export class PageErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="state error" role="alert">
          <strong>This page hit an error</strong>
          <span>{this.state.error.message}</span>
          <button type="button" className="button small" onClick={() => this.setState({ error: null })}>
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export function Empty({ children = "Nothing here yet." }: { children?: ReactNode }) {
  return <div className="state muted">{children}</div>;
}

export function Card({
  title,
  action,
  children,
  className = "",
  bodyClassName = "",
}: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  /** `"flush"` for a card whose body is only a table: the table and the pager draw their own padding. */
  bodyClassName?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <header className="card-head">
          <h2>{title}</h2>
          {action}
        </header>
      )}
      <div className={`card-body ${bodyClassName}`}>{children}</div>
    </section>
  );
}

/**
 * A card whose body is behind its title: the detail a first-time visitor does not need, one click away instead of
 * one more wall of numbers. The title stays a heading (the button is inside it, the accordion pattern), the
 * `summary` line says what is inside while it is closed, and the `action` only shows once it is open.
 *
 * Whether it is open is remembered per `id` in this browser: somebody who always wants the numbers opens them
 * once. Without a stored choice it starts as `defaultOpen` says.
 */
export function Disclosure({
  id,
  title,
  summary,
  action,
  defaultOpen = false,
  className = "",
  bodyClassName = "",
  children,
}: {
  id: string;
  title: ReactNode;
  summary?: ReactNode;
  action?: ReactNode;
  defaultOpen?: boolean;
  className?: string;
  bodyClassName?: string;
  children: ReactNode;
}) {
  const key = `pulsestats.open.${id}`;
  const bodyId = useId();
  const [open, setOpen] = useState(() => {
    try {
      const stored = localStorage.getItem(key);
      return stored === null ? defaultOpen : stored === "1";
    } catch {
      return defaultOpen;
    }
  });
  const toggle = () => {
    const next = !open;
    setOpen(next);
    try {
      localStorage.setItem(key, next ? "1" : "0");
    } catch {
      /* not remembered, nothing worse */
    }
  };
  return (
    <section className={`card disclosure${open ? " open" : ""} ${className}`}>
      <header className="card-head">
        <h2>
          <button type="button" className="disclosure-toggle" aria-expanded={open} aria-controls={bodyId} onClick={toggle}>
            <IconChevronDown className="disclosure-caret" />
            <span className="disclosure-title">
              <span>{title}</span>
              {summary && <span className="disclosure-summary muted">{summary}</span>}
            </span>
          </button>
        </h2>
        {open && action}
      </header>
      {open && (
        <div id={bodyId} className={`card-body ${bodyClassName}`}>
          {children}
        </div>
      )}
    </section>
  );
}

/**
 * A card that is a link to somewhere: an entity type, a game, a server. The whole tile is the hit area, which is
 * what a grid of them should be — not a title that happens to be a link.
 */
export function Tile({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`tile ${className}`}>{children}</div>;
}

/**
 * One headline number. `trend` puts the direction it has been moving next to the label, and `spark` the shape
 * of it under the value — a tile is the right form for a single current value, and the sparkline is the only
 * chart that belongs inside one.
 */
export function Stat({
  label,
  value,
  hint,
  trend,
  trendDays,
  trendBasis,
  spark,
  icon,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  trend?: number | null;
  trendDays?: number | null;
  trendBasis?: TrendMeta["basis"];
  spark?: ReactNode;
  /** what the number counts, as an icon in a tinted square beside it (the Pulse theme draws them) */
  icon?: ReactNode;
}) {
  return (
    <div className={icon ? "stat has-icon" : "stat"}>
      <span className="stat-label">
        {icon && <span className="stat-icon">{icon}</span>}
        {label}
        <Trend value={trend} days={trendDays} basis={trendBasis} />
      </span>
      <span className="stat-value">{value}</span>
      {spark}
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

/**
 * Whether an entity type belongs in a menu of collections to browse — the sidebar, the type listing, the
 * overview grid. Two types do not, for different reasons.
 *
 * **`server` never does, for anybody.** It holds exactly one entity: the server whose page the reader is
 * already on. A tile in a menu promises a collection and delivers a single row, and an entry called "Servers"
 * sitting under "Entity types" inside one server reads as a list of servers, which it is not. Its stats are on
 * the server's own overview, which is where they belong and where a schema editor finds the link to define
 * them. So this is not permission-dependent: there is no role for which that menu entry is useful.
 *
 * **`player` does not either, unless you edit the schema.** Players have a page of their own with the ranking,
 * the trends and the profiles; a second door labelled "Players" leading to a bare entity table only makes the
 * menu ambiguous. Somebody editing the schema still needs it, because that is where a player's stats and rules
 * are defined.
 *
 * Both flags come from the API (`is_player`, `is_server`) rather than from a code compared here: the daemon has
 * no fixed list of types, and the one list it does keep is its own.
 */
export function isBrowsableType(
  type: { is_player?: boolean; is_server?: boolean },
  schemaEditor: boolean,
): boolean {
  if (type.is_server) return false;
  return schemaEditor || !type.is_player;
}

/**
 * "Connect" — a `steam://connect/` link, which is how somebody actually joins a server.
 *
 * The address was already on the page as text to be copied by hand, which is the one thing a stats site exists
 * to make unnecessary. Steam registers the protocol, so the browser hands it to the client and the client joins.
 *
 * It is a plain `<a>`, not a button with an onClick: a protocol link is a link, so it keeps the middle-click and
 * context menu a reader expects, and it degrades to "nothing happens" rather than to a broken script when Steam
 * is not installed. `rel="nofollow"` because no crawler should be following it.
 */
export function ConnectButton({
  address,
  name,
  className = "button quiet small",
}: {
  address: string;
  name?: string;
  className?: string;
}) {
  if (!address) return null;
  return (
    <a
      className={className}
      href={`steam://connect/${address}`}
      rel="nofollow noreferrer"
      title={`Join ${name ?? address} in Counter-Strike (${address})`}
    >
      <IconConnect />
      <span>Connect</span>
    </a>
  );
}

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "online" | "offline" | "warn" | "info"; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

/** A green/grey dot. With `label=""` the word is still there for screen readers, only visually hidden. */
export function OnlineDot({ online, label }: { online: boolean; label?: string }) {
  const word = online ? "online" : "offline";
  return (
    <span className={`dot-label ${online ? "online" : "offline"}`}>
      <span className="dot" aria-hidden="true" />
      {label === "" ? <span className="visually-hidden">{word}</span> : (label ?? word)}
    </span>
  );
}

export type Align = "left" | "right" | "center";

/**
 * `align` is per column (by index) and applies to the header cell: a column of numbers (`className="numeric"` on
 * its cells) gets `"right"` so its header sits over the digits.
 */
/**
 * What a sortable table needs to know: which column is sorted, which way, and how to change it.
 *
 * `by` is whatever key the page uses (a stat key, "name", "last_seen"); `null` means "the page's own default
 * order", which is not the same as any column — a listing of chat messages is newest-first, and that is not a
 * column anybody clicked.
 */
export interface SortState {
  by: string | null;
  desc: boolean;
  onSort: (by: string | null, desc: boolean) => void;
}

/** A column of a sortable table: `sort` is the key to send when its header is clicked. */
export interface Column {
  label: ReactNode;
  align?: Align;
  /** Omitted for a column there is nothing to order by (an actions column, a thumbnail). */
  sort?: string;
  /** Numbers read high-to-low first; text reads A-Z first. */
  numeric?: boolean;
}

export function Table({
  head,
  columns,
  children,
  empty,
  emptyText = "Nothing to show.",
  align = [],
  headHidden = false,
  sort,
}: {
  head?: ReactNode[];
  /** Instead of `head`: columns that can carry a sort key, which is what makes the header clickable. */
  columns?: Column[];
  children: ReactNode;
  empty?: boolean;
  /** What an empty table says: a search that matched nothing says so rather than "Nothing to show". */
  emptyText?: ReactNode;
  align?: (Align | undefined)[];
  /**
   * Keep the header row for screen readers but not on screen. For a key/value table — a server's address, its
   * port, its map — the labels are already the first column, so a visible "Field | Value" row is noise. The row
   * still exists in the markup, because a table with no header is a table a screen reader cannot navigate.
   */
  headHidden?: boolean;
  /** Pass it with `columns` to make the headers sort the listing. */
  sort?: SortState;
}) {
  const cells: Column[] =
    columns ?? (head ?? []).map((label, index) => ({ label, align: align[index] }));

  return (
    <div className="table-wrap">
      <table>
        <thead className={headHidden ? "visually-hidden" : undefined}>
          <tr>
            {cells.map((column, index) => {
              const sortable = sort && column.sort;
              const active = sortable && sort.by === column.sort;
              // clicking the sorted column flips it; clicking another starts it the way that column reads
              // best — a number high-to-low, a name A-Z — rather than inheriting the last column's direction
              const nextDesc = active ? !sort.desc : (column.numeric ?? true);
              // a column with no name (the buttons at the end of a row) is a cell, not a header: an empty <th>
              // is a header a screen reader announces as nothing, on every cell of that column
              if (!sortable && (column.label === "" || column.label == null)) {
                return <td key={index} className={alignClass(column.align)} />;
              }
              return (
                <th
                  key={index}
                  scope="col"
                  className={[alignClass(column.align), sortable ? "sortable" : undefined]
                    .filter(Boolean)
                    .join(" ")}
                  aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}
                >
                  {sortable ? (
                    <button
                      type="button"
                      className={`th-sort${active ? " active" : ""}`}
                      onClick={() => sort!.onSort(column.sort!, nextDesc)}
                    >
                      <span>{column.label}</span>
                      <span className="th-arrow" aria-hidden="true">
                        {active ? (sort.desc ? "▾" : "▴") : "⇅"}
                      </span>
                    </button>
                  ) : (
                    column.label
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {empty ? (
            <tr>
              <td colSpan={cells.length} className="muted center">
                {emptyText}
              </td>
            </tr>
          ) : (
            children
          )}
        </tbody>
      </table>
    </div>
  );
}

function alignClass(align: Align | undefined): string | undefined {
  return align === "right" ? "numeric" : align === "center" ? "center" : undefined;
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Keeps a popup on screen for `ms` after it is told to close, so it can animate out: `shown` says whether to
 * render it at all, `leaving` that it is on its way out (its CSS plays the exit). Opening again in the middle
 * of it brings it straight back. Reduced motion is the stylesheet's business: the exit is then instant to the eye.
 */
export function usePresence(open: boolean, ms = 180): { shown: boolean; leaving: boolean } {
  const [shown, setShown] = useState(open);
  useEffect(() => {
    if (open) {
      setShown(true);
      return;
    }
    const timer = window.setTimeout(() => setShown(false), ms);
    return () => window.clearTimeout(timer);
  }, [open, ms]);
  return { shown: open || shown, leaving: !open && shown };
}

/**
 * What a button opens in the page: it unfolds to its own height, pushing down what is under it, and folds away again
 * (.unfold). Its content is mounted while it is open or leaving, not before.
 */
export function Unfold({ open, children }: { open: boolean; children: ReactNode }) {
  const { shown, leaving } = usePresence(open, 200);
  if (!shown) return null;
  return (
    <div className={leaving ? "unfold leaving" : "unfold"} inert={leaving}>
      <div>{children}</div>
    </div>
  );
}

/** The open dialogs, the last opened at the end: only that one answers the keyboard. */
const openModals: object[] = [];

/**
 * A modal dialog: `role="dialog"`, `aria-modal`, the first control focused on open, Tab kept inside, Escape and a
 * click on the backdrop close it, and the focus goes back to what had it before.
 *
 * A dialog may open another one (a confirmation): Escape closes the one on top, and Tab stays inside it.
 *
 * It comes in (the backdrop fades, the dialog rises into place; a sheet slides up on a phone) and goes out the
 * same way: while it leaves it shows what it showed when it was last open, because a caller's content usually
 * reads the thing being edited, which is already gone by then.
 */
export function Modal({
  open,
  title,
  onClose,
  children,
  footer,
  wide = false,
  side = false,
}: {
  open: boolean;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  /** For the editors (a rule, an event type): a dialog the width of a form with two columns. */
  wide?: boolean;
  /** A panel along the right edge, the page still in sight beside it (the Formulas page's editor). */
  side?: boolean;
}) {
  const titleId = useId();
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  const { shown, leaving } = usePresence(open);
  const last = useRef({ title, children, footer });
  if (open) last.current = { title, children, footer };
  const view = last.current;
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const first = box.current?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? box.current)?.focus();

    const self = {};
    openModals.push(self);

    function onKey(event: KeyboardEvent) {
      if (openModals[openModals.length - 1] !== self) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close.current();
        return;
      }
      if (event.key !== "Tab" || !box.current) return;
      const items = Array.from(box.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) return;
      const [head, tail] = [items[0], items[items.length - 1]];
      if (event.shiftKey && document.activeElement === head) {
        event.preventDefault();
        tail.focus();
      } else if (!event.shiftKey && document.activeElement === tail) {
        event.preventDefault();
        head.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      openModals.splice(openModals.indexOf(self), 1);
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [open]);

  if (!shown) return null;
  return createPortal(
    <div
      className={`modal-backdrop${side ? " side" : ""}${leaving ? " leaving" : ""}`}
      onMouseDown={(event) => !leaving && event.target === event.currentTarget && onClose()}
    >
      <div
        className={`modal${wide ? " wide" : ""}${side ? " side" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        ref={box}
        tabIndex={-1}
      >
        <h2 id={titleId} className="modal-title">
          {view.title}
        </h2>
        <div className="modal-body">{view.children}</div>
        {view.footer && <div className="modal-foot">{view.footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

export interface ConfirmOptions {
  title: string;
  body: ReactNode;
  confirmLabel?: string;
  /** A red confirm button, for what cannot be undone. */
  danger?: boolean;
}

/**
 * `const [confirmDialog, confirm] = useConfirm();` then `if (!(await confirm({...}))) return;` and render
 * `{confirmDialog}` once in the page. Cancel comes first, so it is what Enter hits by default.
 */
export function useConfirm(): [ReactNode, (options: ConfirmOptions) => Promise<boolean>] {
  const [pending, setPending] = useState<(ConfirmOptions & { resolve: (answer: boolean) => void }) | null>(null);

  const confirm = useCallback(
    (options: ConfirmOptions) => new Promise<boolean>((resolve) => setPending({ ...options, resolve })),
    [],
  );
  const answer = (value: boolean) => {
    pending?.resolve(value);
    setPending(null);
  };

  const dialog = (
    <Modal
      open={pending !== null}
      title={pending?.title}
      onClose={() => answer(false)}
      footer={
        <>
          <button type="button" className="button ghost" onClick={() => answer(false)}>
            Cancel
          </button>
          <button type="button" className={`button ${pending?.danger ? "danger" : ""}`} onClick={() => answer(true)}>
            {pending?.confirmLabel ?? "Confirm"}
          </button>
        </>
      }
    >
      {pending?.body}
    </Modal>
  );
  return [dialog, confirm];
}

/** "Something went wrong" text for a caught value, with the API's own message when there is one. */
export function errorText(caught: unknown): string {
  return caught instanceof ApiError ? caught.message : String(caught);
}

/**
 * Parse what was typed in a settings/config editor into the type the value has to keep.
 *
 * `expected` is the JSON type of the current or default value: a number stays a number, `true` stays a boolean,
 * a list stays a list. Text for a string value is taken as typed (quotes optional). Anything that does not parse
 * into the expected type is an error, never silently sent as a string.
 *
 * With `formulas`, a number or a boolean may become a config formula (#294). Only the daemon can tell whether it is
 * a valid one, so what could be is sent as text and refused there; a lone word and "1,5" are still errors here.
 */
export function parseTyped(
  raw: string,
  expected: "string" | "number" | "boolean" | "array" | "object" | "unknown",
  { scalarOnly = false, formulas = false }: { scalarOnly?: boolean; formulas?: boolean } = {},
): { value: unknown } | { error: string } {
  const text = raw.trim();
  if (text === "") return { error: "Empty: clear the field to leave the value unchanged." };
  if (expected === "string") {
    if (text.startsWith('"')) {
      try {
        const parsed: unknown = JSON.parse(text);
        if (typeof parsed === "string") return { value: parsed };
      } catch {
        /* not a quoted JSON string: take it as typed */
      }
    }
    return { value: raw };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    if (expected === "unknown") return { value: raw };
    if (formulas && (expected === "number" || expected === "boolean")) {
      if (/[A-Za-z]/.test(text) && !/^\w+$/.test(text)) return { value: text };
      return { error: `Neither a ${expected} nor a formula.` };
    }
    return { error: `Not valid JSON (a ${expected} is expected).` };
  }
  const kind = parsed === null ? "null" : Array.isArray(parsed) ? "array" : typeof parsed;
  if (scalarOnly && !["string", "number", "boolean"].includes(kind)) {
    return { error: "Must be a string, a number or true/false." };
  }
  if (expected !== "unknown" && kind !== expected) return { error: `A ${expected} is expected, this is a ${kind}.` };
  if (kind === "number" && !Number.isFinite(parsed as number)) return { error: "Not a finite number." };
  return { value: parsed };
}

/** The JSON type of a value, as `parseTyped` expects it. */
export function jsonKind(value: unknown): "string" | "number" | "boolean" | "array" | "object" | "unknown" {
  if (value === null || value === undefined) return "unknown";
  if (Array.isArray(value)) return "array";
  const kind = typeof value;
  return kind === "string" || kind === "number" || kind === "boolean" || kind === "object" ? kind : "unknown";
}

export function Pager({
  total,
  limit,
  offset,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  // every list says how many rows and results it holds (#348), one page or many; an empty one says it itself
  if (total <= 0) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  const shown = Math.min(offset + limit, total) - offset;
  const results = `${total.toLocaleString()} result${total === 1 ? "" : "s"}`;
  return (
    <div className="pager">
      <span>
        {pages > 1 ? (
          <>
            Rows {(offset + 1).toLocaleString()}–{Math.min(offset + limit, total).toLocaleString()} of {results}
          </>
        ) : (
          <>
            {shown.toLocaleString()} row{shown === 1 ? "" : "s"} · {results}
          </>
        )}
      </span>
      {pages > 1 && (
        <div className="row">
          <button
            type="button"
            className="button ghost small"
            disabled={offset <= 0}
            onClick={() => onChange(0)}
            title="The first page"
          >
            «
          </button>
          <button
            type="button"
            className="button ghost small"
            disabled={offset <= 0}
            onClick={() => onChange(Math.max(0, offset - limit))}
          >
            ← Previous
          </button>
          <GoToPage page={page} pages={pages} onGo={(next) => onChange((next - 1) * limit)} />
          <button
            type="button"
            className="button ghost small"
            disabled={offset + limit >= total}
            onClick={() => onChange(offset + limit)}
          >
            Next →
          </button>
          <button
            type="button"
            className="button ghost small"
            disabled={offset + limit >= total}
            onClick={() => onChange((pages - 1) * limit)}
            title="The last page"
          >
            »
          </button>
        </div>
      )}
    </div>
  );
}

/** "Page [ 3 ] of 12 · Go" (#348): straight to a page of a long list, instead of Next twelve times. */
function GoToPage({ page, pages, onGo }: { page: number; pages: number; onGo: (page: number) => void }) {
  const [draft, setDraft] = useState(String(page));
  useEffect(() => setDraft(String(page)), [page]);
  const wanted = Math.trunc(Number(draft));
  const valid = Number.isFinite(wanted) && wanted >= 1 && wanted <= pages && wanted !== page;
  return (
    <form
      className="row nowrap pager-go"
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) onGo(wanted);
      }}
    >
      <span className="muted">Page</span>
      <input
        className="input pager-input"
        type="number"
        min={1}
        max={pages}
        value={draft}
        aria-label={`Page, 1 to ${pages}`}
        onChange={(event) => setDraft(event.target.value)}
      />
      <span className="muted">of {pages.toLocaleString()}</span>
      <button type="submit" className="button ghost small" disabled={!valid}>
        Go to page
      </button>
    </form>
  );
}

/**
 * A two-letter country code as its flag emoji. Null for anything else, which is how a code the daemon could
 * not place, or an info holding something that is not a country at all, draws nothing instead of two boxes.
 */
export function flagOf(value: unknown): string | null {
  if (typeof value !== "string" || !/^[A-Za-z]{2}$/.test(value)) return null;
  return String.fromCodePoint(...[...value.toUpperCase()].map((letter) => 0x1f1a5 + letter.charCodeAt(0)));
}

/**
 * Where somebody is from, next to their name: the flag, with the country's name as its label.
 *
 * A flag is read at a glance and says nothing to a screen reader, so the name is the accessible text and the
 * flag is decoration. The flag is the country's picture when it has one (the daemon serves the flags of
 * pulsestats_images/ and the country type points at them): a flag *emoji* is two regional-indicator letters,
 * and Windows draws them as exactly that, so on most screens the scoreboard said "FR" where a flag was meant.
 * A picture that fails to load falls back to the emoji, and when there is no flag to draw at all - a code that
 * is not two letters - the code itself is shown, because "where are they from" is still answered by "GB" and
 * not by a blank.
 */
export function CountryFlag({ country }: { country?: { code: string; name: string; image?: string | null } | null }) {
  const source = imageSource(country?.image);
  const [broken, setBroken] = useState<string | null>(null);
  if (!country?.code) return null;
  const flag = flagOf(country.code);
  const label = country.name || country.code;
  return (
    <span className="country-flag" title={label}>
      {source && broken !== source ? (
        <img
          className="country-flag-image"
          src={source}
          alt=""
          aria-hidden="true"
          loading="lazy"
          decoding="async"
          onError={() => setBroken(source)}
        />
      ) : (
        <span aria-hidden="true">{flag ?? country.code}</span>
      )}
      <span className="visually-hidden">{label}</span>
    </span>
  );
}

/** Stat/info values: numbers get thousands separators, booleans read yes/no, nothing renders as a dash. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") {
    return Number.isInteger(value) ? value.toLocaleString() : value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/**
 * A stat or info value formatted for what it IS, not only for the JavaScript type it arrived as.
 *
 * A `duration` and a `time` (ValueType.DURATION / ValueType.TIME) are both whole seconds on the wire, so
 * without the definition's `type` they would read as `11,520` and `1,764,547,200` - a number nobody can use.
 * With it they read as `3h 12m` and as when that was. Every stat and info payload carries `type`, so pass it.
 *
 * A time of `0` is "never": that is what the daemon stores for a point in time nothing has set yet (a map
 * nobody has played), and a date in 1970 would be a lie.
 */
export function formatTypedValue(value: unknown, type: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  if (type === "duration" && typeof value === "number") return formatDuration(value);
  if (type === "time" && typeof value === "number") {
    return value <= 0 ? "never" : formatAgo(new Date(value * 1000).toISOString());
  }
  return formatValue(value);
}

/** The API sends naive UTC with a Z (serializers.iso), so the browser shows it in the viewer's own timezone. */
export function formatDate(value: string | null | undefined, withTime = true): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return withTime ? date.toLocaleString() : date.toLocaleDateString();
}

export function formatAgo(value: string | null | undefined): string {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const past = Math.round((Date.now() - date.getTime()) / 1000);
  // under a minute either way: the game server's clock and this one never agree to the second
  if (Math.abs(past) < 60) return "just now";
  const seconds = Math.abs(past);
  const units: [number, string][] = [
    [60, "minute"],
    [3600, "hour"],
    [86400, "day"],
    [86400 * 30, "month"],
    [86400 * 365, "year"],
  ];
  let value_ = seconds;
  let unit = "second";
  for (const [size, name] of units) {
    if (seconds >= size) {
      value_ = Math.floor(seconds / size);
      unit = name;
    }
  }
  const amount = `${value_} ${unit}${value_ === 1 ? "" : "s"}`;
  // a moment still to come: the end of a map's cooldown
  return past > 0 ? `${amount} ago` : `in ${amount}`;
}

export function formatDuration(seconds: number | null | undefined, withSeconds = false): string {
  if (!seconds || seconds < 0) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = Math.floor(seconds % 60);
  // `withSeconds` is for a duration that is still running: a counter whose last digit never moves does not
  // read as live, and on a profile of somebody playing right now that is the whole point. Days keep two
  // parts either way — "3d 4h 06m 12s" is a number nobody reads to the end.
  if (days) return withSeconds ? `${days}d ${hours}h ${minutes}m` : `${days}d ${hours}h`;
  if (hours) return withSeconds ? `${hours}h ${minutes}m ${rest}s` : `${hours}h ${minutes}m`;
  if (minutes) return withSeconds ? `${minutes}m ${rest}s` : `${minutes}m`;
  return `${rest}s`;
}

/**
 * A duration that keeps counting while it is on screen.
 *
 * Playtime and a session are not facts, they are clocks: the API answers with the seconds as of *that* moment,
 * and a page left open for ten minutes used to show a number ten minutes stale — which on a profile read while
 * somebody is playing is simply wrong. So the value ticks from the moment it arrived, and a fresh payload
 * (`seconds` changes) resets it to the server's own count rather than drifting on its own arithmetic.
 *
 * `live={false}` is a finished duration — a session that ended, an offline player — and then this is exactly
 * `formatDuration` with no timer at all.
 */
export function LiveDuration({
  seconds,
  live = true,
  withSeconds = true,
}: {
  seconds: number | null | undefined;
  live?: boolean;
  withSeconds?: boolean;
}) {
  const base = seconds ?? 0;
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    setElapsed(0);
    if (!live) return;
    const from = Date.now();
    // one interval per value, cleared on every change: a page of thirty rows is thirty timers, which is what
    // a scoreboard is, and each one does a single Date.now() and a setState of a number
    const timer = window.setInterval(() => setElapsed(Math.floor((Date.now() - from) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [live, base]);

  if (!base && !live) return <>{formatDuration(null)}</>;
  return <>{formatDuration(base + elapsed, withSeconds)}</>;
}

/* ======================================================================================
 * Search and filters
 * ==================================================================================== */

/**
 * The search box every listing has: an icon inside, a clear button once there is something to clear, and
 * `type="search"` so a phone keyboard offers the right action.
 *
 * It is deliberately not opinionated about *when* to search: the page keeps the text in state and debounces it
 * (`useDebounced`) before it reaches a request, so typing is not one request per keystroke.
 */
export function SearchInput({
  value,
  onChange,
  placeholder = "Search",
  label,
  className = "",
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  /** The accessible name. Defaults to the placeholder, which is what a visible label would have said. */
  label?: string;
  className?: string;
}) {
  return (
    <div className={`search ${className}`}>
      <IconSearch />
      <input
        className="input"
        type="search"
        aria-label={label ?? placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
      {value && (
        <button type="button" className="clear" aria-label="Clear the search" onClick={() => onChange("")}>
          <IconClose />
        </button>
      )}
    </div>
  );
}

/**
 * The advanced filters of a listing: a disclosure next to the search box that opens a panel of extra fields, and
 * shows how many of them are set while it is closed.
 *
 * Why a disclosure and not a permanent panel: the common case is "type a name", and six empty fields above every
 * table would make that harder. Why the count: a filter you forgot you set is the one that makes a page look
 * empty, so it has to be visible without opening anything.
 *
 * The fields are passed in as children, because what can be filtered is per page — and the ones worth offering
 * are the ones the API can really narrow, so that `total` and the pager follow the filter.
 */
export function AdvancedSearch({
  activeCount,
  onClear,
  children,
  label = "Advanced search",
}: {
  /** How many filters are set. Shown on the toggle, so a closed panel is never a hidden filter. */
  activeCount: number;
  onClear: () => void;
  children: ReactNode;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const { shown, leaving } = usePresence(open, 200);
  return (
    <>
      <button
        type="button"
        className="button ghost small"
        aria-expanded={open}
        aria-controls={panelId}
        aria-pressed={activeCount > 0}
        onClick={() => setOpen(!open)}
      >
        <IconFilter />
        {label}
        {activeCount > 0 && <span className="badge info">{activeCount}</span>}
        <IconChevronDown className="advanced-caret" />
      </button>
      {/* it unfolds under the toolbar and folds away again (.advanced-panel) */}
      {shown && (
        <div className={`advanced-panel${leaving ? " leaving" : ""}`}>
          <div id={panelId} className="panel">
            <div className="field-row">{children}</div>
            <div className="row end">
              <button type="button" className="button quiet small" onClick={onClear} disabled={activeCount === 0}>
                {activeCount > 0 ? `Clear ${activeCount} filter(s)` : "Clear filters"}
              </button>
              <button type="button" className="button ghost small" onClick={() => setOpen(false)}>
                Done
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

/** A labelled form control. `hint` explains the field; `error` replaces the hint while it is set. */
export function Field({
  label,
  hint,
  error,
  children,
  htmlFor,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  children: ReactNode;
  htmlFor?: string;
}) {
  return (
    <div className="field">
      {htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <span className="field-label">{label}</span>}
      {children}
      {error ? <span className="field-error">{error}</span> : hint ? <span className="field-hint">{hint}</span> : null}
    </div>
  );
}

/** A checkbox that reads as a setting: its label, and the sentence that says what turning it on does. */
export function SwitchRow({
  label,
  hint,
  checked,
  onChange,
  disabled = false,
}: {
  label: ReactNode;
  hint?: ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="switch-row">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        <span className="field-label">{label}</span>
        {hint && <span className="field-hint">{hint}</span>}
      </span>
    </label>
  );
}

/**
 * A segmented control, in two flavours that look the same and mean different things.
 *
 * By default it is the tabs of a page: `role="tablist"`, and every use must render a matching
 * `role="tabpanel"` (pass `idPrefix` so the panel can point back with `aria-labelledby`). With `asSwitch` it is a
 * group of pressed buttons instead — for "two views of the same thing", such as a form and its JSON, where there
 * is no separate panel for a `role="tab"` to point at.
 */
export function Tabs<T extends string>({
  value,
  onChange,
  options,
  label,
  idPrefix,
  asSwitch = false,
  wrap = false,
}: {
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: ReactNode; count?: number }[];
  label: string;
  idPrefix?: string;
  asSwitch?: boolean;
  /** many tabs (an entity page's rankings): they go on to new lines instead of scrolling out of reach */
  wrap?: boolean;
}) {
  const bar = useRef<HTMLDivElement>(null);

  /**
   * Every page's tabs move the same way: what the picked tab shows slides in from its side - from the right for a
   * tab further along, from the left for one before it - and fades in. It is drawn on the elements that follow the
   * tab bar (and its toolbar), once the page has rendered the new tab; a fade only, with reduced motion.
   */
  function pick(next: T) {
    if (next === value) return;
    const from = options.findIndex((option) => option.value === value);
    const to = options.findIndex((option) => option.value === next);
    onChange(next);
    const element = bar.current;
    if (!element || typeof element.animate !== "function") return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const shift = to < from ? -14 : 14;
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        const host = element.parentElement?.classList.contains("toolbar") ? element.parentElement : element;
        const panels: Element[] = [];
        for (let sibling = host.nextElementSibling; sibling && panels.length < 12; sibling = sibling.nextElementSibling) {
          if (sibling.matches(".modal-backdrop, script, style")) continue;
          panels.push(sibling);
        }
        for (const panel of panels) {
          panel.animate(
            reduced
              ? [{ opacity: 0 }, { opacity: 1 }]
              : [
                  { opacity: 0, transform: `translateX(${shift}px)` },
                  { opacity: 1, transform: "translateX(0)" },
                ],
            { duration: reduced ? 120 : 240, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" },
          );
        }
      }),
    );
  }

  return (
    <div ref={bar} className={wrap ? "tabs wrap" : "tabs"} role={asSwitch ? "group" : "tablist"} aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role={asSwitch ? undefined : "tab"}
          id={idPrefix ? `${idPrefix}-${option.value}` : undefined}
          aria-selected={asSwitch ? undefined : value === option.value}
          aria-pressed={asSwitch ? value === option.value : undefined}
          className="tab"
          onClick={() => pick(option.value)}
        >
          {option.label}
          {option.count !== undefined && <span className="muted"> {option.count}</span>}
        </button>
      ))}
    </div>
  );
}

/* ======================================================================================
 * Images
 * ==================================================================================== */

/**
 * The URL to actually load for a stored picture.
 *
 * The daemon stores "a path or a URL" and nothing else, and people write the path the way they would in a file
 * manager: `images/servers/css1.png`. A browser resolves that against the *page*, so the very same value loaded
 * on `/` and on `/games` and 404'd on `/servers/css1` — where it became `/servers/images/servers/css1.png` — and
 * the thumbnail silently fell back to the initials on exactly one page. A stored path is relative to the site
 * root, so that is what it is made into here; an absolute URL, a protocol-relative one and a `data:` URI are
 * left exactly as they are.
 */
export function imageSource(source?: string | null): string | undefined {
  const value = (source ?? "").trim();
  if (!value) return undefined;
  if (value.startsWith("/") || /^[a-z][a-z0-9+.-]*:/i.test(value)) return value;
  return `/${value}`;
}

/**
 * MultiColors' colour names, as the colours a browser can actually paint.
 *
 * A pack stores a team's colour in its `color` info, and the same value is what the in-game chat messages are
 * coloured with — so it is a game colour name (`olive`, `lightgreen`) far more often than a hex code. The
 * daemon passes it through untouched, on purpose: inventing a palette the game does not use belongs here, next
 * to the pixels, not in the stat engine.
 *
 * The values are the game's own, nudged where a chat colour picked for white text on a black console would be
 * unreadable on a panel that is also a light theme. `default`, `team` and `teamcolor` are deliberately absent:
 * they are instructions to the game's chat ("whatever the colour already was"), not colours.
 */
const GAME_COLORS: Record<string, string> = {
  green: "#3eff3e",
  lightgreen: "#99ff99",
  lime: "#a6ff00",
  olive: "#9ebc3a",
  red: "#ff4040",
  lightred: "#ff8080",
  lightred2: "#ff9999",
  darkred: "#a01010",
  blue: "#6699ff",
  lightblue: "#99ccff",
  darkblue: "#3355cc",
  bluegrey: "#7f9bb3",
  purple: "#c060ff",
  orchid: "#da70d6",
  orange: "#ffa040",
  yellow: "#ffd700",
  grey: "#9aa0a6",
  gray: "#9aa0a6",
  grey2: "#8a8f94",
  lightgrey: "#c8ccd0",
  darkgrey: "#6b7075",
  darkgray: "#6b7075",
};

/**
 * A stored colour as CSS, or nothing when there is none to use.
 *
 * `#rgb`/`#rrggbb`/`#rrggbbaa` is passed through, a game colour name is translated, and anything else — an
 * empty info, `default`, `team`, `teamcolor`, which only mean something to the game's own chat — comes back
 * undefined so the caller falls back to its neutral styling instead of painting something arbitrary.
 */
export function teamColor(color?: string | null): string | undefined {
  const value = (color ?? "").trim().toLowerCase();
  if (!value) return undefined;
  if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/.test(value)) return value;
  return GAME_COLORS[value];
}

/**
 * The hue of the tint behind the initials of a thing with no image: stable per name, so one weapon is always one
 * colour. Only the hue: how saturated and how light it is belongs to the theme (`--tint-*` in styles.css), so a
 * theme switch recolours every thumbnail without re-rendering one (#217). Asking the document which theme it
 * was in, here, painted the initials of a light page with the dark theme's tint until something re-rendered.
 */
function tintHue(name: string): number {
  let hash = 0;
  for (let index = 0; index < name.length; index += 1) hash = (hash * 31 + name.charCodeAt(index)) % 360;
  return hash;
}

/**
 * The picture of a game, a server or an entity — a weapon's icon, a map's screenshot.
 *
 * The daemon stores a path or a URL and nothing else: no upload, no resizing, no file of its own. Which is why
 * the fallback matters — most entities will never have an image, so "no image" has to look deliberate rather
 * than broken. It shows the first letters on a tint derived from the name, and a URL that fails to load falls
 * back to the same thing (an image that moved must not leave a broken-image glyph in every row of a table).
 */
export function Thumb({
  src,
  name,
  size = "sm",
  rounded = false,
  fit = "contain",
}: {
  src?: string | null;
  name: string;
  size?: "xs" | "sm" | "md" | "lg";
  /** A circle instead of a rounded square: for a person rather than a thing. */
  rounded?: boolean;
  /**
   * How the picture sits in the box. `contain` (the default) letterboxes it, so a logo that is far wider than
   * it is tall stays a recognisable logo instead of being cropped to its middle; `cover` fills the box and
   * crops, which is only right for a photo-like image with no edges worth keeping.
   */
  fit?: "contain" | "cover";
}) {
  // the address that failed, not "it failed": another picture is given its chance
  const [broken, setBroken] = useState<string | undefined>();
  const initials = name.replace(/[^\p{L}\p{N}]+/gu, " ").trim().slice(0, 2) || "?";
  const href = imageSource(src);
  const showing = Boolean(href) && broken !== href;
  return (
    <span
      className={`thumb ${size} fit-${fit}${showing ? "" : " tinted"}`}
      style={{
        borderRadius: rounded ? "50%" : undefined,
        ...(showing ? {} : ({ "--tint-hue": tintHue(name) } as CSSProperties)),
      }}
      title={name}
    >
      {showing ? (
        <img src={href} alt="" loading="lazy" onError={() => setBroken(href)} />
      ) : (
        <span className="thumb-fallback" aria-hidden="true">
          {initials}
        </span>
      )}
    </span>
  );
}

/** A picture beside a text that already says what it is: one that does not load (a map nobody made one for) is not drawn. */
export function SoftImage({ src, className }: { src?: string | null; className?: string }) {
  const [broken, setBroken] = useState<string | undefined>();
  const href = imageSource(src);
  if (!href || broken === href) return null;
  return <img className={className} src={href} alt="" onError={() => setBroken(href)} />;
}

/**
 * The wide image at the top of a server's or a game's page. Without one it is a plain bordered header, so the
 * page keeps its shape whether or not anybody set an image.
 *
 * The image is a background behind the header and nothing else: it is absolutely positioned, so however wide or
 * tall the file is, it never decides how tall the header is or pushes the name and the buttons sideways. A very
 * wide picture is centred and cropped to the band rather than stretched, and the shade on top is what keeps the
 * text readable over whatever it turns out to be.
 */
export function Banner({ src, children }: { src?: string | null; children: ReactNode }) {
  const [broken, setBroken] = useState<string | undefined>();
  const href = imageSource(src);
  const showing = Boolean(href) && broken !== href;
  return (
    <div className={`banner${showing ? " has-image" : ""}`}>
      {showing && <img src={href} alt="" onError={() => setBroken(href)} />}
      {showing && <div className="banner-shade" />}
      <div className="banner-body">{children}</div>
    </div>
  );
}

/* ======================================================================================
 * Values that move
 * ==================================================================================== */

/**
 * Which way a stat has been going: ▲ in green, ▼ in red, and nothing at all when no period recorded a change.
 *
 * The arrow is the whole point — it is read at a glance down a column, which is why the window it was measured
 * over is in the `title` and not in the text. (An earlier version printed "last session" next to every figure.
 * It was accurate and it was unreadable: a listing of six stat columns turned into six little sentences.)
 *
 * What the arrow means is now true, which it previously was not. The number comes from one period kind rather
 * than from all of them summed, so "▲ 161" is a real gain and not the same gain counted once per period type;
 * and for a player the window is their last session. See `listings.py` on the daemon side.
 *
 * `null` draws nothing: a player who has not played has no trend, which is not the same as a trend of zero. A
 * zero draws nothing either — the arrow is for movement, and "it did not move" is what the value itself says.
 *
 * Colour is never the only channel: the glyph differs, the amount is text beside it, and the title spells it
 * out for a screen reader.
 */
export function Trend({
  value,
  days,
  basis,
  format = (amount: number) => Math.abs(amount).toLocaleString(undefined, { maximumFractionDigits: 2 }),
}: {
  value: number | null | undefined;
  days?: number | null;
  /** Only for the tooltip: "session" is a player's last sitting, "days" pairs with `days`. */
  basis?: TrendMeta["basis"];
  format?: (value: number) => string;
}) {
  if (value === null || value === undefined || value === 0 || !Number.isFinite(value)) return null;
  const up = value > 0;
  const window =
    basis === "session"
      ? " in their last session"
      : days
        ? ` over the last ${days} day${days === 1 ? "" : "s"}`
        : "";
  return (
    <span className={`trend ${up ? "up" : "down"}`} title={`${up ? "Up" : "Down"} ${format(value)}${window}`}>
      <span aria-hidden="true">{up ? "▲" : "▼"}</span>
      <span className="visually-hidden">{up ? "up " : "down "}</span>
      {format(value)}
    </span>
  );
}

/** A listing cell: the value, with the direction it has been moving beside it. */
export function StatCell({ stat, trend }: { stat: ListedStat; trend?: TrendMeta }) {
  return (
    <span className="stat-cell">
      <span className="stat-cell-value">{formatTypedValue(stat.value, stat.type)}</span>
      <Trend value={stat.trend} days={trend?.days} basis={trend?.basis} />
    </span>
  );
}

/* ======================================================================================
 * Feedback
 * ==================================================================================== */

interface ToastEntry {
  id: number;
  tone: "info" | "success" | "error" | "activity";
  title: ReactNode;
  detail?: string;
  /** Its picture, for one whose tone has none of its own (something that happened on a server). */
  icon?: ComponentType;
  /** on its way out: it plays its exit, then it is removed */
  leaving?: boolean;
}

/** How long a success or an info stays, unless the pointer rests on it (its bar pauses with it). */
const TOAST_MS = 5000;
const TOAST_ICONS = { success: IconCheck, info: IconInfo, error: IconAlert, activity: IconInfo };

interface ToastApi {
  /** "Saved", "Applied to the running server": what happened, in the past tense. */
  success: (title: string, detail?: string) => void;
  /** Takes the caught value: an ApiError's own message is what the API said went wrong. */
  failure: (title: string, caught?: unknown) => void;
  info: (title: string, detail?: string) => void;
  /** Something that happened on a server, with its links: what the overview notifies of. */
  activity: (title: ReactNode, icon: ComponentType) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

/**
 * The toasts. A write that worked has to say so somewhere that is not the middle of the page: a notice pushed
 * above a table moves everything down, and a page that reloads after saving throws it away anyway.
 *
 * An error stays until it is dismissed — it usually needs reading twice, and often copying — while a success
 * disappears on its own. At most four are kept: a loop of failures must not cover the page it is about.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastEntry[]>([]);
  const next = useRef(1);

  // a toast leaves in two steps: it plays its exit, then it goes from the list
  const remove = useCallback((id: number) => {
    setToasts((current) => current.map((toast) => (toast.id === id ? { ...toast, leaving: true } : toast)));
    setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), 220);
  }, []);

  const push = useCallback((tone: ToastEntry["tone"], title: ReactNode, detail?: string, icon?: ComponentType) => {
    const id = next.current;
    next.current += 1;
    // the time a success stays is its bar running out (onAnimationEnd below), so resting on it pauses both
    setToasts((current) => [...current.slice(-3), { id, tone, title, detail, icon }]);
  }, []);

  const api = useMemo<ToastApi>(
    () => ({
      success: (title, detail) => push("success", title, detail),
      info: (title, detail) => push("info", title, detail),
      activity: (title, icon) => push("activity", title, undefined, icon),
      failure: (title, caught) => push("error", title, caught === undefined ? undefined : errorText(caught)),
    }),
    [push],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      {toasts.length > 0 &&
        createPortal(
          <div className="toast-host" role="status" aria-live="polite">
            {toasts.map((toast) => {
              const Icon = toast.icon ?? TOAST_ICONS[toast.tone];
              return (
                <div
                  key={toast.id}
                  className={`toast ${toast.tone}${toast.leaving ? " leaving" : ""}`}
                  role={toast.tone === "error" ? "alert" : undefined}
                >
                  <span className="toast-icon" aria-hidden="true">
                    <Icon />
                  </span>
                  <div className="toast-body">
                    <strong>{toast.title}</strong>
                    {toast.detail && <span>{toast.detail}</span>}
                  </div>
                  <button
                    type="button"
                    className="button quiet small toast-close"
                    aria-label="Dismiss"
                    onClick={() => remove(toast.id)}
                  >
                    <IconClose />
                  </button>
                  {/* an error stays until it is dismissed; anything else runs down this bar and goes */}
                  {toast.tone !== "error" && !toast.leaving && (
                    <span
                      className="toast-timer"
                      aria-hidden="true"
                      style={{ animationDuration: `${TOAST_MS}ms` }}
                      onAnimationEnd={() => remove(toast.id)}
                    />
                  )}
                </div>
              );
            })}
          </div>,
          document.body,
        )}
    </ToastContext.Provider>
  );
}

/**
 * `const toast = useToast();` then `toast.success("Saved")` / `toast.failure("Could not save", caught)`.
 *
 * Outside a `<ToastProvider>` it is a no-op rather than a crash: a component should not have to know whether the
 * tree it was mounted in has one.
 */
export function useToast(): ToastApi {
  const value = useContext(ToastContext);
  return value ?? { success: () => undefined, info: () => undefined, failure: () => undefined, activity: () => undefined };
}

/** A button that copies one string: a server token, a SteamID, a rule's JSON. */
export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="button ghost small"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setDone(true);
          setTimeout(() => setDone(false), 1800);
        } catch {
          /* no clipboard permission, or no clipboard at all: the value is on screen to select by hand */
        }
      }}
    >
      {done ? <IconCheck /> : <IconCopy />}
      {done ? "Copied" : label}
    </button>
  );
}

/**
 * A value that exists to be copied: shown as code, with a copy affordance on the value itself.
 *
 * `CopyButton` is a button beside something; this is for a row of identifiers (a player's four SteamID
 * spellings) where a button per row would be four buttons of furniture. The whole value is the hit area, and
 * the feedback replaces the icon in place so nothing moves.
 */
export function CopyValue({ value, label }: { value: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className={`copy-value${done ? " done" : ""}`}
      title={done ? "Copied" : `Copy ${label ?? value}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setDone(true);
          setTimeout(() => setDone(false), 1800);
        } catch {
          /* no clipboard permission, or no clipboard at all: the value is on screen to select by hand */
        }
      }}
    >
      <code>{value}</code>
      <span className="copy-value-icon" aria-hidden="true">
        {done ? <IconCheck /> : <IconCopy />}
      </span>
      <span className="visually-hidden">{done ? "Copied" : "Copy"}</span>
    </button>
  );
}

/** A placeholder shaped like what is loading, for a page that already knows its layout. */
export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="stack tight" aria-hidden="true">
      {Array.from({ length: rows }, (_item, index) => (
        <div key={index} className="skeleton" style={{ width: `${100 - index * 12}%` }} />
      ))}
    </div>
  );
}

/** A removable token: one chosen filter, one permission, one role of an event. */
export function Chip({ children, onRemove }: { children: ReactNode; onRemove?: () => void }) {
  return (
    <span className="chip">
      {children}
      {onRemove && (
        <button type="button" onClick={onRemove} aria-label="Remove">
          <IconClose />
        </button>
      )}
    </span>
  );
}

/**
 * Pretty-printed JSON with a copy button: what the API really answers, for someone writing a game pack.
 *
 * It renders nothing without `definitions.manage`. A raw definition is a tool for whoever writes the schema,
 * and it is the one view that shows hidden keys, internal flags and whatever else a `data` object happens to
 * carry — none of which a visitor reading a leaderboard asked for, and some of which the surrounding page has
 * deliberately filtered. Callers hide the tab or the button too, so nobody is offered a view that then refuses;
 * this check is the backstop that makes "a viewer cannot see the JSON" true of the component itself.
 */
export function JsonBlock({
  value,
  title,
  maxHeight = "26rem",
}: {
  value: unknown;
  title?: ReactNode;
  maxHeight?: string;
}) {
  const { can } = useAuth();
  const text = useMemo(() => JSON.stringify(value, null, 2), [value]);
  if (!can("definitions.manage")) return null;
  return (
    <div>
      <div className="json-head">
        <span className="muted">{title}</span>
        <CopyButton value={text} label="Copy JSON" />
      </div>
      <pre style={{ maxHeight, overflow: "auto" }}>{text}</pre>
    </div>
  );
}
