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
 *
 * Two layouts of the same clock. `stacked` is the overview's: each unit is a block with the figure above and
 * the word under it, which is how every countdown anybody has ever read is laid out — the eye lands on the
 * numbers and only checks the words once. `inline` is "3h 42m 18s" on one line, for the editor's table, where a
 * row three lines tall would be a row nobody can scan.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { Countdown } from "../api/types";
import { Badge, Thumb, formatDate } from "./ui";
import { IconPeriods } from "./icons";

export type Layout = "inline" | "stacked";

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

interface Part {
  /** The figure. */
  value: number;
  /** The short form, for the inline layout: "3h 42m". */
  short: string;
  /** The word, for the stacked one. Singular at 1, because "1 hours" is the mark of a clock nobody proofread. */
  word: string;
}

/**
 * A duration as a countdown reads it: the largest unit that is not zero, and every smaller one after it.
 *
 * Days drop the seconds (a figure four places long whose last digit twitches is noise, not information) and
 * everything under a day keeps them, because that is the range where a reader is actually watching the clock.
 */
export function countdownParts(seconds: number): Part[] {
  const total = Math.max(0, Math.floor(seconds));
  const part = (value: number, short: string, singular: string, plural: string): Part => ({
    value,
    short,
    word: value === 1 ? singular : plural,
  });
  const days = part(Math.floor(total / 86400), "d", "day", "days");
  const hours = part(Math.floor((total % 86400) / 3600), "h", "hour", "hours");
  const minutes = part(Math.floor((total % 3600) / 60), "m", "min", "mins");
  const seconds_ = part(total % 60, "s", "sec", "secs");
  if (days.value) return [days, hours, minutes];
  if (hours.value) return [hours, minutes, seconds_];
  if (minutes.value) return [minutes, seconds_];
  return [seconds_];
}

function Digits({ parts, layout, className = "" }: { parts: Part[]; layout: Layout; className?: string }) {
  if (layout === "stacked") {
    return (
      <div className={`countdown-stacked ${className}`}>
        {parts.map((part) => (
          <div key={part.short} className="countdown-block">
            {/* two digits under ten, so a block keeps its width as the clock runs down through it */}
            <span className="countdown-figure">{String(part.value).padStart(2, "0")}</span>
            <span className="countdown-unit">{part.word}</span>
          </div>
        ))}
      </div>
    );
  }
  return (
    <span className={`countdown-digits ${className}`}>
      {parts.map((part) => (
        <span key={part.short} className="countdown-part">
          {part.value}
          <small>{part.short}</small>
        </span>
      ))}
    </span>
  );
}

/** A state with no digits to show, said in the layout's own voice rather than as a clock sitting at zero. */
function Says({ children, layout, tone }: { children: string; layout: Layout; tone?: "warn" }) {
  const className = tone === "warn" ? "countdown-now" : "muted";
  if (layout === "stacked") return <p className={`countdown-says ${className}`}>{children}</p>;
  return <span className={className}>{children}</span>;
}

/** The clock itself: the digits and nothing else, so a card and a table row can both use it. */
export function CountdownClock({ countdown, layout = "inline" }: { countdown: Countdown; layout?: Layout }) {
  const counting = countdown.state === "counting";
  const left = useTicking(countdown.seconds_left, counting || countdown.state === "open");

  if (countdown.state === "unknown") return <Says layout={layout}>Nothing to count</Says>;
  if (countdown.state === "due")
    return (
      <Says layout={layout} tone="warn">
        Due now
      </Says>
    );
  if (countdown.state === "open") {
    // a period that ends on a game event: count UP from its start, because nobody can time its end
    const since = left === null ? null : -left;
    if (since === null) return <Says layout={layout}>Running</Says>;
    return (
      <>
        <Digits parts={countdownParts(since)} layout={layout} className="up" />
        {layout === "stacked" && <p className="countdown-says muted">in so far</p>}
      </>
    );
  }
  if (left === null || left <= 0) {
    // "ended", or a clock that ran out while the page was open: the next poll turns it into whatever it became
    return <Says layout={layout}>Over</Says>;
  }
  return <Digits parts={countdownParts(left)} layout={layout} />;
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
 * One countdown as a card: the title, the clock, what it is reading, and the ways in.
 *
 * Both links are the answer to "and then what". A countdown on a period that cannot be opened is a fact with no
 * way in — the period page already holds the counters, the players and the awards of that very day — and one
 * that says "Friday: map vote night" without naming the map is a poster, not a panel.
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
      <CountdownClock countdown={countdown} layout="stacked" />
      <p className="countdown-sub">{countdownSubtitle(countdown)}</p>
      {countdown.state === "counting" && countdown.ends_at && (
        <p className="muted countdown-when">{formatDate(countdown.ends_at)}</p>
      )}
      {(countdown.period_id !== null || target) && (
        <div className="countdown-links">
          {countdown.period_id !== null && (
            <Link className="countdown-link" to={`/servers/${serverRef}/periods/${countdown.period_id}`}>
              <IconPeriods />
              <span className="truncate">What is going on in this {countdown.source_name ?? "period"}</span>
            </Link>
          )}
          {target && (
            <Link
              className="countdown-link"
              to={`/servers/${serverRef}/types/${target.type}/${encodeURIComponent(target.target_name)}`}
            >
              <Thumb src={target.image} name={target.name} size="xs" fit={target.image_fit} />
              <span className="truncate">
                <span className="countdown-target-name">{target.name}</span>
                <span className="muted"> {target.type_display_name}</span>
              </span>
            </Link>
          )}
        </div>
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
