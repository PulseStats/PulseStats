/**
 * What happens on the server while its overview is open, popped up in the corner: a kill, a map change, a boss
 * taken down, a player who joined. Everything the Activity tab tells, unless the pack names fewer (`activity_notify`), and a bell beside the page's
 * tabs turns them off for this visitor, on every server, until they turn it on again.
 */
import { useEffect, useRef } from "react";

import { serverPath } from "../api/client";
import type { ActivityItem, ActivityPage } from "../api/types";
import { useApi, useStored } from "../hooks/useApi";
import { ACTIVITY_ICONS, Parts } from "./ActivityLog";
import { IconBell, IconBellOff, IconPulse } from "./icons";
import { useToast } from "./ui";

/** What is older than this when the page hears of it (a tab left in the background) is no news. */
const NEWS_MS = 60_000;
/** A busy moment is a few things of it, not a wall of them (and no more than the toasts keep). */
const AT_ONCE = 4;

/** The ones to show: the newest of each kind first, so that twenty kills do not hide the map that changed. */
function pick(news: ActivityItem[]): ActivityItem[] {
  const kinds = new Set<string>();
  const first = news.filter((item) => !kinds.has(item.event) && kinds.add(item.event));
  const chosen = [...first, ...news.filter((item) => !first.includes(item))].slice(0, AT_ONCE);
  return chosen.sort((a, b) => a.id - b.id);
}

export default function ActivityNotifications({ serverRef }: { serverRef: string }) {
  const [on, setOn] = useStored("pulsestats-activity-notifications", true);
  const log = useApi<ActivityPage>(
    serverPath(serverRef, "/activity-log"),
    { notify: true, limit: 50 },
    // off: asked once, for whether there is anything to turn on
    { refreshMs: on ? 10_000 : undefined },
  );
  const toast = useToast();
  /** The newest one this page knows of: what was there when it opened is not news either. */
  const last = useRef<{ server: string; id: number } | null>(null);

  useEffect(() => {
    if (!log.data) return;
    const newest = Math.max(0, ...log.data.items.map((item) => item.id));
    const known = last.current?.server === serverRef ? last.current.id : null;
    last.current = { server: serverRef, id: Math.max(newest, known ?? 0) };
    if (known === null || !on) return;
    const news = log.data.items.filter((item) => item.id > known && Date.now() - new Date(item.at).getTime() < NEWS_MS);
    for (const item of pick(news)) {
      const icon = log.data.group_tabs.find((tab) => tab.group === item.group)?.icon ?? item.group;
      toast.activity(<Parts parts={item.parts} serverRef={serverRef} />, ACTIVITY_ICONS[icon] ?? IconPulse);
    }
  }, [log.data]);

  if (!log.data?.notifies) return null;
  return (
    <button
      type="button"
      className="button ghost small activity-bell"
      aria-pressed={on}
      title={on ? "Stop telling me what happens on the server" : "Tell me what happens on the server while I am here"}
      onClick={() => setOn(!on)}
    >
      {on ? <IconBell /> : <IconBellOff />} Notifications {on ? "on" : "off"}
    </button>
  );
}
