/**
 * One period - a map being played, a day, a week - read the way a match ends: the scoreboard.
 *
 * On top, what it was about and when, over the map's own picture. A period with others inside it (a day) then shows
 * what was played. Then everybody who was there by what they did, the awards, and the best of every other stat, one
 * kind of thing at a time (players, weapons, hitgroups): two kinds can have a stat of the same key.
 *
 * An open period follows the game: it is read again every 30 seconds, and its awards are the ones it WOULD give.
 */
import { useEffect, useState, type CSSProperties } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityTypeSummary, Page, Period, PeriodDetail, PeriodScoreboard } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { AwardGivenCard, Medal, groupGivenAwards } from "../components/Awards";
import { awardLogHref } from "../components/AwardSearch";
import {
  Badge,
  Banner,
  Card,
  Empty,
  ErrorBox,
  SearchInput,
  SoftImage,
  Spinner,
  Table,
  Tabs,
  Thumb,
  formatDuration,
  formatTypedValue,
  type Column,
} from "../components/ui";

const REFRESH_MS = 30_000;
/** How much of each part shows before "Show all". */
const SCOREBOARD_ROWS = 12;
const BOARD_ROWS = 5;
const BOARDS = 12;
const PLAYS = 12;

/** The most of one of these is nothing to be proud of: no gold for it. */
const NO_GLORY = /death|suicide|lost|teamkill|penalt/;

type Counter = PeriodDetail["counters"][number];

interface Board {
  id: string;
  type: string;
  typeName: string;
  key: string;
  name: string;
  valueType: string | null | undefined;
  headline: boolean;
  rows: Counter[];
  count: number;
  total: number;
}

const clock = (when: string) => new Date(when).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

function day(when: string): string {
  const date = new Date(when);
  return date.toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric",
  });
}

/** "Friday 1 January, 20:14 to 20:46": its two days when it ended on another one. */
function span(period: Pick<Period, "started_at" | "ended_at">, dated: boolean): string {
  // a day is called by its date already
  const from = `${dated ? "" : `${day(period.started_at)}, `}${clock(period.started_at)}`;
  if (!period.ended_at) return `Since ${from}`;
  const sameDay = new Date(period.started_at).toDateString() === new Date(period.ended_at).toDateString();
  return `${from} to ${sameDay ? "" : `${day(period.ended_at)}, `}${clock(period.ended_at)}`;
}

/** The counters, one board per stat of a type: the ones the type is ranked by first, then the most moved. */
function boardsOf(counters: Counter[]): Board[] {
  const boards = new Map<string, Board>();
  for (const row of counters) {
    if (!row.stat_key) continue;
    const id = `${row.entity_type ?? ""}:${row.stat_key}`;
    const board = boards.get(id);
    if (board) {
      board.rows.push(row);
      continue;
    }
    boards.set(id, {
      id,
      type: row.entity_type ?? "",
      typeName: row.entity_type_name ?? row.entity_type ?? "",
      key: row.stat_key,
      name: row.stat_name ?? row.stat_key,
      valueType: row.value_type,
      headline: row.is_headline ?? false,
      rows: [row],
      count: row.stat_count ?? 0,
      total: row.stat_total ?? 0,
    });
  }
  for (const board of boards.values()) board.rows.sort((a, b) => b.value - a.value);
  return [...boards.values()].sort(
    (a, b) => Number(b.headline) - Number(a.headline) || b.count - a.count || a.name.localeCompare(b.name),
  );
}

