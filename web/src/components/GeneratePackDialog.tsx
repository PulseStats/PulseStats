/**
 * Make a game pack out of a running server (#293): its schema, periods, awards, the entities of the types picked
 * here and the config its rules read — what *Load a pack* needs to make another server the same.
 *
 * It is downloaded, saved with the packs made in the panel (the daemon's `packs/`, where every server's *Load a pack*
 * lists it), or both.
 * The entity types start with the ones whose entities only exist because somebody declared them (no auto-create):
 * a weapon or a map is made by the events themselves, and a pack carrying every one a server has met is that
 * server's history rather than a game.
 */
import { useState } from "react";

import { api, serverPath } from "../api/client";
import type { EntityTypeSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { PackFindings, downloadPack, type PackWritten } from "./PackFiles";
import { ErrorBox, Field, Modal, Spinner, errorText, useToast } from "./ui";

interface Generated extends PackWritten {
  content: Record<string, unknown>;
  entity_types: string[];
}

export default function GeneratePackDialog({
  serverRef,
  serverName,
  onClose,
}: {
  serverRef: string;
  serverName: string;
  onClose: () => void;
}) {
  const types = useApi<{ items: EntityTypeSummary[] }>(serverPath(serverRef, "/entity-types"));
  const carriable = (types.data?.items ?? []).filter((type) => type.code !== "player" && type.code !== "server");
  const [chosen, setChosen] = useState<string[] | null>(null);
  const picked = chosen ?? carriable.filter((type) => !type.auto_create).map((type) => type.code);
  const [name, setName] = useState(`${serverRef}.json`);
  const [description, setDescription] = useState(`Made out of ${serverName}`);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Generated | null>(null);
  const toast = useToast();

  async function run(save: boolean) {
    setBusy(true);
    setError(null);
    try {
      const answer = await api.post<Generated>(serverPath(serverRef, "/packs/generate"), {
        name: save ? name : null,
        description: description || null,
        entity_types: picked,
        overwrite: save && overwrite,
      });
      setResult(answer);
      if (save) toast.success(`${answer.pack} saved to the game packs`);
      else downloadPack(name || `${serverRef}.json`, answer.content);
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  function toggle(code: string, on: boolean) {
    setChosen(on ? [...picked, code] : picked.filter((one) => one !== code));
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Make a game pack of ${serverName}`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Close
          </button>
          <button type="button" className="button ghost" disabled={busy} onClick={() => void run(false)}>
            Download
          </button>
          <button type="button" className="button" disabled={busy || !name.trim()} onClick={() => void run(true)}>
            {busy ? "Working…" : "Save as a pack"}
          </button>
        </>
      }
    >
      <div className="stack">
        <p className="field-hint">
          Everything this server has — entity types, infos, stats, events, period types, awards, the config its rules
          read — as one pack file. Players and their stats are never in it: a pack is a game, not what was played on it.
        </p>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {result && <PackFindings written={{ ...result, pack: result.pack ?? "Downloaded" }} />}
        <Field label="File name" htmlFor="generate-name" hint="The pack's name when it is saved, and the download's name.">
          <input
            id="generate-name"
            className="input mono"
            maxLength={64}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <label className="switch-row">
          <input type="checkbox" checked={overwrite} onChange={(event) => setOverwrite(event.target.checked)} />
          <span>
            <span className="field-label">Replace a pack of that name</span>
            <span className="field-hint">Otherwise a name that is taken is refused.</span>
          </span>
        </label>
        <Field label="Description" htmlFor="generate-description" hint="Its _comment.">
          <input
            id="generate-description"
            className="input"
            maxLength={1024}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
        <Field label="With the entities of" hint="Their names, pictures and infos; never their stats.">
          {types.error ? (
            <ErrorBox error={types.error} onRetry={types.reload} />
          ) : !types.data ? (
            <Spinner />
          ) : (
            <div className="stack tight">
              {carriable.map((type) => (
                <label key={type.code} className="switch-row">
                  <input
                    type="checkbox"
                    checked={picked.includes(type.code)}
                    onChange={(event) => toggle(type.code, event.target.checked)}
                  />
                  <span>
                    <span className="field-label">{type.display_name}</span>
                    <span className="field-hint">
                      <code>{type.code}</code>
                      {type.auto_create ? " — made by the events themselves" : " — only exists when declared"}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          )}
        </Field>
      </div>
    </Modal>
  );
}
