/**
 * The visitor's theme picker, at the foot of the sidebar (#217) or in the header's account menu (Horizon).
 *
 * A button that says which theme is on, opening a panel that floats over the page - above the button at the foot
 * of the sidebar, below it in the header, whichever side has the room - so nothing scrolls to reach it. Inside,
 * the themes come in their groups (themes.ts, THEME_GROUPS): the palettes as a grid of previews, and beside them
 * the two themes that change the site itself, each under one line that says what it changes.
 *
 * Every preview is the theme in miniature, drawn IN that theme: it carries `data-theme`, so the stylesheet's own
 * variables paint its page, its panel, its text and its accent, and there is no second copy of any palette in
 * TypeScript. Picking one reveals the new theme over the old in a circle growing from the preview that was
 * clicked (a view transition, where the browser has them and the visitor has not asked for less motion).
 *
 * Radio buttons underneath, one name for every group, so the arrow keys walk the whole list and a screen reader
 * announces "Nebula, 3 of 7". The panel stays open after a choice, since trying a few is the point; a click
 * outside, Escape or the button closes it. Not rendered at all when the operator forced a theme.
 *
 * The themes an operator imported (#229) are listed in their base's group: their CSS is in the page already
 * (SiteContext), and the preview carries their base too, for what their file does not set.
 */
import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal, flushSync } from "react-dom";

import { useSite } from "../site/SiteContext";
import { applyTheme, findTheme, groupThemes, resolveTheme, SYSTEM_THEME } from "../site/themes";
import { IconCheck, IconChevronDown } from "./icons";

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

/** A theme as a little page: its background, a panel on it with a line of text, and its accent. */
function ThemePreview({ theme }: { theme: string }) {
  const { themes } = useSite();
  const definition = findTheme(theme, themes);
  if (!definition) {
    return (
      <span className="theme-preview split" aria-hidden="true">
        <ThemePreview theme="dark" />
        <ThemePreview theme="light" />
      </span>
    );
  }
  return (
    <span
      className={`theme-preview${definition.layout === "top" ? " top" : ""}`}
      data-theme={theme}
      data-base-theme={definition.base}
      aria-hidden="true"
    >
      <span className="theme-preview-nav" />
      <span className="theme-preview-panel">
        <span className="theme-preview-text" />
        <span className="theme-preview-accent" />
      </span>
    </span>
  );
}

