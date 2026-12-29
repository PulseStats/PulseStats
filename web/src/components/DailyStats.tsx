/**
 * What an entity gained day by day: the Sessions tab's table (GainsTable) with a day for a visit.
 *
 * Players and every other entity type get the same one, because a map gains stats in a day the way a player does -
 * `/entities/{type}/{name}/daily` does not care which it is asked about. A clan's or a country's days are its
 * players' together. What a day lasted is how long they were playing, or how long the map ran on a map's own page;
 * a weapon has none.
 */
import { useState } from "react";

import { serverPath } from "../api/client";
import type { DailyStats as DailyStatsPayload } from "../api/types";
import { useApi } from "../hooks/useApi";
import GainsTable, { dayName, type GainLine } from "./GainsTable";
import { Card, Empty, ErrorBox, Pager, Spinner, Tabs, formatDate } from "./ui";

/** The windows a reader actually asks for: this week, this month, this quarter. */
const RANGES = [7, 30, 90];
const PAGE = 25;

/** A day of the calendar is that date wherever its reader is: "2026-12-27" read as a time would be UTC's midnight. */
function calendarDay(day: string | null): Date | null {
  if (!day) return null;
  const [year, month, date] = day.split("-").map(Number);
  return new Date(year, month - 1, date);
}

/** The day it is for the server: a day begins at midnight UTC, which is another date than its reader's for some hours. */
function serverToday(): Date {
  const now = new Date();
  return new Date(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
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
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<DailyStatsPayload>(
    active ? serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/daily`) : null,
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

  const shown = data.days.slice(offset, offset + PAGE);
  return (
    <GainsTable
      title="Days"
      what="day"
      serverRef={serverRef}
      total={data.days.length}
      moved={data.stats}
      available={data.available}
      mainKey={data.main_stat}
      mainTotal={data.main_stat ? (data.totals[data.main_stat] ?? 0) : undefined}
      // the players' own columns are the ones of their Sessions tab, a clan's days too: one choice for both
      storageKey={
        data.stats_type === "player"
          ? `pulsestats.session-stats.${serverRef}`
          : `pulsestats.daily-stats.${serverRef}.${data.stats_type}`
      }
      timeLabel="Played"
      whose={data.stats_type === "player" ? "every player" : "every page like this one"}
      empty="Nothing was played on any day yet."
      action={
        <Tabs
          value={String(days)}
          onChange={(next) => {
            setDays(Number(next));
            setOffset(0);
          }}
          options={RANGES.map((range) => ({ value: String(range), label: `${range} days` }))}
          label="How far back to read"
          idPrefix="daily-range"
          asSwitch
        />
      }
      lines={shown.map((day): GainLine => ({
        key: day.period_id,
        day: dayName(calendarDay(day.day), "short", serverToday()) || formatDate(day.started_at, false),
        clock: (day.plays ?? 0) > 0 && day.played.length === 0 && (
          <span className="muted">{day.plays === 1 ? "played once" : `played ${day.plays} times`}</span>
        ),
        live: false,
        seconds: day.seconds,
        gained: day.stats,
        played: day.played,
      }))}
      footer={<Pager total={data.days.length} limit={PAGE} offset={offset} onChange={setOffset} />}
    />
  );
}
