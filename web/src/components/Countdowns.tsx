/**
 * Countdowns, as a reader sees them (#232).
 *
 * A countdown is the one thing on the panel that is wrong the instant it is drawn: the API answers with the
 * seconds as of *that* moment, and a page left open goes stale by exactly how long it was open. So the clock
 * ticks locally from the moment the payload arrived — the same trick `LiveDuration` plays for playtime — and a
 * fresh payload resets it to the server's own count rather than letting the browser's arithmetic drift.
 *
 * The digits are deliberately not `formatDuration`: "3d 4h" is right for "how long did they play", and wrong
 * for "how long until the reset", where the seconds moving is what makes a countdown read as one.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { Countdown } from "../api/types";
import { Badge, Thumb, formatDate } from "./ui";

/** How many seconds are actually left, ticked down from when the payload arrived. */
function useTicking(seconds: number | null | undefined, live: boolean): number | null {
  const base = seconds ?? null;
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    setElapsed(0);
    if (!live || base === null) return;
    const from = Date.now();
    const timer = window.setInterval(() => setElapsed(Math.floor((Date.now() - from) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [live, base]);

  return base === null ? null : base - elapsed;
}

/**
 * A duration as a countdown reads it: the largest unit that is not zero, and every smaller one after it.
 *
 * Days drop the seconds (a figure four places long whose last digit twitches is noise, not information) and
 * everything under a day keeps them, because that is the range where a reader is actually watching the clock.
 */
export function countdownParts(seconds: number): { value: number; unit: string }[] {
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  if (days)
    return [
      { value: days, unit: "d" },
      { value: hours, unit: "h" },
      { value: minutes, unit: "m" },
    ];
  if (hours)
    return [
      { value: hours, unit: "h" },
      { value: minutes, unit: "m" },
      { value: rest, unit: "s" },
    ];
  if (minutes)
    return [
      { value: minutes, unit: "m" },
      { value: rest, unit: "s" },
    ];
  return [{ value: rest, unit: "s" }];
}

/** The clock itself: the digits and nothing else, so a card and a table row can both use it. */
export function CountdownClock({ countdown }: { countdown: Countdown }) {
  const counting = countdown.state === "counting";
  const left = useTicking(countdown.seconds_left, counting || countdown.state === "open");

  if (countdown.state === "unknown") return <span className="muted">Nothing to count</span>;
  if (countdown.state === "due") return <span className="countdown-now">Due now</span>;
  if (countdown.state === "open") {
    // a period that ends on a game event: count UP from its start, because nobody can time its end
    const since = left === null ? null : -left;
    return (
      <span className="countdown-digits up">
        {since === null
          ? "—"
          : countdownParts(since).map((part) => (
              <span key={part.unit} className="countdown-part">
                {part.value}
                <small>{part.unit}</small>
              </span>
            ))}
        <small className="countdown-since"> in</small>
      </span>
    );
  }
  if (left === null || left <= 0) {
    // "ended", or a clock that ran out while the page was open: the next poll turns it into whatever it became
    return <span className="countdown-digits over">0s</span>;
  }
  return (
    <span className="countdown-digits">
      {countdownParts(left).map((part) => (
        <span key={part.unit} className="countdown-part">
          {part.value}
          <small>{part.unit}</small>
        </span>
      ))}
    </span>
  );
}

/** What this countdown is reading, in words: the operator's own sentence, or the source as a fallback. */
export function countdownSubtitle(countdown: Countdown): string {
  if (countdown.description) return countdown.description;
  if (countdown.source === "schedule") {
    return countdown.source_name ? `The next run of "${countdown.source_name}"` : "A schedule that is gone";
  }
  if (countdown.source === "period") {
    return countdown.source_name ? `The end of the current ${countdown.source_name}` : "A period that is gone";
  }
  if (countdown.repeat_hours) {
    const hours = countdown.repeat_hours;
    return hours % 24 === 0 ? `Every ${hours / 24} day(s)` : `Every ${hours} hour(s)`;
  }
  return countdown.ends_at ? formatDate(countdown.ends_at) : "No date set";
}

/**
 * One countdown as a card: the title, the clock, what it is reading, and the entity it is about.
 *
 * The entity is a link because it is the answer to "what map is that": a countdown that says "Friday: map vote
 * night" and cannot tell you which map is a poster, not a panel.
 */
export function CountdownCard({ countdown, serverRef }: { countdown: Countdown; serverRef: string }) {
  const target = countdown.target;
  return (
    <article className={`countdown-card state-${countdown.state}`}>
      <header>
        <h3 className="truncate" title={countdown.title}>
          {countdown.title}
        </h3>
        {countdown.state === "ended" && <Badge tone="warn">over</Badge>}
      </header>
      <CountdownClock countdown={countdown} />
      <p className="countdown-sub">{countdownSubtitle(countdown)}</p>
      {countdown.state === "counting" && countdown.ends_at && (
        <p className="muted countdown-when">{formatDate(countdown.ends_at)}</p>
      )}
      {target && (
        <Link
          className="countdown-target"
          to={`/servers/${serverRef}/types/${target.type}/${encodeURIComponent(target.target_name)}`}
        >
          <Thumb src={target.image} name={target.name} size="sm" fit={target.image_fit} />
          <span className="truncate">
            <span className="countdown-target-name">{target.name}</span>
            <span className="muted"> {target.type_display_name}</span>
          </span>
        </Link>
      )}
    </article>
  );
}

/**
 * The row of countdowns on a server's overview.
 *
 * Nothing is drawn when a server has none to show, deliberately: a card saying "no countdowns" on every one of
 * them is a permanent reminder of a feature nobody asked that server to use.
 */
export function CountdownRow({ items, serverRef }: { items: Countdown[]; serverRef: string }) {
  if (items.length === 0) return null;
  return (
    <div className="countdown-row">
      {items.map((countdown) => (
        <CountdownCard key={countdown.id} countdown={countdown} serverRef={serverRef} />
      ))}
    </div>
  );
}
