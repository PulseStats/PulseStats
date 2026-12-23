/**
 * Stat pauses: the periods no stat counts in.
 *
 * A pause names a period kind of the server (a round, a map, an event, a day, a week - whatever it counts in), and
 * optionally the entity its periods are about (the map period of ze_mako_reactor) and the dates they start in (a
 * specific day, a specific week: a day or a week is in the dates when it overlaps them). While a period it matches
 * is open, everything played is state only: no stat, no session seconds, no row in the event log. The periods
 * themselves go on opening and closing, so a pause on a map ends with that map.
 *
 * A pause can also have a condition, an expression read as a stat rule reads it (event.*, the roles, server.*): then
 * only the events it is true for are held, and the players' session seconds still count.
 *
 * The daemon is told in the same request: a pause on the map being played holds at once, and removing it counts
 * from then on (what it did not count is not counted back).
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { Page, PeriodTypeDefinition, StatPause, StatPauseList } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPause, IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Modal,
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
  condition: string;
}

const EMPTY: Draft = {
  name: "",
  period_kind: "",
  scope_target: "",
  from_date: "",
  to_date: "",
  is_active: true,
  condition: "",
};

/** Conditions to start from: what the event carries, who is in it, what the server is at. */
const CONDITION_EXAMPLES: { label: string; value: string }[] = [
  { label: "Knife kills", value: 'event.weapon == "knife"' },
  { label: "Fewer than 10 players", value: "server.players < 10" },
  { label: "One event only", value: 'event.name == "player_death"' },
];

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

function whenText(pause: StatPause): string {
  const { from_date: from, to_date: to } = pause;
  if (!from && !to) return "Forever";
  if (from && to) return from === to ? `On ${from}` : `${from} to ${to}`;
  return from ? `From ${from}` : `Until ${to}`;
}

