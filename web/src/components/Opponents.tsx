/**
 * Who a player's stats were against: the players they killed, the players who killed them, the humans they
 * infected. One card per stat the server could derive from its own rules (GET .../players/{name}/opponents), so a
 * pack that counts a different pair of roles gets its own cards without the panel naming any stat.
 *
 * Each row is the other player of the event, with their picture, how many times and their share of the stat's
 * total; the bar is that share, so the biggest counterpart is easy to see. A card names the biggest `limit`
 * opponents at first, and "View all" asks for every opponent of that stat, inside a scrollable list so a long tail
 * does not stretch the card off the page.
 */
import { useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Opponent, OpponentSection, PlayerOpponents } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, Spinner, Thumb, errorText, formatValue } from "./ui";

function OpponentRows({ serverRef, opponents }: { serverRef: string; opponents: Opponent[] }) {
  return (
    <ol className="period-stat-rows opponent-rows">
      {opponents.map((opponent) => (
        <li key={opponent.target_name}>
          <Thumb src={opponent.image} name={opponent.name} size="xs" rounded />
          <Link
            className="truncate"
            to={`/servers/${serverRef}/players/${encodeURIComponent(opponent.target_name)}`}
            title={opponent.name}
          >
            {opponent.name}
          </Link>
          <span className="spacer" />
          <span className="period-stat-value">{formatValue(opponent.count)}</span>
          <span className="muted opponent-share">
            {opponent.share > 0 && opponent.share < 0.005 ? "<1%" : `${Math.round(opponent.share * 100)}%`}
          </span>
          <span
            className="period-stat-bar"
            aria-hidden="true"
            style={{ "--share": opponent.share } as CSSProperties}
          />
        </li>
      ))}
    </ol>
  );
}

function OpponentCard({
  serverRef,
  targetName,
  section,
}: {
  serverRef: string;
  targetName: string;
  section: OpponentSection;
}) {
  const [expanded, setExpanded] = useState(false);
  const path = serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/opponents`);
  const full = useApi<PlayerOpponents>(expanded ? path : null, { stat: section.stat_key, all: true });
  const loaded = expanded ? full.data?.sections[0] : undefined;
  const shown = loaded?.opponents ?? section.opponents;
  const count = loaded?.opponents_count ?? section.opponents_count;
  const hasMore = count > section.opponents.length;
  const loadingAll = expanded && full.loading && !loaded;

  return (
    <Card
      title={section.display_name}
      action={<span className="muted">{formatValue(section.total)} counted</span>}
      className="opponent-card"
      bodyClassName="flush"
    >
      {section.description && <p className="opponent-description muted">{section.description}</p>}
      {loadingAll ? (
        <Spinner label="Loading every opponent…" />
      ) : (
        <div className={expanded ? "opponent-rows-expanded" : undefined}>
          <OpponentRows serverRef={serverRef} opponents={shown} />
        </div>
      )}
      {(hasMore || expanded) && (
        <footer className="period-stat-foot opponent-foot">
          <button type="button" className="button quiet small" onClick={() => setExpanded((value) => !value)}>
            {expanded ? `Show top ${section.opponents.length}` : `View all ${count}`}
          </button>
          {expanded && full.error && (
            <>
              <span className="muted opponent-error">{errorText(full.error)}</span>
              <button type="button" className="button quiet small" onClick={full.reload}>
                Retry
              </button>
            </>
          )}
        </footer>
      )}
    </Card>
  );
}

export default function PlayerOpponents({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const { data, error, loading, reload } = useApi<PlayerOpponents>(
    serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/opponents`),
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  if (data.sections.length === 0) {
    return (
      <Card title="Who their stats were against">
        <Empty>No stat of theirs has been counted against another player yet.</Empty>
      </Card>
    );
  }

  return (
    <>
      {data.capped && (
        <div className="notice" role="status">
          They took part in more than {data.scan_max.toLocaleString()} counted events, so only their newest{" "}
          {data.scan_max.toLocaleString()} were read.
        </div>
      )}
      <div className="opponent-grid">
        {data.sections.map((section) => (
          <OpponentCard
            key={section.stat_key}
            serverRef={serverRef}
            targetName={targetName}
            section={section}
          />
        ))}
      </div>
    </>
  );
}
