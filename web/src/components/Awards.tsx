/**
 * The pieces every award is drawn with, shared by the trophy wall and a player's profile.
 *
 * An award is a thing somebody won, so it reads as one wherever it appears: a medal, a name, the number that
 * was ranked. A table of `Award | Rank | Value | Period | When` is the right shape for the full log and the
 * wrong one for "what has this player won" — a profile's handful of trophies in a five-column grid of mostly
 * repeated text is what made that section ugly.
 */
import { Link } from "react-router-dom";

import type { Award } from "../api/types";
import { formatAgo, formatValue } from "./ui";

/** Gold, silver, bronze — then nothing: fourth place is a rank, not a medal. */
const MEDALS: Record<number, { label: string; className: string }> = {
  1: { label: "1st", className: "gold" },
  2: { label: "2nd", className: "silver" },
  3: { label: "3rd", className: "bronze" },
};

/**
 * The rank as a medal where there is one, and as a plain number past third.
 *
 * The winner wears a crown and the runners-up a numbered medallion, so the rank is legible from the shape and
 * from the digit inside it — the metal colour is the third channel, never the only one.
 */
export function Medal({ rank }: { rank: number }) {
  const medal = MEDALS[rank];
  if (!medal) return <span className="muted rank-plain">#{rank}</span>;
  return (
    <span className={`medal ${medal.className}`} title={`${medal.label} place`}>
      <span aria-hidden="true">{rank === 1 ? "♛" : rank}</span>
      <span className="visually-hidden">{medal.label} place</span>
    </span>
  );
}

/**
 * One trophy, as a tile: the medal, what it is, and the value it was won with.
 *
 * Used for a player's own awards, where the winner is already known — which is why the name is not on it. The
 * period it came from is the link, since "which map was that" is the follow-up question.
 */
export function AwardTile({ award, serverRef }: { award: Award; serverRef: string }) {
  return (
    <article className={`award-tile rank-${award.rank <= 3 ? award.rank : "other"}`}>
      <Medal rank={award.rank} />
      <div className="award-tile-body">
        <div className="award-tile-name truncate" title={award.display_name}>
          {award.display_name}
        </div>
        <div className="muted award-tile-meta">
          {award.period_id ? (
            <Link to={`/servers/${serverRef}/periods/${award.period_id}`}>
              {award.period_scope_target_name ?? award.period_kind ?? "period"}
            </Link>
          ) : (
            (award.period_scope_target_name ?? award.period_kind ?? "—")
          )}
          {" · "}
          {formatAgo(award.period_ended_at)}
        </div>
      </div>
      <div className="award-tile-value">{formatValue(award.value)}</div>
    </article>
  );
}

/**
 * A player's trophies, newest first, as a grid of tiles.
 *
 * `limit` cuts it to the most recent few for an overview; the rest live behind the profile's own Awards tab.
 */
export function AwardGrid({
  awards,
  serverRef,
  limit,
}: {
  awards: Award[];
  serverRef: string;
  limit?: number;
}) {
  const shown = limit ? awards.slice(0, limit) : awards;
  return (
    <div className="award-grid">
      {shown.map((award, index) => (
        <AwardTile key={`${award.award_key}-${award.period_id ?? index}`} award={award} serverRef={serverRef} />
      ))}
    </div>
  );
}

/**
 * How many of each medal a player holds: three numbers that say more about somebody than a list of thirty rows.
 * A rank past third is counted, never shown as a fourth medal.
 */
export function MedalTally({ awards, total }: { awards: Award[]; total?: number }) {
  const counts = [1, 2, 3].map((rank) => ({ rank, count: awards.filter((award) => award.rank === rank).length }));
  const others = awards.filter((award) => award.rank > 3).length;
  if (awards.length === 0) return null;
  return (
    <div className="medal-tally">
      {counts.map(({ rank, count }) => (
        <span key={rank} className="medal-tally-entry" title={`${count} × ${MEDALS[rank].label} place`}>
          <Medal rank={rank} />
          <strong>{count}</strong>
        </span>
      ))}
      {others > 0 && (
        <span className="medal-tally-entry muted" title={`${others} placed lower`}>
          +{others}
        </span>
      )}
      {total !== undefined && total > awards.length && (
        <span className="muted medal-tally-note">of {total.toLocaleString()} in total</span>
      )}
    </div>
  );
}
