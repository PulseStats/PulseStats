/**
 * Countdowns (`pulsestats_countdowns`): what a server is counting down to, and who gets to see it (#232).
 *
 * The deadline is never stored. A countdown POINTS at something that already has one — a schedule's next run,
 * the end of the open period of a kind, or a date somebody typed — and the API resolves it on every read, which
 * is why this page can show a live clock next to a row nobody has touched for a month and have it be right.
 *
 * Three sources, three fields, and only the one that matters is in the form at a time: a "schedule" countdown
 * with a date in it would be a date nothing reads, and a field nothing reads is a field somebody will believe.
 *
 * The one destructive thing here is deleting, and that deletes a reading — never the schedule, the period or the
 * entity it was reading — so it confirms and says so instead of warning about data loss there is none of.
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { Countdown, CountdownSource, EntityTypeSummary, Page, PeriodTypeDefinition, Schedule } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { CountdownCard, CountdownClock, countdownSubtitle } from "../components/Countdowns";
import { IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  Modal,
  Spinner,
  SwitchRow,
  Table,
  Tabs,
  errorText,
  formatDate,
  useConfirm,
  useToast,
} from "../components/ui";

/** The form's own shape. Dates are `datetime-local` strings, which is the only place a local time exists. */
interface Draft {
  name: string;
  title: string;
  description: string;
  source: CountdownSource;
  schedule_id: string;
  period_kind: string;
  ends_at: string;
  repeat_hours: string;
  entity_type: string;
  target_name: string;
  show_on_overview: boolean;
}

const EMPTY: Draft = {
  name: "",
  title: "",
  description: "",
  source: "manual",
  schedule_id: "",
  period_kind: "",
  ends_at: "",
  repeat_hours: "",
  entity_type: "",
  target_name: "",
  show_on_overview: true,
};

const SOURCE_LABELS: { value: CountdownSource; label: string }[] = [
  { value: "manual", label: "A date" },
  { value: "schedule", label: "A schedule" },
  { value: "period", label: "A period" },
];

/**
 * A `datetime-local` value as the API wants it: an instant, with the offset the browser is in.
 *
 * The input gives "2026-11-27T20:00" and means it in the reader's own timezone. The API stores UTC, so the
 * conversion has to happen somewhere, and the only place that knows which timezone was meant is here.
 */
function toInstant(local: string): string | null {
  if (!local) return null;
  const parsed = new Date(local);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}

/** The other direction: a stored UTC instant in the box as the local wall clock it corresponds to. */
function toLocalInput(instant: string | null): string {
  if (!instant) return "";
  const parsed = new Date(instant);
  if (Number.isNaN(parsed.getTime())) return "";
  const pad = (value: number) => String(value).padStart(2, "0");
  return (
    `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}` +
    `T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`
  );
}

/** What a draft sends. Only the field its source reads is filled in; the rest go as null so a switch clears them. */
function bodyOf(draft: Draft) {
  return {
    name: draft.name.trim(),
    title: draft.title.trim(),
    description: draft.description.trim() || null,
    source: draft.source,
    schedule_id: draft.source === "schedule" && draft.schedule_id ? Number(draft.schedule_id) : null,
    period_kind: draft.source === "period" && draft.period_kind ? draft.period_kind : null,
    ends_at: draft.source === "manual" ? toInstant(draft.ends_at) : null,
    repeat_hours: draft.source === "manual" && draft.repeat_hours ? Number(draft.repeat_hours) : null,
    entity_type: draft.entity_type && draft.target_name.trim() ? draft.entity_type : null,
    target_name: draft.entity_type && draft.target_name.trim() ? draft.target_name.trim() : null,
    show_on_overview: draft.show_on_overview,
  };
}

/**
 * The countdown the form describes, as the card will draw it - before it is saved. A date counts down from now; a
 * schedule to its next run (its last run plus its interval); a period by what kind it is (a window of days, or one
 * that ends on a game event and counts up). What it is about is named as typed.
 */
