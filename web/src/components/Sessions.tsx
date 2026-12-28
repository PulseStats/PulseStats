/**
 * A player's visits, one card each: when, how long and how that time was spent, what they played, and what they gained
 * in the stats the reader chose. The rest of what a visit moved opens under it.
 *
 * Which stats lead a card is the reader's own choice, kept in this browser per server: a page of every stat a pack
 * has was a table nobody could read across. Until they choose, it is the stats the server ranks by.
 *
 * The Overview shows the last few (RecentSessions) and links to the Sessions tab, which has all of them (AllSessions).
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi, useStored } from "../hooks/useApi";
import { GainCell } from "./DailyStats";
import PlaytimeSplit from "./PlaytimeSplit";
import { SearchMultiPicker } from "./SearchPicker";
import { Badge, Card, Empty, ErrorBox, LiveDuration, Pager, Spinner, Stat, formatDate, formatDuration, formatTypedValue } from "./ui";

interface SessionStat {
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  /** a stat the server ranks by, and not one of a kind per weapon: what a card shows by default */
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
}

/** How many stats lead a card until the reader chooses, and how many maps it names. */
const DEFAULT_STATS = 6;
const SHOWN_MAPS = 4;

function useSessions(serverRef: string, targetName: string, limit: number, offset: number) {
  return useApi<SessionsPayload>(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/sessions`), {
    limit,
    offset,
  });
}

/** The stats that lead every card: the reader's, or the ranked ones that moved (its times are the card's own). */
function useSessionStats(serverRef: string, data: SessionsPayload | null | undefined) {
  const [chosen, setChosen] = useStored<string[] | null>(`pulsestats.session-stats.${serverRef}`, null);
  const available = data?.available ?? [];
  const moved = (data?.stats ?? []).filter((stat) => stat.type !== "duration");
  const headline = moved.filter((stat) => stat.is_headline);
  const defaults = (headline.length > 0 ? headline : moved)
    .sort((left, right) => Number(right.is_main) - Number(left.is_main))
    .slice(0, DEFAULT_STATS);
  // one chosen on another version of the pack may be gone
  const picked = (chosen ?? [])
    .map((key) => available.find((stat) => stat.stat_key === key))
    .filter((stat): stat is SessionStat => stat !== undefined);
  return { stats: chosen === null ? defaults : picked, isDefault: chosen === null, setChosen, available };
}

function clock(iso: string | null): string {
  return iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "";
}

function dayOf(iso: string | null): string {
  return iso
    ? new Date(iso).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" })
    : "";
}

function SessionCard({
  session,
  stats,
  all,
  serverRef,
  compact = false,
}: {
  session: SessionItem;
  stats: SessionStat[];
  /** every stat, to name what else it moved */
  all: SessionStat[];
  serverRef: string;
  compact?: boolean;
}) {
  const open = session.disconnected_at === null;
  const others = all.filter(
    (stat) => session.stats[stat.stat_key] && !stats.some((one) => one.stat_key === stat.stat_key),
  );
  const maps = session.played.slice(0, SHOWN_MAPS);
  const moved = Object.keys(session.stats).length > 0;
  return (
    <li className={open ? "session-card live" : "session-card"}>
      <div className="session-when" title={open ? undefined : `Left ${formatDate(session.disconnected_at)}`}>
        <strong>{dayOf(session.connected_at)}</strong>
        <span className="muted">
          {clock(session.connected_at)} – {open ? "now" : clock(session.disconnected_at)}
        </span>
        {open && <Badge tone="online">playing now</Badge>}
        {session.identity === "unvalidated" && <Badge tone="warn">not validated</Badge>}
      </div>
      <div className="session-time">
        <strong className="session-length">
          <LiveDuration seconds={session.seconds?.total} live={open} />
        </strong>
        {compact ? (
          <span className="muted">
            <LiveDuration seconds={session.seconds?.active} live={open && session.state === "active"} /> playing
          </span>
        ) : (
          <PlaytimeSplit seconds={session.seconds ?? undefined} />
        )}
      </div>
      <div className="session-did">
        {moved && stats.length > 0 ? (
          <dl className="session-stats">
            {stats.map((stat) => (
              <div key={stat.stat_key}>
                <dt>{stat.display_name}</dt>
                <dd>
                  <GainCell
                    entry={session.stats[stat.stat_key] && { ...session.stats[stat.stat_key], total: null }}
                    type={stat.type}
                  />
                </dd>
              </div>
            ))}
          </dl>
        ) : (
          !moved && <span className="muted">Nothing counted in this session.</span>
        )}
        {maps.length > 0 && (
          <span className="session-maps">
            <span className="muted">Played</span>
            {maps.map((map) => (
              <Link
                key={`${map.entity_type}:${map.target_name}`}
                to={`/servers/${serverRef}/types/${encodeURIComponent(map.entity_type)}/${encodeURIComponent(map.target_name)}`}
              >
                {map.name}
              </Link>
            ))}
            {session.played.length > maps.length && (
              <span className="muted" title={session.played.slice(maps.length).map((map) => map.name).join(", ")}>
                and {session.played.length - maps.length} more
              </span>
            )}
          </span>
        )}
        {!compact && others.length > 0 && (
          <details className="session-more">
            <summary>
              {others.length} more {others.length === 1 ? "stat" : "stats"}
            </summary>
            <dl className="session-stats">
              {others.map((stat) => (
                <div key={stat.stat_key}>
                  <dt>{stat.display_name}</dt>
                  <dd>
                    <GainCell entry={session.stats[stat.stat_key]} type={stat.type} />
                  </dd>
                </div>
              ))}
            </dl>
          </details>
        )}
        {session.estimated && moved && (
          <span className="muted session-note">
            ≈ from the maps it overlapped: it ended before sessions kept their own gains
          </span>
        )}
      </div>
    </li>
  );
}

/** The Overview's card: the last few visits, and the way to all of them. */
export function RecentSessions({
  serverRef,
  targetName,
  onViewAll,
}: {
  serverRef: string;
  targetName: string;
  onViewAll: () => void;
}) {
  const page = useSessions(serverRef, targetName, 5, 0);
  const { stats } = useSessionStats(serverRef, page.data);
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
        <ul className="session-list compact">
          {page.data.items.map((session) => (
            <SessionCard
              key={session.id}
              session={session}
              stats={stats}
              all={page.data!.available}
              serverRef={serverRef}
              compact
            />
          ))}
        </ul>
      )}
    </Card>
  );
}

/** The Sessions tab: every visit, newest first, 25 a page, under what the page of them came to. */
export function AllSessions({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [offset, setOffset] = useState(0);
  const [choosing, setChoosing] = useState(false);
  const page = useSessions(serverRef, targetName, 25, offset);
  const { stats, isDefault, setChosen, available } = useSessionStats(serverRef, page.data);
  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;
  const rows = page.data.items;
  const sum = (part: string) => rows.reduce((total, session) => total + (session.seconds?.[part] ?? 0), 0);
  const played = sum("total");
  const longest = Math.max(0, ...rows.map((session) => session.seconds?.total ?? 0));
  const every = rows.length === page.data.total;
  return (
    <div className="stack">
      {rows.length > 0 && (
        <div className="stats-row">
          <Stat
            label="Sessions"
            value={page.data.total.toLocaleString()}
            hint={every ? undefined : `the figures here are of the ${rows.length} on this page`}
          />
          <Stat label="Time played" value={formatDuration(played)} hint={`${formatDuration(sum("active"))} of it playing`} />
          <Stat
            label="Average session"
            value={formatDuration(Math.round(played / rows.length))}
            hint={`the longest ${formatDuration(longest)}`}
          />
          {stats.map((stat) => {
            const total = page.data!.totals[stat.stat_key] ?? 0;
            return (
              <Stat
                key={stat.stat_key}
                label={stat.display_name}
                value={formatTypedValue(total, stat.type)}
                hint={`${formatTypedValue(Math.round((10 * total) / rows.length) / 10, stat.type)} a session`}
              />
            );
          })}
        </div>
      )}
      <Card
        title="Session by session"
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
        {choosing && (
          <div className="session-choose">
            <span className="muted">What every session shows, on every player of this server. Kept in this browser.</span>
            <SearchMultiPicker
              ariaLabel="Add a stat to the sessions"
              placeholder="Add a stat…"
              options={available.map((stat) => ({ value: stat.stat_key, label: stat.display_name }))}
              values={stats.map((stat) => stat.stat_key)}
              onChange={setChosen}
            />
            {!isDefault && (
              <button type="button" className="button quiet small" onClick={() => setChosen(null)}>
                Back to the default
              </button>
            )}
          </div>
        )}
        {rows.length === 0 ? (
          <Empty>No session yet.</Empty>
        ) : (
          <ul className="session-list">
            {rows.map((session) => (
              <SessionCard key={session.id} session={session} stats={stats} all={available} serverRef={serverRef} />
            ))}
          </ul>
        )}
        <Pager total={page.data.total} limit={page.data.limit} offset={offset} onChange={setOffset} />
      </Card>
    </div>
  );
}
