/**
 * Maintenance schedules (`pulsestats_schedules`): deleting entities nobody touched for a while, and resetting
 * stats on an interval. Until now these were rows an operator inserted by hand; this is that, with a form.
 *
 * `Run due now` asks the daemon to do its check immediately instead of waiting for
 * `ScheduleCheckIntervalSeconds` — each schedule still respects its own `interval_hours`.
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { ApiError, api, serverPath } from "../api/client";
import type { EntityTypeSummary, Schedule } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, Table, formatAgo } from "../components/ui";

export default function SchedulesPage() {
  const { serverRef = "" } = useParams();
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

  async function create(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    try {
      await api.post(serverPath(serverRef, "/schedules"), {
        name: form.name,
        entity_type: form.entity_type,
        action: form.action,
        target_name: form.action === "reset_stats" && form.target_name ? form.target_name : null,
        stat_keys:
          form.action === "reset_stats" && form.stat_keys.trim()
            ? form.stat_keys.split(",").map((key) => key.trim()).filter(Boolean)
            : null,
        older_than_days: Number(form.older_than_days),
        interval_hours: Number(form.interval_hours),
      });
      setForm({ ...form, name: "", target_name: "", stat_keys: "" });
      schedules.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function toggle(schedule: Schedule) {
    try {
      await api.patch(serverPath(serverRef, `/schedules/${schedule.id}`), { is_active: !schedule.is_active });
      schedules.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function remove(schedule: Schedule) {
    if (!window.confirm(`Delete the schedule "${schedule.name}"?`)) return;
    try {
      await api.delete(serverPath(serverRef, `/schedules/${schedule.id}`));
      schedules.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function runDue() {
    try {
      await api.post(serverPath(serverRef, "/schedules/run"));
      setMessage("The daemon ran every schedule that was due.");
      schedules.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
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
          <button className="button ghost small" onClick={runDue}>
            Run due now
          </button>
        </Can>
      </header>

      {message && <div className="notice">{message}</div>}

      <Card title="Configured schedules">
        {schedules.error ? (
          <ErrorBox error={schedules.error} onRetry={schedules.reload} />
        ) : schedules.loading && !schedules.data ? (
          <Spinner />
        ) : (
          <Table
            head={["Name", "Action", "Type", "Scope", "Every", "Last run", ""]}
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
                  {schedule.action === "reset_stats"
                    ? `${schedule.target_name ?? "every entity"} · ${schedule.stat_keys?.join(", ") ?? "every resettable stat"}`
                    : "—"}
                </td>
                <td className="numeric">{schedule.interval_hours}h</td>
                <td className="muted">{formatAgo(schedule.last_run_at)}</td>
                <td>
                  <Can permission="schedules.manage">
                    <div className="row">
                      <button className="button ghost small" onClick={() => toggle(schedule)}>
                        {schedule.is_active ? "Disable" : "Enable"}
                      </button>
                      <button className="button danger small" onClick={() => remove(schedule)}>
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
                    min={0}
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
                  <div className="field">
                    <label htmlFor="schedule-stats">Stat keys, comma separated (empty = every resettable stat)</label>
                    <input
                      id="schedule-stats"
                      className="input"
                      placeholder="kills, deaths"
                      value={form.stat_keys}
                      onChange={(event) => setForm({ ...form, stat_keys: event.target.value })}
                    />
                  </div>
                </>
              )}
            </div>
            <button className="button" type="submit" disabled={!form.name}>
              Create schedule
            </button>
          </form>
        </Card>
      </Can>
    </>
  );
}
