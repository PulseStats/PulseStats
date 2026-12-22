/**
 * The value of a formula, and the two ways it is edited.
 *
 * A value is a number, an expression (`2 if event.headshot else 1`) or **if / elif / else branches**, written like a
 * rule's `increment`:
 *
 *     [{"if": "event.headshot", "then": 2, "label": "Headshot"}, {"elif": "...", "then": "..."}, {"else": 1}]
 *
 * - **FormulaValueEditor** (Advanced mode) writes it as a number, as branches (one row per case: a condition, a value
 *   and an optional label, then the else) or as the expression itself. An old one-line `a if b else c if d else e`
 *   opens as branches.
 * - **SimpleValueEditor** (Normal mode) only changes numbers: a number, or the numbers of the branches, each named by
 *   its label (or its condition). What is worked out by an expression is shown, not edited.
 */
import { useRef, useState } from "react";

import { IconPlus, IconTrash } from "./icons";
import { MessageField } from "./MessageEditor";
import { Field, Tabs, formatValue } from "./ui";

export type ValueMode = "number" | "branches" | "expression";

/** One branch as the API sends and takes it: exactly one of if / elif / else, a then, and an optional label. */
export interface BranchItem {
  if?: string | boolean;
  elif?: string | boolean;
  elseif?: string | boolean;
  else?: string | number | boolean;
  then?: string | number | boolean;
  label?: string;
}

export type FormulaValue = string | number | boolean | BranchItem[];

/** A branch as the editor holds it: text fields. */
export interface Row {
  when: string;
  then: string;
  label: string;
}

export interface Rows {
  rows: Row[];
  otherwise: string;
  otherwiseLabel: string;
}

const NUMBER = /^-?\d+(\.\d+)?$/;

/** A one-line `a if c1 else b if c2 else d`, split at its top-level if / else (old values were written so). */
interface Branch {
  when: string;
  then: string;
}

interface Conditions {
  branches: Branch[];
  otherwise: string;
}

export function isBranches(value: unknown): value is BranchItem[] {
  return (
    Array.isArray(value) &&
    value.length > 0 &&
    value.every(
      (item) => item && typeof item === "object" && ["if", "elif", "elseif", "else"].filter((key) => key in item).length === 1,
    )
  );
}

/** A value as the text of a field: an expression as it is written, a number as the number. */
export function valueText(value: unknown): string {
  return typeof value === "string" ? value : value === undefined || value === null ? "" : formatValue(value);
}

/** What was typed, as the value it is: a number, true / false, or the expression as text. */
export function typedValue(raw: string): string | number | boolean {
  const text = raw.trim();
  if (text === "true" || text === "false") return text === "true";
  if (NUMBER.test(text)) return Number(text);
  return text;
}

export function isNumber(value: unknown): value is number {
  return typeof value === "number" || (typeof value === "string" && NUMBER.test(value.trim()));
}

/** Where `word` (" if ", " else ") stands at the top level of `text`, from `from`: -1 when nowhere. */
function topLevel(text: string, word: string, from = 0): number {
  let depth = 0;
  let quote: string | null = null;
  for (let index = from; index < text.length; index++) {
    const char = text[index];
    if (quote) {
      if (char === "\\") index++;
      else if (char === quote) quote = null;
      continue;
    }
    if (char === "'" || char === '"') quote = char;
    else if (char === "(" || char === "[" || char === "{") depth++;
    else if (char === ")" || char === "]" || char === "}") depth--;
    else if (depth === 0 && text.startsWith(word, index)) return index;
  }
  return -1;
}

/** The text without the brackets that wrap all of it: "(a if b else c)" is "a if b else c". */
function unwrap(text: string): string {
  let value = text.trim();
  while (value.startsWith("(") && value.endsWith(")")) {
    const inner = value.slice(1, -1);
    // "(a) + (b)" starts and ends with brackets that are not one pair
    let depth = 0;
    let paired = true;
    for (const char of inner) {
      if (char === "(") depth++;
      else if (char === ")" && --depth < 0) {
        paired = false;
        break;
      }
    }
    if (!paired || depth !== 0) break;
    value = inner.trim();
  }
  return value;
}

