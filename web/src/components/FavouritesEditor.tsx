/**
 * Which favourites a type's profiles show, and how each one is decided (`data.favourites`, issue #199).
 *
 * The daemon has had this since the favourites were added; the panel has only ever been able to write it by
 * replacing a type's whole `data` object in the JSON tab. That is the issue: *"There is no way that we can
 * control how favorites are counted."*
 *
 * A favourite is one block of a profile — "Favourite weapon: AK-47" — and there are exactly two ways to decide
 * one, which is why the form is a choice of two and not a free-form rule:
 *
 * * **A category group of this type's own stats.** The favourite is the entity those stats add up highest for.
 *   Without a score every stat of the group counts with its own category weight, which is the usual answer;
 *   with one, *only* the stats it names count, each with the weight it gives. That is how a pack decides a
 *   favourite team is about time played and not about kills **without retagging a single stat** — the reason
 *   `score` exists at all, and the reason this form offers it.
 * * **The breakdown another type keeps** of this one (the maps). The favourite is the entity of that type
 *   whose totals score highest, scored over the breakdown's own columns — `periods` (times played), `seconds`
 *   (time played) and any stat that adds up — defaulting to times played.
 *
 * Order is kept, because the daemon reads `data.favourites` in order and a profile draws them in it: the
 * finest, most-asked-about favourite belongs first and that is a decision somebody makes here.
 *
 * It saves through `PATCH .../entity-types/{code}` with a raw `data`, so `parse_favourites` validates it and a
 * bad entry comes back as the daemon's own message rather than one invented here.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityTypeDetail, EntityTypeSummary } from "../api/types";
import { groupsOf } from "./CategoryField";
import { IconPlus, IconTrash } from "./icons";
import { Card, Can, Empty, Field, Modal, SwitchRow, errorText, useConfirm, useToast } from "./ui";

import { SearchPicker } from "./SearchPicker";
/** One entry of `data.favourites`, as the daemon's FavouriteSpec reads it. */
interface Spec {
  group?: string;
  breakdown?: string;
  score?: Record<string, number>;
  /** What the score is multiplied by, each as 1 + value × weight; a breakdown's only. */
  multiply?: Record<string, number>;
  display_name?: string;
}

/** The editor's own row: the key is part of the value here, so a list can be reordered and renamed. */
interface Row {
  key: string;
  spec: Spec;
}

const IDENTIFIER = /^[A-Za-z0-9_]+$/;

function rowsOf(data: Record<string, unknown> | undefined): Row[] {
  const raw = (data ?? {}).favourites;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
  return Object.entries(raw as Record<string, Spec>).map(([key, spec]) => ({ key, spec: { ...spec } }));
}

