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
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "../api/client";
import { imageSource } from "../components/ui";
import { useStored } from "../hooks/useApi";
import type { WebsiteSettings } from "../api/types";
import { applyTheme, cachedSiteTheme, cacheSiteTheme, resolveTheme, THEME_KEY } from "./themes";

export const DEFAULT_SITE: WebsiteSettings = {
  title: "PulseStats",
  tagline: "",
  logo: "",
  icon: "",
  theme: "system",
  theme_forced: false,
  accent: "",
  message: "",
  message_tone: "info",
  show_games: true,
  show_charts: true,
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

export function SiteProvider({ children }: { children: ReactNode }) {
  // the theme starts from the cached copy of the site's choice, the one index.html already painted: starting
  // from the built-in default would flip a forced theme to the system's and back while /api/website loads
  const [site, setSite] = useState<WebsiteSettings>(() => {
    const cached = cachedSiteTheme();
    return { ...DEFAULT_SITE, theme: cached.theme, theme_forced: cached.forced };
  });
  const [loading, setLoading] = useState(true);
  const [visitorTheme, setVisitorTheme] = useStored<string | null>(THEME_KEY, null);

  const refresh = useCallback(async () => {
    try {
      const loaded = onlySiteFields(await api.get<WebsiteSettings>("/api/website"));
      setSite(loaded);
      cacheSiteTheme(loaded.theme, loaded.theme_forced);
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

  // the tab's icon: the <link> is created on demand, because index.html ships without one
  useEffect(() => {
    const href = imageSource(site.icon);
    const existing = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (!href) {
      existing?.remove();
      return;
    }
    const link = existing ?? document.head.appendChild(Object.assign(document.createElement("link"), { rel: "icon" }));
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

  const theme = resolveTheme(visitorTheme, site.theme, site.theme_forced);
  useEffect(() => applyTheme(theme), [theme]);

  const apply = useCallback((next: Partial<WebsiteSettings>) => {
    const kept = onlySiteFields(next);
    setSite(kept);
    cacheSiteTheme(kept.theme, kept.theme_forced);
  }, []);
  const value = useMemo<SiteValue>(
    () => ({ site, loading, refresh, apply, theme, visitorTheme, setVisitorTheme }),
    [site, loading, refresh, apply, theme, visitorTheme, setVisitorTheme],
  );
  return <SiteContext.Provider value={value}>{children}</SiteContext.Provider>;
}

export function useSite(): SiteValue {
  const value = useContext(SiteContext);
  if (value === null) throw new Error("useSite must be used inside <SiteProvider>");
  return value;
}
