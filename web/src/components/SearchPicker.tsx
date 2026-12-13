/**
 * A searchable picker for a stat, an info or anything else with a key and a display name - in place of a plain
 * <select>, which on a pack with two hundred stats was a scroll through names an admin had to recognise, and could
 * not find one by its key.
 *
 * Click it (or focus it and press Enter / ↓), type, and the list keeps what matches the display name OR the key,
 * the closest first: an exact key, then a key or a name that starts with what was typed, then one that contains it.
 * ↑ / ↓ move, Enter picks, Escape closes. `emptyLabel` offers "nothing" (a default) at the top; `freeText` lets a
 * key the list does not hold be used as typed (kills_{target_name}). `SearchMultiPicker` is the same for several.
 */
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

export interface PickOption {
  /** what is stored: a stat key, an info key, "average:kills"... */
  value: string;
  /** what a reader recognises it by: its display name */
  label: string;
  /** the key shown beside the name, and searched; defaults to `value` */
  key?: string;
  /** a heading the option is listed under ("Stats", "Infos", "Average of") */
  group?: string;
  /** a short note after it ("computed", "hidden") */
  note?: string;
}

/** The options as stats or infos are: their key, their display name, "computed" / "hidden" beside them. */
export function statOptions(
  stats: { stat_key: string; display_name: string; is_derived?: boolean; is_hidden?: boolean }[],
  group?: string,
): PickOption[] {
  return stats.map((stat) => ({
    value: stat.stat_key,
    label: stat.display_name,
    group,
    note: [stat.is_derived ? "computed" : "", stat.is_hidden ? "hidden" : ""].filter(Boolean).join(", ") || undefined,
  }));
}

export function infoOptions(
  infos: { info_key: string; display_name: string; is_hidden?: boolean }[],
  group?: string,
): PickOption[] {
  return infos.map((info) => ({ value: info.info_key, label: info.display_name, group, note: info.is_hidden ? "hidden" : undefined }));
}

const MAX_SHOWN = 200;

/** How close an option is to what was typed: lower is closer, null is no match. */
function closeness(option: PickOption, query: string): number | null {
  if (!query) return 0;
  const key = (option.key ?? option.value).toLowerCase();
  const label = option.label.toLowerCase();
  if (key === query || label === query) return 0;
  if (key.startsWith(query)) return 1;
  if (label.startsWith(query)) return 2;
  if (label.split(/[\s_.:-]+/).some((word) => word.startsWith(query))) return 3;
  if (key.includes(query) || label.includes(query)) return 4;
  // every word typed, in any order: "kills p90" finds "P90 kills"
  const words = query.split(/\s+/).filter(Boolean);
  if (words.length > 1 && words.every((word) => key.includes(word) || label.includes(word))) return 5;
  return null;
}

interface Entry {
  kind: "option" | "empty" | "typed";
  option?: PickOption;
  value: string;
}

function usePickerList(options: PickOption[], query: string, emptyLabel?: string, freeText?: boolean) {
  return useMemo(() => {
    const typed = query.trim().toLowerCase();
    const matched = options
      .map((option, index) => ({ option, index, score: closeness(option, typed) }))
      .filter((entry): entry is { option: PickOption; index: number; score: number } => entry.score !== null)
      .sort((left, right) => (typed ? left.score - right.score : 0) || left.index - right.index)
      .slice(0, MAX_SHOWN);
    const entries: Entry[] = [];
    if (emptyLabel !== undefined && (!typed || emptyLabel.toLowerCase().includes(typed))) {
      entries.push({ kind: "empty", value: "" });
    }
    for (const { option } of matched) entries.push({ kind: "option", option, value: option.value });
    const raw = query.trim();
    if (freeText && raw && !options.some((option) => option.value === raw)) entries.push({ kind: "typed", value: raw });
    return entries;
  }, [options, query, emptyLabel, freeText]);
}

/** The list under a picker: the search box and what matches it. */
function PickerPanel({
  options,
  emptyLabel,
  freeText,
  freeTextLabel,
  selected,
  onPick,
  onClose,
  placeholder,
}: {
  options: PickOption[];
  emptyLabel?: string;
  freeText?: boolean;
  freeTextLabel?: string;
  selected: Set<string>;
  onPick: (value: string) => void;
  onClose: () => void;
  placeholder: string;
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const entries = usePickerList(options, query, emptyLabel, freeText);
  const listId = useId();
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => Math.min(entries.length - 1, index + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(0, index - 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      const entry = entries[active];
      if (entry) onPick(entry.value);
    } else if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    }
  }

  let lastGroup: string | undefined;
  return (
    <div className="search-picker-panel">
      <input
        className="input"
        autoFocus
        role="combobox"
        aria-expanded
        aria-controls={listId}
        aria-activedescendant={entries.length ? `${listId}-${active}` : undefined}
        placeholder={placeholder}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={onKey}
      />
      <ul className="search-picker-list" role="listbox" id={listId} ref={listRef}>
        {entries.length === 0 && <li className="muted search-picker-none">Nothing matches “{query}”.</li>}
        {entries.map((entry, index) => {
          const group = entry.option?.group;
          const heading = group && group !== lastGroup && !query.trim() ? group : null;
          lastGroup = group;
          const content: ReactNode =
            entry.kind === "empty" ? (
              <span className="search-picker-name">{emptyLabel}</span>
            ) : entry.kind === "typed" ? (
              <span className="search-picker-name">
                {freeTextLabel ?? "Use"} <code>{entry.value}</code>
              </span>
            ) : (
              <>
                <span className="search-picker-name">{entry.option!.label}</span>
                <code className="search-picker-key">{entry.option!.key ?? entry.option!.value}</code>
                {entry.option!.note && <span className="muted search-picker-note">{entry.option!.note}</span>}
              </>
            );
          return [
            heading && (
              <li key={`group-${heading}-${index}`} className="search-picker-group" role="presentation">
                {heading}
              </li>
            ),
            <li
              key={`${entry.kind}-${entry.value}`}
              id={`${listId}-${index}`}
              data-index={index}
              role="option"
              aria-selected={index === active}
              className={[
                "search-picker-option",
                index === active ? "active" : "",
                selected.has(entry.value) && entry.kind !== "typed" ? "picked" : "",
              ].join(" ")}
              onMouseEnter={() => setActive(index)}
              onMouseDown={(event) => {
                event.preventDefault();
                onPick(entry.value);
              }}
            >
              {content}
            </li>,
          ];
        })}
      </ul>
    </div>
  );
}

