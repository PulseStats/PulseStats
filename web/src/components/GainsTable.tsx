/**
 * What was gained visit by visit or day by day: the table of a player's Sessions tab and of everybody's Daily tab.
 *
 * One line per visit or day: when, how long, the stat the server ranks by, then the stats the reader chose - their own
 * choice, kept in this browser. A line opens to the rest: how the time was spent, every map, every other stat.
 */
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { useStored } from "../hooks/useApi";
import { SearchMultiPicker } from "./SearchPicker";
import { Card, Empty, LiveDuration, Unfold, formatDuration, formatTypedValue, usePresence } from "./ui";

export interface GainStat {
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  /** a stat the server ranks by, and not one of a kind per weapon: what a line shows by default */
  is_headline?: boolean;
}

export interface PlayedMap {
  entity_type: string;
  target_name: string;
  name: string;
  /** how many times that day, when it says so */
  plays?: number;
}

export interface GainLine {
  key: number;
  /** "Yesterday", quieter when the line above is of the same day */
  day: string;
  sameDay?: boolean;
  /** after the day: a visit's hours */
  clock?: ReactNode;
  /** still going on: its time ticks */
  live: boolean;
  seconds: number | null | undefined;
  /** how that time was spent, when that is known: the bar under it */
  split?: Record<string, number> | null;
  gained: Record<string, { gained: number; total: number | null }>;
  played: PlayedMap[];
  /** the first section of its details */
  time?: ReactNode;
  /** said under its other stats */
  note?: ReactNode;
}

/** How many stats follow the main one until the reader chooses. */
const DEFAULT_STATS = 4;

/** "Today", "Yesterday", "Sunday, 27 December", and the year when it is another one. */
export function dayName(when: string | Date | null, weekday: "long" | "short" = "long", today = new Date()): string {
  if (!when) return "";
  const date = new Date(when);
  const midnight = (one: Date) => new Date(one.getFullYear(), one.getMonth(), one.getDate()).getTime();
  const ago = Math.round((midnight(today) - midnight(date)) / 86_400_000);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return date.toLocaleDateString(undefined, {
    weekday,
    day: "numeric",
    month: weekday,
    year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
  });
}

/** What the main stat gained or lost: the one number of a line that has a colour. */
export function Change({ value, type }: { value: number | undefined; type: string }) {
  if (!value) return <span className="session-change none">0</span>;
  return (
    <span className={value > 0 ? "session-change up" : "session-change down"}>
      {value > 0 ? "+" : "−"}
      {formatTypedValue(Math.abs(value), type)}
    </span>
  );
}

/** How long it was, next to the longest of the page, and how much of it was playing, AFK and spectating. */
function LengthBar({ line, longest }: { line: GainLine; longest: number }) {
  const total = line.seconds ?? 0;
  if (!total || !longest) return null;
  const split = line.split ?? { active: total };
  return (
    <span className="session-bar" aria-hidden="true">
      <span style={{ width: `${Math.max(4, (100 * total) / longest)}%` }}>
        {(["active", "afk", "spec"] as const).map(
          (part) => (split[part] ?? 0) > 0 && <i key={part} className={part} style={{ flexGrow: split[part] }} />,
        )}
      </span>
    </span>
  );
}

function MapLink({ map, serverRef }: { map: PlayedMap; serverRef: string }) {
  return (
    <Link
      to={`/servers/${serverRef}/types/${encodeURIComponent(map.entity_type)}/${encodeURIComponent(map.target_name)}`}
      onClick={(event) => event.stopPropagation()}
    >
      {map.name}
    </Link>
  );
}

