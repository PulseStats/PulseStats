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
 *
 * IMPORTED THEMES (#229). An operator can also import themes from a .css file (Website page). They are not in
 * THEMES - the daemon lists them in `GET /api/website` (`custom_themes`) and serves their CSS compiled as
 * `/api/website/themes.css` - so every function here takes the list to look in, built by `withImported`. An
 * imported theme names a built-in `base`: `applyTheme` puts it in `data-base-theme`, which every built-in block
 * of styles.css also matches, so what the imported file does not set comes from that base. Their CSS is cached
 * in localStorage too (CUSTOM_CSS_KEY), so index.html can paint an imported theme before the panel loads.
 */
import type { CustomThemeInfo } from "../api/types";


export interface ThemeDefinition {
  /** The value of `data-theme`, the stored choice and `Website.Theme`. Lowercase letters, digits and dashes. */
  id: string;
  label: string;
  /** Light or dark: the browser's widgets follow it, and "system" picks between the first of each. */
  scheme: "light" | "dark";
  /** One line, for the Website page. */
  description: string;
  /** Imported themes only (#229): the built-in theme whatever the imported file does not set comes from. */
  base?: string;
  /**
   * Which family of themes it belongs to (THEME_GROUPS): a palette over the usual layout, or a theme that restyles
   * the site itself. An imported theme is in its base's group.
   */
  group: ThemeGroupId;
  /**
   * "top": the theme's navigation is a header across the top of the page (Masthead.tsx) rather than the sidebar,
   * on a computer. An imported theme is laid out like its base.
   */
  layout?: "top";
}

export type ThemeGroupId = "pulse" | "colours" | "armory" | "horizon";

/**
 * The families of themes, in the order the pickers show them. Two of the built-in themes change far more than
 * the colours - Armory reshapes every panel, Horizon moves the menu to the top - and listed beside the palettes
 * they read as one more colour to try, which they are not. So both pickers group them: the palettes first, then
 * each theme that is a different site, under a line that says what changes.
 */
export const THEME_GROUPS: readonly { id: ThemeGroupId; label: string; description: string }[] = [
  { id: "pulse", label: "PulseStats", description: "Its own look: edge-lit panels in the logo's colours." },
  { id: "colours", label: "Colours", description: "The usual layout in another palette." },
  { id: "armory", label: "Armory style", description: "Restyles every panel: cut corners, condensed numbers." },
  { id: "horizon", label: "Horizon layout", description: "Moves the menu to a header across the top." },
];

export const THEMES: readonly ThemeDefinition[] = [
  { id: "pulse", label: "Pulse", scheme: "dark", group: "pulse",
    description: "Deep navy, edge-lit panels in a soft violet with the logo's cyan. The Accent colour recolours every glow." },
  { id: "aurora", label: "Aurora", scheme: "dark", group: "pulse",
    description: "Pulse lit up: glass panels over a violet, magenta and cyan sky, big Inter headings, first place ringed in light." },
  { id: "dark", label: "Dark", scheme: "dark", group: "colours", description: "The original: blue on near-black." },
  { id: "light", label: "Light", scheme: "light", group: "colours", description: "Blue on white, for bright rooms." },
  { id: "nebula", label: "Nebula", scheme: "dark", group: "colours",
    description: "Deep violet with a cyan edge and a soft glow." },
  { id: "sandstone", label: "Sandstone", scheme: "light", group: "colours",
    description: "Warm paper, terracotta links, serif headings." },
  { id: "armory", label: "Armory", scheme: "dark", group: "armory",
    description: "Gunmetal and brass, cut panels, condensed numbers." },
  { id: "horizon", label: "Horizon", scheme: "dark", group: "horizon", layout: "top",
    description: "A different site: the menu across the top, open panels, big type." },
];

/** The themes of each group, in order, leaving out the groups with none (a list of imported themes included). */
export function groupThemes<T extends { group: ThemeGroupId }>(
  themes: readonly T[],
): { id: ThemeGroupId; label: string; description: string; themes: T[] }[] {
  return THEME_GROUPS.map((group) => ({ ...group, themes: themes.filter((theme) => theme.group === group.id) })).filter(
    (group) => group.themes.length > 0,
  );
}

/** The theme a site is in until its operator picks another (Website.Theme's default, pulsestats/core/Config.py). */
export const DEFAULT_THEME = "pulse";

/** The operator's "no theme in particular": Dark or Light, whichever the device asks for. */
export const SYSTEM_THEME = "system";

/** The visitor's own choice (a theme id, or null for "the site's default"). */
export const THEME_KEY = "pulsestats.theme";
/** The visitor's choice of sidebar, in every theme: "names" (the default) or "icons" (a rail of icons only). */
export const SIDEBAR_KEY = "pulsestats.sidebar";
/** The site's `{ theme, forced, imported }`, cached for index.html's first paint. */
export const SITE_THEME_KEY = "pulsestats.site-theme";
/** The imported themes' compiled CSS, `{ version, css }`, cached for index.html's first paint (#229). */
export const CUSTOM_CSS_KEY = "pulsestats.custom-themes";
/** The <style> element that carries it. index.html creates it with the same id. */
export const CUSTOM_STYLE_ID = "pulsestats-custom-themes";

export function findTheme(
  id: string | null | undefined,
  themes: readonly ThemeDefinition[] = THEMES,
): ThemeDefinition | undefined {
  return themes.find((theme) => theme.id === id);
}

/** The built-in themes and then the imported ones, each imported one light or dark like its base. */
export function withImported(imported: readonly CustomThemeInfo[]): ThemeDefinition[] {
  return [
    ...THEMES,
    ...imported.map((theme) => {
      const base = findTheme(theme.base) ?? THEMES[0];
      return {
        id: theme.id,
        label: theme.label,
        scheme: base.scheme,
        description: theme.description || `Imported, based on ${base.label}.`,
        base: base.id,
        group: base.group,
        layout: base.layout,
      };
    }),
  ];
}

/**
 * The theme a page is shown in: a theme id, or null for "follow the system" (no data-theme on <html>, and the
 * stylesheet's prefers-color-scheme block decides). See the three layers above. An id that is not a theme any
 * more - a stored choice from a build that had one, a setting written by hand - counts as no choice at all.
 */
export function resolveTheme(
  visitor: string | null,
  siteTheme: string,
  forced: boolean,
  themes: readonly ThemeDefinition[] = THEMES,
): string | null {
  const site = findTheme(siteTheme, themes)?.id ?? null;
  if (forced) return site;
  return findTheme(visitor, themes)?.id ?? site;
}

/** Put the theme on <html> (and an imported theme's base beside it): the stylesheet does the rest. */
export function applyTheme(theme: ThemeDefinition | null | undefined, root: HTMLElement = document.documentElement): void {
  if (theme) root.dataset.theme = theme.id;
  else delete root.dataset.theme;
  if (theme?.base) root.dataset.baseTheme = theme.base;
  else delete root.dataset.baseTheme;
}

export interface CachedSiteTheme {
  theme: string;
  forced: boolean;
  /** The imported themes as last listed, so the first paint knows their base. */
  imported: CustomThemeInfo[];
}

/** The site's choice as it was last read, until `/api/website` answers (also what index.html paints with). */
export function cachedSiteTheme(): CachedSiteTheme {
  try {
    const cached = JSON.parse(localStorage.getItem(SITE_THEME_KEY) ?? "null") as {
      theme?: unknown;
      forced?: unknown;
      imported?: unknown;
    };
    if (cached && typeof cached.theme === "string") {
      return {
        theme: cached.theme,
        forced: cached.forced === true,
        imported: Array.isArray(cached.imported) ? (cached.imported as CustomThemeInfo[]) : [],
      };
    }
  } catch {
    /* nothing cached, or storage refused */
  }
  return { theme: DEFAULT_THEME, forced: false, imported: [] };
}

/** Remember the site's choice for the next first paint (index.html reads it before React exists). */
export function cacheSiteTheme(theme: string, forced: boolean, imported: readonly CustomThemeInfo[]): void {
  try {
    localStorage.setItem(SITE_THEME_KEY, JSON.stringify({ theme, forced, imported }));
  } catch {
    /* a private window refuses to store: the next load paints the default for a moment, nothing worse */
  }
}

/** The imported themes' CSS as last downloaded (`version` is the one `GET /api/website` announced). */
export function cachedCustomCss(): { version: string; css: string } {
  try {
    const cached = JSON.parse(localStorage.getItem(CUSTOM_CSS_KEY) ?? "null") as { version?: unknown; css?: unknown };
    if (cached && typeof cached.version === "string" && typeof cached.css === "string") {
      return { version: cached.version, css: cached.css };
    }
  } catch {
    /* nothing cached */
  }
  return { version: "", css: "" };
}

/** Put the imported themes' CSS in the page (one <style>, replaced as a whole) and keep it for the next visit. */
export function installCustomCss(version: string, css: string): void {
  let style = document.getElementById(CUSTOM_STYLE_ID) as HTMLStyleElement | null;
  if (!css) {
    style?.remove();
  } else {
    if (!style) {
      style = document.createElement("style");
      style.id = CUSTOM_STYLE_ID;
      document.head.appendChild(style);
    }
    if (style.textContent !== css) style.textContent = css;
  }
  try {
    if (css) localStorage.setItem(CUSTOM_CSS_KEY, JSON.stringify({ version, css }));
    else localStorage.removeItem(CUSTOM_CSS_KEY);
  } catch {
    /* too big for the storage, or refused: the next visit downloads it again before painting it */
  }
}