/** Run a theme change as a circle that grows from (x, y), where the browser can; otherwise just run it. */
function revealTheme(x: number, y: number, change: () => void) {
  const start = (document as Document & { startViewTransition?: (update: () => void) => { finished: Promise<void> } })
    .startViewTransition;
  if (!start || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    change();
    return;
  }
  const root = document.documentElement;
  root.style.setProperty("--reveal-x", `${x}px`);
  root.style.setProperty("--reveal-y", `${y}px`);
  root.style.setProperty(
    "--reveal-r",
    `${Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y))}px`,
  );
  root.classList.add("theme-revealing");
  const transition = start.call(document, change);
  void transition.finished.finally(() => root.classList.remove("theme-revealing"));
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
  const panelId = useId();
  const { themes } = useSite();
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<{ style: CSSProperties; up: boolean } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);

  // where the panel goes: under the button when it fits there, over it when not (the foot of the sidebar), and
  // never past the edge of the window. Measured before it is painted, so it does not jump.
  useLayoutEffect(() => {
    if (!open) {
      setPlace(null);
      return;
    }
    const measure = () => {
      const anchor = button.current?.getBoundingClientRect();
      const box = panel.current;
      if (!anchor || !box) return;
      const gap = 8;
      const width = Math.min(box.scrollWidth || 520, window.innerWidth - 2 * gap);
      const height = box.scrollHeight;
      const below = window.innerHeight - anchor.bottom - gap;
      const above = anchor.top - gap;
      const up = below < Math.min(height, 360) && above > below;
      const left = Math.max(gap, Math.min(anchor.left, window.innerWidth - width - gap));
      setPlace({
        up,
        style: up
          ? { left, bottom: window.innerHeight - anchor.top + gap, maxHeight: above - gap }
          : { left, top: anchor.bottom + gap, maxHeight: below - gap },
      });
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !button.current?.contains(target)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // the header's menu closes on Escape too: this one goes first and keeps the key to itself
      event.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    // the panel is portalled to <body>: a press inside it is outside the header's menu, which would close that
    // menu (and this picker with it), so it stops here
    const keepInside = (event: MouseEvent) => event.stopPropagation();
    const box = panel.current;
    document.addEventListener("mousedown", onPointer, true);
    document.addEventListener("keydown", onKey, true);
    box?.addEventListener("mousedown", keepInside);
    return () => {
      document.removeEventListener("mousedown", onPointer, true);
      document.removeEventListener("keydown", onKey, true);
      box?.removeEventListener("mousedown", keepInside);
    };
  }, [open, place]);

  const chosenId = findTheme(value, themes) ? value : null;
  const siteLabel = siteDefault === SYSTEM_THEME ? "Follows your device" : (findTheme(siteDefault, themes)?.label ?? "Dark");
  const current = chosenId === null ? `Site default (${siteLabel})` : findTheme(chosenId, themes)!.label;
  const groups = groupThemes(themes);

  function choose(id: string | null, from: HTMLElement) {
    if (id === chosenId) return;
    const rect = from.getBoundingClientRect();
    revealTheme(rect.left + rect.width / 2, rect.top + rect.height / 2, () => {
      flushSync(() => onChange(id));
      // the context applies it in an effect; the transition's "after" picture is taken now, so do it here too
      applyTheme(findTheme(resolveTheme(id, siteDefault, false, themes), themes));
    });
  }

  let index = 0;
  const option = (id: string | null, label: string, preview: string, hint?: string) => (
    <label
      key={id ?? "default"}
      className={`theme-tile${chosenId === id ? " chosen" : ""}`}
      style={{ "--i": index++ } as CSSProperties}
    >
      <input
        type="radio"
        className="visually-hidden"
        name={name}
        checked={chosenId === id}
        onChange={(event) => choose(id, event.currentTarget.parentElement as HTMLElement)}
      />
      <ThemePreview theme={preview} />
      <span className="theme-tile-label">
        <span className="truncate">{label}</span>
        {chosenId === id && <IconCheck className="theme-tile-check" />}
      </span>
      {hint && <span className="theme-tile-hint muted truncate">{hint}</span>}
    </label>
  );

  return (
    <div className={`theme-picker${open ? " open" : ""}`}>
      <span className="side-label">Theme</span>
      <button
        ref={button}
        type="button"
        className="theme-picker-button"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen(!open)}
      >
        <ThemeSwatch theme={chosenId ?? siteDefault} />
        <span className="truncate">{current}</span>
        <IconChevronDown className="theme-picker-caret" />
      </button>
      {open &&
        createPortal(
          <div
            ref={panel}
            id={panelId}
            className={`theme-pop${place ? (place.up ? " up" : " down") : " measuring"}`}
            style={place?.style}
            role="dialog"
            aria-label="Choose a theme"
          >
            <fieldset className="theme-pop-body">
              <legend className="visually-hidden">Theme</legend>
              <div className="theme-pop-default">
                {option(null, "Site default", siteDefault, siteLabel)}
              </div>
              <div className="theme-pop-groups">
                {groups.map((group) => (
                  <div key={group.id} className={`theme-pop-group ${group.id}`} role="group" aria-label={group.label}>
                    <div className="theme-pop-group-head">
                      <strong>{group.label}</strong>
                      <span className="muted">{group.description}</span>
                    </div>
                    <div className="theme-pop-tiles">
                      {group.themes.map((theme) => option(theme.id, theme.label, theme.id))}
                    </div>
                  </div>
                ))}
              </div>
            </fieldset>
          </div>,
          document.body,
        )}
    </div>
  );
}
