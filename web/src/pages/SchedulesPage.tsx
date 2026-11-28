/**
 * Maintenance schedules (`pulsestats_schedules`): deleting entities nobody touched for a while, and resetting
 * stats on an interval. Until now these were rows an operator inserted by hand; this is that, with a form.
 *
 * `Run due now` asks the daemon to do its check immediately instead of waiting for
 * `ScheduleCheckIntervalSeconds` — each schedule still respects its own `interval_hours`.
 *
 * Both actions destroy data, so creating or enabling a schedule and "Run due now" spell out what will happen in a
 * confirmation first ("reset" with no target and no stat keys is every resettable stat of every entity).
 *
 * The **Run an action** tab (#252) is the same three actions once, now, with no schedule: dropping the stale
 * weapons after a pack change, clearing one player's per-map totals. A schedule's row has "Run once" for the same
 * thing with that schedule's settings. Either way the daemon says how many rows it touched.
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityTypeDetail, EntityTypeSummary, Schedule } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { Badge, Can, Card, ErrorBox, Spinner, Table, Tabs, errorText, formatAgo, useConfirm } from "../components/ui";

type ScheduleShape = Pick<
  Schedule,
  "name" | "entity_type" | "action" | "target_name" | "stat_keys" | "older_than_days" | "interval_hours"
>;

/** What one run of the action does, without its interval (#252). */
type ActionShape = Omit<ScheduleShape, "name" | "interval_hours">;

/** What the daemon answers after running an action once. */
interface ActionResult {
  action: Schedule["action"];
  entity_type: string;
  target_name: string | null;
  affected: number;
}

/** What a schedule does each time it runs, in words. */
function describe(schedule: ScheduleShape | ActionShape): string {
  const every = "interval_hours" in schedule ? `every ${schedule.interval_hours} hour(s)` : "now, once";
  if (schedule.action === "delete_entities") {
    return (
      `Deletes every "${schedule.entity_type}" entity untouched for ${schedule.older_than_days} day(s), with all ` +
      `its values, sessions and awards, ${every}. Deleted entities cannot be restored.`
    );
  }
  const who = schedule.target_name
    ? `of the "${schedule.entity_type}" entity ${schedule.target_name}`
    : `of every "${schedule.entity_type}" entity`;
  if (schedule.action === "reset_breakdowns") {
    return (
      `Deletes the breakdown totals ${who}, ${every}: a player's stats on each map, or - for the type that ` +
      `keeps the breakdown - what every player did on that one. What the periods still open have counted for ` +
      `it goes too. The totals are not kept anywhere else.`
    );
  }
  const stats = schedule.stat_keys?.length ? `the stats ${schedule.stat_keys.join(", ")}` : "every resettable stat";
  return `Resets ${stats} ${who} to their initial value, ${every}. The previous values are not kept.`;
}

/** The scariest case gets its own sentence. */
function isEverything(schedule: ScheduleShape | ActionShape): boolean {
  if (schedule.action === "reset_breakdowns") return !schedule.target_name;
  return schedule.action === "reset_stats" && !schedule.target_name && !schedule.stat_keys?.length;
}

/** The sentence an action's result is reported with. */
function resultText(result: ActionResult): string {
  const what = result.target_name ? `"${result.entity_type}" ${result.target_name}` : `every "${result.entity_type}"`;
  const rows = `${result.affected.toLocaleString()} row${result.affected === 1 ? "" : "s"}`;
  if (result.action === "delete_entities") return `Deleted ${rows}: the stale "${result.entity_type}" entities.`;
  if (result.action === "reset_breakdowns") return `Reset the breakdown totals of ${what}: ${rows}.`;
  return `Reset the stats of ${what}: ${rows}.`;
}

type PageTab = "schedules" | "action";

