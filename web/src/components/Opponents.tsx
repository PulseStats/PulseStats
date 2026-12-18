/**
 * Who a player's stats were against: the players they killed, the players who killed them, the humans they
 * infected. A navbar picks one stat the server can derive from its own rules (GET .../players/{name}/opponents),
 * so a pack that counts a different pair of roles gets its own tabs without the panel naming any stat.
 *
 * The stat is one full-width sortable table: rank, opponent (with their picture), how many times, their share of
 * the stat with a bar, and the opponent's value in the stat this server ranks players by (skill by default). The
 * table names the biggest opponents first; "View all" asks for every opponent of that stat and the table sorts
 * them the same way.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Opponent, OpponentSection, PlayerOpponents } from "../api/types";
import { useApi } from "../hooks/useApi";
import {
  Card,
  Empty,
  ErrorBox,
  Spinner,
  Table,
  Tabs,
  Thumb,
  errorText,
  formatTypedValue,
  formatValue,
  type Column,
} from "./ui";

function compareOpponents(left: Opponent, right: Opponent, by: string): number {
  if (by === "name") return left.name.localeCompare(right.name);
  const valueOf = (one: Opponent) => {
    if (by === "count") return one.count;
    if (by === "share") return one.share;
    if (by === "main") return one.main_stat_value;
    return one.rank;
  };
  const leftValue = valueOf(left);
  const rightValue = valueOf(right);
  if (typeof leftValue === "number" && typeof rightValue === "number") return leftValue - rightValue;
  return String(leftValue ?? "").localeCompare(String(rightValue ?? ""), undefined, { numeric: true });
}

function OpponentTable({
  serverRef,
  targetName,
  section,
  mainStat,
}: {
  serverRef: string;
  targetName: string;
  section: OpponentSection;
  mainStat: PlayerOpponents["main_stat"];
}) {
  const [expanded, setExpanded] = useState(false);
  const [sort, setSort] = useState<{ by: string; desc: boolean }>({ by: "rank", desc: false });
  const path = serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/opponents`);
  const full = useApi<PlayerOpponents>(expanded ? path : null, { stat: section.stat_key, all: true });
  const loaded = expanded ? full.data?.sections[0] : undefined;
  const current = loaded ?? section;
  const loadingAll = expanded && full.loading && !loaded;
  const count = current.opponents_count;
  const hasMore = count > section.opponents.length;
  const rows = [...current.opponents].sort((left, right) => {
    const order = compareOpponents(left, right, sort.by) * (sort.desc ? -1 : 1);
    return order !== 0 ? order : left.rank - right.rank;
  });

  const columns: Column[] = [
    { label: "Rank", sort: "rank", align: "right", numeric: false },
    { label: "Player", sort: "name", numeric: false },
    { label: section.display_name, sort: "count", align: "right", numeric: true },
    { label: "Share", sort: "share", align: "right", numeric: true },
    ...(mainStat
      ? [{ label: mainStat.display_name, sort: "main", align: "right" as const, numeric: true }]
      : []),
  ];

  return (
    <Card
      title={section.display_name}
      action={<span className="muted">{formatValue(section.total)} counted</span>}
      className="opponent-card page-enter"
      bodyClassName="flush"
    >
      {section.description && <p className="opponent-description muted">{section.description}</p>}
      <Table
        columns={columns}
        sort={{ ...sort, onSort: (by, desc) => setSort({ by: by ?? "rank", desc }) }}
        empty={rows.length === 0}
      >
        {rows.map((opponent) => (
          <tr key={`${opponent.target_name}:${opponent.rank}`}>
            <td className="numeric">
              <span className={`opponent-rank${opponent.rank <= 3 ? " top" : ""}`}>{opponent.rank}</span>
            </td>
            <td>
              <span className="opponent-player">
                <Thumb src={opponent.image} name={opponent.name} size="xs" rounded />
                <Link
                  className="truncate"
                  to={`/servers/${serverRef}/players/${encodeURIComponent(opponent.target_name)}`}
                  title={opponent.name}
                >
                  {opponent.name}
                </Link>
              </span>
            </td>
            <td className="numeric">{formatValue(opponent.count)}</td>
            <td className="numeric">
              <span
                className="opponent-share-cell"
                title={`${(opponent.share * 100).toFixed(1)}% of ${section.display_name}`}
              >
                <span>
                  {opponent.share > 0 && opponent.share < 0.005
                    ? "<1%"
                    : `${Math.round(opponent.share * 100)}%`}
                </span>
                <span className="opponent-share-track" aria-hidden="true">
                  <span style={{ width: `${Math.min(100, Math.max(0, opponent.share * 100))}%` }} />
                </span>
              </span>
            </td>
            {mainStat && (
              <td className="numeric">{formatTypedValue(opponent.main_stat_value, mainStat.type)}</td>
            )}
          </tr>
        ))}
      </Table>
      <footer className="period-stat-foot opponent-foot">
        <span className="muted">
          Showing {rows.length} of {count} opponent{count === 1 ? "" : "s"}
        </span>
        <span className="spacer" />
        {loadingAll && <span className="muted">Loading…</span>}
        {expanded && full.error && (
          <>
            <span className="muted opponent-error">{errorText(full.error)}</span>
            <button type="button" className="button quiet small" onClick={full.reload}>
              Retry
            </button>
          </>
        )}
        {(hasMore || expanded) && !loadingAll && (
          <button type="button" className="button quiet small" onClick={() => setExpanded((value) => !value)}>
            {expanded ? `Show top ${section.opponents.length}` : `View all ${count}`}
          </button>
        )}
      </footer>
    </Card>
  );
}

export default function PlayerOpponents({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [selected, setSelected] = useState<string | null>(null);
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

  const active = data.sections.find((section) => section.stat_key === selected) ?? data.sections[0];

  return (
    <>
      {data.capped && (
        <div className="notice" role="status">
          They took part in more than {data.scan_max.toLocaleString()} counted events, so only their newest{" "}
          {data.scan_max.toLocaleString()} were read.
        </div>
      )}
      <div className="toolbar opponent-toolbar">
        <Tabs
          value={active.stat_key}
          onChange={setSelected}
          options={data.sections.map((section) => ({
            value: section.stat_key,
            label: section.display_name,
            count: section.opponents_count,
          }))}
          label="Which stat"
          wrap
        />
      </div>
      <OpponentTable
        key={`${targetName}:${active.stat_key}`}
        serverRef={serverRef}
        targetName={targetName}
        section={active}
        mainStat={data.main_stat}
      />
    </>
  );
}
