/**
 * A player's visits.
 *
 * The Overview has the last few, a line each: when, how long, and what it did to the stat the server ranks by
 * (RecentSessions). The Sessions tab has all of them (AllSessions): a table, one line per visit, with that
 * stat first and then the stats the reader chose - their own choice, kept in this browser per server. A line opens
 * to the rest: how the time was spent, every map, every other stat that moved.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi, useStored } from "../hooks/useApi";
import PlaytimeSplit from "./PlaytimeSplit";
import { SearchMultiPicker } from "./SearchPicker";
import { Card, Empty, ErrorBox, LiveDuration, OnlineDot, Pager, Spinner, Unfold, formatDate, formatDuration, formatTypedValue, usePresence } from "./ui";

interface SessionStat {
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  /** a stat the server ranks by, and not one of a kind per weapon: what a line shows by default */
  is_headline?: boolean;
}

interface SessionItem {
  id: number;
  connected_at: string | null;
  disconnected_at: string | null;
  state: string;
  seconds: Record<string, number> | null;
  identity?: string;
  estimated: boolean;
  /** the maps it was played on, in order */
  played: { entity_type: string; target_name: string; name: string }[];
  stats: Record<string, { gained: number; total: number | null }>;
}

interface SessionsPayload {
  items: SessionItem[];
  total: number;
  limit: number;
  offset: number;
  /** what moved in a session of this page, and every stat that can be chosen */
  stats: SessionStat[];
  available: SessionStat[];
  totals: Record<string, number>;
  /** the stat the server ranks its players by */
  main_stat: string | null;
}

/** How many stats follow the main one until the reader chooses. */
const DEFAULT_STATS = 4;

