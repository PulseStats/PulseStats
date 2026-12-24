/**
 * The Activity tab of a server's page: what happened on it, newest first - who joined and left, who killed whom, the
 * maps and their nominations. The sentences are the API's (each pack words its own events); this draws them, with
 * every player, map and weapon a link, and asks again every ten seconds while the newest are on screen.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { ActivityItem, ActivityPage } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, Spinner, Tabs, formatDate } from "./ui";

const PAGE = 50;

function title(group: string): string {
  return group.charAt(0).toUpperCase() + group.slice(1).replace(/_/g, " ");
}

export default function ActivityLog({ serverRef }: { serverRef: string }) {
  const [group, setGroup] = useState("");
  const [page, setPage] = useState(0);
  const log = useApi<ActivityPage>(
    serverPath(serverRef, "/activity-log"),
    { group: group || undefined, limit: PAGE, offset: page * PAGE },
    { refreshMs: page === 0 ? 10000 : undefined },
  );
  const items = log.data?.items ?? [];

  return (
    <Card
      title="Activity"
      action={page === 0 ? <span className="muted">live</span> : undefined}
      className="spaced"
    >
      <Tabs
        value={group}
        onChange={(next) => {
          setGroup(next);
          setPage(0);
        }}
        options={[{ value: "", label: "Everything" }, ...(log.data?.groups ?? []).map((one) => ({ value: one, label: title(one) }))]}
        label="What to show"
        asSwitch
        wrap
      />
      {log.error ? (
        <ErrorBox error={log.error} onRetry={log.reload} />
      ) : !log.data ? (
        <Spinner />
      ) : items.length === 0 ? (
        <Empty>Nothing here yet.</Empty>
      ) : (
        <ol className="activity-log">
          {items.map((item, index) => (
            <ActivityRow
              key={item.id}
              item={item}
              serverRef={serverRef}
              // the day over the first line of each
              day={index === 0 || dayOf(items[index - 1]) !== dayOf(item) ? dayOf(item) : null}
            />
          ))}
        </ol>
      )}
      {(page > 0 || log.data?.has_more) && (
        <div className="row" style={{ justifyContent: "space-between" }}>
          <button type="button" className="button quiet small" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Newer
          </button>
          <button type="button" className="button quiet small" disabled={!log.data?.has_more} onClick={() => setPage(page + 1)}>
            Older
          </button>
        </div>
      )}
    </Card>
  );
}

function dayOf(item: ActivityItem): string {
  return new Date(item.at).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

function ActivityRow({ item, serverRef, day }: { item: ActivityItem; serverRef: string; day: string | null }) {
  return (
    <li className="activity-item">
      {day && <h3 className="activity-day">{day}</h3>}
      <div className={`activity-line ${item.group}`}>
        <time className="muted mono" dateTime={item.at} title={formatDate(item.at)}>
          {new Date(item.at).toLocaleTimeString()}
        </time>
        <span className="activity-text">
          {item.parts.map((part, index) =>
            part.target_name && part.entity_type ? (
              <Link
                key={index}
                to={
                  part.entity_type === "player"
                    ? `/servers/${serverRef}/players/${encodeURIComponent(part.target_name)}`
                    : `/servers/${serverRef}/types/${encodeURIComponent(part.entity_type)}/${encodeURIComponent(part.target_name)}`
                }
              >
                {part.text}
              </Link>
            ) : (
              <span key={index}>{part.text}</span>
            ),
          )}
        </span>
      </div>
    </li>
  );
}
