/**
 * The period types a server counts in, and the dialog that adds or changes one.
 *
 * A period type is the whole reason the daemon can have a "map" period without knowing what a map is: which
 * event opens the window and which closes it is data, and `scope_role` names the role of the open event whose
 * entity the period is *about*. A fixed window has no events at all, only a length in days.
 *
 * Until now these were rows a game pack imported and nothing else could touch. The two things the list shows
 * that a row cannot are the two only the running server knows: whether one of its periods is open right now
 * (which is why it cannot be deleted yet), and whether the events it names exist. An unknown event is a note,
 * not an error — a pack is installed before the game server ever connects, so "map_start does not exist yet" is
 * what a fresh installation looks like.
 *
 * A type can also be **stacked** on another kind (`requires_kind`, #255): it opens periods only while a period
 * of that kind is open. "Only during an event" is a sentence about the type, so the row says it and says why it
 * is not opening anything at the moment, which is otherwise indistinguishable from a type that is broken.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { PeriodTypeDefinition } from "../api/types";
import {
  Badge,
  Can,
  Card,
  Field,
  Modal,
  Table,
  errorText,
  useConfirm,
  useToast,
} from "./ui";

/** What a type is: the two ways it can open, which the form switches between. */
type Mode = "events" | "interval";

const EMPTY: PeriodTypeDefinition = {
  kind: "",
  display_name: "",
  open_event: null,
  close_event: null,
  scope_role: null,
  interval_days: null,
  level: null,
  requires_kind: null,
  is_active: true,
};

export default function PeriodTypeEditor({
  serverRef,
  items,
  onChanged,
}: {
  serverRef: string;
  items: PeriodTypeDefinition[];
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState<{ type: PeriodTypeDefinition; isNew: boolean } | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  async function remove(type: PeriodTypeDefinition) {
    const awards = type.awards ?? 0;
    const ok = await confirm({
      title: `Delete the ${type.display_name} period?`,
      body:
        awards > 0
          ? `Its ${awards} award definition${awards === 1 ? "" : "s"} go with it. The awards already given stay.`
          : "Only possible while it has no periods: those are history and keep it alive.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.delete(serverPath(serverRef, `/period-types/${encodeURIComponent(type.kind)}`));
      toast.success(`${type.display_name} deleted`);
      onChanged();
    } catch (caught) {
      toast.failure("Not deleted", errorText(caught));
    }
  }

  return (
    <>
      {confirmDialog}
      <Card
        title="What this server counts in"
        action={
          <Can permission="definitions.manage">
            <button type="button" className="button small" onClick={() => setEditing({ type: EMPTY, isNew: true })}>
              Add a period
            </button>
          </Can>
        }
        bodyClassName="flush"
      >
        <Table
          align={[undefined, undefined, "right", "right", undefined]}
          head={["Period", "Opens and closes", "Level", "Awards", ""]}
          empty={items.length === 0}
        >
          {items.map((type) => (
            <tr key={type.kind}>
              <td>
                <span className="cell-main">
                  <strong>{type.display_name}</strong>
                  <code className="muted">{type.kind}</code>
                  {type.is_open && <Badge tone="online">open</Badge>}
                  {!type.is_active && <Badge tone="warn">inactive</Badge>}
                </span>
              </td>
              <td>
                {type.interval_days != null ? (
                  <span>
                    every {type.interval_days} day{type.interval_days === 1 ? "" : "s"}
                    <span className="muted"> · a fixed window</span>
                  </span>
                ) : (
                  <span>
                    <code>{type.open_event}</code> → <code>{type.close_event}</code>
                    {type.scope_role && <span className="muted"> · about its {type.scope_role}</span>}
                  </span>
                )}
                {(type.unknown_events ?? []).length > 0 && (
                  <div className="muted">
                    {/* the plugin registers its events on connect: this is normal before it ever has */}
                    not registered yet: {(type.unknown_events ?? []).join(", ")}
                  </div>
                )}
                {type.requires_kind && (
                  <div className="muted">
                    only while a <code>{type.requires_kind}</code> period is open
                    {type.requirement_problem ? ` — ${type.requirement_problem}` : ""}
                  </div>
                )}
                {(type.required_by ?? []).length > 0 && (
                  <div className="muted">{(type.required_by ?? []).join(", ")} only run while this one does</div>
                )}
              </td>
              <td className="numeric">{type.level ?? <span className="muted">—</span>}</td>
              <td className="numeric">{type.awards ?? 0}</td>
              <td>
                <Can permission="definitions.manage">
                  <div className="row end">
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => setEditing({ type, isNew: false })}
                    >
                      Edit
                    </button>
                    <button type="button" className="button ghost small danger" onClick={() => remove(type)}>
                      Delete
                    </button>
                  </div>
                </Can>
              </td>
            </tr>
          ))}
        </Table>
      </Card>

      {editing && (
        <PeriodTypeDialog
          serverRef={serverRef}
          type={editing.type}
          isNew={editing.isNew}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            onChanged();
          }}
        />
      )}
    </>
  );
}

