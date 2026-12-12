/**
 * The Website page's arrangement of the dashboard and of a server's page (`Website.PageSections`): every
 * section of each, in its order, each shown, folded behind its title, or hidden.
 *
 * A row is dragged to where it goes (or moved with its arrows, which is also how a keyboard does it), and its
 * switch says how it shows. The presets fill the list in one click: Original, the pages as they always were;
 * Numbers at the bottom, the same figures with the totals gathered last; and Compact, what is happening now
 * first with the numbers folded away. Anything after that is the operator's
 * own, and the editor says so. Original - the pages as they always were - is what a site that never saved this
 * gets.
 *
 * The dashboard's games and graphs were two switches before this existed (Show games / Show charts); they are
 * these rows now, and saving writes those two settings to match, so nothing reading them disagrees.
 */
import { useState } from "react";

import type { SectionMode, SectionPage, SectionSetting, WebsiteSettings } from "../api/types";
import { PRESET_LABELS, PRESETS, presetOf, resolveSections } from "../site/pageSections";
import { IconChevronDown } from "./icons";
import { Badge, Tabs } from "./ui";

const MODES: { value: SectionMode; label: string }[] = [
  { value: "shown", label: "Shown" },
  { value: "folded", label: "Folded" },
  { value: "hidden", label: "Hidden" },
];

const PAGES: { value: SectionPage; label: string }[] = [
  { value: "dashboard", label: "Dashboard" },
  { value: "server", label: "Server page" },
];

export default function SectionsEditor({
  draft,
  onChange,
  disabled = false,
}: {
  draft: WebsiteSettings;
  onChange: (patch: Partial<WebsiteSettings>) => void;
  disabled?: boolean;
}) {
  const [page, setPage] = useState<SectionPage>("dashboard");
  const [dragged, setDragged] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const rows = resolveSections(draft, page);
  const preset = presetOf(page, rows);

  function save(next: SectionSetting[]) {
    const plain = next.map(({ id, mode }) => ({ id, mode }));
    const patch: Partial<WebsiteSettings> = { page_sections: { ...draft.page_sections, [page]: plain } };
    if (page === "dashboard") {
      // the two switches these rows replaced, kept in step for whatever still reads them
      patch.show_games = plain.find((row) => row.id === "games")?.mode !== "hidden";
      patch.show_charts = plain.find((row) => row.id === "charts")?.mode !== "hidden";
    }
    onChange(patch);
  }

  function move(from: number, to: number) {
    if (to < 0 || to >= rows.length || from === to) return;
    const next = [...rows];
    const [row] = next.splice(from, 1);
    next.splice(to, 0, row);
    save(next);
  }

  return (
    <div className="sections-editor">
      <div className="sections-editor-head">
        <Tabs label="Which page" value={page} onChange={setPage} options={PAGES} />
        <div className="row sections-editor-presets">
          <span className="muted">Start from</span>
          {(Object.keys(PRESETS) as (keyof typeof PRESETS)[]).map((name) => (
            <button
              key={name}
              type="button"
              className={`button small${preset === name ? "" : " ghost"}`}
              aria-pressed={preset === name}
              disabled={disabled}
              onClick={() => save(PRESETS[name][page])}
            >
              {PRESET_LABELS[name]}
            </button>
          ))}
          {!preset && <Badge tone="info">custom</Badge>}
        </div>
      </div>
      <p className="field-hint">
        Drag a section to move it, or use its arrows. <strong>Folded</strong> shows only its title, and a visitor
        opens it with a click.
      </p>
      <ol className="sections-list">
        {rows.map((row, index) => (
          <li
            key={row.id}
            className={`sections-row ${row.mode}${dragged === index ? " dragging" : ""}${
              over === index && dragged !== null && dragged !== index ? (dragged < index ? " drop-after" : " drop-before") : ""
            }`}
            draggable={!disabled}
            onDragStart={(event) => {
              setDragged(index);
              event.dataTransfer.effectAllowed = "move";
              event.dataTransfer.setData("text/plain", row.id);
            }}
            onDragOver={(event) => {
              event.preventDefault();
              if (over !== index) setOver(index);
            }}
            onDragLeave={() => setOver((current) => (current === index ? null : current))}
            onDrop={(event) => {
              event.preventDefault();
              if (dragged !== null) move(dragged, index);
              setDragged(null);
              setOver(null);
            }}
            onDragEnd={() => {
              setDragged(null);
              setOver(null);
            }}
          >
            <span className="sections-grip" aria-hidden="true" />
            <span className="sections-position" aria-hidden="true">
              {index + 1}
            </span>
            <span className="sections-text">
              <strong>
                {row.label} {row.staff && <Badge>staff only</Badge>}
              </strong>
              <span className="muted">{row.description}</span>
            </span>
            <Tabs
              label={`How ${row.label} shows`}
              asSwitch
              value={row.mode}
              onChange={(mode) => save(rows.map((one) => (one.id === row.id ? { ...one, mode } : one)))}
              options={MODES}
            />
            <span className="sections-arrows">
              <button
                type="button"
                className="button ghost small icon"
                aria-label={`Move ${row.label} up`}
                disabled={disabled || index === 0}
                onClick={() => move(index, index - 1)}
              >
                <IconChevronDown style={{ transform: "rotate(180deg)" }} />
              </button>
              <button
                type="button"
                className="button ghost small icon"
                aria-label={`Move ${row.label} down`}
                disabled={disabled || index === rows.length - 1}
                onClick={() => move(index, index + 1)}
              >
                <IconChevronDown />
              </button>
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
