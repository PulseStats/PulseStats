/**
 * The admin's editor of a player type's Opponents tab (data.opponents).
 *
 * The tab's sections are already derived from the pack's own event rules; this only chooses which of those
 * stats are shown, in which order, or removes the tab from the profile altogether. "Back to the defaults"
 * clears the choice, so every stat the server can derive is shown again.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityTypeDetail } from "../api/types";
import { useApi } from "../hooks/useApi";
import { SearchPicker } from "./SearchPicker";
import { Badge, Empty, ErrorBox, Modal, Spinner, errorText } from "./ui";

function OpponentsForm({
  serverRef,
  type,
  onClose,
  onSaved,
}: {
  serverRef: string;
  type: EntityTypeDetail;
  onClose: () => void;
  onSaved: () => void;
}) {
  const available = type.opponent_stats ?? [];
  const defaults = available.map((stat) => stat.stat_key);
  const config = type.opponents ?? { enabled: true, stats: null };
  const chosenBefore = Array.isArray(type.data?.opponents);
  const initial = config.stats ?? defaults;

  const [enabled, setEnabled] = useState(config.enabled);
  const [stats, setStats] = useState<string[]>(initial);
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const labels = new Map(available.map((stat) => [stat.stat_key, stat]));
  const shown = new Set(stats);
  const addable = available.filter((stat) => !shown.has(stat.stat_key));
  const isDefault = enabled && stats.length === defaults.length && stats.every((key, index) => key === defaults[index]);

  const move = (index: number, by: number) =>
    setStats((list) => {
      const next = [...list];
      const target = index + by;
      if (target < 0 || target >= next.length) return list;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });

  async function save(payload: Record<string, unknown> | null) {
    setBusy(true);
    setError(null);
    try {
      await api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(type.code)}`), {
        opponents: payload ?? {},
      });
      onSaved();
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  function saveChosen() {
    if (isDefault) {
      void save(null);
      return;
    }
    const sameStats = stats.length === defaults.length && stats.every((key, index) => key === defaults[index]);
    void save({
      enabled,
      ...(sameStats && enabled ? {} : { stats }),
    });
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Opponents tab · ${type.display_name}`}
      footer={
        <>
          {(chosenBefore || config.stats !== null || !config.enabled) && (
            <button type="button" className="button ghost" disabled={busy} onClick={() => save(null)}>
              Back to the defaults
            </button>
          )}
          <span className="spacer" />
          <button type="button" className="button ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="button" disabled={busy} onClick={saveChosen}>
            Save
          </button>
        </>
      }
    >
      <p className="muted">
        Who each player's two-sided stats were against is derived from the pack's own event rules. Choose which of
        those stats get a section, in their order, or remove the tab from profiles entirely.{" "}
        {!chosenBefore && config.stats === null && config.enabled && " These are the defaults: change them and they become this server's choice."}
      </p>
      <label className="row">
        <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
        Show the Opponents tab on player profiles
      </label>
      {available.length === 0 ? (
        <Empty>No stat of this type can derive opponents from the server's events yet.</Empty>
      ) : (
        <>
          <ol className="ranking-columns">
            {stats.map((key, index) => {
              const stat = labels.get(key);
              return (
                <li key={key} className="row">
                  <span className="cell-main truncate">{stat?.display_name ?? key}</span>
                  {stat && <Badge tone="info">{key}</Badge>}
                  {stat?.is_hidden && <Badge tone="warn">hidden</Badge>}
                  <span className="spacer" />
                  <button
                    type="button"
                    className="button ghost small"
                    aria-label={`Move ${stat?.display_name ?? key} left`}
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="button ghost small"
                    aria-label={`Move ${stat?.display_name ?? key} right`}
                    disabled={index === stats.length - 1}
                    onClick={() => move(index, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className="button ghost small"
                    aria-label={`Remove ${stat?.display_name ?? key}`}
                    onClick={() => setStats((list) => list.filter((_, at) => at !== index))}
                  >
                    ✕
                  </button>
                </li>
              );
            })}
          </ol>
          <div className="row">
            <SearchPicker
              ariaLabel="A stat to add"
              value={adding}
              onChange={setAdding}
              placeholder="Add a stat…"
              options={addable.map((stat) => ({
                value: stat.stat_key,
                label: stat.display_name,
                key: stat.stat_key,
                note: stat.is_hidden ? "hidden" : undefined,
                group: "Stats",
              }))}
            />
            <button
              type="button"
              className="button ghost"
              disabled={!adding}
              onClick={() => {
                setStats((list) => [...list, adding]);
                setAdding("");
              }}
            >
              Add
            </button>
          </div>
        </>
      )}
      {error && <p className="field-error">{error}</p>}
    </Modal>
  );
}

/** Mounted while open: reads the player type (its discovered opponent stats and saved choice). */
export default function OpponentsEditor({
  serverRef,
  typeCode,
  onClose,
  onSaved,
}: {
  serverRef: string;
  typeCode: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const type = useApi<EntityTypeDetail>(serverPath(serverRef, `/entity-types/${encodeURIComponent(typeCode)}`));
  if (!type.data) {
    return (
      <Modal open onClose={onClose} title="Opponents tab">
        {type.error ? <ErrorBox error={type.error} onRetry={type.reload} /> : <Spinner />}
      </Modal>
    );
  }
  return <OpponentsForm serverRef={serverRef} type={type.data} onClose={onClose} onSaved={onSaved} />;
}
