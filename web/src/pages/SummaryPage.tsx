/**
 * A server on one sheet, to keep or to send: its numbers and the best of every kind of thing it counts, of all time or
 * of one day, week, map... The sheet wears the website's theme, another one picked here, or plain white paper, and
 * "Save as PDF" is the browser's own print dialog (its "Save as PDF" destination), which prints the sheet and nothing
 * of the panel around it. The same tables come as a CSV for a spreadsheet.
 */
import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Page, Period, PeriodDetail, PeriodKind, ServerSummarySheet } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { groupGivenAwards } from "../components/Awards";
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

          {given.length > 0 && (
            <section>
              <h2>{data.period?.is_open ? "Awards if it closed now" : "Awards"}</h2>
              <ul className="summary-awards">
                {given.map((award) => (
                  <li key={award.award_key}>
                    <strong>{award.display_name}</strong>{" "}
                    {award.winners.map((one) => `${one.rank}. ${one.name ?? one.target_name ?? "—"} (${formatTypedValue(one.value, one.value_type)})`).join(", ")}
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
            </section>
          ))}
          {data.sections.length === 0 && <Empty>Nothing was counted here.</Empty>}
        </article>
      )}
    </>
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
