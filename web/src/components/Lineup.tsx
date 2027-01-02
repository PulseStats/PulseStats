/**
 * The best standing in a line, the first in the middle and above the others: who won a period, an award, the most
 * medals. They step up last to first, and the first is crowned (styles.css, "how the period pages move").
 *
 * The same answer as a Podium, drawn as people rather than as cards: for a scene, or for one award of many.
 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ImageFit } from "../api/types";
import { Medal } from "./Awards";
import { Thumb } from "./ui";

export interface LineupEntry {
  key: string;
  /** 1, 2 or 3; two of them can share one. */
  place: number;
  name: string;
  image: string | null;
  href: string | null;
  rounded?: boolean;
  fit?: ImageFit;
  value: ReactNode;
}

export default function Lineup({
  entries,
  label,
  small = false,
}: {
  /** The best first. */
  entries: LineupEntry[];
  label: string;
  /** In a card, beside others. */
  small?: boolean;
}) {
  const best = entries.slice(0, 3);
  if (best.length === 0) return null;
  return (
    <ol className={small ? "match-winners small" : "match-winners"} aria-label={label}>
      {[1, 0, 2]
        .filter((index) => index < best.length)
        .map((index) => {
          const one = best[index];
          return (
            <li key={one.key} className={`place-${index + 1}`}>
              <span className="match-face">
                <Thumb src={one.image} name={one.name} size={small ? "md" : "lg"} rounded={one.rounded} fit={one.fit} />
                <Medal rank={one.place} />
              </span>
              {one.href ? (
                <Link className="truncate" to={one.href} title={one.name}>
                  {one.name}
                </Link>
              ) : (
                <span className="truncate">{one.name}</span>
              )}
              <span className="match-score">{one.value}</span>
            </li>
          );
        })}
    </ol>
  );
}

const PAPERS = Array.from({ length: 36 }, (_, index) => index);

/** Paper falling once over a scene that opens: somebody just won. Nothing of it with reduced motion. */
export function Confetti() {
  return (
    <span className="confetti" aria-hidden="true">
      {PAPERS.map((index) => (
        <i key={index} />
      ))}
    </span>
  );
}