export default function SchedulesPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const [url, setUrl] = useUrlState({ tab: "schedules" });
  const tab: PageTab = url.tab === "action" && can("schedules.manage") ? "action" : "schedules";
  const schedules = useApi<{ items: Schedule[]; check_interval_seconds: number }>(serverPath(serverRef, "/schedules"));
  const types = useApi<{ items: EntityTypeSummary[] }>(serverPath(serverRef, "/entity-types"));
  const [message, setMessage] = useState<string | null>(null);
  const [form, setForm] = useState({
    name: "",
    entity_type: "player",
    action: "delete_entities" as Schedule["action"],
    target_name: "",
    stat_keys: "",
    older_than_days: 28,
    interval_hours: 24,
  });

  const [confirmDialog, confirm] = useConfirm();
  const formValid =
    Boolean(form.name) &&
    Number.isInteger(form.interval_hours) &&
    form.interval_hours >= 1 &&
    (form.action !== "delete_entities" || (Number.isInteger(form.older_than_days) && form.older_than_days >= 1));

  function confirmSchedule(schedule: ScheduleShape, verb: string) {
    return confirm({
      title: `${verb} "${schedule.name}"?`,
      body: (
        <>
          {isEverything(schedule) && (
            <p>
              <strong>
                No target and no stat keys: this resets every resettable stat of every "{schedule.entity_type}" entity.
              </strong>
            </p>
          )}
          <p>{describe(schedule)}</p>
          <p className="muted">It first runs at the next schedule check, then on its interval.</p>
        </>
      ),
      confirmLabel: verb,
      danger: true,
    });
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!formValid) return;
    setMessage(null);
    const body: ScheduleShape = {
      name: form.name,
      entity_type: form.entity_type,
      action: form.action,
      target_name: form.action !== "delete_entities" && form.target_name ? form.target_name : null,
      stat_keys:
        form.action === "reset_stats" && form.stat_keys.trim()
          ? form.stat_keys.split(",").map((key) => key.trim()).filter(Boolean)
          : null,
      older_than_days: Number(form.older_than_days),
      interval_hours: Number(form.interval_hours),
    };
    if (!(await confirmSchedule(body, "Create"))) return;
    try {
      await api.post(serverPath(serverRef, "/schedules"), body);
      setForm({ ...form, name: "", target_name: "", stat_keys: "" });
      setMessage(`Schedule "${body.name}" created.`);
      schedules.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function toggle(schedule: Schedule) {
    if (!schedule.is_active && !(await confirmSchedule(schedule, "Enable"))) return;
    try {
      await api.patch(serverPath(serverRef, `/schedules/${schedule.id}`), { is_active: !schedule.is_active });
      schedules.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function remove(schedule: Schedule) {
    const confirmed = await confirm({
      title: `Delete the schedule "${schedule.name}"?`,
      body: "Only the schedule is deleted: nothing it already did is undone, and it stops running.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/schedules/${schedule.id}`));
      schedules.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  /** One action, now: the confirmation says what it does, the notice says how many rows it touched. */
  async function runAction(action: ActionShape, title: string) {
    const confirmed = await confirm({
      title,
      body: (
        <>
          {isEverything(action) && (
            <p>
              <strong>
                No target{action.action === "reset_stats" ? " and no stat keys" : ""}: this is every "
                {action.entity_type}" entity.
              </strong>
            </p>
          )}
          <p>{describe(action)}</p>
          <p className="muted">It runs once, right now. Nothing schedules it again, and it cannot be undone.</p>
        </>
      ),
      confirmLabel: "Run it",
      danger: true,
    });
    if (!confirmed) return null;
    setMessage(null);
    try {
      const result = await api.post<ActionResult>(serverPath(serverRef, "/schedules/action"), action);
      setMessage(resultText(result));
      return result;
    } catch (caught) {
      setMessage(errorText(caught));
      return null;
    }
  }

  function runOnce(schedule: Schedule) {
    return runAction(
      {
        entity_type: schedule.entity_type,
        action: schedule.action,
        target_name: schedule.target_name,
        stat_keys: schedule.stat_keys,
        older_than_days: schedule.older_than_days,
      },
      `Run "${schedule.name}" once now?`,
    );
  }

  async function runDue() {
    const active = (schedules.data?.items ?? []).filter((schedule) => schedule.is_active);
    const confirmed = await confirm({
      title: "Run the due schedules now?",
      body:
        active.length === 0 ? (
          <p>No schedule is active: nothing will run.</p>
        ) : (
          <>
            <p>Every active schedule whose interval has elapsed runs now, instead of at the next check:</p>
            <ul>
              {active.map((schedule) => (
                <li key={schedule.id}>
                  <strong>{schedule.name}</strong> (last run {formatAgo(schedule.last_run_at)}): {describe(schedule)}
                </li>
              ))}
            </ul>
            <p>Deletions and resets cannot be undone.</p>
          </>
        ),
      confirmLabel: "Run due now",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.post(serverPath(serverRef, "/schedules/run"));
      setMessage("The daemon ran every schedule that was due.");
      schedules.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Schedules</h1>
          <p className="muted">
            Checked every {schedules.data?.check_interval_seconds ?? "?"} seconds; each schedule runs on its own
            interval.
          </p>
        </div>
        <Can permission="schedules.manage">
          <button type="button" className="button ghost small" onClick={runDue}>
            Run due now
          </button>
        </Can>
      </header>

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}
      {confirmDialog}

      <Can permission="schedules.manage">
        <Tabs
          label="Schedules or a single action"
          idPrefix="schedules"
          value={tab}
          onChange={(next) => {
            setUrl({ tab: next });
            setMessage(null);
          }}
          options={[
            { value: "schedules", label: "Schedules", count: schedules.data?.items.length },
            { value: "action", label: "Run an action" },
          ]}
        />
      </Can>

      {tab === "action" && (
        <ActionForm
          serverRef={serverRef}
          types={types.data?.items ?? []}
          onRun={(action) => runAction(action, "Run this action now?")}
        />
      )}

      {tab === "schedules" && (
        <>
          <Card title="Configured schedules">
            {schedules.error ? (
              <ErrorBox error={schedules.error} onRetry={schedules.reload} />
            ) : schedules.loading && !schedules.data ? (
              <Spinner />
            ) : (
              <Table
                head={["Name", "Action", "Type", "Scope", "Every", "Last run", ""]}
                align={[undefined, undefined, undefined, undefined, "right"]}
                empty={(schedules.data?.items ?? []).length === 0}
              >
                {(schedules.data?.items ?? []).map((schedule) => (
                  <tr key={schedule.id}>
                    <td>
                      {schedule.name}
                      {!schedule.is_active && <Badge tone="warn">inactive</Badge>}
                    </td>
                    <td>
                      <code>{schedule.action}</code>
                      {schedule.action === "delete_entities" && (
                        <span className="muted"> older than {schedule.older_than_days}d</span>
                      )}
                    </td>
                    <td className="muted">{schedule.entity_type}</td>
                    <td className="muted wrap">
                      {schedule.action === "reset_stats" &&
                        `${schedule.target_name ?? "every entity"} · ${schedule.stat_keys?.join(", ") ?? "every resettable stat"}`}
                      {schedule.action === "reset_breakdowns" &&
                        `${schedule.target_name ?? "every entity"} · breakdown totals`}
                      {schedule.action === "delete_entities" && "—"}
                    </td>
                    <td className="numeric">{schedule.interval_hours}h</td>
                    <td className="muted">{formatAgo(schedule.last_run_at)}</td>
                    <td>
                      <Can permission="schedules.manage">
                        <div className="row">
                          <button type="button" className="button ghost small" onClick={() => toggle(schedule)}>
                            {schedule.is_active ? "Disable" : "Enable"}
                          </button>
                          <button
                            type="button"
                            className="button ghost small"
                            title="Its action, once, now, whether it is due or not: its own interval is not touched"
                            onClick={() => void runOnce(schedule)}
                          >
                            Run once
                          </button>
                          <button type="button" className="button danger small" onClick={() => remove(schedule)}>
                            Delete
                          </button>
                        </div>
                      </Can>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>

          <Can permission="schedules.manage">
            <Card title="New schedule">
              <form onSubmit={create}>
                <div className="grid">
                  <div className="field">
                    <label htmlFor="schedule-name">Name</label>
                    <input
                      id="schedule-name"
                      className="input"
                      required
                      value={form.name}
                      onChange={(event) => setForm({ ...form, name: event.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="schedule-action">Action</label>
                    <select
                      id="schedule-action"
                      className="input"
                      value={form.action}
                      onChange={(event) => setForm({ ...form, action: event.target.value as Schedule["action"] })}
                    >
                      <option value="delete_entities">Delete stale entities</option>
                      <option value="reset_stats">Reset stats</option>
                      <option value="reset_breakdowns">Reset breakdown totals (per map)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="schedule-type">Entity type</label>
                    <select
                      id="schedule-type"
                      className="input"
                      value={form.entity_type}
                      onChange={(event) => setForm({ ...form, entity_type: event.target.value })}
                    >
                      {(types.data?.items ?? []).map((type) => (
                        <option key={type.code} value={type.code}>
                          {type.display_name} ({type.code})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="schedule-interval">Runs every (hours)</label>
                    <input
                      id="schedule-interval"
                      className="input"
                      type="number"
                      min={1}
                      step={1}
                      required
                      value={form.interval_hours}
                      onChange={(event) => setForm({ ...form, interval_hours: Number(event.target.value) })}
                    />
                  </div>
                  {form.action === "delete_entities" ? (
                    <div className="field">
                      <label htmlFor="schedule-days">Delete entities untouched for (days)</label>
                      <input
                        id="schedule-days"
                        className="input"
                        type="number"
                        min={1}
                        step={1}
                        required
                        value={form.older_than_days}
                        onChange={(event) => setForm({ ...form, older_than_days: Number(event.target.value) })}
                      />
                    </div>
                  ) : (
                    <>
                      <div className="field">
                        <label htmlFor="schedule-target">Target name (empty = every entity of the type)</label>
                        <input
                          id="schedule-target"
                          className="input"
                          value={form.target_name}
                          onChange={(event) => setForm({ ...form, target_name: event.target.value })}
                        />
                      </div>
                      {/* a breakdown reset clears the totals themselves, so there is no stat to pick */}
                      {form.action === "reset_stats" && (
                        <div className="field">
                          <label htmlFor="schedule-stats">
                            Stat keys, comma separated (empty = every resettable stat)
                          </label>
                          <input
                            id="schedule-stats"
                            className="input"
                            placeholder="kills, deaths"
                            value={form.stat_keys}
                            onChange={(event) => setForm({ ...form, stat_keys: event.target.value })}
                          />
                        </div>
                      )}
                    </>
                  )}
                </div>
                <button className="button" type="submit" disabled={!formValid}>
                  Create schedule
                </button>
              </form>
            </Card>
          </Can>
        </>
      )}
    </>
  );
}

/**
 * The form of the "Run an action" tab: a schedule's fields without a name or an interval. The stat keys are
 * picked from the type's own stored stats, because a key typed wrong is the one mistake that used to do nothing.
 */
function ActionForm({
  serverRef,
  types,
  onRun,
}: {
  serverRef: string;
  types: EntityTypeSummary[];
  onRun: (action: ActionShape) => Promise<ActionResult | null>;
}) {
  const [form, setForm] = useState({
    entity_type: "player",
    action: "reset_stats" as Schedule["action"],
    target_name: "",
    stat_keys: [] as string[],
    older_than_days: 28,
  });
  const [running, setRunning] = useState(false);
  const detail = useApi<EntityTypeDetail>(
    form.entity_type ? serverPath(serverRef, `/entity-types/${encodeURIComponent(form.entity_type)}`) : null,
  );
  const resettable = (detail.data?.stats ?? []).filter((stat) => !stat.is_derived);
  const valid =
    Boolean(form.entity_type) &&
    (form.action !== "delete_entities" || (Number.isInteger(form.older_than_days) && form.older_than_days >= 1));

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid || running) return;
    setRunning(true);
    try {
      await onRun({
        entity_type: form.entity_type,
        action: form.action,
        target_name: form.action !== "delete_entities" && form.target_name.trim() ? form.target_name.trim() : null,
        stat_keys: form.action === "reset_stats" && form.stat_keys.length ? form.stat_keys : null,
        older_than_days: Number(form.older_than_days),
      });
    } finally {
      setRunning(false);
    }
  }

  return (
    <Card title="Run an action now">
      <p className="muted">
        What a schedule does, once and right away, with nothing scheduled afterwards. The daemon reports how many rows
        it touched.
      </p>
      <form onSubmit={submit}>
        <div className="grid">
          <div className="field">
            <label htmlFor="action-action">Action</label>
            <select
              id="action-action"
              className="input"
              value={form.action}
              onChange={(event) => setForm({ ...form, action: event.target.value as Schedule["action"] })}
            >
              <option value="reset_stats">Reset stats</option>
              <option value="reset_breakdowns">Reset breakdown totals (per map)</option>
              <option value="delete_entities">Delete stale entities</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="action-type">Entity type</label>
            <select
              id="action-type"
              className="input"
              value={form.entity_type}
              onChange={(event) => setForm({ ...form, entity_type: event.target.value, stat_keys: [] })}
            >
              {types.map((type) => (
                <option key={type.code} value={type.code}>
                  {type.display_name} ({type.code})
                </option>
              ))}
            </select>
          </div>
          {form.action === "delete_entities" ? (
            <div className="field">
              <label htmlFor="action-days">Delete entities untouched for (days)</label>
              <input
                id="action-days"
                className="input"
                type="number"
                min={1}
                step={1}
                required
                value={form.older_than_days}
                onChange={(event) => setForm({ ...form, older_than_days: Number(event.target.value) })}
              />
            </div>
          ) : (
            <div className="field">
              <label htmlFor="action-target">Target name (empty = every entity of the type)</label>
              <input
                id="action-target"
                className="input"
                placeholder={form.entity_type === "player" ? "SteamID" : "target name"}
                value={form.target_name}
                onChange={(event) => setForm({ ...form, target_name: event.target.value })}
              />
            </div>
          )}
          {form.action === "reset_stats" && (
            <div className="field">
              <label htmlFor="action-stats">Stats (none selected = every resettable stat)</label>
              <select
                id="action-stats"
                className="input"
                multiple
                size={Math.min(8, Math.max(3, resettable.length))}
                value={form.stat_keys}
                onChange={(event) =>
                  setForm({ ...form, stat_keys: Array.from(event.target.selectedOptions, (option) => option.value) })
                }
              >
                {resettable.map((stat) => (
                  <option key={stat.stat_key} value={stat.stat_key}>
                    {stat.display_name} ({stat.stat_key})
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
        <button className="button danger" type="submit" disabled={!valid || running}>
          {running ? "Running…" : "Run now"}
        </button>
      </form>
    </Card>
  );
}