export default function StatPausesPage() {
  const { serverRef = "" } = useParams();
  const pauses = useApi<StatPauseList>(serverPath(serverRef, "/stat-pauses"));
  const periods = useApi<Page<PeriodTypeDefinition>>(serverPath(serverRef, "/period-types"));

  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<StatPause | null>(null);
  const [open, setOpen] = useState(false);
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

  function startNew() {
    setEditing(null);
    setDraft(EMPTY);
    setMessage(null);
    setOpen(true);
  }

  function startEditing(pause: StatPause) {
    setEditing(pause);
    setMessage(null);
    setOpen(true);
    setDraft({
      name: pause.name,
      period_kind: pause.period_kind,
      scope_target: pause.scope_target ?? "",
      from_date: pause.from_date ?? "",
      to_date: pause.to_date ?? "",
      is_active: pause.is_active,
      condition: pause.condition ?? "",
    });
  }

  function stopEditing() {
    setOpen(false);
    setEditing(null);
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
      condition: from.condition.trim() || null,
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
        condition: pause.condition,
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

  const form = (
    <form onSubmit={submit} className="form-dialog">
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
      <div className="grid stat-pause-pair">
        <Field label="Period" hint="The kind of period nothing counts in." htmlFor="sp-kind">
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
            placeholder={scoped ? "e.g. ze_mako_reactor" : "—"}
            maxLength={255}
            disabled={!scoped}
          />
          <datalist id="sp-scopes">
            {(scopes.data?.items ?? []).map((scope) => (
              <option key={scope.target_name} value={scope.target_name} />
            ))}
          </datalist>
        </Field>
      </div>
      <Field
        label="Dates (UTC)"
        hint={
          (kind?.interval_days
            ? "A window is paused when it overlaps these days: one day of a week pauses that whole week."
            : "Only the periods that start on these days.") + " Both empty: forever."
        }
      >
        <div className="row stat-pause-dates">
          <input
            className="input input-narrow"
            type="date"
            aria-label="From"
            value={draft.from_date}
            onChange={(event) => set("from_date", event.target.value)}
          />
          <span className="muted">to</span>
          <input
            className="input input-narrow"
            type="date"
            aria-label="To"
            value={draft.to_date}
            onChange={(event) => set("to_date", event.target.value)}
          />
          <span className="row nowrap">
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
            <button
              type="button"
              className="button ghost small"
              disabled={!draft.from_date && !draft.to_date}
              onClick={() => setDraft((current) => ({ ...current, from_date: "", to_date: "" }))}
            >
              Forever
            </button>
          </span>
        </div>
        {!datesInOrder && <span className="field-error">The end is before the start.</span>}
      </Field>
      <Field
        label="Only when (optional)"
        hint="An expression read like a stat rule's: event.*, the event's roles (attacker, victim…), server.*, config.*. Only the events it is true for are held, and play time still counts. Empty: every event of the periods."
        htmlFor="sp-condition"
      >
        <textarea
          id="sp-condition"
          className="input mono"
          rows={2}
          maxLength={2000}
          spellCheck={false}
          value={draft.condition}
          onChange={(event) => set("condition", event.target.value)}
          placeholder='e.g. event.weapon == "knife"'
        />
        <div className="row stat-pause-examples">
          <span className="muted">Try:</span>
          {CONDITION_EXAMPLES.map((example) => (
            <button
              key={example.label}
              type="button"
              className="button ghost small"
              title={example.value}
              onClick={() => set("condition", example.value)}
            >
              {example.label}
            </button>
          ))}
        </div>
      </Field>
      <SwitchRow
        label="On"
        hint="Off keeps the pause and holds nothing."
        checked={draft.is_active}
        onChange={(checked) => set("is_active", checked)}
      />
      {message && (
        <div className="state error" role="alert">
          <span>{message}</span>
        </div>
      )}
      <div className="modal-foot form-dialog-foot">
        <button type="button" className="button ghost" onClick={stopEditing}>
          Cancel
        </button>
        <button type="submit" className="button" disabled={!valid}>
          {editing === null ? (
            <>
              <IconPlus /> Add the pause
            </>
          ) : (
            "Save"
          )}
        </button>
      </div>
    </form>
  );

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
        <button type="button" className="button" onClick={startNew}>
          <IconPlus /> Add a pause
        </button>
      </header>

      {pauses.error ? (
        <ErrorBox error={pauses.error} onRetry={pauses.reload} />
      ) : pauses.loading && !pauses.data ? (
        <Spinner />
      ) : (
        <>
          {holding && (
            <div className="notice warn" role="status">
              <IconPause /> <strong>Stats are paused now</strong> by "{holding.name}": the {holding.period_kind} period
              {holding.scope ? <> of <span className="mono">{holding.scope}</span></> : null} is open.
            </div>
          )}
          <Card title="Stat pauses" bodyClassName="flush">
            {items.length === 0 ? (
              <Empty>No stat pauses: every period counts.</Empty>
            ) : (
              <Table head={["Pause", "Periods", "When", "Only when", ""]}>
                {items.map((pause) => (
                  <tr key={pause.id} className={pause.is_active ? undefined : "muted-row"}>
                    <td>
                      <span className="cell-main">
                        <span className="truncate">{pause.name}</span>
                        {pause.in_effect && (
                          <Badge tone="warn">{pause.condition ? "period open" : "holding now"}</Badge>
                        )}
                        {!pause.is_active && <Badge>off</Badge>}
                        {pause.problem && <Badge tone="offline">never holds</Badge>}
                      </span>
                      {pause.problem && <span className="muted stat-pause-problem">{pause.problem}</span>}
                    </td>
                    <td>
                      <span className="stat-pause-which">
                        {pause.scope_target ? (
                          <>
                            {pause.period_name} <span className="muted">of</span>{" "}
                            <span className="mono truncate" title={pause.scope_target}>
                              {pause.scope_target}
                            </span>
                          </>
                        ) : (
                          <>Every {pause.period_name}</>
                        )}
                      </span>
                    </td>
                    <td className="muted stat-pause-when">{whenText(pause)}</td>
                    <td>
                      {pause.condition ? (
                        <code className="stat-pause-condition" title={pause.condition}>
                          {pause.condition}
                        </code>
                      ) : (
                        <span className="muted">Every event</span>
                      )}
                    </td>
                    <td className="shrink">
                      <div className="row nowrap">
                        <button type="button" className="button ghost small" onClick={() => startEditing(pause)}>
                          Edit
                        </button>
                        <button type="button" className="button ghost small" onClick={() => void toggle(pause)}>
                          {pause.is_active ? "Turn off" : "Turn on"}
                        </button>
                        <button
                          type="button"
                          className="button ghost small"
                          aria-label={`Delete ${pause.name}`}
                          title="Delete"
                          onClick={() => void remove(pause)}
                        >
                          <IconTrash />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
        </>
      )}
      <Modal
        open={open}
        title={editing === null ? "Add a stat pause" : `Edit "${editing.name}"`}
        onClose={stopEditing}
        wide
      >
        {form}
      </Modal>
      {confirmDialog}
    </>
  );
}
