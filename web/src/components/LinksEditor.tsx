/**
 * Which rankings an entity's page shows ("Most FN P90 kills" on the P90): `data.links` of a whole type, or of one
 * entity (the daemon's entity/links.py). Each is a block of the page's Overview and a tab of its own.
 *
 * Two places, one form:
 *
 * * **A type** (its page, beside the Favourites): every entity of it shows them. A stat key may say
 *   `{target_name}` - `kills_{target_name}` is `kills_p90` on the P90's page - or "every stat about it" takes all
 *   the stats a pack tagged as being about the entity the page is of, which is how one line covers every weapon.
 *   The pack's are kept apart (`pack_links`): saving here is the admin's choice, and **Back to the pack's** drops
 *   it; loading the pack again never undoes it.
 * * **One entity** (its own page, **Rankings**): shown before its type's. Saved here they are the panel's, and a
 *   pack loaded again leaves them alone; **Remove its own** hands them back to the pack.
 *
 * A map ranks its own players by what they did on it (its breakdown), which is the third choice of source on a type
 * that keeps one. Everything is checked by the daemon on save, and a bad entry comes back as its own message.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityLinkSummary, EntityTypeDetail, EntityTypeSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus, IconTrash } from "./icons";
import { Card, Can, Empty, Field, Modal, SwitchRow, errorText, useToast } from "./ui";

/** One link as `data.links` stores it. */
export interface LinkSpec {
  entity_type?: string;
  stat_key?: string;
  category?: string | boolean;
  display_name?: string;
  source?: "stat" | "breakdown";
  order?: "asc" | "desc";
  limit?: number;
}

/** A stored `links` value, or null when there is none (or it is not a list). */
export function readLinks(raw: unknown): LinkSpec[] | null {
  return Array.isArray(raw) ? (raw as LinkSpec[]).map((spec) => ({ ...spec })) : null;
}

