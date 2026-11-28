/**
 * The audit log: every write the panel made, with who did it and from where. A deleted user keeps their history,
 * because the username is copied into the row.
 *
 * `action` is a prefix, which is what makes it useful: `entity.` is everything done to entities, `entity.delete`
 * only the deletions.
 */
import { useMemo, useState } from "react";

import type { AuditEntry } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import {
  AdvancedSearch,
  Card,
  ErrorBox,
  Field,
  Pager,
  SearchInput,
  Spinner,
  Table,
  formatDate,
} from "../components/ui";

/** The prefixes the panel itself writes, so the common filters are one click rather than a guess. */
const ACTION_GROUPS = [
  { value: "", label: "Everything" },
  { value: "auth.", label: "Sign-ins" },
  { value: "entity", label: "Entities" },
  { value: "stat.", label: "Stat definitions" },
  { value: "info.", label: "Info definitions" },
  { value: "entity_type.", label: "Entity types" },
  { value: "event_type.", label: "Event types" },
  { value: "server", label: "Servers" },
  { value: "game.", label: "Games" },
  { value: "pack.", label: "Game packs" },
  { value: "schedule.", label: "Schedules" },
  { value: "settings.", label: "Settings" },
  { value: "user.", label: "Panel users" },
  { value: "role.", label: "Roles" },
];

function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

const AUDIT_SEARCH = { group: "", action: "", user: "", target: "", since: "", until: "" };

export default function AuditPage() {
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(AUDIT_SEARCH);
  const { group, action, user: username, target, since, until } = url;
  const setGroup = (value: string) => setUrl({ group: value });
  const setAction = (value: string) => setUrl({ action: value });
  const setUsername = (value: string) => setUrl({ user: value });
  const setTarget = (value: string) => setUrl({ target: value });
  const setSince = (value: string) => setUrl({ since: value });
  const setUntil = (value: string) => setUrl({ until: value });
  const [offset, setOffset] = useState(0);
  const debouncedUser = useDebounced(username);
  const debouncedTarget = useDebounced(target);
  const debouncedAction = useDebounced(action);

  const { data, error, loading, reload } = useApi<{ items: AuditEntry[]; total: number; limit: number }>(
    "/api/audit",
    {
      action: debouncedAction || group || undefined,
      username: debouncedUser || undefined,
      target: debouncedTarget || undefined,
      since: asMoment(since),
      until: asMoment(until),
      limit: 50,
      offset,
    },
  );

  const activeFilters = useMemo(
    () => [debouncedAction, debouncedUser, debouncedTarget, since, until].filter(Boolean).length,
    [debouncedAction, debouncedUser, debouncedTarget, since, until],
  );

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Audit log</h1>
          <p>{(data?.total ?? 0).toLocaleString()} entries</p>
        </div>
        <button type="button" className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </header>

      <div className="toolbar">
        <SearchInput
          value={target}
          onChange={(next) => {
            setTarget(next);
            setOffset(0);
          }}
          placeholder="What it was done to (server:css1, player:…)"
          label="Filter by target"
        />
        <select
          className="input input-filter"
          aria-label="What kind of action"
          value={group}
          onChange={(event) => {
            setGroup(event.target.value);
            setAction("");
            setOffset(0);
          }}
        >
          {ACTION_GROUPS.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
        <AdvancedSearch
          activeCount={activeFilters}
          onClear={() => {
            setAction("");
            setUsername("");
            setTarget("");
            setSince("");
            setUntil("");
            setOffset(0);
          }}
        >
          <Field label="Exact action prefix" hint="Overrides the picker: entity.delete, role.update.">
            <input
              className="input mono"
              value={action}
              onChange={(event) => {
                setAction(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
          <Field label="Who did it" hint="An exact username.">
            <input
              className="input"
              value={username}
              onChange={(event) => {
                setUsername(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
          <Field label="From">
            <input
              className="input"
              type="datetime-local"
              value={since}
              onChange={(event) => {
                setSince(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
          <Field label="Until">
            <input
              className="input"
              type="datetime-local"
              value={until}
              onChange={(event) => {
                setUntil(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
        </AdvancedSearch>
      </div>

      <Card bodyClassName="flush">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table head={["When", "Who", "Action", "Target", "Detail", "IP"]} empty={(data?.items ?? []).length === 0}>
              {(data?.items ?? []).map((entry) => (
                <tr key={entry.id}>
                  <td className="muted">{formatDate(entry.created_at)}</td>
                  <td>{entry.username}</td>
                  <td>
                    <code>{entry.action}</code>
                  </td>
                  <td className="muted mono">{entry.target || "—"}</td>
                  <td className="muted wrap">
                    {entry.detail ? <code>{JSON.stringify(entry.detail)}</code> : "—"}
                  </td>
                  <td className="muted mono">{entry.ip || "—"}</td>
                </tr>
              ))}
            </Table>
            <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
