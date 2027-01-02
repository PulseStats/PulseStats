/**
 * One period - a map being played, a day, a week - read the way a match ends: who won it, then the scoreboard.
 *
 * The top is one scene: the map's picture, when it was played, the three best standing beside it and its rounds along
 * the bottom (a day's scene is the maps it was made of). Then the awards, everybody on the
 * scoreboard, and every stat one at a time: a list to pick from and who did the most of it. Two types can have a stat
 * of the same key (the kills of players and of weapons), so the list is of one type.
 *
 * An open period follows the game: it is read again every 30 seconds, and its awards are the ones it WOULD give.
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityTypeSummary, Page, Period, PeriodDetail, PeriodScoreboard } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { AwardGivenCard, Medal, groupGivenAwards } from "../components/Awards";
import { awardLogHref } from "../components/AwardSearch";
import { PeriodTiles, clock, secondsOf } from "../components/PeriodTiles";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  LiveDuration,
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
const SCOREBOARD_ROWS = 10;
const BOARD_ROWS = 12;
/** The maps a day's scene is made of. */
const SCENE_PICTURES = 5;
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
  /** The best of it, all a list needs: the whole of it is asked for when it is picked. */
  best: Counter;
  count: number;
  total: number;
}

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

const many = (count: number, one: string) => `${count.toLocaleString()} ${count === 1 ? one : `${one}s`}`;

function hrefOf(serverRef: string, type: string | null | undefined, target: string | null | undefined): string | null {
  if (!type || !target) return null;
  return type === "player"
    ? `/servers/${serverRef}/players/${encodeURIComponent(target)}`
    : `/servers/${serverRef}/types/${encodeURIComponent(type)}/${encodeURIComponent(target)}`;
}

/** A name, as a link when there is a page behind it. */
function Name({ href, children }: { href: string | null; children: string }) {
  return href ? (
    <Link className="truncate" to={href} title={children}>
      {children}
    </Link>
  ) : (
    <span className="truncate">{children}</span>
  );
}

/** The counters as the stats there are to pick, the ones the type is ranked by first, then the most moved. */
function boardsOf(counters: Counter[], columns: string[]): Board[] {
  // the players' stats in the scoreboard's order: it opens on what they are ranked by
  const place = (board: Board) => {
    const at = board.type === "player" ? columns.indexOf(board.key) : -1;
    return at < 0 ? columns.length : at;
  };
  const boards = new Map<string, Board>();
  for (const row of counters) {
    if (!row.stat_key) continue;
    const id = `${row.entity_type ?? ""}:${row.stat_key}`;
    const board = boards.get(id);
    if (board && board.best.value >= row.value) continue;
    boards.set(id, {
      id,
      type: row.entity_type ?? "",
      typeName: row.entity_type_name ?? row.entity_type ?? "",
      key: row.stat_key,
      name: row.stat_name ?? row.stat_key,
      valueType: row.value_type,
      headline: row.is_headline ?? false,
      best: row,
      count: row.stat_count ?? 0,
      total: row.stat_total ?? 0,
    });
  }
  return [...boards.values()].sort(
    (a, b) => place(a) - place(b) || Number(b.headline) - Number(a.headline) || b.count - a.count || a.name.localeCompare(b.name),
  );
}

