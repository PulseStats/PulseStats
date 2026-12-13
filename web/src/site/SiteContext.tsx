/**
 * How this site presents itself: its name, its theme, its accent colour and the notice on the dashboard.
 *
 * `GET /api/website` is public and answers for visitors too, because that is exactly who it is for. It is read
 * once per page load and again after an edit, and it never blocks: a site whose title has not arrived yet shows
 * the built-in defaults rather than an empty frame.
 *
 * The theme has three layers (#217, see site/themes.ts). The operator picks the default (`system` or one of the
 * themes), which is what a visitor who has never chosen gets; the sidebar's picker then stores that visitor's
 * own choice, which wins - unless the operator FORCED the default, and then nobody's choice counts and the
 * picker is not shown. The theme is resolved here rather than in the layout because the login page has no
 * layout and still has to be in the right colours.
 *
 * Imported themes (#229) come with the same answer (`custom_themes`, and a version), and their CSS from
 * `/api/website/themes.css`, downloaded again only when that version changes. Until it has answered, the copies
 * cached by the last visit stand in, which is also what index.html painted with.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "../api/client";
import { imageSource } from "../components/ui";
import { useStored } from "../hooks/useApi";
import type { CustomThemeInfo, WebsitePayload, WebsiteSettings } from "../api/types";
import {
  applyTheme,
  DEFAULT_THEME,
  cachedCustomCss,
  cachedSiteTheme,
  cacheSiteTheme,
  findTheme,
  installCustomCss,
  resolveTheme,
  THEME_KEY,
  withImported,
  type ThemeDefinition,
} from "./themes";

export /** The tab's icon when the site has none of its own: the PulseStats logo (web/public/favicon.svg). */
const DEFAULT_ICON = "/favicon.svg";

const DEFAULT_SITE: WebsiteSettings = {
  title: "PulseStats",
  tagline: "",
  logo: "",
  icon: "",
  theme: DEFAULT_THEME,
  theme_forced: false,
  accent: "",
  message: "",
  message_tone: "info",
  show_games: true,
  show_charts: true,
  page_sections: {},
  fold_game_servers: false,
  activity_days: 14,
  activity_grace_days: 2,
  activity_decay_per_day: 5,
};

interface SiteValue {
  site: WebsiteSettings;
  loading: boolean;
  /** Read it again after an edit, so the title and the colours change without a reload. */
  refresh: () => Promise<void>;
  /** Replace it locally the moment a save returns, so the page never lags behind the form. */
  apply: (next: Partial<WebsiteSettings>) => void;
  /** The theme the page is in: a theme id, or null for "whatever the device prefers" (Dark or Light). */
  theme: string | null;
  /** This visitor's own pick (null = the site's default). Kept while a forced theme overrides it. */
  visitorTheme: string | null;
  setVisitorTheme: (theme: string | null) => void;
  /** Every theme a page may be in: the built-in ones, then the imported ones (#229). */
  themes: ThemeDefinition[];
  /** The imported themes alone, as the API lists them. */
  customThemes: CustomThemeInfo[];
}

const SiteContext = createContext<SiteValue | null>(null);

/**
 * Keep only the fields the site actually has.
 *
 * `PUT /api/website` answers with the new settings *and* with `success` and `changed`. Merging that answer
 * straight into the state put those two keys into the form's draft, and the next save sent them back — which
 * the API refused, field by field, with "Extra inputs are not permitted". Anything that reaches the state goes
 * through here, so a response can grow a field without the form posting it back.
 */
export function onlySiteFields(value: Partial<WebsiteSettings> | null | undefined): WebsiteSettings {
  const source = value ?? {};
  const kept = { ...DEFAULT_SITE };
  for (const key of Object.keys(DEFAULT_SITE) as (keyof WebsiteSettings)[]) {
    if (source[key] !== undefined) (kept[key] as WebsiteSettings[typeof key]) = source[key]!;
  }
  return kept;
}

/**
 * The imported themes' CSS, in the page. The copy index.html already put there is kept when its version is the
 * one the API announces; otherwise it is downloaded (with the version in the URL, so no cache in between serves
 * the old one) and replaces it. No imported theme: the <style> and the cached copy go.
 */
