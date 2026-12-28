/**
 * The badges of a server, one ladder under another: Skill, playtime, and whatever else an admin made one of. A ladder is
 * one stat climbed in steps, and a player wears the highest step they have reached on each ladder, so one never takes
 * the place of another. Everybody reads it; with `definitions.manage` a ladder is made, changed or deleted here as one
 * thing (GET/POST/PUT/DELETE .../badge-ladders).
 */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { BadgeLadderDetail, BadgeLadders } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import BadgeLadder from "../components/BadgeLadder";
import { ImageInput } from "../components/ImageInput";
import { SearchPicker } from "../components/SearchPicker";
import { IconEdit, IconPlus, IconTrash } from "../components/icons";
import { Empty, ErrorBox, Field, Modal, Spinner, SwitchRow, errorText, imageSource, useConfirm, useToast } from "../components/ui";
import { useApi } from "../hooks/useApi";

interface Step {
  /** only for React: two new badges have no key yet */
  id: number;
  target_name: string | null;
  name: string;
  /** as typed: hours for a time, the number itself otherwise */
  needed: string;
  /** the picture it has, and the one chosen now ("" keeps it) */
  shown: string | null;
  image: string;
}

interface Draft {
  code: string | null;
  name: string;
  stat: string;
  announce: boolean;
  steps: Step[];
}

let nextId = 1;
const step = (values: Partial<Step> = {}): Step => ({
  id: nextId++,
  target_name: null,
  name: "",
  needed: "",
  shown: null,
  image: "",
  ...values,
});

const newDraft = (): Draft => ({
  code: null,
  name: "",
  stat: "",
  announce: true,
  steps: ["Bronze", "Silver", "Gold"].map((name) => step({ name })),
});

const HOUR = 3600;

function draftOf(ladder: BadgeLadderDetail): Draft {
  const hours = ladder.stat_type === "duration";
  return {
    code: ladder.code,
    name: ladder.display_name,
    stat: ladder.stat ?? "",
    announce: ladder.announced,
    steps: ladder.badges.map((badge) =>
      step({
        target_name: badge.target_name,
        name: badge.name,
        needed: String(hours ? Math.round((badge.needed / HOUR) * 10000) / 10000 : badge.needed),
        shown: badge.image,
      }),
    ),
  };
}

