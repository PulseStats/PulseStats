/**
 * The Website page's imported themes (#229): a list, and an editor for one.
 *
 * A theme is a .css file. The quickest start is the starter file: every variable the panel's stylesheet uses,
 * with the values of the built-in theme picked as "Based on", so making a theme is changing values rather than
 * guessing names. Whatever the file does not set comes from that base (styles.css matches `data-base-theme`),
 * so deleting lines is fine too. After the variables, any other CSS rule may follow: it only applies while the
 * page is in this theme. What the daemon refuses (another site's URLs, @import, script) is in
 * pulsestats/api/web/themes.py; it answers with the line, which the editor shows under the text.
 *
 * The editor checks as you type (`POST /api/website/themes/preview`, which saves nothing) and paints a sample
 * with the result: the sample carries `data-theme="custom-preview"`, the id the preview is compiled under, so it
 * reads the edited variables and nothing else. Rules other than variables only apply to the whole page, which
 * "Try it on this page" does until the editor closes.
 */
import { useEffect, useRef, useState, type ChangeEvent } from "react";

import { api } from "../api/client";
import type { CustomThemeSource } from "../api/types";
import { useSite } from "../site/SiteContext";
import { applyTheme, CUSTOM_STYLE_ID, findTheme, groupThemes, THEMES } from "../site/themes";
import { ThemeSwatch } from "./ThemePicker";
import { Badge, Can, Card, Field, errorText, useConfirm, useToast } from "./ui";

const PREVIEW_ID = "custom-preview";
const PREVIEW_STYLE_ID = "pulsestats-theme-preview";
const MAX_FILE_BYTES = 64 * 1024;

interface Draft {
  /** null while it is a new theme */
  id: string | null;
  label: string;
  base: string;
  description: string;
  css: string;
}

/** Every custom property the panel's own stylesheet declares on the page (the shared block and Dark's). */
function panelVariables(): string[] {
  const names = new Set<string>();
  const visit = (rules: CSSRuleList) => {
    for (const rule of Array.from(rules)) {
      if (rule instanceof CSSStyleRule && /^:root\b/.test(rule.selectorText)) {
        for (const property of Array.from(rule.style)) if (property.startsWith("--")) names.add(property);
      }
    }
  };
  for (const sheet of Array.from(document.styleSheets)) {
    const owner = (sheet.ownerNode as HTMLElement | null)?.id;
    if (owner === CUSTOM_STYLE_ID || owner === PREVIEW_STYLE_ID) continue;
    try {
      visit(sheet.cssRules);
    } catch {
      /* a stylesheet from another origin cannot be read: it is not the panel's anyway */
    }
  }
  return Array.from(names);
}

/** The starter file: every variable with the base theme's value, and what a theme may and may not do. */
export function starterCss(base: string): string {
  const theme = findTheme(base) ?? THEMES[0];
  const probe = document.createElement("div");
  probe.hidden = true;
  probe.dataset.theme = theme.id;
  document.body.appendChild(probe);
  const style = getComputedStyle(probe);
  const lines = panelVariables().map((name) => `  ${name}: ${style.getPropertyValue(name).trim()};`);
  probe.remove();
  return `/*
 * A PulseStats theme, started from ${theme.label}.
 *
 * Every variable below is what ${theme.label} uses today. Change the ones you want and delete the others: a
 * variable this file does not set comes from the theme picked as "Based on" on the Website page.
 *
 * After the :root block, any other CSS rule may follow (for example .card { border-width: 2px; }): it only
 * applies while the page is in this theme. Not allowed: @import, url() to another site (upload a picture on
 * the Website page and use its /api/images/... path, or a data:image/ URL), and the character "<".
 */
:root {
${lines.join("\n")}
}
`;
}

function download(name: string, css: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([css], { type: "text/css" }));
  link.download = `${name}.css`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 0);
}

/** "ocean-blue.css" -> "Ocean blue" */
function labelFromFile(name: string): string {
  const stem = name.replace(/\.[^.]+$/, "").replace(/[-_]+/g, " ").trim();
  return (stem.charAt(0).toUpperCase() + stem.slice(1)).slice(0, 40) || "Imported theme";
}