async function loadCustomCss(version: string): Promise<void> {
  const cached = cachedCustomCss();
  if (version === cached.version) {
    installCustomCss(version, cached.css);
    return;
  }
  if (!version) {
    installCustomCss("", "");
    return;
  }
  try {
    const css = await api.get<string>("/api/website/themes.css", { v: version });
    installCustomCss(version, typeof css === "string" ? css : "");
  } catch {
    // the cached copy (if any) stays in the page: an older look beats no look at all
  }
}

export function SiteProvider({ children }: { children: ReactNode }) {
  // the theme starts from the cached copy of the site's choice, the one index.html already painted: starting
  // from the built-in default would flip a forced theme to the system's and back while /api/website loads
  const [site, setSite] = useState<WebsiteSettings>(() => {
    const cached = cachedSiteTheme();
    return { ...DEFAULT_SITE, theme: cached.theme, theme_forced: cached.forced };
  });
  const [customThemes, setCustomThemes] = useState<CustomThemeInfo[]>(() => cachedSiteTheme().imported);
  const [loading, setLoading] = useState(true);
  const [visitorTheme, setVisitorTheme] = useStored<string | null>(THEME_KEY, null);

  const refresh = useCallback(async () => {
    try {
      const payload = await api.get<WebsitePayload>("/api/website");
      const loaded = onlySiteFields(payload);
      const imported = Array.isArray(payload.custom_themes) ? payload.custom_themes : [];
      setSite(loaded);
      setCustomThemes(imported);
      cacheSiteTheme(loaded.theme, loaded.theme_forced, imported);
      await loadCustomCss(payload.custom_themes_version ?? "");
    } catch {
      // the defaults are a working site: a daemon that is restarting must not blank the page
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // the title is the tab's title too — it is the site's name, not the panel's
  useEffect(() => {
    document.title = site.title || DEFAULT_SITE.title;
  }, [site.title]);

  // the tab's icon: the site's own (Website -> Icon), or the PulseStats one index.html ships with (public/favicon.svg)
  useEffect(() => {
    const href = imageSource(site.icon) || DEFAULT_ICON;
    const link =
      document.querySelector<HTMLLinkElement>('link[rel="icon"]') ??
      document.head.appendChild(Object.assign(document.createElement("link"), { rel: "icon" }));
    link.type = href.endsWith(".svg") ? "image/svg+xml" : "";
    link.href = href;
  }, [site.icon]);

  // the accent replaces the token every link, button and chart line reads, so one row recolours the whole site
  useEffect(() => {
    const root = document.documentElement;
    if (site.accent) {
      root.style.setProperty("--accent", site.accent);
      root.style.setProperty("--accent-strong", site.accent);
      root.style.setProperty("--focus", site.accent);
    } else {
      root.style.removeProperty("--accent");
      root.style.removeProperty("--accent-strong");
      root.style.removeProperty("--focus");
    }
  }, [site.accent]);

  const themes = useMemo(() => withImported(customThemes), [customThemes]);
  const theme = resolveTheme(visitorTheme, site.theme, site.theme_forced, themes);
  const themeDefinition = findTheme(theme, themes);
  useEffect(() => applyTheme(themeDefinition), [themeDefinition]);

  const apply = useCallback(
    (next: Partial<WebsiteSettings>) => {
      const kept = onlySiteFields(next);
      setSite(kept);
      cacheSiteTheme(kept.theme, kept.theme_forced, customThemes);
    },
    [customThemes],
  );
  const value = useMemo<SiteValue>(
    () => ({ site, loading, refresh, apply, theme, visitorTheme, setVisitorTheme, themes, customThemes }),
    [site, loading, refresh, apply, theme, visitorTheme, setVisitorTheme, themes, customThemes],
  );
  return <SiteContext.Provider value={value}>{children}</SiteContext.Provider>;
}

export function useSite(): SiteValue {
  const value = useContext(SiteContext);
  if (value === null) throw new Error("useSite must be used inside <SiteProvider>");
  return value;
}
