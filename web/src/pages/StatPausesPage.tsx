/**
 * Stat pauses: the periods no stat counts in.
 *
 * A pause names a period kind of the server (a round, a map, an event, a day, a week - whatever it counts in), and
 * optionally the entity its periods are about (the map period of ze_mako_reactor) and the dates they start in (a
 * specific day, a specific week: a day or a week is in the dates when it overlaps them). While a period it matches
 * is open, everything played is state only: no stat, no session seconds, no row in the event log. The periods
 * themselves go on opening and closing, so a pause on a map ends with that map.
 *
 * The daemon is told in the same request: a pause on the map being played holds at once, and removing it counts
 * from then on (what it did not count is not counted back).
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { Page, PeriodTypeDefinition, StatPause, StatPauseList } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Spinner,
  SwitchRow,
  Table,
  errorText,
  useConfirm,
  useToast,
} from "../components/ui";

interface Draft {
  name: string;
  period_kind: string;
  scope_target: string;
  from_date: string;
  to_date: string;
  is_active: boolean;
}

const EMPTY: Draft = { name: "", period_kind: "", scope_target: "", from_date: "", to_date: "", is_active: true };

/** Today in UTC, as the date inputs want it: the periods' days are UTC days. */
function todayUtc(): string {
  return new Date().toISOString().slice(0, 10);
}

/** The Monday and Sunday (UTC) of the week a day is in. */
function weekOf(day: string): [string, string] {
  const date = new Date(`${day}T00:00:00Z`);
  const monday = new Date(date);
  monday.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
  const sunday = new Date(monday);
  sunday.setUTCDate(monday.getUTCDate() + 6);
  return [monday.toISOString().slice(0, 10), sunday.toISOString().slice(0, 10)];
}

/** What the row says about which periods it pauses. */
function whichText(pause: StatPause): string {
  const what = pause.scope_target ? `${pause.period_name} of ${pause.scope_target}` : `Every ${pause.period_name}`;
  return what;
}

function whenText(pause: StatPause): string {
  const { from_date: from, to_date: to } = pause;
  if (!from && !to) return "Any time";
  if (from && to) return from === to ? `On ${from}` : `${from} to ${to}`;
  return from ? `From ${from}` : `Until ${to}`;
}

