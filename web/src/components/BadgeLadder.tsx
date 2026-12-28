/**
 * One ladder of badges: every badge in its order, its emblem, what it takes and how many players wear it, each a link to
 * its page - so a visitor sees at a glance what there is to climb, and where everybody stands. The Badges page draws one
 * per ladder (pages/BadgesPage.tsx), and so does a server's overview (its "ladder" section, shown unless the server's
 * ShowBadgesOnOverview is off): both read GET .../badge-ladders.
 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { BadgeLadderDetail, BadgeLadders } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconLadder } from "./icons";
import { Card, formatTypedValue, imageSource } from "./ui";

type Stats = BadgeLadders["stats"];

/** "Everyone", "1,500 skill", "10h active play time": what one badge takes. */
function requirement(badge: BadgeLadderDetail["badges"][number], stats: Stats): string {
  if (badge.needed <= 0) return "Everyone";
  const stat = stats.find((one) => one.stat_key === badge.stat);
  return `${formatTypedValue(badge.needed, stat?.type ?? "int")} ${(stat?.display_name ?? badge.stat).toLowerCase()}`;
}

export default function BadgeLadder({
  serverRef,
  ladder,
  stats,
  actions,
}: {
  serverRef: string;
  ladder: BadgeLadderDetail;
  /** the players' stats by name, for what a badge takes */
  stats: Stats;
  /** what the Badges page adds beside the link: edit, delete */
  actions?: ReactNode;
}) {
  const badges = ladder.badges;
  if (badges.length === 0 && !actions) return null;
  const wearers = badges.reduce((sum, badge) => sum + badge.players, 0);
  const decides = ladder.stat_name ? `their ${ladder.stat_name.toLowerCase()}` : "what they have reached";
  return (
    <Card
      title={
        <span className="row">
          <IconLadder /> {ladder.display_name}
        </span>
      }
      action={
        <div className="row">
          <Link className="button ghost small" to={`/servers/${serverRef}/types/${encodeURIComponent(ladder.code)}`}>
            Who wears them
          </Link>
          {actions}
        </div>
      }
    >
      <p className="muted flush ladder-intro">
        {badges.length === 0 ? (
          "No badge on it yet."
        ) : (
          <>
            {badges.length === 1
              ? `One badge to earn, ${badges[0].name}.`
              : `${badges.length} badges to climb, from ${badges[0].name} to ${badges[badges.length - 1].name}.`}{" "}
            Which one a player wears goes by {decides}
            {wearers ? `, and ${wearers.toLocaleString()} ${wearers === 1 ? "player wears" : "players wear"} one here` : ""}.
          </>
        )}
      </p>
      <ol className="badge-ladder">
        {badges.map((badge) => (
          <li key={badge.target_name}>
            <Link
              className="badge-step"
              to={`/servers/${serverRef}/types/${encodeURIComponent(ladder.code)}/${encodeURIComponent(badge.target_name)}`}
            >
              {badge.image ? <img src={imageSource(badge.image)} alt="" /> : <span className="badge-step-blank" />}
              <span className="badge-step-name">{badge.name}</span>
              <span className="badge-step-need">{requirement(badge, stats)}</span>
              <span className="badge-step-count">
                {badge.players.toLocaleString()} {badge.players === 1 ? "player" : "players"}
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}

/** The overview's section: every ladder of the server; nothing at all while there is none to show. */
export function OverviewLadders({ serverRef }: { serverRef: string }) {
  const ladders = useApi<BadgeLadders>(serverPath(serverRef, "/badge-ladders"));
  const shown = (ladders.data?.items ?? []).filter((ladder) => ladder.badges.length > 0);
  if (ladders.error || shown.length === 0) return null;
  return (
    <div className="stack">
      {shown.map((ladder) => (
        <BadgeLadder key={ladder.code} serverRef={serverRef} ladder={ladder} stats={ladders.data!.stats} />
      ))}
    </div>
  );
}