/** Closes a picker when a click lands outside it. */
function useOutside(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) close();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open, close]);
  return ref;
}

/** One value, picked by searching for it. */
export function SearchPicker({
  options,
  value,
  onChange,
  placeholder = "Pick one…",
  searchPlaceholder = "Search by name or key…",
  emptyLabel,
  freeText = false,
  freeTextLabel,
  id,
  ariaLabel,
  disabled = false,
  required = false,
  className = "",
}: {
  options: PickOption[];
  value: string;
  onChange: (value: string) => void;
  /** what the button says when nothing is picked (and there is no emptyLabel) */
  placeholder?: string;
  searchPlaceholder?: string;
  /** "nothing", offered first: the default a select's empty option was */
  emptyLabel?: string;
  /** a value the list does not hold may be typed and used */
  freeText?: boolean;
  freeTextLabel?: string;
  id?: string;
  ariaLabel?: string;
  disabled?: boolean;
  /** the form is not sent while nothing is picked, the way a required <select> held it back */
  required?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const close = () => setOpen(false);
  const ref = useOutside(open, close);
  const current = options.find((option) => option.value === value);

  function pick(next: string) {
    setOpen(false);
    button.current?.focus();
    if (next !== value) onChange(next);
  }

  return (
    <div className={`search-picker ${className}`} ref={ref}>
      <button
        ref={button}
        id={id}
        type="button"
        className="input search-picker-button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((was) => !was)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" && !open) {
            event.preventDefault();
            setOpen(true);
          }
        }}
      >
        {current ? (
          <>
            <span className="search-picker-name">{current.label}</span>
            <code className="search-picker-key">{current.key ?? current.value}</code>
          </>
        ) : value ? (
          <code>{value}</code>
        ) : (
          <span className="muted">{emptyLabel ?? placeholder}</span>
        )}
        <span className="search-picker-caret" aria-hidden="true">
          ▾
        </span>
      </button>
      {required && (
        // what the browser checks on submit: it says "pick one" here and opens nothing, as a required select did
        <input
          className="search-picker-required"
          tabIndex={-1}
          aria-hidden="true"
          required
          value={value}
          onChange={() => undefined}
          onFocus={() => button.current?.focus()}
        />
      )}
      {open && (
        <PickerPanel
          options={options}
          emptyLabel={emptyLabel}
          freeText={freeText}
          freeTextLabel={freeTextLabel}
          selected={new Set([value])}
          onPick={pick}
          onClose={() => {
            setOpen(false);
            button.current?.focus();
          }}
          placeholder={searchPlaceholder}
        />
      )}
    </div>
  );
}

/** Several values: the picked ones as chips, and a search to add another. */
export function SearchMultiPicker({
  options,
  values,
  onChange,
  placeholder = "Add…",
  searchPlaceholder = "Search by name or key…",
  id,
  ariaLabel,
}: {
  options: PickOption[];
  values: string[];
  onChange: (values: string[]) => void;
  placeholder?: string;
  searchPlaceholder?: string;
  id?: string;
  ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  const ref = useOutside(open, close);
  const labelOf = (value: string) => options.find((option) => option.value === value)?.label ?? value;
  const left = options.filter((option) => !values.includes(option.value));

  return (
    <div className="search-picker multi" ref={ref}>
      <div className="search-picker-chips">
        {values.map((value) => (
          <span key={value} className="search-picker-chip">
            {labelOf(value)} <code>{value}</code>
            <button
              type="button"
              className="button quiet small"
              aria-label={`Remove ${labelOf(value)}`}
              onClick={() => onChange(values.filter((one) => one !== value))}
            >
              ✕
            </button>
          </span>
        ))}
        <button
          id={id}
          type="button"
          className="button ghost small"
          aria-label={ariaLabel}
          aria-haspopup="listbox"
          aria-expanded={open}
          disabled={left.length === 0}
          onClick={() => setOpen((was) => !was)}
        >
          {placeholder}
        </button>
      </div>
      {open && (
        <PickerPanel
          options={left}
          selected={new Set(values)}
          onPick={(value) => {
            onChange([...values, value]);
          }}
          onClose={close}
          placeholder={searchPlaceholder}
        />
      )}
    </div>
  );
}