export default function PeriodPage() {
  const { serverRef = "", periodId = "" } = useParams();
  const [live, setLive] = useState(false);
  const { data, error, loading, reload } = useApi<PeriodDetail>(
    serverPath(serverRef, `/periods/${periodId}`),
    { per_stat: BOARD_ROWS },
    { refreshMs: live ? REFRESH_MS : 0 },
  );
  const open = data?.is_open ?? false;
  useEffect(() => setLive(open), [open]);

  if (loading && !data) return <Spinner />;
  if (error && !data) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  // An open period has no stored awards yet, only what it WOULD give; a closed one has the real ones. Either
  // way the page wants them per award rather than per placing (groupGivenAwards).
  const given = groupGivenAwards(data.is_open ? (data.pending_awards ?? []) : (data.awards ?? []));

  const inside = <PlayedInside key={`inside-${data.id}`} period={data} serverRef={serverRef} />;

  return (
    <>
      <PeriodHero period={data} awards={given.length} serverRef={serverRef} onRefresh={reload} />
      {/* a day is what was played in it; a map is who did what, and its rounds come after */}
      {!data.scope_target_name && inside}
      <Scoreboard key={`scores-${data.id}`} period={data} serverRef={serverRef} />
      {data.scope_target_name && inside}

      <Card
        title={data.is_open ? "Awards if it ended now" : "Awards"}
        action={
          !data.is_open &&
          given.length > 0 && (
            <Link className="button ghost small" to={awardLogHref(serverRef, { period_id: data.id })}>
              Open in the awards log
            </Link>
          )
        }
      >
        {given.length === 0 ? (
          <p className="muted">{data.is_open ? "Nobody has earned one yet." : "No award was given."}</p>
        ) : (
          <div className="award-given-grid">
            {given.map((entry) => (
              <AwardGivenCard key={entry.award_key} given={entry} serverRef={serverRef} />
            ))}
          </div>
        )}
      </Card>

      <StatBoards key={`boards-${data.id}`} period={data} serverRef={serverRef} />
    </>
  );
}

/** What it was about and when, over the map's picture, with the three numbers that say how big it was. */
function PeriodHero({
  period,
  awards,
  serverRef,
  onRefresh,
}: {
  period: PeriodDetail;
  awards: number;
  serverRef: string;
  onRefresh: () => void;
}) {
  const { can } = useAuth();
  // the server's logs (its chat): each one can be opened at what was said during this period (#273)
  const types = useApi<{ items: EntityTypeSummary[] }>(
    can("definitions.view") ? serverPath(serverRef, "/entity-types") : null,
  );
  const logs = (types.data?.items ?? []).filter((entityType) => entityType.is_log);
  const { scope, parent } = period;
  const name = scope?.name ?? period.scope_target_name;
  return (
    <div className="period-hero">
      <Banner src={scope?.image}>
        <div className="period-hero-text">
          <p className="period-hero-kind">
            <span>{period.display_name}</span>
            {period.is_open && <Badge tone="online">Live</Badge>}
            {period.aborted && <Badge tone="warn">Aborted</Badge>}
          </p>
          <h1>
            {scope?.entity_type ? (
              <Link to={`/servers/${serverRef}/types/${encodeURIComponent(scope.entity_type)}/${encodeURIComponent(scope.target_name)}`}>
                {name}
              </Link>
            ) : (
              (name ?? day(period.started_at))
            )}
          </h1>
          <p>
            {span(period, !name)}
            {parent && (
              <>
                {", part of "}
                <Link to={`/servers/${serverRef}/periods/${parent.id}`}>
                  {parent.scope_target_name ?? `${parent.display_name} of ${new Date(parent.started_at).toLocaleDateString()}`}
                </Link>
              </>
            )}
          </p>
          <div className="row period-hero-actions">
            {period.scope_target_name && (
              <Link
                className="button ghost small"
                to={`/servers/${serverRef}/periods?kind=${encodeURIComponent(period.kind)}&scope=${encodeURIComponent(period.scope_target_name)}`}
              >
                Every time it was played
              </Link>
            )}
            {logs.map((entityType) => (
              <Link
                key={entityType.code}
                className="button ghost small"
                to={`/servers/${serverRef}/types/${encodeURIComponent(entityType.code)}?period_kind=${encodeURIComponent(
                  period.kind,
                )}&period=${period.id}`}
              >
                {entityType.display_name} during it
              </Link>
            ))}
            {can("players.view") && (
              <Link
                className="button ghost small"
                to={`/servers/${serverRef}/summary?period=${period.id}`}
                title="A summary of it to print, or to save as a PDF or a CSV"
              >
                Export
              </Link>
            )}
            {period.is_open && (
              <button type="button" className="button ghost small" onClick={onRefresh}>
                Refresh
              </button>
            )}
          </div>
        </div>
        <dl className="period-hero-facts">
          <div>
            <dt>{period.is_open ? "So far" : "Lasted"}</dt>
            <dd>{formatDuration(period.duration_seconds)}</dd>
          </div>
          <div>
            <dt>Players</dt>
            <dd>{period.players_count.toLocaleString()}</dd>
          </div>
          <div>
            <dt>Awards</dt>
            <dd>{awards.toLocaleString()}</dd>
          </div>
        </dl>
      </Banner>
    </div>
  );
}