function PeriodTypeDialog({
  serverRef,
  type,
  isNew,
  onClose,
  onSaved,
}: {
  serverRef: string;
  type: PeriodTypeDefinition;
  isNew: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [kind, setKind] = useState(type.kind);
  const [displayName, setDisplayName] = useState(type.display_name);
  // the two ways a window opens are exclusive, so the form is a switch rather than six fields of which four
  // have to be left blank in the right combination
  const [mode, setMode] = useState<Mode>(type.interval_days != null ? "interval" : "events");
  const [openEvent, setOpenEvent] = useState(type.open_event ?? "");
  const [closeEvent, setCloseEvent] = useState(type.close_event ?? "");
  const [scopeRole, setScopeRole] = useState(type.scope_role ?? "");
  const [intervalDays, setIntervalDays] = useState(String(type.interval_days ?? 1));
  const [level, setLevel] = useState(type.level == null ? "" : String(type.level));
  const [requiresKind, setRequiresKind] = useState(type.requires_kind ?? "");
  const [isActive, setIsActive] = useState(type.is_active);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body = {
      kind,
      display_name: displayName,
      open_event: mode === "events" ? openEvent : null,
      close_event: mode === "events" ? closeEvent : null,
      scope_role: mode === "events" && scopeRole ? scopeRole : null,
      interval_days: mode === "interval" ? Number(intervalDays) : null,
      level: level === "" ? null : Number(level),
      requires_kind: requiresKind === "" ? null : requiresKind,
      is_active: isActive,
    };
    try {
      if (isNew) await api.post(serverPath(serverRef, "/period-types"), body);
      else await api.put(serverPath(serverRef, `/period-types/${encodeURIComponent(type.kind)}`), body);
      toast.success(`${displayName} saved`);
      onSaved();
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
      title={isNew ? "Add a period" : `Edit ${type.display_name}`}
      footer={
        <div className="row end">
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="period-type-form" className="button" disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      }
    >
      <form id="period-type-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}

        <Field
          label="Key"
          htmlFor="period-kind"
          hint={
            isNew
              ? "What awards point at, and what its periods are recorded under: map, round, day, week."
              : "A period type cannot be renamed — its periods and awards reference this key."
          }
        >
          <input
            id="period-kind"
            className="input mono"
            required
            readOnly={!isNew}
            maxLength={32}
            pattern="[A-Za-z][A-Za-z0-9_]*"
            placeholder="day"
            value={kind}
            onChange={(event) => setKind(event.target.value)}
          />
        </Field>

        <Field label="Name" htmlFor="period-name" hint="What the panel and the in-game messages call it.">
          <input
            id="period-name"
            className="input"
            required
            maxLength={128}
            placeholder="Day"
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </Field>

        <Field label="How it opens" htmlFor="period-mode">
          <select
            id="period-mode"
            className="input"
            value={mode}
            onChange={(event) => setMode(event.target.value as Mode)}
          >
            <option value="events">On an event, and closes on another</option>
            <option value="interval">On its own, as a fixed window of days</option>
          </select>
        </Field>

        {mode === "events" ? (
          <>
            <Field
              label="Opening event"
              htmlFor="period-open"
              hint="The event the game server pushes. It does not have to exist yet: a plugin registers its events when it connects."
            >
              <input
                id="period-open"
                className="input mono"
                required
                maxLength={64}
                placeholder="map_start"
                value={openEvent}
                onChange={(event) => setOpenEvent(event.target.value)}
              />
            </Field>
            <Field label="Closing event" htmlFor="period-close">
              <input
                id="period-close"
                className="input mono"
                required
                maxLength={64}
                placeholder="map_end"
                value={closeEvent}
                onChange={(event) => setCloseEvent(event.target.value)}
              />
            </Field>
            <Field
              label="Scope role"
              htmlFor="period-scope"
              hint="A role of the opening event whose entity the period is about — 'map' makes each period the map that was played, which is what gives a map its own awards. Leave empty for a period about nothing in particular."
            >
              <input
                id="period-scope"
                className="input mono"
                maxLength={64}
                placeholder="map"
                value={scopeRole}
                onChange={(event) => setScopeRole(event.target.value)}
              />
            </Field>
          </>
        ) : (
          <Field
            label="Window, in days"
            htmlFor="period-interval"
            hint="1 is a day, 7 a week, 30 a month. Windows are aligned, so a day begins at midnight UTC — which is what makes a daily total the same day for everybody."
          >
            <input
              id="period-interval"
              className="input"
              type="number"
              required
              min={1}
              max={366}
              value={intervalDays}
              onChange={(event) => setIntervalDays(event.target.value)}
            />
          </Field>
        )}

        <Field
          label="Level"
          htmlFor="period-level"
          hint="The nesting: higher is wider, and a period opens inside the open period of the nearest higher level (map 10, round 20, day 30, week 40). Empty means not nested."
        >
          <input
            id="period-level"
            className="input"
            type="number"
            min={0}
            max={1000}
            placeholder="30"
            value={level}
            onChange={(event) => setLevel(event.target.value)}
          />
        </Field>

        <Field
          label="Only while"
          htmlFor="period-requires"
          hint="Another period kind this one is stacked on: it opens nothing unless a period of that kind is open, and closing that one closes it. 'event' on a round period counts every round of an event's maps and no rows on an ordinary night. Empty means it always runs."
        >
          <input
            id="period-requires"
            className="input mono"
            maxLength={32}
            pattern="[A-Za-z][A-Za-z0-9_]*"
            placeholder="event"
            value={requiresKind}
            onChange={(event) => setRequiresKind(event.target.value)}
          />
        </Field>

        <Field
          label="Active"
          htmlFor="period-active"
          hint="An inactive type opens no more periods and keeps the ones it has. It is what to use instead of deleting a type whose history matters."
        >
          <input
            id="period-active"
            type="checkbox"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />
        </Field>
      </form>
    </Modal>
  );
}