function useSessions(serverRef: string, targetName: string, limit: number, offset: number) {
  return useApi<SessionsPayload>(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/sessions`), {
    limit,
    offset,
  });
}

function clock(iso: string | null): string {
  return iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "";
}

/** "Today", "Yesterday", "Sunday, 27 December", and the year when it is another one. */
function dayName(iso: string | null, weekday: "long" | "short" = "long"): string {
  if (!iso) return "";
  const date = new Date(iso);
  const today = new Date();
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
function Change({ value, type }: { value: number | undefined; type: string }) {
  if (!value) return <span className="session-change none">0</span>;
  return (
    <span className={value > 0 ? "session-change up" : "session-change down"}>
      {value > 0 ? "+" : "−"}
      {formatTypedValue(Math.abs(value), type)}
    </span>
  );
}

/** The Overview's card: a line a visit - when, how long, and the main stat's change - and the way to all of them. */
export function RecentSessions({
  serverRef,
  targetName,
  onViewAll,
}: {
  serverRef: string;
  targetName: string;
  onViewAll: () => void;
}) {
  const page = useSessions(serverRef, targetName, 7, 0);
  const main = page.data?.available.find((stat) => stat.stat_key === page.data?.main_stat);
  return (
    <Card
      title="Recent sessions"
      action={
        <button type="button" className="button ghost small" onClick={onViewAll}>
          View all{page.data ? ` (${page.data.total.toLocaleString()})` : ""}
        </button>
      }
      bodyClassName="flush"
    >
      {page.error ? (
        <ErrorBox error={page.error} onRetry={page.reload} />
      ) : !page.data ? (
        <Spinner />
      ) : page.data.items.length === 0 ? (
        <Empty>No session yet.</Empty>
      ) : (
        <ul className="recent-sessions">
          {page.data.items.map((session) => {
            const open = session.disconnected_at === null;
            return (
              <li key={session.id} title={formatDate(session.connected_at)}>
                <span className="recent-session-when">
                  {dayName(session.connected_at, "short")} <span className="muted">{clock(session.connected_at)}</span>
                  {open && <OnlineDot online label="" />}
                </span>
                <span className="muted recent-session-length">
                  <LiveDuration seconds={session.seconds?.total} live={open} withSeconds={false} />
                </span>
                {main && (
                  <span className="recent-session-change">
                    <Change value={session.stats[main.stat_key]?.gained} type={main.type} />{" "}
                    <span className="muted">{main.display_name}</span>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

/** How long it was, next to the longest of the page, and how much of it was playing, AFK and spectating. */
function LengthBar({ seconds, longest }: { seconds: Record<string, number> | null; longest: number }) {
  const total = seconds?.total ?? 0;
  if (!total || !longest) return null;
  return (
    <span className="session-bar" aria-hidden="true">
      <span style={{ width: `${Math.max(4, (100 * total) / longest)}%` }}>
        {(["active", "afk", "spec"] as const).map(
          (part) => (seconds?.[part] ?? 0) > 0 && <i key={part} className={part} style={{ flexGrow: seconds![part] }} />,
        )}
      </span>
    </span>
  );
}

function MapLink({ map, serverRef }: { map: SessionItem["played"][number]; serverRef: string }) {
  return (
    <Link
      to={`/servers/${serverRef}/types/${encodeURIComponent(map.entity_type)}/${encodeURIComponent(map.target_name)}`}
      onClick={(event) => event.stopPropagation()}
    >
      {map.name}
    </Link>
  );
}

function SessionLines({
  session,
  main,
  stats,
  available,
  longest,
  newDay,
  serverRef,
}: {
  session: SessionItem;
  main: SessionStat | undefined;
  stats: SessionStat[];
  available: SessionStat[];
  longest: number;
  /** the first line of its day: the others of it say the date more quietly */
  newDay: boolean;
  serverRef: string;
}) {
  const [opened, setOpened] = useState(false);
  const { shown: detailed } = usePresence(opened, 200);       // its row stays until the details have folded away
  const live = session.disconnected_at === null;
  const shown = new Set([main?.stat_key, ...stats.map((stat) => stat.stat_key)]);
  // the columns too, which a phone has no room for: hidden from here anywhere else
  const others = available.filter((stat) => session.stats[stat.stat_key]?.gained && stat.stat_key !== main?.stat_key);
  const elsewhere = others.filter((stat) => !shown.has(stat.stat_key));
  const [first, ...more] = session.played;
  return (
    <>
      <tr className={opened ? "session-line opened" : "session-line"} onClick={() => setOpened((was) => !was)}>
        <td className="nowrap">
          <button
            type="button"
            className="session-toggle"
            aria-expanded={opened}
            aria-label={opened ? "Hide the details of this session" : "Show the details of this session"}
          >
            <span aria-hidden="true">›</span>
          </button>
          <span className={newDay ? "session-date" : "session-date same"}>{dayName(session.connected_at, "short")}</span>
          {clock(session.connected_at)} – {live ? <span className="session-now">now</span> : clock(session.disconnected_at)}
        </td>
        <td className="session-length">
          <LiveDuration seconds={session.seconds?.total} live={live} withSeconds={false} />
          <LengthBar seconds={session.seconds} longest={longest} />
        </td>
        {main && (
          <td className="numeric">
            <Change value={session.stats[main.stat_key]?.gained} type={main.type} />
          </td>
        )}
        {stats.map((stat) => {
          const gained = session.stats[stat.stat_key]?.gained;
          return (
            <td key={stat.stat_key} className={gained ? "numeric session-stat" : "numeric session-stat muted"}>
              {gained ? formatTypedValue(gained, stat.type) : "0"}
            </td>
          );
        })}
        <td className="session-map">
          {first && <MapLink map={first} serverRef={serverRef} />}
          {more.length > 0 && <span className="muted"> +{more.length}</span>}
        </td>
      </tr>
      {detailed && (
        <tr className="session-details">
          <td colSpan={3 + (main ? 1 : 0) + stats.length}>
            <Unfold open={opened}>
              <div className="session-details-body">
                <section>
                  <h4>Time</h4>
                  <PlaytimeSplit seconds={session.seconds ?? undefined} />
                  {session.identity === "unvalidated" && <p className="muted">Steam had not validated who this was.</p>}
                </section>
                {session.played.length > 0 && (
                  <section>
                    <h4>{session.played.length === 1 ? "Map" : `${session.played.length} maps`}</h4>
                    <ol>
                      {session.played.map((map) => (
                        <li key={`${map.entity_type}:${map.target_name}`}>
                          <MapLink map={map} serverRef={serverRef} />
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
                          <dd>{formatTypedValue(session.stats[stat.stat_key].gained, stat.type)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {session.estimated && (
                    <p className="muted">
                      Worked out from the maps it overlapped: this session is from before sessions kept their own numbers.
                    </p>
                  )}
                </section>
              </div>
            </Unfold>
          </td>
        </tr>
      )}
    </>
  );
}

/** The Sessions tab: every visit, newest first, 25 a page, a line each. */
export function AllSessions({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [offset, setOffset] = useState(0);
  const [choosing, setChoosing] = useState(false);
  const page = useSessions(serverRef, targetName, 25, offset);
  const [chosen, setChosen] = useStored<string[] | null>(`pulsestats.session-stats.${serverRef}`, null);
  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;

  const { items, available, total, main_stat: mainKey } = page.data;
  const main = available.find((stat) => stat.stat_key === mainKey);
  // the main stat has a column of its own, and the time too: neither is one to choose
  const choices = available.filter((stat) => stat.stat_key !== mainKey);
  const moved = page.data.stats.filter((stat) => stat.stat_key !== mainKey && stat.type !== "duration");
  const headline = moved.filter((stat) => stat.is_headline);
  const stats =
    chosen === null
      ? (headline.length > 0 ? headline : moved).slice(0, DEFAULT_STATS)
      : chosen.flatMap((key) => choices.find((stat) => stat.stat_key === key) ?? []);

  const longest = Math.max(0, ...items.map((session) => session.seconds?.total ?? 0));
  const played = items.reduce((sum, session) => sum + (session.seconds?.total ?? 0), 0);
  return (
    <Card
      title={
        <span>
          Sessions{" "}
          <span className="muted sessions-summary">
            {total.toLocaleString()}
            {items.length > 0 && (
              <>
                {items.length < total ? ` · the ${items.length} here: ` : " · "}
                {formatDuration(played)} played · {formatDuration(Math.round(played / items.length))} on average
              </>
            )}
          </span>
        </span>
      }
      action={
        <button
          type="button"
          className="button ghost small"
          aria-expanded={choosing}
          onClick={() => setChoosing((was) => !was)}
        >
          {choosing ? "Done" : "Choose stats"}
        </button>
      }
      bodyClassName="flush"
    >
      <Unfold open={choosing}>
        <div className="session-choose">
          <span className="muted">The columns after {main?.display_name ?? "the time"}, for every player of this server. Kept in this browser.</span>
          <SearchMultiPicker
            ariaLabel="Add a stat to the sessions"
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
      {items.length === 0 ? (
        <Empty>No session yet.</Empty>
      ) : (
        <div className="table-wrap">
          <table className="table sessions-table">
            <thead>
              <tr>
                <th className="session-first">When</th>
                <th>Length</th>
                {main && <th className="numeric">{main.display_name}</th>}
                {stats.map((stat) => (
                  <th key={stat.stat_key} className="numeric session-stat">
                    {stat.display_name}
                  </th>
                ))}
                <th className="session-map">Map</th>
              </tr>
            </thead>
            <tbody>
              {items.map((session, index) => (
                <SessionLines
                  key={session.id}
                  session={session}
                  main={main}
                  stats={stats}
                  available={available}
                  longest={longest}
                  newDay={index === 0 || dayName(items[index - 1].connected_at) !== dayName(session.connected_at)}
                  serverRef={serverRef}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager total={total} limit={page.data.limit} offset={offset} onChange={setOffset} />
    </Card>
  );
}
