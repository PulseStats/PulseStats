/**
 * The rule editor: the form half of a stat's or an info's `value_config`.
 *
 * A rule is the one thing in PulseStats that used to need a hand-written game pack, and it is not a simple shape:
 * per event, per role, an operation that is either a value or an if/elif/else chain, variables, and notification
 * templates with colour tags. Three decisions make that editable without lying about it:
 *
 * 1. **The object is the state, the form is a view of it.** Every control edits `value_config` immutably and
 *    hands the whole object up, so the JSON tab and the form are never out of sync, and anything the form does
 *    not know about (a key added to the daemon tomorrow) is carried through untouched instead of dropped.
 * 2. **What the form cannot express, it does not touch.** `isSimpleBlock` decides whether one event's rule fits
 *    the form (a single block, flat conditions, no `variable` wrapper). A rule that does not — several blocks for
 *    one event, a condition nested inside a `then` — is shown as read-only JSON for that event, with the JSON tab
 *    one click away. Rendering it as an approximation and saving the approximation would silently rewrite it.
 * 3. **The server validates, not the form.** The `Check` button posts the config to `/rule-check`, which compiles
 *    it through the real `ValueResolver`. The form prevents typos; it does not re-implement the validator, which
 *    would drift from it.
 *
 * What each field may name comes from `/rule-reference` (the events of THIS server with their roles and payload
 * fields, the entity types with their stats, the config keys, the functions, the colour tags), so the suggestions
 * under an expression are the ones that actually resolve on this server.
 */
