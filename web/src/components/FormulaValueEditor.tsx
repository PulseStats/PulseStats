/**
 * The value of a formula, written three ways:
 *
 * - **Number**: a number field;
 * - **Conditions**: "if <condition> then <value>" rows and an "otherwise <value>", which is the expression
 *   `a if c1 else b if c2 else d` - the shape of the kill's formulas - so nobody has to write it;
 * - **Expression**: the text itself, for anything the rows cannot say.
 *
 * What it edits is always the expression text (or the number): the conditions are read back out of it by splitting
 * it at its top-level ` if ` / ` else ` (not inside brackets or quotes), so "Points for a kill" opens as its three rows.
 */
import { useState } from "react";

import { IconPlus, IconTrash } from "./icons";
import { Field, Tabs } from "./ui";

export type ValueMode = "number" | "conditions" | "expression";

export interface Branch {
  when: string;
  then: string;
}

export interface Conditions {
  branches: Branch[];
  otherwise: string;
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

/** The way a value is best edited: a number as a number, `a if b else c` as conditions, the rest as text. */
export function modeOf(raw: string): ValueMode {
  const text = raw.trim();
  if (text === "" || /^-?\d+(\.\d+)?$/.test(text)) return "number";
  return parseConditions(text) ? "conditions" : "expression";
}

/** What is missing before the value can be saved, or null. */
export function valueProblem(mode: ValueMode, raw: string, conditions: Conditions): string | null {
  if (mode === "number") return /^-?\d+(\.\d+)?$/.test(raw.trim()) ? null : "A number, such as 10 or -2.5.";
  if (mode === "conditions") {
    if (conditions.branches.some((branch) => !branch.when.trim() || !branch.then.trim()))
      return "Every row needs a condition and a value.";
    return conditions.otherwise.trim() ? null : "Say what it is otherwise.";
  }
  return raw.trim() ? null : "Write the expression.";
}

const EMPTY: Conditions = { branches: [{ when: "", then: "" }], otherwise: "" };

/**
 * Edits `raw` (the number or the expression text): `onChange` always gets the text the value is, whichever way
 * it is being written.
 */
export default function FormulaValueEditor({
  raw,
  onChange,
  packValue,
}: {
  raw: string;
  /** The text the value is, and what is missing before it can be saved (null: nothing). */
  onChange: (raw: string, problem: string | null) => void;
  /** The pack's value of a pack formula, shown under the editor. */
  packValue?: string;
}) {
  const [mode, setMode] = useState<ValueMode>(() => modeOf(raw));
  const [conditions, setConditions] = useState<Conditions>(() => parseConditions(raw) ?? EMPTY);

  function emit(text: string, nextMode: ValueMode, nextConditions: Conditions) {
    onChange(text, valueProblem(nextMode, text, nextConditions));
  }

  function switchTo(next: ValueMode) {
    if (next === "conditions") {
      // what was typed becomes the "otherwise" of a first row, unless it already is conditions
      const parsed = parseConditions(raw);
      const start = parsed ?? { branches: [{ when: "", then: "" }], otherwise: raw.trim() };
      setConditions(start);
      emit(composeConditions(start), next, start);
    } else if (next === "number" && !/^-?\d+(\.\d+)?$/.test(raw.trim())) {
      emit("", next, conditions);
    } else {
      emit(raw, next, conditions);
    }
    setMode(next);
  }

  function update(next: Conditions) {
    setConditions(next);
    emit(composeConditions(next), "conditions", next);
  }

  function setBranch(index: number, change: Partial<Branch>) {
    update({ ...conditions, branches: conditions.branches.map((branch, at) => (at === index ? { ...branch, ...change } : branch)) });
  }

  function move(index: number, by: number) {
    const branches = [...conditions.branches];
    const [branch] = branches.splice(index, 1);
    branches.splice(index + by, 0, branch);
    update({ ...conditions, branches });
  }

  return (
    <div className="formula-value">
      <Tabs
        asSwitch
        label="How the value is written"
        value={mode}
        onChange={switchTo}
        options={[
          { value: "number", label: "Number" },
          { value: "conditions", label: "Conditions" },
          { value: "expression", label: "Expression" },
        ]}
      />

      {mode === "number" && (
        <Field label="Value" htmlFor="formula-number" hint="Negative takes points away.">
          <input
            id="formula-number"
            className="input"
            inputMode="decimal"
            value={raw}
            onChange={(event) => emit(event.target.value, "number", conditions)}
          />
        </Field>
      )}

      {mode === "conditions" && (
        <div className="formula-conditions">
          <p className="field-hint">
            The first row whose condition is true gives the value. A condition or a value reads the event:{" "}
            <code>event.headshot</code>, <code>attacker.stats.skill</code>, <code>weapon.infos.multiplier</code>,{" "}
            <code>server.players</code>, <code>config.SkillMaxChange</code>...
          </p>
          {conditions.branches.map((branch, index) => (
            <div key={index} className="formula-branch">
              <span className="formula-word">{index === 0 ? "If" : "Else if"}</span>
              <input
                className="input mono"
                aria-label={`Condition ${index + 1}`}
                placeholder="event.headshot"
                spellCheck={false}
                value={branch.when}
                onChange={(event) => setBranch(index, { when: event.target.value })}
              />
              <span className="formula-word">then</span>
              <input
                className="input mono"
                aria-label={`Value when condition ${index + 1} is true`}
                placeholder="2"
                spellCheck={false}
                value={branch.then}
                onChange={(event) => setBranch(index, { then: event.target.value })}
              />
              <div className="row nowrap">
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Move row ${index + 1} up`}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Move row ${index + 1} down`}
                  disabled={index === conditions.branches.length - 1}
                  onClick={() => move(index, 1)}
                >
                  ↓
                </button>
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`Remove row ${index + 1}`}
                  disabled={conditions.branches.length === 1}
                  onClick={() => update({ ...conditions, branches: conditions.branches.filter((_, at) => at !== index) })}
                >
                  <IconTrash />
                </button>
              </div>
            </div>
          ))}
          <div className="formula-branch">
            <span className="formula-word">Otherwise</span>
            <input
              className="input mono formula-otherwise"
              aria-label="Value otherwise"
              placeholder="1"
              spellCheck={false}
              value={conditions.otherwise}
              onChange={(event) => update({ ...conditions, otherwise: event.target.value })}
            />
          </div>
          <button
            type="button"
            className="button ghost small"
            onClick={() => update({ ...conditions, branches: [...conditions.branches, { when: "", then: "" }] })}
          >
            <IconPlus /> Add a condition
          </button>
        </div>
      )}

      {mode === "expression" && (
        <Field
          label="Expression"
          htmlFor="formula-expression"
          hint={
            <>
              Worked out on each event: <code>2 if event.headshot else 1</code>,{" "}
              <code>min(int(victim.stats.skill / max(attacker.stats.skill, 1) * 5), config.SkillMaxChange)</code>.
            </>
          }
        >
          <textarea
            id="formula-expression"
            className="input mono"
            rows={4}
            spellCheck={false}
            value={raw}
            onChange={(event) => emit(event.target.value, "expression", conditions)}
          />
        </Field>
      )}

      {mode === "conditions" && raw.trim() && (
        <p className="field-hint">
          As an expression: <code className="wrap">{raw}</code>
        </p>
      )}
      {packValue !== undefined && (
        <p className="field-hint">
          The pack's: <code className="wrap">{packValue}</code>
        </p>
      )}
    </div>
  );
}
