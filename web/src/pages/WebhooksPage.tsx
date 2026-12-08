/**
 * Webhooks: a closed period's awards, posted to a community's Discord (or to any URL that takes JSON).
 *
 * The daemon posts the moment a period closes and gives awards — one message per period, its podiums batched in
 * it — to every webhook here that announces that kind. Most servers want the days and the weeks in a channel and
 * not every map of a 24/7 rotation, so the kinds are a choice per webhook and none ticked means every kind.
 *
 * The URL is a secret (whoever has it posts in that channel), so it is written here and never read back: the
 * list shows its host and last four characters, and editing a webhook leaves its URL alone unless a new one is
 * typed. "Send a test message" posts a made-up week through the real format, so the layout is seen in the
 * channel before the first real week is over, and the last result of every webhook stays on its row.
 */
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { Page, PeriodTypeDefinition, Webhook, WebhookFormat } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Spinner,
  SwitchRow,
  Table,
  Tabs,
  errorText,
  formatAgo,
  useConfirm,
  useToast,
} from "../components/ui";

interface Draft {
  name: string;
  url: string;
  format: WebhookFormat;
  period_kinds: string[];
  is_active: boolean;
}

const EMPTY: Draft = { name: "", url: "", format: "discord", period_kinds: [], is_active: true };

const FORMAT_LABELS: { value: WebhookFormat; label: string }[] = [
  { value: "discord", label: "Discord" },
  { value: "json", label: "JSON" },
];

/** What the row says about where it posts. */
function kindsText(webhook: Webhook, names: Map<string, string>): string {
  if (webhook.period_kinds.length === 0) return "Every period";
  return webhook.period_kinds.map((kind) => names.get(kind) ?? kind).join(", ");
}

