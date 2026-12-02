/**
 * The game packs (the daemon's `games/` and the ones made here, in its `packs/`), and everything that can be done to
 * one from the panel (#293).
 *
 * Before, a pack could only be *loaded* from here; making one meant writing JSON by hand on the machine the daemon
 * runs on. Now a pack can be opened and edited, made new (blank, built on another one, or from a file), copied —
 * as the same file, or as a child that only says what it changes (#291) —, downloaded and deleted. A pack can also
 * be made out of a running server, from that server's page ("Make a pack").
 *
 * A save writes what was asked even when the defaults import would refuse part of it, and says what: a pack being
 * written is unfinished most of the time it exists. What is refused is a file that is not a pack at all — not an
 * object, or an `extends` that does not resolve — because every pack built on it would stop working too.
 */
import { useState } from "react";

import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import JsonEditor, { isPlainObject } from "../components/JsonEditor";
import {
  PACK_PARTS,
  PackFindings,
  downloadPack,
  summarizePack,
  type PackFile,
  type PackWritten,
} from "../components/PackFiles";
import { Badge, Card, ErrorBox, Field, Modal, Spinner, Table, errorText, useConfirm, useToast } from "../components/ui";
import { useApi } from "../hooks/useApi";

type Dialog =
  | { kind: "new" }
  | { kind: "open"; pack: PackFile }
  | { kind: "copy"; pack: PackFile }
  | null;