function previewOf(
  draft: Draft,
  schedules: Schedule[],
  periods: PeriodTypeDefinition[],
  types: EntityTypeSummary[],
): Countdown {
  const now = Date.now();
  let endsAt: number | null = null;
  let state: Countdown["state"] = "unknown";
  let sourceName: string | null = null;
  if (draft.source === "manual" && draft.ends_at) {
    const at = new Date(draft.ends_at).getTime();
    if (!Number.isNaN(at)) {
      endsAt = at;
      const every = Number(draft.repeat_hours) * 3600_000;
      if (every > 0) while (endsAt <= now) endsAt += every;
      state = endsAt > now ? "counting" : "ended";
    }
  } else if (draft.source === "schedule") {
    const schedule = schedules.find((one) => String(one.id) === draft.schedule_id);
    if (schedule) {
      sourceName = schedule.name;
      const every = schedule.interval_hours * 3600_000;
      endsAt = (schedule.last_run_at ? new Date(schedule.last_run_at).getTime() : now) + every;
      while (endsAt <= now) endsAt += every;
      state = "counting";
    }
  } else if (draft.source === "period") {
    const kind = periods.find((one) => one.kind === draft.period_kind);
    if (kind) {
      sourceName = kind.display_name;
      state = "open";
    }
  }
  const type = types.find((one) => one.code === draft.entity_type);
  return {
    id: 0,
    name: draft.name,
    title: draft.title || "Its title",
    description: draft.description || null,
    source: draft.source,
    source_name: sourceName,
    schedule_id: draft.schedule_id ? Number(draft.schedule_id) : null,
    period_kind: draft.period_kind || null,
    period_id: null,
    repeat_hours: draft.repeat_hours ? Number(draft.repeat_hours) : null,
    entity_type: draft.entity_type || null,
    target_name: draft.target_name || null,
    target:
      type && draft.target_name.trim()
        ? {
            type: type.code,
            type_display_name: type.display_name,
            target_name: draft.target_name.trim(),
            name: draft.target_name.trim(),
            image: null,
            image_fit: "contain",
          }
        : null,
    show_on_overview: draft.show_on_overview,
    is_active: true,
    created_at: null,
    set_for: null,
    ends_at: endsAt === null ? null : new Date(endsAt).toISOString(),
    started_at: null,
    seconds_left: endsAt === null ? null : Math.round((endsAt - now) / 1000),
    state,
  };
}

