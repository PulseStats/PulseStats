/**
 * A player's visits.
 *
 * The Overview has the last few, a line each: when, how long, and what it did to the stat the server ranks by
 * (RecentSessions). The Sessions tab has all of them (AllSessions), in the table the Daily tab has too (GainsTable).
 */
import { useState } from "react";

import { serverPath } from "../api/client";
import { useApi } from "../hooks/useApi";
import GainsTable, { Change, dayName, type GainLine, type GainStat, type PlayedMap } from "./GainsTable";
import PlaytimeSplit from "./PlaytimeSplit";
import { Card, Empty, ErrorBox, LiveDuration, OnlineDot, Pager, Spinner, formatDate } from "./ui";

interface SessionItem {
  id: number;
  connected_at: string | null;
  disconnected_at: string | null;
  state: string;
  seconds: Record<string, number> | null;
  identity?: string;
  estimated: boolean;
  /** the maps it was played on, in order */
  played: PlayedMap[];
  stats: Record<string, { gained: number; total: number | null }>;
}

interface SessionsPayload {
  items: SessionItem[];
  total: number;
  limit: number;
  offset: number;
  /** what moved in a session of this page, and every stat that can be chosen */
  stats: GainStat[];
  available: GainStat[];
  totals: Record<string, number>;
  /** the stat the server ranks its players by */
  main_stat: string | null;
}

function useSessions(serverRef: string, targetName: string, limit: number, offset: number) {
  return useApi<SessionsPayload>(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/sessions`), {
    limit,
    offset,
  });
}

function clock(iso: string | null): string {
  return iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "";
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

/** The Sessions tab: every visit, newest first, 25 a page, a line each. */
export function AllSessions({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [offset, setOffset] = useState(0);
  const page = useSessions(serverRef, targetName, 25, offset);
  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;

  const { items, available, stats, total, main_stat: mainKey } = page.data;
  return (
    <GainsTable
      title="Sessions"
      what="session"
      serverRef={serverRef}
      total={total}
      moved={stats}
      available={available}
      mainKey={mainKey}
      storageKey={`pulsestats.session-stats.${serverRef}`}
      timeLabel="Length"
      whose="every player"
      empty="No session yet."
      lines={items.map((session, index): GainLine => {
        const live = session.disconnected_at === null;
        return {
          key: session.id,
          day: dayName(session.connected_at, "short"),
          sameDay: index > 0 && dayName(items[index - 1].connected_at) === dayName(session.connected_at),
          clock: (
            <>
              {clock(session.connected_at)} – {live ? <span className="session-now">now</span> : clock(session.disconnected_at)}
            </>
          ),
          live,
          seconds: session.seconds?.total ?? 0,
          split: session.seconds,
          gained: session.stats,
          played: session.played,
          time: (
            <>
              <PlaytimeSplit seconds={session.seconds ?? undefined} />
              {session.identity === "unvalidated" && <p className="muted">Steam had not validated who this was.</p>}
            </>
          ),
          note:
            session.estimated &&
            "Worked out from the maps it overlapped: this session is from before sessions kept their own numbers.",
        };
      })}
      footer={<Pager total={total} limit={page.data.limit} offset={offset} onChange={setOffset} />}
    />
  );
}