export default function PeriodPage() {
  const { serverRef = "", periodId = "" } = useParams();
  const [live, setLive] = useState(false);
  const refresh = { refreshMs: live ? REFRESH_MS : 0 };
  const path = serverPath(serverRef, `/periods/${periodId}`);
  const { data, error, loading, reload } = useApi<PeriodDetail>(path, { per_stat: 1 }, refresh);
  const scores = useApi<PeriodScoreboard>(`${path}/scoreboard`, undefined, refresh);
  const inside = useApi<Page<Period>>(serverPath(serverRef, "/periods"), { parent_id: periodId, limit: 100 }, refresh);
  const open = data?.is_open ?? false;
  useEffect(() => setLive(open), [open]);

  if (loading && !data) return <Spinner />;
  if (error && !data) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  // An open period has no stored awards yet, only what it WOULD give; a closed one has the real ones. Either
  // way the page wants them per award rather than per placing (groupGivenAwards).
  const given = groupGivenAwards(data.is_open ? (data.pending_awards ?? []) : (data.awards ?? []));
  // the API answers the last one first
  const within = [...(inside.data?.items ?? [])].reverse();
  // a map's are its rounds, about that same map: the strip under the scene. A day's are the maps played in it
  const parts = within.filter((one) => one.scope_target_name === data.scope_target_name);
  const plays = within.filter((one) => one.scope_target_name !== data.scope_target_name);

  return (
    <div className="match-page">
      <Scene period={data} awards={given.length} scores={scores.data} rounds={data.scope_target_name ? parts : []} plays={plays} serverRef={serverRef} />

      {(plays.length > 0 || (!data.scope_target_name && parts.length > 0)) && (
        <section aria-labelledby="period-plays">
          <h2 className="match-title" id="period-plays">
            {plays.length > 0 ? "What was played" : "Day by day"}
          </h2>
          <PeriodTiles
            periods={plays.length > 0 ? plays : parts}
            serverRef={serverRef}
            nameOf={(one) => one.scope?.name ?? one.scope_target_name ?? day(one.started_at)}
          />
        </section>
      )}

      {given.length > 0 && (
        <section aria-labelledby="period-awards">
          <div className="match-title-row">
            <h2 className="match-title" id="period-awards">
              {data.is_open ? "Awards if it ended now" : "Awards"}
            </h2>
            {!data.is_open && <Link to={awardLogHref(serverRef, { period_id: data.id })}>Open in the awards log</Link>}
          </div>
          <div className="award-given-grid match-awards">
            {given.map((entry) => (
              <AwardGivenCard key={entry.award_key} given={entry} serverRef={serverRef} />
            ))}
          </div>
        </section>
      )}

      <Scoreboard key={`scores-${data.id}`} period={data} first={scores.data} serverRef={serverRef} />
      <Stats key={`stats-${data.id}`} period={data} columns={(scores.data?.columns ?? []).map((one) => one.stat_key)} serverRef={serverRef} />
    </div>
  );
}

/** The top of the page: what was played and when, the three best of it, and its rounds. Dark in every theme. */
function Scene({
  period,
  awards,
  scores,
  rounds,
  plays,
  serverRef,
}: {
  period: PeriodDetail;
  awards: number;
  scores: PeriodScoreboard | null;
  rounds: Period[];
  plays: Period[];
  serverRef: string;
}) {
  const { scope } = period;
  const name = scope?.name ?? period.scope_target_name;
  const pictures = scope?.image
    ? [scope.image]
    : [...new Set(plays.map((one) => one.scope?.image).filter((one): one is string => Boolean(one)))].slice(0, SCENE_PICTURES);
  const facts = [many(period.players_count, "player"), rounds.length > 0 ? many(rounds.length, "round") : "",
    plays.length > 0 ? many(plays.length, "map") : "", awards > 0 ? many(awards, "award") : ""].filter(Boolean);
  // the picture leans and the colours behind it move with the pointer (a mouse's: a finger is scrolling)
  const lean = (event: PointerEvent<HTMLElement>) => {
    if (event.pointerType !== "mouse") return;
    const box = event.currentTarget.getBoundingClientRect();
    event.currentTarget.style.setProperty("--lean-x", String((event.clientX - box.left) / box.width - 0.5));
    event.currentTarget.style.setProperty("--lean-y", String((event.clientY - box.top) / box.height - 0.5));
  };
  const straighten = (event: PointerEvent<HTMLElement>) => {
    event.currentTarget.style.removeProperty("--lean-x");
    event.currentTarget.style.removeProperty("--lean-y");
  };
  return (
    <header className={name ? "match" : "match collage"} onPointerMove={lean} onPointerLeave={straighten}>
      <div className="match-backdrop" aria-hidden="true">
        {pictures.map((one) => (
          <SoftImage key={one} src={one} />
        ))}
      </div>
      <SceneNav period={period} serverRef={serverRef} />
      <div className="match-body">
        {scope?.image && <SoftImage className="match-picture" src={scope.image} />}
        <div className="match-text">
          {(name || period.is_open || period.aborted) && (
            <p className="match-kind">
              {period.display_name}
              {period.is_open && <Badge tone="online">Live</Badge>}
              {period.aborted && <Badge tone="warn">Aborted</Badge>}
            </p>
          )}
          <h1>
            {scope?.entity_type ? (
              <Link to={hrefOf(serverRef, scope.entity_type, scope.target_name) ?? ""}>{name}</Link>
            ) : (
              (name ?? day(period.started_at))
            )}
          </h1>
          <p className="match-when">{span(period, !name)}</p>
          <p className="match-facts">
            <strong>
              {period.is_open ? (
                <LiveDuration seconds={period.duration_seconds ?? secondsOf(period)} live withSeconds={false} />
              ) : (
                formatDuration(period.duration_seconds)
              )}
            </strong>
            {facts.map((one) => (
              <span key={one}>{one}</span>
            ))}
          </p>
        </div>
        <Winners scores={scores} serverRef={serverRef} />
      </div>
      {rounds.length > 0 && (
        <ol className="match-rounds" aria-label="Its rounds">
          {rounds.map((one, index) => (
            <li key={one.id} style={{ flexGrow: Math.max(1, secondsOf(one)), "--at": index } as CSSProperties}>
              <Link
                className={one.is_open ? "live" : undefined}
                to={`/servers/${serverRef}/periods/${one.id}`}
                title={`${one.display_name} ${index + 1}, ${clock(one.started_at)}`}
              >
                <span className="truncate">
                  {rounds.length > 12 ? index + 1 : `${one.display_name} ${index + 1}`}
                </span>
                {rounds.length <= 12 && <span>{one.is_open ? "now" : formatDuration(secondsOf(one))}</span>}
              </Link>
            </li>
          ))}
        </ol>
      )}
    </header>
  );
}

