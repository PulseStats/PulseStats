/**
 * The columns of a ranking table, and the admin's editor of them (data.ranking_columns).
 *
 * Every listing of a type - the players page, a type's Entities and Ranking tabs - answers with `columns`: the
 * order its stats, its infos and (players) its own playtime / activity / last seen go in. Without a choice that is
 * the defaults every page always had; with one it is exactly what an admin picked, in their order. A page lays its
 * cells out with `orderedColumns`, and anybody with `definitions.manage` changes them with `RankingColumnsEditor`.
 */
import { useState, type ReactNode } from "react";

import { api, serverPath } from "../api/client";
import type { InfoColumn, StatColumn } from "../api/types";
import { Badge, Modal, errorText } from "./ui";

export interface ColumnRef {
  /**
   * A group's (a country, a clan) members' stat: all of them added up, "member" ("member:kills"), or what one of
   * them holds on average, "member_avg" ("member_avg:kills"). Each is that figure, whatever the group is ranked by.
   */
  kind: "stat" | "info" | "builtin" | "member" | "member_avg";
  key: string;
}

export type OrderedColumn =
  | { kind: "stat"; key: string; stat: StatColumn }
  | { kind: "info"; key: string; info: InfoColumn }
  | { kind: "member"; key: string; stat: StatColumn; average: boolean }
  | { kind: "builtin"; key: string };

/** The listing's columns in their order: its `columns` when it sends them, else its stats then its infos. */
export function orderedColumns(payload?: {
  columns?: ColumnRef[];
  stats?: StatColumn[];
  infos?: InfoColumn[];
  /** a group's members' stats, for its "member" columns */
  players_stats?: StatColumn[];
} | null): OrderedColumn[] {
  const stats = new Map((payload?.stats ?? []).map((stat) => [stat.stat_key, stat]));
  const members = new Map((payload?.players_stats ?? []).map((stat) => [stat.stat_key, stat]));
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
    } else if (ref.kind === "member" || ref.kind === "member_avg") {
      const stat = members.get(ref.key);
      if (stat) ordered.push({ kind: "member", key: ref.key, stat, average: ref.kind === "member_avg" });
    } else {
      ordered.push({ kind: "builtin", key: ref.key });
    }
  }
  return ordered;
}

/** A row's own columns, which a ranking table places among its stats and infos like any other. */
export const BUILTIN_COLUMNS: Record<string, string> = {
  rank: "Rank (#)",
  image: "Picture",
  name: "Name",
  target_name: "Target name (its ID)",
  created: "First seen",
  updated: "Last change",
  last_seen: "Last seen",
  playtime: "Playtime",
  active_playtime: "Active playtime",
  activity: "Activity",
  sessions: "Sessions",
  ip: "IP (staff only)",
  players: "Players (how many)",
};

/** Which of them a type's tables have: every one for players, the entity ones for the rest. */
export function builtinsOf(isPlayer: boolean, isGroup = false): string[] {
  return isPlayer
    ? ["rank", "image", "name", "target_name", "created", "last_seen", "playtime", "active_playtime", "activity", "sessions", "ip"]
    : ["rank", "image", "name", "target_name", "created", "updated", "last_seen", ...(isGroup ? ["players"] : [])];
}

/** Where a row's own column shows, for the editor: not every table has every one. */
const BUILTIN_NOTES: Record<string, string> = {
  rank: "Ranking tab",
  playtime: "players page",
  active_playtime: "players page",
  activity: "players page",
  sessions: "players page",
  ip: "players page, staff",
};

export type PlannedColumn = OrderedColumn & { withImage?: boolean };

/**
 * The columns as cells: a picture right before the name shares its cell (the usual look: the avatar beside the
 * name), anywhere else it is a cell of its own.
 */
export function withPictures(columns: OrderedColumn[]): PlannedColumn[] {
  const planned: PlannedColumn[] = [];
  columns.forEach((column, index) => {
    const next = columns[index + 1];
    if (column.kind === "builtin" && column.key === "image" && next?.kind === "builtin" && next.key === "name") return;
    const previous = columns[index - 1];
    planned.push(
      column.kind === "builtin" && column.key === "name" && previous?.kind === "builtin" && previous.key === "image"
        ? { ...column, withImage: true }
        : column,
    );
  });
  return planned;
}

/** A column as `data.ranking_columns` writes it: "kills", "info:country", "@playtime". */
function encode(ref: ColumnRef): string {
  return ref.kind === "info"
    ? `info:${ref.key}`
    : ref.kind === "member"
      ? `member:${ref.key}`
      : ref.kind === "member_avg"
        ? `member_avg:${ref.key}`
      : ref.kind === "builtin"
        ? `@${ref.key}`
        : ref.key;
}

export function decodeColumn(value: string): ColumnRef {
  if (value.startsWith("@")) return { kind: "builtin", key: value.slice(1) };
  if (value.startsWith("info:")) return { kind: "info", key: value.slice(5) };
  if (value.startsWith("member:")) return { kind: "member", key: value.slice(7) };
  if (value.startsWith("member_avg:")) return { kind: "member_avg", key: value.slice(11) };
  return { kind: "stat", key: value.startsWith("stat:") ? value.slice(5) : value };
}

interface Choice {
  ref: ColumnRef;
  label: string;
  note?: string;
}

/**
 * An ordered choice of stats, infos and a page's own values, kept in a type's `data`: the ranking tables' columns
 * (below) and the tiles of an entity's page (OverviewTiles.tsx). It starts from what is shown now (the defaults when
 * nobody chose), edits a copy, and saves it with PATCH /entity-types/{code} (`field`); "Back to the defaults"
 * clears the choice.
 */