export default function BadgesPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const manage = can("definitions.manage");
  const ladders = useApi<BadgeLadders>(serverPath(serverRef, "/badge-ladders"));
  const [draft, setDraft] = useState<Draft | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  // the players' badges follow with the daemon's next flush: who wears what is read again then
  const later = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(later.current), []);
  const changed = () => {
    ladders.reload();
    window.clearTimeout(later.current);
    later.current = window.setTimeout(ladders.reload, 7000);
  };

  async function remove(ladder: BadgeLadderDetail) {
    const wearing = ladder.badges.reduce((sum, badge) => sum + badge.players, 0);
    const confirmed = await confirm({
      title: `Delete ${ladder.display_name}?`,
      body: (
        <>
          <p>
            Its {ladder.badges.length} badges go
            {wearing > 0 && <>, and {wearing.toLocaleString()} {wearing === 1 ? "player stops" : "players stop"} wearing one</>}. No
            stat changes, and the other ladders stay as they are.
          </p>
          {ladder.from_pack && (
            <p className="muted">This ladder is the game pack&rsquo;s: loading the pack again brings it back.</p>
          )}
        </>
      ),
      confirmLabel: "Delete the ladder",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/badge-ladders/${encodeURIComponent(ladder.code)}`));
      toast.success(`${ladder.display_name} deleted`);
      changed();
    } catch (caught) {
      toast.failure("Could not delete the ladder", caught);
    }
  }

  if (ladders.error) return <ErrorBox error={ladders.error} onRetry={ladders.reload} />;
  if (!ladders.data) return <Spinner />;

  return (
    <>
      {confirmDialog}
      <header className="page-head">
        <div>
          <h1>Badges</h1>
          <p className="muted">A player wears one badge from each ladder: the highest they have reached.</p>
        </div>
        {manage && (
          <button type="button" className="button" onClick={() => setDraft(newDraft())}>
            <IconPlus /> New ladder
          </button>
        )}
      </header>

      {ladders.data.items.length === 0 ? (
        <Empty>This server has no badges yet.</Empty>
      ) : (
        <div className="stack">
          {ladders.data.items.map((ladder) => (
            <BadgeLadder
              key={ladder.code}
              serverRef={serverRef}
              ladder={ladder}
              stats={ladders.data!.stats}
              actions={
                manage && (
                  <>
                    <button type="button" className="button ghost small" onClick={() => setDraft(draftOf(ladder))}>
                      <IconEdit /> Edit
                    </button>
                    <button type="button" className="button danger ghost small" onClick={() => void remove(ladder)}>
                      <IconTrash /> Delete
                    </button>
                  </>
                )
              }
            />
          ))}
        </div>
      )}

      {draft && (
        <LadderDialog
          key={draft.code ?? "new"}
          serverRef={serverRef}
          initial={draft}
          ladder={ladders.data.items.find((one) => one.code === draft.code)}
          stats={ladders.data.stats}
          onClose={() => setDraft(null)}
          onSaved={(name) => {
            toast.success(`${name} saved`, "The players get their badges within seconds.");
            setDraft(null);
            changed();
          }}
        />
      )}
    </>
  );
}

/** One ladder as a form: what it is called, the stat it climbs, and its badges with what each one takes. */
function LadderDialog({
  serverRef,
  initial,
  ladder,
  stats,
  onClose,
  onSaved,
}: {
  serverRef: string;
  initial: Draft;
  /** the ladder being edited, none for a new one */
  ladder: BadgeLadderDetail | undefined;
  stats: BadgeLadders["stats"];
  onClose: () => void;
  onSaved: (name: string) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [picture, setPicture] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const stat = stats.find((one) => one.stat_key === draft.stat);
  const hours = stat?.type === "duration";
  const mixed = ladder !== undefined && ladder.stat === null;

  const change = (id: number, values: Partial<Step>) =>
    setDraft((now) => ({ ...now, steps: now.steps.map((one) => (one.id === id ? { ...one, ...values } : one)) }));
  const amount = (one: Step) => (one.needed.trim() === "" ? NaN : Number(one.needed));
  const ready =
    draft.name.trim() !== "" &&
    stat !== undefined &&
    draft.steps.length > 0 &&
    draft.steps.every((one) => one.name.trim() !== "" && amount(one) >= 0);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    const body = {
      name: draft.name.trim(),
      stat: draft.stat,
      announce: draft.announce,
      badges: draft.steps.map((one) => ({
        target_name: one.target_name,
        name: one.name.trim(),
        needed: hours ? Math.round(amount(one) * HOUR) : amount(one),
        image: one.image.trim() || null,
      })),
    };
    try {
      if (draft.code === null) await api.post(serverPath(serverRef, "/badge-ladders"), body);
      else await api.put(serverPath(serverRef, `/badge-ladders/${encodeURIComponent(draft.code)}`), body);
      onSaved(body.name);
    } catch (caught) {
      setError(errorText(caught));
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      wide
      title={draft.code === null ? "New badge ladder" : `Edit ${initial.name}`}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" form="ladder-form" className="button" disabled={!ready || busy}>
            {busy ? "Saving…" : draft.code === null ? "Create the ladder" : "Save the ladder"}
          </button>
        </>
      }
    >
      <form id="ladder-form" className="stack" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {mixed && (
          <div className="notice" role="note">
            The badges of this ladder are about different stats, so they take each other&rsquo;s place. Pick the one stat it
            should climb, and make a ladder of its own for each other one.
          </div>
        )}
        <div className="ladder-form-head">
          <Field label="Name">
            <input
              className="input"
              value={draft.name}
              maxLength={64}
              placeholder="Kill badges"
              onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            />
          </Field>
          <Field label="Stat it climbs">
            <SearchPicker
              ariaLabel="Stat it climbs"
              value={draft.stat}
              onChange={(value) => setDraft({ ...draft, stat: value })}
              placeholder="Pick a stat…"
              options={stats.map((one) => ({ value: one.stat_key, label: one.display_name }))}
            />
          </Field>
        </div>

        <div className="ladder-steps">
          <div className="ladder-step ladder-step-head muted" aria-hidden="true">
            <span />
            <span>Badge</span>
            <span>{hours ? "Hours needed" : stat ? `${stat.display_name} needed` : "Needed"}</span>
            <span />
          </div>
          {draft.steps.map((one, index) => (
            <div key={one.id}>
              <div className="ladder-step">
                <button
                  type="button"
                  className="ladder-step-picture"
                  title="Change its picture"
                  aria-label={`Change the picture of ${one.name || `badge ${index + 1}`}`}
                  aria-expanded={picture === one.id}
                  onClick={() => setPicture(picture === one.id ? null : one.id)}
                >
                  {one.image || one.shown ? <img src={imageSource(one.image || one.shown!)} alt="" /> : <IconPlus />}
                </button>
                <input
                  className="input"
                  aria-label={`Name of badge ${index + 1}`}
                  value={one.name}
                  maxLength={64}
                  onChange={(event) => change(one.id, { name: event.target.value })}
                />
                <input
                  className="input"
                  type="number"
                  min={0}
                  step="any"
                  inputMode="decimal"
                  aria-label={`${hours ? "Hours" : "Amount"} needed for badge ${index + 1}`}
                  value={one.needed}
                  onChange={(event) => change(one.id, { needed: event.target.value })}
                />
                <button
                  type="button"
                  className="button quiet small"
                  aria-label={`Remove ${one.name || `badge ${index + 1}`}`}
                  disabled={draft.steps.length === 1}
                  onClick={() => setDraft({ ...draft, steps: draft.steps.filter((other) => other.id !== one.id) })}
                >
                  <IconTrash />
                </button>
              </div>
              {picture === one.id && (
                <div className="ladder-step-image">
                  <ImageInput
                    value={one.image}
                    onChange={(value) => change(one.id, { image: value })}
                    placeholder={one.shown ? "Its picture stays unless you choose another" : "Empty: one of the standard emblems"}
                    preview={false}
                  />
                </div>
              )}
            </div>
          ))}
          <button
            type="button"
            className="button ghost small ladder-step-add"
            disabled={draft.steps.length >= 40}
            onClick={() => setDraft({ ...draft, steps: [...draft.steps, step()] })}
          >
            <IconPlus /> Add a badge
          </button>
        </div>
        <p className="muted flush">
          The order follows what they need, the lowest first. A badge at 0 is everybody&rsquo;s.
          {ladder?.from_pack && " This ladder is the game pack’s: loading the pack again brings back badges you remove."}
        </p>
        {ladder?.from_pack ? null : (
          <SwitchRow
            label="Announce it in chat"
            hint="Tell everybody when a player earns one of these badges"
            checked={draft.announce}
            onChange={(announce) => setDraft({ ...draft, announce })}
          />
        )}
      </form>
    </Modal>
  );
}