export default function CountdownsPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  // the clocks come from the API, so the page polls: a countdown nobody refreshes is a countdown that lies
  const countdowns = useApi<{ items: Countdown[] }>(serverPath(serverRef, "/countdowns"), undefined, {
    refreshMs: 30000,
  });
  // only the form needs these, and each needs a permission of its own: a countdowns manager who cannot read
  // schedules must not poll a 403 to populate a dropdown they will not be offered
  const editor = can("countdowns.manage");
  const schedules = useApi<{ items: Schedule[] }>(
    editor && can("schedules.view") ? serverPath(serverRef, "/schedules") : null,
  );
  const periods = useApi<Page<PeriodTypeDefinition>>(
    editor && can("periods.view") ? serverPath(serverRef, "/period-types") : null,
  );
  const types = useApi<{ items: EntityTypeSummary[] }>(
    editor && can("definitions.view") ? serverPath(serverRef, "/entity-types") : null,
  );

  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<number | null>(null);
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const items = countdowns.data?.items ?? [];
  const scheduleItems = schedules.data?.items ?? [];
  const periodItems = periods.data?.items ?? [];
  const typeItems = types.data?.items ?? [];

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  const sourceReady =
    (draft.source === "manual" && Boolean(draft.ends_at)) ||
    (draft.source === "schedule" && Boolean(draft.schedule_id)) ||
    (draft.source === "period" && Boolean(draft.period_kind));
  // entity_type and target_name name one entity together: the API refuses half of one, so the form does too
  const entityReady = Boolean(draft.entity_type) === Boolean(draft.target_name.trim());
  const valid = Boolean(draft.name.trim()) && Boolean(draft.title.trim()) && sourceReady && entityReady;

  function startNew() {
    setEditing(null);
    setDraft(EMPTY);
    setMessage(null);
    setOpen(true);
  }

  function startEditing(countdown: Countdown) {
    setOpen(true);
    setEditing(countdown.id);
    setMessage(null);
    setDraft({
      name: countdown.name,
      title: countdown.title,
      description: countdown.description ?? "",
      source: countdown.source,
      schedule_id: countdown.schedule_id ? String(countdown.schedule_id) : "",
      period_kind: countdown.period_kind ?? "",
      // `set_for`, not `ends_at`: the form edits the date that was typed, not the occurrence being waited for
      ends_at: toLocalInput(countdown.set_for),
      repeat_hours: countdown.repeat_hours ? String(countdown.repeat_hours) : "",
      entity_type: countdown.entity_type ?? "",
      target_name: countdown.target_name ?? "",
      show_on_overview: countdown.show_on_overview,
    });
  }

  function stopEditing() {
    setOpen(false);
    setEditing(null);
    setDraft(EMPTY);
    setMessage(null);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) return;
    setMessage(null);
    const body = bodyOf(draft);
    try {
      if (editing === null) {
        await api.post(serverPath(serverRef, "/countdowns"), body);
        toast.success(`Countdown "${body.title}" created`);
      } else {
        await api.patch(serverPath(serverRef, `/countdowns/${editing}`), body);
        toast.success(`Countdown "${body.title}" saved`);
      }
      stopEditing();
      countdowns.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function toggle(countdown: Countdown, field: "is_active" | "show_on_overview") {
    try {
      await api.patch(serverPath(serverRef, `/countdowns/${countdown.id}`), {
        [field]: !countdown[field],
      });
      countdowns.reload();
    } catch (caught) {
      toast.failure(`Could not change "${countdown.title}"`, caught);
    }
  }

  async function remove(countdown: Countdown) {
    const confirmed = await confirm({
      title: `Delete "${countdown.title}"?`,
      body: (
        <>
          <p>The countdown goes. {countdownSubtitle(countdown)} — whatever it was reading stays exactly as it is.</p>
          <p className="muted">To take it off the overview without deleting it, turn "Show on the overview" off.</p>
        </>
      ),
      confirmLabel: "Delete the countdown",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/countdowns/${countdown.id}`));
      toast.success(`Countdown "${countdown.title}" deleted`);
      if (editing === countdown.id) stopEditing();
      countdowns.reload();
    } catch (caught) {
      toast.failure(`Could not delete "${countdown.title}"`, caught);
    }
  }

  const shown = items.filter((item) => item.is_active && item.show_on_overview);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Countdowns</h1>
          <p>
            What this server is counting down to. {shown.length} of {items.length} appear on its overview.
          </p>
        </div>
        <Can permission="countdowns.manage">
          <button type="button" className="button" onClick={startNew}>
            <IconPlus /> New countdown
          </button>
        </Can>
      </header>

      {countdowns.error ? (
        <ErrorBox error={countdowns.error} onRetry={countdowns.reload} />
      ) : countdowns.loading && !countdowns.data ? (
        <Spinner />
      ) : (
        <>
          {/* exactly what a reader will see, before anybody has to open the overview to find out */}
          {shown.length > 0 && (
            <Card title="On the overview" className="spaced">
              <div className="countdown-row">
                {shown.map((countdown) => (
                  <CountdownCard key={countdown.id} countdown={countdown} serverRef={serverRef} />
                ))}
              </div>
            </Card>
          )}

          <Card title="All of them" bodyClassName="flush" className="spaced">
            {items.length === 0 ? (
              <Empty>No countdowns yet.</Empty>
            ) : (
              <Table head={["Countdown", "Counting down to", "Left", "Shown", ""]}>
                {items.map((countdown) => (
                  <tr key={countdown.id} className={countdown.is_active ? undefined : "muted-row"}>
                    <td>
                      <span className="cell-main">
                        <span className="truncate">{countdown.title}</span>
                        {!countdown.is_active && <Badge tone="warn">off</Badge>}
                      </span>
                      <span className="muted mono">{countdown.name}</span>
                    </td>
                    <td className="muted">
                      {countdownSubtitle(countdown)}
                      {countdown.ends_at && countdown.state === "counting" && (
                        <span className="muted"> · {formatDate(countdown.ends_at)}</span>
                      )}
                    </td>
                    <td>
                      <CountdownClock countdown={countdown} />
                    </td>
                    <td>
                      <Can permission="countdowns.manage" fallback={countdown.show_on_overview ? "yes" : "no"}>
                        <button
                          type="button"
                          className="button ghost small"
                          onClick={() => void toggle(countdown, "show_on_overview")}
                        >
                          {countdown.show_on_overview ? "Shown" : "Hidden"}
                        </button>
                      </Can>
                    </td>
                    <td className="shrink">
                      <Can permission="countdowns.manage">
                        <div className="row">
                          <button type="button" className="button ghost small" onClick={() => startEditing(countdown)}>
                            Edit
                          </button>
                          <button
                            type="button"
                            className="button ghost small"
                            onClick={() => void toggle(countdown, "is_active")}
                          >
                            {countdown.is_active ? "Turn off" : "Turn on"}
                          </button>
                          <button type="button" className="button ghost small" onClick={() => void remove(countdown)}>
                            <IconTrash /> Delete
                          </button>
                        </div>
                      </Can>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>

          <Modal
            open={open}
            title={editing === null ? "New countdown" : `Edit "${draft.title || draft.name}"`}
            onClose={stopEditing}
            wide
          >
            <form onSubmit={submit} className="form-dialog">
              <div className="countdown-editor">
                <div className="countdown-editor-fields">
                  <Field
                    label="Name"
                    hint="The handle you will recognise it by. Unique on this server."
                    htmlFor="cd-name"
                  >
                    <input
                      className="input"
                      id="cd-name"
                      value={draft.name}
                      onChange={(event) => set("name", event.target.value)}
                      maxLength={128}
                      required
                    />
                  </Field>
                  <Field label="Title" hint="What a reader sees on the card." htmlFor="cd-title">
                    <input
                      className="input"
                      id="cd-title"
                      value={draft.title}
                      onChange={(event) => set("title", event.target.value)}
                      maxLength={128}
                      required
                    />
                  </Field>
                  <Field
                    label="Description"
                    hint="One sentence under the clock: what happens when it runs out."
                    htmlFor="cd-description"
                  >
                    <input
                      className="input"
                      id="cd-description"
                      value={draft.description}
                      onChange={(event) => set("description", event.target.value)}
                      maxLength={512}
                    />
                  </Field>

                  <Field
                    label="Counting down to"
                    hint="A countdown reads a deadline that already exists; this is whose."
                  >
                    <Tabs
                      value={draft.source}
                      onChange={(value) => set("source", value)}
                      options={SOURCE_LABELS}
                      label="What this countdown reads"
                      asSwitch
                    />
                  </Field>

                  {draft.source === "manual" && (
                    <>
                      <Field label="The moment" hint="In your own timezone; stored as UTC." htmlFor="cd-ends">
                        <input
                          className="input"
                          id="cd-ends"
                          type="datetime-local"
                          value={draft.ends_at}
                          onChange={(event) => set("ends_at", event.target.value)}
                          required
                        />
                      </Field>
                      <Field
                        label="Repeat every (hours)"
                        hint="Empty: it happens once and then says so. 168: every week, at the same time of day."
                        htmlFor="cd-repeat"
                      >
                        <input
                          className="input"
                          id="cd-repeat"
                          type="number"
                          min={1}
                          value={draft.repeat_hours}
                          onChange={(event) => set("repeat_hours", event.target.value)}
                        />
                      </Field>
                    </>
                  )}

                  {draft.source === "schedule" && (
                    <Field
                      label="Schedule"
                      hint={
                        scheduleItems.length
                          ? "It counts down to that schedule's next run, and follows it from then on."
                          : "This server has no schedules yet: make one on the Schedules page first."
                      }
                      htmlFor="cd-schedule"
                    >
                      <select
                        className="input"
                        id="cd-schedule"
                        value={draft.schedule_id}
                        onChange={(event) => set("schedule_id", event.target.value)}
                        required
                      >
                        <option value="">Pick a schedule…</option>
                        {scheduleItems.map((schedule) => (
                          <option key={schedule.id} value={schedule.id}>
                            {schedule.name} — every {schedule.interval_hours}h
                          </option>
                        ))}
                      </select>
                    </Field>
                  )}

                  {draft.source === "period" && (
                    <Field
                      label="Period"
                      hint="A period that ends with the clock (a day, a week) gets a clock; one that ends on a game event counts up from when it started."
                      htmlFor="cd-period"
                    >
                      <select
                        className="input"
                        id="cd-period"
                        value={draft.period_kind}
                        onChange={(event) => set("period_kind", event.target.value)}
                        required
                      >
                        <option value="">Pick a period type…</option>
                        {periodItems.map((kind) => (
                          <option key={kind.kind} value={kind.kind}>
                            {kind.display_name}
                            {kind.interval_days ? ` — every ${kind.interval_days} day(s)` : " — ends on an event"}
                          </option>
                        ))}
                      </select>
                    </Field>
                  )}

                  <Field
                    label="About (optional)"
                    hint="The thing it is for: the map you are going to play, the event people are attending. It gets its picture and a link."
                    htmlFor="cd-entity-type"
                  >
                    <div className="row">
                      <select
                        className="input"
                        id="cd-entity-type"
                        value={draft.entity_type}
                        onChange={(event) => set("entity_type", event.target.value)}
                      >
                        <option value="">Nothing in particular</option>
                        {typeItems.map((type) => (
                          <option key={type.code} value={type.code}>
                            {type.display_name}
                          </option>
                        ))}
                      </select>
                      <input
                        className="input"
                        aria-label="Its name"
                        placeholder="Its name, e.g. ze_bathroom_escape"
                        value={draft.target_name}
                        onChange={(event) => set("target_name", event.target.value)}
                        maxLength={128}
                        disabled={!draft.entity_type}
                      />
                    </div>
                  </Field>

                  <SwitchRow
                    label="Show on the overview"
                    hint="Off keeps the countdown and takes it off the server's page."
                    checked={draft.show_on_overview}
                    onChange={(checked) => set("show_on_overview", checked)}
                  />
                </div>
                <aside className="countdown-preview" aria-label="How it will look">
                  <span className="countdown-preview-label muted">How it will look</span>
                  <CountdownCard countdown={previewOf(draft, scheduleItems, periodItems, typeItems)} serverRef={serverRef} />
                  <p className="muted countdown-preview-note">
                    {draft.show_on_overview ? "On the server's overview, among the others." : "Kept, but not on the overview."}
                  </p>
                </aside>
              </div>
              {message && <div className="state error" role="alert"><span>{message}</span></div>}
              <div className="modal-foot form-dialog-foot">
                <button type="button" className="button ghost" onClick={stopEditing}>
                  Cancel
                </button>
                <button type="submit" className="button" disabled={!valid}>
                  {editing === null ? (
                    <>
                      <IconPlus /> Add the countdown
                    </>
                  ) : (
                    "Save"
                  )}
                </button>
              </div>
            </form>
          </Modal>
        </>
      )}
      {confirmDialog}
    </>
  );
}