import { createContext, useContext, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type {
  ConditionRow, EventRule, FormulaItem, FormulaListing, RuleCheck, RuleReference, StatCategory, ValueConfig,
} from "../api/types";
import { isBranches, valueText } from "./FormulaValueEditor";
import { MessagePreview } from "./MessageEditor";
import { useApi } from "../hooks/useApi";
import CategoryField from "./CategoryField";
import JsonEditor, { isPlainObject } from "./JsonEditor";
import { IconPlus, IconTrash } from "./icons";
import { Badge, Chip, Field, KeyInput, SwitchRow, Tabs, errorText, freeKey } from "./ui";

import { SearchPicker } from "./SearchPicker";
export type RuleKind = "stat" | "info";

const OPERATIONS = ["increment", "decrement", "absolute"] as const;
type Operation = (typeof OPERATIONS)[number];

const OPERATION_HELP: Record<Operation, string> = {
  increment: "Add the value to what the entity already has.",
  decrement: "Subtract it.",
  absolute: "Set the stat to the value, whatever it was.",
};

/** The keys of a rule block the form understands. Anything else makes the block "not simple". */
const BLOCK_KEYS = new Set<string>(["role", "variables", "notification", ...OPERATIONS]);

/** `/rule-reference` for a server. One request per page; every field's suggestions come out of it. */
export function useRuleReference(serverRef: string, enabled = true) {
  return useApi<RuleReference>(enabled ? serverPath(serverRef, "/rule-reference") : null);
}

/* ======================================================================================
 * Reading a rule: what the form can and cannot show
 * ==================================================================================== */

function isScalar(value: unknown): boolean {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

function conditionKeyOf(row: ConditionRow): "if" | "elif" | "elseif" | "else" | null {
  const keys = (["if", "elif", "elseif", "else"] as const).filter((key) => key in row);
  return keys.length === 1 ? keys[0] : null;
}

/** A flat if/elif/else chain whose branches are plain values or expressions. */
function isSimpleConditions(value: unknown): value is ConditionRow[] {
  if (!Array.isArray(value) || value.length === 0) return false;
  return value.every((item) => {
    if (typeof item !== "object" || item === null) return false;
    const row = item as ConditionRow;
    const key = conditionKeyOf(row);
    if (key === null) return false;
    if (key === "else") return isScalar(row.else);
    return isScalar(row[key]) && isScalar(row.then);
  });
}

/** A branch turned into an if, an elif or an else: its value and what the form does not show (its label) stay. */
export function branchAs(row: ConditionRow, nextKey: "if" | "elif" | "else"): ConditionRow {
  const { if: when, elif, elseif, else: otherwise, then, ...kept } = row;
  const isElse = "else" in row;
  const branch = isElse ? otherwise : then;
  // an else has no condition: turning it into if/elif starts from "true", not from its value
  const condition = isElse ? "true" : (when ?? elif ?? elseif ?? "true");
  return nextKey === "else" ? { else: branch, ...kept } : { [nextKey]: condition, then: branch, ...kept };
}

function isSimpleOperand(value: unknown): boolean {
  return isScalar(value) || isSimpleConditions(value);
}

/**
 * Whether the form can edit this event's rule without rewriting it. The shapes it deliberately refuses: a list of
 * blocks for one event, an operation wrapped in `{variable, value}`, a condition nested inside a `then`, and a
 * notification that is neither a string nor `{message, enabled}`. A block with no operation is still simple: it is
 * what is left between removing one and adding another.
 */
export function isSimpleBlock(spec: unknown): spec is EventRule {
  if (typeof spec !== "object" || spec === null || Array.isArray(spec)) return false;
  const block = spec as Record<string, unknown>;
  if (!Object.keys(block).every((key) => BLOCK_KEYS.has(key))) return false;
  if (block.role !== undefined && typeof block.role !== "string") return false;
  if (!OPERATIONS.every((operation) => !(operation in block) || isSimpleOperand(block[operation]))) return false;
  const variables = block.variables;
  if (variables !== undefined) {
    if (typeof variables !== "object" || variables === null) return false;
    if (!Object.values(variables).every(isScalar)) return false;
  }
  const notification = block.notification;
  if (notification !== undefined) {
    if (typeof notification !== "object" || notification === null) return false;
    const simple = Object.entries(notification).every(([recipient, config]) => {
      if (recipient === "enabled") return isScalar(config);
      if (typeof config === "string") return true;
      if (typeof config !== "object" || config === null) return false;
      const keys = Object.keys(config);
      // a message of the Notifications page ({key}) or one written here ({message})
      return keys.every((key) => key === "message" || key === "key" || key === "enabled");
    });
    if (!simple) return false;
  }
  return true;
}

/* ======================================================================================
 * Writing a rule: small immutable helpers, so nothing mutates the object it was handed
 * ==================================================================================== */

function withKey<T extends object>(object: T, key: string, value: unknown): T {
  const next = { ...object } as Record<string, unknown>;
  if (value === undefined) delete next[key];
  else next[key] = value;
  return next as T;
}

function renameKey<T extends object>(object: T, from: string, to: string): T {
  // rebuilt in order, so renaming an event does not move it to the end of the list
  const next: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(object)) next[key === from ? to : key] = value;
  return next as T;
}

/* ======================================================================================
 * Expressions
 * ==================================================================================== */

/**
 * An expression field: a text input, plus the names that resolve here as a dropdown that inserts one.
 *
 * It is a plain input and not a "builder": the expression language is small and people writing rules read it in
 * the README. What they do not remember is the exact spelling of a scope (`attacker.stats.kills`), which is what
 * the dropdown is for.
 */
/**
 * The server's formulas and notifications (the Formulas and Notifications pages), for the rule's pickers: a value
 * picks a formula (config.<key>), a message picks a notification ({"key": ...}). New ones are made on those pages.
 */
const RuleCatalog = createContext<{ serverRef: string; formulas: FormulaItem[]; notifications: FormulaItem[] } | null>(null);

function catalogOptions(items: FormulaItem[]) {
  return items.map((item) => ({ value: item.key, label: item.display_name, key: item.key, group: item.category || "Other" }));
}

function ExpressionField({
  value,
  onChange,
  suggestions,
  placeholder = "1",
  label,
  numeric = false,
}: {
  value: unknown;
  onChange: (value: unknown) => void;
  suggestions: string[];
  placeholder?: string;
  label: string;
  /** A bare number stays a number (a rule may say `1`, not only `"1"`). */
  numeric?: boolean;
}) {
  const text = value === undefined || value === null ? "" : String(value);
  const catalog = useContext(RuleCatalog);
  return (
    <div className="row nowrap" style={{ alignItems: "stretch" }}>
      <input
        className="input mono"
        aria-label={label}
        placeholder={placeholder}
        value={text}
        onChange={(event) => {
          const next = event.target.value;
          const trimmed = next.trim();
          // only a text that round-trips is kept as a number: "1." and "1e" are still being typed, and
          // Number() would turn them into 1 and NaN behind the cursor
          if (numeric && trimmed !== "" && String(Number(trimmed)) === trimmed) onChange(Number(trimmed));
          else onChange(next);
        }}
      />
      {suggestions.length > 0 && (
        <SearchPicker
          className="search-picker-insert"
          ariaLabel={`Insert a name into ${label}`}
          value=""
          placeholder="Insert…"
          searchPlaceholder="Search a name: kills, attacker.stats…"
          onChange={(name) => name && onChange(`${text}${name}`)}
          options={suggestions.map((name) => ({ value: name, label: name.split(".").pop() ?? name, key: name }))}
        />
      )}
      {/* a value may be a formula of the Formulas page: picked by its name, written as config.<key> */}
      {numeric && catalog && catalog.formulas.length > 0 && (
        <SearchPicker
          className="search-picker-insert"
          ariaLabel={`Use a formula in ${label}`}
          value=""
          placeholder="Formula…"
          searchPlaceholder="Search a formula: kill, bomb, round…"
          onChange={(key) => key && onChange(text.trim() ? `${text}config.${key}` : `config.${key}`)}
          options={catalogOptions(catalog.formulas)}
        />
      )}
    </div>
  );
}

/** The names that resolve inside one event's rule: its payload fields, its roles' stats and infos, the config. */
function suggestionsFor(
  reference: RuleReference | null,
  eventName: string,
  entityTypeCode: string,
): string[] {
  if (!reference) return [];
  const event = reference.events.find((candidate) => candidate.event_name === eventName);
  const names: string[] = [];
  for (const field of Object.keys(event?.fields ?? {})) names.push(`event.${field}`);
  for (const [role, typeCode] of Object.entries(event?.roles ?? {})) {
    const roleType = reference.entity_types.find((candidate) => candidate.code === typeCode);
    for (const stat of roleType?.stats ?? []) names.push(`${role}.stats.${stat.stat_key}`);
    for (const info of roleType?.infos ?? []) names.push(`${role}.infos.${info.info_key}`);
  }
  const own = reference.entity_types.find((candidate) => candidate.code === entityTypeCode);
  for (const stat of own?.stats ?? []) names.push(`this.stats.${stat.stat_key}`);
  for (const key of reference.config_keys) names.push(`config.${key}`);
  for (const name of reference.functions) names.push(`${name}()`);
  return names;
}

/* ======================================================================================
 * One operation (increment / decrement / absolute)
 * ==================================================================================== */

/** Where a value's formulas come from, and where a new one is made. */
function FormulasHint() {
  const catalog = useContext(RuleCatalog);
  if (!catalog) return null;
  return (
    <span className="field-hint" style={{ display: "block" }}>
      Use a formula with <strong>Formula…</strong> beside the value. For a new one, create it on the{" "}
      <Link to={`/servers/${catalog.serverRef}/formulas`} target="_blank" rel="noreferrer">
        Formulas page
      </Link>{" "}
      first.
    </span>
  );
}

function OperationEditor({
  operation,
  value,
  onChange,
  onRemove,
  suggestions,
}: {
  operation: Operation;
  value: unknown;
  onChange: (value: unknown) => void;
  onRemove: () => void;
  suggestions: string[];
}) {
  const conditional = isSimpleConditions(value);
  const rows: ConditionRow[] = conditional ? value : [];

  function setRow(index: number, row: ConditionRow) {
    onChange(rows.map((current, position) => (position === index ? row : current)));
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <strong>{operation}</strong>
          <span className="field-hint" style={{ display: "block" }}>
            {OPERATION_HELP[operation]}
          </span>
          <FormulasHint />
        </div>
        <div className="row">
          <button
            type="button"
            className="button ghost small"
            aria-pressed={conditional}
            onClick={() =>
              // switching keeps what can be kept: the plain value becomes the first branch, and back again
              onChange(conditional ? (rows[0]?.then ?? rows[0]?.else ?? 1) : [{ if: "true", then: value ?? 1 }])
            }
          >
            {conditional ? "Always the same" : "Depends on a condition"}
          </button>
          <button type="button" className="button quiet small" onClick={onRemove} aria-label={`Remove ${operation}`}>
            <IconTrash />
          </button>
        </div>
      </div>

      {conditional ? (
        <div className="stack tight">
          {rows.map((row, index) => {
            const key = conditionKeyOf(row) ?? "if";
            // `elseif` is the spelling ValueResolver also accepts; the picker only offers `elif`, so a rule
            // written with the long one must still select something (and keeps whichever it had until changed)
            const picked = key === "elseif" ? "elif" : key;
            const isElse = key === "else";
            return (
              <div key={index} className="row nowrap" style={{ alignItems: "flex-start" }}>
                <select
                  className="input"
                  style={{ maxWidth: "6.5rem" }}
                  aria-label={`Branch ${index + 1} kind`}
                  value={picked}
                  onChange={(event) => setRow(index, branchAs(row, event.target.value as "if" | "elif" | "else"))}
                >
                  <option value="if" disabled={index > 0}>
                    if
                  </option>
                  <option value="elif" disabled={index === 0}>
                    elif
                  </option>
                  <option value="else" disabled={index === 0}>
                    else
                  </option>
                </select>
                {!isElse && (
                  <div style={{ flex: "2 1 12rem", minWidth: 0 }}>
                    <ExpressionField
                      label={`Condition of branch ${index + 1}`}
                      placeholder="attacker.stats.kills < 10"
                      value={row[key]}
                      suggestions={suggestions}
                      onChange={(next) => setRow(index, { ...row, [key]: next as string })}
                    />
                  </div>
                )}
                <div style={{ flex: "1 1 8rem", minWidth: 0 }}>
                  <ExpressionField
                    label={`Value of branch ${index + 1}`}
                    numeric
                    value={isElse ? row.else : row.then}
                    suggestions={suggestions}
                    onChange={(next) => setRow(index, { ...row, [isElse ? "else" : "then"]: next })}
                  />
                </div>
                <button
                  type="button"
                  className="button quiet small"
                  aria-label={`Remove branch ${index + 1}`}
                  // the last branch leaves its value: an empty list is no rule the form could show again
                  onClick={() =>
                    onChange(
                      rows.length === 1
                        ? (row.then ?? row.else ?? 1)
                        : rows.filter((_row, position) => position !== index),
                    )
                  }
                >
                  <IconTrash />
                </button>
              </div>
            );
          })}
          <div className="row">
            <button
              type="button"
              className="button ghost small"
              disabled={rows.some((row) => conditionKeyOf(row) === "else")}
              onClick={() => onChange([...rows, { elif: "true", then: 1 }])}
            >
              <IconPlus /> elif
            </button>
            <button
              type="button"
              className="button ghost small"
              disabled={rows.length === 0 || rows.some((row) => conditionKeyOf(row) === "else")}
              onClick={() => onChange([...rows, { else: 1 }])}
            >
              <IconPlus /> else
            </button>
            <span className="field-hint">
              The first branch that matches wins. With no <code>else</code> and nothing matching, the stat is left
              alone.
            </span>
          </div>
        </div>
      ) : (
        <ExpressionField
          label={`Value of ${operation}`}
          numeric
          value={value}
          suggestions={suggestions}
          onChange={onChange}
        />
      )}
    </div>
  );
}

/* ======================================================================================
 * Notifications
 * ==================================================================================== */

function NotificationEditor({
  notification,
  onChange,
  recipients,
  suggestions,
  colorTags,
}: {
  notification: Record<string, unknown>;
  onChange: (value: Record<string, unknown> | undefined) => void;
  recipients: string[];
  suggestions: string[];
  colorTags: string[];
}) {
  const entries = Object.entries(notification).filter(([recipient]) => recipient !== "enabled");
  const gate = notification.enabled;
  const catalog = useContext(RuleCatalog);

  function setRecipient(recipient: string, config: unknown) {
    onChange(withKey(notification, recipient, config));
  }

  return (
    <div className="stack tight">
      {entries.map(([recipient, config]) => {
        const message = typeof config === "string" ? config : String((config as { message?: string })?.message ?? "");
        const enabled = typeof config === "string" ? undefined : (config as { enabled?: unknown })?.enabled;
        const named = typeof config === "object" && config !== null && "key" in config;
        const key = named ? String((config as { key?: unknown }).key ?? "") : "";
        const picked = catalog?.notifications.find((item) => item.key === key);
        const withEnabled = (next: Record<string, unknown>) => (enabled === undefined ? next : { ...next, enabled });
        return (
          <div key={recipient} className="panel sunken">
            <div className="panel-head">
              <select
                className="input input-narrow"
                aria-label="Who receives the message"
                value={recipient}
                onChange={(event) => {
                  const next = withKey(notification, recipient, undefined);
                  onChange(withKey(next, event.target.value, config));
                }}
              >
                {/* a recipient that already has a message is not offered: picking it replaced that message */}
                {[...new Set([recipient, ...recipients])]
                  .filter((option) => option === recipient || !(option in notification))
                  .map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
              </select>
              <button
                type="button"
                className="button quiet small"
                aria-label={`Remove the message to ${recipient}`}
                onClick={() => setRecipient(recipient, undefined)}
              >
                <IconTrash />
              </button>
            </div>
            {named ? (
              <div className="stack tight">
                <SearchPicker
                  ariaLabel={`The notification sent to ${recipient}`}
                  value={key}
                  placeholder="Pick a notification…"
                  searchPlaceholder="Search a notification: kill, bomb, round…"
                  onChange={(next) => setRecipient(recipient, withEnabled({ key: next }))}
                  options={catalogOptions(catalog?.notifications ?? [])}
                />
                {picked ? (
                  <div className="message-preview-box">
                    <MessagePreview
                      text={isBranches(picked.value)
                        ? valueText("else" in picked.value[picked.value.length - 1]
                          ? picked.value[picked.value.length - 1].else : picked.value[0].then)
                        : valueText(picked.value)}
                    />
                    {isBranches(picked.value) && <span className="muted"> · one of {picked.value.length} cases</span>}
                  </div>
                ) : key ? (
                  <p className="field-error">This server has no notification '{key}'.</p>
                ) : null}
                <span className="field-hint">
                  The messages of the{" "}
                  <Link to={`/servers/${catalog?.serverRef ?? ""}/notifications`} target="_blank" rel="noreferrer">
                    Notifications page
                  </Link>
                  . For a new one, create it there first, then pick it here.{" "}
                  <button type="button" className="button quiet small" onClick={() => setRecipient(recipient, withEnabled({ message: "" }))}>
                    Write the text here instead
                  </button>
                </span>
              </div>
            ) : (
            <>
            {catalog && catalog.notifications.length > 0 && (
              <button
                type="button"
                className="button ghost small"
                onClick={() => setRecipient(recipient, withEnabled({ key: "" }))}
              >
                Use a notification of the Notifications page
              </button>
            )}
            <textarea
              className="input mono"
              rows={2}
              aria-label={`Message to ${recipient}`}
              placeholder="{green}+{variables.attacker_kills_change} kills, {attacker.name}!"
              value={message}
              onChange={(event) =>
                setRecipient(
                  recipient,
                  enabled === undefined ? event.target.value : { message: event.target.value, enabled },
                )
              }
            />
            <div className="token-list" style={{ marginTop: "0.4rem" }}>
              {colorTags.slice(0, 10).map((tag) => (
                <button
                  key={tag}
                  type="button"
                  className="token"
                  title={`Insert the ${tag} colour`}
                  onClick={() =>
                    setRecipient(
                      recipient,
                      enabled === undefined ? `${message}{${tag}}` : { message: `${message}{${tag}}`, enabled },
                    )
                  }
                >
                  {tag}
                </button>
              ))}
              {suggestions.slice(0, 6).map((name) => (
                <button
                  key={name}
                  type="button"
                  className="token"
                  title={`Insert ${name}`}
                  onClick={() =>
                    setRecipient(
                      recipient,
                      enabled === undefined ? `${message}{${name}}` : { message: `${message}{${name}}`, enabled },
                    )
                  }
                >
                  {name}
                </button>
              ))}
            </div>
            </>
            )}
            <Field
              label="Only send it when"
              hint="An expression, or empty for always. Evaluated per recipient."
            >
              <ExpressionField
                label={`Condition for the message to ${recipient}`}
                placeholder="always"
                value={enabled}
                suggestions={suggestions}
                onChange={(next) => {
                  const base: Record<string, unknown> = named ? { key } : { message };
                  setRecipient(
                    recipient,
                    next === "" || next === undefined ? (named ? base : message) : { ...base, enabled: next },
                  );
                }}
              />
            </Field>
          </div>
        );
      })}

      <div className="row">
        <select
          className="input input-narrow"
          aria-label="Add a message"
          value=""
          onChange={(event) =>
            event.target.value && setRecipient(event.target.value, catalog && catalog.notifications.length ? { key: "" } : "")}
        >
          <option value="">Add a message…</option>
          {recipients
            .filter((recipient) => !(recipient in notification))
            .map((recipient) => (
              <option key={recipient} value={recipient}>
                {recipient}
              </option>
            ))}
        </select>
        {entries.length > 0 && (
          <div style={{ flex: "1 1 12rem", minWidth: 0 }}>
            <ExpressionField
              label="Send none of these messages unless"
              placeholder="all of them, always"
              value={gate}
              suggestions={suggestions}
              onChange={(next) =>
                onChange(withKey(notification, "enabled", next === "" || next === undefined ? undefined : next))
              }
            />
          </div>
        )}
      </div>
    </div>
  );
}

/* ======================================================================================
 * One event's rule
 * ==================================================================================== */

function EventRuleCard({
  eventName,
  spec,
  reference,
  entityTypeCode,
  isPlayerType,
  onRename,
  onChange,
  onRemove,
  onEditAsJson,
  taken,
}: {
  eventName: string;
  /** The events the other cards already react to: picking one of them merged the two rules into one. */
  taken: string[];
  spec: unknown;
  reference: RuleReference | null;
  entityTypeCode: string;
  isPlayerType: boolean;
  onRename: (next: string) => void;
  onChange: (spec: unknown) => void;
  onRemove: () => void;
  onEditAsJson: () => void;
}) {
  const event = reference?.events.find((candidate) => candidate.event_name === eventName);
  const suggestions = useMemo(
    () => suggestionsFor(reference, eventName, entityTypeCode),
    [reference, eventName, entityTypeCode],
  );

  if (!isSimpleBlock(spec)) {
    // the honest answer: show it as it is stored and point at the JSON tab, rather than approximate it
    return (
      <div className="panel">
        <div className="panel-head">
          <div>
            <strong className="mono">{eventName}</strong>
            <Badge tone="warn">beyond the form</Badge>
          </div>
          <div className="row">
            <button type="button" className="button ghost small" onClick={onEditAsJson}>
              Edit as JSON
            </button>
            <button type="button" className="button quiet small" onClick={onRemove} aria-label="Remove this rule">
              <IconTrash />
            </button>
          </div>
        </div>
        <p className="field-hint">
          This rule uses a shape the form cannot show without rewriting it — several blocks for one event, a
          condition inside a value, or a <code>variable</code> wrapper. It works exactly as it is; edit it in the
          JSON tab.
        </p>
        <pre style={{ maxHeight: "14rem", overflow: "auto" }}>{JSON.stringify(spec, null, 2)}</pre>
      </div>
    );
  }

  const block = spec;
  const present = OPERATIONS.filter((operation) => operation in block);
  const missing = OPERATIONS.filter((operation) => !(operation in block));
  const roleOptions = Object.entries(event?.roles ?? {})
    .filter(([, typeCode]) => typeCode === entityTypeCode)
    .map(([role]) => role);
  const variables = (block.variables ?? {}) as Record<string, unknown>;
  const notification = (block.notification ?? {}) as Record<string, unknown>;
  const recipients = ["broadcast", ...(isPlayerType ? ["this"] : []), ...(event?.player_roles ?? [])];

  return (
    <div className="panel">
      <div className="panel-head">
        <div className="row">
          <select
            className="input"
            style={{ maxWidth: "15rem" }}
            aria-label="Which event this rule reacts to"
            value={eventName}
            onChange={(changed) => onRename(changed.target.value)}
          >
            {!reference?.events.some((candidate) => candidate.event_name === eventName) && (
              <option value={eventName}>{eventName} (not on this server)</option>
            )}
            {(reference?.events ?? [])
              .filter((candidate) => candidate.event_name === eventName || !taken.includes(candidate.event_name))
              .map((candidate) => (
                <option key={candidate.event_name} value={candidate.event_name}>
                  {candidate.event_name}
                  {candidate.is_active ? "" : " (inactive)"}
                </option>
              ))}
          </select>
          {event && Object.keys(event.roles).length > 0 && (
            <span className="row">
              {Object.entries(event.roles).map(([role, typeCode]) => (
                <Badge key={role} tone={typeCode === entityTypeCode ? "info" : "neutral"}>
                  {role}: {typeCode}
                </Badge>
              ))}
            </span>
          )}
        </div>
        <button type="button" className="button quiet small" onClick={onRemove} aria-label="Remove this rule">
          <IconTrash />
        </button>
      </div>

      {event && Object.keys(event.fields).length > 0 && (
        <p className="field-hint">
          Payload: {Object.keys(event.fields).map((field) => `event.${field}`).join(", ")}
        </p>
      )}
      {!event && (
        <p className="field-hint">
          This server has no event called <code>{eventName}</code> (yet). The rule is kept and starts working as
          soon as a plugin registers it.
        </p>
      )}

      <div className="field-row">
        <Field
          label="Which participant it applies to"
          hint={
            roleOptions.length > 1
              ? "This event has several participants of this type: pick one."
              : "Leave it automatic unless the event has two participants of this type."
          }
        >
          <select
            className="input"
            aria-label="Role"
            value={block.role ?? ""}
            onChange={(changed) => onChange(withKey(block, "role", changed.target.value || undefined))}
          >
            <option value="">Automatic</option>
            {roleOptions.map((role) => (
              <option key={role} value={role}>
                {role}
              </option>
            ))}
            {isPlayerType && <option value="this">this (every player online)</option>}
            {block.role && !roleOptions.includes(block.role) && block.role !== "this" && (
              <option value={block.role}>{block.role}</option>
            )}
          </select>
        </Field>
      </div>

      <h4>What it does</h4>
      <div className="stack tight">
        {present.map((operation) => (
          <OperationEditor
            key={operation}
            operation={operation}
            value={block[operation]}
            suggestions={suggestions}
            onChange={(next) => onChange(withKey(block, operation, next))}
            onRemove={() => onChange(withKey(block, operation, undefined))}
          />
        ))}
        {missing.length > 0 && (
          <div className="row">
            {missing.map((operation) => (
              <button
                key={operation}
                type="button"
                className="button ghost small"
                onClick={() => onChange(withKey(block, operation, 1))}
              >
                <IconPlus /> {operation}
              </button>
            ))}
          </div>
        )}
      </div>

      <h4>Values it works out first</h4>
      <div className="stack tight">
        {Object.entries(variables).map(([name, expression]) => (
          <div key={name} className="row nowrap" style={{ alignItems: "flex-start" }}>
            <KeyInput
              maxWidth="10rem"
              label={`Name of the value ${name}`}
              value={name}
              taken={Object.keys(variables)}
              onRename={(next) => onChange(withKey(block, "variables", renameKey(variables, name, next)))}
            />
            <div style={{ flex: "1 1 12rem", minWidth: 0 }}>
              <ExpressionField
                label={`Expression of ${name}`}
                value={expression}
                suggestions={suggestions}
                onChange={(next) => onChange(withKey(block, "variables", withKey(variables, name, next)))}
              />
            </div>
            <button
              type="button"
              className="button quiet small"
              aria-label={`Remove ${name}`}
              onClick={() => {
                const next = withKey(variables, name, undefined);
                onChange(withKey(block, "variables", Object.keys(next).length ? next : undefined));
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
            onClick={() =>
              onChange(withKey(block, "variables", { ...variables, [freeKey("value", Object.keys(variables))]: "1" }))
            }
          >
            <IconPlus /> Add a value
          </button>
          <span className="field-hint">
            Computed once per event and readable as <code>variables.&lt;name&gt;</code> by the rules of this same
            event — including a message.
          </span>
        </div>
      </div>

      <h4>What it tells players</h4>
      <NotificationEditor
        notification={notification}
        recipients={recipients}
        suggestions={["variables", ...suggestions]}
        colorTags={reference?.color_tags ?? []}
        onChange={(next) =>
          onChange(withKey(block, "notification", next && Object.keys(next).length ? next : undefined))
        }
      />
    </div>
  );
}

/* ======================================================================================
 * The editor
 * ==================================================================================== */

export default function ValueConfigEditor(props: Parameters<typeof ValueConfigEditorForm>[0]) {
  // the server's formulas and notifications: the pickers of the rule (servers.manage reads them; without it the
  // fields stay free text)
  const formulas = useApi<FormulaListing>(serverPath(props.serverRef, "/formulas"));
  const notifications = useApi<FormulaListing>(serverPath(props.serverRef, "/notifications"));
  const catalog = useMemo(
    () => ({ serverRef: props.serverRef, formulas: formulas.data?.items ?? [], notifications: notifications.data?.items ?? [] }),
    [props.serverRef, formulas.data, notifications.data],
  );
  return (
    <RuleCatalog.Provider value={catalog}>
      <ValueConfigEditorForm {...props} />
    </RuleCatalog.Provider>
  );
}

function ValueConfigEditorForm({
  serverRef,
  entityTypeCode,
  isPlayerType = false,
  kind,
  value,
  onChange,
  reference,
  categoryGroups = [],
}: {
  serverRef: string;
  entityTypeCode: string;
  isPlayerType?: boolean;
  kind: RuleKind;
  value: ValueConfig;
  onChange: (value: ValueConfig) => void;
  reference: RuleReference | null;
  /** The category groups this type's stats already use: what the category block's "within" field suggests. */
  categoryGroups?: string[];
}) {
  const [view, setView] = useState<"form" | "json">("form");
  const [check, setCheck] = useState<RuleCheck | null>(null);
  const [checking, setChecking] = useState(false);

  const events = (value.events ?? {}) as Record<string, unknown>;
  const removedEvents = useRef<ValueConfig["events"]>(undefined);
  const types = kind === "info" ? (reference?.info_types ?? []) : (reference?.stat_types ?? []);
  const derived = typeof value.formula === "string";

  async function runCheck() {
    setChecking(true);
    try {
      setCheck(await api.post<RuleCheck>(serverPath(serverRef, "/rule-check"), { value_config: value }, { kind }));
    } catch (caught) {
      setCheck({ valid: false, error: errorText(caught) });
    } finally {
      setChecking(false);
    }
  }

  const checkButton = (
    <button type="button" className="button ghost small" onClick={runCheck} disabled={checking}>
      {checking ? "Checking…" : "Check"}
    </button>
  );

  return (
    <div className="stack">
      <div className="row between">
        <Tabs
          label="How to edit the rule"
          asSwitch
          value={view}
          onChange={setView}
          options={[
            { value: "form", label: "Form" },
            { value: "json", label: "JSON" },
          ]}
        />
        {view === "form" && checkButton}
      </div>

      {check && (
        <div className={`notice ${check.valid ? "success" : "danger"} flush-bottom`} role="status">
          {check.valid ? (
            <>
              <strong>Valid.</strong>{" "}
              {check.events?.length ? `Reacts to ${check.events.join(", ")}.` : "No event rule: nothing changes it."}
              {check.unknown_events?.length ? (
                <span className="muted">
                  {" "}
                  This server has no {check.unknown_events.join(", ")} yet, so those parts stay dormant.
                </span>
              ) : null}
            </>
          ) : (
            <>
              <strong>Not valid.</strong> {check.error}
            </>
          )}
        </div>
      )}

      {view === "json" ? (
        <JsonEditor
          title="The whole value_config, as the daemon stores it"
          tall
          label="value_config as JSON"
          value={value}
          actions={checkButton}
          validate={(next) => (isPlainObject(next) ? null : "value_config must be a JSON object")}
          onChange={(next) => onChange(next as ValueConfig)}
        />
      ) : (
        <>
          <div className="field-row">
            <Field label="Type" hint="Which column the value lives in. Changing it on a live stat re-reads the stored values.">
              <select
                className="input"
                aria-label="Value type"
                value={String(value.type ?? "int")}
                onChange={(event) => onChange(withKey(value, "type", event.target.value))}
              >
                {(types.length ? types : ["int", "float", "string", "bool"]).map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Starting value" hint="What an entity has before anything changes it.">
              <ExpressionField
                label="Starting value"
                numeric={value.type === "int" || value.type === "float"}
                placeholder="0"
                value={value.initial ?? (value.type === "string" ? "" : 0)}
                suggestions={[]}
                onChange={(next) => onChange(withKey(value, "initial", next))}
              />
            </Field>
            {kind === "stat" && (value.type === "int" || value.type === "float") && (
              <>
                <Field label="Never below" hint="A number or an expression. Empty for no floor.">
                  <ExpressionField
                    label="Minimum"
                    numeric
                    placeholder="no floor"
                    value={value.min}
                    suggestions={(reference?.config_keys ?? []).map((key) => `config.${key}`)}
                    onChange={(next) => onChange(withKey(value, "min", next === "" ? undefined : next))}
                  />
                </Field>
                <Field label="Never above" hint="A number or an expression. Empty for no ceiling.">
                  <ExpressionField
                    label="Maximum"
                    numeric
                    placeholder="no ceiling"
                    value={value.max}
                    suggestions={(reference?.config_keys ?? []).map((key) => `config.${key}`)}
                    onChange={(next) => onChange(withKey(value, "max", next === "" ? undefined : next))}
                  />
                </Field>
              </>
            )}
          </div>

          {/* What the stat is ABOUT, which is a fact about the stat rather than a rule for an event - so it
              sits here and not in a card below. It is also the only way a favourite can exist (#199). */}
          {kind === "stat" && (
            <>
              <h4 className="flush">What it is about</h4>
              <CategoryField
                serverRef={serverRef}
                entityTypeCode={entityTypeCode}
                reference={reference}
                groups={categoryGroups}
                valueType={value.type}
                value={(value.category as StatCategory | null | undefined) ?? null}
                onChange={(next) => onChange(withKey(value, "category", next ?? undefined))}
              />
            </>
          )}

          {kind === "stat" && (
            <SwitchRow
              label="Computed from the other stats"
              hint="A derived stat is worked out on every read from a formula and stores nothing, so it cannot also react to events."
              checked={derived}
              onChange={(on) => {
                if (!on) {
                  // back to stored: the event rules the switch removed come back instead of being lost
                  const restored = removedEvents.current;
                  removedEvents.current = undefined;
                  onChange(withKey(withKey(value, "formula", undefined), "events", restored));
                  return;
                }
                removedEvents.current = value.events;
                // a formula this type can actually evaluate, rather than a key from another game's pack
                const own = reference?.entity_types.find((candidate) => candidate.code === entityTypeCode);
                const first = own?.stats.find((candidate) => !candidate.is_derived && candidate.type !== "string");
                onChange(
                  withKey(withKey(value, "events", undefined), "formula", first ? `stats.${first.stat_key}` : "0"),
                );
              }}
            />
          )}

          {derived ? (
            <Field
              label="Formula"
              hint="Reads stats.<key>, infos.<key> and config.*, and is recomputed on every read."
            >
              <ExpressionField
                label="Formula"
                placeholder="stats.kills / max(1, stats.deaths)"
                value={value.formula}
                suggestions={[
                  ...(reference?.entity_types
                    .find((candidate) => candidate.code === entityTypeCode)
                    ?.stats.filter((stat) => !stat.is_derived)
                    .map((stat) => `stats.${stat.stat_key}`) ?? []),
                  ...(reference?.config_keys ?? []).map((key) => `config.${key}`),
                  ...(reference?.functions ?? []).map((name) => `${name}()`),
                ]}
                onChange={(next) => onChange(withKey(value, "formula", next))}
              />
            </Field>
          ) : (
            <>
              <div className="row between">
                <h4 className="flush">When it changes</h4>
                <div className="row">
                  {Object.keys(events).length === 0 && (
                    <span className="field-hint">
                      Nothing changes this {kind} yet — add the event it should react to.
                    </span>
                  )}
                  <select
                    className="input input-narrow"
                    aria-label="Add a rule for an event"
                    value=""
                    onChange={(event) => {
                      if (!event.target.value) return;
                      onChange(withKey(value, "events", { ...events, [event.target.value]: { increment: 1 } }));
                    }}
                  >
                    <option value="">Add an event…</option>
                    {(reference?.events ?? [])
                      .filter((candidate) => !(candidate.event_name in events))
                      .map((candidate) => (
                        <option key={candidate.event_name} value={candidate.event_name}>
                          {candidate.event_name}
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              <div className="stack">
                {Object.entries(events).map(([eventName, spec]) => (
                  <EventRuleCard
                    key={eventName}
                    eventName={eventName}
                    taken={Object.keys(events).filter((other) => other !== eventName)}
                    spec={spec}
                    reference={reference}
                    entityTypeCode={entityTypeCode}
                    isPlayerType={isPlayerType}
                    onEditAsJson={() => setView("json")}
                    onRename={(next) =>
                      next !== eventName && onChange(withKey(value, "events", renameKey(events, eventName, next)))
                    }
                    onChange={(next) => onChange(withKey(value, "events", withKey(events, eventName, next)))}
                    onRemove={() => {
                      const next = withKey(events, eventName, undefined);
                      onChange(withKey(value, "events", Object.keys(next).length ? next : undefined));
                    }}
                  />
                ))}
              </div>
            </>
          )}

          {reference && (
            <details>
              <summary className="muted">What an expression can read</summary>
              <div className="stack tight" style={{ marginTop: "0.6rem" }}>
                {reference.context.map((scope) => (
                  <div key={scope.name} className="row">
                    <Chip>
                      <code>{scope.name}</code>
                    </Chip>
                    <span className="field-hint">{scope.description}</span>
                  </div>
                ))}
                <p className="field-hint flush">
                  In a message, <code>{"{expression}"}</code> is replaced by its value and{" "}
                  <code>{"{green}"}</code> by a colour. After a change you also get{" "}
                  {reference.change_variables.map((entry) => entry.name).join(", ")}.
                </p>
                <p className="field-hint flush">
                  Functions: {reference.functions.join(", ")}.
                </p>
              </div>
            </details>
          )}
        </>
      )}
    </div>
  );
}
