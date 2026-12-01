/**
 * Where a player's main stat came from (#363): every gameplay change of it, with the event that caused it.
 *
 * "1,100 skill" says how good somebody is and nothing about why. The daemon logs each change of the stat the
 * server ranks players by (`GET .../players/{id}/stat-changes`), so this tab answers it twice: the reasons
 * first, each with what it added up to (an infection +2, three hundred times), then the changes themselves,
 * newest first, each with the period it happened in (the map it was on). A reason's name opens its leaderboard -
 * who got the most from it - and "Only these" narrows the log to it.
 *
 * Every entity page has it too, for its type's main stat (a weapon's kills, a map's rounds). A group of players
 * (a clan, a country) has the same tab (#385): its members' changes together, each row
 * saying whose it was.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi } from "../hooks/useApi";
import { Card, ErrorBox, Pager, Spinner, Table, formatAgo, formatDate } from "./ui";

interface Reason {
  reason: string;
  name: string;
  total: number;
  changes: number;
  gained: number;
  lost: number;
}

interface Change {
  id: number;
  reason: string;
  name: string;
  delta: number;
  value: number;
  changed_at: string;
  /** the finest period open when it happened: the map it was on (null when none was open) */
  period?: { id: number; kind: string; kind_name: string; label: string } | null;
  /** a group's changes only: whose it was, null for a player who hid their profile */
  player?: { target_name: string; name: string } | null;
}

interface Payload {
  stat: { stat_key: string; display_name: string } | null;
  reasons: Reason[];
  items: Change[];
  total: number;
  limit: number;
  offset: number;
}

const number = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

function Signed({ value }: { value: number }) {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return (
    <span className={`daily-gain ${value > 0 ? "up" : value < 0 ? "down" : ""}`}>
      {sign}
      {number(Math.abs(value))}
    </span>
  );
}

export default function StatChanges({
  serverRef,
  targetName,
  path,
  code = "player",
  group,
}: {
  serverRef: string;
  targetName: string;
  /** another endpoint of the same shape: a group's, `/entities/{type}/{name}/stat-changes` (#385) */
  path?: string;
  /** the type whose entities a reason's leaderboard ranks: this entity's, or a group's members' */
  code?: string;
  /** a group page: its leaderboards are of its members only */
  group?: { type: string; target: string };
}) {
  const rankingOf = (reason: string) => {
    const query = new URLSearchParams({ reason });
    if (group) {
      query.set("group_type", group.type);
      query.set("group", group.target);
    }
    return `/servers/${serverRef}/types/${encodeURIComponent(code)}/reasons?${query}`;
  };
  const [offset, setOffset] = useState(0);
  const [reason, setReason] = useState("");
  const page = useApi<Payload>(serverPath(serverRef, path ?? `/players/${encodeURIComponent(targetName)}/stat-changes`), {
    limit: 50,
    offset,
    reason: reason || undefined,
  });

  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;
  const { stat, reasons, items } = page.data;
  if (!stat) {
    return (
      <Card title="Stat changes">
        <p className="muted flush">This server ranks these by no stat, so there is nothing to explain.</p>
      </Card>
    );
  }
  const ofGroup = items.some((change) => change.player !== undefined);
  const choose = (next: string) => {
    setReason(next === reason ? "" : next);
    setOffset(0);
  };

  return (
    <>
      <Card title={`Where the ${stat.display_name.toLowerCase()} came from`} bodyClassName="flush">
        <Table
          head={["Reason", "Times", "Gained", "Lost", "Total", ""]}
          align={[undefined, "right", "right", "right", "right", "right"]}
          empty={reasons.length === 0}
        >
          {reasons.map((entry) => (
            <tr key={entry.reason} className={entry.reason === reason ? "stat-change-chosen" : undefined}>
              <td>
                <Link to={rankingOf(entry.reason)} title={`Who got the most from ${entry.name}`}>
                  {entry.name}
                </Link>
              </td>
              <td className="numeric">{entry.changes.toLocaleString()}</td>
              <td className="numeric">{entry.gained ? <Signed value={entry.gained} /> : "—"}</td>
              <td className="numeric">{entry.lost ? <Signed value={-entry.lost} /> : "—"}</td>
              <td className="numeric">
                <Signed value={entry.total} />
              </td>
              <td className="numeric">
                <button
                  type="button"
                  className="button ghost small"
                  aria-pressed={entry.reason === reason}
                  onClick={() => choose(entry.reason)}
                >
                  {entry.reason === reason ? "Every reason" : "Only these"}
                </button>
              </td>
            </tr>
          ))}
        </Table>
      </Card>

      <Card
        title={`Changes (${page.data.total.toLocaleString()})${reason ? ` · ${reasons.find((entry) => entry.reason === reason)?.name ?? reason}` : ""}`}
        action={
          reason ? (
            <button type="button" className="button ghost small" onClick={() => choose(reason)}>
              Every reason
            </button>
          ) : undefined
        }
        bodyClassName="flush"
      >
        <Table
          head={["When", ...(ofGroup ? ["Player"] : []), "Reason", "Where", "Change", stat.display_name]}
          align={[undefined, ...(ofGroup ? [undefined] : []), undefined, undefined, "right", "right"]}
          empty={items.length === 0}
        >
          {items.map((change) => (
            <tr key={change.id}>
              <td className="muted nowrap" title={formatDate(change.changed_at)}>
                {formatAgo(change.changed_at)}
              </td>
              {ofGroup && (
                <td>
                  {change.player ? (
                    <Link to={`/servers/${serverRef}/players/${encodeURIComponent(change.player.target_name)}`}>
                      {change.player.name}
                    </Link>
                  ) : (
                    <span className="muted">a hidden player</span>
                  )}
                </td>
              )}
              <td>
                <Link to={rankingOf(change.reason)}>{change.name}</Link>
              </td>
              <td className="wrap">
                {change.period ? (
                  <Link to={`/servers/${serverRef}/periods/${change.period.id}`} title={change.period.kind_name}>
                    <span className="muted">{change.period.kind_name}:</span> {change.period.label}
                  </Link>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
              <td className="numeric">
                <Signed value={change.delta} />
              </td>
              <td className="numeric">{number(change.value)}</td>
            </tr>
          ))}
        </Table>
        <Pager total={page.data.total} limit={page.data.limit} offset={offset} onChange={setOffset} />
      </Card>
    </>
  );
}
