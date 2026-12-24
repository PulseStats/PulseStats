/**
 * The sections of the dashboard and of a server's page, and how an operator arranges them (Website page,
 * `Website.PageSections`): their order, and each one shown, folded (behind its title, opened with a click) or
 * hidden.
 *
 * Which sections exist is decided here, where they are drawn: the daemon only checks the shape of the setting.
 * A stored list is read in its order; an id this build no longer has is dropped, and a section it added since is
 * put where its default puts it, so a new section appears on its own without anybody re-saving the page.
 *
 * The default (GUIDED) puts a newcomer first: what is happening now and how to join, then the players, the best and
 * the badges, with the deep numbers folded behind their titles. The other presets are a click away: ORIGINAL (the
 * pages as they were before), the same with the numbers gathered at the bottom, and COMPACT.
 */
import type { SectionMode, SectionPage, SectionSetting, WebsiteSettings } from "../api/types";

export interface SectionDefinition {
  id: string;
  label: string;
  /** One line for the Website page's editor. */
  description: string;
  /** One line for a visitor, under its title when it is folded: what opening it shows. */
  teaser?: string;
  /** A figure about the past, not what is happening now: these sit under a heading of their own when shown. */
  numbers?: boolean;
  /** Half the width of the page: consecutive ones share a row. */
  half?: boolean;
  /** Only some viewers ever see it (staff), whatever it is set to. */
  staff?: boolean;
}

export const SECTIONS: Record<SectionPage, readonly SectionDefinition[]> = {
  dashboard: [
    { id: "notice", label: "Notice", description: "The message set below, when there is one." },
    { id: "servers", label: "Servers", description: "Every server: status, players, map, address and Connect." },
    { teaser: "Players per session and new players, server by server.", id: "charts", label: "Graphs per server", description: "Players per session and new players, for each server." },
    { teaser: "Every game played here.", id: "games", label: "Games", description: "The grid of games (only with more than one)." },
    { id: "summary", label: "Tracking line", description: "“Tracking 1,234 players in 2 games on 4 servers.”", numbers: true },
    { id: "now", label: "Online now", description: "Players online and servers online.", numbers: true },
    {
      id: "today",
      label: "The last 24 hours",
      teaser: "New players, players and time played in the last 24 hours.",
      description: "New players, players and time played today, and the pack's highlights. Right after Online now, the two are one row.",
      numbers: true,
    },
  ],
  server: [
    { id: "countdowns", label: "Countdowns", description: "The countdowns set to show on the server's page." },
    { id: "live", label: "Right now", description: "Players online with a bar, map, uptime, address and a big Connect." },
    { id: "status", label: "Server row", description: "The server as one table row: status, uptime, players, IP, port." },
    { teaser: "Players per session and new players.", id: "charts", label: "Graphs", description: "Players per session and new players." },
    { teaser: "Who is playing, by team.", id: "online", label: "Online now", description: "Who is playing, by team." },
    { teaser: "Its top player, map, weapon and clan.", id: "best", label: "The best of this server", description: "Its top player, map, weapon, clan…", half: true },
    { teaser: "The maps, days and weeks running now.", id: "periods", label: "Periods", description: "The periods running now.", half: true },
    { teaser: "The events this server knows.", id: "events", label: "Events", description: "The events the server knows (staff only).", half: true, staff: true },
    { teaser: "Players, bots, sessions and events, all time.", id: "totals", label: "All-time totals", description: "Players, bots, sessions and events, all time.", numbers: true },
    { id: "ladder", label: "Badges", description: "The ladder of badges: each one's emblem, the skill it takes and how many wear it." },
    { teaser: "How many maps, weapons, clans and the rest it knows.", id: "type_counts", label: "Counts per type", description: "“3 Maps · 29 Weapons”, each a link.", numbers: true },
    { teaser: "Rounds, kills and the rest, counted server-wide.", id: "own_stats", label: "What the server counts", description: "The server's own stats, by category.", numbers: true },
    { teaser: "What the last round, map, day and week gave out.", id: "latest_awards", label: "Latest awards", description: "Who won the awards of the last round, map, day and week." },
  ],
};

type Preset = Record<SectionPage, SectionSetting[]>;
const all = (page: SectionPage, modes: Record<string, SectionMode> = {}): SectionSetting[] =>
  SECTIONS[page].map((section) => ({ id: section.id, mode: modes[section.id] ?? "shown" }));

const ordered = (ids: string[], modes: Record<string, SectionMode> = {}): SectionSetting[] =>
  ids.map((id) => ({ id, mode: modes[id] ?? "shown" }));

