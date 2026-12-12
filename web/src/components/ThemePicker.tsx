/**
 * The visitor's theme picker, at the foot of the sidebar (#217) or in the header's menu (Horizon).
 *
 * A button that says which theme is on, opening a list of every theme in its group (themes.ts, THEME_GROUPS):
 * the palettes first, then the themes that restyle or re-lay the site, each family under one line that says what
 * it changes. A row of identical dots mixed those up - Horizon looked like one more colour, and picking it moved
 * the whole menu. The list opens in place rather than floating, so it is never clipped by the sidebar's scroll.
 *
 * Every swatch is drawn IN its theme: it carries `data-theme`, so the stylesheet's own variables paint it and there
 * is no second copy of any palette in TypeScript. The first row is "the site's default", which is also how a
 * visitor who once picked a theme goes back to not having picked one.
 *
 * Radio buttons underneath, one name for every group, so the arrow keys walk the whole list and a screen reader
 * announces "Nebula, 3 of 7". The list stays open after a choice, since the page repaints at once and trying a
 * few is the point; a click outside or Escape closes it. Not rendered at all when the operator forced a theme.
 *
 * The themes an operator imported (#229) are listed in their base's group: their CSS is in the page already
 * (SiteContext), and the swatch carries their base too, for what their file does not set.
 */
import { useEffect, useId, useRef, useState } from "react";

import { useSite } from "../site/SiteContext";
import { findTheme, groupThemes, SYSTEM_THEME } from "../site/themes";
import { IconChevronDown } from "./icons";

export function ThemeSwatch({ theme }: { theme: string }) {
  const { themes } = useSite();
  const definition = findTheme(theme, themes);
  // "system" is Dark and Light side by side: which one a visitor gets is their device's business
  if (!definition) {
    return (
      <span className="theme-swatch split" aria-hidden="true">
        <span data-theme="dark" />
        <span data-theme="light" />
      </span>
    );
  }
  return (
    <span className="theme-swatch" data-theme={theme} data-base-theme={definition.base} aria-hidden="true">
      <span />
    </span>
  );
}

export default function ThemePicker({
  value,
  siteDefault,
  onChange,
}: {
  /** The visitor's own choice; null = the site's default. */
  value: string | null;
  siteDefault: string;
  onChange: (theme: string | null) => void;
}) {
  const name = useId();
  const listId = useId();
  const { themes } = useSite();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // the header's menu closes on Escape too: this one goes first and keeps the key to itself
      event.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("mousedown", onPointer);
    box.current?.addEventListener("keydown", onKey);
    const node = box.current;
    return () => {
      document.removeEventListener("mousedown", onPointer);
      node?.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const chosenId = findTheme(value, themes) ? value : null;
  const siteLabel = siteDefault === SYSTEM_THEME ? "Follows your device" : (findTheme(siteDefault, themes)?.label ?? "Dark");
  const current = chosenId === null ? `Site default (${siteLabel})` : findTheme(chosenId, themes)!.label;

  const row = (id: string | null, label: string, swatch: string, hint?: string) => (
    <label key={id ?? "default"} className="theme-row">
      <input
        type="radio"
        className="visually-hidden"
        name={name}
        checked={chosenId === id}
        onChange={() => onChange(id)}
      />
      <ThemeSwatch theme={swatch} />
      <span className="theme-row-text">
        <span className="truncate">{label}</span>
        {hint && <span className="muted truncate">{hint}</span>}
      </span>
    </label>
  );

  return (
    <div className={`theme-picker${open ? " open" : ""}`} ref={box}>
      <span className="side-label">Theme</span>
      <button
        ref={button}
        type="button"
        className="theme-picker-button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
      >
        <ThemeSwatch theme={chosenId ?? siteDefault} />
        <span className="truncate">{current}</span>
        <IconChevronDown className="theme-picker-caret" />
      </button>
      {open && (
        <fieldset id={listId} className="theme-picker-list">
          <legend className="visually-hidden">Theme</legend>
          {row(null, "Site default", siteDefault, siteLabel)}
          {groupThemes(themes).map((group) => (
            <div key={group.id} className="theme-picker-group" role="group" aria-label={group.label}>
              <div className="theme-picker-group-head">
                <strong>{group.label}</strong>
                <span className="muted">{group.description}</span>
              </div>
              {group.themes.map((theme) => row(theme.id, theme.label, theme.id))}
            </div>
          ))}
        </fieldset>
      )}
    </div>
  );
}
