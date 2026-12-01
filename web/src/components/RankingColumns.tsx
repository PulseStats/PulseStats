/**
 * The columns of a ranking table, and the admin's editor of them (data.ranking_columns).
 *
 * Every listing of a type - the players page, a type's Entities and Ranking tabs - answers with `columns`: the
 * order its stats, its infos and (players) its own playtime / activity / last seen go in. Without a choice that is
 * the defaults every page always had; with one it is exactly what an admin picked, in their order. A page lays its
 * cells out with `orderedColumns`, and anybody with `definitions.manage` changes them with `RankingColumnsEditor`.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { InfoColumn, StatColumn } from "../api/types";
import { Badge, Modal, errorText } from "./ui";

export interface ColumnRef {
  kind: "stat" | "info" | "builtin";
  key: string;
}

export type OrderedColumn =
  | { kind: "stat"; key: string; stat: StatColumn }
  | { kind: "info"; key: string; info: InfoColumn }
  | { kind: "builtin"; key: string };

/** The listing's columns in their order: its `columns` when it sends them, else its stats then its infos. */
export function orderedColumns(payload?: {
  columns?: ColumnRef[];
  stats?: StatColumn[];
  infos?: InfoColumn[];
} | null): OrderedColumn[] {
  const stats = new Map((payload?.stats ?? []).map((stat) => [stat.stat_key, stat]));
  const infos = new Map((payload?.infos ?? []).map((info) => [info.info_key, info]));
  const refs: ColumnRef[] = payload?.columns ?? [
    ...[...stats.keys()].map((key) => ({ kind: "stat" as const, key })),
    ...[...infos.keys()].map((key) => ({ kind: "info" as const, key })),
  ];
  const ordered: OrderedColumn[] = [];
  for (const ref of refs) {
    if (ref.kind === "stat") {
      const stat = stats.get(ref.key);
      if (stat) ordered.push({ kind: "stat", key: ref.key, stat });
    } else if (ref.kind === "info") {
      const info = infos.get(ref.key);
      if (info) ordered.push({ kind: "info", key: ref.key, info });
    } else {
      ordered.push({ kind: "builtin", key: ref.key });
    }
  }
  return ordered;
}

/** The players page's own columns, which a players' ranking table can place among its stats. */
export const BUILTIN_COLUMNS: Record<string, string> = {
  playtime: "Playtime",
  activity: "Activity",
  last_seen: "Last seen",
};

/** A column as `data.ranking_columns` writes it: "kills", "info:country", "@playtime". */
function encode(ref: ColumnRef): string {
  return ref.kind === "info" ? `info:${ref.key}` : ref.kind === "builtin" ? `@${ref.key}` : ref.key;
}

function decode(value: string): ColumnRef {
  if (value.startsWith("@")) return { kind: "builtin", key: value.slice(1) };
  if (value.startsWith("info:")) return { kind: "info", key: value.slice(5) };
  return { kind: "stat", key: value.startsWith("stat:") ? value.slice(5) : value };
}

interface Choice {
  ref: ColumnRef;
  label: string;
  note?: string;
}

/**
 * "Ranking table": which columns a type's ranking tables show, and in which order. It starts from what the table
 * shows now (the defaults when nobody chose), edits a copy, and saves it with PATCH /entity-types/{code}
 * (`ranking_columns`); "Back to the defaults" clears the choice.
 */