export default function FavouritesEditor({
  serverRef,
  detail,
  types,
  onSaved,
}: {
  serverRef: string;
  detail: EntityTypeDetail;
  /** Every type of this server: the ones that keep a breakdown are the second way to decide a favourite. */
  types: EntityTypeSummary[];
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const rows = rowsOf(detail.data as Record<string, unknown>);

  return (
    <>
      <Card
        title={`Favourites (${rows.length})`}
        action={
          <Can permission="definitions.manage">
            <button type="button" className="button small" onClick={() => setEditing(true)}>
              {rows.length ? "Edit" : <><IconPlus /> Add one</>}
            </button>
          </Can>
        }
      >
        {rows.length === 0 ? (
          <Empty>
            Nothing here decides a favourite. A favourite is a block of a profile — “Favourite weapon: AK-47” —
            worked out from the stats of this type that are tagged as being <em>about</em> a weapon, a team or a
            map.
          </Empty>
        ) : (
          <ul className="favourite-specs">
            {rows.map((row) => (
              <li key={row.key}>
                <code>{row.key}</code>
                <span className="muted">
                  {row.spec.display_name ? `“${row.spec.display_name}” · ` : ""}
                  {row.spec.breakdown
                    ? `the ${row.spec.breakdown} breakdown`
                    : `the ${row.spec.group} group of its stats`}
                  {row.spec.score
                    ? ` · scored by ${Object.entries(row.spec.score)
                        .map(([key, weight]) => (weight === 1 ? key : `${key}×${weight}`))
                        .join(", ")}`
                    : ""}
                  {row.spec.multiply
                    ? ` · multiplied by ${Object.entries(row.spec.multiply)
                        .map(([key, weight]) => (weight === 1 ? key : `${key} (weight ${weight})`))
                        .join(" and ")}`
                    : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {editing && (
        <FavouritesDialog
          serverRef={serverRef}
          detail={detail}
          types={types}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            onSaved();
          }}
        />
      )}
    </>
  );
}

function FavouritesDialog({
  serverRef,
  detail,
  types,
  onClose,
  onSaved,
}: {
  serverRef: string;
  detail: EntityTypeDetail;
  types: EntityTypeSummary[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [rows, setRows] = useState<Row[]>(() => rowsOf(detail.data as Record<string, unknown>));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const groups = groupsOf(detail.stats);
  // a type that keeps a breakdown of this one's stats: the maps, in both CS:S packs
  const breakdowns = types.filter((type) => Boolean((type.data as { breakdown?: unknown })?.breakdown));
  // what a score may name: the breakdown's own two columns, and every stat of this type that adds up
  const scorable = detail.stats.filter((stat) => !stat.is_derived).map((stat) => stat.stat_key);

  function update(index: number, changes: Partial<Row>) {
    setRows((current) => current.map((row, at) => (at === index ? { ...row, ...changes } : row)));
  }

  function setSpec(index: number, changes: Partial<Spec>) {
    setRows((current) =>
      current.map((row, at) => (at === index ? { ...row, spec: { ...row.spec, ...changes } } : row)),
    );
  }

  function move(index: number, by: number) {
    setRows((current) => {
      const next = [...current];
      const to = index + by;
      if (to < 0 || to >= next.length) return current;
      [next[index], next[to]] = [next[to], next[index]];
      return next;
    });
  }

  const duplicate = rows.find((row, at) => rows.findIndex((other) => other.key === row.key) !== at)?.key;
  const invalid =
    duplicate ||
    (rows.some((row) => !IDENTIFIER.test(row.key)) && "A name is letters, digits and underscores.") ||
    (rows.some((row) => !row.spec.group && !row.spec.breakdown) && "Each favourite needs something to decide it.");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (invalid) return;
    const favourites: Record<string, Spec> = {};
    for (const row of rows) {
      const spec: Spec = {};
      if (row.spec.breakdown) spec.breakdown = row.spec.breakdown;
      else spec.group = row.spec.group;
      if (row.spec.display_name) spec.display_name = row.spec.display_name;
      // an empty score object is not "no score", it is a validation error: leave the key out entirely
      if (row.spec.score && Object.keys(row.spec.score).length) spec.score = row.spec.score;
      if (spec.breakdown && row.spec.multiply && Object.keys(row.spec.multiply).length) spec.multiply = row.spec.multiply;
      favourites[row.key] = spec;
    }
    // the whole `data` object with `favourites` replaced - and the key REMOVED when there are none, since an
    // empty object is refused (deliberately: a type with no favourites declares none, not an empty list)
    const data = { ...(detail.data as Record<string, unknown>) };
    if (rows.length) data.favourites = favourites;
    else delete data.favourites;

    setBusy(true);
    setError(null);
    try {
      await api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(detail.code)}`), { data });
      toast.success(
        rows.length ? `${rows.length} favourite(s) saved` : "Favourites removed",
        "A profile of this type draws them in this order from now on.",
      );
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  async function remove(index: number) {
    const confirmed = await confirm({
      title: `Remove “${rows[index].key}”?`,
      body: "Nothing that was counted is lost — a favourite is worked out from the stats on every read, so it comes back the moment it is declared again.",
      confirmLabel: "Remove it",
    });
    if (confirmed) setRows((current) => current.filter((_row, at) => at !== index));
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={`Favourites of ${detail.display_name}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="favourites-form" className="button" disabled={busy || Boolean(invalid)}>
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      {confirmDialog}
      <form id="favourites-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {invalid && typeof invalid === "string" && <div className="notice warn">{invalid}</div>}
        {duplicate && <div className="notice warn">Two favourites are both called “{duplicate}”.</div>}

        <p className="field-hint flush">
          Each one is a block of a profile. They are drawn in this order, so the one people ask about most
          belongs first.
          {groups.length === 0 && breakdowns.length === 0 && (
            <>
              {" "}
              <strong>This type has nothing to decide one from yet:</strong> tag some of its stats as being
              about another entity (a stat's “What it is about”), or give another type a breakdown of it.
            </>
          )}
        </p>

        {rows.map((row, index) => (
          <div className="panel" key={index}>
            <div className="panel-head">
              <div className="field-row flush">
                <Field label="Name" hint="An identifier. It is what a link to this favourite's own page uses.">
                  <input
                    className="input mono"
                    required
                    maxLength={64}
                    placeholder="weapon"
                    value={row.key}
                    onChange={(event) => update(index, { key: event.target.value })}
                  />
                </Field>
                <Field label="Shown as" hint="Optional. Empty reads as the group or the type it is about.">
                  <input
                    className="input"
                    maxLength={128}
                    placeholder="Favourite weapon"
                    value={row.spec.display_name ?? ""}
                    onChange={(event) => setSpec(index, { display_name: event.target.value || undefined })}
                  />
                </Field>
              </div>
              <div className="row nowrap">
                <button
                  type="button"
                  className="button quiet small"
                  aria-label={`Move ${row.key} up`}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="button quiet small"
                  aria-label={`Move ${row.key} down`}
                  disabled={index === rows.length - 1}
                  onClick={() => move(index, 1)}
                >
                  ↓
                </button>
                <button
                  type="button"
                  className="button quiet small"
                  aria-label={`Remove ${row.key}`}
                  onClick={() => void remove(index)}
                >
                  <IconTrash />
                </button>
              </div>
            </div>

            <Field
              label="Decided by"
              hint="A group of this type's own stats (the biggest total wins), or the breakdown another type keeps of them."
            >
              <select
                className="input"
                value={row.spec.breakdown ? `breakdown:${row.spec.breakdown}` : `group:${row.spec.group ?? ""}`}
                onChange={(event) => {
                  const [kind, name] = event.target.value.split(":");
                  // one or the other, never both: the daemon refuses an entry that names two sources
                  setSpec(index, {
                    group: kind === "group" ? name : undefined,
                    breakdown: kind === "breakdown" ? name : undefined,
                    score: undefined,                    // the keys a score may name are different for each
                    multiply: undefined,
                  });
                }}
              >
                <option value="group:">Pick what decides it…</option>
                {groups.map((group) => (
                  <option key={group} value={`group:${group}`}>
                    the “{group}” group of its stats
                  </option>
                ))}
                {breakdowns.map((type) => (
                  <option key={type.code} value={`breakdown:${type.code}`}>
                    the {type.display_name} breakdown ({type.code})
                  </option>
                ))}
              </select>
            </Field>

            <ScoreRows
              keys={row.spec.breakdown ? ["periods", "seconds", ...scorable] : scorable}
              isBreakdown={Boolean(row.spec.breakdown)}
              score={row.spec.score}
              onChange={(score) => setSpec(index, { score })}
            />
            {row.spec.breakdown && (
              <ScoreRows
                label="Multiply the score"
                hint="By how high each value named below is: nominations at 1 is × 2 for one, × 3 for three, × 4 for seven, and nothing for none. A lower weight counts them less."
                keys={["periods", "seconds", ...scorable]}
                isBreakdown
                score={row.spec.multiply}
                onChange={(multiply) => setSpec(index, { multiply })}
              />
            )}
          </div>
        ))}

        <div className="row">
          <button
            type="button"
            className="button ghost small"
            onClick={() =>
              setRows((current) => [
                ...current,
                { key: "", spec: { group: groups[0] ?? "", breakdown: undefined } },
              ])
            }
          >
            <IconPlus /> Add a favourite
          </button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * The optional `score`: which values count, and how much each is worth.
 *
 * Off is not "nothing counts" — it is the default, and the two defaults are different, which is why the hint
 * says which one applies. For a category group, every stat of the group counts with the weight its own
 * category gives it; for a breakdown, time played. The same rows say what a breakdown's score is multiplied by.
 */
function ScoreRows({
  label = "Score it myself",
  hint,
  keys,
  isBreakdown,
  score,
  onChange,
}: {
  label?: string;
  hint?: string;
  keys: string[];
  isBreakdown: boolean;
  score: Record<string, number> | undefined;
  onChange: (score: Record<string, number> | undefined) => void;
}) {
  const entries = Object.entries(score ?? {});
  const unused = keys.filter((key) => !(key in (score ?? {})));

  return (
    <div className="stack tight">
      <SwitchRow
        label={label}
        hint={
          hint ? hint : isBreakdown
            ? "Off, the favourite is the one played the longest. On, only the values named below count."
            : "Off, every stat of the group counts with the weight its own category gives it. On, only the stats named below count — which is how a favourite team becomes about time played rather than kills, without retagging a stat."
        }
        checked={score !== undefined}
        onChange={(on) => onChange(on ? { [keys[0] ?? "periods"]: 1 } : undefined)}
      />
      {score !== undefined && (
        <>
          {entries.map(([key, weight]) => (
            <div className="row nowrap" key={key}>
              <code className="score-key">{key}</code>
              <input
                className="input input-narrow"
                aria-label={`Weight of ${key}`}
                inputMode="decimal"
                value={String(weight)}
                onChange={(event) => {
                  const text = event.target.value.trim();
                  onChange({ ...score, [key]: text === "" ? 0 : Number(text) });
                }}
              />
              <button
                type="button"
                className="button quiet small"
                aria-label={`Stop counting ${key}`}
                onClick={() => {
                  const { [key]: _gone, ...rest } = score;
                  onChange(rest);
                }}
              >
                <IconTrash />
              </button>
            </div>
          ))}
          {unused.length > 0 && (
            <SearchPicker
              ariaLabel="Count another value"
              value=""
              placeholder="Count another…"
              onChange={(key) => key && onChange({ ...score, [key]: 1 })}
              options={unused.map((key) => ({ value: key, label: key }))}
            />
          )}
          {entries.length === 0 && (
            <p className="field-error">It has to count at least one value, or turn it off.</p>
          )}
        </>
      )}
    </div>
  );
}
