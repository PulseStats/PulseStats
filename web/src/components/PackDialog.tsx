/**
 * Load a game pack into a server, from the panel (#170).
 *
 * A new server starts with the built-in types and nothing else. Giving it a schema meant one of two things:
 * connecting a game plugin that registers its own bundle on every connect, or running
 * `tools/clone_defaults.sql` against the database by hand. Neither is available to somebody who has the panel
 * open and a second server to set up, so this is the third way.
 *
 * It **registers** rather than replaces — exactly what a plugin's own bundle does on connect: a definition that
 * exists is updated, one that does not is added, nothing is deleted. So applying a pack twice is the same as
 * applying it once, and applying one to a server that already has a schema does not throw away stats; the
 * values stay with the definitions. The dialog says this before the button, because "load a pack" reads like
 * something that could flatten a running server.
 *
 * The result is reported item by item when anything failed. A pack is half-applied-with-a-list far more often
 * than it is wholly bad — one award naming a stat nothing has registered yet, say — and "could not apply the
 * pack" would hide both which part and the fact that the rest went in.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import { useApi } from "../hooks/useApi";
import { Badge, ErrorBox, Field, Modal, Spinner, useToast } from "./ui";

/** One file in `games/`, as `GET /api/servers/{ref}/packs` describes it. */
interface Pack {
  pack: string;
  display_name: string | null;
  game: string | null;
  description: string | null;
  bytes: number;
  counts?: Record<string, number>;
  /** A file that could not be read or is not an object: listed as broken rather than hidden. */
  error?: string;
}

interface Applied {
  success: boolean;
  pack: string;
  counts: Record<string, number>;
  errors: string[];
  note?: string;
}

/** The parts of a pack, in the order they are applied — and the order they depend on each other. */
const PARTS: [string, string][] = [
  ["entity_types", "entity types"],
  ["infos", "infos"],
  ["stats", "stats"],
  ["events", "events"],
  ["period_types", "period types"],
  ["awards", "awards"],
  ["entities", "entities"],
];

export default function PackDialog({
  serverRef,
  serverName,
  onClose,
  onApplied,
}: {
  serverRef: string;
  serverName: string;
  onClose: () => void;
  onApplied: () => void;
}) {
  const packs = useApi<{ items: Pack[] }>(serverPath(serverRef, "/packs"));
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Applied | null>(null);
  const toast = useToast();

  const items = packs.data?.items ?? [];
  const pack = items.find((item) => item.pack === chosen);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const applied = await api.post<Applied>(serverPath(serverRef, "/apply-pack"), { pack: chosen });
      setResult(applied);
      if (applied.success) toast.success(`${chosen} applied to ${serverName}`, summarize(applied.counts));
      else toast.failure(`${chosen} applied with ${applied.errors.length} problem(s)`, summarize(applied.counts));
      onApplied();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Load a game pack into ${serverName}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            {result ? "Close" : "Cancel"}
          </button>
          <button
            type="submit"
            form="pack-form"
            className="button"
            disabled={busy || !chosen || Boolean(pack?.error)}
          >
            {busy ? "Applying…" : result ? "Apply it again" : "Apply the pack"}
          </button>
        </>
      }
    >
      <form id="pack-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint">
          A pack is registered, not replaced: a definition that is already here is updated, a missing one is
          added, and nothing is ever deleted. Stats stay with their definitions, so applying a pack to a server
          that has already been counting does not lose anything — and applying the same pack twice does what
          applying it once did.
        </p>

        {packs.error ? (
          <ErrorBox error={packs.error} onRetry={packs.reload} />
        ) : packs.loading && !packs.data ? (
          <Spinner />
        ) : items.length === 0 ? (
          <p className="field-hint">
            There is no pack file in the daemon&rsquo;s <code>games/</code> folder.
          </p>
        ) : (
          <>
            <Field label="Pack" htmlFor="pack-choice">
              <select
                id="pack-choice"
                className="input"
                required
                value={chosen}
                onChange={(event) => {
                  setChosen(event.target.value);
                  setResult(null);
                }}
              >
                <option value="">Pick a pack…</option>
                {items.map((item) => (
                  <option key={item.pack} value={item.pack}>
                    {item.display_name || item.pack}
                    {item.error ? " (unreadable)" : ""}
                  </option>
                ))}
              </select>
            </Field>

            {pack?.error && (
              <div className="notice warn" role="alert">
                <strong>{pack.pack} cannot be read:</strong> {pack.error}
              </div>
            )}

            {pack && !pack.error && (
              <div className="stack tight">
                {pack.description && <p className="field-hint">{pack.description}</p>}
                <div className="row pack-parts">
                  <code>{pack.pack}</code>
                  {PARTS.map(([key, label]) =>
                    pack.counts?.[key] ? (
                      <Badge key={key}>
                        {pack.counts[key]} {label}
                      </Badge>
                    ) : null,
                  )}
                </div>
              </div>
            )}
          </>
        )}

        {result && (
          <div className={`notice ${result.success ? "success" : "warn"}`} role="status">
            <strong>
              {result.success ? "Applied" : `Applied with ${result.errors.length} problem(s)`}:
            </strong>{" "}
            {summarize(result.counts)}
            {result.note && <div className="muted">{result.note}</div>}
            {result.errors.length > 0 && (
              <ul className="pack-errors">
                {result.errors.map((line) => (
                  <li key={line}>
                    <code>{line}</code>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </form>
    </Modal>
  );
}

/** "12 entity types, 80 stats, 41 entities" — what actually went in, in the pack's own order. */
function summarize(counts: Record<string, number>): string {
  const parts = PARTS.filter(([key]) => counts[key]).map(([key, label]) => `${counts[key]} ${label}`);
  return parts.length ? parts.join(", ") : "nothing to register";
}