/** Around it: what it was a part of, and the one played before and after it there. */
function SceneNav({ period, serverRef }: { period: PeriodDetail; serverRef: string }) {
  const { can } = useAuth();
  const { parent } = period;
  const siblings = useApi<Page<Period>>(
    parent ? serverPath(serverRef, "/periods") : null,
    { parent_id: parent?.id, kind: period.kind, limit: 100 },
  );
  // the server's logs (its chat): each one can be opened at what was said during this period (#273)
  const types = useApi<{ items: EntityTypeSummary[] }>(
    can("definitions.view") ? serverPath(serverRef, "/entity-types") : null,
  );
  const around = siblings.data?.items ?? [];
  const at = around.findIndex((one) => one.id === period.id);
  const beside = (one: Period | undefined, label: string) =>
    at >= 0 &&
    one && (
      <Link className="match-beside" to={`/servers/${serverRef}/periods/${one.id}`}>
        <span>{label}</span>
        <strong className="truncate">{one.scope?.name ?? one.scope_target_name ?? day(one.started_at)}</strong>
      </Link>
    );
  return (
    <nav className="match-nav" aria-label="Around this period">
      <Link to={parent ? `/servers/${serverRef}/periods/${parent.id}` : `/servers/${serverRef}/periods`}>
        {parent
          ? (parent.scope_target_name ?? `${parent.display_name} of ${new Date(parent.started_at).toLocaleDateString(undefined, { day: "numeric", month: "long" })}`)
          : "All periods"}
      </Link>
      {period.scope_target_name && (
        <Link
          to={`/servers/${serverRef}/periods?kind=${encodeURIComponent(period.kind)}&scope=${encodeURIComponent(period.scope_target_name)}`}
        >
          Every time it was played
        </Link>
      )}
      {(types.data?.items ?? [])
        .filter((entityType) => entityType.is_log)
        .map((entityType) => (
          <Link
            key={entityType.code}
            to={`/servers/${serverRef}/types/${encodeURIComponent(entityType.code)}?period_kind=${encodeURIComponent(period.kind)}&period=${period.id}`}
          >
            {entityType.display_name}
          </Link>
        ))}
      {can("players.view") && (
        <Link to={`/servers/${serverRef}/summary?period=${period.id}`} title="A summary of it to print, or to save as a PDF or a CSV">
          Export
        </Link>
      )}
      <span className="spacer" />
      {beside(around[at + 1], "Before")}
      {beside(at > 0 ? around[at - 1] : undefined, "After")}
    </nav>
  );
}

