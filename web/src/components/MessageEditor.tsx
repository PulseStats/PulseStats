/**
 * A notification's message as a manager sees and changes it (the Notifications page): the chat line with its colours
 * drawn, the values it fills in shown as chips, and a text field per message - one, or one per case of its
 * if / elif / else branches, whose conditions stay the pack's (Advanced mode writes those).
 */
import { useRef, useState } from "react";

import { isBranches, valueText, type BranchItem, type FormulaValue } from "./FormulaValueEditor";

/** The chat colours (MultiColors' tags), roughly as CS:S draws them on its dark chat box. */
const COLOURS: Record<string, string> = {
  default: "#f1f1f1", team: "#99ccff", teamcolor: "#99ccff", green: "#3eff3e", lightgreen: "#99ff99",
  olive: "#99cc33", blue: "#99ccff", red: "#ff4040", yellow: "#ffd700", darkred: "#ff2020", purple: "#ee82ee",
  grey: "#cccccc", gray: "#cccccc", grey2: "#aaaaaa", lime: "#00ff00", lightred: "#ff8080", lightred2: "#ff9999",
  lightblue: "#add8e6", lightgrey: "#dddddd", darkblue: "#7a7aff", darkgrey: "#909090", darkgray: "#909090",
  bluegrey: "#7f9fbf", orange: "#ffa500", orchid: "#da70d6",
};

const TOKEN = /\{([^{}]+)\}/g;

function isColour(token: string): boolean {
  return token.toLowerCase() in COLOURS || /^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(token);
}

/** What a placeholder reads as a chip: `attacker.current_name` is "attacker name", `config.ChatTag` "chat tag". */
function chipLabel(token: string): string {
  const cleaned = token
    .replace(/^config\.ChatTag$/, "chat tag")
    .replace(/^format_num\((.+)\)$/, "$1")
    .replace(/\.current_name\b/g, " name")
    .replace(/\.stats\./g, " ")
    .replace(/^variables\./, "")
    .replace(/_/g, " ");
  return cleaned.length > 36 ? `${cleaned.slice(0, 34)}…` : cleaned;
}

/** The chat line: its colour tags as colours, its placeholders as chips. */
export function MessagePreview({ text, compact = false }: { text: string; compact?: boolean }) {
  const parts: { text: string; colour: string; chip?: boolean }[] = [];
  let colour = COLOURS.default;
  let last = 0;
  for (const match of text.matchAll(TOKEN)) {
    const at = match.index ?? 0;
    if (at > last) parts.push({ text: text.slice(last, at), colour });
    const token = match[1];
    if (isColour(token)) colour = COLOURS[token.toLowerCase()] ?? token;
    else parts.push({ text: chipLabel(token), colour, chip: true });
    last = at + match[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last), colour });
  return (
    <span className={`message-preview${compact ? " compact" : ""}`}>
      {parts.length === 0 && <span className="muted">(sends nothing)</span>}
      {parts.map((part, index) =>
        part.chip ? (
          <span key={index} className="message-chip" style={{ color: part.colour }}>
            {part.text}
          </span>
        ) : (
          <span key={index} style={{ color: part.colour }}>
            {part.text}
          </span>
        ),
      )}
    </span>
  );
}

/** The placeholders and colours a message can use: the ones of the pack's own message, then the colours. */
function Inserts({ source, onInsert }: { source: string; onInsert: (token: string) => void }) {
  const tokens = [...new Set([...source.matchAll(TOKEN)].map((match) => match[1]).filter((token) => !isColour(token)))];
  return (
    <div className="message-inserts">
      {tokens.map((token) => (
        <button key={token} type="button" className="message-chip button-chip" title={`{${token}}`} onClick={() => onInsert(`{${token}}`)}>
          + {chipLabel(token)}
        </button>
      ))}
      {["default", "green", "lightgreen", "olive", "yellow", "red", "grey", "purple"].map((name) => (
        <button
          key={name}
          type="button"
          className="message-colour"
          style={{ background: COLOURS[name] }}
          title={`{${name}}`}
          aria-label={`Insert the colour ${name}`}
          onClick={() => onInsert(`{${name}}`)}
        />
      ))}
    </div>
  );
}

/** One message: a text field, what it can fill in, and the line as the chat shows it. */
export function MessageField({
  id,
  label,
  value,
  source,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  /** Where the placeholders come from: the pack's message (what the rule fills in). */
  source: string;
  onChange: (value: string) => void;
}) {
  const field = useRef<HTMLTextAreaElement>(null);

  function insert(token: string) {
    const element = field.current;
    const start = element?.selectionStart ?? value.length;
    const end = element?.selectionEnd ?? value.length;
    const next = value.slice(0, start) + token + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      element?.focus();
      element?.setSelectionRange(start + token.length, start + token.length);
    });
  }

  return (
    <div className="message-field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <textarea
        id={id}
        ref={field}
        className="input"
        rows={2}
        maxLength={1024}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
      <Inserts source={source || value} onInsert={insert} />
      <div className="message-preview-box">
        <MessagePreview text={value} />
      </div>
    </div>
  );
}

function caseName(item: BranchItem, index: number): string {
  if (item.label) return item.label;
  if ("else" in item) return index === 0 ? "The message" : "Otherwise";
  return `When ${valueText(item.if ?? item.elif ?? item.elseif)}`;
}

/**
 * Normal mode: the message's text, or the text of each case (its condition the pack's). `packValue` gives the
 * placeholders to offer - what the rule fills in - even after a manager emptied the text.
 */
export function SimpleMessageEditor({
  value,
  packValue,
  onChange,
}: {
  value: FormulaValue;
  packValue?: unknown;
  onChange: (value: FormulaValue, problem: string | null) => void;
}) {
  const [texts, setTexts] = useState<string[]>(() =>
    isBranches(value) ? value.map((item) => valueText("else" in item ? item.else : item.then)) : [valueText(value)],
  );
  const source = (isBranches(packValue)
    ? packValue.map((item) => valueText("else" in item ? item.else : item.then)).join(" ")
    : valueText(packValue)) || texts.join(" ");

  function set(index: number, text: string) {
    const next = texts.map((old, at) => (at === index ? text : old));
    setTexts(next);
    if (!isBranches(value)) {
      onChange(text, null);
      return;
    }
    onChange(value.map((item, at) => ("else" in item ? { ...item, else: next[at] } : { ...item, then: next[at] })), null);
  }

  if (!isBranches(value)) {
    return <MessageField id="message-text" label="Message" value={texts[0]} source={source} onChange={(text) => set(0, text)} />;
  }
  return (
    <div className="message-cases">
      <p className="field-hint">One message per case: which one is sent is the pack's choice (Advanced mode changes it).</p>
      {value.map((item, index) => (
        <MessageField
          key={index}
          id={`message-case-${index}`}
          label={caseName(item, index)}
          value={texts[index]}
          source={source}
          onChange={(text) => set(index, text)}
        />
      ))}
    </div>
  );
}