export function RankingColumnsEditor({
  open,
  onClose,
  onSaved,
  serverRef,
  code,
  typeName,
  isPlayer,
  stats,
  infos,
  current,
  chosen,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
  serverRef: string;
  code: string;
  typeName: string;
  isPlayer: boolean;
  /** every stat and info of the type, what can be added */
  stats: { stat_key: string; display_name: string; is_derived?: boolean; is_hidden?: boolean }[];
  infos: { info_key: string; display_name: string; is_hidden?: boolean }[];
  /** what the table shows now */
  current: ColumnRef[];
  /** whether an admin (or the pack) chose them, rather than the defaults */
  chosen: boolean;
}) {
  const [columns, setColumns] = useState<ColumnRef[]>(current);
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // reopened: start again from what the table shows
  const [openedWith, setOpenedWith] = useState(open);
  if (open !== openedWith) {
    setOpenedWith(open);
    if (open) {
      setColumns(current);
      setError(null);
      setAdding("");
    }
  }

  const choices: Choice[] = [
    ...stats.map((stat) => ({
      ref: { kind: "stat" as const, key: stat.stat_key },
      label: stat.display_name,
      note: [stat.is_derived ? "computed" : "", stat.is_hidden ? "hidden" : ""].filter(Boolean).join(", "),
    })),
    ...infos.map((info) => ({
      ref: { kind: "info" as const, key: info.info_key },
      label: info.display_name,
      note: info.is_hidden ? "hidden" : "",
    })),
    ...(isPlayer
      ? Object.entries(BUILTIN_COLUMNS).map(([key, label]) => ({ ref: { kind: "builtin" as const, key }, label }))
      : []),
  ];
  const labelOf = (ref: ColumnRef) =>
    choices.find((choice) => choice.ref.kind === ref.kind && choice.ref.key === ref.key)?.label ?? ref.key;
  const shown = new Set(columns.map(encode));
  const addable = choices.filter((choice) => !shown.has(encode(choice.ref)));

  const move = (index: number, by: number) =>
    setColumns((list) => {
      const next = [...list];
      const target = index + by;
      if (target < 0 || target >= next.length) return list;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });

  async function save(value: ColumnRef[]) {
    setBusy(true);
    setError(null);
    try {
      await api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}`), {
        ranking_columns: value.map(encode),
      });
      onSaved();
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`Ranking table · ${typeName}`}
      footer={
        <>
          {chosen && (
            <button type="button" className="button ghost" disabled={busy} onClick={() => save([])}>
              Back to the defaults
            </button>
          )}
          <span className="spacer" />
          <button type="button" className="button ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="button" disabled={busy || columns.length === 0} onClick={() => save(columns)}>
            Save
          </button>
        </>
      }
    >
      <p className="muted">
        The columns of the {typeName.toLowerCase()}'s ranking tables, left to right. Any stat (computed ones too) or
        info can be one{isPlayer ? ", and so can the page's own playtime, activity and last seen" : ""}.
        {!chosen && " These are the defaults: change them and they become this server's choice."}
      </p>
      <ol className="ranking-columns">
        {columns.map((ref, index) => (
          <li key={encode(ref)} className="row">
            <span className="cell-main truncate">{labelOf(ref)}</span>
            <Badge tone={ref.kind === "stat" ? "info" : ref.kind === "info" ? "neutral" : "warn"}>
              {ref.kind === "builtin" ? "page" : ref.kind}
            </Badge>
            <span className="spacer" />
            <button type="button" className="button ghost small" aria-label="Move left" disabled={index === 0}
              onClick={() => move(index, -1)}>
              ↑
            </button>
            <button type="button" className="button ghost small" aria-label="Move right"
              disabled={index === columns.length - 1} onClick={() => move(index, 1)}>
              ↓
            </button>
            <button type="button" className="button ghost small" aria-label={`Remove ${labelOf(ref)}`}
              onClick={() => setColumns((list) => list.filter((_, at) => at !== index))}>
              ✕
            </button>
          </li>
        ))}
      </ol>
      <div className="row">
        <select className="input" aria-label="A column to add" value={adding} onChange={(e) => setAdding(e.target.value)}>
          <option value="">Add a column…</option>
          {(["stat", "info", "builtin"] as const).map((kind) => {
            const options = addable.filter((choice) => choice.ref.kind === kind);
            if (options.length === 0) return null;
            return (
              <optgroup key={kind} label={kind === "stat" ? "Stats" : kind === "info" ? "Infos" : "The page's own"}>
                {options.map((choice) => (
                  <option key={encode(choice.ref)} value={encode(choice.ref)}>
                    {choice.label}
                    {choice.note ? ` (${choice.note})` : ""}
                  </option>
                ))}
              </optgroup>
            );
          })}
        </select>
        <button
          type="button"
          className="button ghost"
          disabled={!adding}
          onClick={() => {
            setColumns((list) => [...list, decode(adding)]);
            setAdding("");
          }}
        >
          Add
        </button>
      </div>
      {error && <p className="field-error">{error}</p>}
    </Modal>
  );
}
