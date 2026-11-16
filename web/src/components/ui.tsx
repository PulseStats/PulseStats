/**
 * The small pieces every page is built from: permission-aware rendering, loading/error/empty states, tables,
 * pagination, badges and value formatting.
 *
 * `<Can permission="...">` is the rule for anything that writes: the API checks the permission anyway, so hiding
 * a button is only about not offering what would be refused.
 */
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";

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

export function Empty({ children = "Nothing here yet." }: { children?: ReactNode }) {
  return <div className="state muted">{children}</div>;
}

export function Card({
  title,
  action,
  children,
  className = "",
}: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <header className="card-head">
          <h2>{title}</h2>
          {action}
        </header>
      )}
      <div className="card-body">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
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
export function Table({
  head,
  children,
  empty,
  align = [],
}: {
  head: ReactNode[];
  children: ReactNode;
  empty?: boolean;
  align?: (Align | undefined)[];
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {head.map((cell, index) => (
              <th key={index} scope="col" className={alignClass(align[index])}>
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {empty ? (
            <tr>
              <td colSpan={head.length} className="muted center">
                Nothing to show.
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
 * A modal dialog: `role="dialog"`, `aria-modal`, the first control focused on open, Tab kept inside, Escape and a
 * click on the backdrop close it, and the focus goes back to what had it before.
 */
export function Modal({
  open,
  title,
  onClose,
  children,
  footer,
}: {
  open: boolean;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const titleId = useId();
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const first = box.current?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? box.current)?.focus();

    function onKey(event: KeyboardEvent) {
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
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [open]);

  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={box} tabIndex={-1}>
        <h2 id={titleId} className="modal-title">
          {title}
        </h2>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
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
 */
export function parseTyped(
  raw: string,
  expected: "string" | "number" | "boolean" | "array" | "object" | "unknown",
  { scalarOnly = false }: { scalarOnly?: boolean } = {},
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
  if (total <= limit) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="pager">
      <button type="button" className="button small" disabled={offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        ← Previous
      </button>
      <span className="muted">
        Page {page} of {pages} · {total.toLocaleString()} rows
      </span>
      <button type="button" className="button small" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next →
      </button>
    </div>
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
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 60) return "just now";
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
  return `${value_} ${unit}${value_ === 1 ? "" : "s"} ago`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (!seconds || seconds < 0) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m`;
  return `${Math.floor(seconds)}s`;
}