export default function StatPausesPage() {
  const { serverRef = "" } = useParams();
  const pauses = useApi<StatPauseList>(serverPath(serverRef, "/stat-pauses"));
  const periods = useApi<Page<PeriodTypeDefinition>>(serverPath(serverRef, "/period-types"));

  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<StatPause | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const items = pauses.data?.items ?? [];
  const kinds = periods.data?.items ?? [];
  const kind = kinds.find((one) => one.kind === draft.period_kind);
  const scoped = Boolean(kind?.scope_role);
  // the entities the kind's periods were about (the maps played), to pick one rather than type it
  const scopes = useApi<{ items: { target_name: string; periods: number }[] }>(
    scoped ? serverPath(serverRef, "/periods/scopes") : null,
    scoped ? { kind: draft.period_kind, limit: 500 } : undefined,
  );

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  const datesInOrder = !draft.from_date || !draft.to_date || draft.from_date <= draft.to_date;
  const valid = Boolean(draft.name.trim()) && Boolean(draft.period_kind) && datesInOrder;

  function startEditing(pause: StatPause) {
    setEditing(pause);
    setMessage(null);
    setDraft({
      name: pause.name,
      period_kind: pause.period_kind,
      scope_target: pause.scope_target ?? "",
      from_date: pause.from_date ?? "",
      to_date: pause.to_date ?? "",
      is_active: pause.is_active,
    });
  }

  function stopEditing() {
    setEditing(null);
    setDraft(EMPTY);
    setMessage(null);
  }

  function body(from: Draft): Record<string, unknown> {
    return {
      name: from.name.trim(),
      period_kind: from.period_kind,
      scope_target: scoped && from.scope_target.trim() ? from.scope_target.trim() : null,
      from_date: from.from_date || null,
      to_date: from.to_date || null,
      is_active: from.is_active,
    };
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) return;
    setMessage(null);
    try {
      if (editing === null) {
        await api.post(serverPath(serverRef, "/stat-pauses"), body(draft));
        toast.success(`Stat pause "${draft.name.trim()}" added`);
      } else {
        await api.put(serverPath(serverRef, `/stat-pauses/${editing.id}`), body(draft));
        toast.success(`Stat pause "${draft.name.trim()}" saved`);
      }
      stopEditing();
      pauses.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function toggle(pause: StatPause) {
    try {
      await api.put(serverPath(serverRef, `/stat-pauses/${pause.id}`), {
        name: pause.name,
        period_kind: pause.period_kind,
        scope_target: pause.scope_target,
        from_date: pause.from_date,
        to_date: pause.to_date,
        is_active: !pause.is_active,
      });
      pauses.reload();
    } catch (caught) {
      toast.failure(`Could not change "${pause.name}"`, caught);
    }
  }

  async function remove(pause: StatPause) {
    const confirmed = await confirm({
      title: `Delete "${pause.name}"?`,
      body: (
        <>
          <p>
            {pause.in_effect
              ? "It is holding the stats right now: they count again from the moment it is deleted."
              : "The periods it matches count stats again."}{" "}
            What it did not count is not counted back.
          </p>
          <p className="muted">To keep it for later, turn it off instead.</p>
        </>
      ),
      confirmLabel: "Delete the pause",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/stat-pauses/${pause.id}`));
      toast.success(`Stat pause "${pause.name}" deleted`);
      if (editing?.id === pause.id) stopEditing();
      pauses.reload();
    } catch (caught) {
      toast.failure(`Could not delete "${pause.name}"`, caught);
    }
  }

  const holding = pauses.data?.holding ?? null;
  const today = todayUtc();

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Stat pauses</h1>
          <p>
            Pick periods in which nothing counts: a map period of one map, a specific day, a specific week, a round,
            or any other period this server counts in. The periods still open and close; only the stats stop.
          </p>
        </div>
      </header>

      {pauses.error ? (
        <ErrorBox error={pauses.error} onRetry={pauses.reload} />
      ) : pauses.loading && !pauses.data ? (
        <Spinner />
      ) : (
        <>
          {holding && (
            <p className="spaced">
              <Badge tone="warn">Stats paused now</Badge>{" "}
              by "{holding.name}": the {holding.period_kind} period
              {holding.scope ? ` of ${holding.scope}` : ""} is open.
            </p>
          )}
          <Card title="Stat pauses" bodyClassName="flush" className="spaced">
            {items.length === 0 ? (
              <Empty>No stat pauses: every period counts. Add one below.</Empty>
            ) : (
              <Table head={["Pause", "Periods", "When", ""]}>
                {items.map((pause) => (
                  <tr key={pause.id} className={pause.is_active ? undefined : "muted-row"}>
                    <td>
                      <span className="cell-main">
                        <span className="truncate">{pause.name}</span>
                        {pause.in_effect && <Badge tone="warn">holding now</Badge>}
                        {!pause.is_active && <Badge>off</Badge>}
                        {pause.problem && <Badge tone="offline">never holds</Badge>}
                      </span>
                      {pause.problem && <span className="muted">{pause.problem}</span>}
                    </td>
                    <td>{whichText(pause)}</td>
                    <td className="muted">{whenText(pause)}</td>
                    <td className="shrink">
                      <div className="row">
                        <button type="button" className="button ghost small" onClick={() => startEditing(pause)}>
                          Edit
                        </button>
                        <button type="button" className="button ghost small" onClick={() => void toggle(pause)}>
                          {pause.is_active ? "Turn off" : "Turn on"}
                        </button>
                        <button type="button" className="button ghost small" onClick={() => void remove(pause)}>
                          <IconTrash /> Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>

          <Card
            title={editing === null ? "Add a stat pause" : `Edit "${editing.name}"`}
            action={
              editing !== null && (
                <button type="button" className="button ghost small" onClick={stopEditing}>
                  Cancel
                </button>
              )
            }
          >
            <form onSubmit={submit}>
              <div className="grid">
                <Field label="Name" hint="Yours, to tell them apart." htmlFor="sp-name">
                  <input
                    className="input"
                    id="sp-name"
                    value={draft.name}
                    onChange={(event) => set("name", event.target.value)}
                    placeholder="e.g. Mako event night"
                    maxLength={64}
                    required
                  />
                </Field>
                <Field
                  label="Period"
                  hint="The kind of period nothing counts in. Any period type of this server."
                  htmlFor="sp-kind"
                >
                  <select
                    id="sp-kind"
                    className="input"
                    value={draft.period_kind}
                    onChange={(event) => set("period_kind", event.target.value)}
                    required
                  >
                    <option value="">Choose a period…</option>
                    {kinds.map((one) => (
                      <option key={one.kind} value={one.kind}>
                        {one.display_name}
                        {one.interval_days ? ` (every ${one.interval_days === 1 ? "day" : `${one.interval_days} days`})` : ""}
                        {one.scope_role ? ` (about a ${one.scope_role})` : ""}
                      </option>
                    ))}
                    {draft.period_kind && !kind && <option value={draft.period_kind}>{draft.period_kind} (deleted)</option>}
                  </select>
                </Field>
                <Field
                  label="Entity"
                  hint={
                    scoped
                      ? `Only the ${kind?.display_name ?? ""} periods about this ${kind?.scope_role}. Empty: every one.`
                      : draft.period_kind
                        ? "These periods are about no entity: every one of them is paused."
                        : "Choose a period first."
                  }
                  htmlFor="sp-scope"
                >
                  <input
                    className="input mono"
                    id="sp-scope"
                    list="sp-scopes"
                    value={scoped ? draft.scope_target : ""}
                    onChange={(event) => set("scope_target", event.target.value)}
                    placeholder={scoped ? "e.g. ze_mako_reactor" : ""}
                    maxLength={255}
                    disabled={!scoped}
                  />
                  <datalist id="sp-scopes">
                    {(scopes.data?.items ?? []).map((scope) => (
                      <option key={scope.target_name} value={scope.target_name} />
                    ))}
                  </datalist>
                </Field>
                <Field
                  label="Dates (UTC)"
                  hint={
                    kind?.interval_days
                      ? "A window is paused when it overlaps these days: one day of a week pauses that whole week. Empty: always."
                      : "Only the periods that start on these days. Empty: always."
                  }
                >
                  <div className="row">
                    <label className="row nowrap muted">
                      from
                      <input
                        className="input input-narrow"
                        type="date"
                        aria-label="From"
                        value={draft.from_date}
                        onChange={(event) => set("from_date", event.target.value)}
                      />
                    </label>
                    <label className="row nowrap muted">
                      to
                      <input
                        className="input input-narrow"
                        type="date"
                        aria-label="To"
                        value={draft.to_date}
                        onChange={(event) => set("to_date", event.target.value)}
                      />
                    </label>
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => setDraft((current) => ({ ...current, from_date: today, to_date: today }))}
                    >
                      Today
                    </button>
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => {
                        const [monday, sunday] = weekOf(today);
                        setDraft((current) => ({ ...current, from_date: monday, to_date: sunday }));
                      }}
                    >
                      This week
                    </button>
                    {(draft.from_date || draft.to_date) && (
                      <button
                        type="button"
                        className="button ghost small"
                        onClick={() => setDraft((current) => ({ ...current, from_date: "", to_date: "" }))}
                      >
                        Any time
                      </button>
                    )}
                  </div>
                  {!datesInOrder && <span className="field-error">The end is before the start.</span>}
                </Field>
                <SwitchRow
                  label="On"
                  hint="Off keeps the pause and holds nothing."
                  checked={draft.is_active}
                  onChange={(checked) => set("is_active", checked)}
                />
              </div>

              {message && <p className="field-error">{message}</p>}
              <div className="row">
                <button type="submit" className="button" disabled={!valid}>
                  {editing === null ? (
                    <>
                      <IconPlus /> Add it
                    </>
                  ) : (
                    "Save"
                  )}
                </button>
              </div>
            </form>
          </Card>
        </>
      )}
      {confirmDialog}
    </>
  );
}
