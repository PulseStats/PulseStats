/**
 * The columns of a ranking table, and the admin's editor of them (data.ranking_columns).
 *
 * Every listing of a type - the players page, a type's Entities and Ranking tabs - answers with `columns`: the
 * order its stats, its infos and (players) its own playtime / activity / last seen go in. Without a choice that is
 * the defaults every page always had; with one it is exactly what an admin picked, in their order. A page lays its
 * cells out with `orderedColumns`, and anybody with `definitions.manage` changes them with `RankingColumnsEditor`.
 */
import { cloneElement, isValidElement, useState, type ReactElement, type ReactNode } from "react";

import { api, serverPath } from "../api/client";
import type { BarSpec, BarStyle, InfoColumn, StatColumn } from "../api/types";
import { Badge, Field, Modal, errorText } from "./ui";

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

/** The colour of a bar: green from `high` up, yellow from `low`, red under it - the Activity bar's (#315). */
function barTone(percent: number, style: Pick<BarStyle, "high" | "low">): "high" | "mid" | "low" {
  return percent >= style.high ? "high" : percent >= style.low ? "mid" : "low";
}

/** A column's bar (data.ranking_bars): how full this row's is, null being one that could not be counted for it. */
export function ColumnBar({ percent, style, label }: { percent: number | null | undefined; style: BarStyle; label?: string }) {
  const known = typeof percent === "number";
  const shown = known ? percent : 0;
  const text = known ? `${label ? `${label} · ` : ""}${shown}%` : "Could not be counted for this row";
  return (
    <span className={`activity-bar column-bar ${known ? barTone(shown, style) : "low"}`} role="img" aria-label={text} title={text}>
      <span style={{ width: `${known ? Math.max(shown, 4) : 0}%` }} />
    </span>
  );
}

/**
 * A table cell with its column's bar, when the admin drew one (`payload.bars`): the value and the bar side by
 * side, or the bar alone when the bar says it hides the value. A column with no bar is the cell as it was.
 */
export function withBar(
  cell: ReactNode,
  style: BarStyle | undefined,
  percent: number | null | undefined,
  label?: string,
): ReactNode {
  if (!style || !isValidElement(cell)) return cell;
  const element = cell as ReactElement<{ children?: ReactNode }>;
  return cloneElement(
    element,
    {},
    <span className="bar-cell">
      {style.show_value && <span className="bar-cell-value">{element.props.children}</span>}
      <ColumnBar percent={percent} style={style} label={label} />
    </span>,
  );
}

/** A column as `data.ranking_columns` writes it: "kills", "info:country", "@playtime" - and `data.ranking_bars` names it. */
export function columnKey(ref: ColumnRef | OrderedColumn): string {
  // a members' column laid out is "member" with `average`: its key is member_avg's
  if (ref.kind === "member" && "average" in ref && ref.average) return `member_avg:${ref.key}`;
  return encode({ kind: ref.kind, key: ref.key });
}

/** An operand as the admin types it: a number or JSON (an if / elif list, a loop) as itself, anything else an expression. */
function operandFromText(text: string): unknown {
  const trimmed = text.trim();
  if (!trimmed) return undefined;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed === "number" || Array.isArray(parsed) || (parsed !== null && typeof parsed === "object")) return parsed;
  } catch {
    // an expression: config.max_kills, stats.kills * 2
  }
  return trimmed;
}

function operandText(value: unknown): string {
  if (value === undefined || value === null) return "";
  return typeof value === "string" ? value : JSON.stringify(value);
}

const BAR_MODES: { mode: BarSpec["mode"]; label: string }[] = [
  { mode: "ratio", label: "Its value against a maximum (value ÷ max × 100)" },
  { mode: "active_playtime", label: "Active playtime over the last days, against a target" },
  { mode: "formula", label: "A formula that is the percentage" },
];