/** The three best by what the server ranks its players by: second, first, third. */
function Winners({ scores, serverRef }: { scores: PeriodScoreboard | null; serverRef: string }) {
  const by = scores?.columns.find((column) => column.stat_key === scores.sort);
  const best = (scores?.items ?? []).slice(0, 3).filter((row) => by && (row.values[by.stat_key] ?? 0) > 0);
  if (!by || best.length === 0) return null;
  const places = [1, 0, 2].filter((index) => index < best.length);
  return (
    <ol className="match-winners" aria-label={`The best by ${by.display_name}`}>
      {places.map((index) => (
        <li key={best[index].target_name} className={`place-${index + 1}`}>
          <span className="match-face">
            <Thumb src={best[index].image} name={best[index].name} size="lg" rounded />
            <Medal rank={index + 1} />
          </span>
          <Name href={hrefOf(serverRef, "player", best[index].target_name)}>{best[index].name}</Name>
          <span className="match-score">
            {formatTypedValue(best[index].values[by.stat_key], by.type)} <span>{by.display_name.toLowerCase()}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

/**
 * Rows that slide to their new place when the table is sorted by something else, or the game moves somebody up: each
 * one starts from where it was. `ordered` is what their order comes from. Returns the ref of the row of that key.
 */
function useMovingRows(ordered: unknown) {
  const rows = useRef(new Map<string, HTMLTableRowElement>());
  const places = useRef(new Map<string, number>());
  useLayoutEffect(() => {
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const next = new Map<string, number>();
    for (const [key, row] of rows.current) {
      const top = row.offsetTop;
      const before = places.current.get(key);
      next.set(key, top);
      if (still || before === undefined || before === top || typeof row.animate !== "function") continue;
      row.animate([{ transform: `translateY(${before - top}px)` }, { transform: "none" }], {
        duration: 420,
        easing: "cubic-bezier(0.2, 0.8, 0.2, 1)",
      });
    }
    places.current = next;
  }, [ordered]);
  return (key: string) => (row: HTMLTableRowElement | null) => {
    if (row) rows.current.set(key, row);
    else rows.current.delete(key);
  };
}

/** Everybody who was there by what they gained; the best of each column stands out. */
function Scoreboard({ period, first, serverRef }: { period: PeriodDetail; first: PeriodScoreboard | null; serverRef: string }) {
  const { can } = useAuth();
  const [sort, setSort] = useState<{ by: string; desc: boolean } | null>(null);
  const [all, setAll] = useState(false);
  const sorted = useApi<PeriodScoreboard>(
    sort ? serverPath(serverRef, `/periods/${period.id}/scoreboard`) : null,
    { sort: sort?.by, order: sort?.desc === false ? "asc" : "desc" },
    { refreshMs: period.is_open ? REFRESH_MS : 0 },
  );
  // sorting asks the daemon again: the table that was there stays until the new one is
  const answer = sort ? sorted.data : first;
  const [shown, setShown] = useState<PeriodScoreboard | null>(first);
  useEffect(() => {
    if (answer) setShown(answer);
  }, [answer]);
  const rowsMoved = useMovingRows(shown);
  if (sorted.error && !shown) return <ErrorBox error={sorted.error} onRetry={sorted.reload} />;
  if (!shown || shown.columns.length === 0) return null;
  const by = shown.sort ?? "";
  const ranked = shown.order === "desc";
  const timed = shown.items.some((row) => (row.seconds ?? 0) > 0);
  const rows = all ? shown.items : shown.items.slice(0, SCOREBOARD_ROWS);
  const top = Math.max(0, ...shown.items.map((row) => row.values[by] ?? 0));
  // everybody at the same number is nobody's best
  const isBest = (key: string, value: number) =>
    value > 0 && value === shown.best[key] && !NO_GLORY.test(key) &&
    shown.items.some((row) => (row.values[key] ?? 0) !== value);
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
        sort={{ by, desc: ranked, onSort: (next, desc) => setSort(next ? { by: next, desc } : null) }}
      >
        {rows.map((row, index) => (
          <tr
            key={row.target_name}
            ref={rowsMoved(row.target_name)}
            // how far from the best of what it is sorted by, washed behind the row
            style={{ "--share": top > 0 ? Math.max(0, row.values[by] ?? 0) / top : 0, "--at": index } as CSSProperties}
          >
            <td className="numeric scoreboard-place">{ranked ? index + 1 : shown.total - index}</td>
            <td>
              <span className="cell-main">
                <Thumb src={row.image} name={row.name} size="sm" rounded />
                <Name href={can("players.view") ? hrefOf(serverRef, "player", row.target_name) : null}>{row.name}</Name>
              </span>
            </td>
            {shown.columns.map((column) => {
              const value = row.values[column.stat_key] ?? 0;
              const best = isBest(column.stat_key, value);
              return (
                <td
                  key={column.stat_key}
                  className={`numeric${best ? " scoreboard-best" : value === 0 ? " scoreboard-none" : ""}${column.stat_key === by ? " scoreboard-by" : ""}`}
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
        <footer className="match-more">
          <button type="button" className="button ghost small" onClick={() => setAll((was) => !was)}>
            {all ? "Show fewer" : `Show all ${shown.items.length} players`}
          </button>
          {shown.total > shown.items.length && (
            <span className="muted">
              The first {shown.items.length} of {shown.total.toLocaleString()}
            </span>
          )}
        </footer>
      )}
    </Card>
  );
}

/** Every stat of it: one type at a time, a stat picked on the left, who did the most of it on the right. */
function Stats({ period, columns, serverRef }: { period: PeriodDetail; columns: string[]; serverRef: string }) {
  const [type, setType] = useState("");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState("");

  const boards = boardsOf(period.counters, columns);
  if (boards.length === 0) return null;
  const types = [...new Map(boards.map((board) => [board.type, board.typeName])).entries()]
    .map(([code, name]) => ({ value: code, label: name, count: boards.filter((board) => board.type === code).length }))
    // the players first, then what has the most to say
    .sort((a, b) => Number(b.value === "player") - Number(a.value === "player") || b.count - a.count);
  const chosen = types.some((one) => one.value === type) ? type : types[0].value;
  const needle = search.trim().toLowerCase();
  const ofType = boards.filter((board) => board.type === chosen);
  const found = ofType.filter((board) => !needle || `${board.name} ${board.key}`.toLowerCase().includes(needle));
  const board = found.find((one) => one.id === picked) ?? found[0];

  return (
    <Card
      title="Every stat"
      className="stat-explorer"
      bodyClassName="flush"
      action={
        types.length > 1 && (
          <Tabs
            asSwitch
            wrap
            label="Stats of"
            value={chosen}
            onChange={(next) => {
              setType(next);
              setSearch("");
            }}
            options={types}
          />
        )
      }
    >
      <div className="stat-explorer-body">
        <div className="stat-explorer-list">
          {ofType.length > 8 && <SearchInput value={search} onChange={setSearch} placeholder="Find a stat" />}
          <ul>
            {found.map((one) => (
              <li key={one.id}>
                <button type="button" aria-pressed={one.id === board?.id} onClick={() => setPicked(one.id)}>
                  <span className="truncate">{one.name}</span>
                  <span className="truncate">{one.best.name ?? one.best.target_name}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
        {board ? (
          <StatRanking key={board.id} board={board} period={period} serverRef={serverRef} />
        ) : (
          <p className="muted stat-ranking">No stat by that name here.</p>
        )}
      </div>
    </Card>
  );
}

function StatRanking({ board, period, serverRef }: { board: Board; period: PeriodDetail; serverRef: string }) {
  const [all, setAll] = useState(false);
  const { data, error, reload } = useApi<PeriodDetail>(
    serverPath(serverRef, `/periods/${period.id}`),
    { entity_type: board.type, stat: board.key },
    { refreshMs: period.is_open ? REFRESH_MS : 0 },
  );
  const rows = data?.counters ?? [board.best];
  const top = Math.max(...rows.map((row) => Math.abs(row.value)), 0);
  return (
    <section className="stat-ranking" aria-label={board.name}>
      <header>
        <h3>{board.name}</h3>
        <span className="muted">{formatTypedValue(board.total, board.valueType)} in all</span>
      </header>
      {error && <ErrorBox error={error} onRetry={reload} />}
      <ol>
        {(all ? rows : rows.slice(0, BOARD_ROWS)).map((row, index) => (
          <li key={row.entity_id} style={{ "--at": Math.min(index, BOARD_ROWS) } as CSSProperties}>
            <span className="stat-ranking-place">{index + 1}</span>
            <Thumb
              src={row.image}
              name={row.name ?? row.target_name ?? "?"}
              size="xs"
              rounded={row.entity_type === "player"}
              fit={row.image_fit === "cover" ? "cover" : "contain"}
            />
            <Name href={hrefOf(serverRef, row.entity_type, row.target_name)}>{row.name ?? row.target_name ?? "—"}</Name>
            <span className="stat-ranking-bar" aria-hidden="true">
              <i style={{ "--share": top > 0 ? Math.abs(row.value) / top : 0 } as CSSProperties} />
            </span>
            <span className="stat-ranking-value">{formatTypedValue(row.value, board.valueType)}</span>
          </li>
        ))}
      </ol>
      {rows.length > BOARD_ROWS && (
        <button type="button" className="button ghost small" onClick={() => setAll((was) => !was)}>
          {all ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </section>
  );
}