function ThemeSample({ base }: { base: string }) {
  return (
    <div id="theme-sample" className="theme-sample" data-theme={PREVIEW_ID} data-base-theme={base} aria-label="Sample in the theme being edited">
      <h3>Leaderboard</h3>
      <div className="theme-sample-card">
        <div className="theme-sample-row">
          <span>
            <span className="medal-gold">●</span> Player One
          </span>
          <strong>1 204</strong>
        </div>
        <div className="theme-sample-row">
          <span>
            <span className="medal-silver">●</span> Player Two
          </span>
          <span className="muted">980</span>
        </div>
        <div className="theme-sample-row">
          <span>
            <span className="medal-bronze">●</span> Player Three
          </span>
          <span className="muted">712</span>
        </div>
        <p className="muted" style={{ margin: 0 }}>
          Muted text, and <a href="#theme-sample">a link</a>.
        </p>
        <input className="input" placeholder="A field" aria-label="Sample field" />
        <div className="row">
          <button type="button" className="button small">
            Button
          </button>
          <button type="button" className="button ghost small">
            Ghost
          </button>
          <Badge tone="online">Online</Badge>
          <Badge tone="warn">Warning</Badge>
        </div>
      </div>
    </div>
  );
}

function Editor({ initial, onClose }: { initial: Draft; onClose: (saved: boolean) => void }) {
  const { refresh, theme: pageTheme, themes } = useSite();
  const [draft, setDraft] = useState(initial);
  const [problem, setProblem] = useState<string | null>(null);
  const [summary, setSummary] = useState<string>("");
  const [onPage, setOnPage] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  // check and compile as the text changes; the compiled CSS paints the sample (and the page when asked)
  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const result = await api.post<{ css: string; variables: number; rules: number }>(
          "/api/website/themes/preview",
          { css: draft.css },
        );
        if (cancelled) return;
        let style = document.getElementById(PREVIEW_STYLE_ID) as HTMLStyleElement | null;
        if (!style) {
          style = Object.assign(document.createElement("style"), { id: PREVIEW_STYLE_ID });
          document.head.appendChild(style);
        }
        style.textContent = result.css;
        setProblem(null);
        setSummary(`${result.variables} variable(s), ${result.rules} other rule(s).`);
      } catch (caught) {
        if (!cancelled) setProblem(errorText(caught));
      }
    }, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [draft.css]);

  // the whole page in the edited theme, only while "Try it on this page" is on
  useEffect(() => {
    if (!onPage) return;
    applyTheme({ id: PREVIEW_ID, label: "", scheme: "dark", group: "colours", description: "", base: draft.base });
    return () => applyTheme(findTheme(pageTheme, themes));
  }, [onPage, draft.base, pageTheme, themes]);
  useEffect(() => () => document.getElementById(PREVIEW_STYLE_ID)?.remove(), []);

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  async function save() {
    setBusy(true);
    try {
      const body = { label: draft.label.trim(), base: draft.base, description: draft.description.trim(), css: draft.css };
      if (draft.id) await api.put(`/api/website/themes/${encodeURIComponent(draft.id)}`, body);
      else await api.post("/api/website/themes", body);
      await refresh();
      toast.success(draft.id ? "The theme was updated" : "The theme was imported", "Visitors can pick it now.");
      onClose(true);
    } catch (caught) {
      setProblem(errorText(caught));
      toast.failure("Could not save the theme", caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title={draft.id ? `Edit ${initial.label}` : "New theme"}
      action={
        <div className="row">
          <button type="button" className="button ghost small" onClick={() => download(draft.label || "theme", draft.css)}>
            Download
          </button>
          <button type="button" className="button ghost small" onClick={() => onClose(false)} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="button small"
            onClick={save}
            disabled={busy || Boolean(problem) || !draft.label.trim() || !draft.css.trim()}
          >
            {busy ? "Saving…" : draft.id ? "Save" : "Import"}
          </button>
        </div>
      }
    >
      <div className="custom-theme-editor">
        <div>
          <Field label="Name" htmlFor="custom-theme-label" hint="What visitors pick it by.">
            <input
              id="custom-theme-label"
              className="input"
              maxLength={40}
              value={draft.label}
              onChange={(event) => set("label", event.target.value)}
            />
          </Field>
          <Field
            label="Based on"
            htmlFor="custom-theme-base"
            hint="Every variable the file does not set comes from this theme, and so does light or dark (scrollbars, date pickers)."
          >
            <select
              id="custom-theme-base"
              className="input input-narrow"
              value={draft.base}
              onChange={(event) => set("base", event.target.value)}
            >
              {/* grouped like the pickers: basing a theme on Armory or Horizon also takes its shapes or its layout */}
              {groupThemes(THEMES).map((group) => (
                <optgroup key={group.id} label={group.label}>
                  {group.themes.map((theme) => (
                    <option key={theme.id} value={theme.id}>
                      {theme.label}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </Field>
          <Field label="Description" htmlFor="custom-theme-description" hint="One line on the Website page. Optional.">
            <input
              id="custom-theme-description"
              className="input"
              maxLength={160}
              value={draft.description}
              onChange={(event) => set("description", event.target.value)}
            />
          </Field>
          <Field
            label="CSS"
            htmlFor="custom-theme-css"
            error={problem}
            hint={summary || "Checked as you type; nothing is saved until you press Import or Save."}
          >
            <textarea
              id="custom-theme-css"
              className="input custom-theme-source"
              spellCheck={false}
              value={draft.css}
              aria-invalid={Boolean(problem) || undefined}
              onChange={(event) => set("css", event.target.value)}
            />
          </Field>
        </div>
        <div>
          <span className="field-label">Preview</span>
          <ThemeSample base={draft.base} />
          <label className="switch-row" style={{ marginTop: "var(--space-3)" }}>
            <input type="checkbox" checked={onPage} onChange={(event) => setOnPage(event.target.checked)} />
            <span>
              <span className="field-label">Try it on this page</span>
              <span className="field-hint">
                The sample shows the variables. Other rules (.card, @media…) only apply to the whole page: this shows
                them here until the editor closes. Nobody else sees it.
              </span>
            </span>
          </label>
        </div>
      </div>
    </Card>
  );
}

export default function CustomThemes() {
  const { customThemes, refresh } = useSite();
  const [editing, setEditing] = useState<Draft | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const fileInput = useRef<HTMLInputElement>(null);
  const toast = useToast();

  async function edit(id: string) {
    try {
      const source = await api.get<CustomThemeSource>(`/api/website/themes/${encodeURIComponent(id)}`);
      setEditing({ id: source.id, label: source.label, base: source.base, description: source.description, css: source.css });
    } catch (caught) {
      toast.failure("Could not open the theme", caught);
    }
  }

  async function downloadOne(id: string) {
    try {
      const source = await api.get<CustomThemeSource>(`/api/website/themes/${encodeURIComponent(id)}`);
      download(source.id, source.css);
    } catch (caught) {
      toast.failure("Could not download the theme", caught);
    }
  }

  async function remove(id: string, label: string) {
    const confirmed = await confirm({
      title: `Delete ${label}?`,
      body: "Visitors who picked it go back to the site's default. If it is the site's default, the default goes back to following the device.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/website/themes/${encodeURIComponent(id)}`);
      await refresh();
      toast.success("The theme was deleted");
    } catch (caught) {
      toast.failure("Could not delete the theme", caught);
    }
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      toast.failure("This file is too big", `A theme may be ${MAX_FILE_BYTES / 1024} KB at most.`);
      return;
    }
    setEditing({ id: null, label: labelFromFile(file.name), base: "dark", description: "", css: await file.text() });
  }

  if (editing) {
    return <Editor key={editing.id ?? "new"} initial={editing} onClose={() => setEditing(null)} />;
  }

  return (
    <Card
      title="Imported themes"
      action={
        <Can permission="settings.manage">
          <div className="row">
            <button type="button" className="button ghost small" onClick={() => download("pulsestats-theme", starterCss("dark"))}>
              Starter file
            </button>
            <button
              type="button"
              className="button ghost small"
              onClick={() => setEditing({ id: null, label: "", base: "dark", description: "", css: starterCss("dark") })}
            >
              New theme
            </button>
            <button type="button" className="button small" onClick={() => fileInput.current?.click()}>
              Import a .css file
            </button>
            <input ref={fileInput} type="file" accept=".css,text/css" hidden onChange={importFile} />
          </div>
        </Can>
      }
    >
      {confirmDialog}
      <p className="muted">
        A theme of your own, from a .css file: the panel&apos;s variables in a <code>:root {"{ … }"}</code> block (the
        starter file has every one of them), and any other rule after it. What the file does not set comes from the
        built-in theme it is based on. Imported themes join the visitors&apos; picker, and one can be the default
        above.
      </p>
      {customThemes.length === 0 ? (
        <p className="muted">No imported theme yet.</p>
      ) : (
        <ul className="custom-theme-list">
          {customThemes.map((theme) => (
            <li key={theme.id} className="custom-theme-row">
              <ThemeSwatch theme={theme.id} />
              <span className="theme-option-text">
                <strong>{theme.label}</strong>
                <span className="muted">
                  {theme.description || "No description"} · based on {findTheme(theme.base)?.label ?? theme.base} ·{" "}
                  <code>{theme.id}</code>
                </span>
              </span>
              <Can permission="settings.view">
                <button type="button" className="button ghost small" onClick={() => downloadOne(theme.id)}>
                  Download
                </button>
              </Can>
              <Can permission="settings.manage">
                <button type="button" className="button ghost small" onClick={() => edit(theme.id)}>
                  Edit
                </button>
                <button type="button" className="button ghost small danger" onClick={() => remove(theme.id, theme.label)}>
                  Delete
                </button>
              </Can>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
