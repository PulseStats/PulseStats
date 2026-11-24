/**
 * What a stat is ABOUT, as a form (`value_config.category`, issue #199).
 *
 * The daemon has had this since #147 and the panel has never had a field for it: the only way to tag a stat
 * was the rule editor's JSON tab, which is exactly the issue's "there is no way (except editing json)".
 *
 * It matters more than a tag usually does, because two visible features are built on it and nothing else:
 *
 * * **A player's favourites.** `infections` is about the zombies, `damage_weapon_ak47` about the ak47 — tag
 *   each one and "which is this player's favourite weapon" has an answer without a line of code knowing that
 *   a weapon exists. Untagged stats produce no favourites at all, which is what "there is no way that we can
 *   control how favorites are counted" looks like from the panel.
 * * **The Stats tab's sections** (#166) group by `category.group`.
 *
 * The three fields past the obvious one are the ones that need explaining, so each carries its reason:
 *
 * * **Entity** is free text with suggestions rather than a plain picker. A pack legitimately tags
 *   `team:zombies` before any zombie team entity exists — the daemon resolves a category whenever the entity
 *   turns up — so a field that only offered what exists today would refuse a correct answer.
 * * **Group** is what the stat is comparable *within*, and defaults to the category's entity type. It has to
 *   be settable because a pack can count the same type two ways at once: `humans_time` / `zombies_time` are
 *   seconds and `defending` / `infections` are counts, both about `team`. Adding seconds to counts would rank
 *   nothing, so that is two groups, two favourites, one per question.
 * * **Weight** scales a stat inside a group that deliberately mixes stats of different worth — a kill
 *   counting for more than an assist.
 */
import { useState } from "react";

import { serverPath } from "../api/client";
import type { EntityRow, Page, RuleReference, StatCategory } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Field, SwitchRow } from "./ui";

/** The value types a category makes sense for: the favourite is the biggest total, and text has no biggest. */
const NUMERIC = ["int", "float", "duration", "time"];

export function isCategorisable(valueType: unknown): boolean {
  return NUMERIC.includes(String(valueType ?? "int"));
}

export default function CategoryField({
  serverRef,
  entityTypeCode,
  reference,
  groups,
  valueType,
  value,
  onChange,
}: {
  serverRef: string;
  /** The type the stat is ON, which is never what it is about: a player's stat is about a weapon. */
  entityTypeCode: string;
  reference: RuleReference | null;
  /** The groups this type's stats already use, so the usual answer is one click rather than typed from memory. */
  groups: string[];
  /** The stat's own value type: a string or a bool cannot be categorised, and the daemon refuses it. */
  valueType: unknown;
  value: StatCategory | null;
  onChange: (next: StatCategory | null) => void;
}) {
  const types = (reference?.entity_types ?? []).filter((type) => type.code !== entityTypeCode);
  const [open, setOpen] = useState(value !== null);

  // the entities of the chosen type, to suggest a target name. One request, only while the block is open, and
  // only the first page: it is a suggestion list, not the authority on what may be typed.
  const entities = useApi<Page<EntityRow>>(
    open && value?.entity_type
      ? serverPath(serverRef, `/entity-types/${encodeURIComponent(value.entity_type)}/entities`)
      : null,
    { limit: 50 },
  );

  if (!isCategorisable(valueType)) {
    return (
      <p className="field-hint">
        A <strong>{String(valueType)}</strong> stat cannot be about anything: a favourite is the biggest total
        in a group, and text has no biggest. Make it a number and this stat can decide a favourite.
      </p>
    );
  }

  function set(changes: Partial<StatCategory>) {
    const current = value ?? { entity_type: "", target_name: "", weight: 1 };
    const next = { ...current, ...changes };
    // An empty group is left OUT rather than sent as "": the daemon defaults an absent group to the category's
    // entity type (which is what this field's placeholder promises) and refuses an empty string outright.
    if (!next.group) delete next.group;
    onChange(next);
  }

  const suggestions = Array.from(new Set([...(value?.entity_type ? [value.entity_type] : []), ...groups]));

  return (
    <div className="stack tight">
      <SwitchRow
        label="This stat is about another entity"
        hint="A player's damage with the AK-47 is about the AK-47. Tagging it is what makes a favourite weapon, a favourite team and a favourite map possible, and it is what the Stats tab groups by."
        checked={open}
        onChange={(on) => {
          setOpen(on);
          if (!on) onChange(null);
          else if (!value) set({ entity_type: types[0]?.code ?? "", target_name: "" });
        }}
      />

      {open && (
        <>
          <div className="field-row">
            <Field label="About a" htmlFor="category-type" hint="Which type of thing this stat is about.">
              <select
                id="category-type"
                className="input"
                value={value?.entity_type ?? ""}
                onChange={(event) => set({ entity_type: event.target.value })}
              >
                <option value="">Pick a type…</option>
                {types.map((type) => (
                  <option key={type.code} value={type.code}>
                    {type.display_name} ({type.code})
                  </option>
                ))}
              </select>
            </Field>
            <Field
              label="Which one"
              htmlFor="category-target"
              hint="Its target name. It does not have to exist yet — a pack tags a stat before the entity it names turns up, and the daemon resolves it then."
            >
              <input
                id="category-target"
                className="input mono"
                list="category-target-names"
                maxLength={128}
                placeholder="zombies"
                value={value?.target_name ?? ""}
                onChange={(event) => set({ target_name: event.target.value })}
              />
              <datalist id="category-target-names">
                {(entities.data?.items ?? []).map((row) => (
                  <option key={row.target_name} value={row.target_name}>
                    {row.name}
                  </option>
                ))}
              </datalist>
            </Field>
          </div>

          <div className="field-row">
            <Field
              label="Comparable within"
              htmlFor="category-group"
              hint="The group whose biggest total wins. Empty means the type above, which is the usual answer. Name one when the same type is counted two ways at once: seconds and counts about the same team are two questions, and adding them would rank nothing."
            >
              <input
                id="category-group"
                className="input mono"
                list="category-groups"
                maxLength={64}
                placeholder={value?.entity_type || "the type above"}
                value={value?.group ?? ""}
                onChange={(event) => set({ group: event.target.value })}
              />
              <datalist id="category-groups">
                {suggestions.map((group) => (
                  <option key={group} value={group} />
                ))}
              </datalist>
            </Field>
            <Field
              label="Weight"
              htmlFor="category-weight"
              hint="How much this stat counts inside its group. 1 unless the group mixes stats of different worth — a kill counting for more than an assist."
            >
              <input
                id="category-weight"
                className="input"
                inputMode="decimal"
                value={String(value?.weight ?? 1)}
                onChange={(event) => {
                  const text = event.target.value.trim();
                  set({ weight: text === "" ? 1 : Number(text) });
                }}
              />
            </Field>
          </div>
        </>
      )}
    </div>
  );
}

/** Every group this type's stats are already tagged with: what the group field suggests. */
export function groupsOf(stats: { category?: StatCategory | null }[]): string[] {
  const seen = new Set<string>();
  for (const stat of stats) {
    if (stat.category?.group) seen.add(stat.category.group);
  }
  return [...seen].sort();
}
