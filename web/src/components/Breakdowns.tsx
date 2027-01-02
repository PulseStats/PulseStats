/**
 * A player's stats on each map, and a map's players.
 *
 * A type that keeps a breakdown (`data.breakdown` in the pack - the map in both CS:S packs) has, for every
 * player, what they did on each of its entities: how many of its periods they played, for how long, and what
 * they gained there in every stat that adds up. The daemon adds a period to those totals when it closes and
 * reads the one still open on top, so the map being played is in both tables before it ends.
 *
 * Both tables have the same columns, and there can be fifty of them (a stat per weapon), so the ones the pack
 * ranks players by are shown and the rest are one pick away rather than a table wider than any screen.
 */
import { Fragment, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { BreakdownColumn, Page, PlayerBreakdown, PlayerScopePeriod, ScopePlayers } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import {
  Card,
  Chip,
  Empty,
  ErrorBox,
  OnlineDot,
  Pager,
  Spinner,
  Table,
  Thumb,
  formatAgo,
  formatDate,
  formatDuration,
  formatTypedValue,
  type Column,
} from "./ui";

import { IconChevronDown } from "./icons";
import { SearchPicker, statOptions } from "./SearchPicker";
/** How many of the pack's own stats a table shows before anybody picks one, next to times and time played. */
const DEFAULT_STAT_COLUMNS = 4;

/** The columns shown by default: the breakdown's own two, then the stats the pack ranks by. */
function defaultColumns(columns: BreakdownColumn[]): string[] {
  const counts = columns.filter((column) => column.stat_key === "periods" || column.stat_key === "seconds");
  const ranked = columns
    .filter((column) => !counts.includes(column) && (column.is_main || column.is_leaderboard))
    // what the server ranks by first, and a stat of one weapon or one body part after the others
    .sort((a, b) => Number(b.is_main) - Number(a.is_main) || Number(b.is_headline ?? false) - Number(a.is_headline ?? false))
    .slice(0, DEFAULT_STAT_COLUMNS);
  return [...counts, ...ranked].map((column) => column.stat_key);
}

/** The shown columns plus a picker for the others: the state both tables share. */
function useColumns(columns: BreakdownColumn[]) {
  const [picked, setPicked] = useState<string[] | null>(null);
  const shown = picked ?? defaultColumns(columns);
  const byKey = new Map(columns.map((column) => [column.stat_key, column]));
  const visible = shown.map((key) => byKey.get(key)).filter((column): column is BreakdownColumn => !!column);
  const hidden = columns.filter((column) => !shown.includes(column.stat_key));
  const picker = (
    <div className="row">
      {visible
        .filter((column) => column.stat_key !== "periods" && column.stat_key !== "seconds")
        .map((column) => (
          <Chip key={column.stat_key} onRemove={() => setPicked(shown.filter((key) => key !== column.stat_key))}>
            {column.display_name}
          </Chip>
        ))}
      {hidden.length > 0 && (
        <SearchPicker
          ariaLabel="Add a column"
          value=""
          placeholder="Add a column…"
          onChange={(key) => key && setPicked([...shown, key])}
          options={statOptions(hidden)}
        />
      )}
    </div>
  );
  return { visible, picker };
}

function cell(values: Record<string, number>, column: BreakdownColumn) {
  return formatTypedValue(values[column.stat_key] ?? 0, column.type);
}

/** How many of a map's periods a row opens to, and how many more each "Show older ones" brings. */
const PLAYS_PAGE = 10;

/** The button that opens a row to every time the player played that map. */
function PlaysToggle({ open, name, onToggle }: { open: boolean; name: string; onToggle: () => void }) {
  return (
    <button
      type="button"
      className={`twisty${open ? " open" : ""}`}
      aria-expanded={open}
      aria-label={`${open ? "Hide" : "Show"} every time: ${name}`}
      onClick={onToggle}
    >
      <IconChevronDown />
    </button>
  );
}

/**
 * Every time one player played one map, the last one first: rows of the same table, so what they did each time stands
 * under the total it is a part of. `lead` is the cells before the name's.
 */
function PlayRows({
  serverRef,
  player,
  code,
  scope,
  columns,
  periods,
  lead,
}: {
  serverRef: string;
  player: string;
  code: string;
  scope: string;
  columns: BreakdownColumn[];
  /** how many the total counts: the periods' details are deleted after a while, the totals are not */
  periods: number;
  lead?: ReactNode;
}) {
  const [limit, setLimit] = useState(PLAYS_PAGE);
  const { data, error, reload } = useApi<Page<PlayerScopePeriod>>(
    serverPath(
      serverRef,
      `/players/${encodeURIComponent(player)}/breakdowns/${encodeURIComponent(code)}/${encodeURIComponent(scope)}/periods`,
    ),
    { limit },
  );
  // "Show older ones" asks again for more: the ones on screen stay until they are there
  const [shown, setShown] = useState<Page<PlayerScopePeriod> | null>(null);
  useEffect(() => {
    if (data) setShown(data);
  }, [data]);
  const width = columns.length + 2 + (lead ? 1 : 0);
  if (!shown) {
    return (
      <tr className="play-row">
        <td colSpan={width}>{error ? <ErrorBox error={error} onRetry={reload} /> : <Spinner label="Loading every time…" />}</td>
      </tr>
    );
  }
  const counted = shown.items.reduce((sum, one) => sum + (one.values.periods ?? 0), 0);
  const gone = shown.items.length === shown.total ? periods - counted : 0;
  const older = Math.min(PLAYS_PAGE, shown.total - shown.items.length);
  return (
    <>
      {shown.items.map((one) => (
        <tr key={one.id} className="play-row">
          {lead}
          <td>
            <Link to={`/servers/${serverRef}/periods/${one.id}`}>{one.is_open ? "Now" : formatDate(one.started_at)}</Link>
          </td>
          {columns.map((column) => (
            <td key={column.stat_key} className="numeric">
              {column.stat_key === "periods"
                ? ""
                : one.values[column.stat_key] === null
                  ? "—"
                  : formatTypedValue(one.values[column.stat_key] ?? 0, column.type)}
            </td>
          ))}
          <td className="muted">{one.is_open ? "On for" : "Lasted"} {formatDuration(one.duration_seconds)}</td>
        </tr>
      ))}
      {(older > 0 || gone > 0 || shown.items.length === 0) && (
        <tr className="play-row play-row-note">
          {lead}
          <td colSpan={width - (lead ? 1 : 0)}>
            {older > 0 ? (
              <button type="button" className="button quiet small" onClick={() => setLimit(shown.items.length + PLAYS_PAGE)}>
                Show {older} older
              </button>
            ) : (
              <span className="muted">
                {shown.items.length === 0
                  ? "The details of these periods are not kept any more: only the totals above are."
                  : `${gone.toLocaleString()} older ${gone === 1 ? "one is" : "ones are"} only in the totals above.`}
              </span>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

/** One player, one row per map: sorted here, it is one player's history and arrives whole. */
export function PlayerBreakdownTable({
  serverRef,
  targetName,
  code,
}: {
  serverRef: string;
  targetName: string;
  code: string;
}) {
  const { data, error, loading, reload } = useApi<PlayerBreakdown>(
    serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/breakdowns/${encodeURIComponent(code)}`),
  );
  const [sort, setSort] = useState<{ by: string | null; desc: boolean }>({ by: null, desc: true });
  const [opened, setOpened] = useState<string | null>(null);
  const { can } = useAuth();
  const { visible, picker } = useColumns(data?.columns ?? []);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const rows = [...data.items];
  // a breakdown kept by event (a boss) has no periods to open a row to
  const byPeriod = data.period !== null && can("periods.view");
  if (sort.by === "name") {
    rows.sort((left, right) => left.name.localeCompare(right.name) * (sort.desc ? -1 : 1));
  } else if (sort.by === "last_at") {
    rows.sort((left, right) => (left.last_at ?? "").localeCompare(right.last_at ?? "") * (sort.desc ? -1 : 1));
  } else if (sort.by !== null) {
    const key = sort.by;
    rows.sort((left, right) => ((left.values[key] ?? 0) - (right.values[key] ?? 0)) * (sort.desc ? -1 : 1));
  }
  const columns: Column[] = [
    { label: data.display_name.replace(/s$/, ""), sort: "name", numeric: false },
    ...visible.map((column) => ({ label: column.display_name, sort: column.stat_key, align: "right" as const })),
    // a breakdown kept by event (a boss, #776) is not played: it is what they did against it, last at that time
    { label: data.events ? "Last time" : "Last played", sort: "last_at" },
  ];

  return (
    <Card title={`${data.display_name}: what they did on each`} action={picker} bodyClassName="flush">
      <Table
        columns={columns}
        empty={rows.length === 0}
        sort={{ ...sort, onSort: (by, desc) => setSort({ by, desc }) }}
      >
        {rows.map((row) => (
          <Fragment key={row.target_name}>
            <tr>
              <td>
                <span className="cell-main">
                  {byPeriod && (
                    <PlaysToggle
                      open={opened === row.target_name}
                      name={row.name}
                      onToggle={() => setOpened(opened === row.target_name ? null : row.target_name)}
                    />
                  )}
                  <Thumb src={row.image} name={row.name} size="xs" fit={row.image_fit} />
                  <Link
                    className="truncate"
                    to={`/servers/${serverRef}/types/${encodeURIComponent(data.entity_type)}/${encodeURIComponent(row.target_name)}?tab=players`}
                  >
                    {row.name}
                  </Link>
                </span>
              </td>
              {visible.map((column) => (
                <td key={column.stat_key} className="numeric">
                  {cell(row.values, column)}
                </td>
              ))}
              <td className="muted">{formatAgo(row.last_at)}</td>
            </tr>
            {byPeriod && opened === row.target_name && (
              <PlayRows
                serverRef={serverRef}
                player={targetName}
                code={code}
                scope={row.target_name}
                columns={visible}
                periods={row.periods}
              />
            )}
          </Fragment>
        ))}
      </Table>
    </Card>
  );
}

/** One map, its players ranked by any column: sorted and paged by the daemon, a map has every player. */
export function ScopePlayersTable({
  serverRef,
  code,
  targetName,
  initialSort = "periods",
  initialDesc = true,
}: {
  serverRef: string;
  code: string;
  targetName: string;
  /** The column it opens sorted by: a ranking's "See all" names one (`?sort=` on the map's page). */
  initialSort?: string;
  initialDesc?: boolean;
}) {
  const [sort, setSort] = useState<{ by: string; desc: boolean }>({ by: initialSort, desc: initialDesc });
  const [offset, setOffset] = useState(0);
  const [opened, setOpened] = useState<string | null>(null);
  const { can } = useAuth();
  const { data, error, loading, reload } = useApi<ScopePlayers>(
    serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/players`),
    { sort: sort.by, order: sort.desc ? "desc" : "asc", offset, limit: 50 },
  );
  const { visible, picker } = useColumns(data?.columns ?? []);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const byPeriod = !data.events && can("periods.view");
  // the column it is ranked by is always on screen, even one nobody picked: it is the answer being asked for
  const ranked = data.columns.find((column) => column.stat_key === data.sort);
  const shown = ranked && !visible.includes(ranked) ? [...visible, ranked] : visible;
  const columns: Column[] = [
    { label: "#", align: "right" },
    { label: "Player" },
    ...shown.map((column) => ({ label: column.display_name, sort: column.stat_key, align: "right" as const })),
    { label: data.events ? "Last time" : "Last played" },
  ];

  return (
    <Card title={data.events ? "Who took it on" : "Who plays it"} action={picker} bodyClassName="flush">
      <Table
        columns={columns}
        empty={data.items.length === 0}
        sort={{
          // what the daemon ranked by: a breakdown kept by event has no times played to open on (#776)
          by: data.sort ?? sort.by,
          desc: sort.desc,
          onSort: (by, desc) => {
            setSort({ by: by ?? "periods", desc });
            setOffset(0);
          },
        }}
      >
        {data.items.map((row) => (
          <Fragment key={row.target_name}>
            <tr>
              <td className="numeric muted">{row.position}</td>
              <td>
                <span className="cell-main">
                  {byPeriod && (
                    <PlaysToggle
                      open={opened === row.target_name}
                      name={row.name}
                      onToggle={() => setOpened(opened === row.target_name ? null : row.target_name)}
                    />
                  )}
                  <OnlineDot online={row.online} label="" />
                  <Thumb src={row.image} name={row.name} size="xs" rounded />
                  <Link className="truncate" to={`/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`}>
                    {row.name}
                  </Link>
                </span>
              </td>
              {shown.map((column) => (
                <td key={column.stat_key} className="numeric">
                  {cell(row.values, column)}
                </td>
              ))}
              <td className="muted">{formatAgo(row.last_at)}</td>
            </tr>
            {byPeriod && opened === row.target_name && (
              <PlayRows
                serverRef={serverRef}
                player={row.target_name}
                code={code}
                scope={targetName}
                columns={shown}
                periods={row.periods}
                lead={<td />}
              />
            )}
          </Fragment>
        ))}
      </Table>
      <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
    </Card>
  );
}
