/**
 * A server on one sheet, to keep or to send: its numbers and the best of every kind of thing it counts, of all time or
 * of one day, week, map... The sheet wears the website's theme, another one picked here, or plain white paper, and
 * "Save as PDF" is the browser's own print dialog (its "Save as PDF" destination), which prints the sheet and nothing
 * of the panel around it. The same tables come as a CSV for a spreadsheet.
 */
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { NewPlayersChart, Page, Period, PeriodDetail, PeriodKind, PlayersChart, ServerSummarySheet } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { AwardMark, groupGivenAwards } from "../components/Awards";
import { SheetBars, SheetColumns, type SheetPoint } from "../components/SheetCharts";
import {
  Empty,
  ErrorBox,
  Spinner,
  formatDate,
  formatDuration,
  formatTypedValue,
} from "../components/ui";
import { useApi } from "../hooks/useApi";
import { useSite } from "../site/SiteContext";
import { THEME_GROUPS, findTheme, groupThemes } from "../site/themes";

/** The sheet's theme that is no theme of the site: black on white, for a printer. */
const PAPER = "paper";

function periodLabel(period: Period): string {
  const when = formatDate(period.started_at);
  return `${period.scope_target_name ? `${period.scope_target_name} · ` : ""}${when}${period.is_open ? " (now)" : ""}`;
}

