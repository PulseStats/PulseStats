/**
 * Config groups (`pulsestats_config_groups`): config values that are only in force some of the time.
 *
 * A Christmas event that doubles the points every year from 20 December to 2 January, a weekend happy hour, a
 * tournament next Saturday. Without them an operator changed the values by hand on the day and had to remember to
 * change them back; a group does both, and while it is on its values win over this server's own overrides, so
 * it works on a server that tuned the same keys. When it goes off the server is back to what it was.
 *
 * The schedule is a set of conditions that all have to hold, each optional: a window (yearly or not), weekdays and
 * a daily time range. Times are UTC, like the periods, and the page says so next to every one of them.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { ConfigGroup, ConfigRow } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus } from "./icons";
import {
  Badge,
  Can,
  Card,
  ErrorBox,
  Field,
  Modal,
  Spinner,
  SwitchRow,
  Table,
  errorText,
  formatValue,
  jsonKind,
  parseTyped,
  useConfirm,
  useToast,
} from "./ui";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-20T00:00:00Z" -> the value of a datetime-local input, in UTC (no browser time zone in between). */
function toInput(value: string | null): string {
  return value ? value.replace(/Z$/, "").slice(0, 16) : "";
}

function fromInput(value: string): string | null {
  return value ? `${value}:00Z` : null;
}

function moment(value: string | null, yearly: boolean): string {
  if (!value) return "";
  const [date, time = "00:00"] = value.replace(/Z$/, "").split("T");
  const [year, month, day] = date.split("-");
  const clock = time.slice(0, 5);
  const text = `${Number(day)} ${MONTHS[Number(month) - 1]}`;
  return `${yearly ? text : `${text} ${year}`}${clock === "00:00" ? "" : ` ${clock}`}`;
}

/** Whether a group says anything about WHEN (a 'schedule' group with nothing would never be on). */
export function hasSchedule(group: Pick<ConfigGroup, "starts_at" | "ends_at" | "weekdays" | "daily_from" | "daily_until">): boolean {
  return Boolean(group.starts_at || group.ends_at || group.weekdays?.length || group.daily_from || group.daily_until);
}

/** The schedule of a group in words: "every year, 20 Dec - 2 Jan · Sat, Sun · 20:00-02:00 UTC". */
export function describeSchedule(group: Pick<ConfigGroup, "mode" | "starts_at" | "ends_at" | "yearly" | "weekdays" | "daily_from" | "daily_until">): string {
  if (group.mode === "on") return "always on, until turned off";
  if (group.mode === "off") return "off";
  const parts: string[] = [];
  if (group.starts_at || group.ends_at) {
    const from = moment(group.starts_at, group.yearly);
    const until = moment(group.ends_at, group.yearly);
    const window = from && until ? `${from} – ${until}` : from ? `from ${from}` : `until ${until}`;
    parts.push(group.yearly ? `every year, ${window}` : window);
  }
  if (group.weekdays?.length) parts.push(group.weekdays.map((day) => DAYS[day]).join(", "));
  if (group.daily_from && group.daily_until) parts.push(`${group.daily_from}–${group.daily_until}`);
  return `${parts.join(" · ")} UTC`;
}

