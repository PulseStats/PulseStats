/**
 * The pieces every award is drawn with, shared by the trophy wall and a player's profile.
 *
 * An award is a thing somebody won, so it reads as one wherever it appears: a trophy, a medal, a name, the
 * number that was ranked. A table of `Award | Rank | Value | Period | When` is the right shape for the full log
 * and the wrong one for "what has this player won" — a profile's handful of trophies in a five-column grid of
 * mostly repeated text is what made that section ugly.
 *
 * An award can now carry its own picture (`pulsestats_award_definitions.image`), and that changes what these
 * tiles are. Before, every trophy on a profile looked identical and was told apart by reading its label; with
 * a picture the wall and the profile are scannable, and `AwardMark` falls back to a medal glyph so an award
 * nobody has given a picture still looks deliberate rather than broken.
 */
import { Link } from "react-router-dom";

import type { Award, AwardWinner } from "../api/types";
import { formatAgo, formatValue, imageSource } from "./ui";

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
 * An award's own picture, or a trophy glyph when it has none.
 *
 * Most awards will never be given a picture, so "no picture" has to look intentional — the same reasoning as
 * `Thumb`'s initials and the sidebar's lettermark. A picture that fails to load falls back to the glyph too,
 * because a broken image icon on a trophy wall is worse than no image at all.
 */
export function AwardMark({
  src,
  name,
  size = "md",
}: {
  src: string | null;
  name: string;
  size?: "sm" | "md" | "lg";
}) {
  const href = imageSource(src);
  return (
    <span className={`award-mark ${size}`} title={name}>
      {href ? (
        <img
          src={href}
          alt=""
          onError={(event) => {
            // swap to the glyph in place: no state, so a list of fifty tiles costs no re-renders
            event.currentTarget.style.display = "none";
            const glyph = event.currentTarget.nextElementSibling as HTMLElement | null;
            if (glyph) glyph.style.display = "";
          }}
        />
      ) : null}
      <span className="award-mark-glyph" aria-hidden="true" style={href ? { display: "none" } : undefined}>
        🏆
      </span>
    </span>
  );
}

/**
 * One trophy, as a tile: the award's picture, what it is, the medal, and the value it was won with.
 *
 * Used for a player's own awards, where the winner is already known — which is why the name is not on it. The
 * period it came from is the link, since "which map was that" is the follow-up question.
 */
export function AwardTile({ award, serverRef }: { award: Award; serverRef: string }) {
  return (
    <article className={`award-tile rank-${award.rank <= 3 ? award.rank : "other"}`}>
      <AwardMark src={award.award_image} name={award.display_name} size="sm" />
      <div className="award-tile-body">
        <div className="award-tile-name truncate" title={award.description ?? award.display_name}>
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
      <div className="award-tile-end">
        <Medal rank={award.rank} />
        <span className="award-tile-value">{formatValue(award.value)}</span>
      </div>
    </article>
  );
}

/**
 * A player's trophies, newest first, as a grid of tiles.
 *
 * `limit` cuts it to the most recent few for an overview; the rest live behind the profile's own Awards tab.
 */
export function AwardGrid({ awards, serverRef, limit }: { awards: Award[]; serverRef: string; limit?: number }) {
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
 * The same trophies grouped by award, with how many times each was won.
 *
 * A profile's flat list is "every medal, newest first", which answers "what did they win lately". It does not
 * answer "what are they *good at*" — three best-infector firsts look the same as three different awards until
 * you read all six lines. Grouping says it at a glance, and the tally inside each group says how often.
 */
export function AwardsByKind({ awards, serverRef }: { awards: Award[]; serverRef: string }) {
  const groups = new Map<string, Award[]>();
  for (const award of awards) {
    const existing = groups.get(award.award_key);
    if (existing) existing.push(award);
    else groups.set(award.award_key, [award]);
  }
  // the most-won award first, then alphabetically: "what they are known for" leads
  const ordered = [...groups.entries()].sort(
    (left, right) => right[1].length - left[1].length || left[1][0].display_name.localeCompare(right[1][0].display_name),
  );

  return (
    <div className="award-kinds">
      {ordered.map(([key, won]) => {
        const best = won.reduce((lowest, award) => (award.rank < lowest.rank ? award : lowest), won[0]);
        return (
          <article key={key} className="award-kind">
            <AwardMark src={best.award_image} name={best.display_name} size="md" />
            <div className="award-kind-body">
              <div className="award-kind-name truncate" title={best.description ?? best.display_name}>
                {best.display_name}
              </div>
              <div className="muted award-kind-meta">
                won {won.length.toLocaleString()}× · best <Medal rank={best.rank} />
                {" · last "}
                {won[0].period_id ? (
                  <Link to={`/servers/${serverRef}/periods/${won[0].period_id}`}>
                    {formatAgo(won[0].period_ended_at)}
                  </Link>
                ) : (
                  formatAgo(won[0].period_ended_at)
                )}
              </div>
            </div>
            {/* one medal per win, newest first: the shape of somebody's record in a single line */}
            <ul className="award-kind-medals">
              {won.slice(0, 8).map((award, index) => (
                <li key={`${award.period_id ?? index}`} title={`${formatValue(award.value)} · ${formatAgo(award.period_ended_at)}`}>
                  <Medal rank={award.rank} />
                </li>
              ))}
              {won.length > 8 && <li className="muted award-kind-more">+{won.length - 8}</li>}
            </ul>
          </article>
        );
      })}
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

/**
 * The winners of one past period, as a single compact line: the map it was on, then the podium.
 *
 * This is what makes the trophy wall worth scrolling. "Who holds it" says nothing about whether the same name
 * keeps winning, which is the thing anyone actually reads an award for; a handful of these under the current
 * holder says it without a chart and without another request.
 */
export function AwardPastLine({
  scope,
  endedAt,
  winners,
  periodId,
  serverRef,
  href,
}: {
  scope: string | null;
  endedAt: string | null;
  winners: AwardWinner[];
  periodId: number | null;
  serverRef: string;
  href: (winner: AwardWinner) => string | null;
}) {
  return (
    <li className="award-past">
      <span className="award-past-when muted truncate" title={endedAt ?? undefined}>
        {periodId ? (
          <Link to={`/servers/${serverRef}/periods/${periodId}`}>{scope ?? formatAgo(endedAt)}</Link>
        ) : (
          (scope ?? formatAgo(endedAt))
        )}
      </span>
      <span className="award-past-winners">
        {winners.slice(0, 3).map((winner) => {
          const target = href(winner);
          return (
            <span key={winner.rank} className="award-past-winner">
              <Medal rank={winner.rank} />
              {target ? (
                <Link to={target} className="truncate">
                  {winner.name ?? winner.target_name}
                </Link>
              ) : (
                <span className="truncate">{winner.name ?? "—"}</span>
              )}
            </span>
          );
        })}
      </span>
    </li>
  );
}
