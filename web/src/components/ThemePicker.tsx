/**
 * The visitor's theme picker, at the foot of the sidebar (#217).
 *
 * One chip per theme, each drawn IN that theme: the chip carries `data-theme`, so the stylesheet's own variables
 * paint it and there is no second copy of any palette in TypeScript. The first chip is "the site's default",
 * which is also how a visitor who once picked a theme goes back to not having picked one.
 *
 * Radio buttons underneath, so the arrow keys move between the chips and a screen reader announces "Theme,
 * Nebula, 3 of 5". It is not rendered at all when the operator forced a theme: a choice that changes nothing is
 * worse than no choice.
 */
import { useId } from "react";

import { findTheme, SYSTEM_THEME, THEMES } from "../site/themes";

export function ThemeSwatch({ theme }: { theme: string }) {
  // "system" is Dark and Light side by side: which one a visitor gets is their device's business
  if (!findTheme(theme)) {
    return (
      <span className="theme-swatch split" aria-hidden="true">
        <span data-theme="dark" />
        <span data-theme="light" />
      </span>
    );
  }
  return (
    <span className="theme-swatch" data-theme={theme} aria-hidden="true">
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
  const defaultLabel =
    siteDefault === SYSTEM_THEME ? "Site default (follows your device)" : `Site default (${findTheme(siteDefault)?.label ?? "Dark"})`;
  const options = [
    { id: null, label: defaultLabel, swatch: siteDefault },
    ...THEMES.map((theme) => ({ id: theme.id as string | null, label: theme.label, swatch: theme.id })),
  ];
  const chosen = options.find((option) => option.id === (findTheme(value) ? value : null)) ?? options[0];

  return (
    <fieldset className="theme-picker">
      <legend className="side-label">
        Theme <span className="theme-picker-current">{chosen.id === null ? "Site default" : chosen.label}</span>
      </legend>
      <div className="theme-picker-chips">
        {options.map((option) => (
          <label key={option.id ?? "default"} className="theme-chip" title={option.label}>
            <input
              type="radio"
              className="visually-hidden"
              name={name}
              checked={option === chosen}
              onChange={() => onChange(option.id)}
            />
            <ThemeSwatch theme={option.swatch} />
            <span className="visually-hidden">{option.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
