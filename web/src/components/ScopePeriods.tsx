/**
 * The periods an entity was what they were about: every time a map was played, the last one first, each a way to its
 * own page. Only for a type a kind of period is scoped to (`scope_kinds` of the entity).
 */
import { useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { OpenPeriod, Page, Period } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { dayName } from "./GainsTable";
import { clock, secondsOf } from "./PeriodTiles";
import { Badge, Card, LiveDuration, Tabs, formatDuration } from "./ui";

const SHOWN = 8;

export default function ScopePeriods({
  serverRef,
  targetName,
  kinds,
}: {
  serverRef: string;
  targetName: string;
  kinds: { kind: string; display_name: string }[];
}) {
  const { can } = useAuth();
  const [chosen, setChosen] = useState(kinds[0]?.kind ?? "");
  const kind = kinds.find((one) => one.kind === chosen) ?? kinds[0];
  const { data } = useApi<Page<Period> & { open: OpenPeriod[] }>(
    kind && can("periods.view") ? serverPath(serverRef, "/periods") : null,
    { kind: kind?.kind, scope: targetName, limit: SHOWN },
    { refreshMs: 60_000 },
  );
  if (!kind || !data || (data.items.length === 0 && kinds.length < 2)) return null;
  // what is going on is read from memory: its players are not in the row yet
  const players = (one: Period) => data.open.find((open) => open.id === one.id)?.players_count ?? one.players_count;
  const longest = Math.max(1, ...data.items.map(secondsOf));
  const all = `/servers/${serverRef}/periods?kind=${encodeURIComponent(kind.kind)}&scope=${encodeURIComponent(targetName)}`;
  return (
    <Card
      title="When it was played"
      action={
        <div className="row">
          {kinds.length > 1 && (
            <Tabs
              asSwitch
              label="Which kind of period"
              value={kind.kind}
              onChange={setChosen}
              options={kinds.map((one) => ({ value: one.kind, label: one.display_name }))}
            />
          )}
          {data.total > data.items.length && (
            <Link className="button ghost small" to={all}>
              All {data.total.toLocaleString()}
            </Link>
          )}
        </div>
      }
    >
      {data.items.length === 0 ? (
        <p className="muted">None is kept.</p>
      ) : (
        <ol className="scope-periods">
          {data.items.map((one, index) => (
            <li key={one.id} style={{ "--at": index, "--share": secondsOf(one) / longest } as CSSProperties}>
              <Link className={one.is_open ? "live" : undefined} to={`/servers/${serverRef}/periods/${one.id}`}>
                <strong className="truncate">{dayName(one.started_at, "short")}</strong>
                <span className="scope-period-clock">{one.is_open ? <Badge tone="online">Live</Badge> : clock(one.started_at)}</span>
                <span className="scope-period-bar" aria-hidden="true">
                  <i />
                </span>
                <span>
                  {one.is_open ? <LiveDuration seconds={secondsOf(one)} live withSeconds={false} /> : formatDuration(secondsOf(one))}
                </span>
                <span>
                  {players(one)} {players(one) === 1 ? "player" : "players"}
                </span>
              </Link>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