function Line({
  line,
  what,
  main,
  stats,
  available,
  timed,
  mapped,
  longest,
  serverRef,
}: {
  line: GainLine;
  what: string;
  main: GainStat | undefined;
  stats: GainStat[];
  available: GainStat[];
  timed: boolean;
  mapped: boolean;
  longest: number;
  serverRef: string;
}) {
  const [opened, setOpened] = useState(false);
  const { shown: detailed } = usePresence(opened, 200);       // its row stays until the details have folded away
  const shown = new Set([main?.stat_key, ...stats.map((stat) => stat.stat_key)]);
  // the columns too, which a phone has no room for: hidden from here anywhere else
  const others = available.filter((stat) => line.gained[stat.stat_key]?.gained && stat.stat_key !== main?.stat_key);
  const elsewhere = others.filter((stat) => !shown.has(stat.stat_key));
  const [first, ...more] = line.played;
  return (
    <>
      <tr className={opened ? "session-line opened" : "session-line"} onClick={() => setOpened((was) => !was)}>
        <td className="nowrap">
          <button
            type="button"
            className="session-toggle"
            aria-expanded={opened}
            aria-label={`${opened ? "Hide" : "Show"} the details of this ${what}`}
          >
            <span aria-hidden="true">›</span>
          </button>
          <span className={line.sameDay ? "session-date same" : "session-date"}>{line.day}</span>
          {line.clock}
        </td>
        {timed && (
          <td className="session-length">
            {line.seconds == null ? (
              <span className="muted">—</span>
            ) : (
              <LiveDuration seconds={line.seconds} live={line.live} withSeconds={false} />
            )}
            <LengthBar line={line} longest={longest} />
          </td>
        )}
        {main && (
          <td className="numeric">
            <Change value={line.gained[main.stat_key]?.gained} type={main.type} />
          </td>
        )}
        {stats.map((stat) => {
          const gained = line.gained[stat.stat_key]?.gained;
          return (
            <td key={stat.stat_key} className={gained ? "numeric session-stat" : "numeric session-stat muted"}>
              {gained ? formatTypedValue(gained, stat.type) : "0"}
            </td>
          );
        })}
        {mapped && (
          <td className="session-map">
            {first && <MapLink map={first} serverRef={serverRef} />}
            {more.length > 0 && <span className="muted"> +{more.length}</span>}
          </td>
        )}
      </tr>
      {detailed && (
        <tr className="session-details">
          <td colSpan={1 + (timed ? 1 : 0) + (main ? 1 : 0) + stats.length + (mapped ? 1 : 0)}>
            <Unfold open={opened}>
              <div className="session-details-body">
                {line.time && (
                  <section>
                    <h4>Time</h4>
                    {line.time}
                  </section>
                )}
                {line.played.length > 0 && (
                  <section>
                    <h4>{line.played.length === 1 ? "Map" : `${line.played.length} maps`}</h4>
                    <ol>
                      {line.played.map((map) => (
                        <li key={`${map.entity_type}:${map.target_name}`}>
                          <MapLink map={map} serverRef={serverRef} />
                          {(map.plays ?? 1) > 1 && <span className="muted"> ×{map.plays}</span>}
                        </li>
                      ))}
                    </ol>
                  </section>
                )}
                <section className="session-others">
                  <h4>Everything else it moved</h4>
                  {elsewhere.length === 0 && <p className="muted session-nothing">Nothing else.</p>}
                  {others.length > 0 && (
                    <dl>
                      {others.map((stat) => (
                        <div key={stat.stat_key} className={shown.has(stat.stat_key) ? "session-in-column" : undefined}>
                          <dt>{stat.display_name}</dt>
                          <dd>{formatTypedValue(line.gained[stat.stat_key].gained, stat.type)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {line.note && <p className="muted">{line.note}</p>}
                </section>
              </div>
            </Unfold>
          </td>
        </tr>
      )}
    </>
  );
}

export default function GainsTable({
  title,
  what,
  lines,
  total,
  moved,
  available,
  mainKey,
  mainTotal,
  storageKey,
  timeLabel,
  whose,
  empty,
  action,
  footer,
  serverRef,
}: {
  title: string;
  /** what a line is: "session", "day" */
  what: string;
  lines: GainLine[];
  /** how many there are, on every page */
  total: number;
  /** what moved in one of them, and every stat that can be chosen */
  moved: GainStat[];
  available: GainStat[];
  /** the stat the server ranks by */
  mainKey: string | null;
  /** what all of them did to it, on every page */
  mainTotal?: number;
  /** where the reader's choice of columns is kept */
  storageKey: string;
  timeLabel: string;
  /** whom the choice of columns is for: "every player" */
  whose: string;
  empty: ReactNode;
  action?: ReactNode;
  footer?: ReactNode;
  serverRef: string;
}) {
  const [choosing, setChoosing] = useState(false);
  const [chosen, setChosen] = useStored<string[] | null>(storageKey, null);
  const main = available.find((stat) => stat.stat_key === mainKey);
  // the main stat has a column of its own, and the time too: neither is one to choose
  const choices = available.filter((stat) => stat.stat_key !== mainKey);
  const others = moved.filter((stat) => stat.stat_key !== mainKey && stat.type !== "duration");
  const headline = others.filter((stat) => stat.is_headline);
  const stats =
    chosen === null
      ? (headline.length > 0 ? headline : others).slice(0, DEFAULT_STATS)
      : chosen.flatMap((key) => choices.find((stat) => stat.stat_key === key) ?? []);

  // a weapon has no time of its own, and a map's own page is not told its map
  const timed = lines.some((line) => line.seconds != null);
  const mapped = lines.some((line) => line.played.length > 0);
  const known = lines.filter((line) => line.seconds != null);
  const longest = Math.max(0, ...known.map((line) => line.seconds ?? 0));
  const played = known.reduce((sum, line) => sum + (line.seconds ?? 0), 0);
  return (
    <Card
      title={
        <span>
          {title}{" "}
          <span className="muted sessions-summary">
            {total.toLocaleString()}
            {known.length > 0 && (
              <>
                {lines.length < total ? ` · the ${lines.length} here: ` : " · "}
                {formatDuration(played)} played · {formatDuration(Math.round(played / known.length))} on average
              </>
            )}
            {main && mainTotal !== undefined && (
              <>
                {" · "}
                <Change value={mainTotal} type={main.type} /> {main.display_name}
              </>
            )}
          </span>
        </span>
      }
      action={
        <div className="row">
          {action}
          <button
            type="button"
            className="button ghost small"
            aria-expanded={choosing}
            onClick={() => setChoosing((was) => !was)}
          >
            {choosing ? "Done" : "Choose stats"}
          </button>
        </div>
      }
      bodyClassName="flush"
    >
      <Unfold open={choosing}>
        <div className="session-choose">
          <span className="muted">
            The columns after {main?.display_name ?? "the time"}, for {whose} of this server. Kept in this browser.
          </span>
          <SearchMultiPicker
            ariaLabel={`Add a stat to the ${what}s`}
            placeholder="Add a stat…"
            options={choices.map((stat) => ({ value: stat.stat_key, label: stat.display_name }))}
            values={stats.map((stat) => stat.stat_key)}
            onChange={setChosen}
          />
          {chosen !== null && (
            <button type="button" className="button quiet small" onClick={() => setChosen(null)}>
              Back to the default
            </button>
          )}
        </div>
      </Unfold>
      {lines.length === 0 ? (
        <Empty>{empty}</Empty>
      ) : (
        <div className="table-wrap">
          <table className="table sessions-table">
            <thead>
              <tr>
                <th className="session-first">When</th>
                {timed && <th>{timeLabel}</th>}
                {main && <th className="numeric">{main.display_name}</th>}
                {stats.map((stat) => (
                  <th key={stat.stat_key} className="numeric session-stat">
                    {stat.display_name}
                  </th>
                ))}
                {mapped && <th className="session-map">Map</th>}
              </tr>
            </thead>
            <tbody>
              {lines.map((line) => (
                <Line
                  key={line.key}
                  line={line}
                  what={what}
                  main={main}
                  stats={stats}
                  available={available}
                  timed={timed}
                  mapped={mapped}
                  longest={longest}
                  serverRef={serverRef}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {footer}
    </Card>
  );
}
