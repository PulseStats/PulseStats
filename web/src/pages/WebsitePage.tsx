/**
 * What the public site looks like: its name, its theme, its accent colour and the notice on the dashboard.
 *
 * The theme is the default every visitor starts in, and - when "force" is on - the only one: the sidebar's
 * picker disappears and a visitor's own choice stops counting until it is turned off again (#217). The built-in
 * themes are site/themes.ts plus one block of styles.css each; the imported ones (#229) are edited here, in
 * components/CustomThemes.tsx, and can be the default like any other.
 *
 * These are `Website.*` rows of `pulsestats_settings`, and they are the one family the API reads on every
 * request instead of at startup — so saving here changes the site immediately, with no restart. Everything on
 * the Settings page decides how the daemon *runs* and is read once; this decides how it *looks*.
 *
 * The form keeps a draft and saves the whole thing at once, with a preview of the dashboard notice beside it:
 * the point of a message is how it reads on the page, which a text field alone does not tell you.
 */
import { useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import type { WebsiteSettings } from "../api/types";
import { DEFAULT_ICON, onlySiteFields, useSite } from "../site/SiteContext";
import { ImageInput } from "../components/ImageInput";
import CustomThemes from "../components/CustomThemes";
import SectionsEditor from "../components/SectionsEditor";
import { ThemeSwatch } from "../components/ThemePicker";
import { groupThemes, SYSTEM_THEME } from "../site/themes";
import {
  Can,
  Card,
  Field,
  Spinner,
  SwitchRow,
  Thumb,
  errorText,
  useToast,
} from "../components/ui";

/** "Follow the system", first of the choices for the default; every theme follows it, imported ones included. */
const SYSTEM_CHOICE = {
  id: SYSTEM_THEME,
  group: "colours" as const,
  label: "Follow the device",
  description: "Dark or Light, whichever the visitor's device asks for.",
};

const TONES: { value: WebsiteSettings["message_tone"]; label: string }[] = [
  { value: "info", label: "Information" },
  { value: "warn", label: "Warning" },
  { value: "danger", label: "Important" },
];

/** A few colours that already pass contrast on both surfaces; anything else can be typed. */
const SUGGESTED = ["#4c8dff", "#1baf7a", "#eb6834", "#9085e9", "#e34948", "#eda100"];

// an object (the page sections) is compared by what it holds, not by which copy it is
const same = (a: unknown, b: unknown) => (typeof a === "object" ? JSON.stringify(a) === JSON.stringify(b) : a === b);

export default function WebsitePage() {
  const { site, loading, apply, themes } = useSite();
  // the same families as the visitors' picker, "follow the device" leading the palettes it chooses between
  const themeGroups = groupThemes(themes).map((group) =>
    group.id === "colours" ? { ...group, themes: [SYSTEM_CHOICE, ...group.themes] } : group,
  );
  const [draft, setDraft] = useState<WebsiteSettings>(site);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  // the site is read again when an imported theme changes, on this very page: what is being edited stays
  const base = useRef(site);
  useEffect(() => {
    const before = base.current;
    base.current = site;
    setDraft((current) => {
      const edited = (Object.keys(current) as (keyof WebsiteSettings)[]).filter((key) => !same(current[key], before[key]));
      return onlySiteFields({ ...site, ...Object.fromEntries(edited.map((key) => [key, current[key]])) });
    });
  }, [site]);

  function set<K extends keyof WebsiteSettings>(key: K, value: WebsiteSettings[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  const dirty = (Object.keys(draft) as (keyof WebsiteSettings)[]).filter((key) => !same(draft[key], site[key]));
  const badAccent = Boolean(draft.accent) && !/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(draft.accent);

  async function save() {
    if (!dirty.length || badAccent) return;
    setBusy(true);
    setError(null);
    try {
      // exactly the fields the API takes: its answer also carries `success` and `changed`, and posting those
      // back is a 422 ("Extra inputs are not permitted") on the next save
      const saved = await api.put<WebsiteSettings>("/api/website", onlySiteFields(draft));
      const stored = onlySiteFields({ ...draft, ...saved });
      setDraft(stored);
      apply(stored);
      toast.success("The site was updated", "It is live now — no restart needed.");
    } catch (caught) {
      setError(errorText(caught));
      toast.failure("Could not save the site", caught);
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Spinner />;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Website</h1>
          <p>
            How the site presents itself to everyone who opens it, visitors included. Unlike the daemon's
            settings these take effect immediately — there is nothing to restart.
          </p>
        </div>
        <Can permission="settings.manage">
          <div className="row">
            {dirty.length > 0 && (
              <button type="button" className="button ghost" onClick={() => setDraft(site)} disabled={busy}>
                Discard
              </button>
            )}
            <button type="button" className="button" onClick={save} disabled={busy || !dirty.length || badAccent}>
              {busy ? "Saving…" : dirty.length ? `Save ${dirty.length} change(s)` : "Saved"}
            </button>
          </div>
        </Can>
      </header>

      {error && (
        <div className="notice danger" role="alert">
          {error}
        </div>
      )}

      <div className="grid wide">
        <Card title="Identity">
          <Field label="Name" htmlFor="site-title" hint="Shown in the sidebar, the header and the browser tab.">
            <input
              id="site-title"
              className="input"
              maxLength={64}
              value={draft.title}
              onChange={(event) => set("title", event.target.value)}
            />
          </Field>
          <Field label="Tagline" htmlFor="site-tagline" hint="One line under the title on the dashboard. Optional.">
            <input
              id="site-tagline"
              className="input"
              maxLength={160}
              placeholder="Zombie Escape since 2014"
              value={draft.tagline}
              onChange={(event) => set("tagline", event.target.value)}
            />
          </Field>

          <Field
            label="Logo"
            htmlFor="site-logo"
            hint="Shown beside the name. Upload one (it can be cropped on the way) or paste a path; a path is read from the site's root, so /logo.png and logo.png are the same. Empty uses the PulseStats logo."
          >
            <div className="row">
              <Thumb src={draft.logo || DEFAULT_ICON} name={draft.title || "PulseStats"} size="md" />
              <ImageInput
                id="site-logo"
                value={draft.logo}
                onChange={(next) => set("logo", next.trim())}
                placeholder="/images/logo.png"
                preview={false}
                previewName={draft.title || "PulseStats"}
              />
              {draft.logo && (
                <button type="button" className="button ghost small" onClick={() => set("logo", "")}>
                  Clear
                </button>
              )}
            </div>
          </Field>

          <Field
            label="Browser tab icon"
            htmlFor="site-icon"
            hint="A .png or .svg, square and small (.ico can only be pasted as a path — uploading takes the formats a browser can draw). Empty keeps the built-in one."
          >
            <div className="row">
              <Thumb src={draft.icon} name={draft.title || "PulseStats"} size="sm" />
              <ImageInput
                id="site-icon"
                value={draft.icon}
                onChange={(next) => set("icon", next.trim())}
                placeholder="/favicon.png"
                preview={false}
                previewName={draft.title || "PulseStats"}
              />
              {draft.icon && (
                <button type="button" className="button ghost small" onClick={() => set("icon", "")}>
                  Clear
                </button>
              )}
            </div>
          </Field>
          <p className="muted">
            The daemon stores the text and never the file. <strong>Upload</strong> puts the picture in the
            folder the API serves under <code>/api/images/</code> and fills the field in with its path; a
            picture hosted anywhere else works just as well — paste the path or the URL.
          </p>
        </Card>

        <Card title="Appearance">
          <fieldset className="field theme-field">
            <legend className="field-label">Default theme</legend>
            <p className="field-hint flush">Where every visitor starts. Palettes only recolour the site; the other two change how it looks.</p>
            {themeGroups.map((group) => (
              <div key={group.id} className="theme-group" role="group" aria-labelledby={`theme-group-${group.id}`}>
                <div className="theme-group-head">
                  <strong id={`theme-group-${group.id}`}>{group.label}</strong>
                  <span className="muted">{group.description}</span>
                </div>
                <div className="theme-options">
                  {group.themes.map((choice) => (
                    <label key={choice.id} className="theme-option">
                      <input
                        type="radio"
                        className="visually-hidden"
                        name="site-theme"
                        value={choice.id}
                        checked={draft.theme === choice.id}
                        onChange={() => set("theme", choice.id)}
                      />
                      <ThemeSwatch theme={choice.id} />
                      <span className="theme-option-text">
                        <strong>{choice.label}</strong>
                        <span className="muted">{choice.description}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            ))}
          </fieldset>
          <SwitchRow
            label="Force this theme for everybody"
            hint={
              draft.theme_forced
                ? "Visitors cannot pick another theme: the sidebar's picker is hidden, and the choice they had made is ignored until this is turned off."
                : "Off: this is only where visitors start, and each can pick another theme in the sidebar (kept in their browser)."
            }
            checked={draft.theme_forced}
            onChange={(value) => set("theme_forced", value)}
          />

          <Field
            label="Accent colour"
            htmlFor="site-accent"
            hint="Links, buttons and the charts, in every theme. Empty keeps each theme's own."
            error={badAccent ? "A hex colour, like #4c8dff." : undefined}
          >
            <div className="row">
              <input
                id="site-accent"
                className="input mono input-narrow"
                maxLength={32}
                placeholder="#4c8dff"
                value={draft.accent}
                aria-invalid={badAccent || undefined}
                onChange={(event) => set("accent", event.target.value.trim())}
              />
              <input
                type="color"
                className="input input-colour"
                aria-label="Pick the accent colour"
                value={/^#[0-9a-fA-F]{6}$/.test(draft.accent) ? draft.accent : "#4c8dff"}
                onChange={(event) => set("accent", event.target.value)}
              />
              {draft.accent && (
                <button type="button" className="button ghost small" onClick={() => set("accent", "")}>
                  Built-in
                </button>
              )}
            </div>
          </Field>
          <div className="row" style={{ marginTop: "0.4rem" }}>
            {SUGGESTED.map((colour) => (
              <button
                key={colour}
                type="button"
                className="swatch"
                style={{ background: colour }}
                aria-label={`Use ${colour}`}
                aria-pressed={draft.accent.toLowerCase() === colour}
                onClick={() => set("accent", colour)}
              />
            ))}
          </div>
        </Card>
      </div>

      <CustomThemes />

      <Card title="Dashboard notice">
        <Field
          label="Message"
          htmlFor="site-message"
          hint="Shown at the top of the dashboard for everyone. Leave it empty for no notice."
        >
          <textarea
            id="site-message"
            className="input"
            rows={3}
            maxLength={1000}
            placeholder="The server moves to a new host on Saturday — expect a short outage."
            value={draft.message}
            onChange={(event) => set("message", event.target.value)}
          />
        </Field>
        <Field label="How it reads" htmlFor="site-tone">
          <select
            id="site-tone"
            className="input input-narrow"
            value={draft.message_tone}
            onChange={(event) => set("message_tone", event.target.value as WebsiteSettings["message_tone"])}
          >
            {TONES.map((entry) => (
              <option key={entry.value} value={entry.value}>
                {entry.label}
              </option>
            ))}
          </select>
        </Field>
        <span className="field-label">Preview</span>
        {draft.message.trim() ? (
          <div className={`notice ${draft.message_tone === "info" ? "" : draft.message_tone}`} role="status">
            {draft.message}
          </div>
        ) : (
          <p className="muted">No notice: the dashboard starts with its numbers.</p>
        )}
      </Card>

      <Card title="Dashboard and server pages">
        <SectionsEditor draft={draft} onChange={(patch) => setDraft((current) => ({ ...current, ...patch }))} />
        <SwitchRow
          label="Games page: fold each game's servers"
          hint={
            draft.fold_game_servers
              ? "Each game shows a Show servers button, and its servers open with a click (a single game, or one a search matched, starts open)."
              : "Off: every game lists all of its servers, as it always has."
          }
          checked={draft.fold_game_servers}
          onChange={(value) => set("fold_game_servers", value)}
        />
      </Card>

      <Card title="Players' Activity bar">
        <p className="muted">
          The Activity bar of the players page and of every profile: full while they play and for the grace days after
          they were last here, then a little emptier every day they stay away. A bar chosen for the Activity column
          (Ranking table → Bar) replaces it.
        </p>
        <div className="field-row">
          <Field label="Full for … days" hint="After they were last here." htmlFor="site-activity-grace">
            <input
              id="site-activity-grace"
              className="input input-narrow"
              type="number"
              min={0}
              max={365}
              value={draft.activity_grace_days}
              onChange={(event) => set("activity_grace_days", Number(event.target.value))}
            />
          </Field>
          <Field label="Then loses … % a day" hint="0 never empties it." htmlFor="site-activity-decay">
            <input
              id="site-activity-decay"
              className="input input-narrow"
              type="number"
              min={0}
              max={100}
              value={draft.activity_decay_per_day}
              onChange={(event) => set("activity_decay_per_day", Number(event.target.value))}
            />
          </Field>
          <Field label="Counts the days played of the last …" hint="Its tooltip: played on N of the last … days." htmlFor="site-activity-days">
            <input
              id="site-activity-days"
              className="input input-narrow"
              type="number"
              min={1}
              max={365}
              value={draft.activity_days}
              onChange={(event) => set("activity_days", Number(event.target.value))}
            />
          </Field>
        </div>
        <p className="field-hint">
          {draft.activity_decay_per_day > 0
            ? `Empty after ${draft.activity_grace_days + Math.ceil(100 / draft.activity_decay_per_day)} days away.`
            : "It never empties: anybody seen once stays full."}
        </p>
      </Card>
    </>
  );
}
