/**
 * The themes, and which one a page is shown in (#217).
 *
 * A theme is a block of CSS variables in styles.css (`[data-theme="<id>"]`) and one entry here: its id, the
 * name people pick it by, and whether it is light or dark - which is what the browser's own widgets (scrollbars,
 * a date picker) and the "follow the system" default go by. The daemon checks an operator's choice against the
 * same ids (`WEBSITE_THEMES`, pulsestats/api/web/schemas.py), and tests/test_panel_styles.py fails when the
 * three lists disagree. Adding a theme is one entry in each and one block of variables.
 *
 * WHO DECIDES. Three layers, the first that has an answer wins:
 *
 *   1. the operator FORCED a theme (Website page): everyone gets it, the picker is hidden and a visitor's own
 *      stored choice is ignored - not deleted, so un-forcing hands people their choice back;
 *   2. the visitor picked one with the sidebar's picker (localStorage, this browser only);
 *   3. the operator's default theme; and when that is "system", the device's prefers-color-scheme decides
 *      between Dark and Light.
 *
 * index.html applies the same rule before the first paint, from localStorage alone: it cannot wait for
 * `/api/website`, so the site's choice is cached there too (SITE_THEME_KEY) each time it is read. A visit after
 * the operator changed it paints the previous choice for the moment the request takes, once.
 */

export interface ThemeDefinition {
  /** The value of `data-theme`, the stored choice and `Website.Theme`. Lowercase letters, digits and dashes. */
  id: string;
  label: string;
  /** Light or dark: the browser's widgets follow it, and "system" picks between the first of each. */
  scheme: "light" | "dark";
  /** One line, for the Website page. */
  description: string;
}

export const THEMES: readonly ThemeDefinition[] = [
  { id: "dark", label: "Dark", scheme: "dark", description: "The original: blue on near-black." },
  { id: "light", label: "Light", scheme: "light", description: "Blue on white, for bright rooms." },
  { id: "nebula", label: "Nebula", scheme: "dark", description: "Deep violet with a cyan edge and a soft glow." },
  { id: "sandstone", label: "Sandstone", scheme: "light", description: "Warm paper, terracotta links, serif headings." },
];

/** The operator's "no theme in particular": Dark or Light, whichever the device asks for. */
export const SYSTEM_THEME = "system";

/** The visitor's own choice (a theme id, or null for "the site's default"). */
export const THEME_KEY = "pulsestats.theme";
/** The site's `{ theme, forced }`, cached for index.html's first paint. */
export const SITE_THEME_KEY = "pulsestats.site-theme";

export function findTheme(id: string | null | undefined): ThemeDefinition | undefined {
  return THEMES.find((theme) => theme.id === id);
}

/**
 * The theme a page is shown in: a theme id, or null for "follow the system" (no data-theme on <html>, and the
 * stylesheet's prefers-color-scheme block decides). See the three layers above. An id that is not a theme any
 * more - a stored choice from a build that had one, a setting written by hand - counts as no choice at all.
 */
export function resolveTheme(visitor: string | null, siteTheme: string, forced: boolean): string | null {
  const site = findTheme(siteTheme)?.id ?? null;
  if (forced) return site;
  return findTheme(visitor)?.id ?? site;
}

/** Put the theme on <html>: the stylesheet does the rest. */
export function applyTheme(theme: string | null): void {
  const root = document.documentElement;
  if (theme) root.dataset.theme = theme;
  else delete root.dataset.theme;
}

/** The site's choice as it was last read, until `/api/website` answers (also what index.html paints with). */
export function cachedSiteTheme(): { theme: string; forced: boolean } {
  try {
    const cached = JSON.parse(localStorage.getItem(SITE_THEME_KEY) ?? "null") as { theme?: unknown; forced?: unknown };
    if (cached && typeof cached.theme === "string") return { theme: cached.theme, forced: cached.forced === true };
  } catch {
    /* nothing cached, or storage refused */
  }
  return { theme: SYSTEM_THEME, forced: false };
}

/** Remember the site's choice for the next first paint (index.html reads it before React exists). */
export function cacheSiteTheme(theme: string, forced: boolean): void {
  try {
    localStorage.setItem(SITE_THEME_KEY, JSON.stringify({ theme, forced }));
  } catch {
    /* a private window refuses to store: the next load paints the default for a moment, nothing worse */
  }
}