/** `a if c1 else b if c2 else d` as rows, or null when it is not one (no top-level ` if `). */
export function parseConditions(expression: string): Conditions | null {
  const branches: Branch[] = [];
  let rest = unwrap(expression);
  for (;;) {
    const at = topLevel(rest, " if ");
    if (at < 0) break;
    const otherwise = topLevel(rest, " else ", at + 4);
    if (otherwise < 0) return null;
    branches.push({ then: unwrap(rest.slice(0, at)), when: unwrap(rest.slice(at + 4, otherwise)) });
    rest = rest.slice(otherwise + 6).trim();
  }
  return branches.length ? { branches, otherwise: unwrap(rest) } : null;
}

function part(text: string): string {
  const value = text.trim();
  return topLevel(value, " if ") >= 0 ? `(${value})` : value;
}

/** The rows as the expression they stand for. */
export function composeConditions(conditions: Conditions): string {
  return [
    ...conditions.branches.map((branch) => `${part(branch.then)} if ${part(branch.when)} else`),
    part(conditions.otherwise),
  ].join(" ");
}

/** Branches (or an old one-line `a if b else c`) as rows, null when the value is neither. */
export function rowsOf(value: unknown): Rows | null {
  if (isBranches(value)) {
    const last = value[value.length - 1];
    const hasElse = "else" in last;
    const conditions = hasElse ? value.slice(0, -1) : value;
    return {
      rows: conditions.map((item) => ({
        when: valueText(item.if ?? item.elif ?? item.elseif),
        then: valueText(item.then),
        label: item.label ?? "",
      })),
      otherwise: hasElse ? valueText(last.else) : "",
      otherwiseLabel: hasElse ? (last.label ?? "") : "",
    };
  }
  if (typeof value === "string") {
    const parsed = parseConditions(value);
    if (parsed)
      return {
        rows: parsed.branches.map((branch) => ({ when: branch.when, then: branch.then, label: "" })),
        otherwise: parsed.otherwise,
        otherwiseLabel: "",
      };
  }
  return null;
}

/** The rows as the branches the API takes; `text`: a notification's, whose values are messages kept as written. */
export function branchesOf(rows: Rows, text = false): BranchItem[] {
  const branches: BranchItem[] = rows.rows.map((row, index) => {
    const item: BranchItem = index === 0 ? { if: row.when.trim() } : { elif: row.when.trim() };
    item.then = text ? row.then : typedValue(row.then);
    if (row.label.trim()) item.label = row.label.trim();
    return item;
  });
  const otherwise: BranchItem = { else: text ? rows.otherwise : typedValue(rows.otherwise) };
  if (rows.otherwiseLabel.trim()) otherwise.label = rows.otherwiseLabel.trim();
  return [...branches, otherwise];
}

/** Branches as the JSON a pack holds them in, laid out like the packs (4 spaces). */
export function branchesJson(value: BranchItem[]): string {
  return JSON.stringify(value, null, 4);
}

/** The value written on lines, for reading: each branch on its own. */
export function valueLines(value: unknown): string[] {
  if (!isBranches(value)) return [valueText(value)];
  return value.map((item, index) => {
    if ("else" in item) return `else: ${valueText(item.else)}`;
    const word = index === 0 ? "if" : "elif";
    return `${word} ${valueText(item.if ?? item.elif ?? item.elseif)}: ${valueText(item.then)}`;
  });
}

/** The way a value is best edited: a number as a number, branches (or `a if b else c`) as branches, the rest as text. */
export function modeOf(value: unknown): ValueMode {
  if (typeof value === "number" || typeof value === "boolean") return "number";
  if (isBranches(value)) return "branches";
  const text = valueText(value).trim();
  if (text === "" || NUMBER.test(text)) return "number";
  return parseConditions(text) ? "branches" : "expression";
}

