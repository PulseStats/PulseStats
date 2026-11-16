/**
 * A textarea that edits one JSON object, with the parse error under it.
 *
 * The contract is what makes it usable next to a form editing the same object: the TEXT is the state while
 * somebody is typing (so a half-written `{"type":` is not thrown away on every keystroke), and the parsed value
 * is handed up only when it parses. The text is replaced from the outside only when the value really changed
 * somewhere else — otherwise re-formatting on every render would fight the cursor.
 */
import { useEffect, useRef, useState } from "react";

import { CopyButton } from "./ui";

export interface JsonEditorProps {
  value: unknown;
  onChange: (value: unknown) => void;
  /** Shown above the box; the copy button sits next to it. */
  title?: string;
  rows?: number;
  tall?: boolean;
  label?: string;
  /** Extra buttons next to Format/Copy: the rule editor puts its "Check" there. */
  actions?: React.ReactNode;
  readOnly?: boolean;
}

function format(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? "";
}

export default function JsonEditor({
  value,
  onChange,
  title,
  tall = false,
  label = "JSON",
  actions,
  readOnly = false,
}: JsonEditorProps) {
  const [text, setText] = useState(() => format(value));
  const [error, setError] = useState<string | null>(null);
  // what we last handed up (or were last given): anything else from outside is a real external change
  const mirror = useRef(format(value));

  useEffect(() => {
    const incoming = format(value);
    if (incoming !== mirror.current) {
      mirror.current = incoming;
      setText(incoming);
      setError(null);
    }
  }, [value]);

  function edit(next: string) {
    setText(next);
    if (readOnly) return;
    try {
      const parsed: unknown = JSON.parse(next);
      setError(null);
      mirror.current = format(parsed);
      onChange(parsed);
    } catch (caught) {
      // keep the text: it is being typed. The value upstream stays the last one that parsed.
      setError(caught instanceof Error ? caught.message : "Not valid JSON");
    }
  }

  return (
    <div>
      <div className="json-head">
        <span className="muted">{title}</span>
        <div className="row">
          {actions}
          {!readOnly && (
            <button
              type="button"
              className="button ghost small"
              disabled={Boolean(error)}
              onClick={() => {
                const pretty = format(value);
                mirror.current = pretty;
                setText(pretty);
              }}
            >
              Format
            </button>
          )}
          <CopyButton value={text} label="Copy" />
        </div>
      </div>
      <textarea
        className={`input mono json-editor${tall ? " tall" : ""}`}
        aria-label={label}
        aria-invalid={Boolean(error)}
        spellCheck={false}
        readOnly={readOnly}
        value={text}
        onChange={(event) => edit(event.target.value)}
      />
      {error && <span className="field-error">{error}</span>}
    </div>
  );
}
