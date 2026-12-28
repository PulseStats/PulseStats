/**
 * The players of a server, ranked by what they are actually ranked by.
 *
 * This page used to be a directory — who connected most recently, and how many times. That is not what anybody
 * opens a stats site for: they open it to see who is good. So the default order is the server's own ranking
 * stat (`Server.main_stat`, the same one `!top` uses in game), every row carries the type's main stats, and each
 * one shows which way it has been moving over the last week — green up, red down, nothing at all for a player
 * no period recorded a change for. "Recently seen" is still one option in the sort, not the premise of the page.
 *
 * Every filter is a query the API narrows, never a filter applied to the page after it arrived: otherwise the
 * pager would still offer pages the filter removed, and anything past the first page would be invisible to it.
 *
 * The day picker turns the same page into the ranking of one day — today, or any of the 28 before it that the
 * daemon has a daily period for (`GET .../players/daily`): who gained the most on it, each column being what that
 * stat gained that day rather than what it stands at. The advanced filters describe a player's whole history, so
 * they belong to "All time" and are put away while a day is ranked. The day's table is the all-time one's (the
 * admin's ranking columns, or the defaults): each stat is what it gained that day, and the playtime, the active
 * playtime and the sessions are that day's own.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type {
  BarSpec,
  BarStyle,
  DailyRanking,
  DailyRankingRow,
  EntityTypeDetail,
  InfoColumn,
  ListedStat,
  Page,
  PlayerRow,
  StatColumn,
  TrendMeta,
} from "../api/types";
import {
  ColumnBar,
  RankingColumnsEditor,
  columnKey,
  orderedColumns,
  withBar,
  withPictures,
  type ColumnRef,
  type OrderedColumn,
  type PlannedColumn,
} from "../components/RankingColumns";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import {
  AdvancedSearch,
  Badge,
  Card,
  ErrorBox,
  Field,
  OnlineDot,
  Pager,
  SearchInput,
  Spinner,
  StatCell,
  Table,
  type SortState,
  Thumb,
  formatAgo,
  formatDuration,
  formatValue,
} from "../components/ui";

import { imageSource } from "../components/ui";
import { useFavouriteHolders } from "../components/FavouriteOf";
import { favouriteLabel } from "../components/Favourites";
import { SearchPicker } from "../components/SearchPicker";
import { ExtraColumnsButton, ExtraColumnsPanel, extraOptions, readExtra, useExtraPanel, writeExtra } from "../components/ExtraColumns";
import Podium from "../components/Podium";
interface Filters {
  online: "" | "true" | "false";
  /** #300: "" is the server's choice (RankingShowBots: no bots by default), or with / without / only them */
  bots: "" | "with" | "without" | "only";
  minSessions: string;
  seenSince: string;
  seenBefore: string;
  /** #340: the new players of a window, by when they first joined */
  joinedSince: string;
  joinedBefore: string;
  /** only who has this as their favourite: "weapon:ak47" */
  favourite: string;
  order: "desc" | "asc";
}

const NO_FILTERS: Filters = {
  online: "",
  bots: "",
  minSessions: "",
  seenSince: "",
  seenBefore: "",
  joinedSince: "",
  joinedBefore: "",
  favourite: "",
  order: "desc",
};

/** The page's search as URL fields (#271): what a link to it carries. */
const PLAYERS_SEARCH = {
  q: "",
  sort: "stat",
  stat: "",
  day: "",
  /** of a day: "" who gained or lost the stat, "all" everybody who played, "unchanged" who did neither */
  who: "",
  online: "",
  bots: "",
  sessions: "",
  seen_since: "",
  seen_before: "",
  joined_since: "",
  joined_before: "",
  favourite: "",
  /** the columns the reader added (ExtraColumns): "damage_total,info:country" */
  cols: "",
  order: "desc",
  /** "Go to page" (#342): the ranking opened at the page that holds this player (a target name). */
  around: "",
  /** the page of the table, so a link and the Back button keep it: the row it starts at */
  offset: "",
};

/** The page's `stats` columns, and how each trend beside them was measured. */
interface PlayersPayload extends Page<PlayerRow> {
  stats?: StatColumn[];
  /** the infos an admin put in the players' ranking table (data.ranking_columns) */
  infos?: InfoColumn[];
  /** the order of every column: stats, infos and the page's own playtime / activity / last seen */
  columns?: ColumnRef[];
  ranked_by?: string | null;
  trend?: TrendMeta;
  trend_days?: number | null;
  /** the columns an admin drew with a bar (data.ranking_bars), and how */
  bars?: Record<string, BarStyle>;
  /** what the server's ranking leaves out (RankingShowBots, RankingInactiveDays; 0 days = nobody) */
  ranking_rules?: { hide_bots: boolean; inactive_days: number };
}