/** One column's bar, as the Ranking table editor edits it: how it is counted, and how it is drawn. */
function BarEditor({ spec, onChange }: { spec: BarSpec | undefined; onChange: (next: BarSpec | undefined) => void }) {
  const operand = (key: "max" | "min" | "target" | "value", label: string, hint: string, placeholder: string) => (
    <Field label={label} hint={hint}>
      <input
        className="input mono"
        defaultValue={operandText(spec?.[key])}
        placeholder={placeholder}
        onChange={(event) => spec && onChange({ ...spec, [key]: operandFromText(event.target.value) })}
      />
    </Field>
  );
  return (
    <div className="ranking-bar-editor">
      <Field label="Progress bar">
        <select
          className="input"
          value={spec?.mode ?? ""}
          onChange={(event) => {
            const mode = event.target.value as BarSpec["mode"] | "";
            if (!mode) return onChange(undefined);
            onChange({
              ...(spec ?? {}),
              mode,
              ...(mode === "ratio" && spec?.max === undefined ? { max: 100 } : {}),
              ...(mode === "active_playtime" && spec?.target === undefined ? { target: 36000, days: spec?.days ?? 14 } : {}),
              ...(mode === "formula" && spec?.value === undefined ? { value: "value" } : {}),
            });
          }}
        >
          <option value="">None</option>
          {BAR_MODES.map((one) => (
            <option key={one.mode} value={one.mode}>
              {one.label}
            </option>
          ))}
        </select>
      </Field>
      {spec?.mode === "ratio" && (
        <>
          {operand("max", "Maximum", "100% of the bar. A number, or an expression: config.max_points, server.max_players, stats.rounds, an if / elif list as JSON.", "100")}
          {operand("min", "Minimum", "0% of the bar (0 when empty). The same as the maximum.", "0")}
        </>
      )}
      {spec?.mode === "active_playtime" && (
        <>
          <Field label="Over the last … days" hint="The seconds spent playing (not AFK, not spectating) in the sittings begun since then: a group's are its members' together.">
            <input
              className="input"
              type="number"
              min={1}
              max={365}
              value={spec.days ?? 14}
              onChange={(event) => onChange({ ...spec, days: Math.max(1, Math.min(365, Number(event.target.value) || 14)) })}
            />
          </Field>
          {operand("target", "Target, in seconds", "Those seconds make 100%: 36000 is ten hours. An expression too: config.active_target, 3600 * row.players for an hour per member.", "36000")}
        </>
      )}
      {spec?.mode === "formula" && operand("value", "Percentage", "Worked out per row, 0-100: value (the column's), row.playtime, row.active_playtime, row.activity, row.sessions, row.players, row.rank, stats.*, infos.*, config.*, server.*, now - or an if / elif list as JSON.", "value / config.max_points * 100")}
      {spec && (
        <div className="row">
          <label className="row">
            <input type="checkbox" checked={spec.show_value ?? true} onChange={(event) => onChange({ ...spec, show_value: event.target.checked })} />
            Show the value beside the bar
          </label>
          <Field label="Yellow under %">
            <input className="input input-narrow" type="number" min={0} max={100} value={spec.high ?? 50}
              onChange={(event) => onChange({ ...spec, high: Number(event.target.value) })} />
          </Field>
          <Field label="Red under %">
            <input className="input input-narrow" type="number" min={0} max={100} value={spec.low ?? 20}
              onChange={(event) => onChange({ ...spec, low: Number(event.target.value) })} />
          </Field>
        </div>
      )}
    </div>
  );
}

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
  bars: savedBars,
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
  /** the ranking tables' bars as saved (data.ranking_bars): offered on each column when given */
  bars?: Record<string, BarSpec>;
}) {
  const [columns, setColumns] = useState<ColumnRef[]>(current);
  const [bars, setBars] = useState<Record<string, BarSpec>>(savedBars ?? {});
  const [editingBar, setEditingBar] = useState<string | null>(null);
  const withBars = savedBars !== undefined;
  const barsChanged = (next: Record<string, BarSpec>) => JSON.stringify(next) !== JSON.stringify(savedBars ?? {});
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // reopened: start again from what the table shows
  const [openedWith, setOpenedWith] = useState(open);
  if (open !== openedWith) {
    setOpenedWith(open);
    if (open) {
      setColumns(current);
      setBars(savedBars ?? {});
      setEditingBar(null);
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
      // a column's bar goes with it: one taken out of the table takes its bar along. A tile's bar is its column's
      // too, so the tiles' editor keeps every bar and only changes the ones it was given to edit
      const kept = new Set(
        field === "ranking_columns" ? (value.length ? value : current).map(encode) : Object.keys(bars),
      );
      await api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}`), {
        [field]: value.map(encode),
        // only when they changed: the pack's bars stay the pack's (and follow its updates) until an admin edits them
        ...(withBars && barsChanged(Object.fromEntries(Object.entries(bars).filter(([key]) => kept.has(key))))
          ? { ranking_bars: Object.fromEntries(Object.entries(bars).filter(([key]) => kept.has(key))) }
          : {}),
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
        {columns.flatMap((ref, index) => [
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
            {withBars && bars[encode(ref)] && <Badge tone="online">bar</Badge>}
            <span className="spacer" />
            {withBars && (
              <button
                type="button"
                className="button ghost small"
                aria-expanded={editingBar === encode(ref)}
                title="Draw this column with a progress bar, and say how it is counted"
                onClick={() => setEditingBar((open) => (open === encode(ref) ? null : encode(ref)))}
              >
                Bar
              </button>
            )}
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
          </li>,
          ...(withBars && editingBar === encode(ref)
            ? [
                <li key={`${encode(ref)}-bar`} className="ranking-bar-row">
                  <BarEditor
                    spec={bars[encode(ref)]}
                    onChange={(next) =>
                      setBars((all) => {
                        const copy = { ...all };
                        if (next) copy[encode(ref)] = next;
                        else delete copy[encode(ref)];
                        return copy;
                      })
                    }
                  />
                </li>,
              ]
            : []),
        ])}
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
  "open" | "onClose" | "onSaved" | "serverRef" | "code" | "stats" | "infos" | "current" | "chosen" | "members" | "bars"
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
          {" "}Bar draws a column with a progress bar: its value against a maximum, the active playtime of the last days
          against a target, or a formula - any of them reading the config, the server and the row's stats.
        </>
      }
    />
  );
}