export default function ConfigGroups({ serverRef, configRows, onChanged }: {
  serverRef: string;
  configRows: ConfigRow[];
  onChanged: () => void;
}) {
  const groups = useApi<{ items: ConfigGroup[]; active: string[]; check_interval_seconds: number }>(
    serverPath(serverRef, "/config-groups"),
  );
  const [editing, setEditing] = useState<ConfigGroup | "new" | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  function changed() {
    groups.reload();
    onChanged();
  }

  async function setMode(group: ConfigGroup, mode: ConfigGroup["mode"]) {
    try {
      await api.patch(serverPath(serverRef, `/config-groups/${group.id}`), { mode });
      changed();
    } catch (caught) {
      toast.failure(`Could not change ${group.name}`, caught);
    }
  }

  async function remove(group: ConfigGroup) {
    const confirmed = await confirm({
      title: `Delete the group ${group.name}?`,
      body: group.active
        ? "It is on right now: its values stop applying at once, and the server goes back to its own."
        : "Its values and its schedule are deleted. Turning it off keeps it for next time instead.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/config-groups/${group.id}`));
      changed();
    } catch (caught) {
      toast.failure(`Could not delete ${group.name}`, caught);
    }
  }

  const items = groups.data?.items ?? [];
  return (
    <>
      {confirmDialog}
      <p className="muted">
        A group sets config values only some of the time — a Christmas event every year, a weekend happy hour, a
        tournament. While it is on, its values win over this server&rsquo;s own; when it goes off, the server is
        back to what it was. Checked every {groups.data?.check_interval_seconds ?? 30} seconds. Rules can ask{" "}
        <code>"christmas" in server.config_groups</code>.
      </p>
      <Card
        title="Groups"
        action={
          <Can permission="servers.manage">
            <button type="button" className="button small" onClick={() => setEditing("new")}>
              <IconPlus /> New group
            </button>
          </Can>
        }
        bodyClassName="flush"
      >
        {groups.error ? (
          <ErrorBox error={groups.error} onRetry={groups.reload} />
        ) : groups.loading && !groups.data ? (
          <Spinner />
        ) : (
          <Table head={["Group", "When", "Sets", ""]} empty={items.length === 0}>
            {items.map((group) => (
              <tr key={group.id}>
                <td className="cell-wide">
                  <code>{group.name}</code>{" "}
                  {group.active ? <Badge tone="online">on now</Badge> : group.mode === "off" && <Badge tone="warn">off</Badge>}
                  {group.priority !== 0 && <span className="muted"> · priority {group.priority}</span>}
                  {group.description && <div className="muted wrap">{group.description}</div>}
                </td>
                <td className="muted wrap">{describeSchedule(group)}</td>
                <td className="wrap">
                  {Object.entries(group.config_values).map(([key, value]) => (
                    <div key={key}>
                      <code>{key}</code> = <code>{formatValue(value)}</code>
                    </div>
                  ))}
                </td>
                <td>
                  <Can permission="servers.manage">
                    <div className="row nowrap">
                      <select
                        className="input small"
                        aria-label={`When ${group.name} is on`}
                        value={group.mode}
                        onChange={(event) => void setMode(group, event.target.value as ConfigGroup["mode"])}
                      >
                        <option value="schedule" disabled={!hasSchedule(group)}>
                          On its schedule
                        </option>
                        <option value="on">On now</option>
                        <option value="off">Off</option>
                      </select>
                      <button type="button" className="button ghost small" onClick={() => setEditing(group)}>
                        Edit
                      </button>
                      <button type="button" className="button danger small" onClick={() => void remove(group)}>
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

      {editing && (
        <ConfigGroupDialog
          serverRef={serverRef}
          group={editing === "new" ? null : editing}
          configRows={configRows}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setEditing(null);
            toast.success(
              `${saved.name} saved`,
              saved.active ? "It is on right now: its values apply from the next event." : `On: ${describeSchedule(saved)}.`,
            );
            changed();
          }}
        />
      )}
    </>
  );
}

type ValueLine = { key: string; raw: string };

/** Ready-made schedules: what most groups are, one click away from a form that is otherwise eight fields. */
const PRESETS: { label: string; fields: Partial<ConfigGroup> }[] = [
  {
    label: "Christmas (20 Dec – 2 Jan, every year)",
    fields: { yearly: true, starts_at: "2000-12-20T00:00:00Z", ends_at: "2000-01-03T00:00:00Z", weekdays: null, daily_from: null, daily_until: null },
  },
  {
    label: "Halloween (31 Oct, every year)",
    fields: { yearly: true, starts_at: "2000-10-31T00:00:00Z", ends_at: "2000-11-01T00:00:00Z", weekdays: null, daily_from: null, daily_until: null },
  },
  {
    label: "Weekends (Saturday and Sunday)",
    fields: { yearly: false, starts_at: null, ends_at: null, weekdays: [5, 6], daily_from: null, daily_until: null },
  },
  {
    label: "Happy hour (every evening 20:00 – 22:00)",
    fields: { yearly: false, starts_at: null, ends_at: null, weekdays: null, daily_from: "20:00", daily_until: "22:00" },
  },
];

function ConfigGroupDialog({ serverRef, group, configRows, onClose, onSaved }: {
  serverRef: string;
  group: ConfigGroup | null;
  configRows: ConfigRow[];
  onClose: () => void;
  onSaved: (group: ConfigGroup) => void;
}) {
  const [name, setName] = useState(group?.name ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const [mode, setMode] = useState<ConfigGroup["mode"]>(group?.mode ?? "schedule");
  const [yearly, setYearly] = useState(group?.yearly ?? false);
  const [startsAt, setStartsAt] = useState(toInput(group?.starts_at ?? null));
  const [endsAt, setEndsAt] = useState(toInput(group?.ends_at ?? null));
  const [weekdays, setWeekdays] = useState<number[]>(group?.weekdays ?? []);
  const [dailyFrom, setDailyFrom] = useState(group?.daily_from ?? "");
  const [dailyUntil, setDailyUntil] = useState(group?.daily_until ?? "");
  const [priority, setPriority] = useState(String(group?.priority ?? 0));
  const [lines, setLines] = useState<ValueLine[]>(
    group
      ? Object.entries(group.config_values).map(([key, value]) => ({ key, raw: typeof value === "string" ? value : JSON.stringify(value) }))
      : [{ key: "", raw: "" }],
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const byKey = new Map(configRows.map((row) => [row.key, row]));
  const kindOf = (key: string) => {
    const row = byKey.get(key);
    // over a formula (#294) the value has the type of what is typed: 5 is the number
    if (!row || (row.base !== undefined ? row.base_is_formula : row.is_formula)) return "unknown" as const;
    const kind = jsonKind(row.base !== undefined ? row.base : row.value);
    return kind === "unknown" ? jsonKind(row.default) : kind;
  };
  const parsed = lines.map((line) =>
    line.key
      ? parseTyped(line.raw, kindOf(line.key), { scalarOnly: true, formulas: byKey.get(line.key)?.takes_formula })
      : null,
  );
  const invalidValue = parsed.some((result) => result && "error" in result);

  function applyPreset(fields: Partial<ConfigGroup>) {
    setMode("schedule");
    setYearly(Boolean(fields.yearly));
    setStartsAt(toInput(fields.starts_at ?? null));
    setEndsAt(toInput(fields.ends_at ?? null));
    setWeekdays(fields.weekdays ?? []);
    setDailyFrom(fields.daily_from ?? "");
    setDailyUntil(fields.daily_until ?? "");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const values: Record<string, unknown> = {};
    lines.forEach((line, index) => {
      const result = parsed[index];
      if (line.key && result && "value" in result) values[line.key.trim()] = result.value;
    });
    const body = {
      name: name.trim(),
      description: description.trim() || null,
      config_values: values,
      mode,
      yearly,
      starts_at: fromInput(startsAt),
      ends_at: fromInput(endsAt),
      weekdays: weekdays.length ? [...weekdays].sort() : null,
      daily_from: dailyFrom || null,
      daily_until: dailyUntil || null,
      priority: Number(priority) || 0,
    };
    setBusy(true);
    setError(null);
    try {
      const saved = group
        ? await api.patch<ConfigGroup>(serverPath(serverRef, `/config-groups/${group.id}`), body)
        : await api.post<ConfigGroup>(serverPath(serverRef, "/config-groups"), body);
      onSaved(saved);
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={group ? `Edit ${group.name}` : "New config group"}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="config-group-form" className="button" disabled={busy || invalidValue || !name.trim()}>
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <form id="config-group-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <div className="field-row">
          <Field label="Name" htmlFor="group-name" hint={`Rules can ask: "${name || "christmas"}" in server.config_groups`}>
            <input
              id="group-name"
              className="input mono"
              required
              maxLength={64}
              pattern="[A-Za-z0-9_.\-]+"
              placeholder="christmas"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label="Priority" htmlFor="group-priority" hint="When two groups that are on set the same key, the higher wins.">
            <input
              id="group-priority"
              className="input"
              type="number"
              min={-1000}
              max={1000}
              value={priority}
              onChange={(event) => setPriority(event.target.value)}
            />
          </Field>
        </div>
        <Field label="Description" htmlFor="group-description">
          <input
            id="group-description"
            className="input"
            maxLength={255}
            placeholder="Double points for the holidays"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>

        <h3>What it sets</h3>
        <datalist id="group-config-keys">
          {configRows.map((row) => (
            <option key={row.key} value={row.key} />
          ))}
        </datalist>
        {lines.map((line, index) => {
          const result = parsed[index];
          const current = byKey.get(line.key);
          return (
            <div className="field-row" key={index}>
              <Field
                label={index === 0 ? "Key" : ""}
                htmlFor={`group-key-${index}`}
                hint={current ? `now ${formatValue(current.base !== undefined ? current.base : current.value)}` : line.key ? "a new key: rules read it as config.*" : undefined}
              >
                <input
                  id={`group-key-${index}`}
                  className="input mono"
                  list="group-config-keys"
                  placeholder="SkillMode"
                  value={line.key}
                  onChange={(event) => setLines(lines.map((other, at) => (at === index ? { ...other, key: event.target.value } : other)))}
                />
              </Field>
              <Field
                label={index === 0 ? "Value while it is on" : ""}
                htmlFor={`group-value-${index}`}
                error={result && "error" in result ? result.error : null}
              >
                <div className="row nowrap">
                  <input
                    id={`group-value-${index}`}
                    className="input"
                    value={line.raw}
                    onChange={(event) => setLines(lines.map((other, at) => (at === index ? { ...other, raw: event.target.value } : other)))}
                  />
                  <button
                    type="button"
                    className="button ghost small"
                    aria-label={`Remove ${line.key || "this line"}`}
                    disabled={lines.length === 1}
                    onClick={() => setLines(lines.filter((_line, at) => at !== index))}
                  >
                    ×
                  </button>
                </div>
              </Field>
            </div>
          );
        })}
        <button type="button" className="button ghost small" onClick={() => setLines([...lines, { key: "", raw: "" }])}>
          <IconPlus /> Another value
        </button>

        <h3>When</h3>
        <Field label="Mode" htmlFor="group-mode">
          <select id="group-mode" className="input" value={mode} onChange={(event) => setMode(event.target.value as ConfigGroup["mode"])}>
            <option value="schedule">On its schedule</option>
            <option value="on">On now, until turned off</option>
            <option value="off">Off (kept for later)</option>
          </select>
        </Field>
        {mode === "schedule" && (
          <>
            <div className="row wrap">
              {PRESETS.map((preset) => (
                <button key={preset.label} type="button" className="button ghost small" onClick={() => applyPreset(preset.fields)}>
                  {preset.label}
                </button>
              ))}
            </div>
            <p className="field-hint">Every part that is filled in has to hold. All times are UTC, like the periods.</p>
            <SwitchRow
              label="Every year"
              hint="Only the month, day and time count, so it comes back every year. A window may cross the new year."
              checked={yearly}
              onChange={setYearly}
            />
            <div className="field-row">
              <Field label="From (UTC)" htmlFor="group-from">
                <input id="group-from" className="input" type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} />
              </Field>
              <Field label="Until (UTC)" htmlFor="group-until">
                <input id="group-until" className="input" type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} />
              </Field>
            </div>
            <Field label="Only on">
              <div className="row wrap" role="group" aria-label="Only on these days">
                {DAYS.map((day, index) => (
                  <label key={day} className="row nowrap">
                    <input
                      type="checkbox"
                      checked={weekdays.includes(index)}
                      onChange={(event) =>
                        setWeekdays(event.target.checked ? [...weekdays, index] : weekdays.filter((other) => other !== index))
                      }
                    />
                    {day}
                  </label>
                ))}
              </div>
            </Field>
            <div className="field-row">
              <Field label="Every day from (UTC)" htmlFor="group-daily-from" hint="With an end before the start it runs past midnight.">
                <input id="group-daily-from" className="input" type="time" value={dailyFrom} onChange={(event) => setDailyFrom(event.target.value)} />
              </Field>
              <Field label="to (UTC)" htmlFor="group-daily-until">
                <input id="group-daily-until" className="input" type="time" value={dailyUntil} onChange={(event) => setDailyUntil(event.target.value)} />
              </Field>
            </div>
          </>
        )}
      </form>
    </Modal>
  );
}