/** "Most kills on {name} · players by kills (breakdown) · top 5". */
export function describeLink(spec: LinkSpec): string {
  const ranked = spec.source === "breakdown" ? "its players" : (spec.entity_type ?? "player");
  const by =
    spec.category !== undefined
      ? spec.category === true
        ? "every stat about it"
        : `every “${spec.category}” stat about it`
      : (spec.stat_key ?? "?");
  return [
    spec.display_name ? `“${spec.display_name}”` : null,
    `${ranked} by ${by}${spec.source === "breakdown" ? " on it" : ""}`,
    spec.order === "asc" ? "the least first" : null,
    spec.limit ? `${spec.limit} on the Overview` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The stat picker's "type a key" choice: a key the list does not hold, such as kills_{target_name}. */
const TYPED_KEY = "__typed_key__";

/** What a breakdown counts itself, beside the player stats that add up. */
const BREAKDOWN_COUNTS = [
  { stat_key: "periods", display_name: "Times played" },
  { stat_key: "seconds", display_name: "Time played" },
];

/** The type's card: its links, and the button that edits them. */
export default function LinksEditor({
  serverRef,
  detail,
  onSaved,
}: {
  serverRef: string;
  detail: EntityTypeDetail;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const data = (detail.data ?? {}) as Record<string, unknown>;
  const chosen = readLinks(data.links);
  const pack = readLinks(data.pack_links);
  const links = chosen ?? pack ?? [];
  const toast = useToast();

  return (
    <>
      <Card
        title={`Rankings on its pages (${links.length})`}
        action={
          <Can permission="definitions.manage">
            <button type="button" className="button small" onClick={() => setEditing(true)}>
              {links.length ? "Edit" : (
                <>
                  <IconPlus /> Add one
                </>
              )}
            </button>
          </Can>
        }
      >
        {links.length === 0 ? (
          <Empty>
            No ranking. A ranking is a block and a tab of every {detail.display_name.toLowerCase()} page — “Most FN P90
            kills” on the P90 — ranking players (or anything else) by a stat about that entity.
          </Empty>
        ) : (
          <>
            <ul className="favourite-specs">
              {links.map((spec, index) => (
                <li key={index}>
                  <span className="muted">{describeLink(spec)}</span>
                </li>
              ))}
            </ul>
            <p className="field-hint">{chosen ? "Chosen here, over the pack's." : "The pack's."}</p>
          </>
        )}
      </Card>
      {editing && (
        <LinksDialog
          serverRef={serverRef}
          title={`Rankings on every ${detail.display_name.toLowerCase()} page`}
          aboutType={detail.code}
          scope="type"
          keepsBreakdown={Boolean((data as { breakdown?: unknown }).breakdown)}
          initial={links}
          resetLabel={chosen ? "Back to the pack's" : undefined}
          onClose={() => setEditing(false)}
          onSave={async (next) => {
            await api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(detail.code)}`), { links: next });
            toast.success(next === null ? "Back to the pack's rankings" : "Rankings saved");
            setEditing(false);
            onSaved();
          }}
        />
      )}
    </>
  );
}

/**
 * The form itself, for a type or for one entity. `onSave(null)` is the reset: back to the pack's for a type, no
 * links of its own for an entity.
 */
export function LinksDialog({
  serverRef,
  title,
  aboutType,
  scope,
  keepsBreakdown,
  initial,
  inherited,
  resetLabel,
  onClose,
  onSave,
}: {
  serverRef: string;
  title: string;
  /** The type of the entity (or entities) whose pages show them: what "every stat about it" is about. */
  aboutType: string;
  scope: "type" | "entity";
  keepsBreakdown: boolean;
  initial: LinkSpec[];
  /** One entity's: the rankings its type gives every entity, each of which it may hide on its own page. */
  inherited?: (EntityLinkSummary & { hidden: boolean })[];
  /** The reset button's label, when there is something to reset. */
  resetLabel?: string;
  onClose: () => void;
  /** `hidden`: the keys of the inherited rankings it hides (only with `inherited`). */
  onSave: (links: LinkSpec[] | null, hidden?: string[]) => Promise<void>;
}) {
  const [rows, setRows] = useState<LinkSpec[]>(() => initial.map((spec) => ({ ...spec })));
  const [hidden, setHidden] = useState<string[]>(() =>
    (inherited ?? []).filter((link) => link.hidden).map((link) => link.key),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const types = useApi<{ items: EntityTypeSummary[] }>(serverPath(serverRef, "/entity-types"));

  function setRow(index: number, changes: Partial<LinkSpec>) {
    setRows((current) =>
      current.map((row, at) => {
        if (at !== index) return row;
        const next: LinkSpec = { ...row, ...changes };
        // an absent key is the default, and the daemon refuses a field it does not know or two sources at once
        for (const key of Object.keys(next) as (keyof LinkSpec)[]) {
          if (next[key] === undefined || next[key] === "") delete next[key];
        }
        return next;
      }),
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

  const invalid = rows.some((row) => row.stat_key === undefined && row.category === undefined)
    ? "Each ranking needs a stat, or “every stat about it”."
    : null;

  async function save(links: LinkSpec[] | null) {
    setBusy(true);
    setError(null);
    try {
      await onSave(links, inherited ? hidden : undefined);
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
      title={title}
      footer={
        <>
          {resetLabel && (
            <button type="button" className="button ghost" onClick={() => void save(null)} disabled={busy}>
              {resetLabel}
            </button>
          )}
          <span className="spacer" />
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || Boolean(invalid)}
            onClick={() => void save(rows)}
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <div className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {invalid && <div className="notice warn">{invalid}</div>}
        <p className="field-hint flush">
          Each one is a block of the page's Overview and a tab of its own, in this order.
          {scope === "type"
            ? " Every entity of the type shows them; one entity can add its own from its page."
            : " They come before the ones every entity of its type shows; the same ranking is shown once."}
        </p>
        {inherited && (
          <div className="panel">
            <strong>From its type</strong>
            <p className="field-hint flush">
              Every entity of its type shows these. Switch one off to take it off this page only.
            </p>
            {inherited.length === 0 ? (
              <p className="muted">Its type gives it no ranking.</p>
            ) : (
              inherited.map((link) => (
                <SwitchRow
                  key={link.key}
                  label={link.display_name}
                  hint={`${link.entity_type_display_name} by ${link.stat.display_name}${link.source === "breakdown" ? " on it" : ""}`}
                  checked={!hidden.includes(link.key)}
                  onChange={(on) =>
                    setHidden((current) =>
                      on ? current.filter((key) => key !== link.key) : [...current, link.key],
                    )
                  }
                />
              ))
            )}
          </div>
        )}
        {inherited && <strong>Its own</strong>}
        {rows.map((row, index) => (
          <LinkRow
            key={index}
            serverRef={serverRef}
            row={row}
            index={index}
            count={rows.length}
            scope={scope}
            aboutType={aboutType}
            keepsBreakdown={keepsBreakdown}
            types={types.data?.items ?? []}
            onChange={(changes) => setRow(index, changes)}
            onMove={(by) => move(index, by)}
            onRemove={() => setRows((current) => current.filter((_row, at) => at !== index))}
          />
        ))}
        <div className="row">
          <button
            type="button"
            className="button ghost small"
            onClick={() => setRows((current) => [...current, { entity_type: "player", stat_key: "" }])}
          >
            <IconPlus /> Add a ranking
          </button>
        </div>
      </div>
    </Modal>
  );
}

function LinkRow({
  serverRef,
  row,
  index,
  count,
  scope,
  aboutType,
  keepsBreakdown,
  types,
  onChange,
  onMove,
  onRemove,
}: {
  serverRef: string;
  row: LinkSpec;
  index: number;
  count: number;
  scope: "type" | "entity";
  aboutType: string;
  keepsBreakdown: boolean;
  types: EntityTypeSummary[];
  onChange: (changes: Partial<LinkSpec>) => void;
  onMove: (by: number) => void;
  onRemove: () => void;
}) {
  const breakdown = row.source === "breakdown";
  const ranked = breakdown ? "player" : (row.entity_type ?? "player");
  const detail = useApi<EntityTypeDetail>(serverPath(serverRef, `/entity-types/${encodeURIComponent(ranked)}`));
  const stats = detail.data?.stats ?? [];
  const numeric = stats.filter((stat) => ["int", "float", "duration", "time"].includes(stat.type));
  // a breakdown keeps what adds up over a period, never a derived stat (it is computed per map, not stored)
  const choices = breakdown
    ? [...BREAKDOWN_COUNTS, ...numeric.filter((stat) => !stat.is_derived && stat.type !== "time")]
    : numeric;
  const groups = [
    ...new Set(
      stats
        .filter((stat) => stat.category && stat.category.entity_type === aboutType)
        .map((stat) => stat.category!.group),
    ),
  ];
  const byCategory = row.category !== undefined;
  const listId = `link-stats-${index}`;
  // the stat is picked from the list by its name; a key it does not hold (kills_{target_name}, one stat per
  // entity) is typed - which is where a key that is not one of the list's opens too, once the list has loaded
  const sorted = [...choices].sort((left, right) => left.display_name.localeCompare(right.display_name));
  const known = sorted.some((stat) => stat.stat_key === row.stat_key);
  const [typing, setTyping] = useState(false);
  const typed = typing || (Boolean(row.stat_key) && !known && detail.data !== undefined);

  return (
    <div className="panel">
      <div className="panel-head">
        <div className="field-row flush">
          <Field label="Title" hint="Optional. {name} is the entity's name, {stat} the stat's. Empty: “Most <stat>”.">
            <input
              className="input"
              maxLength={128}
              placeholder="Most <stat>"
              value={row.display_name ?? ""}
              onChange={(event) => onChange({ display_name: event.target.value || undefined })}
            />
          </Field>
          <Field label="Source">
            <select
              className="input"
              value={breakdown ? "breakdown" : "stat"}
              onChange={(event) =>
                onChange(
                  event.target.value === "breakdown"
                    ? { source: "breakdown", entity_type: "player", category: undefined, stat_key: "periods" }
                    : { source: undefined, stat_key: "" },
                )
              }
            >
              <option value="stat">A ranking by a stat</option>
              {(keepsBreakdown || breakdown) && <option value="breakdown">Its players, by what they did on it</option>}
            </select>
          </Field>
        </div>
        <div className="row nowrap">
          <button
            type="button"
            className="button quiet small"
            aria-label="Move up"
            disabled={index === 0}
            onClick={() => onMove(-1)}
          >
            ↑
          </button>
          <button
            type="button"
            className="button quiet small"
            aria-label="Move down"
            disabled={index === count - 1}
            onClick={() => onMove(1)}
          >
            ↓
          </button>
          <button type="button" className="button quiet small" aria-label="Remove" onClick={onRemove}>
            <IconTrash />
          </button>
        </div>
      </div>

      <div className="field-row">
        {!breakdown && (
          <Field label="Ranks">
            <select
              className="input"
              value={ranked}
              onChange={(event) => onChange({ entity_type: event.target.value, category: undefined, stat_key: "" })}
            >
              {types.length === 0 && <option value={ranked}>{ranked}</option>}
              {types.map((type) => (
                <option key={type.code} value={type.code}>
                  {type.display_name} ({type.code})
                </option>
              ))}
            </select>
          </Field>
        )}
        {!breakdown && (
          <Field label="By">
            <select
              className="input"
              value={byCategory ? "category" : "stat"}
              onChange={(event) =>
                onChange(
                  event.target.value === "category"
                    ? { category: groups[0] ?? true, stat_key: undefined }
                    : { category: undefined, stat_key: "" },
                )
              }
            >
              <option value="stat">One stat</option>
              <option value="category">Every stat about it (each its own ranking)</option>
            </select>
          </Field>
        )}
      </div>

      {byCategory ? (
        <Field
          label="Which of them"
          hint={`The stats of ${ranked} a pack tagged as being about a ${aboutType} (a stat's “What it is about”).`}
        >
          <select
            className="input"
            value={row.category === true ? "*" : String(row.category)}
            onChange={(event) => onChange({ category: event.target.value === "*" ? true : event.target.value })}
          >
            <option value="*">Every group</option>
            {groups.map((group) => (
              <option key={group} value={group}>
                the “{group}” group
              </option>
            ))}
            {typeof row.category === "string" && !groups.includes(row.category) && (
              <option value={row.category}>the “{row.category}” group</option>
            )}
          </select>
        </Field>
      ) : (
        <Field
          label={breakdown ? "Column" : "Stat"}
          hint={
            breakdown
              ? "Times played, time played, or a player stat the periods keep, counted on this entity."
              : scope === "type"
                ? "Pick it by its name, or type a key: {target_name} stands for each entity, kills_{target_name} is kills_p90 on the P90."
                : "Pick it by its name, or type its key."
          }
        >
          <select
            className="input"
            aria-label={breakdown ? "Column" : "Stat"}
            value={typed ? TYPED_KEY : (row.stat_key ?? "")}
            onChange={(event) => {
              if (event.target.value === TYPED_KEY) {
                setTyping(true);
                return;
              }
              setTyping(false);
              onChange({ stat_key: event.target.value });
            }}
          >
            <option value="" disabled>
              {detail.loading && !detail.data ? "Loading the stats…" : "Pick a stat…"}
            </option>
            {sorted.map((stat) => (
              <option key={stat.stat_key} value={stat.stat_key}>
                {stat.display_name} ({stat.stat_key})
              </option>
            ))}
            <option value={TYPED_KEY}>
              {scope === "type" && !breakdown ? "Type a key (kills_{target_name}…)" : "Type a key…"}
            </option>
          </select>
          {typed && (
            <>
              <input
                className="input mono"
                list={listId}
                required
                maxLength={64}
                aria-label="Stat key"
                placeholder={breakdown ? "kills" : scope === "type" ? "kills_{target_name}" : "kills_p90"}
                value={row.stat_key ?? ""}
                onChange={(event) => onChange({ stat_key: event.target.value })}
              />
              <datalist id={listId}>
                {choices.map((stat) => (
                  <option key={stat.stat_key} value={stat.stat_key}>
                    {stat.display_name}
                  </option>
                ))}
              </datalist>
            </>
          )}
        </Field>
      )}

      <div className="field-row">
        <Field label="Order">
          <select
            className="input"
            value={row.order ?? "desc"}
            onChange={(event) => onChange({ order: event.target.value === "asc" ? "asc" : undefined })}
          >
            <option value="desc">The most first</option>
            <option value="asc">The least first</option>
          </select>
        </Field>
        <Field label="Rows on the Overview" hint="1 to 25. Its tab shows everybody.">
          <input
            className="input input-narrow"
            type="number"
            min={1}
            max={25}
            placeholder="5"
            value={row.limit ?? ""}
            onChange={(event) =>
              onChange({ limit: event.target.value === "" ? undefined : Number(event.target.value) })
            }
          />
        </Field>
      </div>
    </div>
  );
}
