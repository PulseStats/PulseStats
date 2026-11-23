/**
 * What the public site looks like: its name, its theme, its accent colour and the notice on the dashboard.
 *
 * These are `Website.*` rows of `pulsestats_settings`, and they are the one family the API reads on every
 * request instead of at startup — so saving here changes the site immediately, with no restart. Everything on
 * the Settings page decides how the daemon *runs* and is read once; this decides how it *looks*.
 *
 * The form keeps a draft and saves the whole thing at once, with a preview of the dashboard notice beside it:
 * the point of a message is how it reads on the page, which a text field alone does not tell you.
 */
import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { WebsiteSettings } from "../api/types";
import { onlySiteFields, useSite } from "../site/SiteContext";
import { ImageInput } from "../components/ImageInput";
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

const THEMES: { value: WebsiteSettings["theme"]; label: string; hint: string }[] = [
  { value: "system", label: "Follow the system", hint: "Light or dark, whichever the visitor's device asks for." },
  { value: "light", label: "Light", hint: "Light unless the visitor picks otherwise." },
  { value: "dark", label: "Dark", hint: "Dark unless the visitor picks otherwise." },
];

const TONES: { value: WebsiteSettings["message_tone"]; label: string }[] = [
  { value: "info", label: "Information" },
  { value: "warn", label: "Warning" },
  { value: "danger", label: "Important" },
];

/** A few colours that already pass contrast on both surfaces; anything else can be typed. */
const SUGGESTED = ["#4c8dff", "#1baf7a", "#eb6834", "#9085e9", "#e34948", "#eda100"];

export default function WebsitePage() {
  const { site, loading, apply } = useSite();
  const [draft, setDraft] = useState<WebsiteSettings>(site);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  useEffect(() => setDraft(onlySiteFields(site)), [site]);

  function set<K extends keyof WebsiteSettings>(key: K, value: WebsiteSettings[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  const dirty = (Object.keys(draft) as (keyof WebsiteSettings)[]).filter((key) => draft[key] !== site[key]);
  const badAccent = Boolean(draft.accent) && !/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(draft.accent);

  async function save() {
    if (!dirty.length || badAccent) return;
    setBusy(true);
    setError(null);
    try {
      // exactly the fields the API takes: its answer also carries `success` and `changed`, and posting those
      // back is a 422 ("Extra inputs are not permitted") on the next save
      const saved = await api.put<WebsiteSettings>("/api/website", onlySiteFields(draft));
      apply(onlySiteFields({ ...draft, ...saved }));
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
            hint="Shown beside the name. Upload one (it can be cropped on the way) or paste a path; a path is read from the site's root, so /logo.png and logo.png are the same. Empty uses the first letter of the name."
          >
            <div className="row">
              <Thumb src={draft.logo} name={draft.title || "PulseStats"} size="md" />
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
          <Field label="Default theme" htmlFor="site-theme" hint={THEMES.find((entry) => entry.value === draft.theme)?.hint}>
            <select
              id="site-theme"
              className="input"
              value={draft.theme}
              onChange={(event) => set("theme", event.target.value as WebsiteSettings["theme"])}
            >
              {THEMES.map((entry) => (
                <option key={entry.value} value={entry.value}>
                  {entry.label}
                </option>
              ))}
            </select>
          </Field>
          <p className="muted">
            A visitor who picks a theme with the sidebar's toggle keeps their own choice; this is what everyone
            else gets.
          </p>

          <Field
            label="Accent colour"
            htmlFor="site-accent"
            hint="Links, buttons and the charts. Empty keeps the built-in blue."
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

      <Card title="What the dashboard shows">
        <SwitchRow
          label="The games section"
          hint="The grid of games under the servers. Worth turning off with a single game."
          checked={draft.show_games}
          onChange={(value) => set("show_games", value)}
        />
        <SwitchRow
          label="The per-server graphs"
          hint="Players per session and new players, one pair per server."
          checked={draft.show_charts}
          onChange={(value) => set("show_charts", value)}
        />
      </Card>
    </>
  );
}
