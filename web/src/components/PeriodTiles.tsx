/**
 * The maps that were played, as pictures: when, for how long and with how many. What a day is made of, on its own page
 * and on the Periods page.
 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { Period } from "../api/types";
import { LiveDuration, SoftImage, formatDuration } from "./ui";

export const clock = (when: string) =>
  new Date(when).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

/** How long it was on: what it says once it is over, until now before that. */
export const secondsOf = (one: Pick<Period, "duration_seconds" | "started_at">) =>
  one.duration_seconds ?? Math.max(0, (Date.now() - Date.parse(one.started_at)) / 1000);

export function PeriodTiles({
  periods,
  serverRef,
  nameOf = (one) => one.scope?.name ?? one.scope_target_name ?? one.display_name,
}: {
  periods: Period[];
  serverRef: string;
  nameOf?: (one: Period) => ReactNode;
}) {
  return (
    <ol className="play-tiles">
      {periods.map((one) => (
        <li key={one.id}>
          <Link className={one.is_open ? "play-tile live" : "play-tile"} to={`/servers/${serverRef}/periods/${one.id}`}>
            <SoftImage src={one.scope?.image} />
            <span className="play-tile-text">
              <strong className="truncate">{nameOf(one)}</strong>
              <span>
                {one.is_open ? "Live now" : clock(one.started_at)}
                <span>{one.is_open ? <LiveDuration seconds={secondsOf(one)} live withSeconds={false} /> : formatDuration(secondsOf(one))}</span>
                {one.players_count > 0 && (
                  <span>
                    {one.players_count} {one.players_count === 1 ? "player" : "players"}
                  </span>
                )}
              </span>
            </span>
          </Link>
        </li>
      ))}
    </ol>
  );
}