export default function PacksPage() {
  const { can } = useAuth();
  const manage = can("definitions.manage");
  const packs = useApi<{ items: PackFile[] }>("/api/packs");
  const [dialog, setDialog] = useState<Dialog>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();
  const items = packs.data?.items ?? [];

  async function download(pack: PackFile) {
    try {
      const file = await api.get<{ content: unknown }>(`/api/packs/${encodeURIComponent(pack.pack)}`);
      downloadPack(pack.pack, file.content);
    } catch (caught) {
      toast.failure(`Could not read ${pack.pack}`, caught);
    }
  }

  async function remove(pack: PackFile) {
    const confirmed = await confirm({
      title: pack.shipped ? `Go back to the shipped ${pack.pack}?` : `Delete ${pack.pack}?`,
      body: pack.shipped ? (
        <p>
          The changes made here are deleted and the version that ships with PulseStats counts again. A server it was
          loaded into keeps everything it got from it.
        </p>
      ) : (
        <p>
          The file is deleted. A server it was loaded into keeps everything it got from it; it can no longer be loaded
          again.
        </p>
      ),
      confirmLabel: pack.shipped ? "Delete the changes" : "Delete the pack",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/packs/${encodeURIComponent(pack.pack)}`);
      toast.success(`${pack.pack} deleted`);
      packs.reload();
    } catch (caught) {
      toast.failure(`Could not delete ${pack.pack}`, caught);
    }
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Game packs</h1>
          <p>
            {items.length} pack(s): the ones that ship with PulseStats and the ones made or edited here, which the
            daemon keeps in its <code>packs/</code> folder. A server&rsquo;s page loads one into it (&ldquo;Load a
            pack&rdquo;) or makes one out of it (&ldquo;Make a pack&rdquo;).
          </p>
        </div>
        <div className="row">
          {manage && (
            <button type="button" className="button small" onClick={() => setDialog({ kind: "new" })}>
              New pack
            </button>
          )}
          <button type="button" className="button ghost small" onClick={packs.reload}>
            Refresh
          </button>
        </div>
      </header>

      <Card bodyClassName="flush">
        {packs.error ? (
          <ErrorBox error={packs.error} onRetry={packs.reload} />
        ) : packs.loading && !packs.data ? (
          <Spinner />
        ) : (
          <Table head={["Pack", "Built on", "Holds", ""]} empty={items.length === 0}>
            {items.map((pack) => (
              <tr key={pack.pack}>
                <td className="wrap pack-name">
                  <strong>{pack.display_name || pack.pack}</strong>
                  <div className="muted">
                    <code>{pack.pack}</code>
                  </div>
                  {pack.custom && <Badge>{pack.shipped ? "edited here" : "made here"}</Badge>}
                  {pack.description && <div className="muted pack-description">{pack.description}</div>}
                </td>
                <td>
                  {pack.extends ? <code>{pack.extends}</code> : <span className="muted">—</span>}
                  {pack.extended_by.length > 0 && (
                    <div className="muted">
                      base of {pack.extended_by.length} pack{pack.extended_by.length === 1 ? "" : "s"}
                    </div>
                  )}
                </td>
                <td className="wrap pack-holds">
                  {pack.error ? (
                    <div className="notice warn pack-broken">broken: {pack.error}</div>
                  ) : (
                    <div className="row pack-parts">
                      {PACK_PARTS.map(([key, label]) =>
                        pack.counts?.[key] ? (
                          <Badge key={key}>
                            {pack.counts[key]} {label}
                          </Badge>
                        ) : null,
                      )}
                    </div>
                  )}
                </td>
                <td className="shrink">
                  <div className="row nowrap end">
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => setDialog({ kind: "open", pack })}
                    >
                      {manage ? "Edit" : "Open"}
                    </button>
                    <button type="button" className="button ghost small" onClick={() => void download(pack)}>
                      Download
                    </button>
                    {manage && (
                      <>
                        <button
                          type="button"
                          className="button ghost small"
                          onClick={() => setDialog({ kind: "copy", pack })}
                        >
                          Copy
                        </button>
                        <button
                          type="button"
                          className="button ghost small"
                          disabled={!pack.custom || (!pack.shipped && pack.extended_by.length > 0)}
                          title={
                            !pack.custom
                              ? "It ships with PulseStats and comes back with every update"
                              : !pack.shipped && pack.extended_by.length > 0
                                ? `${pack.extended_by.join(", ")} ${pack.extended_by.length === 1 ? "is" : "are"} built on it`
                                : undefined
                          }
                          onClick={() => void remove(pack)}
                        >
                          {pack.custom && pack.shipped ? "Undo changes" : "Delete"}
                        </button>
                      </>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Card>

      {confirmDialog}
      {dialog?.kind === "new" && (
        <NewPackDialog packs={items} onClose={() => setDialog(null)} onDone={packs.reload} />
      )}
      {dialog?.kind === "copy" && (
        <CopyPackDialog pack={dialog.pack} onClose={() => setDialog(null)} onDone={packs.reload} />
      )}
      {dialog?.kind === "open" && (
        <PackEditor pack={dialog.pack} editable={manage} onClose={() => setDialog(null)} onSaved={packs.reload} />
      )}
    </>
  );
}

/** A blank pack, one built on another pack, or a file from this computer. */
function NewPackDialog({ packs, onClose, onDone }: { packs: PackFile[]; onClose: () => void; onDone: () => void }) {
  const [start, setStart] = useState<"blank" | "extends" | "file">("blank");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [parent, setParent] = useState("");
  const [uploaded, setUploaded] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [written, setWritten] = useState<PackWritten | null>(null);
  const toast = useToast();

  async function pick(file: File | undefined) {
    setUploaded(null);
    setError(null);
    if (!file) return;
    try {
      const parsed: unknown = JSON.parse(await file.text());
      if (!isPlainObject(parsed)) throw new Error("a pack is a JSON object");
      setUploaded(parsed);
      if (!name) setName(file.name);
    } catch (caught) {
      setError(`${file.name} is not a pack: ${errorText(caught)}`);
    }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body =
        start === "file"
          ? { name, content: uploaded }
          : { name, description: description || null, extends: start === "extends" ? parent : null };
      const answer = await api.post<PackWritten>("/api/packs", body);
      setWritten(answer);
      toast.success(`${answer.pack} created`);
      onDone();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  const ready = name.trim() !== "" && (start !== "extends" || parent) && (start !== "file" || uploaded);
  return (
    <Modal
      open
      onClose={onClose}
      title="A new game pack"
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            {written ? "Close" : "Cancel"}
          </button>
          {!written && (
            <button type="submit" form="new-pack" className="button" disabled={busy || !ready}>
              {busy ? "Creating…" : "Create the pack"}
            </button>
          )}
        </>
      }
    >
      <form id="new-pack" className="stack" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {written ? (
          <PackFindings written={written} />
        ) : (
          <>
            <Field label="Start from" htmlFor="new-pack-start">
              <select
                id="new-pack-start"
                className="input"
                value={start}
                onChange={(event) => setStart(event.target.value as typeof start)}
              >
                <option value="blank">Nothing: every section, empty</option>
                <option value="extends">Another pack: only what this one changes is written in it</option>
                <option value="file">A file from this computer</option>
              </select>
            </Field>
            {start === "extends" && (
              <Field
                label="Built on"
                htmlFor="new-pack-parent"
                hint="It follows every later change of that pack, and says only what it does differently."
              >
                <select
                  id="new-pack-parent"
                  className="input"
                  required
                  value={parent}
                  onChange={(event) => setParent(event.target.value)}
                >
                  <option value="">Pick a pack…</option>
                  {packs
                    .filter((pack) => !pack.error)
                    .map((pack) => (
                      <option key={pack.pack} value={pack.pack}>
                        {pack.display_name || pack.pack} ({pack.pack})
                      </option>
                    ))}
                </select>
              </Field>
            )}
            {start === "file" && (
              <Field label="Pack file" htmlFor="new-pack-file" hint="A .json pack, saved as it is.">
                <input
                  id="new-pack-file"
                  className="input"
                  type="file"
                  accept=".json,application/json"
                  onChange={(event) => void pick(event.target.files?.[0])}
                />
              </Field>
            )}
            <Field label="File name" htmlFor="new-pack-name" hint="Letters, digits, _ - and . — .json is added.">
              <input
                id="new-pack-name"
                className="input mono"
                required
                maxLength={64}
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="my_game.json"
              />
            </Field>
            {start !== "file" && (
              <Field label="Description" htmlFor="new-pack-description" hint="Its _comment: what the pack is for.">
                <input
                  id="new-pack-description"
                  className="input"
                  maxLength={1024}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                />
              </Field>
            )}
          </>
        )}
      </form>
    </Modal>
  );
}

/** `pack` under a new name: the same file, or a child of it (#291). */
function CopyPackDialog({ pack, onClose, onDone }: { pack: PackFile; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(pack.pack.replace(/\.json$/, "_copy.json"));
  const [mode, setMode] = useState<"copy" | "extend">("extend");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [written, setWritten] = useState<PackWritten | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const answer = await api.post<PackWritten>(`/api/packs/${encodeURIComponent(pack.pack)}/copy`, { name, mode });
      setWritten(answer);
      toast.success(`${answer.pack} created from ${pack.pack}`);
      onDone();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Copy ${pack.pack}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            {written ? "Close" : "Cancel"}
          </button>
          {!written && (
            <button type="submit" form="copy-pack" className="button" disabled={busy || !name.trim()}>
              {busy ? "Copying…" : "Copy it"}
            </button>
          )}
        </>
      }
    >
      <form id="copy-pack" className="stack" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {written ? (
          <PackFindings written={written} />
        ) : (
          <>
            <Field label="New file name" htmlFor="copy-pack-name">
              <input
                id="copy-pack-name"
                className="input mono"
                required
                maxLength={64}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            <Field label="As" htmlFor="copy-pack-mode">
              <select
                id="copy-pack-mode"
                className="input"
                value={mode}
                onChange={(event) => setMode(event.target.value as typeof mode)}
              >
                <option value="extend">A pack built on it: it follows {pack.pack}, and holds only what you change</option>
                <option value="copy">A copy of the file: changed apart from {pack.pack} from now on</option>
              </select>
            </Field>
          </>
        )}
      </form>
    </Modal>
  );
}

/** The file as it is written, to edit; or the whole pack it stands for, to read. */
function PackEditor({
  pack,
  editable,
  onClose,
  onSaved,
}: {
  pack: PackFile;
  editable: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [resolved, setResolved] = useState(false);
  const file = useApi<{ content: Record<string, unknown> }>(`/api/packs/${encodeURIComponent(pack.pack)}`, {
    resolved,
  });
  const [draft, setDraft] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [written, setWritten] = useState<PackWritten | null>(null);
  const toast = useToast();
  const value = !resolved && draft !== null ? draft : file.data?.content;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const answer = await api.put<PackWritten>(`/api/packs/${encodeURIComponent(pack.pack)}`, { content: draft });
      setWritten(answer);
      setDraft(null);
      toast.success(`${pack.pack} saved`, summarizePack(answer.counts));
      file.reload();
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={pack.pack}
      footer={
        <>
          <button
            type="button"
            className="button ghost"
            disabled={!value}
            onClick={() => value && downloadPack(resolved ? pack.pack.replace(/\.json$/, "_resolved.json") : pack.pack, value)}
          >
            Download
          </button>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Close
          </button>
          {editable && !resolved && (
            <button type="button" className="button" disabled={busy || draft === null} onClick={() => void save()}>
              {busy ? "Saving…" : "Save"}
            </button>
          )}
        </>
      }
    >
      <div className="stack">
        {pack.extends && (
          <label className="switch-row">
            <input
              type="checkbox"
              checked={resolved}
              disabled={draft !== null}
              onChange={(event) => setResolved(event.target.checked)}
            />
            <span>
              <span className="field-label">Show the whole pack</span>
              <span className="field-hint">
                What a server gets: {pack.extends} with this file laid over it. Read-only — the file is what is edited.
              </span>
            </span>
          </label>
        )}
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {written && <PackFindings written={written} />}
        {file.error ? (
          <ErrorBox error={file.error} onRetry={file.reload} />
        ) : !file.data ? (
          <Spinner />
        ) : (
          <JsonEditor
            tall
            title={resolved ? "The resolved pack" : "The file"}
            label={`${pack.pack} as JSON`}
            value={value}
            readOnly={!editable || resolved}
            validate={(next) => (isPlainObject(next) ? null : "A pack is a JSON object")}
            onChange={(next) => {
              setDraft(next);
              setWritten(null);
            }}
          />
        )}
      </div>
    </Modal>
  );
}
