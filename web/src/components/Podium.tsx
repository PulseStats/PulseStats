/**
 * The top three as a podium: second, first, third side by side, the first standing tallest - the Players page's
 * ranking, an award's winners, the medal table's leaders, a running period's would-be winners. One to three
 * places: a podium with only a winner is still that winner's moment, not an empty stage.
 *
 * Each place is the entity's picture, its name (a link to its page), what put it there and, optionally, a line
 * under it (a player's badge). The place is said by its position, its medal and its label - colour is never the
 * only channel.
 */
import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ImageFit } from "../api/types";
import { Medal } from "./Awards";
import { Thumb } from "./ui";

export interface PodiumEntry {
  key: string;
  /** 1, 2 or 3. */
  place: number;
  name: string;
  image: string | null;
  href: string | null;
  /** Players are round, everything else keeps its own shape. */
  rounded?: boolean;
  fit?: ImageFit;
  /** What put them there: "9 kills". */
  value: ReactNode;
  /** A line under the value: a player's badge, "won 3×". */
  extra?: ReactNode;
}

export default function Podium({
  entries,
  label,
  compact = false,
  className = "",
}: {
  entries: PodiumEntry[];
  label: string;
  /** Smaller pictures and padding: a podium inside a card rather than across the page. */
  compact?: boolean;
  className?: string;
}) {
  const byPlace = new Map(entries.filter((entry) => entry.place >= 1 && entry.place <= 3).map((entry) => [entry.place, entry]));
  const shown = [byPlace.get(2), byPlace.get(1), byPlace.get(3)].filter(Boolean) as PodiumEntry[];
  if (shown.length === 0) return null;
  return (
    <ol
      className={`podium${compact ? " compact" : ""}${className ? ` ${className}` : ""}`}
      aria-label={label}
      style={{ "--places": shown.length } as CSSProperties}
    >
      {shown.map((entry) => (
        <li key={entry.key} className={`podium-place place-${entry.place}`}>
          <span className="podium-rank">
            <Medal rank={entry.place} />
          </span>
          <Thumb src={entry.image} name={entry.name} size={compact ? "md" : "lg"} rounded={entry.rounded} fit={entry.fit} />
          {entry.href ? (
            <Link className="podium-name truncate" to={entry.href} title={entry.name}>
              {entry.name}
            </Link>
          ) : (
            <span className="podium-name truncate">{entry.name}</span>
          )}
          <span className="podium-score">{entry.value}</span>
          {entry.extra && <span className="podium-extra">{entry.extra}</span>}
        </li>
      ))}
    </ol>
  );
}