/** `info:country`: by one of their infos, from its column's header */
type InfoSort = `info:${string}`;
type Sort = "stat" | "last_seen" | "first_joined" | "name" | "playtime" | "active_playtime" | "activity" | InfoSort;
const SORTS: Sort[] = ["stat", "last_seen", "first_joined", "name", "playtime", "active_playtime", "activity"];

type DaySort = Sort | "sessions";
const DAY_SORTS: DaySort[] = [...SORTS, "sessions"];

function isSort<S extends DaySort>(value: string, known: S[]): value is S {
  return known.includes(value as S) || /^info:\w+$/.test(value);
}

function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

function statOf(player: { stats?: ListedStat[] }, key: string): ListedStat | undefined {
  return (player.stats ?? []).find((stat) => stat.stat_key === key);
}

/**
 * A day of the picker as a reader says it. The dates are UTC days — a daily period opens at midnight UTC — so
 * "Today" is today's UTC date, and the others are printed as that date in the reader's own format.
 */
function dayLabel(day: string): string {
  const now = Date.now();
  const iso = (time: number) => new Date(time).toISOString().slice(0, 10);
  if (day === iso(now)) return "Today";
  if (day === iso(now - 86_400_000)) return "Yesterday";
  const date = new Date(`${day}T00:00:00Z`);
  return Number.isNaN(date.getTime())
    ? day
    : date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
}

/** A day's gain, signed and coloured the way a profile's Daily tab shows one. */
function Gain({ value }: { value: unknown }) {
  const amount = typeof value === "number" ? value : 0;
  return (
    <span className={amount > 0 ? "daily-gain up" : amount < 0 ? "daily-gain down" : "daily-gain"}>
      {amount > 0 ? "+" : ""}
      {formatValue(amount)}
    </span>
  );
}