/**
 * The default: what a newcomer needs, first. A server's page opens on what is happening on it right now and how to
 * join, then who is playing, its best players, maps and weapons, and its ladder of badges; the deep numbers (graphs,
 * all-time totals, counts per type, what the server counts) are folded behind their titles, a click
 * away. The dashboard says what is tracked and who is online, then lists the servers to join; the last day's figures
 * and the graphs are folded. Nothing is gone: every section is still there, and ORIGINAL is the old arrangement.
 */
export const GUIDED: Preset = {
  dashboard: ordered(["notice", "summary", "now", "servers", "today", "charts", "games"], {
    today: "folded",
    charts: "folded",
  }),
  server: ordered(
    ["countdowns", "live", "online", "best", "periods", "ladder", "charts", "totals", "type_counts", "own_stats",
      "events", "status", "latest_awards"],
    {
      charts: "folded",
      totals: "folded",
      type_counts: "folded",
      own_stats: "folded",
      events: "folded",
      // the one-row table says again what "Right now" already says, with less
      status: "hidden",
    },
  ),
};

/** The pages exactly as they were before the guided default: one click away for whoever prefers them. */
export const ORIGINAL: Preset = {
  dashboard: ordered(["notice", "summary", "now", "today", "servers", "charts", "games"]),
  server: ordered(
    ["countdowns", "totals", "ladder", "type_counts", "status", "own_stats", "charts", "online", "best", "periods",
      "events", "live", "latest_awards"],
    { live: "hidden" },
  ),
};

/** Every figure still on the page, the numbers gathered at the bottom under a heading of their own. */
export const NUMBERS_LAST: Preset = {
  dashboard: all("dashboard"),
  server: all("server", { live: "hidden" }),
};

/** What is happening now first, the numbers folded behind their titles. */
export const COMPACT: Preset = {
  dashboard: [
    ...["notice", "summary", "now"].map((id) => ({ id, mode: "shown" as const })),
    { id: "today", mode: "folded" },
    { id: "servers", mode: "shown" },
    { id: "charts", mode: "folded" },
    { id: "games", mode: "shown" },
  ],
  server: [
    ...["countdowns", "live", "online", "ladder", "charts", "best", "periods", "events"].map((id) => ({ id, mode: "shown" as const })),
    { id: "totals", mode: "folded" },
    { id: "own_stats", mode: "folded" },
    { id: "status", mode: "hidden" },
    { id: "type_counts", mode: "hidden" },
    { id: "latest_awards", mode: "shown" },
  ],
};

export const PRESETS = { guided: GUIDED, original: ORIGINAL, numbers_last: NUMBERS_LAST, compact: COMPACT } as const;

export const PRESET_LABELS: Record<keyof typeof PRESETS, string> = {
  guided: "Newcomers first (default)",
  original: "Original",
  numbers_last: "Numbers at the bottom",
  compact: "Compact",
};

/**
 * One page's sections as they are drawn: the stored order, without the ids this build does not know, and every
 * section it knows but the stored list lacks put back where the defaults have it. The dashboard's games and
 * graphs also answer to the older Show games / Show charts switches, so turning one off before these existed
 * still holds.
 */
export function resolveSections(site: WebsiteSettings, page: SectionPage): (SectionSetting & SectionDefinition)[] {
  const known = new Map(SECTIONS[page].map((section) => [section.id, section]));
  const stored = (site.page_sections?.[page] ?? []).filter((row) => known.has(row.id));
  // nothing stored: the guided default; a section the stored list lacks goes where the default puts it
  const order = stored.length ? [...stored] : [...GUIDED[page]];
  GUIDED[page].forEach((fallback, index) => {
    if (!order.some((row) => row.id === fallback.id)) order.splice(Math.min(index, order.length), 0, fallback);
  });
  return order.map((row) => {
    let mode = row.mode;
    if (page === "dashboard" && ((row.id === "games" && !site.show_games) || (row.id === "charts" && !site.show_charts)))
      mode = "hidden";
    return { ...known.get(row.id)!, ...row, mode };
  });
}

/** Which preset a list is, when it is one, for the editor to say so. */
export function presetOf(page: SectionPage, rows: SectionSetting[]): keyof typeof PRESETS | null {
  for (const [name, preset] of Object.entries(PRESETS) as [keyof typeof PRESETS, Preset][]) {
    if (preset[page].length === rows.length && preset[page].every((row, i) => rows[i].id === row.id && rows[i].mode === row.mode))
      return name;
  }
  return null;
}
