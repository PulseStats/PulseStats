/**
 * The columns a reader adds to a ranking table for themselves: any stat, info or value of the row the type has, after
 * the ones the admin chose for everybody. They are in the page's address (?cols=), so a link shows the same table, and
 * the API answers with them as its columns (?columns=): the page draws them like any other.
 */
import { useState } from "react";

import { BUILTIN_COLUMNS, builtinsOf, columnKey, type ColumnRef } from "./RankingColumns";
import { SearchMultiPicker, type PickOption } from "./SearchPicker";
import { Unfold, usePresence } from "./ui";

/** The most the API takes at once. */
const MAX_EXTRA = 12;

/** ?cols= as the list it is, and back. */
export const readExtra = (text: string): string[] => text.split(",").filter(Boolean).slice(0, MAX_EXTRA);
export const writeExtra = (columns: string[]): string => columns.slice(0, MAX_EXTRA).join(",");

interface StatLike {
  stat_key: string;
  display_name: string;
  type?: string;
  is_derived?: boolean;
}

/** Everything a table of this type could show, by the name the API gives a column. */
export function extraOptions({
  stats,
  infos,
  members = [],
  isPlayer,
  isGroup = false,
  sensitive = false,
}: {
  stats: StatLike[];
  infos: { info_key: string; display_name: string }[];
  /** a group's (a clan, a country) members' stats: per member, and all of them together */
  members?: StatLike[];
  isPlayer: boolean;
  isGroup?: boolean;
  sensitive?: boolean;
}): PickOption[] {
  const key = (kind: ColumnRef["kind"], name: string) => columnKey({ kind, key: name } as ColumnRef);
  return [
    ...stats.map((stat) => ({ value: key("stat", stat.stat_key), label: stat.display_name, group: "Stats" })),
    ...members.flatMap((stat) => {
      const sums = !stat.is_derived && ["int", "float", "duration"].includes(stat.type ?? "");
      const total = {
        value: key("member", stat.stat_key),
        label: sums ? `Total ${stat.display_name}` : stat.display_name,
        key: stat.stat_key,
        group: "Its players",
      };
      return sums
        ? [{ ...total, value: key("member_avg", stat.stat_key), label: `Average ${stat.display_name}` }, total]
        : [total];
    }),
    ...infos.map((info) => ({ value: key("info", info.info_key), label: info.display_name, key: info.info_key, group: "Infos" })),
    ...builtinsOf(isPlayer, isGroup)
      // the row's own name, picture and place are always there; an address is staff's
      .filter((name) => !["rank", "image", "name"].includes(name) && (name !== "ip" || sensitive))
      .map((name) => ({ value: key("builtin", name), label: BUILTIN_COLUMNS[name] ?? name, key: "", group: "The row" })),
  ];
}

/** The button of the table's card. */
export function ExtraColumnsButton({ count, open, onToggle }: { count: number; open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      className="button ghost small"
      aria-expanded={open}
      title="Add any stat or info to this table, for you"
      onClick={onToggle}
    >
      {open ? "Done" : count > 0 ? `My columns (${count})` : "Add a column"}
    </button>
  );
}

/** [open, toggle, drawn]: `drawn` is true while the panel folds away too, so what it is made of stays until then. */
export function useExtraPanel(): [boolean, () => void, boolean] {
  const [open, setOpen] = useState(false);
  const { shown } = usePresence(open, 300);
  return [open, () => setOpen((was) => !was), shown];
}

/** What the button opens, over the table: the added columns, a search for another one, and a way back. */
export function ExtraColumnsPanel({
  open,
  options,
  shown,
  value,
  onChange,
}: {
  open: boolean;
  options: PickOption[];
  /** what the table shows without them: not offered again */
  shown: string[];
  value: string[];
  /** `added` is the one just picked: the page ranks by it when it is a stat */
  onChange: (next: string[], added?: string) => void;
}) {
  const offered = options.filter((option) => value.includes(option.value) || !shown.includes(option.value));
  return (
    <Unfold open={open}>
      <div className="extra-columns">
        <span className="muted">
          Any stat or info, for you. A stat you add ranks the table; click any header, an info's too, to rank by it.
        </span>
        <SearchMultiPicker
          ariaLabel="Add a column to the table"
          placeholder={value.length >= MAX_EXTRA ? `${MAX_EXTRA} at most` : "Add a column…"}
          searchPlaceholder="Defending damage, headshots…"
          options={value.length >= MAX_EXTRA ? offered.filter((option) => value.includes(option.value)) : offered}
          values={value}
          onChange={(next) => onChange(next, next.find((one) => !value.includes(one)))}
        />
        {value.length > 0 && (
          <button type="button" className="button quiet small" onClick={() => onChange([])}>
            Remove them all
          </button>
        )}
      </div>
    </Unfold>
  );
}
