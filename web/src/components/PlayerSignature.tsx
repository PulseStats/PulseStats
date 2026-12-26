/**
 * The share card on a player's profile: their stats as one picture, and the snippet to paste it (#238).
 *
 * The picture itself is an SVG the API draws (`.../players/{target}/signature.svg`), so this component builds
 * no card of its own — it shows the real endpoint in an `<img>`, which is exactly how it will look wherever it
 * ends up. A hand-drawn preview that merely resembles the output stays accurate for about one release.
 *
 * Why a snippet and not a download button: the point of the endpoint is that it is **live**. A pasted `<img>`
 * re-renders with whatever the player's stats are the next time somebody loads the thread; a downloaded file is
 * their stats on the day they downloaded it, and it is wrong forever after.
 *
 * The snippet is a **read-only `<textarea>`**, not a button and not a `<code>` block. That is the fix for the
 * first version of this card, which used `CopyValue`: the whole value was the inside of a `<button>`, and text
 * inside a button cannot be selected — a drag starts a click, not a selection — so anybody who wanted to grab
 * half the HTML by hand simply could not, and four 200-character values stacked in a two-column grid wrapped
 * into a wall. One format at a time, in a field that behaves like a field: selectable, scrollable, select-all
 * on focus, with the copy button beside it for the common case.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityDetail, StatValue } from "../api/types";
import { Can, Card, CopyButton, Field, SwitchRow, Tabs, useToast } from "./ui";

/** The card's palettes before the profile says which there are: the website's themes (signature.py THEMES). */
const THEMES = [
  { value: "pulse", label: "Pulse" },
  { value: "aurora", label: "Aurora" },
  { value: "dark", label: "Dark" },
  { value: "light", label: "Light" },
  { value: "nebula", label: "Nebula" },
  { value: "sandstone", label: "Sandstone" },
  { value: "armory", label: "Armory" },
  { value: "horizon", label: "Horizon" },
];

type Format = "html" | "bbcode" | "markdown" | "url";

const FORMATS: { value: Format; label: string; hint: string }[] = [
  { value: "html", label: "HTML", hint: "A web page, or anywhere that takes HTML." },
  { value: "bbcode", label: "BBCode", hint: "Most forum signatures." },
  { value: "markdown", label: "Markdown", hint: "A README, a wiki, a Discord embed." },
  { value: "url", label: "Link", hint: "For somewhere that wants only the address." },
];

/** How many stats fit on one row of the card: past that it grows a row (#245), it does not shrink the figures. */
const PER_ROW = 4;
/** The card's own height for one row, and what each extra row adds: `signature.py`'s layout, in one place. */
const CARD_WIDTH = 480;
const CARD_HEIGHT = 150;
const ROW_HEIGHT = 52;
/** What `?activity=1` adds to it. */
const ACTIVITY_HEIGHT = 50;
/** The card with the favourites (`signature.py` WIDE): the stats a list of lines, two columns past six of them. */
const WIDE_WIDTH = 680;
const HEADER_AND_FOOTER = 104;
const LIST_ROW = 24;
const FAVOURITE_ROW = 40;
const ONE_COLUMN = 6;
/** The cap the API enforces, used until the profile says what it really is (`signature.max_stats`). */
const MAX_STATS = 16;

/**
 * An absolute URL for a panel path.
 *
 * Absolute on purpose: a relative `/api/...` is meaningless in a forum post on another domain, and the one
 * value somebody must be able to copy and have work is the one that names this host. `VITE_API_BASE` is
 * honoured for the deployments where the API is not on the panel's origin.
 */