/** What is missing before the value can be saved, or null. */
export function valueProblem(value: unknown): string | null {
  if (typeof value === "number" || typeof value === "boolean") return null;
  if (Array.isArray(value)) {
    const rows = rowsOf(value);
    if (!rows) return "Every branch needs an if or an elif, and an else last.";
    if (rows.rows.some((row) => !row.when.trim() || !row.then.trim())) return "Every case needs a condition and a value.";
    return rows.otherwise.trim() ? null : "Say what the value is otherwise.";
  }
  return typeof value === "string" && value.trim() ? null : "Write a value.";
}

const EMPTY_ROWS: Rows = { rows: [{ when: "", then: "", label: "" }], otherwise: "", otherwiseLabel: "" };

/** Advanced mode: the value as a number, if / elif / else branches or an expression. */
export default function FormulaValueEditor({
  value,
  onChange,
  packValue,
  text = false,
}: {
  value: FormulaValue | "";
  /** The value, and what is missing before it can be saved (null: nothing). */
  onChange: (value: FormulaValue | "", problem: string | null) => void;
  /** The pack's value of a pack formula, shown under the editor. */
  packValue?: unknown;
  /** A notification's: its values are chat messages (the first tab is "Text", nothing is read as a number). */
  text?: boolean;
}) {
  const [mode, setMode] = useState<ValueMode>(() => (text ? (isBranches(value) ? "branches" : "number") : modeOf(value)));
  const [rows, setRows] = useState<Rows>(() => (text ? (isBranches(value) ? rowsOf(value) : null) : rowsOf(value)) ?? EMPTY_ROWS);
  const [raw, setRaw] = useState(() => (isBranches(value) ? "" : valueText(value)));
  const textValues = text;
  // which way the picked tab's panel slides in: from the right for a tab further along, from the left for one before
  const direction = useRef<"forward" | "back">("forward");

  function emitRaw(text: string, nextMode: ValueMode) {
    setRaw(text);
    if (textValues && nextMode === "number") {
      onChange(text, text.length > 1024 ? "A message is at most 1024 characters." : null);
      return;
    }
    if (nextMode === "number") {
      onChange(NUMBER.test(text.trim()) ? Number(text.trim()) : text, NUMBER.test(text.trim()) ? null : "A number, such as 10 or -2.5.");
    } else if (text.trim().startsWith("[")) {
      // branches written as the pack writes them: the JSON list of if / elif / else
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch (caught) {
        onChange(text, `Not valid JSON: ${(caught as Error).message}`);
        return;
      }
      if (!isBranches(parsed)) {
        onChange(text, 'A list of branches: [{"if": ..., "then": ...}, {"elif": ...}, {"else": ...}].');
        return;
      }
      onChange(parsed, valueProblem(parsed));
    } else {
      onChange(text, text.trim() ? null : "Write the expression.");
    }
  }

  function update(next: Rows) {
    setRows(next);
    const branches = branchesOf(next, textValues);
    onChange(branches, textValues ? (next.rows.some((row) => !row.when.trim()) ? "Every case needs a condition." : null)
      : valueProblem(branches));
  }

  function switchTo(next: ValueMode) {
    const order: ValueMode[] = ["number", "branches", "expression"];
    direction.current = order.indexOf(next) < order.indexOf(mode) ? "back" : "forward";
    if (next === "branches") {
      // what was there becomes the else of a first case, unless it already is branches
      const start = rowsOf(isBranches(value) ? value : raw) ?? { ...EMPTY_ROWS, otherwise: raw.trim() };
      setMode(next);
      update(start);
      return;
    }
    let text = raw;
    if (mode === "branches") {
      // the branches as the pack writes them, one key per line - not squeezed into one `a if b else c` line
      text = next === "expression" ? branchesJson(branchesOf(rows, textValues)) : textValues ? rows.otherwise : "";
    }
    if (next === "number" && !textValues && !NUMBER.test(text.trim())) text = "";
    setMode(next);
    emitRaw(text, next);
  }

  function setRow(index: number, change: Partial<Row>) {
    update({ ...rows, rows: rows.rows.map((row, at) => (at === index ? { ...row, ...change } : row)) });
  }

  function move(index: number, by: number) {
    const next = [...rows.rows];
    const [row] = next.splice(index, 1);
    next.splice(index + by, 0, row);
    update({ ...rows, rows: next });
  }

  return (
    <div className="formula-value">
      <Tabs
        asSwitch
        label="How the value is written"
        value={mode}
        onChange={switchTo}
        options={[
          { value: "number", label: textValues ? "Text" : "Number" },
          { value: "branches", label: "If / elif / else" },
          { value: "expression", label: textValues ? "JSON" : "Expression" },
        ]}
      />

      <div key={mode} className="tab-panel-in" data-direction={direction.current}>
      {mode === "number" && textValues && (
        <MessageField id="formula-text" label="Message" value={raw} source={valueText(packValue) || raw} onChange={(next) => emitRaw(next, "number")} />
      )}
      {mode === "number" && !textValues && (
        <Field label="Value" htmlFor="formula-number" hint="Negative takes points away.">
          <input
            id="formula-number"
            className="input"
            inputMode="decimal"
            value={raw}
            onChange={(event) => emitRaw(event.target.value, "number")}
          />
        </Field>
      )}

      {mode === "branches" && (
        <div className="formula-branches">
          <p className="field-hint">
            The first case whose condition is true gives the value. A condition or a value reads the event:{" "}
            <code>event.headshot</code>, <code>attacker.stats.skill</code>, <code>weapon.infos.multiplier</code>,{" "}
            <code>config.SkillMaxChange</code>... The label is what Normal mode shows instead of the condition.
          </p>
          {rows.rows.map((row, index) => (
            <div key={index} className="formula-branch">
              <span className="formula-word">{index === 0 ? "if" : "elif"}</span>
              <input
                className="input mono"
                aria-label={`Condition ${index + 1}`}
                placeholder="event.headshot"
                spellCheck={false}
                value={row.when}
                onChange={(event) => setRow(index, { when: event.target.value })}
              />
              <span className="formula-word">then</span>
              <input
                className="input mono"
                aria-label={`Value when condition ${index + 1} is true`}
                placeholder="2"
                spellCheck={false}
                value={row.then}
                onChange={(event) => setRow(index, { then: event.target.value })}
              />
              <div className="row nowrap">
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Move case ${index + 1} up`}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Move case ${index + 1} down`}
                  disabled={index === rows.rows.length - 1}
                  onClick={() => move(index, 1)}
                >
                  ↓
                </button>
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Remove case ${index + 1}`}
                  disabled={rows.rows.length === 1}
                  onClick={() => update({ ...rows, rows: rows.rows.filter((_, at) => at !== index) })}
                >
                  <IconTrash />
                </button>
              </div>
              <input
                className="input formula-label"
                aria-label={`Label of case ${index + 1}`}
                placeholder="Label (optional): Headshot"
                maxLength={128}
                value={row.label}
                onChange={(event) => setRow(index, { label: event.target.value })}
              />
            </div>
          ))}
          <button
            type="button"
            className="button ghost small"
            onClick={() => update({ ...rows, rows: [...rows.rows, { when: "", then: "", label: "" }] })}
          >
            <IconPlus /> Add an elif
          </button>
          <div className="formula-branch">
            <span className="formula-word">else</span>
            <input
              className="input mono formula-otherwise"
              aria-label="Value otherwise"
              placeholder="1"
              spellCheck={false}
              value={rows.otherwise}
              onChange={(event) => update({ ...rows, otherwise: event.target.value })}
            />
            <input
              className="input formula-label"
              aria-label="Label of the else"
              placeholder="Label (optional): Any other kill"
              maxLength={128}
              value={rows.otherwiseLabel}
              onChange={(event) => update({ ...rows, otherwiseLabel: event.target.value })}
            />
          </div>
        </div>
      )}

      {mode === "expression" && (
        <Field
          label="Expression"
          htmlFor="formula-expression"
          hint={
            <>
              An expression worked out on each event, such as{" "}
              <code>min(int(victim.stats.skill / max(attacker.stats.skill, 1) * 5), config.SkillMaxChange)</code>, or
              branches as the pack's JSON: <code>{'[{"if": "event.headshot", "then": 2}, {"else": 1}]'}</code>.
            </>
          }
        >
          <textarea
            id="formula-expression"
            className="input mono"
            rows={Math.min(24, Math.max(4, raw.split("\n").length + 1))}
            spellCheck={false}
            value={raw}
            onChange={(event) => emitRaw(event.target.value, "expression")}
          />
        </Field>
      )}

      </div>

      {packValue !== undefined && (
        <div className="field-hint">
          The pack's:
          <pre className="formula-lines">{isBranches(packValue) ? branchesJson(packValue) : valueText(packValue)}</pre>
        </div>
      )}
    </div>
  );
}

/** A case of the value in plain words: its label, or its condition when it has none. */
function caseName(item: BranchItem, index: number): string {
  if (item.label) return item.label;
  if ("else" in item) return index === 0 ? "Always" : "Any other case";
  return `When ${valueText(item.if ?? item.elif ?? item.elseif)}`;
}

/** Whether Normal mode has anything to change in the value: a number, or a branch whose value is a number. */
export function simplyEditable(value: unknown): boolean {
  if (typeof value === "number") return true;
  if (isBranches(value)) return value.some((item) => isNumber("else" in item ? item.else : item.then));
  return isNumber(value);
}

/**
 * Normal mode: only the numbers. A number is a number field; branches are listed one case per line, by label, with a
 * number field where the case's value is a number and "worked out automatically" where it is an expression.
 */
export function SimpleValueEditor({
  value,
  onChange,
}: {
  value: FormulaValue;
  onChange: (value: FormulaValue, problem: string | null) => void;
}) {
  const [texts, setTexts] = useState<string[]>(() =>
    isBranches(value) ? value.map((item) => valueText("else" in item ? item.else : item.then)) : [valueText(value)],
  );

  function set(index: number, text: string) {
    const next = texts.map((old, at) => (at === index ? text : old));
    setTexts(next);
    const problem = next.some((entry, at) => isEditable(at) && !NUMBER.test(entry.trim())) ? "Each value is a number, such as 10 or -2.5." : null;
    if (!isBranches(value)) {
      onChange(NUMBER.test(text.trim()) ? Number(text.trim()) : text, problem);
      return;
    }
    const branches = value.map((item, at) => {
      if (!isEditable(at) || !NUMBER.test(next[at].trim())) return item;
      const number = Number(next[at].trim());
      return "else" in item ? { ...item, else: number } : { ...item, then: number };
    });
    onChange(branches, problem);
  }

  function isEditable(index: number): boolean {
    if (!isBranches(value)) return true;
    const item = value[index];
    return isNumber("else" in item ? item.else : item.then);
  }

  if (!isBranches(value)) {
    return (
      <Field label="Value" htmlFor="formula-simple-number" hint="Negative takes points away.">
        <input
          id="formula-simple-number"
          className="input"
          inputMode="decimal"
          value={texts[0]}
          onChange={(event) => set(0, event.target.value)}
        />
      </Field>
    );
  }

  return (
    <div className="formula-cases">
      {value.map((item, index) => (
        <div key={index} className="formula-case">
          <span className="formula-case-name">{caseName(item, index)}</span>
          {isEditable(index) ? (
            <input
              className="input"
              inputMode="decimal"
              aria-label={caseName(item, index)}
              value={texts[index]}
              onChange={(event) => set(index, event.target.value)}
            />
          ) : (
            <span className="muted" title={valueText("else" in item ? item.else : item.then)}>
              worked out automatically
            </span>
          )}
        </div>
      ))}
    </div>
  );
}
