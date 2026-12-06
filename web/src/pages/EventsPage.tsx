/**
 * Events, in the two senses the daemon uses the word.
 *
 * **Event types** are the schema: what a game server may push, who takes part (the roles rules read as
 * `attacker.stats.kills`) and what the payload carries. They can be added, replaced and deleted here, and every
 * one shows the JSON a game pack would hold — which is how somebody writing a plugin learns the shape without
 * reading the daemon's source. That is who the list is for, so it needs `definitions.manage` and not the public
 * `definitions.view`: a list of the event names a server happens to push is our plumbing, and it was on the menu
 * of every visitor (#224).
 *
 * **The raw log** is what actually happened: append-only, the biggest table of the database, and the answer to
 * "why did this stat move?". It needs `events.view`, which the public role does not have.
 *
 * So both halves are staff-only now, and the page itself is: the route and the sidebar ask for either.
 */
import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityTypeSummary, EventRow, EventType, Page } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { EventListenersDialog, EventTypeDialog } from "../components/SchemaForms";
import { IconEdit, IconPlus, IconTrash } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  JsonBlock,
  Pager,
  SearchInput,
  Spinner,
  Table,
  Tabs,
  formatDate,
  useConfirm,
  useToast,
} from "../components/ui";

interface EventsPayload extends Page<EventRow> {
  event_names: string[];
  /** The ones that keep no row at all (`dont_save`, #253): filtering on one of them is always empty. */
  unlogged_event_names: string[];
  buffered: number;
}

type Tab = "types" | "log";

function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

const EVENTS_SEARCH = { find: "", event: "", target: "", since: "", until: "" };