export function ChoiceEditor({
  open,
  onClose,
  onSaved,
  serverRef,
  code,
  field,
  title,
  intro,
  noun,
  max,
  stats,
  infos,
  builtins,
  builtinsLabel,
  current,
  chosen,
  members = [],
}: {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
  serverRef: string;
  code: string;
  field: "ranking_columns" | "overview_tiles";
  title: string;
  intro: ReactNode;
  /** what one entry is called: a "column", a "tile" */
  noun: string;
  /** how many the API takes */
  max: number;
  /** every stat and info that can be added */
  stats: { stat_key: string; display_name: string; is_derived?: boolean; is_hidden?: boolean }[];
  infos: { info_key: string; display_name: string; is_hidden?: boolean }[];
  /** the page's own values, and what their group is called in the list */
  builtins: { key: string; label: string; note?: string }[];
  builtinsLabel: string;
  /** what is shown now */
  current: ColumnRef[];
  /** whether an admin (or the pack) chose them, rather than the defaults */
  chosen: boolean;
  /** a group's (a country, a clan) members' stats, each a column of all of them together */
  members?: { stat_key: string; display_name: string; type?: string; is_derived?: boolean; is_hidden?: boolean }[];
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
    // a stat that adds up is two columns: per member and all of them; a point in time or a computed one is one
    ...members.flatMap((stat) => {
      const note = [stat.is_derived ? "computed" : "", stat.is_hidden ? "hidden" : ""].filter(Boolean).join(", ");
      const sums = !stat.is_derived && ["int", "float", "duration"].includes(stat.type ?? "");
      return sums
        ? [
            { ref: { kind: "member_avg" as const, key: stat.stat_key }, label: `Average ${stat.display_name}`, note },
            { ref: { kind: "member" as const, key: stat.stat_key }, label: `Total ${stat.display_name}`, note },
          ]
        : [{ ref: { kind: "member" as const, key: stat.stat_key }, label: stat.display_name, note }];
    }),
    ...builtins.map((builtin) => ({
      ref: { kind: "builtin" as const, key: builtin.key },
      label: builtin.label,
      note: builtin.note ?? "",
    })),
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
        [field]: value.map(encode),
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
      title={title}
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
          <button type="button" className="button" disabled={busy || columns.length === 0 || columns.length > max} onClick={() => save(columns)}>
            Save
          </button>
        </>
      }
    >
      <p className="muted">
        {intro}
        {!chosen && " These are the defaults: change them and they become this server's choice."}
      </p>
      <ol className="ranking-columns">
        {columns.map((ref, index) => (
          <li key={encode(ref)} className="row">
            <span className="cell-main truncate">{labelOf(ref)}</span>
            <Badge
              tone={ref.kind === "stat" || ref.kind === "member" || ref.kind === "member_avg" ? "info" : ref.kind === "info" ? "neutral" : "warn"}
            >
              {ref.kind === "builtin"
                ? "page"
                : ref.kind === "member"
                  ? labelOf(ref).startsWith("Total ")
                    ? "members' total"
                    : "members"
                  : ref.kind === "member_avg"
                    ? "members' average"
                    : ref.kind}
            </Badge>
            <span className="spacer" />
            <button type="button" className="button ghost small" aria-label={`Move ${labelOf(ref)} left`} disabled={index === 0}
              onClick={() => move(index, -1)}>
              ↑
            </button>
            <button type="button" className="button ghost small" aria-label={`Move ${labelOf(ref)} right`}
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
        <select className="input" aria-label={`A ${noun} to add`} value={adding} onChange={(e) => setAdding(e.target.value)}>
          <option value="">Add a {noun}…</option>
          {(["stat", "member", "info", "builtin"] as const).map((kind) => {
            const options = addable.filter(
              (choice) => choice.ref.kind === kind || (kind === "member" && choice.ref.kind === "member_avg"),
            );
            if (options.length === 0) return null;
            const label =
              kind === "stat" ? "Stats" : kind === "member" ? "Their members' stats" : kind === "info" ? "Infos" : builtinsLabel;
            return (
              <optgroup key={kind} label={label}>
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
          disabled={!adding || columns.length >= max}
          onClick={() => {
            setColumns((list) => [...list, decodeColumn(adding)]);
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

/** "Ranking table": which columns a type's ranking tables show, and in which order (data.ranking_columns). */
export function RankingColumnsEditor({
  typeName,
  isPlayer,
  ...editor
}: Pick<
  Parameters<typeof ChoiceEditor>[0],
  "open" | "onClose" | "onSaved" | "serverRef" | "code" | "stats" | "infos" | "current" | "chosen" | "members"
> & { typeName: string; isPlayer: boolean }) {
  const isGroup = (editor.members ?? []).length > 0;
  return (
    <ChoiceEditor
      {...editor}
      field="ranking_columns"
      title={`Ranking table · ${typeName}`}
      noun="column"
      max={24}
      builtins={builtinsOf(isPlayer, isGroup).map((key) => ({ key, label: BUILTIN_COLUMNS[key], note: BUILTIN_NOTES[key] }))}
      builtinsLabel="The row itself"
      intro={
        <>
          The columns of the {typeName.toLowerCase()}'s ranking tables, left to right. Any stat (computed ones too) or
          info can be one, and so can the row's own: its picture, its name, its target name, its rank, when it was
          first seen{isPlayer ? ", and the players page's playtime, activity, sessions and IP" : ""}
          {isGroup ? ". A group's own are its head count and its members' stats, each as their average or their total" : ""}.
        </>
      }
    />
  );
}