export default function WebhooksPage() {
  const { serverRef = "" } = useParams();
  const webhooks = useApi<{ items: Webhook[] }>(serverPath(serverRef, "/webhooks"));
  const periods = useApi<Page<PeriodTypeDefinition>>(serverPath(serverRef, "/period-types"));

  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<Webhook | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [testing, setTesting] = useState<number | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const items = webhooks.data?.items ?? [];
  const kinds = periods.data?.items ?? [];
  const kindNames = new Map(kinds.map((kind) => [kind.kind, kind.display_name]));
  // a webhook keeps the kinds whose period type was deleted: they need a box too, or they could never be unticked
  const deletedKinds = periods.data ? (editing?.period_kinds ?? []).filter((kind) => !kindNames.has(kind)) : [];

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  function toggleKind(kind: string) {
    setDraft((current) => ({
      ...current,
      period_kinds: current.period_kinds.includes(kind)
        ? current.period_kinds.filter((one) => one !== kind)
        : [...current.period_kinds, kind],
    }));
  }

  // a new webhook needs its URL; an edited one keeps the stored URL when the box is left empty
  const urlReady = editing !== null || draft.url.trim().startsWith("https://");
  const valid = Boolean(draft.name.trim()) && urlReady && (!draft.url.trim() || draft.url.trim().startsWith("https://"));

  function startEditing(webhook: Webhook) {
    setEditing(webhook);
    setMessage(null);
    setDraft({
      name: webhook.name,
      url: "",
      format: webhook.format,
      period_kinds: webhook.period_kinds,
      is_active: webhook.is_active,
    });
  }

  function stopEditing() {
    setEditing(null);
    setDraft(EMPTY);
    setMessage(null);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) return;
    setMessage(null);
    const body: Record<string, unknown> = {
      name: draft.name.trim(),
      format: draft.format,
      period_kinds: draft.period_kinds,
      is_active: draft.is_active,
    };
    if (draft.url.trim()) body.url = draft.url.trim();
    try {
      if (editing === null) {
        await api.post(serverPath(serverRef, "/webhooks"), body);
        toast.success(`Webhook "${body.name}" added`);
      } else {
        await api.patch(serverPath(serverRef, `/webhooks/${editing.id}`), body);
        toast.success(`Webhook "${body.name}" saved`);
      }
      stopEditing();
      webhooks.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  async function toggle(webhook: Webhook) {
    try {
      await api.patch(serverPath(serverRef, `/webhooks/${webhook.id}`), { is_active: !webhook.is_active });
      webhooks.reload();
    } catch (caught) {
      toast.failure(`Could not change "${webhook.name}"`, caught);
    }
  }

  async function sendTest(webhook: Webhook) {
    setTesting(webhook.id);
    try {
      const result = await api.post<{ ok: boolean; error: string | null }>(
        serverPath(serverRef, `/webhooks/${webhook.id}/test`),
      );
      if (result.ok) toast.success(`Test message sent to "${webhook.name}"`);
      else toast.failure(`"${webhook.name}" refused the test message`, result.error ?? "unknown error");
      webhooks.reload();
    } catch (caught) {
      toast.failure(`Could not test "${webhook.name}"`, caught);
    } finally {
      setTesting(null);
    }
  }

  async function remove(webhook: Webhook) {
    const confirmed = await confirm({
      title: `Delete "${webhook.name}"?`,
      body: (
        <>
          <p>Nothing more is posted to {webhook.url_masked}. What was posted there stays in the channel.</p>
          <p className="muted">To pause it without forgetting the URL, turn it off instead.</p>
        </>
      ),
      confirmLabel: "Delete the webhook",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/webhooks/${webhook.id}`));
      toast.success(`Webhook "${webhook.name}" deleted`);
      if (editing?.id === webhook.id) stopEditing();
      webhooks.reload();
    } catch (caught) {
      toast.failure(`Could not delete "${webhook.name}"`, caught);
    }
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Webhooks</h1>
          <p>
            Post the awards of every closed period to your community's Discord, or anywhere that takes JSON. One
            message per period, with all of its winners.
          </p>
        </div>
      </header>

      {webhooks.error ? (
        <ErrorBox error={webhooks.error} onRetry={webhooks.reload} />
      ) : webhooks.loading && !webhooks.data ? (
        <Spinner />
      ) : (
        <>
          <Card title="Webhooks" bodyClassName="flush" className="spaced">
            {items.length === 0 ? (
              <Empty>No webhooks yet: add one below with the URL Discord gives you.</Empty>
            ) : (
              <Table head={["Webhook", "Announces", "Last post", ""]}>
                {items.map((webhook) => (
                  <tr key={webhook.id} className={webhook.is_active ? undefined : "muted-row"}>
                    <td>
                      <span className="cell-main">
                        <span className="truncate">{webhook.name}</span>
                        <Badge tone="info">{webhook.format === "json" ? "JSON" : "Discord"}</Badge>
                        {!webhook.is_active && <Badge tone="warn">off</Badge>}
                      </span>
                      <span className="muted mono">{webhook.url_masked}</span>
                    </td>
                    <td className="muted">{kindsText(webhook, kindNames)}</td>
                    <td>
                      {webhook.last_sent_at === null ? (
                        <span className="muted">Never</span>
                      ) : webhook.last_ok ? (
                        <Badge tone="online">worked {formatAgo(webhook.last_sent_at)}</Badge>
                      ) : (
                        <span title={webhook.last_error ?? undefined}>
                          <Badge tone="offline">failed {formatAgo(webhook.last_sent_at)}</Badge>{" "}
                          <span className="muted">{webhook.last_error}</span>
                        </span>
                      )}
                    </td>
                    <td className="shrink">
                      <div className="row">
                        <button
                          type="button"
                          className="button ghost small"
                          disabled={testing === webhook.id}
                          onClick={() => void sendTest(webhook)}
                        >
                          {testing === webhook.id ? "Sending…" : "Send a test message"}
                        </button>
                        <button type="button" className="button ghost small" onClick={() => startEditing(webhook)}>
                          Edit
                        </button>
                        <button type="button" className="button ghost small" onClick={() => void toggle(webhook)}>
                          {webhook.is_active ? "Turn off" : "Turn on"}
                        </button>
                        <button type="button" className="button ghost small" onClick={() => void remove(webhook)}>
                          <IconTrash /> Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>

          <Card
            title={editing === null ? "Add a webhook" : `Edit "${editing.name}"`}
            action={
              editing !== null && (
                <button type="button" className="button ghost small" onClick={stopEditing}>
                  Cancel
                </button>
              )
            }
          >
            <form onSubmit={submit}>
              <div className="grid">
                <Field label="Name" hint="Yours, to tell them apart. Unique on this server." htmlFor="wh-name">
                  <input
                    className="input"
                    id="wh-name"
                    value={draft.name}
                    onChange={(event) => set("name", event.target.value)}
                    placeholder="e.g. #results"
                    maxLength={64}
                    required
                  />
                </Field>
                <Field
                  label="URL"
                  hint={
                    editing === null
                      ? "In Discord: channel settings, Integrations, Webhooks, New Webhook, Copy Webhook URL. https only; it is never shown again."
                      : `Posting to ${editing.url_masked}. Leave empty to keep it, or paste a new one.`
                  }
                  htmlFor="wh-url"
                >
                  <input
                    className="input mono"
                    id="wh-url"
                    type="password"
                    autoComplete="off"
                    value={draft.url}
                    onChange={(event) => set("url", event.target.value)}
                    placeholder="https://discord.com/api/webhooks/…"
                    maxLength={512}
                    required={editing === null}
                  />
                </Field>
                <Field label="Format" hint="Discord: a message with the podiums. JSON: the same as data, for a bot or a script.">
                  <Tabs
                    value={draft.format}
                    onChange={(value) => set("format", value)}
                    options={FORMAT_LABELS}
                    label="Message format"
                    asSwitch
                  />
                </Field>
                <Field
                  label="Announce"
                  hint="Which periods post when they close. None ticked: every period that gives awards, every map included."
                >
                  <div className="row gap-lg">
                    {kinds.length === 0 && <span className="muted">This server has no period types.</span>}
                    {kinds.map((kind) => (
                      <label className="checkbox" key={kind.kind}>
                        <input
                          type="checkbox"
                          checked={draft.period_kinds.includes(kind.kind)}
                          onChange={() => toggleKind(kind.kind)}
                        />{" "}
                        {kind.display_name}
                      </label>
                    ))}
                    {deletedKinds.map((kind) => (
                      <label className="checkbox" key={kind}>
                        <input
                          type="checkbox"
                          checked={draft.period_kinds.includes(kind)}
                          onChange={() => toggleKind(kind)}
                        />{" "}
                        {kind} <span className="muted">(deleted)</span>
                      </label>
                    ))}
                  </div>
                </Field>
                <SwitchRow
                  label="On"
                  hint="Off keeps the webhook and posts nothing. A test message still goes."
                  checked={draft.is_active}
                  onChange={(checked) => set("is_active", checked)}
                />
              </div>

              {message && <p className="field-error">{message}</p>}
              <div className="row">
                <button type="submit" className="button" disabled={!valid}>
                  {editing === null ? (
                    <>
                      <IconPlus /> Add it
                    </>
                  ) : (
                    "Save"
                  )}
                </button>
              </div>
            </form>
          </Card>
        </>
      )}
      {confirmDialog}
    </>
  );
}
