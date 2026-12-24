/**
 * What an entity gained day by day — one row per day, one column per stat that moved.
 *
 * The daemon has been counting this all along and nothing read it: a period records what each entity's stats
 * gained while it was open, and a pack's daily period type is a window that opens at midnight, so "how many
 * points did they get on Tuesday" is a row that already exists. The Overview's charts read the same rows, but
 * a chart answers "is this going up" about a few named stats; a day is read for what you did that day, which
 * is all of them at once and the date as the label.
 *
 * Players and every other entity type get the same panel, because a map gains stats in a day the way a player
 * does — `/entities/{type}/{name}/daily` does not care which it is asked about.
 *
 * The totals row is the window, not all time: a reader comparing today against a thirty-day total is reading
 * the useful comparison, and the all-time value is already two tabs away.
 */
import { useState } from "react";

import { serverPath } from "../api/client";
import type { DailyStats as DailyStatsPayload } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, Spinner, Table, Tabs, formatDate, formatDuration, formatTypedValue } from "./ui";

/** The windows a reader actually asks for: this week, this month, this quarter. */
const RANGES = [7, 30, 90];

/** What a stat gained, and what it stood at after: a day's cell, and a session's. */
export function GainCell({ entry, type }: { entry: { gained: number; total: number | null } | undefined; type: string }) {
  if (!entry) return <span className="muted">—</span>;
  // the gain is the answer and the running total is the context, so the total is quieter
  return (
    <>
      <span className={entry.gained > 0 ? "daily-gain up" : entry.gained < 0 ? "daily-gain down" : "daily-gain"}>
        {entry.gained > 0 ? "+" : ""}
        {formatTypedValue(entry.gained, type)}
      </span>
      {entry.total != null && <span className="muted daily-total">{formatTypedValue(entry.total, type)}</span>}
    </>
  );
}

export default function DailyStats({
  serverRef,
  code,
  targetName,
  /** Only fetched while its tab is open: nothing else on the page draws it. */
  active,
}: {
  serverRef: string;
  code: string;
  targetName: string;
  active: boolean;
}) {
  const [days, setDays] = useState(30);
  const { data, error, loading, reload } = useApi<DailyStatsPayload>(
    active ? serverPath(serverRef, `/entities/${code}/${encodeURIComponent(targetName)}/daily`) : null,
    { days },
  );

  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (loading && !data) return <Spinner />;
  if (!data) return null;

  if (!data.daily_kind) {
    return (
      <Card title="Day by day">
        <Empty>
          This server has no daily period, so there is nothing counted per day. A period type with an interval
          of one day gives every entity here a row for every day it played.
        </Empty>
      </Card>
    );
  }

  const columns = data.stats;
  return (
    <Card
      title={`Day by day — ${data.kind?.display_name ?? data.daily_kind.display_name}`}
      action={
        <Tabs
          value={String(days)}
          onChange={(next) => setDays(Number(next))}
          options={RANGES.map((range) => ({ value: String(range), label: `${range} days` }))}
          label="How far back to read"
          idPrefix="daily-range"
          asSwitch
        />
      }
      bodyClassName="flush"
    >
      <Table
        align={[undefined, "right", ...columns.map(() => "right" as const)]}
        head={["Day", "Played", ...columns.map((column) => column.display_name)]}
        empty={data.days.length === 0}
      >
        {data.days.map((day) => (
          <tr key={day.period_id}>
            <td>
              <span className="cell-main">
                {day.day ?? formatDate(day.started_at, false)}
                {day.is_open && <span className="muted"> · today</span>}
              </span>
            </td>
            <td className="numeric muted">{formatDuration(day.duration_seconds)}</td>
            {columns.map((column) => {
              const entry = day.stats[column.stat_key];
              return (
                <td key={column.stat_key} className="numeric">
                  <GainCell entry={entry} type={column.type} />
                </td>
              );
            })}
          </tr>
        ))}
        {data.days.length > 0 && columns.length > 0 && (
          <tr className="daily-totals">
            <td>
              <strong>{days} days</strong>
            </td>
            <td />
            {columns.map((column) => (
              <td key={column.stat_key} className="numeric">
                <strong>{formatTypedValue(data.totals[column.stat_key] ?? 0, column.type)}</strong>
              </td>
            ))}
          </tr>
        )}
      </Table>
    </Card>
  );
}
