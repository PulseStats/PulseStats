/**
 * The raw event log: why a stat moved. Filterable by event name and by the entity that took part, which is the
 * pair of questions that make this table useful ("every player_death of this player").
 *
 * It needs `events.view`, which the public role does not have: this is the biggest table of the database and a
 * debugging tool, not a public page.
 */
import { useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EventRow, Page } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import { Card, ErrorBox, Pager, Spinner, Table, formatDate } from "../components/ui";

interface EventsPayload extends Page<EventRow> {
  event_names: string[];
  buffered: number;
}

export default function EventsPage() {
  const { serverRef = "" } = useParams();
  const [params] = useSearchParams();
  const [event, setEvent] = useState("");
  const [target, setTarget] = useState(params.get("target") ?? "");
  const [offset, setOffset] = useState(0);
  const debouncedTarget = useDebounced(target);

  const { data, error, loading, reload } = useApi<EventsPayload>(serverPath(serverRef, "/events"), {
    event: event || undefined,
    target_name: debouncedTarget || undefined,
    limit: 50,
    offset,
  });

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Events</h1>
          <p className="muted">
            {(data?.total ?? 0).toLocaleString()} logged
            {data?.buffered ? ` · ${data.buffered} not written yet (the next flush takes them)` : ""}
          </p>
        </div>
        <div className="row">
          <select
            className="input input-narrow"
            aria-label="Event name"
            value={event}
            onChange={(eventChange) => {
              setEvent(eventChange.target.value);
              setOffset(0);
            }}
          >
            <option value="">All events</option>
            {(data?.event_names ?? []).map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
          <input
            className="input"
            type="search"
            aria-label="SteamID of a participant"
            placeholder="SteamID of a participant"
            value={target}
            onChange={(eventChange) => {
              setTarget(eventChange.target.value);
              setOffset(0);
            }}
          />
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      <Card>
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table align={[undefined, undefined, undefined, undefined, "right"]} head={["When", "Event", "Participants", "Payload", "Seq"]} empty={(data?.items ?? []).length === 0}>
              {(data?.items ?? []).map((row) => (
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
                  <td className="muted wrap">
                    {Object.entries(row.data)
                      .map(([key, value]) => `${key}=${String(value)}`)
                      .join(" ") || "—"}
                  </td>
                  <td className="numeric muted">{row.server_seq ?? "—"}</td>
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