/** What ran inside a day or a week: each map with its picture, when, and how long next to the longest one. */
function PlayedInside({ period, serverRef }: { period: PeriodDetail; serverRef: string }) {
  const [all, setAll] = useState(false);
  const { data } = useApi<Page<Period>>(
    serverPath(serverRef, "/periods"),
    { parent_id: period.id, limit: 100 },
    { refreshMs: period.is_open ? REFRESH_MS : 0 },
  );
  if (!data || data.items.length === 0) return null;
  // the API answers the last one first: right for what is still going on, and a day that is over reads from its start
  const plays = period.is_open ? data.items : [...data.items].reverse();
  const seconds = (one: Period) =>
    one.duration_seconds ?? Math.max(0, (Date.now() - Date.parse(one.started_at)) / 1000);
  const longest = Math.max(1, ...plays.map(seconds));
  // the rounds of a map are about that same map: no picture, they are told apart by their number
  const pictured = plays.some((one) => one.scope && one.scope_target_name !== period.scope_target_name);
  const numbered = new Map([...data.items].reverse().map((one, index) => [one.id, data.total - data.items.length + index + 1]));
  const nameOf = (one: Period) =>
    one.scope_target_name && one.scope_target_name !== period.scope_target_name
      ? (one.scope?.name ?? one.scope_target_name)
      : one.scope_target_name
        ? `${one.display_name} ${numbered.get(one.id)}`
        : day(one.started_at);
  return (
    <Card
      title={pictured ? "What was played" : "What ran inside"}
      action={
        plays.length > PLAYS && (
          <button type="button" className="button ghost small" onClick={() => setAll((was) => !was)}>
            {all ? "Show fewer" : `Show all ${plays.length}`}
          </button>
        )
      }
    >
      <ol className={pictured ? "period-plays" : "period-plays plain"}>
        {(all ? plays : plays.slice(0, PLAYS)).map((one) => (
          <li key={one.id}>
            <Link to={`/servers/${serverRef}/periods/${one.id}`}>
              <span className="period-play-picture">
                {pictured && <SoftImage src={one.scope?.image} />}
                <strong className="truncate">{nameOf(one)}</strong>
              </span>
              <span className="period-play-length" aria-hidden="true">
                <i style={{ "--share": seconds(one) / longest } as CSSProperties} />
              </span>
              <span className="period-play-facts">
                <span>{one.is_open ? "Now" : clock(one.started_at)}</span>
                <span>{formatDuration(seconds(one))}</span>
                <span>
                  {one.players_count} {one.players_count === 1 ? "player" : "players"}
                </span>
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}

/** Everybody who was there by what they gained; the best of each column stands out. */
function Scoreboard({ period, serverRef }: { period: PeriodDetail; serverRef: string }) {
  const { can } = useAuth();
  const [sort, setSort] = useState<{ by: string | null; desc: boolean }>({ by: null, desc: true });
  const [all, setAll] = useState(false);
  const { data, error, reload } = useApi<PeriodScoreboard>(
    serverPath(serverRef, `/periods/${period.id}/scoreboard`),
    { sort: sort.by ?? undefined, order: sort.desc ? "desc" : "asc" },
    { refreshMs: period.is_open ? REFRESH_MS : 0 },
  );
  // sorting asks the daemon again: the table that was there stays until the new one is
  const [shown, setShown] = useState<PeriodScoreboard | null>(null);
  useEffect(() => {
    if (data) setShown(data);
  }, [data]);
  if (error && !shown) return <ErrorBox error={error} onRetry={reload} />;
  if (!shown) return <Spinner />;
  if (shown.columns.length === 0) return null;
  const timed = shown.items.some((row) => (row.seconds ?? 0) > 0);
  const rows = all ? shown.items : shown.items.slice(0, SCOREBOARD_ROWS);
  const glory = (key: string) => !NO_GLORY.test(key);
  // everybody at the same number is nobody's best
  const contested = (key: string) => shown.items.some((row) => (row.values[key] ?? 0) !== shown.best[key]);
  const columns: Column[] = [
    { label: "#", align: "right" },
    { label: "Player" },
    ...shown.columns.map((column) => ({ label: column.display_name, sort: column.stat_key, align: "right" as const })),
    ...(timed ? [{ label: "Time played", align: "right" as const }] : []),
  ];
  return (
    <Card title="Scoreboard" bodyClassName="flush" className="scoreboard">
      <Table
        columns={columns}
        empty={rows.length === 0}
        emptyText="Who played in it is not kept any more, or nobody has."
        sort={{ by: shown.sort, desc: shown.order === "desc", onSort: (by, desc) => setSort({ by, desc }) }}
      >
        {rows.map((row, index) => (
          <tr key={row.target_name}>
            <td className="numeric scoreboard-place">
              {shown.order === "desc" && index < 3 && glory(shown.sort ?? "") && (row.values[shown.sort ?? ""] ?? 0) > 0 ? (
                <Medal rank={index + 1} />
              ) : (
                <span className="muted">{shown.order === "desc" ? index + 1 : shown.total - index}</span>
              )}
            </td>
            <td>
              <span className="cell-main">
                <Thumb src={row.image} name={row.name} size="xs" rounded />
                {can("players.view") ? (
                  <Link className="truncate" to={`/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`}>
                    {row.name}
                  </Link>
                ) : (
                  <span className="truncate">{row.name}</span>
                )}
              </span>
            </td>
            {shown.columns.map((column) => {
              const value = row.values[column.stat_key] ?? 0;
              const best = value > 0 && value === shown.best[column.stat_key] && glory(column.stat_key) && contested(column.stat_key);
              return (
                <td
                  key={column.stat_key}
                  className={`numeric${best ? " scoreboard-best" : value === 0 ? " muted" : ""}`}
                  title={best ? `The most ${column.display_name.toLowerCase()}` : undefined}
                >
                  {formatTypedValue(value, column.type)}
                </td>
              );
            })}
            {timed && <td className="numeric muted">{row.seconds === null ? "—" : formatDuration(row.seconds)}</td>}
          </tr>
        ))}
      </Table>
      {shown.items.length > SCOREBOARD_ROWS && (
        <footer className="period-more">
          <button type="button" className="button quiet small" onClick={() => setAll((was) => !was)}>
            {all ? "Show fewer" : `Show all ${shown.items.length} players`}
          </button>
          {shown.total > shown.items.length && (
            <span className="muted">The first {shown.items.length} of {shown.total.toLocaleString()}</span>
          )}
        </footer>
      )}
    </Card>
  );
}

/** The best of every stat, one kind of thing at a time; one stat opens to everybody who moved it. */
function StatBoards({ period, serverRef }: { period: PeriodDetail; serverRef: string }) {
  const [type, setType] = useState("");
  const [search, setSearch] = useState("");
  const [all, setAll] = useState(false);
  const [opened, setOpened] = useState<string | null>(null);

  const boards = boardsOf(period.counters);
  const types = [...new Map(boards.map((board) => [board.type, board.typeName])).entries()]
    .map(([code, name]) => ({ value: code, label: name, count: boards.filter((board) => board.type === code).length }))
    // the players first, then what has the most to say
    .sort((a, b) => Number(b.value === "player") - Number(a.value === "player") || b.count - a.count);
  const chosen = types.some((one) => one.value === type) ? type : (types[0]?.value ?? "");
  const needle = search.trim().toLowerCase();
  const found = boards.filter(
    (board) => board.type === chosen && (!needle || `${board.name} ${board.key}`.toLowerCase().includes(needle)),
  );
  const open = boards.find((board) => board.id === opened);
  const shown = all || needle ? found : found.slice(0, BOARDS);

  if (boards.length === 0) {
    return (
      <Card title="Best of every stat">
        <p className="muted">{period.is_open ? "Nothing was counted yet." : "Nothing was counted, or it is not kept any more."}</p>
      </Card>
    );
  }
  return (
    <Card
      title="Best of every stat"
      action={
        !open && (
          <SearchInput
            className="input-filter"
            value={search}
            onChange={setSearch}
            placeholder="Find a stat"
          />
        )
      }
    >
      {open ? (
        <OpenBoard key={open.id} board={open} period={period} serverRef={serverRef} onClose={() => setOpened(null)} />
      ) : (
        <div className="period-boards">
          {types.length > 1 && (
            <Tabs
              asSwitch
              wrap
              label="Stats of"
              value={chosen}
              onChange={(next) => {
                setType(next);
                setAll(false);
              }}
              options={types}
            />
          )}
          {shown.length === 0 ? (
            <p className="muted">No stat by that name here.</p>
          ) : (
            <div className="period-stat-grid">
              {shown.map((board) => (
                <article key={board.id} className="period-stat">
                  <header className="period-stat-head">
                    <h3 className="period-stat-key truncate" title={board.key}>
                      {board.name}
                    </h3>
                    <span className="period-stat-total" title="Everybody's together">
                      {formatTypedValue(board.total, board.valueType)}
                    </span>
                  </header>
                  <BoardRows rows={board.rows} valueType={board.valueType} serverRef={serverRef} />
                  {board.count > board.rows.length && (
                    <footer className="period-stat-foot">
                      <button type="button" className="button quiet small" onClick={() => setOpened(board.id)}>
                        Show all {board.count.toLocaleString()}
                      </button>
                    </footer>
                  )}
                </article>
              ))}
            </div>
          )}
          {shown.length < found.length && (
            <button type="button" className="button ghost small period-boards-more" onClick={() => setAll(true)}>
              Show {found.length - shown.length} more {found.length - shown.length === 1 ? "stat" : "stats"}
            </button>
          )}
        </div>
      )}
    </Card>
  );
}

/** One stat in full: everybody who moved it. */
function OpenBoard({
  board,
  period,
  serverRef,
  onClose,
}: {
  board: Board;
  period: PeriodDetail;
  serverRef: string;
  onClose: () => void;
}) {
  const { data, error, reload } = useApi<PeriodDetail>(
    serverPath(serverRef, `/periods/${period.id}`),
    { entity_type: board.type, stat: board.key },
    { refreshMs: period.is_open ? REFRESH_MS : 0 },
  );
  const rows = data?.counters ?? board.rows;
  return (
    <div className="period-board-open">
      <div className="period-board-open-head">
        <button type="button" className="button ghost small" onClick={onClose} autoFocus>
          Back to every stat
        </button>
        <h3>{board.name}</h3>
        <span className="muted">
          {board.typeName}, {formatTypedValue(board.total, board.valueType)} together
        </span>
      </div>
      {error && <ErrorBox error={error} onRetry={reload} />}
      <article className="period-stat">
        <BoardRows rows={rows} valueType={board.valueType} serverRef={serverRef} numbered />
      </article>
      {rows.length < board.count && data && <p className="muted">The first {rows.length} of {board.count.toLocaleString()}.</p>}
    </div>
  );
}

function BoardRows({
  rows,
  valueType,
  serverRef,
  numbered = false,
}: {
  rows: Counter[];
  valueType: string | null | undefined;
  serverRef: string;
  numbered?: boolean;
}) {
  // the bar is next to this stat's own leader: a share of the sum would be a sliver on a stat fifty players moved
  const top = Math.max(...rows.map((row) => Math.abs(row.value)), 0);
  return (
    <ol className="period-stat-rows">
      {rows.map((row, index) => (
        <li key={row.entity_id}>
          {numbered && <span className="period-stat-place muted">{index + 1}</span>}
          <Thumb
            src={row.image}
            name={row.name ?? row.target_name ?? "?"}
            size="xs"
            rounded={row.entity_type === "player"}
            fit={row.image_fit === "cover" ? "cover" : "contain"}
          />
          {row.target_name && row.entity_type ? (
            <Link
              className="truncate"
              to={
                row.entity_type === "player"
                  ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
                  : `/servers/${serverRef}/types/${row.entity_type}/${encodeURIComponent(row.target_name)}`
              }
            >
              {row.name ?? row.target_name}
            </Link>
          ) : (
            <span className="truncate">{row.name ?? "—"}</span>
          )}
          <span className="spacer" />
          <span className="period-stat-value">{formatTypedValue(row.value, valueType)}</span>
          <span
            className="period-stat-bar"
            aria-hidden="true"
            style={{ "--share": top > 0 ? Math.abs(row.value) / top : 0 } as CSSProperties}
          />
        </li>
      ))}
    </ol>
  );
}
