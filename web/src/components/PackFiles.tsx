/**
 * What the pack pages share (#293): the shape of a pack file as `GET /api/packs` lists it, what a write answers,
 * the parts of a pack in the order they are applied, and handing a pack to the browser as a file.
 */
import type { ReactNode } from "react";

/** One pack: a file shipped in `games/`, or one made in the panel (kept in the daemon's `packs/`). */
export interface PackFile {
  pack: string;
  display_name: string | null;
  game: string | null;
  description: string | null;
  bytes: number;
  counts?: Record<string, number>;
  /** The pack this file is built on, as the file itself names it (#291). */
  extends: string | null;
  /** The packs built on this one: it cannot be deleted while there are any. */
  extended_by: string[];
  /** Made or edited in the panel: the file that counts, and the only kind that can be deleted. */
  custom: boolean;
  /** A pack of that name ships with PulseStats (when `custom` too, deleting the custom one brings it back). */
  shipped: boolean;
  /** A file that could not be read or does not resolve: listed as broken rather than hidden. */
  error?: string;
}

/** What a create, a save, a copy or a generate answers. */
export interface PackWritten {
  success: boolean;
  pack: string | null;
  counts: Record<string, number>;
  /** What the defaults import says about the resolved pack; null when the checker is not there to ask. */
  problems: string[] | null;
  /** Packs built on this one that no longer resolve after the change. */
  broken_children?: string[];
}

/** The parts of a pack, in the order they are applied — and the order they depend on each other. */
export const PACK_PARTS: [string, string][] = [
  ["entity_types", "entity types"],
  ["infos", "infos"],
  ["stats", "stats"],
  ["events", "events"],
  ["period_types", "period types"],
  ["awards", "awards"],
  ["entities", "entities"],
  ["server_config", "config values"],
];

/** "12 entity types, 80 stats, 41 entities". */
export function summarizePack(counts: Record<string, number> | undefined): string {
  const parts = PACK_PARTS.filter(([key]) => counts?.[key]).map(([key, label]) => `${counts?.[key]} ${label}`);
  return parts.length ? parts.join(", ") : "nothing yet";
}

/** The browser saves `content` as `name`: the pack goes wherever the person wants it, not only to games/. */
export function downloadPack(name: string, content: unknown) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(content, null, 4) + "\n"], { type: "application/json" }),
  );
  link.download = name.endsWith(".json") ? name : `${name}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 0);
}

/**
 * What a write found: the problems of the pack (saved anyway — a pack being written is unfinished most of the
 * time it exists) and the packs built on it that this change broke.
 */
export function PackFindings({ written, children }: { written: PackWritten; children?: ReactNode }) {
  const problems = written.problems ?? [];
  const broken = written.broken_children ?? [];
  const clean = problems.length === 0 && broken.length === 0;
  return (
    <div className={`notice ${clean ? "success" : "warn"}`} role="status">
      <strong>{written.pack ?? "The pack"}:</strong> {summarizePack(written.counts)}
      {children}
      {written.problems === null && (
        <div className="muted">The defaults import is not there to check it (no tools/ next to the daemon).</div>
      )}
      {problems.length > 0 && (
        <>
          <div>The defaults import would refuse {problems.length} thing(s):</div>
          <ul className="pack-errors">
            {problems.map((line) => (
              <li key={line}>
                <code>{line}</code>
              </li>
            ))}
          </ul>
        </>
      )}
      {broken.length > 0 && (
        <>
          <div>Packs built on it that no longer read:</div>
          <ul className="pack-errors">
            {broken.map((line) => (
              <li key={line}>
                <code>{line}</code>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