function absolute(path: string): string {
  const base = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");
  if (/^https?:\/\//i.test(base)) return `${base}${path}`;
  if (typeof window === "undefined") return `${base}${path}`;
  return `${window.location.origin}${base}${path}`;
}

export default function PlayerSignature({
  serverRef,
  targetName,
  name,
  stats = [],
  defaults = [],
  maxStats = MAX_STATS,
  settings,
  onDefaultsSaved,
}: {
  serverRef: string;
  targetName: string;
  /** Their display name, for the alt text — a signature that fails to load should still say whose it is. */
  name: string;
  /** Every stat of this player, to choose the card's columns from. The profile already has them. */
  stats?: StatValue[];
  /**
   * The stat keys the card draws when nothing is picked (`signature.stats` of the profile).
   *
   * It comes from the API because it leads with the stat *this server* ranks by, which the browser cannot
   * work out from a stats array. The picker starts from these, so picking a fifth stat is the four defaults
   * **plus one** (#245) rather than a card that silently drops them — which is what a client-side guess at
   * the defaults would have done.
   */
  defaults?: string[];
  /** The cap the API enforces (`signature.max_stats`). */
  maxStats?: number;
  /** The rest of the profile's `signature`: the server's defaults, the themes, the ranking's columns and bars. */
  settings?: EntityDetail["signature"];
  /** After a manager saved the server's defaults: the profile reloads them. */
  onDefaultsSaved?: () => void;
}) {
  const fallback = settings?.defaults ?? { theme: "dark", bars: false, activity: false, activity_days: 14, favourites: true };
  const themes = settings?.themes ?? THEMES;
  /** The theme, bars and chart the reader chose; null follows the server's default, and leaves it out of the link. */
  const [chosenTheme, setTheme] = useState<string | null>(null);
  const [chosenBars, setBars] = useState<boolean | null>(null);
  const theme = chosenTheme ?? fallback.theme;
  const showBars = chosenBars ?? fallback.bars;
  const [saving, setSaving] = useState(false);
  const toast = useToast();
  const [format, setFormat] = useState<Format>("html");
  /**
   * Which stats the card shows, in order. Null until somebody touches the picker, which is NOT the same as an
   * empty list: null means "whatever the server leads with" and leaves `?stats=` out of the URL, so a card
   * nobody has configured follows the server when its pack changes. An empty list is a deliberate "none".
   */
  const [chosen, setChosen] = useState<string[] | null>(null);
  /** Their last days as bars under the stats: the server's default until the reader picks. */
  const [chosenActivity, setActivity] = useState<boolean | null>(null);
  const activity = chosenActivity ?? fallback.activity;
  /** Their team, weapon, map... beside the stats, on a wider card. */
  const [chosenFavourites, setFavourites] = useState<boolean | null>(null);
  const defaultFavourites = fallback.favourites ?? true;
  const favourites = chosenFavourites ?? defaultFavourites;
  const field = useRef<HTMLTextAreaElement>(null);

  // what the picker shows as picked: the reader's list, or the defaults it starts from
  const picked = chosen ?? defaults;

  // the order is the reader's: a chosen list is drawn in the order it was picked, because "put my K/D first"
  // is most of the reason to choose at all
  // only what the reader changed goes into the link: the rest follows the server's defaults, so a manager who
  // changes them changes every card pasted without its own choice
  const query = useMemo(() => {
    const parameters = new URLSearchParams();
    if (chosenTheme && chosenTheme !== fallback.theme) parameters.set("theme", chosenTheme);
    if (chosen && chosen.length) parameters.set("stats", chosen.join(","));
    if (chosenActivity !== null && chosenActivity !== fallback.activity) parameters.set("activity", chosenActivity ? "1" : "0");
    if (chosenBars !== null && chosenBars !== fallback.bars) parameters.set("bars", chosenBars ? "1" : "0");
    if (chosenFavourites !== null && chosenFavourites !== defaultFavourites) parameters.set("favourites", chosenFavourites ? "1" : "0");
    return parameters.toString();
  }, [chosenTheme, chosen, chosenActivity, chosenBars, chosenFavourites, fallback.theme, fallback.activity, fallback.bars, defaultFavourites]);

  // the columns to choose from: the ranking's own (activity, playtime) first, then every stat
  const choices = [
    ...(settings?.builtins ?? []).map((builtin) => ({ key: builtin.key, label: builtin.label })),
    ...stats.map((stat) => ({ key: stat.stat_key, label: stat.display_name })),
  ];
  const withBars = new Set(settings?.bars ?? []);

  /** This card's choice as every player's default (definitions.manage): PUT .../players/signature-defaults. */
  async function saveDefaults() {
    setSaving(true);
    try {
      await api.put(serverPath(serverRef, "/players/signature-defaults"), {
        theme,
        stats: chosen ?? [],
        bars: showBars,
        activity,
        activity_days: fallback.activity_days,
        favourites,
      });
      toast.success("The server's signature saved", "Every card pasted without its own choice now draws this.");
      setTheme(null);
      setBars(null);
      setActivity(null);
      setFavourites(null);
      setChosen(null);
      onDefaultsSaved?.();
    } catch (caught) {
      toast.failure("Could not save it", caught);
    } finally {
      setSaving(false);
    }
  }

  // the picture's real size, so the HTML snippet's width/height and the preview's box are what the API draws
  // rather than what it used to draw: four stats is one row, the fifth starts a second one
  const shown = Math.min(picked.length || PER_ROW, maxStats);
  const liked = favourites ? (settings?.favourites ?? 0) : 0;
  const rows = liked ? (shown <= ONE_COLUMN ? shown : Math.ceil(shown / 2)) : Math.max(1, Math.ceil(shown / PER_ROW));
  const width = liked ? WIDE_WIDTH : CARD_WIDTH;
  const height =
    (liked
      ? HEADER_AND_FOOTER + Math.max(rows * LIST_ROW, liked * FAVOURITE_ROW) + 12
      : CARD_HEIGHT + (rows - 1) * ROW_HEIGHT) + (activity ? ACTIVITY_HEIGHT : 0);

  const image = absolute(
    `/api/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}/signature.svg` +
      (query ? `?${query}` : ""),
  );
  const profile = absolute(`/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}`);
  const alt = `${name} on ${serverRef}`;
  // The alt text carries a player's own name, and they typed it in-game. A `"` in it would close the attribute
  // of the HTML snippet and a `[` would break the Markdown one, so each syntax gets the name it can swallow.
  // This is about handing over a snippet that is not already broken, not about safety: it never runs here.
  const altHtml = alt.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const altMarkdown = alt.replace(/([[\]\\])/g, "\\$1");

  const snippet: Record<Format, string> = {
    html: `<a href="${profile}"><img src="${image}" alt="${altHtml}" width="${width}" height="${height}"></a>`,
    bbcode: `[url=${profile}][img]${image}[/img][/url]`,
    markdown: `[![${altMarkdown}](${image})](${profile})`,
    url: image,
  };
  const current = FORMATS.find((entry) => entry.value === format) ?? FORMATS[0];
  const value = snippet[format];

  // Switching format, theme or columns rewrites the field under a selection made on the old value. Re-selecting
  // is both the honest thing to do and the useful one — but only while the field has focus, so this never
  // steals a selection somebody made somewhere else on the page.
  useEffect(() => {
    const element = field.current;
    if (element && document.activeElement === element) element.select();
  }, [value]);

  /**
   * Add a stat to the card, or take it off again.
   *
   * The first click starts from the **defaults**, not from nothing: the card was already showing those four,
   * and a picker that threw them away on the first click was the complaint in #245 ("selecting one adds it to
   * the current four-defaults"). From there the card grows a row per four stats, so there is no replacing and
   * no silent swap until `maxStats`, where the API stops too — and a click that would be the seventeenth does
   * nothing rather than quietly dropping somebody's first choice.
   */
  function toggle(key: string) {
    setChosen((current) => {
      const keys = current ?? defaults;
      if (keys.includes(key)) return keys.filter((one) => one !== key);
      return keys.length >= maxStats ? keys : [...keys, key];
    });
  }

  return (
    <Card
      title="Share these stats"
      action={
        <select
          className="input input-narrow"
          aria-label="Which of the website's themes to draw it in"
          value={theme}
          onChange={(event) => setTheme(event.target.value)}
        >
          {themes.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
              {option.value === fallback.theme ? " (server default)" : ""}
            </option>
          ))}
        </select>
      }
    >
      <p className="muted" style={{ marginTop: 0 }}>
        One picture of this profile, drawn by the server every time it is loaded — so it keeps up with the stats instead
        of being a snapshot of today. Pick the theme, the stats and their bars, and whether it shows the favourites and
        charts the last days.
      </p>
      {/* the real endpoint, not a mock-up of it: what is on screen here is what will be on screen there.
          `height` follows the rows the chosen stats need, so the box does not jump as the picture loads. */}
      <div className="signature-preview">
        <img src={image} alt={alt} width={width} height={height} loading="lazy" />
      </div>

      {choices.length > 0 && (
        <Field
          label="What it shows"
          hint={
            picked.length >= maxStats
              ? `${picked.length} stats — the most a card can hold. Take one off to add another.`
              : chosen
                ? `${picked.length} ${picked.length === 1 ? "stat" : "stats"} in ${rows} ${rows === 1 ? "row" : "rows"}, in the order you picked them. Up to ${maxStats}.`
                : `The ${picked.length} ${serverRef} leads with. Picking another ADDS it to these — the card grows with them.`
          }
        >
          <div className="signature-stats">
            {choices.map((stat) => {
              const position = picked.indexOf(stat.key);
              // a stat that is picked but has no number yet is one of the defaults: the picker starts from
              // them, so they are shown as picked before anybody has touched a thing
              return (
                <button
                  key={stat.key}
                  type="button"
                  className={`signature-stat${position >= 0 ? " picked" : ""}`}
                  aria-pressed={position >= 0}
                  disabled={position < 0 && picked.length >= maxStats}
                  onClick={() => toggle(stat.key)}
                  title={withBars.has(stat.key) ? "It has a bar in the Players ranking" : undefined}
                >
                  {position >= 0 && <span className="signature-stat-order">{position + 1}</span>}
                  {stat.label}
                  {withBars.has(stat.key) && <span className="signature-stat-bar" aria-label="with a bar" />}
                </button>
              );
            })}
          </div>
          {chosen && (
            <button type="button" className="button ghost small" onClick={() => setChosen(null)}>
              Back to the default
            </button>
          )}
        </Field>
      )}

      {/* The chart is a checkbox and not a third tab: it is not an either/or with the palette, and a
          signature on a clan page is really asked "do they still play here", which no total answers. */}
      <Field
        label="Their last fortnight"
        htmlFor="signature-activity"
        hint="A bar per day — how long they played, scaled to their own busiest day. It makes the card taller."
      >
        <label className="row" htmlFor="signature-activity" style={{ gap: "0.5rem", alignItems: "center" }}>
          <input
            id="signature-activity"
            type="checkbox"
            checked={activity}
            onChange={(event) => setActivity(event.target.checked)}
          />
          <span className="muted">Chart the last 14 days under the stats</span>
        </label>
      </Field>

      <SwitchRow
        label="Favourites"
        hint="Their team, weapon, map… with a picture each, beside the stats. It makes the card wider."
        checked={favourites}
        onChange={setFavourites}
      />

      <SwitchRow
        label="Bars"
        hint="Under each column that has one, the bar the Players ranking draws for it (its Columns' bars)."
        checked={showBars}
        onChange={setBars}
      />

      <Can permission="definitions.manage">
        <div className="row signature-defaults">
          <button type="button" className="button ghost small" disabled={saving} onClick={() => void saveDefaults()}>
            {saving ? "Saving…" : "Make this the server's default"}
          </button>
          <span className="muted">
            What every card draws when its link does not choose: the theme, the stats, the favourites, the bars and the chart.
          </span>
        </div>
      </Can>

      <Field label="Paste this" hint={current.hint} htmlFor="signature-snippet">
        <Tabs
          value={format}
          onChange={setFormat}
          options={FORMATS.map((entry) => ({ value: entry.value, label: entry.label }))}
          label="Which syntax to paste"
          asSwitch
        />
        <div className="signature-snippet">
          <textarea
            id="signature-snippet"
            ref={field}
            className="input mono"
            value={value}
            readOnly
            rows={2}
            spellCheck={false}
            // Select-all on FOCUS and nowhere else. Focus fires on mousedown, before a drag has happened, so
            // one click takes the whole value and a drag still selects part of it by hand. The same thing on
            // click would undo that: a drag ends in a click event, which would re-select everything the
            // moment somebody let go — and selecting part of the markup is the thing a <button> made
            // impossible in the first place.
            onFocus={(event) => event.currentTarget.select()}
          />
          <CopyButton value={value} label={`Copy ${current.label}`} />
        </div>
      </Field>
    </Card>
  );
}