export default function SummaryPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const periodId = params.get("period") ?? "";
  const sheet = useApi<ServerSummarySheet>(serverPath(serverRef, "/summary"), { period: periodId || undefined });
  const data = sheet.data;
  const periods = can("periods.view");
  const kinds = useApi<{ items: PeriodKind[] }>(periods ? serverPath(serverRef, "/period-types") : null);
  // which kind the second list is of: the one picked, else the kind of the period a link opened
  const kind = params.get("kind") ?? data?.period?.kind ?? "";
  const list = useApi<Page<Period>>(periods && kind ? serverPath(serverRef, "/periods") : null, { kind, limit: 50 });
  const awards = useApi<PeriodDetail>(periods && periodId ? serverPath(serverRef, `/periods/${periodId}`) : null, {
    counters: false,
  });
  const given = periodId && awards.data
    ? groupGivenAwards(awards.data.is_open ? (awards.data.pending_awards ?? []) : (awards.data.awards ?? []))
    : [];
  const listed = list.data?.items ?? [];

  // "" is the website's own, as this visitor sees it (their choice, the site's, or the system's Dark or Light)
  const { site, theme: siteTheme, themes } = useSite();
  const [picked, setPicked] = useState("");
  const [charts, setCharts] = useState(true);
  const system = window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
  const theme = picked === PAPER ? "light" : picked || siteTheme || system;
  const definition = findTheme(theme, themes);
  // the site's accent colour recolours the site's theme, so it does this sheet's too; another theme keeps its own
  const accent = !picked && site.accent ? ({ "--accent": site.accent, "--accent-strong": site.accent } as CSSProperties) : undefined;
  const paper = useRef<HTMLElement>(null);
  // the margins of a printed page are the root's to paint, and the root is in the panel's theme: it is told the sheet's
  useLayoutEffect(() => {
    const root = document.documentElement;
    if (paper.current) root.style.setProperty("--sheet-bg", getComputedStyle(paper.current).backgroundColor);
    root.style.setProperty("--sheet-scheme", definition?.scheme ?? "light");
    return () => {
      root.style.removeProperty("--sheet-bg");
      root.style.removeProperty("--sheet-scheme");
    };
  }, [theme, picked, definition, data]);

  return (
    <>
      <div className="toolbar no-print">
        {periods && (
          <select
            className="input input-narrow"
            aria-label="What to summarise"
            value={kind}
            onChange={(event) => setParams(event.target.value ? { kind: event.target.value } : {}, { replace: true })}
          >
            <option value="">All time</option>
            {(kinds.data?.items ?? []).map((one) => (
              <option key={one.kind} value={one.kind}>
                One {one.display_name.toLowerCase()}
              </option>
            ))}
          </select>
        )}
        {kind && (
          <select
            className="input input-narrow"
            aria-label="Which one"
            value={periodId}
            onChange={(event) => setParams({ kind, period: event.target.value }, { replace: true })}
          >
            <option value="" disabled>
              {list.loading ? "Loading…" : listed.length > 0 ? "Choose which one" : "There is none yet"}
            </option>
            {periodId && data?.period && !listed.some((one) => String(one.id) === periodId) && (
              <option value={periodId}>{periodLabel(data.period)}</option>
            )}
            {listed.map((one) => (
              <option key={one.id} value={one.id}>
                {periodLabel(one)}
              </option>
            ))}
          </select>
        )}
        <select className="input input-narrow" aria-label="Theme of the PDF" value={picked} onChange={(event) => setPicked(event.target.value)}>
          <option value="">The website's theme</option>
          <option value={PAPER}>White paper</option>
          {groupThemes(themes).map((group) => (
            <optgroup key={group.id} label={THEME_GROUPS.find((one) => one.id === group.id)?.label ?? group.id}>
              {group.themes.map((one) => (
                <option key={one.id} value={one.id}>
                  {one.label}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        <label className="row">
          <input type="checkbox" checked={charts} onChange={(event) => setCharts(event.target.checked)} /> Charts
        </label>
        <button type="button" className="button" disabled={!data} onClick={() => window.print()}>
          Save as PDF
        </button>
        <button type="button" className="button ghost" disabled={!data} onClick={() => data && downloadCsv(data)}>
          Download CSV
        </button>
      </div>

      {sheet.error ? (
        <ErrorBox error={sheet.error} onRetry={sheet.reload} />
      ) : !data ? (
        <Spinner />
      ) : (
        <article
          ref={paper}
          className={picked === PAPER ? "summary-sheet paper" : "summary-sheet"}
          data-theme={theme}
          data-base-theme={definition?.base}
          style={accent}
        >
          <header className="summary-head">
            <div>
              <h1>{data.server.name}</h1>
              <p>
                {data.period
                  ? `${data.period.display_name}: ${data.period.scope_target_name ? `${data.period.scope_target_name}, ` : ""}` +
                    `${formatDate(data.period.started_at)} to ${data.period.ended_at ? formatDate(data.period.ended_at) : "now"}`
                  : "All time"}
              </p>
            </div>
            <p className="muted">
              {data.server.address}
              <br />
              {formatDate(data.generated_at)}
            </p>
          </header>

          {(data.numbers.length > 0 || data.period) && (
            <dl className="summary-numbers">
              {data.period && data.period.players_count > 0 && (
                <div>
                  <dt>Players</dt>
                  <dd>{data.period.players_count.toLocaleString()}</dd>
                </div>
              )}
              {data.period && (
                <div>
                  <dt>Length</dt>
                  <dd>
                    {formatDuration(
                      // a period still open has no length yet: from its start to when the sheet was made
                      data.period.duration_seconds ??
                        (Date.parse(data.period.ended_at ?? data.generated_at) - Date.parse(data.period.started_at)) / 1000,
                    )}
                  </dd>
                </div>
              )}
              {data.numbers.map((one) => (
                <div key={one.stat_key}>
                  <dt>{one.display_name}</dt>
                  <dd>{formatTypedValue(one.value, one.type)}</dd>
                </div>
              ))}
            </dl>
          )}

          {charts && <TimeCharts serverRef={serverRef} period={data.period} />}

          {given.length > 0 && (
            <section>
              <h2>{data.period?.is_open ? "Awards if it closed now" : "Awards"}</h2>
              <ul className="summary-awards">
                {given.map((award) => (
                  <li key={award.award_key}>
                    <AwardMark src={award.image} name={award.display_name} size="sm" />
                    <span>
                      <strong>{award.display_name}</strong>{" "}
                      {award.winners.map((one) => `${one.rank}. ${one.name ?? one.target_name ?? "—"} (${formatTypedValue(one.value, one.value_type)})`).join(", ")}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {data.sections.map((section) => (
            <section key={section.entity_type}>
              <h2>
                {section.display_name}
                <span className="muted">
                  {" "}
                  {section.total > section.items.length ? `top ${section.items.length} of ${section.total.toLocaleString()}` : ""}
                </span>
              </h2>
              {charts && (section.charts?.length ?? 0) > 0 && (
                <div className="sheet-charts">
                  {section.charts!.map((chart) => (
                    <SheetBars
                      key={chart.stat_key}
                      title={chart.display_name}
                      points={chart.items.map((item) => ({ key: item.target_name, label: item.name, value: item.value }))}
                      format={(value) => formatTypedValue(value, chart.type)}
                    />
                  ))}
                </div>
              )}
              <div className="sheet-table">
                <table>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Name</th>
                      {section.stats.map((stat) => (
                        <th key={stat.stat_key} className="numeric">
                          {stat.display_name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {section.items.map((item) => (
                      <tr key={item.target_name}>
                        <td>{item.rank}</td>
                        <td>{item.name}</td>
                        {section.stats.map((stat) => (
                          <td key={stat.stat_key} className="numeric">
                            {formatTypedValue(item.stats[stat.stat_key], stat.type)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
          {data.sections.length === 0 && <Empty>Nothing was counted here.</Empty>}
        </article>
      )}
    </>
  );
}

const DAYS = 30;

function dayName(value: string): string {
  // a day comes as its date or its first moment, both in UTC
  return new Date(value.length === 10 ? `${value}T00:00:00Z` : value).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
}

/**
 * How many people came: day by day and map by map for all time, and for one period in each of its parts - the days of a
 * week, the maps of a day, the rounds of a map.
 */
function TimeCharts({ serverRef, period }: { serverRef: string; period: Period | null }) {
  const { can } = useAuth();
  const whole = period === null;
  const days = useApi<{ items: { day: string; players: number }[] }>(whole ? serverPath(serverRef, "/activity") : null, { days: DAYS });
  const joins = useApi<NewPlayersChart>(whole ? serverPath(serverRef, "/charts/new-players") : null, { days: DAYS });
  const plays = useApi<PlayersChart>(whole ? serverPath(serverRef, "/charts/players") : null, { limit: DAYS });
  const parts = useApi<Page<Period> & { kinds: PeriodKind[] }>(
    !whole && can("periods.view") ? serverPath(serverRef, "/periods") : null,
    { parent_id: period?.id, limit: 100 },
  );

  if (whole) {
    const kind = plays.data?.kinds.find((one) => one.kind === plays.data?.kind)?.display_name.toLowerCase() ?? "period";
    return (
      <Charts title="Players over time">
        <SheetColumns
          title="Players a day"
          note={`last ${DAYS} days`}
          points={(days.data?.items ?? []).map((one) => ({ key: one.day, label: dayName(one.day), value: one.players }))}
        />
        <SheetColumns
          title="New players a day"
          note={`last ${DAYS} days`}
          points={(joins.data?.points ?? []).map((one) => ({ key: one.hour, label: dayName(one.hour), value: one.players }))}
        />
        <SheetColumns
          title={`Players in each ${kind}`}
          note={`last ${plays.data?.points.length ?? 0}`}
          points={(plays.data?.points ?? []).map((one) => ({
            key: one.period_id,
            label: one.started_at ? dayName(one.started_at) : one.label,
            hint: one.label,
            value: one.players,
          }))}
        />
      </Charts>
    );
  }

  // the widest kind right under it: what a day has is its maps, and the rounds are theirs
  const inside = (parts.data?.items ?? []).filter((one) => one.kind === parts.data?.items[0]?.kind).reverse();
  if (inside.length === 0) return null;
  const points: SheetPoint[] = inside.map((one) => ({
    key: one.id,
    label: one.kind === "round" || !one.scope_target_name ? clock(one, period) : one.scope_target_name,
    hint: formatDate(one.started_at),
    value: one.players_count,
  }));
  const title = `Players in each ${inside[0].display_name.toLowerCase()}`;
  const lengths = inside.map((one, index) => ({ ...points[index], value: Math.round((one.duration_seconds ?? 0) / 60) }));
  return (
    <Charts title={`${inside[0].display_name} by ${inside[0].display_name.toLowerCase()}`}>
      {inside.length <= 12 ? <SheetBars title={title} points={points} /> : <SheetColumns title={title} points={points} />}
      {inside.length <= 12 ? (
        <SheetBars title="Length" note="minutes" points={lengths} />
      ) : (
        <SheetColumns title="Length" note="minutes" points={lengths} />
      )}
    </Charts>
  );
}

/** When a part began: its day in a week, its time in a day or a map. */
function clock(part: Period, whole: Period): string {
  const long = Date.parse(whole.ended_at ?? new Date().toISOString()) - Date.parse(whole.started_at) > 36 * 3600 * 1000;
  return long ? dayName(part.started_at) : new Date(part.started_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** The charts that have something to draw, under one title: nothing at all when none has. */
function Charts({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="sheet-over-time">
      <h2>{title}</h2>
      <div className="sheet-charts">{children}</div>
    </section>
  );
}

/** One CSV cell. A name is a player's own text: one that a spreadsheet would run as a formula is kept as text. */
function cell(value: unknown): string {
  const text = typeof value === "string" && /^[=+\-@\t\r]/.test(value) ? `'${value}` : String(value ?? "");
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

function downloadCsv(data: ServerSummarySheet) {
  const lines: unknown[][] = [[data.server.name, data.period ? periodLabel(data.period) : "All time", data.generated_at], []];
  for (const one of data.numbers) lines.push([one.display_name, one.value]);
  for (const section of data.sections) {
    lines.push([], [section.display_name], ["#", "Name", "ID", ...section.stats.map((stat) => stat.display_name)]);
    for (const item of section.items)
      lines.push([item.rank, item.name, item.target_name, ...section.stats.map((stat) => item.stats[stat.stat_key])]);
  }
  // the BOM is what makes Excel read the names as UTF-8
  const blob = new Blob(["﻿" + lines.map((line) => line.map(cell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `${data.server.short_name}-${data.period ? `${data.period.kind}-${data.period.id}` : "all-time"}.csv`;
  link.click();
  URL.revokeObjectURL(link.href);
}
