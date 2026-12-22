/**
 * The categories (sections) of a type's stats and infos: the tabs of its pages and the menus of !stats. Added,
 * renamed, put in order and removed here, then saved at once (PUT .../entity-types/<code>/sections).
 *
 * General stays - it holds whatever has no other category - and a category that still holds a stat or an info
 * cannot be removed: move them first (the API says which). The type's main stat is in none.
 */
import { useMemo, useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityTypeDetail, Section } from "../api/types";
import { sectionKey } from "./SchemaForms";
import { IconPlus, IconTrash } from "./icons";
import { Badge, Card, Field, errorText, useToast } from "./ui";

type Row = { key: string; name: string };

export default function CategoriesEditor({
  serverRef,
  detail,
  onSaved,
}: {
  serverRef: string;
  detail: EntityTypeDetail;
  onSaved: () => void;
}) {
  const initial: Row[] = (detail.sections ?? []).map((section: Section) => ({ key: section.key, name: section.name }));
  const [rows, setRows] = useState<Row[]>(initial);
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  // how many stats and infos each category holds (the main stat is in none)
  const counts = useMemo(() => {
    const found: Record<string, number> = {};
    for (const definition of [...detail.stats, ...detail.infos]) {
      if ("stat_key" in definition && definition.stat_key === detail.main_stat) continue;
      found[definition.section] = (found[definition.section] ?? 0) + 1;
    }
    return found;
  }, [detail]);

  const dirty = JSON.stringify(rows) !== JSON.stringify(initial);
  const newKey = sectionKey(adding);
  const addError = adding.trim() && rows.some((row) => row.key === newKey) ? "There is already a category with that key." : null;

  function move(index: number, by: number) {
    const next = [...rows];
    const [row] = next.splice(index, 1);
    next.splice(index + by, 0, row);
    setRows(next);
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.put(serverPath(serverRef, `/entity-types/${encodeURIComponent(detail.code)}/sections`), {
        sections: rows.map((row) => ({ key: row.key, name: row.name.trim() })),
      });
      toast.success("Categories saved", "The pages and !stats show them in this order.");
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title={`Categories (${rows.length})`}
      action={
        dirty ? (
          <div className="row nowrap">
            <button type="button" className="button ghost small" onClick={() => setRows(initial)} disabled={busy}>
              Discard
            </button>
            <button type="button" className="button small" onClick={() => void save()} disabled={busy || rows.some((row) => !row.name.trim())}>
              {busy ? "Saving…" : "Save the categories"}
            </button>
          </div>
        ) : undefined
      }
    >
      <p className="field-hint flush">
        Every stat and info is shown in one: a tab of its pages on the website, a menu of <code>!stats</code> in game.
      </p>
      {error && (
        <div className="notice danger" role="alert">
          {error}
        </div>
      )}
      <ul className="categories-editor">
        {rows.map((row, index) => (
          <li key={row.key} className="categories-row">
            <input
              className="input"
              aria-label={`Name of the category ${row.key}`}
              maxLength={64}
              value={row.name}
              onChange={(event) =>
                setRows(rows.map((other, at) => (at === index ? { ...other, name: event.target.value } : other)))
              }
            />
            <code className="muted">{row.key}</code>
            <Badge>{counts[row.key] ?? 0}</Badge>
            <div className="row nowrap">
              <button type="button" className="button ghost small" aria-label={`Move ${row.name} up`} disabled={index === 0} onClick={() => move(index, -1)}>
                ↑
              </button>
              <button
                type="button"
                className="button ghost small"
                aria-label={`Move ${row.name} down`}
                disabled={index === rows.length - 1}
                onClick={() => move(index, 1)}
              >
                ↓
              </button>
              <button
                type="button"
                className="button ghost small"
                aria-label={`Remove ${row.name}`}
                title={row.key === "general" ? "General stays" : counts[row.key] ? "Move its stats and infos first" : "Remove"}
                disabled={row.key === "general" || Boolean(counts[row.key])}
                onClick={() => setRows(rows.filter((_, at) => at !== index))}
              >
                <IconTrash />
              </button>
            </div>
          </li>
        ))}
      </ul>
      <form
        className="categories-add"
        onSubmit={(event) => {
          event.preventDefault();
          if (!adding.trim() || addError) return;
          setRows([...rows, { key: newKey, name: adding.trim() }]);
          setAdding("");
        }}
      >
        <Field label="New category" htmlFor={`section-new-${detail.code}`} error={addError} hint={adding.trim() ? `Key: ${newKey}` : undefined}>
          <input
            id={`section-new-${detail.code}`}
            className="input"
            maxLength={64}
            placeholder="Objectives"
            value={adding}
            onChange={(event) => setAdding(event.target.value)}
          />
        </Field>
        <button type="submit" className="button ghost small" disabled={!adding.trim() || Boolean(addError)}>
          <IconPlus /> Add
        </button>
      </form>
    </Card>
  );
}