export default function EventsPage() {
  const { serverRef = "" } = useParams();
  // both tabs' searches are in the URL, so a link carries them (#271)
  const [url, setUrl] = useUrlState(EVENTS_SEARCH);
  const { can } = useAuth();
  const canSeeTypes = can("definitions.manage");
  const canSeeLog = can("events.view");
  // a link to a search of the log opens on the log
  const linkedLog = Boolean(url.target || url.event || url.since || url.until);
  const [tab, setTab] = useState<Tab>(canSeeTypes && !linkedLog ? "types" : "log");

  // ---- the schema -------------------------------------------------------------------------------
  const types = useApi<{ items: EventType[] }>(
    canSeeTypes && tab === "types" ? serverPath(serverRef, "/event-types") : null,
  );
  const entityTypes = useApi<{ items: EntityTypeSummary[] }>(
    canSeeTypes && tab === "types" ? serverPath(serverRef, "/entity-types") : null,
  );
  const typeSearch = url.find;
  const setTypeSearch = (value: string) => setUrl({ find: value });
  const [showJson, setShowJson] = useState<string | null>(null);
  const [editing, setEditing] = useState<EventType | null>(null);
  const [creating, setCreating] = useState(false);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const visibleTypes = useMemo(() => {
    const needle = typeSearch.trim().toLowerCase();
    const items = types.data?.items ?? [];
    if (!needle) return items;
    return items.filter(
      (event) =>
        event.event_name.toLowerCase().includes(needle) ||
        event.display_name.toLowerCase().includes(needle) ||
        Object.keys(event.roles).some((role) => role.toLowerCase().includes(needle)),
    );
  }, [types.data, typeSearch]);

  async function removeType(event: EventType) {
    const confirmed = await confirm({
      title: `Delete ${event.event_name}?`,
      body: (
        <>
          <p>
            Only possible while nothing has been logged for it: the raw log is the only record of what happened,
            so it keeps the type alive.
          </p>
          <p className="muted">
            To stop an event from firing without touching its history, turn <strong>Active</strong> off instead.
          </p>
        </>
      ),
      confirmLabel: "Delete the event type",
      danger: true,
    });
    if (!confirmed) return;
    try {
      const answer = await api.delete<{ orphaned_rules: string[] }>(
        serverPath(serverRef, `/event-types/${encodeURIComponent(event.event_name)}`),
      );
      toast.success(
        `${event.event_name} deleted`,
        answer.orphaned_rules?.length
          ? `These rules no longer fire: ${answer.orphaned_rules.join(", ")}`
          : undefined,
      );
      types.reload();
    } catch (caught) {
      toast.failure(`Could not delete ${event.event_name}`, caught);
    }
  }

  // ---- the raw log ------------------------------------------------------------------------------
  const { event, target, since, until } = url;
  const setEvent = (value: string) => setUrl({ event: value });
  const setTarget = (value: string) => setUrl({ target: value });
  const setSince = (value: string) => setUrl({ since: value });
  const setUntil = (value: string) => setUrl({ until: value });
  const [offset, setOffset] = useState(0);
  const debouncedTarget = useDebounced(target);

  const log = useApi<EventsPayload>(canSeeLog && tab === "log" ? serverPath(serverRef, "/events") : null, {
    event: event || undefined,
    target_name: debouncedTarget || undefined,
    since: asMoment(since),
    until: asMoment(until),
    limit: 50,
    offset,
  });
  const logFilters = [event, since, until].filter(Boolean).length;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Events</h1>
          <p>
            {tab === "types"
              ? "What this server can be told about, and who takes part in it."
              : `${(log.data?.total ?? 0).toLocaleString()} logged${
                  log.data?.buffered ? ` · ${log.data.buffered} not written yet (the next flush takes them)` : ""
                }`}
          </p>
        </div>
        <div className="row">
          {tab === "types" && (
            <Can permission="definitions.manage">
              <button type="button" className="button" onClick={() => setCreating(true)}>
                <IconPlus /> New event type
              </button>
            </Can>
          )}
        </div>
      </header>

      <div className="toolbar">
        {canSeeTypes && canSeeLog && (
          <Tabs
            label="View"
            idPrefix="events-tab"
            value={tab}
            onChange={(next) => {
              setTab(next);
              setOffset(0);
            }}
            options={[
              { value: "types", label: "Event types", count: types.data?.items.length },
              { value: "log", label: "Raw log" },
            ]}
          />
        )}

        {tab === "types" ? (
          <SearchInput
            value={typeSearch}
            onChange={setTypeSearch}
            placeholder="Search an event, a role or a title"
          />
        ) : (
          <>
            <SearchInput
              value={target}
              onChange={(next) => {
                setTarget(next);
                setOffset(0);
              }}
              placeholder="SteamID of a participant"
              label="Only events this player took part in"
            />
            <select
              className="input input-filter"
              aria-label="Event name"
              value={event}
              onChange={(changed) => {
                setEvent(changed.target.value);
                setOffset(0);
              }}
            >
              <option value="">All events</option>
              {(log.data?.event_names ?? []).map((name) => (
                <option key={name} value={name}>
                  {name}
                  {(log.data?.unlogged_event_names ?? []).includes(name) ? " (not logged)" : ""}
                </option>
              ))}
            </select>
            <AdvancedSearch
              activeCount={logFilters}
              onClear={() => {
                setEvent("");
                setSince("");
                setUntil("");
                setOffset(0);
              }}
            >
              <Field label="From" hint="The game server's clock, in your timezone.">
                <input
                  className="input"
                  type="datetime-local"
                  value={since}
                  onChange={(changed) => {
                    setSince(changed.target.value);
                    setOffset(0);
                  }}
                />
              </Field>
              <Field label="Until">
                <input
                  className="input"
                  type="datetime-local"
                  value={until}
                  onChange={(changed) => {
                    setUntil(changed.target.value);
                    setOffset(0);
                  }}
                />
              </Field>
            </AdvancedSearch>
          </>
        )}
        <span className="spacer" />
        <button
          type="button"
          className="button ghost small"
          onClick={() => (tab === "types" ? types.reload() : log.reload())}
        >
          Refresh
        </button>
      </div>

      <div role="tabpanel" aria-labelledby={`events-tab-${tab}`}>
      {tab === "types" && (
        <>
          {types.error ? (
            <ErrorBox error={types.error} onRetry={types.reload} />
          ) : types.loading && !types.data ? (
            <Spinner />
          ) : visibleTypes.length === 0 ? (
            <Empty>{typeSearch ? `No event matches “${typeSearch}”.` : "This server knows no event yet."}</Empty>
          ) : (
            <Card bodyClassName="flush">
              <Table
                head={["Event", "Takes part", "Payload", "State", ""]}
                empty={false}
              >
                {visibleTypes.map((candidate) => (
                  <tr key={candidate.id}>
                    <td>
                      <code>{candidate.event_name}</code>
                      <div className="muted">{candidate.display_name}</div>
                    </td>
                    <td className="muted wrap">
                      {Object.entries(candidate.roles).length === 0
                        ? "—"
                        : Object.entries(candidate.roles).map(([role, typeCode]) => (
                            <Badge key={role}>
                              {role}: {typeCode}
                            </Badge>
                          ))}
                    </td>
                    <td className="muted wrap">
                      {Object.keys(candidate.fields).length
                        ? Object.entries(candidate.fields)
                            .map(([name, spec]) => `${name}: ${(spec as { type?: string })?.type ?? "?"}`)
                            .join(", ")
                        : "any scalar field"}
                    </td>
                    <td>
                      {candidate.builtin && <Badge tone="info">built-in</Badge>}
                      {!candidate.is_active && <Badge tone="warn">inactive</Badge>}
                      {candidate.overridden && <Badge tone="warn">overridden</Badge>}
                      {candidate.override_name && <Badge>replaces {candidate.override_name}</Badge>}
                      {/* #253: it counts, it is just never in the list below */}
                      {candidate.dont_save && <Badge>not logged</Badge>}
                      {/* #254: MinPlayers does not hold it back, and the plugins keep sending it */}
                      {candidate.ignore_min_players && <Badge>counts when empty</Badge>}
                      {/* #497: it does something on its own, without a stat */}
                      {candidate.definition.listeners?.length > 0 && (
                        <Badge tone="info">{candidate.definition.listeners.length} listener(s)</Badge>
                      )}
                    </td>
                    <td className="shrink">
                      <div className="row nowrap">
                        {/* the raw definition is for whoever writes the schema, not for whoever reads the list */}
                        <Can permission="definitions.manage">
                          <button
                            type="button"
                            className="button quiet small"
                            aria-expanded={showJson === candidate.event_name}
                            onClick={() =>
                              setShowJson(showJson === candidate.event_name ? null : candidate.event_name)
                            }
                          >
                            JSON
                          </button>
                        </Can>
                        <Can permission="definitions.manage">
                          <button
                            type="button"
                            className="button quiet small"
                            aria-label={
                              candidate.builtin
                                ? `Edit the listeners of ${candidate.event_name}`
                                : `Edit ${candidate.event_name}`
                            }
                            title={
                              candidate.builtin
                                ? "The daemon owns this event: only its listeners can be edited"
                                : undefined
                            }
                            onClick={() => setEditing(candidate)}
                          >
                            <IconEdit />
                          </button>
                          <button
                            type="button"
                            className="button quiet small"
                            aria-label={`Delete ${candidate.event_name}`}
                            disabled={candidate.builtin}
                            onClick={() => void removeType(candidate)}
                          >
                            <IconTrash />
                          </button>
                        </Can>
                      </div>
                    </td>
                  </tr>
                ))}
              </Table>
            </Card>
          )}

          {showJson && (
            <Card title={`${showJson}, as a game pack holds it`}>
              <p className="field-hint">
                Exactly what <code>PUT /api/servers/{serverRef}/event-types/{showJson}</code> takes back, and what
                a plugin sends as its <code>register</code> payload.
              </p>
              <JsonBlock
                value={visibleTypes.find((candidate) => candidate.event_name === showJson)?.definition}
                maxHeight="22rem"
              />
            </Card>
          )}
        </>
      )}

      {tab === "log" && (
        <Card bodyClassName="flush">
          {!canSeeLog ? (
            <Empty>Your role cannot read the raw event log.</Empty>
          ) : log.error ? (
            <ErrorBox error={log.error} onRetry={log.reload} />
          ) : log.loading && !log.data ? (
            <Spinner />
          ) : (
            <>
              <Table
                align={[undefined, undefined, undefined, undefined, "right"]}
                head={["When", "Event", "Participants", "Payload", "Seq"]}
                empty={(log.data?.items ?? []).length === 0}
              >
                {(log.data?.items ?? []).map((row) => (
                  <tr key={row.id}>
                    <td className="muted">{formatDate(row.occurred_at)}</td>
                    <td>
                      <code>{row.event_name}</code>
                    </td>
                    <td className="muted wrap">
                      {Object.entries(row.participants)
                        .map(([role, participant]) => `${role}: ${participant.name}`)
                        .join(", ") || "—"}
                    </td>
                    <td className="muted wrap mono">
                      {Object.entries(row.data)
                        .map(([key, value]) => `${key}=${String(value)}`)
                        .join(" ") || "—"}
                    </td>
                    <td className="numeric muted">{row.server_seq ?? "—"}</td>
                  </tr>
                ))}
              </Table>
              <Pager total={log.data?.total ?? 0} limit={log.data?.limit ?? 50} offset={offset} onChange={setOffset} />
            </>
          )}
        </Card>
      )}

      </div>

      {confirmDialog}
      {editing?.builtin && (
        <EventListenersDialog
          serverRef={serverRef}
          existing={editing}
          entityTypes={entityTypes.data?.items ?? []}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            types.reload();
          }}
        />
      )}
      {(creating || (editing && !editing.builtin)) && (
        <EventTypeDialog
          serverRef={serverRef}
          existing={editing}
          entityTypes={entityTypes.data?.items ?? []}
          events={types.data?.items ?? []}
          onClose={() => {
            setCreating(false);
            setEditing(null);
          }}
          onSaved={() => {
            setCreating(false);
            setEditing(null);
            types.reload();
          }}
        />
      )}
    </>
  );
}
