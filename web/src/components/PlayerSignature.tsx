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

import type { StatValue } from "../api/types";
import { Card, CopyButton, Field, Tabs } from "./ui";

const THEMES = [
  { value: "dark" as const, label: "Dark" },
  { value: "light" as const, label: "Light" },
];

type SignatureTheme = (typeof THEMES)[number]["value"];
type Format = "html" | "bbcode" | "markdown" | "url";

const FORMATS: { value: Format; label: string; hint: string }[] = [
  { value: "html", label: "HTML", hint: "A web page, or anywhere that takes HTML." },
  { value: "bbcode", label: "BBCode", hint: "Most forum signatures." },
  { value: "markdown", label: "Markdown", hint: "A README, a wiki, a Discord embed." },
  { value: "url", label: "Link", hint: "For somewhere that wants only the address." },
];

/** How many columns the card has room for. The API caps it too; this is so the UI can say why. */
const MAX_STATS = 4;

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
}: {
  serverRef: string;
  targetName: string;
  /** Their display name, for the alt text — a signature that fails to load should still say whose it is. */
  name: string;
  /** Every stat of this player, to choose the card's columns from. The profile already has them. */
  stats?: StatValue[];
}) {
  const [theme, setTheme] = useState<SignatureTheme>("dark");
  const [format, setFormat] = useState<Format>("html");
  /** Which stats the card shows. Empty = whatever the server leads its own listings with. */
  const [chosen, setChosen] = useState<string[]>([]);
  const field = useRef<HTMLTextAreaElement>(null);

  // the order is the reader's: a chosen list is drawn in the order it was picked, because "put my K/D first"
  // is most of the reason to choose at all
  const query = useMemo(() => {
    const parameters = new URLSearchParams({ theme });
    if (chosen.length) parameters.set("stats", chosen.join(","));
    return parameters.toString();
  }, [theme, chosen]);

  const image = absolute(
    `/api/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}/signature.svg` +
      `?${query}`,
  );
  const profile = absolute(`/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}`);
  const alt = `${name} on ${serverRef}`;
  // The alt text carries a player's own name, and they typed it in-game. A `"` in it would close the attribute
  // of the HTML snippet and a `[` would break the Markdown one, so each syntax gets the name it can swallow.
  // This is about handing over a snippet that is not already broken, not about safety: it never runs here.
  const altHtml = alt.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const altMarkdown = alt.replace(/([[\]\\])/g, "\\$1");

  const snippet: Record<Format, string> = {
    html: `<a href="${profile}"><img src="${image}" alt="${altHtml}" width="480" height="150"></a>`,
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

  function toggle(key: string) {
    setChosen((keys) => {
      if (keys.includes(key)) return keys.filter((one) => one !== key);
      // the card has room for four: picking a fifth replaces the stat that was picked first, which keeps one
      // click from doing nothing and leaving somebody wondering which control is broken
      return keys.length >= MAX_STATS ? [...keys.slice(1), key] : [...keys, key];
    });
  }

  return (
    <Card
      title="Share these stats"
      action={<Tabs value={theme} onChange={setTheme} options={THEMES} label="Which palette to draw it in" asSwitch />}
    >
      <p className="muted" style={{ marginTop: 0 }}>
        One picture of this profile, drawn by the server every time it is loaded — so it keeps up with the stats instead
        of being a snapshot of today. Pick the palette that suits wherever it is going.
      </p>
      {/* the real endpoint, not a mock-up of it: what is on screen here is what will be on screen there */}
      <div className="signature-preview">
        <img src={image} alt={alt} width={480} height={150} loading="lazy" />
      </div>

      {stats.length > 0 && (
        <Field
          label="What it shows"
          hint={
            chosen.length
              ? `${chosen.length} of ${MAX_STATS} columns, in the order you picked them.`
              : `Nothing picked: the card shows what ${serverRef} ranks by. Pick up to ${MAX_STATS}.`
          }
        >
          <div className="signature-stats">
            {stats.map((stat) => {
              const position = chosen.indexOf(stat.stat_key);
              return (
                <button
                  key={stat.stat_key}
                  type="button"
                  className={`signature-stat${position >= 0 ? " picked" : ""}`}
                  aria-pressed={position >= 0}
                  onClick={() => toggle(stat.stat_key)}
                >
                  {position >= 0 && <span className="signature-stat-order">{position + 1}</span>}
                  {stat.display_name}
                </button>
              );
            })}
          </div>
          {chosen.length > 0 && (
            <button type="button" className="button ghost small" onClick={() => setChosen([])}>
              Back to the default
            </button>
          )}
        </Field>
      )}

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
