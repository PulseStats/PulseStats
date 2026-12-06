/**
 * The form half of an event's `listeners` (#497): what an event does on its own, without a stat.
 *
 * Built like the rule editor (RuleBuilder.tsx): **the list is the state, the form is a view of it.** Every control
 * edits the listeners immutably and hands the whole list up, so the JSON view and the form never disagree, and a
 * key the form does not know about is carried through untouched. A value the form cannot show as one line - an
 * if/elif/else list, a `for` loop - is shown as read-only JSON with the JSON view one click away, rather than
 * flattened into something that would be saved differently.
 *
 * The daemon validates (event/listeners.py), not this form: a mistake comes back as the API's message on save.
 */
import { IconPlus, IconTrash } from "./icons";
import { Field, KeyInput, freeKey } from "./ui";

export type Listener = Record<string, unknown>;

/** A value the form edits as one line: an expression string (or a number / bool, shown as text). */
function isLine(value: unknown): boolean {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

/** Drop an empty optional key, so a listener saved from the form looks like one written by hand. */
function tidy(listener: Listener): Listener {
  const next: Listener = {};
  for (const [key, value] of Object.entries(listener)) {
    if (value === "" || value === null || value === undefined) continue;
    if (Array.isArray(value) && value.length === 0) continue;
    if (typeof value === "object" && !Array.isArray(value) && Object.keys(value as object).length === 0) continue;
    next[key] = value;
  }
  return next;
}

function Advanced({ value }: { value: unknown }) {
  return (
    <div className="stack tight">
      <pre className="mono" style={{ margin: 0, maxHeight: "8rem", overflow: "auto" }}>
        {JSON.stringify(value, null, 2)}
      </pre>
      <span className="field-hint">A conditional or a loop: edit it in the JSON view.</span>
    </div>
  );
}

function LineInput({
  value,
  label,
  placeholder,
  onChange,
}: {
  value: unknown;
  label: string;
  placeholder?: string;
  onChange: (next: string) => void;
}) {
  if (!isLine(value) && value !== undefined) return <Advanced value={value} />;
  return (
    <input
      className="input mono"
      aria-label={label}
      placeholder={placeholder}
      value={value === undefined ? "" : String(value)}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

function ListenerPanel({
  index,
  count,
  listener,
  roles,
  playerRoles,
  fields,
  onChange,
  onRemove,
  onMove,
}: {
  index: number;
  count: number;
  listener: Listener;
  roles: string[];
  playerRoles: string[];
  fields: string[];
  onChange: (next: Listener) => void;
  onRemove: () => void;
  onMove: (by: -1 | 1) => void;
}) {
  const set = (key: string, value: unknown) => onChange(tidy({ ...listener, [key]: value }));
  const variables = (listener.variables ?? {}) as Record<string, unknown>;
  const rawRun = listener.run;
  const run: unknown[] = rawRun === undefined ? [] : Array.isArray(rawRun) ? rawRun : [rawRun];
  const notification = (listener.notification ?? {}) as Record<string, unknown>;
  const recipients = Object.keys(notification).filter((key) => key !== "enabled");
  const recipientOptions = ["broadcast", ...playerRoles];
  const freeRecipient = recipientOptions.find((option) => !recipients.includes(option));
  const doesNothing = run.length === 0 && recipients.length === 0;

  function setVariables(next: Record<string, unknown>) {
    set("variables", next);
  }

  function setNotification(next: Record<string, unknown>) {
    set("notification", next);
  }

  function setRecipient(recipient: string, message: string, enabled: string) {
    const current = notification[recipient];
    // keep the short form (a plain template) unless the recipient has a condition of its own
    const config =
      enabled.trim() === "" ? message : { ...(typeof current === "object" && current ? current : {}), message, enabled };
    setNotification({ ...notification, [recipient]: config });
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <strong>Listener {index + 1}</strong>
        <div className="row nowrap">
          <button
            type="button"
            className="button quiet small"
            aria-label={`Move listener ${index + 1} up`}
            disabled={index === 0}
            onClick={() => onMove(-1)}
          >
            ↑
          </button>
          <button
            type="button"
            className="button quiet small"
            aria-label={`Move listener ${index + 1} down`}
            disabled={index === count - 1}
            onClick={() => onMove(1)}
          >
            ↓
          </button>
          <button
            type="button"
            className="button quiet small"
            aria-label={`Remove listener ${index + 1}`}
            onClick={onRemove}
          >
            <IconTrash />
          </button>
        </div>
      </div>

      <div className="stack">
        <Field label="What it is for" hint="Optional, for whoever reads the pack.">
          <input
            className="input"
            aria-label={`Description of listener ${index + 1}`}
            maxLength={255}
            value={typeof listener.description === "string" ? listener.description : ""}
            onChange={(event) => set("description", event.target.value)}
          />
        </Field>

        <Field
          label="Only when"
          hint="A condition; leave it empty to run on every event. For example: len(server.online_players) >= 4"
        >
          <LineInput
            value={listener.enabled}
            label={`Condition of listener ${index + 1}`}
            placeholder="always"
            onChange={(next) => set("enabled", next)}
          />
        </Field>

        <div className="stack tight">
          <span className="field-label">Variables</span>
          <span className="field-hint">Worked out in order; what follows reads them as variables.&lt;name&gt;.</span>
          {Object.entries(variables).map(([name, value]) => (
            <div key={name} className="row nowrap">
              <KeyInput
                label={`Name of the variable ${name}`}
                value={name}
                taken={Object.keys(variables)}
                onRename={(renamed) => {
                  const next: Record<string, unknown> = {};
                  for (const [key, current] of Object.entries(variables)) next[key === name ? renamed : key] = current;
                  setVariables(next);
                }}
              />
              <LineInput
                value={value}
                label={`Value of the variable ${name}`}
                placeholder="an expression"
                onChange={(next) => setVariables({ ...variables, [name]: next })}
              />
              <button
                type="button"
                className="button quiet small"
                aria-label={`Remove the variable ${name}`}
                onClick={() => {
                  const { [name]: _removed, ...rest } = variables;
                  setVariables(rest);
                }}
              >
                <IconTrash />
              </button>
            </div>
          ))}
          <div className="row">
            <button
              type="button"
              className="button ghost small"
              onClick={() => setVariables({ ...variables, [freeKey("value", Object.keys(variables))]: "" })}
            >
              <IconPlus /> Add a variable
            </button>
          </div>
        </div>

        <div className="stack tight">
          <span className="field-label">Run</span>
          <span className="field-hint">
            Worked out for what they do, in order: entity_manager.set_entity_stat('player', attacker, 'bonus',
            'increment', 5), player_manager.send_notification(...).
          </span>
          {run.map((value, step) => (
            <div key={step} className="row nowrap">
              <LineInput
                value={value}
                label={`Step ${step + 1} of listener ${index + 1}`}
                placeholder="a function call"
                onChange={(next) => set("run", run.map((current, at) => (at === step ? next : current)))}
              />
              <button
                type="button"
                className="button quiet small"
                aria-label={`Remove step ${step + 1}`}
                onClick={() => set("run", run.filter((_current, at) => at !== step))}
              >
                <IconTrash />
              </button>
            </div>
          ))}
          <div className="row">
            <button type="button" className="button ghost small" onClick={() => set("run", [...run, ""])}>
              <IconPlus /> Add a step
            </button>
          </div>
        </div>

        <div className="stack tight">
          <span className="field-label">Messages</span>
          <span className="field-hint">
            To everybody (broadcast) or to a player of the event. A template: {"{event.<field>}"},{" "}
            {"{<role>.current_name}"}, {"{variables.<name>}"}, colour tags such as {"{green}"}.
          </span>
          {recipients.map((recipient) => {
            const config = notification[recipient];
            const message =
              typeof config === "string"
                ? config
                : typeof config === "object" && config && typeof (config as Listener).message === "string"
                  ? String((config as Listener).message)
                  : "";
            const enabled =
              typeof config === "object" && config && (config as Listener).enabled !== undefined
                ? String((config as Listener).enabled)
                : "";
            return (
              <div key={recipient} className="stack tight">
                <div className="row nowrap">
                  <select
                    className="input input-narrow"
                    aria-label={`Who gets message ${recipient}`}
                    value={recipient}
                    onChange={(event) => {
                      const next: Record<string, unknown> = {};
                      for (const [key, value] of Object.entries(notification)) {
                        next[key === recipient ? event.target.value : key] = value;
                      }
                      setNotification(next);
                    }}
                  >
                    {recipientOptions
                      .filter((option) => option === recipient || !recipients.includes(option))
                      .map((option) => (
                        <option key={option} value={option}>
                          {option === "broadcast" ? "everybody" : option}
                        </option>
                      ))}
                    {!recipientOptions.includes(recipient) && (
                      <option value={recipient}>{recipient} (not a player role)</option>
                    )}
                  </select>
                  <input
                    className="input"
                    aria-label={`Message to ${recipient}`}
                    maxLength={1024}
                    value={message}
                    onChange={(event) => setRecipient(recipient, event.target.value, enabled)}
                  />
                  <button
                    type="button"
                    className="button quiet small"
                    aria-label={`Remove the message to ${recipient}`}
                    onClick={() => {
                      const { [recipient]: _removed, ...rest } = notification;
                      setNotification(Object.keys(rest).some((key) => key !== "enabled") ? rest : {});
                    }}
                  >
                    <IconTrash />
                  </button>
                </div>
                <input
                  className="input mono"
                  aria-label={`Condition of the message to ${recipient}`}
                  placeholder="sent every time (or a condition for this message only)"
                  value={enabled}
                  onChange={(event) => setRecipient(recipient, message, event.target.value)}
                />
              </div>
            );
          })}
          {recipients.length > 0 && (
            <Field label="Send the messages only when" hint="Optional: one condition for all of them.">
              <LineInput
                value={notification.enabled}
                label={`Condition of the messages of listener ${index + 1}`}
                placeholder="always"
                onChange={(next) => {
                  const { enabled: _old, ...rest } = notification;
                  setNotification(next.trim() ? { ...rest, enabled: next } : rest);
                }}
              />
            </Field>
          )}
          <div className="row">
            <button
              type="button"
              className="button ghost small"
              disabled={!freeRecipient}
              onClick={() => freeRecipient && setNotification({ ...notification, [freeRecipient]: "" })}
            >
              <IconPlus /> Add a message
            </button>
          </div>
        </div>

        {doesNothing && (
          <p className="notice warn" role="status">
            A listener needs a step to run or a message to send, or it is refused on save.
          </p>
        )}
        {roles.length + fields.length > 0 && (
          <p className="field-hint">
            It reads {fields.length > 0 ? fields.map((field) => `event.${field}`).join(", ") + ", " : "event.*, "}
            {roles.length > 0 ? roles.join(", ") + ", " : ""}server, config, now and its variables. A player role
            carries the live session: {playerRoles[0] ?? "player"}.session.is_afk, .session.seconds.total,
            .session.stats.kills (this visit).
          </p>
        )}
      </div>
    </div>
  );
}

export default function ListenersEditor({
  value,
  onChange,
  roles,
  playerRoles,
  fields,
}: {
  value: Listener[];
  onChange: (next: Listener[]) => void;
  /** Every role of the event (what a listener reads by name). */
  roles: string[];
  /** The roles a message can be sent to. */
  playerRoles: string[];
  /** The payload fields the event declares (`event.<field>`). */
  fields: string[];
}) {
  const listeners = Array.isArray(value) ? value : [];
  return (
    <div className="stack">
      {listeners.map((listener, index) => (
        <ListenerPanel
          key={index}
          index={index}
          count={listeners.length}
          listener={listener}
          roles={roles}
          playerRoles={playerRoles}
          fields={fields}
          onChange={(next) => onChange(listeners.map((current, at) => (at === index ? next : current)))}
          onRemove={() => onChange(listeners.filter((_current, at) => at !== index))}
          onMove={(by) => {
            const next = [...listeners];
            const [moved] = next.splice(index, 1);
            next.splice(index + by, 0, moved);
            onChange(next);
          }}
        />
      ))}
      <div className="row">
        <button
          type="button"
          className="button ghost small"
          disabled={listeners.length >= 16}
          onClick={() => onChange([...listeners, { notification: { broadcast: "" } }])}
        >
          <IconPlus /> Add a listener
        </button>
        {listeners.length >= 16 && <span className="field-hint">An event has at most 16 listeners.</span>}
      </div>
    </div>
  );
}