export default function PlayersPage({
  group,
  heading,
}: { group?: { type: string; target: string }; heading?: ReactNode } = {}) {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  // the whole search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(PLAYERS_SEARCH);
  const search = url.q;
  const setSearch = (value: string) => setUrl({ q: value, around: "" });
  const around = url.around;
  // the ranking is the point of the page; "stat" is the server's own main stat unless one is named.
  // "Go to page" (?around=) only exists in the ranking (#645): a link that also carries another sort opens it anyway
  const sort: Sort = around ? "stat" : isSort(url.sort, SORTS) ? url.sort : "stat";
  // the API takes an info apart from the other orders (?sort_info=)
  const infoSort = sort.startsWith("info:") ? sort.slice(5) : undefined;
  const setSort = (value: Sort) => setUrl({ sort: value });
  // which stat `sort=stat` ranks by. Empty = the server's own main stat, which is what the page opens on.
  const statKey = url.stat;
  const setStatKey = (value: string) => setUrl({ stat: value });
  const filters: Filters = {
    online: url.online === "true" || url.online === "false" ? url.online : "",
    bots: url.bots === "with" || url.bots === "without" || url.bots === "only" ? url.bots : "",
    minSessions: url.sessions,
    seenSince: url.seen_since,
    seenBefore: url.seen_before,
    joinedSince: url.joined_since,
    joinedBefore: url.joined_before,
    favourite: url.favourite,
    order: url.order === "asc" ? "asc" : "desc",
  };
  const setFilters = (next: Filters) =>
    setUrl({
      around: "",
      online: next.online,
      bots: next.bots,
      sessions: next.minSessions,
      seen_since: next.seenSince,
      seen_before: next.seenBefore,
      joined_since: next.joinedSince,
      joined_before: next.joinedBefore,
      favourite: next.favourite,
      order: next.order,
    });
  const offset = Math.max(0, Math.floor(Number(url.offset)) || 0);
  const setOffset = (value: number) => setUrl({ offset: value ? String(value) : "" });
  // "" is all time; a YYYY-MM-DD ranks that day alone
  const day = url.day;
  const setDay = (value: string) => setUrl({ day: value });
  const debounced = useDebounced(search);
  // a day's table sorts by every column it has, its sessions too, from the highest or the lowest
  const daySort: DaySort = isSort(url.sort, DAY_SORTS) ? url.sort : "stat";

  // the columns this reader added to the table (ExtraColumns)
  const extra = readExtra(url.cols);
  const [choosingExtra, toggleExtra, extraDrawn] = useExtraPanel();
  // the days there is something to rank, for the picker: the same endpoint, asked for a single row
  const calendar = useApi<DailyRanking>(serverPath(serverRef, "/players/daily"), { limit: 1 });
  const days = calendar.data?.days ?? [];
  // `group` turns this page into a country's (or a clan's) own: the same columns, trends, privacy and ranking, narrowed
  // to its people. A country has no stat of its own, so its people ARE its content (#152). It narrows the day
  // as well as the all-time listing - a country's "Today" is its own people's today (#231).
  const daily = useApi<DailyRanking>(day ? serverPath(serverRef, "/players/daily") : null, {
    day,
    // a group's own page (#319): a country's, a clan's, any type whose rule groups players
    group_type: group?.type,
    group: group?.target,
    search: debounced || undefined,
    stat: statKey || undefined,
    who: url.who || undefined,
    sort: infoSort ? undefined : daySort,
    sort_info: infoSort,
    order: filters.order,
    columns: extra,
    limit: 50,
    offset,
  });

  const { data, error, loading, reload } = useApi<PlayersPayload>(day ? null : serverPath(serverRef, "/players"), {
    // a group's own page (#319): a country's, a clan's, any type whose rule groups players
    group_type: group?.type,
    group: group?.target,
    // goToPage empties the search, but the debounced copy keeps the old one for a moment: never send both (#645)
    search: around ? undefined : debounced || undefined,
    sort: infoSort ? undefined : sort,
    sort_info: infoSort,
    stat: sort === "stat" ? statKey || undefined : undefined,
    order: filters.order,
    online: filters.online || undefined,
    bots: filters.bots || undefined,
    min_sessions: filters.minSessions || undefined,
    seen_since: asMoment(filters.seenSince),
    seen_before: asMoment(filters.seenBefore),
    joined_since: asMoment(filters.joinedSince),
    joined_before: asMoment(filters.joinedBefore),
    favourite: filters.favourite || undefined,
    columns: extra,
    // "Go to page" (#342): the API picks the page of the ranking that holds them, so no offset goes with it
    around: around || undefined,
    limit: 50,
    offset: around ? undefined : offset,
  });
  // what the players prefer, for the "Their favourite" filter: every weapon, team and map somebody does
  const favourites = useFavouriteHolders(serverRef, day ? null : undefined);
  const preferred = favourites
    .flatMap((holders) => holders.entities.map((entity) => ({ holders, entity })))
    .find(({ holders, entity }) => `${holders.group}:${entity.target_name}` === filters.favourite);
  // the admin's editor of the table's columns (data.ranking_columns): the player type's stats and infos to pick from
  const [editingColumns, setEditingColumns] = useState(false);
  const playerType = useApi<EntityTypeDetail>(
    editingColumns || extraDrawn ? serverPath(serverRef, "/entity-types/player") : null,
  );

  const activeFilters = useMemo(
    () =>
      [
        filters.online,
        filters.bots,
        filters.minSessions,
        filters.seenSince,
        filters.seenBefore,
        filters.joinedSince,
        filters.joinedBefore,
        filters.favourite,
        filters.order === "asc" ? "asc" : "",
      ]
        .filter(Boolean).length,
    [url],
  );

  /**
   * "Go to page" (#342): a player found by a search or a filter, shown among their neighbours. The link drops the
   * search and every filter and names the player (`?around=`); the API answers with the page of the ranking that
   * holds them, which is scrolled to and marked. Paging on from there leaves it, back to an ordinary listing.
   */
  const searching = Boolean(debounced || activeFilters) && !around;
  const shownOffset = around && data ? data.offset : offset;
  function goToPage(targetName: string) {
    setUrl({
      q: "",
      online: "",
      bots: "",
      sessions: "",
      seen_since: "",
      seen_before: "",
      joined_since: "",
      joined_before: "",
      favourite: "",
      order: "desc",
      sort: "stat",
      stat: sort === "stat" ? statKey : "",
      around: targetName,
      offset: "",
    });
  }
  useEffect(() => {
    if (!around || !data) return;
    document.getElementById(`player-row-${around}`)?.scrollIntoView({ block: "center" });
  }, [around, data]);

  function change<K extends keyof Filters>(key: K, value: Filters[K]) {
    setFilters({ ...filters, [key]: value });
    setOffset(0);
  }

  // a server whose players have no rankable stat cannot be ranked: the API says so, and the page falls back to
  // the listing it used to be instead of showing the visitor an error about a sort they never chose
  useEffect(() => {
    // not for "Go to page": its 400 is about the player asked for, and last_seen would only add a second error (#645)
    if (sort === "stat" && !around && error?.status === 400) setSort("last_seen");
  }, [sort, around, error]);

  // another server's days are not this one's - but the day a link opened with is this server's
  const shownServer = useRef(serverRef);
  useEffect(() => {
    if (shownServer.current === serverRef) return;
    shownServer.current = serverRef;
    setDay("");
  }, [serverRef]);

  const sensitive = can("players.view_sensitive");
  // a day is ranked through the same table: the same columns, each stat what it gained that day
  const ranking: PlayersPayload | DailyRanking | null | undefined = day ? daily.data : data;
  const columns = ranking?.stats ?? [];
  const trend = data?.trend;
  const infoName = (ranking?.infos ?? []).find((info) => info.info_key === infoSort)?.display_name ?? infoSort;
  const ranked = (day ? daily.data?.ranked_by : data?.ranked_by) ?? null;
  const statColumn = (column: (typeof columns)[number]) => ({
    label: column.display_name,
    align: "right" as const,
    // a computed stat (a KPD) sorts too: the API computes it for the whole listing and orders by that
    sort: column.stat_key,
  });
  const statCell = (player: PlayerRow, column: (typeof columns)[number]) => {
    const stat = statOf(player, column.stat_key);
    if (day) {
      const value = stat?.value ?? (column.stat_key === ranked ? (player as DailyRankingRow).value : undefined);
      return (
        <td key={column.stat_key} className="numeric">
          {column.is_derived ? (
            value === null || value === undefined ? "—" : formatValue(value)
          ) : column.stat_key === ranked ? (
            <strong>
              <Gain value={value} />
            </strong>
          ) : (
            <Gain value={value} />
          )}
        </td>
      );
    }
    return (
      <td key={column.stat_key} className="numeric">
        {stat ? <StatCell stat={stat} trend={trend} /> : "—"}
      </td>
    );
  };

  /**
   * Clicking a column header orders the listing by it.
   *
   * The API has two ways of saying "order by": `sort=last_seen|first_joined|name` for the columns that are
   * properties of a player, and `sort=stat&stat=<key>` for the ranked ones. A reader clicking "Kills" does not
   * know or care which kind it is, so one handler decides from the key itself — a stat column's key is in
   * `columns`, everything else is a plain sort.
   */
  const statKeys = new Set(columns.map((column) => column.stat_key));

  // the table's columns, in the order the admin chose (data.ranking_columns) or the defaults: the rank, the
  // player, the ranked stat, playtime, activity, the other stats, last seen, sessions, IP. An API that does not
  // say lays them out that way itself. The rank only means something while the list is ranked, and an IP is staff's.
  const builtinRef = (key: string) => ({ kind: "builtin" as const, key });
  const laidOut: OrderedColumn[] = ranking?.columns
    ? orderedColumns(ranking)
    : [
        builtinRef("rank"),
        builtinRef("image"),
        builtinRef("name"),
        ...columns.slice(0, 1).map((stat) => ({ kind: "stat" as const, key: stat.stat_key, stat })),
        builtinRef("active_playtime"),
        builtinRef("activity"),
        ...columns.slice(1).map((stat) => ({ kind: "stat" as const, key: stat.stat_key, stat })),
        builtinRef("last_seen"),
      ];
  // the stat a day is ranked by leads it even when the admin left it out of the table: it is what the rank says
  const dailyStat = day ? daily.data?.stat : null;
  const allColumns: OrderedColumn[] =
    dailyStat && !laidOut.some((column) => column.kind === "stat" && column.key === dailyStat.stat_key)
      ? (() => {
          const at = laidOut.findIndex((column) => column.kind === "builtin" && column.key === "name");
          const lead = { kind: "stat" as const, key: dailyStat.stat_key, stat: dailyStat as StatColumn };
          return [...laidOut.slice(0, at + 1), lead, ...laidOut.slice(at + 1)];
        })()
      : laidOut;
  const tableColumns = allColumns.filter(
    (column) =>
      !(column.kind === "builtin" && ((column.key === "rank" && sort !== "stat" && !infoSort && !day) || (column.key === "ip" && !sensitive))),
  );
  const planned = withPictures(tableColumns);
  // the podium: the first three of the plain ranking (no search, no filter, its first page, best first)
  const podium =
    !day && !group && sort === "stat" && !searching && !around && shownOffset === 0 && filters.order !== "asc"
      ? (data?.items ?? []).slice(0, 3)
      : [];
  // the columns drawn with a bar (data.ranking_bars): each cell gets its row's, the Activity column its own bar
  const shownBars: Record<string, BarStyle> = ranking?.bars ?? {};
  // the days the Activity bar's tooltip counts (Website page, Website.ActivityDays)
  const activityWindow = (ranking as { activity_days?: number } | null | undefined)?.activity_days ?? 14;
  const barred = (player: PlayerRow, column: PlannedColumn, index: number) => {
    const key = columnKey(column);
    const cell = cellOf(player, column, index);
    return key === "@activity" ? cell : withBar(cell, shownBars[key], player.bars?.[key]);
  };
  const headOf = (column: PlannedColumn) => {
    if (column.kind === "stat") return statColumn(column.stat);
    if (column.kind === "info") return { label: column.info.display_name, sort: `info:${column.key}` };
    return builtinHead(column);
  };
  const builtinHead = (column: PlannedColumn) => {
    switch (column.key) {
      case "rank":
        return { label: "#", align: "right" as const };
      case "name":
        return { label: "Player", sort: "name", numeric: false };
      case "image":
        return { label: "" };
      case "target_name":
        return { label: "SteamID" };
      case "created":
        return { label: "First joined", sort: "first_joined" };
      case "playtime":
        return { label: "Playtime", align: "right" as const, sort: "playtime" };
      case "active_playtime":
        return { label: "Active playtime", align: "right" as const, sort: "active_playtime" };
      case "activity":
        return { label: "Activity", sort: "activity" };
      case "sessions":
        // of a day only: how many there ever were is no order the all-time listing has
        return { label: "Sessions", align: "right" as const, sort: day ? "sessions" : undefined };
      case "ip":
        return { label: "IP" };
      default:
        return { label: "Last seen", sort: "last_seen" };
    }
  };
  const cellOf = (player: PlayerRow, column: PlannedColumn, index: number) => {
    if (column.kind === "stat") return statCell(player, column.stat);
    if (column.kind === "info") {
      const info = (player.infos ?? []).find((one) => one.info_key === column.key);
      const blank = info?.value === null || info?.value === undefined || info.value === "";
      const target = column.info.entity_type && typeof info?.value === "string" ? info.value : null;
      const href = target
        ? column.info.entity_type === "player"
          ? `/servers/${serverRef}/players/${encodeURIComponent(target)}`
          : `/servers/${serverRef}/types/${encodeURIComponent(column.info.entity_type ?? "")}/${encodeURIComponent(target)}`
        : null;
      return (
        <td key={`info-${column.key}`} className="muted wrap">
          {blank ? (
            "—"
          ) : href ? (
            // an info that names an entity: its picture beside its name (a player's badge, their country's flag)
            <Link to={href} className="info-link">
              {info!.image && <img className="info-icon" src={imageSource(info!.image)} alt="" />}
              {info!.display ?? formatValue(info!.value)}
            </Link>
          ) : (
            formatValue(info!.value)
          )}
        </td>
      );
    }
    const profile = `/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`;
    switch (column.key) {
      case "rank":
        return (
          <td key="rank" className="numeric muted">
            {day ? (player as DailyRankingRow).rank : shownOffset + index + 1}
          </td>
        );
      case "image":
        return (
          <td key="image" className="shrink">
            <Link to={profile} title={player.name}>
              <Thumb src={player.image} name={player.name} size="xs" rounded />
            </Link>
          </td>
        );
      case "name":
        return (
          <td key="name">
            <span className="cell-main">
              {column.withImage && <Thumb src={player.image} name={player.name} size="xs" rounded />}
              <Link to={profile} className="truncate" title={player.target_name}>
                {player.name}
              </Link>
              {player.is_online && <OnlineDot online label="" />}
              {player.hide_profile && <Badge tone="warn">hidden profile</Badge>}
              {player.hide_rank && <Badge>unranked</Badge>}
              {/* left out by the server's ranking (a bot, not seen for months): a search still finds them */}
              {player.ranked === false && !player.hide_rank && (
                <Badge>{/^bot/i.test(player.target_name) ? "bot · not ranked" : "inactive · not ranked"}</Badge>
              )}
              {/* a search's row, read among its neighbours in the whole ranking (#342) */}
              {searching && !day && player.ranked !== false && (
                <button
                  type="button"
                  className="button ghost small"
                  title="Open the ranking at the page they are on"
                  onClick={() => goToPage(player.target_name)}
                >
                  Go to page
                </button>
              )}
            </span>
          </td>
        );
      case "target_name":
        return (
          <td key="target_name" className="mono">
            <Link to={profile} className="muted">
              {player.target_name}
            </Link>
          </td>
        );
      case "created":
        return (
          <td key="created" className="muted">
            {formatAgo(player.first_joined)}
          </td>
        );
      case "playtime":
        return (
          <td key="playtime" className="numeric nowrap">
            {formatDuration(player.playtime)}
          </td>
        );
      case "active_playtime":
        return (
          <td key="active_playtime" className="numeric nowrap" title="Time spent playing: not AFK, not spectating">
            {formatDuration(player.active_playtime)}
          </td>
        );
      case "activity":
        // the admin's own way of counting it (data.ranking_bars), else how long ago they were last here (#315)
        return (
          <td key="activity">
            {shownBars["@activity"] ? (
              <ColumnBar percent={player.bars?.["@activity"]} style={shownBars["@activity"]} label="Activity" />
            ) : (
              <ActivityBar percent={player.activity ?? 0} days={player.active_days ?? 0} window={activityWindow} />
            )}
          </td>
        );
      case "sessions":
        return (
          <td key="sessions" className="numeric">
            {player.sessions_count}
          </td>
        );
      case "ip":
        return (
          <td key="ip" className="muted mono">
            {player.ip || "—"}
          </td>
        );
      default:
        return (
          <td key="last_seen" className="muted">
            {formatAgo(player.last_seen)}
          </td>
        );
    }
  };
  const sortState: SortState = {
    by: sort === "stat" ? statKey || ranked : sort,
    desc: filters.order !== "asc",
    onSort: (by, desc) => {
      if (by && statKeys.has(by)) {
        setSort("stat");
        setStatKey(by);
      } else if (by) {
        setSort(by as Sort);
      }
      setFilters({ ...filters, order: desc ? "desc" : "asc" });
      setOffset(0);
    },
  };

  // a day sorts by any of its columns too, both ways: a stat's header ranks by what it gained that day
  const sortDay = (by: string) => {
    setUrl(allColumns.some((column) => column.kind === "stat" && column.key === by) ? { sort: "stat", stat: by } : { sort: by });
    setOffset(0);
  };
  const dailySort: SortState = {
    by: daySort === "stat" ? (daily.data?.ranked_by ?? null) : daySort,
    desc: filters.order !== "asc",
    onSort: (by, desc) => {
      if (by) sortDay(by);
      setUrl({ order: desc ? "desc" : "asc" });
    },
  };

  // the button and the panel of the reader's own columns, on the table of a day and on the all-time one
  const extraButton = <ExtraColumnsButton count={extra.length} open={choosingExtra} onToggle={toggleExtra} />;
  const extraPanel = playerType.data && (
    <ExtraColumnsPanel
      open={choosingExtra}
      options={extraOptions({ stats: playerType.data.stats, infos: playerType.data.infos, isPlayer: true, sensitive })}
      shown={laidOut.map(columnKey)}
      value={extra}
      onChange={(next, added) => {
        const stat = added && playerType.data!.stats.some((one) => one.stat_key === added);
        // a stat is added to be ranked by: the top of it comes first
        setUrl({ cols: writeExtra(next), ...(stat ? { sort: "stat", stat: added, order: "desc", around: "" } : {}) });
        if (stat) setOffset(0);
      }}
    />
  );

  return (
    <>
      {heading !== undefined ? (
        heading
      ) : (
        <header className="page-head">
          <div>
            <h1>Players</h1>
            {day ? (
              <p>
                {(daily.data?.total ?? 0).toLocaleString()} player(s) ranked for {dayLabel(day)}
                {daily.data?.stat && (
                  <>
                    {daySort === "stat" ? " · by what they gained in " : " · sorted by "}
                    <strong>
                      {daySort === "stat" ? daily.data.stat.display_name : infoSort ? infoName : daySort.replace("_", " ")}
                    </strong>
                  </>
                )}
              </p>
            ) : (
              <p>
                {(data?.total ?? 0).toLocaleString()} player(s){activeFilters || debounced ? " match" : " known"} on{" "}
                {serverRef}
                {/* a link from a weapon's page opens here: say what the list is narrowed to, and let go of it */}
                {filters.favourite && (
                  <>
                    {" · "}
                    {preferred ? favouriteLabel(preferred.holders) : "favourite"}{" "}
                    <strong>{preferred?.entity.name ?? filters.favourite.split(":").slice(1).join(":")}</strong>{" "}
                    <button type="button" className="button quiet small" onClick={() => change("favourite", "")}>
                      Show everybody
                    </button>
                  </>
                )}
                {infoSort && (
                  <>
                    {" · ranked by "}
                    <strong>{infoName}</strong>
                  </>
                )}
                {sort === "stat" && ranked && columns.length > 0 && (
                  <>
                    {" · ranked by "}
                    <strong>{columns.find((column) => column.stat_key === ranked)?.display_name ?? ranked}</strong>
                  </>
                )}
                {/* who the ranking leaves out, and that a search still finds them (RankingInactiveDays) */}
                {!debounced && (data?.ranking_rules?.inactive_days ?? 0) > 0 && (
                  <span className="muted">
                    {" · players away "}
                    {data!.ranking_rules!.inactive_days}
                    {"+ days are hidden (a search finds them)"}
                  </span>
                )}
              </p>
            )}
          </div>
          {can("definitions.manage") && (
            <div className="row">
              <button type="button" className="button ghost" onClick={() => setEditingColumns(true)}>
                Ranking table
              </button>
            </div>
          )}
        </header>
      )}
      {editingColumns && playerType.data && (
        <RankingColumnsEditor
          open
          onClose={() => setEditingColumns(false)}
          onSaved={day ? daily.reload : reload}
          serverRef={serverRef}
          code="player"
          typeName={playerType.data.display_name}
          isPlayer
          stats={playerType.data.stats}
          infos={playerType.data.infos}
          // what everybody sees, not what this admin added for themselves
          current={laidOut
            .filter((column) => !extra.includes(columnKey(column)))
            .map(({ kind, key }) => ({ kind, key }))}
          chosen={Array.isArray(playerType.data.data?.ranking_columns)}
          bars={((playerType.data.data?.ranking_bars ?? playerType.data.data?.pack_ranking_bars) as
            | Record<string, BarSpec>
            | undefined) ?? {}}
        />
      )}

      <div className="toolbar">
        <SearchInput
          value={search}
          onChange={(next) => {
            setSearch(next);
            setOffset(0);
          }}
          // an old name finds them too, and an address for whoever may see addresses (#778)
          placeholder={sensitive ? "Name, old name, any SteamID or IP" : "Name, old name or any SteamID"}
        />
        {/* the same search on every server and game at once (GlobalSearch), with what was typed so far */}
        {!group && (
          <Link
            to={search.trim() ? `/search?q=${encodeURIComponent(search.trim())}` : "/search"}
            className="button quiet small search-everywhere"
            title="Look for this player on every server"
          >
            Search all servers
          </Link>
        )}
        {days.length > 0 && (
          <select
            className="input input-narrow"
            aria-label="Day"
            value={day}
            onChange={(event) => {
              setDay(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All time</option>
            {days.map((entry) => (
              <option key={entry.day} value={entry.day}>
                {dayLabel(entry.day)}
              </option>
            ))}
          </select>
        )}
        {day && (
          <select
            className="input input-narrow"
            aria-label="Who to show"
            value={url.who}
            onChange={(event) => {
              setUrl({ who: event.target.value });
              setOffset(0);
            }}
          >
            <option value="">Gained or lost</option>
            <option value="all">Everyone who played</option>
            <option value="unchanged">No change</option>
          </select>
        )}
        {day && (
          <select
            className="input input-narrow"
            aria-label="Sort by"
            value={dailySort.by ?? ""}
            onChange={(event) => sortDay(event.target.value)}
          >
            <optgroup label="Gained that day">
              {allColumns.map(
                (column) =>
                  column.kind === "stat" && (
                    <option key={column.key} value={column.key}>
                      {column.stat.display_name}
                    </option>
                  ),
              )}
            </optgroup>
            <optgroup label="The player">
              {allColumns.map(
                (column) =>
                  column.kind === "info" && (
                    <option key={column.key} value={`info:${column.key}`}>
                      {column.info.display_name}
                    </option>
                  ),
              )}
              <option value="active_playtime">Active playtime</option>
              <option value="playtime">Playtime</option>
              <option value="sessions">Sessions</option>
              <option value="activity">Activity</option>
              <option value="last_seen">Last seen</option>
              <option value="first_joined">First joined</option>
              <option value="name">Name</option>
            </optgroup>
          </select>
        )}
        {day && (
          <select
            className="input input-narrow"
            aria-label="Order"
            value={filters.order}
            onChange={(event) => change("order", event.target.value as Filters["order"])}
          >
            <option value="desc">Highest first</option>
            <option value="asc">Lowest first</option>
          </select>
        )}
        {!day && (
          <select
            className="input input-narrow"
            aria-label="Sort by"
            value={sort}
            onChange={(event) => {
              setSort(event.target.value as Sort);
              setOffset(0);
            }}
          >
            {infoSort && <option value={sort}>{infoName}</option>}
            <option value="stat">Ranking</option>
            <option value="last_seen">Last seen</option>
            <option value="first_joined">First joined</option>
            <option value="playtime">Playtime</option>
            <option value="active_playtime">Active playtime</option>
            <option value="activity">Activity</option>
            <option value="name">Name</option>
          </select>
        )}
        {!day && (
          <AdvancedSearch
            activeCount={activeFilters}
            onClear={() => {
              setFilters(NO_FILTERS);
              setOffset(0);
            }}
          >
            {favourites.length > 0 && (
              <Field label="Their favourite" hint="Only the players who prefer this weapon, team, map...">
                <SearchPicker
                  ariaLabel="Their favourite"
                  value={filters.favourite}
                  onChange={(value) => change("favourite", value)}
                  emptyLabel="Anything"
                  searchPlaceholder="Search a weapon, a map…"
                  options={favourites.flatMap((holders) =>
                    holders.entities.map((entity) => ({
                      value: `${holders.group}:${entity.target_name}`,
                      label: entity.name,
                      key: entity.name === entity.target_name ? "" : entity.target_name,
                      group: favouriteLabel(holders),
                      note: entity.players === 1 ? "1 player" : `${entity.players.toLocaleString()} players`,
                    })),
                  )}
                />
              </Field>
            )}
            <Field label="Playing right now">
              <select className="input" value={filters.online} onChange={(event) => change("online", event.target.value as Filters["online"])}>
                <option value="">Anyone</option>
                <option value="true">Only who is online</option>
                <option value="false">Only who is not</option>
              </select>
            </Field>
            <Field label="Bots">
              <select className="input" value={filters.bots} onChange={(event) => change("bots", event.target.value as Filters["bots"])}>
                <option value="">Default ({data?.ranking_rules?.hide_bots === false ? "with bots" : "without bots"})</option>
                <option value="with">With bots</option>
                <option value="without">Without bots</option>
                <option value="only">Only bots</option>
              </select>
            </Field>
            <Field label="At least this many sessions" hint="Who actually plays here, rather than who connected once.">
              <input
                className="input"
                type="number"
                min={1}
                value={filters.minSessions}
                onChange={(event) => change("minSessions", event.target.value)}
              />
            </Field>
            <Field label="Last seen after">
              <input
                className="input"
                type="datetime-local"
                value={filters.seenSince}
                onChange={(event) => change("seenSince", event.target.value)}
              />
            </Field>
            <Field label="Last seen before">
              <input
                className="input"
                type="datetime-local"
                value={filters.seenBefore}
                onChange={(event) => change("seenBefore", event.target.value)}
              />
            </Field>
            <Field label="First joined after" hint="The new players since then (#340).">
              <input
                className="input"
                type="datetime-local"
                value={filters.joinedSince}
                onChange={(event) => change("joinedSince", event.target.value)}
              />
            </Field>
            <Field label="First joined before">
              <input
                className="input"
                type="datetime-local"
                value={filters.joinedBefore}
                onChange={(event) => change("joinedBefore", event.target.value)}
              />
            </Field>
            <Field label="Order">
              <select className="input" value={filters.order} onChange={(event) => change("order", event.target.value as Filters["order"])}>
                <option value="desc">Highest / newest first</option>
                <option value="asc">Lowest / oldest first</option>
              </select>
            </Field>
          </AdvancedSearch>
        )}
        <span className="spacer" />
        <button type="button" className="button ghost small" onClick={day ? daily.reload : reload}>
          Refresh
        </button>
      </div>

      {day ? (
        <Card
          bodyClassName="flush"
          action={
            <div className="row">
              {extraButton}
              {can("definitions.manage") && (
                <button
                  type="button"
                  className="button ghost small"
                  title="Choose this table's columns and their order, for everybody"
                  onClick={() => setEditingColumns(true)}
                >
                  Columns
                </button>
              )}
            </div>
          }
        >
          {extraPanel}
          {daily.error ? (
            <ErrorBox error={daily.error} onRetry={daily.reload} />
          ) : daily.loading && !daily.data ? (
            <Spinner />
          ) : (
            <>
              <Table
                // the all-time table's columns, each stat what it gained that day
                columns={planned.map(headOf)}
                sort={dailySort}
                empty={(daily.data?.items ?? []).length === 0}
              >
                {(daily.data?.items ?? []).map((player, index) => (
                  <tr key={player.id}>{planned.map((column) => barred(player, column, index))}</tr>
                ))}
              </Table>
              <Pager total={daily.data?.total ?? 0} limit={daily.data?.limit ?? 50} offset={offset} onChange={setOffset} />
            </>
          )}
        </Card>
      ) : (
        <>
        {/* the top three of the plain ranking, a podium above the table: who leads, their badge and their score */}
        {podium.length === 3 && (
          <Podium
            label="The top three"
            entries={podium.map((player, index) => {
              const badge = (player.infos ?? []).find((info) => info.info_key === "badge");
              const score = ranked ? statOf(player, ranked) : undefined;
              return {
                key: String(player.id),
                place: index + 1,
                name: player.name,
                image: player.image,
                href: `/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`,
                rounded: true,
                value: score ? (
                  <>
                    {formatValue(score.value)} <span className="muted">{score.display_name}</span>
                  </>
                ) : null,
                extra: badge?.display ? (
                  <span className="podium-badge">
                    {badge.image && <img src={imageSource(badge.image)} alt="" />}
                    {badge.display}
                  </span>
                ) : undefined,
              };
            })}
          />
        )}
        <Card
          bodyClassName="flush"
          action={
            <div className="row">
              {extraButton}
              {can("definitions.manage") && (
                <button
                  type="button"
                  className="button ghost small"
                  title="Choose this table's columns and their order, for everybody"
                  onClick={() => setEditingColumns(true)}
                >
                  Columns
                </button>
              )}
            </div>
          }
        >
          {extraPanel}
          {error ? (
            <ErrorBox error={error} onRetry={reload} />
          ) : loading && !data ? (
            <Spinner />
          ) : (
            <>
              <Table
                // every column in the admin's order (Columns), or the defaults - the player's own included
                columns={planned.map(headOf)}
                sort={sortState}
                empty={(data?.items ?? []).length === 0}
              >
                {(data?.items ?? []).map((player, index) => (
                  <tr
                    key={player.id}
                    id={`player-row-${player.target_name}`}
                    className={around && player.target_name === around ? "row-target" : undefined}
                  >
                    {planned.map((column) => barred(player, column, index))}
                  </tr>
                ))}
              </Table>
              <Pager
                total={data?.total ?? 0}
                limit={data?.limit ?? 50}
                offset={shownOffset}
                onChange={(next) => {
                  if (around) setUrl({ around: "" });
                  setOffset(next);
                }}
              />
            </>
          )}
        </Card>
        </>
      )}
    </>
  );
}

/**
 * How active a player is (#296, #315): full for anyone seen in the last couple of days, 5% less for every day
 * away after that — green until about two weeks away, yellow, then red. The tooltip says on how many of the
 * last 14 days they played.
 */
export function ActivityBar({ percent, days, window = 14 }: { percent: number; days: number; window?: number }) {
  const tone = percent >= 50 ? "high" : percent >= 20 ? "mid" : "low";
  return (
    <span
      className={`activity-bar ${tone}`}
      role="img"
      aria-label={`Activity ${percent}% · played on ${days} of the last ${window} days`}
      title={`Activity ${percent}% · played on ${days} of the last ${window} days`}
    >
      <span style={{ width: `${Math.max(percent, 4)}%` }} />
    </span>
  );
}
