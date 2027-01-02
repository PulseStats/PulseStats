/**
 * One entity type: its ranking, its entities, the definitions behind them, and the JSON a game pack would hold.
 *
 * The leaderboard tab without a stat uses the one the daemon itself ranks by (`main_player_stat` for players, the
 * `is_main` leaderboard stat otherwise) — the same list as `!top` in game.
 *
 * The definitions tab is the schema editor: add or replace a stat (with its rules), an info, or an entity. The
 * two things it refuses to offer are renaming a key and deleting a stat without saying what that destroys — both
 * because the stored values are found by the key and nothing else.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type {
  CombinedStat,
  EntityRow,
  InfoColumn,
  EntityTypeDetail,
  EntityTypeSummary,
  FavouriteHolders,
  InfoDefinition,
  LeaderboardRow,
  ListedStat,
  BarSpec,
  BarStyle,
  Page,
  Period,
  StatColumn,
  StatDefinition,
  TrendMeta, Section } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { ExtraColumnsButton, ExtraColumnsPanel, extraOptions, readExtra, useExtraPanel, writeExtra } from "../components/ExtraColumns";
import { FavouriteCount, useFavouriteHolders } from "../components/FavouriteOf";
import { favouriteLabel } from "../components/Favourites";
import { useUrlState } from "../hooks/useUrlState";
import FavouritesEditor from "../components/FavouritesEditor";
import InfoFilters, { isSetInfoFilter } from "../components/InfoFilters";
import LinksEditor from "../components/LinksEditor";
import {
  RankingColumnsEditor,
  columnKey,
  decodeColumn,
  orderedColumns,
  withBar,
  withPictures,
  type ColumnRef,
  type OrderedColumn,
  type PlannedColumn,
} from "../components/RankingColumns";
import { useRuleReference } from "../components/RuleBuilder";
import { SearchPicker, infoOptions, statOptions } from "../components/SearchPicker";
import { EntityDialog, EntityMediaDialog, InfoDialog, StatDialog } from "../components/SchemaForms";
import CategoriesEditor from "../components/CategoriesEditor";
import { IconEdit, IconPlus, IconTrash } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  JsonBlock,
  OnlineDot,
  Pager,
  SearchInput,
  Spinner,
  StatCell,
  Table,
  Tabs,
  type Column,
  type SortState,
  Thumb,
  Trend,
  formatAgo,
  formatDate,
  formatTypedValue,
  formatValue,
  useConfirm,
  useToast,
} from "../components/ui";

import { imageSource } from "../components/ui";
import PeriodFilter from "../components/PeriodFilter";
import Podium from "../components/Podium";
/** `stats` is the type's main stats, carried on every row of a listing: the columns a ranking shows beside it. */
/** The sort key of a country listing's player-stat column: `players.<stat_key>`, sent as `?players_stat=`. */
const PLAYERS_SORT = "players.";
/** The sort key of a country listing's Players column (#269): sent as `?by_players_count=true`. */
const PLAYERS_COUNT_SORT = "players_count";

/** The sort key of the info a type of groups is ranked by (what a badge needs, `ranked_by_info`). */
const INFO_SORT = "info:";
/** The sort key of a "Favourite of" column: ranked by how many players prefer each one (`?sort_favourite=`). */
const FAVOURITE_SORT = "favourite:";

/** The tooltip of a combined value: how it was put together, and what it is per player when it is a sum. */
function combinedTitle(combined: CombinedStat | undefined): string | undefined {
  if (!combined) return undefined;
  if (combined.aggregate === "formula") return `${combined.display_name}, computed from all of its players' totals`;
  if (combined.aggregate === "max") return `${combined.display_name}: the latest of all of its players`;
  const average = combined.average != null ? `, ${formatTypedValue(combined.average, combined.type)} per player` : "";
  return `${combined.display_name}: all of its players together${average}`;
}

function statOf(row: { stats?: ListedStat[] }, key: string): ListedStat | undefined {
  return (row.stats ?? []).find((stat) => stat.stat_key === key);
}

type Tab = "ranking" | "entities" | "definitions" | "json";

/** The filters of the entities tab. Each one is a query the API narrows, so `total` and the pager follow. */
interface Filters {
  minValue: string;
  maxValue: string;
  createdSince: string;
  createdBefore: string;
  /** An exact match on one info: `infoKey` names it, `infoValue` is what it must hold. */
  infoKey: string;
  infoValue: string;
  /** Only what was created while this period was open (#273): its kind, then which one of that kind. */
  periodKind: string;
  period: string;
  order: "desc" | "asc";
}

/** The entities tab's search as URL fields (#271), and the definitions tab's (`find`). */
const ENTITIES_SEARCH = {
  q: "",
  find: "",
  min: "",
  max: "",
  since: "",
  before: "",
  info: "",
  info_value: "",
  /** Conditions on its infos (InfoFilters), `key:op:value` a line. */
  infos: "",
  /** The chat of one map, one day, one week (#273): the period's kind and its id. */
  period_kind: "",
  period: "",
  order: "desc",
  /** "Go to message" (#272): the id of the row the whole listing is opened at. */
  around: "",
  /** Only the entities of one filter sub-type of this type (#319): the Nemesis maps. */
  subtype: "",
  /** the columns the reader added (ExtraColumns): "damage,info:slot" */
  cols: "",
};

const NO_FILTERS: Filters = {
  minValue: "",
  maxValue: "",
  createdSince: "",
  createdBefore: "",
  infoKey: "",
  infoValue: "",
  periodKind: "",
  period: "",
  order: "desc",
};

/** A date-time field gives `2026-01-31T18:30`; the API wants an instant, and the daemon stores UTC. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

/** Nothing to write in a table: no value, or a moment nothing set (a map with no cooldown), which is no "never". */
function isBlankInfo(info: { value?: unknown; type?: string } | undefined): boolean {
  const value = info?.value;
  return value === null || value === undefined || value === "" || (info?.type === "time" && Number(value) <= 0);
}

export default function EntityTypePage() {
  const { serverRef = "", code: routeCode = "" } = useParams();
  // the search, its filters and the sort are in the URL, so a link carries them (#271)
  const [url, setUrl, params] = useUrlState(ENTITIES_SEARCH);
  const { can } = useAuth();
  // the JSON tab is a schema author's view, not a reader's: see JsonBlock
  const schemaEditor = can("definitions.manage");
  // null = whatever this type's default is; it depends on `detail`, which has not loaded yet here
  // ?tab=definitions opens that tab (a link to a type's definitions); otherwise the page picks its default below
  const [tabState, setTab] = useState<Tab | null>(() => {
    const asked = new URLSearchParams(window.location.search).get("tab");
    return asked === "ranking" || asked === "entities" || asked === "definitions" || asked === "json" ? asked : null;
  });
  const [offset, setOffset] = useState(0);
  const search = url.q;
  // a new search leaves "Go to message" (#297): the API refuses ?around= with any narrowing, so keeping it in the
  // URL broke every search after one until the page was opened again
  const setSearch = (value: string) => setUrl({ q: value, around: "" });
  const filters: Filters = {
    minValue: url.min,
    maxValue: url.max,
    createdSince: url.since,
    createdBefore: url.before,
    infoKey: url.info,
    infoValue: url.info_value,
    periodKind: url.period_kind,
    period: Number(url.period) > 0 ? url.period : "",
    order: url.order === "asc" ? "asc" : "desc",
  };
  const setFilters = (next: Filters) =>
    setUrl({
      min: next.minValue,
      max: next.maxValue,
      since: next.createdSince,
      before: next.createdBefore,
      info: next.infoKey,
      info_value: next.infoValue,
      period_kind: next.periodKind,
      period: next.period,
      order: next.order,
      around: "",
    });
  // the definitions tab has its own search: a type with thirty stats is a page nobody reads top to bottom
  const definitionSearch = url.find;
  // the category tab of the definitions ("" is all of them)
  const [definitionSection, setDefinitionSection] = useState("");
  const setDefinitionSearch = (value: string) => setUrl({ find: value });
  const debounced = useDebounced(search);
  // the advanced search's "sent by" resolves a name on the server (#270): one request per pause, not per key
  const debouncedInfoValue = useDebounced(filters.infoValue);
  // "the maps a leader may nominate": conditions on any info of the type, all of which hold
  const infoFilters = url.infos ? url.infos.split("\n") : [];
  const debouncedInfoFilters = useDebounced(url.infos).split("\n").filter(isSetInfoFilter);
  const around = Number(url.around) > 0 ? url.around : "";
  const extra = readExtra(url.cols);
  const [choosingExtra, toggleExtra, extraDrawn] = useExtraPanel();
  // ranked by one of its infos (a map's cooldown), which a stat then is not
  const infoSort = params.get("sort_info") ?? "";
  // ...or by how many players have each one as their favourite
  const favouriteSort = infoSort ? "" : (params.get("sort_favourite") ?? "");
  const stat = infoSort || favouriteSort ? "" : (params.get("stat") ?? "");
  // countries only: the player stat the listing is ranked by, all of a country's players together (#162)
  const playersStat = params.get("players_stat") ?? "";
  // countries only: ranked by how many players are from each, the Players column's own sort (#269)
  const byPlayersCount = params.get("by_players_count") === "1";
  // groups only: ranked by what one of their members holds on average (the default) or by all of it added up
  const playersHow = params.get("players_how") ?? "";

  const [editingStat, setEditingStat] = useState<StatDefinition | null>(null);
  const [addingStat, setAddingStat] = useState(false);
  const [editingInfo, setEditingInfo] = useState<InfoDefinition | null>(null);
  const [addingInfo, setAddingInfo] = useState(false);
  const [addingEntity, setAddingEntity] = useState(false);
  // the admin's editor of the ranking tables' columns (data.ranking_columns)
  const [editingColumns, setEditingColumns] = useState(false);
  // the row being renamed, from the entities tab: a listing is where somebody notices a wrong name
  const [editingEntity, setEditingEntity] = useState<EntityRow | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  /**
   * A filter sub-type (#331) — the Nemesis maps — has no entities of its own: it is its super type's, narrowed by
   * its rule. Its page is that type's ranking and listing (`?subtype=` on both), under the sub-type's own name,
   * the way the maps' page shows the maps. `code` is then the super type's, which every request and every link
   * of a row below is about.
   */
  const own = useApi<EntityTypeDetail>(serverPath(serverRef, `/entity-types/${encodeURIComponent(routeCode)}`));
  const part = own.data?.code === routeCode && own.data.subtype && !own.data.subtype.groups ? own.data : null;
  const code = part?.subtype?.of ?? routeCode;
  const superType = useApi<EntityTypeDetail>(
    part ? serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}`) : null,
  );
  const type = part ? superType : own;
  // a group's (a country, a clan) members' type, while its table's columns are edited: their stats are columns too
  const membersType = useApi<EntityTypeDetail>(
    (editingColumns || extraDrawn) && own.data?.subtype?.groups
      ? serverPath(serverRef, `/entity-types/${encodeURIComponent(own.data.subtype.of)}`)
      : null,
  );
  const subtypeFilter = part ? part.code : url.subtype;

  /**
   * A type with no rankable stat has no ranking — and chat messages are the type that proves it.
   *
   * They have no stats at all: what was said and who said it are infos, and the only sensible order for them is
   * newest first. An empty "Ranking" tab opening by default on a page of chat was asking a question the data
   * cannot answer. The rule is the type's own, not a code compared here, so any pack whose type carries no
   * leaderboard stat gets the same treatment.
   *
   * It is resolved here rather than next to the markup because the tab decides which requests fire.
   */
  // a computed stat ranks too (the API computes it for every candidate): a type ranked only by a KPD has a tab
  const canRank = (type.data?.stats ?? []).some((definition) => definition.is_leaderboard);
  // a link to a search (#271) opens on the entities, which has the ones no ranking has: a map nobody played. Only what
  // the page was opened with: a search typed on the Ranking tab stays there
  const linkedSearch = useMemo(
    () =>
      Boolean(
        url.q || url.min || url.max || url.since || url.before || url.info_value || url.infos || url.period || url.subtype || around,
      ),
    [routeCode],
  );
  // A group of players - a clan, a badge, a country - is ranked by its members' stats rather than by a stat of its
  // own: its Ranking tab is that listing, best first under a podium, so it reads like every other ranking.
  const groupRanks = !canRank && Boolean(own.data?.subtype?.groups);
  const tab: Tab =
    tabState ?? (type.data ? ((canRank || groupRanks) && !linkedSearch ? "ranking" : "entities") : "ranking");
  // the tabs that read the listing of the entities: Entities, and a group's Ranking
  const listing = tab === "entities" || (groupRanks && tab === "ranking");

  // only the definitions tab and the editors need it, and it is one request per server
  const reference = useRuleReference(serverRef, tab === "definitions");
  // the server's types, for the favourites editor: the ones that keep a breakdown of this type's stats are
  // the second of the two ways a favourite can be decided. Same tab, same one request.
  const allTypes = useApi<{ items: EntityTypeSummary[] }>(
    tab === "definitions" ? serverPath(serverRef, "/entity-types") : null,
  );

  const favouriteHolders = useFavouriteHolders(
    serverRef,
    type.data && !type.data.is_player && can("players.view") && (tab === "ranking" || tab === "entities") ? code : null,
  );

  const ranking = useApi<
    Page<LeaderboardRow> & {
      stat: StatDefinition;
      /** the info it is ranked by instead of the stat (?sort_info=) */
      sorted_by_info?: string | null;
      sorted_by_favourite?: string | null;
      stats?: StatColumn[];
      infos?: InfoColumn[];
      columns?: ColumnRef[];
      trend?: TrendMeta;
      bars?: Record<string, BarStyle>;
    }
  >(
    tab === "ranking" && !groupRanks ? serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/leaderboard`) : null,
    {
      stat: stat || undefined,
      subtype: subtypeFilter || undefined,
      order: filters.order,
      columns: extra,
      sort_info: infoSort || undefined,
      sort_favourite: favouriteSort || undefined,
      // the search and the filters of the Entities tab; what they find keeps its place in the whole ranking
      search: debounced || undefined,
      min_value: stat ? filters.minValue || undefined : undefined,
      max_value: stat ? filters.maxValue || undefined : undefined,
      created_since: asMoment(filters.createdSince),
      created_before: asMoment(filters.createdBefore),
      info_filter: [
        ...debouncedInfoFilters,
        ...(filters.infoKey && debouncedInfoValue.trim() ? [`${filters.infoKey}:is:${debouncedInfoValue.trim()}`] : []),
      ],
      limit: 50,
      offset,
    },
  );
  const entities = useApi<
    Page<EntityRow> & {
      stats?: StatColumn[];
      infos?: InfoColumn[];
      columns?: ColumnRef[];
      trend?: TrendMeta;
      bars?: Record<string, BarStyle>;
      players_stats?: StatColumn[];
      /** The player stat the countries are ranked by, chosen or defaulted by the daemon (#208). */
      players_sorted_by?: string | null;
      /** ...as their average or their total (data.group_ranking, or ?players_how=). */
      players_sorted_how?: "average" | "total" | null;
      /** ...or by how many players each has, or by a number of its own (a badge's `needed`): the type's default. */
      sorted_by_players_count?: boolean;
      sorted_by_info?: string | null;
      sorted_by_favourite?: string | null;
      /** The period the listing is narrowed to with `?period=` (#273), null without one. */
      period?: Period | null;
    }
  >(
    listing ? serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/entities`) : null,
    {
      search: debounced || undefined,
      stat: stat || undefined,
      players_stat: playersStat || undefined,
      by_players_count: byPlayersCount || undefined,
      players_how: playersHow || undefined,
      columns: extra,
      sort_info: infoSort || undefined,
      sort_favourite: favouriteSort || undefined,
      order: filters.order,
      min_value: stat ? filters.minValue || undefined : undefined,
      max_value: stat ? filters.maxValue || undefined : undefined,
      created_since: asMoment(filters.createdSince),
      created_before: asMoment(filters.createdBefore),
      // "only the ones this entity is attached to" — the messages one player sent
      info: filters.infoKey || undefined,
      info_value: filters.infoKey ? debouncedInfoValue.trim() || undefined : undefined,
      info_filter: debouncedInfoFilters,
      // what was said during one period (#273): the API turns it into that period's window of time
      period: tab === "entities" ? filters.period || undefined : undefined,
      subtype: subtypeFilter || undefined,
      // "Go to message": the API picks the page that holds it, so no offset is sent with it
      around: around || undefined,
      limit: 50,
      offset: around ? undefined : offset,
    },
  );

  const activeFilters = useMemo(
    () =>
      [
        stat ? filters.minValue : "",
        stat ? filters.maxValue : "",
        filters.createdSince,
        filters.createdBefore,
        filters.infoKey && filters.infoValue ? filters.infoValue : "",
        filters.period,
        filters.order === "asc" ? "asc" : "",
        ...infoFilters.filter(isSetInfoFilter),
      ].filter(Boolean).length,
    [url, stat],
  );

  /**
   * "Go to message" (#272): a row found by a search, shown among its neighbours. The link drops the search and
   * names the row (`?around=<id>`); the API answers with the page of the whole log that holds it, and that row
   * is scrolled to and marked. Paging on from there leaves it, back to an ordinary listing.
   */
  const shownOffset = around && entities.data ? entities.data.offset : offset;
  useEffect(() => {
    if (!around || !entities.data) return;
    document.getElementById(`entity-row-${around}`)?.scrollIntoView({ block: "center" });
  }, [around, entities.data]);
  function goToPage(next: number) {
    if (around) setUrl({ around: "" });
    setOffset(next);
  }
  /**
   * The periods a log can be narrowed to (#273): what was said on one map, one day, one week. Only for a log and
   * only for a role that may see the periods, the newest 50 of the chosen kind (the open one among them).
   */
  const periodLabel = (period: Period) =>
    period.id === null
      ? `${period.scope_target_name} (every time it was played)`
      : `${period.scope_target_name ? `${period.scope_target_name} · ` : ""}${formatDate(period.started_at)}${
          period.is_open ? " (running)" : ""
        }`;
  // a log narrowed by a search or a filter: each row it found can be opened among what was said around it
  const searchNarrowed = Boolean(debounced) || activeFilters > 0;

  /** Rank by an info - a map's cooldown, a badge's need - instead of by a stat. */
  function setInfoSort(key: string) {
    setUrl({ stat: "", players_stat: "", by_players_count: "", players_how: "", sort_favourite: "", sort_info: key, around: "" });
    setOffset(0);
  }

  /** Rank by how many players have each one as their favourite. */
  function setFavouriteSort(group: string) {
    setUrl({ stat: "", players_stat: "", by_players_count: "", players_how: "", sort_info: "", sort_favourite: group, around: "" });
    setOffset(0);
  }

  function setStat(next: string, nextPlayersStat = "", nextByPlayersCount = false, nextPlayersHow = "") {
    // one ranking at a time: the type's own stat, or (a country) one of its players' stats added up, or (a
    // country) its head count. Written with the search's own hook, so a header click that also flips the order
    // is one URL change and not two that undo each other.
    setUrl({
      stat: next,
      players_stat: nextPlayersStat,
      by_players_count: nextByPlayersCount ? "1" : "",
      // a group's member column is its average or its total: clicking it ranks by that figure
      players_how: nextPlayersHow,
      sort_info: "",
      sort_favourite: "",
    });
    setOffset(0);
  }

  function reloadAll() {
    type.reload();
    if (listing) entities.reload();
    else if (tab === "ranking") ranking.reload();
  }

  async function deleteStat(definition: StatDefinition) {
    const confirmed = await confirm({
      title: `Delete ${definition.display_name}?`,
      body: (
        <>
          <p>
            Every value of <code>{definition.stat_key}</code> goes with the definition: the entities' current
            values, the period counters that recorded it, and the awards given for it.
          </p>
          <p className="muted">This cannot be undone. To stop it from changing instead, remove its rules.</p>
        </>
      ),
      confirmLabel: "Delete the stat and its values",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(
        serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/stats/${encodeURIComponent(definition.stat_key)}`),
      );
      toast.success(`${definition.display_name} deleted`);
      type.reload();
    } catch (caught) {
      toast.failure(`Could not delete ${definition.display_name}`, caught);
    }
  }

  async function deleteInfo(definition: InfoDefinition) {
    const confirmed = await confirm({
      title: `Delete ${definition.display_name}?`,
      body: `Every value of ${definition.info_key} goes with the definition. This cannot be undone.`,
      confirmLabel: "Delete the info and its values",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(
        serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/infos/${encodeURIComponent(definition.info_key)}`),
      );
      toast.success(`${definition.display_name} deleted`);
      type.reload();
    } catch (caught) {
      toast.failure(`Could not delete ${definition.display_name}`, caught);
    }
  }

  /**
   * Delete one entity from the listing.
   *
   * The same request the entity's own page sends, asked from the row instead: the listing is where a junk
   * entity is actually spotted (a weapon a typo invented, a map nobody plays), and making somebody open the
   * page first only to come back to the list was busywork.
   */
  async function deleteEntity(row: EntityRow) {
    const confirmed = await confirm({
      title: `Delete ${row.name}?`,
      body: (
        <>
          <p>
            <code>{row.target_name}</code> is deleted with every value, session and award that belongs to it.
          </p>
          <p className="muted">This cannot be undone.</p>
        </>
      ),
      confirmLabel: "Delete the entity",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(
        serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(row.target_name)}`),
      );
      toast.success(`${row.name} deleted`);
      type.reload();
      entities.reload();
    } catch (caught) {
      toast.failure(`Could not delete ${row.name}`, caught);
    }
  }

  if (type.loading && !type.data) return <Spinner />;
  if (type.error) return <ErrorBox error={type.error} onRetry={type.reload} />;
  if (!type.data) return <Empty />;
  const detail = type.data;
  // the one built-in type whose content is its PEOPLE rather than its own stats: see the Players column
  // ...and a clan, whose members are what it has the same way (#304)
  // ...any type whose data.subtype groups another one's entities (#319), not a list of codes
  const isCountry = Boolean(detail.subtype?.groups);
  // a group ranked per member (the default) or all of them together: the columns show the figure it is ranked by
  const averaged = entities.data?.players_sorted_how === "average";
  // the listing's right-hand column is whatever stat `?stat=` sorts by: its type formats the value in it
  const sortedStatType = detail.stats.find((definition) => definition.stat_key === stat)?.type;
  const sortable = detail.stats;
  const entityHref = (targetName: string) =>
    `/servers/${serverRef}/types/${code}/${encodeURIComponent(targetName)}`;

  // the type's infos as listing columns — the whole content of a chat message, and useful metadata elsewhere
  const infoColumns = entities.data?.infos ?? [];
  // the columns of the two ranking tables, in the order the admin chose (data.ranking_columns) or the defaults
  // the Entities tab: its picture, name, target name and dates are columns like the others; an API that does not
  // send them lays the row out the way it always was
  const listingColumns: OrderedColumn[] = entities.data?.columns
    ? orderedColumns(entities.data)
    : [
        { kind: "builtin", key: "image" },
        { kind: "builtin", key: "name" },
        ...orderedColumns({ stats: entities.data?.stats, infos: entities.data?.infos }),
        { kind: "builtin", key: "created" },
        { kind: "builtin", key: "updated" },
      ];
  // ...and a country's own columns (its head count, its players' stats together) just before the dates
  const listingPlan = withPictures(listingColumns);
  const datesAt = listingPlan.findIndex(
    (column) => column.kind === "builtin" && (column.key === "created" || column.key === "updated"),
  );
  // a group's head count and members' columns are where its columns put them (data.ranking_columns: "@players",
  // "member:<stat>"); an API that does not send them gets them as one block before the dates, as it always was
  const groupPlaced = listingPlan.some(
    (column) => column.kind === "member" || (column.kind === "builtin" && column.key === "players"),
  );
  const entityPlan: (PlannedColumn | { kind: "group"; key: "group" })[] = groupPlaced
    ? listingPlan
    : [
        ...listingPlan.slice(0, datesAt < 0 ? listingPlan.length : datesAt),
        { kind: "group", key: "group" },
        ...(datesAt < 0 ? [] : listingPlan.slice(datesAt)),
      ];
  const entityHeads: Column[] = entityPlan.flatMap((column): Column[] => {
    if (column.kind === "group")
      return [
        // A country counts no stat of its own, so its people are what it has (#152): the head count, and what
        // they did together, each one a way to rank the countries (#162)
        ...(isCountry ? [{ label: "Players", align: "right" as const, sort: PLAYERS_COUNT_SORT }] : []),
        ...(entities.data?.players_stats ?? []).map(
          (stat): Column => ({
            // a counter is shown per member while the groups are ranked by their average
            label: averaged && !stat.is_derived ? `Avg. ${stat.display_name}` : stat.display_name,
            align: "right",
            sort: stat.is_derived ? undefined : `${PLAYERS_SORT}${stat.stat_key}`,
          }),
        ),
      ];
    if (column.kind === "stat") return [{ label: column.stat.display_name, align: "right", sort: column.key }];
    if (column.kind === "info") {
      return [{ label: column.info.display_name, sort: `${INFO_SORT}${column.key}` }];
    }
    if (column.kind === "member")
      return [
        {
          // the figure the admin chose for the column, whatever the groups are ranked by
          label: column.average ? `Avg. ${column.stat.display_name}` : column.stat.display_name,
          align: "right",
          sort: column.stat.is_derived ? undefined : `${PLAYERS_SORT}${column.average ? "avg" : "total"}:${column.key}`,
        },
      ];
    switch (column.key) {
      case "players":
        return [{ label: "Players", align: "right", sort: PLAYERS_COUNT_SORT }];
      case "name":
        return [{ label: "Name" }];
      case "image":
        return [{ label: "" }];
      case "target_name":
        return [{ label: "Target name" }];
      case "created":
        return [{ label: stat || "First seen", align: "right", sort: "created" }];
      case "last_seen":
        return [{ label: "Last seen" }];
      default:
        return [{ label: "Last change" }];
    }
  });
  // "Favourite of", the last column: how many players prefer each one, for a type the pack has a favourite about
  const favouriteHeads: Column[] = favouriteHolders.map((holders) => ({
    label: `${favouriteLabel(holders)} of`,
    align: "right",
    sort: `${FAVOURITE_SORT}${holders.group}`,
  }));
  const favouriteRankedList = Boolean(entities.data?.sorted_by_favourite) && !isCountry;
  const rankedFavourite = favouriteHolders.find((holders) => holders.group === ranking.data?.sorted_by_favourite);
  const preferring = (holders: FavouriteHolders, targetName: string) =>
    holders.entities.find((entity) => entity.target_name === targetName)?.players ?? 0;
  /** A row of the table with its "Favourite of" cells: last, or right after the name while it is ranked by one. */
  const withFavourites = <T,>(plan: { kind: string; key: string }[], cells: T[], favourites: T[], ranked: boolean): T[] => {
    const at = ranked ? plan.findIndex((column) => column.kind === "builtin" && column.key === "name") + 1 : cells.length;
    return [...cells.slice(0, at), ...favourites, ...cells.slice(at)];
  };
  const favouriteCells = (targetName: string) =>
    favouriteHolders.map((holders) => (
      <td key={`favourite-${holders.group}`} className="numeric">
        <FavouriteCount holders={holders} targetName={targetName} serverRef={serverRef} />
      </td>
    ));
  // where the columns are changed: on the table itself, not in the definitions of the stats and infos
  const columnsButton = (
    <div className="row">
      <ExtraColumnsButton count={extra.length} open={choosingExtra} onToggle={toggleExtra} />
      {schemaEditor && (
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
  );
  // ...and what a reader adds for themselves, over the table
  const extraPanel = (
    <ExtraColumnsPanel
      open={choosingExtra}
      options={extraOptions({
        stats: detail.stats,
        infos: detail.infos,
        members: isCountry
          ? (membersType.data?.stats ?? []).filter(
              (one) => one.is_derived || ["int", "float", "duration", "time"].includes(one.type),
            )
          : [],
        isPlayer: detail.is_player,
        isGroup: isCountry,
      })}
      shown={((tab === "ranking" && !groupRanks ? ranking.data?.columns : entities.data?.columns) ?? []).map((ref) =>
        ref.kind === "builtin" && ref.key === "value" && ranking.data ? ranking.data.stat.stat_key : columnKey(ref),
      )}
      value={extra}
      onChange={(next, added) => {
        setUrl({ cols: writeExtra(next), around: "" });
        if (!added) return;
        // a stat is added to be ranked by: the top of it comes first
        if (detail.stats.some((one) => one.stat_key === added)) {
          setStat(added);
          setUrl({ order: "desc" });
        } else if (/^member(_avg)?:/.test(added)) {
          const memberStat = membersType.data?.stats.find((one) => one.stat_key === added.split(":")[1]);
          if (memberStat && !memberStat.is_derived) {
            setStat("", memberStat.stat_key, false, added.startsWith("member_avg:") ? "average" : "total");
            setUrl({ order: "desc" });
          }
        }
      }}
    />
  );
  // the Ranking tab: its rank, picture, name and the ranked stat ("value") are columns like the others; an API that
  // does not send them lays the row out the way it always was
  const rankingColumns: OrderedColumn[] = ranking.data?.columns
    ? orderedColumns(ranking.data)
    : [
        { kind: "builtin", key: "rank" },
        { kind: "builtin", key: "image" },
        { kind: "builtin", key: "name" },
        { kind: "builtin", key: "value" },
        ...orderedColumns({ stats: ranking.data?.stats, infos: ranking.data?.infos }),
        { kind: "builtin", key: "last_seen" },
      ];
  const rankingPlan = withPictures(rankingColumns);
  // the columns an admin drew with a bar (data.ranking_bars): each row's own percentage, counted by the API
  const rankingBars: Record<string, BarStyle> = ranking.data?.bars ?? {};
  const entityBars: Record<string, BarStyle> = entities.data?.bars ?? {};
  /**
   * Can this listing be edited from its rows?
   *
   * The entity page has had "Name and image" and "Delete" in its header all along, but getting there meant
   * finding the row first — and on a type whose rows are named after a plugin's target names, that was a
   * copy-paste of the target name into the address bar. The actions belong where the entity is seen.
   *
   * The server's own type keeps none of them: it holds one entity, the API refuses to delete it, and its name
   * is the server's.
   */
  const rowActions = can("entities.manage") && !detail.is_server;
  // a player and their history take one more permission (the API asks for the same)
  const rowDelete = rowActions && (!detail.is_player || can("players.manage"));

  /**
   * Is this type a **log** rather than a collection of things?
   *
   * Chat messages are the case: nothing ranks them, and the row *is* the content — when it was said, who said
   * it, what they said. Treating each one as an entity never made sense. A single message has no stats to show,
   * no rank to hold and no name of its own; its "profile" would be a page with one line on it, and its target
   * name is a synthetic id the plugin made up. So a log gets no per-row link into an entity page and no "New
   * entity" button, because writing a chat message by hand is not a thing anybody wants to do.
   *
   * **The daemon decides** (`EntityType.is_log`), not this page. The test used to be "no rankable stat, and
   * infos" — which is also exactly what a team or a country looks like before anything counts a stat for one,
   * and those were drawn as logs: no name, no link, no way to edit them. Two things were wrong with asking it
   * here: the panel is not shown the hidden definitions, so a type whose only stat is hidden looks empty to it,
   * and a pack had no way to say "this one really is a log" (`{"is_log": true}`).
   */
  const isLog = detail.is_log;

  /**
   * What the search box says it searches, built from the type's own definitions.
   *
   * It used to read "Name or target name" for every non-player type, which on a page of chat messages is both
   * wrong and discouraging: the message text *is* searched (the API looks inside the string infos), but a reader
   * told only names are matched will never try it. Naming the actual columns is the whole fix.
   */
  const searchPlaceholder = (() => {
    if (detail.is_player) return "Name or SteamID";
    if (!isLog) return "Name or target name";
    // the content first ("message"), then whoever it belongs to ("player name"): both are really searched, and
    // the API resolves the names of the entities an info points at before filtering
    const content = infoColumns
      .filter((column) => !column.entity_type && column.type === "string")
      .map((column) => column.display_name.toLowerCase());
    const who = [...new Set(infoColumns.map((column) => column.entity_type).filter(Boolean))].map(
      (code) => `${code} name`,
    );
    const parts = [...content, ...who];
    return parts.length > 0 ? `Search ${parts.join(" or ")}` : "Search";
  })();

  // the definitions tab's search, over the name, the key and the description of each definition
  const definitionNeedle = definitionSearch.trim().toLowerCase();
  const matchesNeedle = (...parts: (string | null | undefined)[]) =>
    !definitionNeedle || parts.some((part) => (part ?? "").toLowerCase().includes(definitionNeedle));
  const shownDefinitions = {
    stats: detail.stats.filter((definition) =>
      matchesNeedle(definition.display_name, definition.stat_key, definition.description),
    ),
    infos: detail.infos.filter((definition) =>
      matchesNeedle(definition.display_name, definition.info_key, definition.description),
    ),
  };
  // ...in the type's categories, the empty ones left out; the picked category tab narrows them to one
  const definitionSections: Section[] = detail.sections?.length ? detail.sections : [{ key: "general", name: "General", order: 0 }];
  const knownSections = new Set(definitionSections.map((section) => section.key));
  const sectionKeyOf = (definition: { section?: string }) =>
    definition.section && knownSections.has(definition.section) ? definition.section : "general";
  const definitionGroups = definitionSections
    .map((section) => ({
      section,
      stats: shownDefinitions.stats.filter((definition) => sectionKeyOf(definition) === section.key),
      infos: shownDefinitions.infos.filter((definition) => sectionKeyOf(definition) === section.key),
    }))
    .filter((group) => group.stats.length + group.infos.length > 0);
  const visibleDefinitionGroups = definitionSection
    ? definitionGroups.filter((group) => group.section.key === definitionSection)
    : definitionGroups;
  // What the listing is actually ranked by, which for a country with nothing chosen is the server's choice of
  // player stat rather than nothing at all (#208): the API answers it as `players_sorted_by`.
  const sortedByPlayersStat = playersStat || entities.data?.players_sorted_by || "";
  // a group's Ranking (groupRanks): the members' stat it is ranked by, for its title and its podium
  const rankedColumn = (entities.data?.players_stats ?? []).find((one) => one.stat_key === entities.data?.players_sorted_by);
  const rankedByCount = byPlayersCount || Boolean(entities.data?.sorted_by_players_count);
  const rankedInfo = infoColumns.find((column) => column.info_key === entities.data?.sorted_by_info);
  const groupRankingTitle = rankedInfo
    ? `Top by ${rankedInfo.display_name}`
    : rankedByCount
    ? "Top by players"
    : rankedColumn
      ? `Top by ${rankedColumn.display_name}${averaged ? " (per member, on average)" : " (all members together)"}`
      : "Ranking";
  const groupPodiumValue = (row: EntityRow) => {
    const own = rankedInfo && (row.infos ?? []).find((info) => info.info_key === rankedInfo.info_key);
    if (rankedInfo && own) {
      return (
        <>
          {formatTypedValue(own.value, own.type)} <span className="muted">{rankedInfo.display_name}</span>
        </>
      );
    }
    if (rankedByCount || !rankedColumn) {
      const count = row.players_count ?? 0;
      return `${count.toLocaleString()} player${count === 1 ? "" : "s"}`;
    }
    const combined = (row.players_stats ?? []).find((one) => one.stat_key === rankedColumn.stat_key);
    const shown = averaged && combined?.average != null ? combined.average : combined?.value;
    return (
      <>
        {combined ? formatTypedValue(shown, combined.type) : "—"} <span className="muted">{rankedColumn.display_name}</span>
      </>
    );
  };

  /**
   * Clicking a column header orders the listing by it.
   *
   * A stat column becomes `?stat=<key>` (the API orders by that stat's stored value); "First seen" clears it
   * and orders by insertion instead, which is the default a listing of chat messages lives in. Both directions
   * go through the same `order` the advanced search exposes, so the two controls cannot disagree.
   *
   * Which column is marked as the sorted one comes from the answer, not only from the URL: a country listing
   * with nothing chosen is ranked by the players' main stat combined (#208), and reading the URL alone put the
   * mark on "First seen" while the page was ordered by something else entirely.
   */
  const sortState: SortState = {
    by: entities.data?.sorted_by_favourite
      ? `${FAVOURITE_SORT}${entities.data.sorted_by_favourite}`
      : rankedInfo
      ? `${INFO_SORT}${rankedInfo.info_key}`
      : rankedByCount
      ? PLAYERS_COUNT_SORT
      : sortedByPlayersStat
        ? groupPlaced
          ? `${PLAYERS_SORT}${averaged ? "avg" : "total"}:${sortedByPlayersStat}`
          : `${PLAYERS_SORT}${sortedByPlayersStat}`
        : stat || "created",
    desc: filters.order !== "asc",
    onSort: (by, desc) => {
      if (by === PLAYERS_COUNT_SORT) setStat("", "", true);
      else if (by?.startsWith(INFO_SORT)) setInfoSort(by.slice(INFO_SORT.length));
      else if (by?.startsWith(FAVOURITE_SORT)) setFavouriteSort(by.slice(FAVOURITE_SORT.length));
      else if (by?.startsWith(PLAYERS_SORT)) {
        // "players.avg:kills" / "players.total:kills" from a group's member columns, "players.kills" otherwise
        const [how, key] = by.slice(PLAYERS_SORT.length).split(":");
        if (key) setStat("", key, false, how === "avg" ? "average" : "total");
        else setStat("", how);
      }
      else setStat(by && by !== "created" ? by : "");
      setFilters({ ...filters, order: desc ? "desc" : "asc" });
      setOffset(0);
    },
  };

  /**
   * The Ranking tab's headers: clicking a stat ranks the type by it (`?stat=`), clicking it again flips it to the
   * lowest first (`?order=asc`). A computed stat (a KPD) ranks too: the API computes it for every candidate.
   */
  const rankingSort: SortState = {
    by: ranking.data?.sorted_by_favourite
      ? `${FAVOURITE_SORT}${ranking.data.sorted_by_favourite}`
      : ranking.data?.sorted_by_info
      ? `${INFO_SORT}${ranking.data.sorted_by_info}`
      : (ranking.data?.stat.stat_key ?? (stat || null)),
    desc: filters.order !== "asc",
    onSort: (by, desc) => {
      if (by?.startsWith(INFO_SORT)) setInfoSort(by.slice(INFO_SORT.length));
      else if (by?.startsWith(FAVOURITE_SORT)) setFavouriteSort(by.slice(FAVOURITE_SORT.length));
      else setStat(by ?? "");
      setFilters({ ...filters, order: desc ? "desc" : "asc" });
      setOffset(0);
    },
  };

  // an info that points at another entity can be filtered by it: "only the messages this player sent"
  const linkInfos = infoColumns.filter((column) => column.entity_type);
  const filterInfo = linkInfos.find((column) => column.info_key === filters.infoKey) ?? linkInfos[0] ?? null;
  const infoOf = (row: EntityRow, key: string) => (row.infos ?? []).find((info) => info.info_key === key);

  /** Where an info's value points, when it names another entity (a chat message's `player`). */
  const infoHref = (column: InfoColumn, value: unknown): string | null => {
    if (!column.entity_type || typeof value !== "string" || !value) return null;
    if (column.entity_type === "player") return `/servers/${serverRef}/players/${encodeURIComponent(value)}`;
    return `/servers/${serverRef}/types/${encodeURIComponent(column.entity_type)}/${encodeURIComponent(value)}`;
  };

  return (
    <>
      <header className="page-head">
        <div className="row">
          <Thumb src={(part ?? detail).type_image} name={(part ?? detail).display_name} size="lg" />
          <div style={{ minWidth: 0 }}>
            <h1>{(part ?? detail).display_name}</h1>
            {part ? (
              <p>
                <Link to={`/servers/${serverRef}/types`}>entity types</Link> · <code>{part.code}</code> · the{" "}
                {detail.display_name.toLowerCase()} its rule holds
                {entities.data ? ` · ${entities.data.total.toLocaleString()} of them` : ""}
              </p>
            ) : (
              <p>
                <Link to={`/servers/${serverRef}/types`}>entity types</Link> · <code>{detail.code}</code> ·{" "}
                {(detail.entities_count ?? 0).toLocaleString()} entities · {detail.stats_count} stats ·{" "}
                {detail.infos_count} infos
              </p>
            )}
            {/* every type is ranked by something now, not only players: say which, and whether somebody chose
                it or the daemon fell back to it */}
            {/* a sub-type is ranked by its own choice of its super type's stats (#347): the Nemesis maps by
                Nemesis kills while the maps are ranked by boss wipes */}
            {(part ?? detail).main_stat && (
              <p className="muted flush">
                Ranked by <strong>{(part ?? detail).main_stat_display_name ?? (part ?? detail).main_stat}</strong>
                {part
                  ? part.main_stat_choice
                    ? ` (its own ranking: the ${detail.display_name.toLowerCase()} are ranked by ${
                        detail.main_stat_display_name ?? detail.main_stat
                      })`
                    : ` (as the ${detail.display_name.toLowerCase()} are — its own can be chosen from Entity types → Edit)`
                  : detail.main_stat_choice
                    ? ""
                    : " (the default — nothing has been chosen)"}
              </p>
            )}
            {/* what it is a part of (#319): a group of another type's entities, or one filter of them */}
            {(part ?? detail).subtype && (
              <p className="muted flush">
                {(part ?? detail).subtype!.groups ? "Each one is a group of " : "A part of "}
                <Link to={`/servers/${serverRef}/types/${encodeURIComponent((part ?? detail).subtype!.of)}`}>
                  {part ? detail.display_name : (part ?? detail).subtype!.of}
                </Link>{" "}
                · <code>{(part ?? detail).subtype!.rule}</code>
              </p>
            )}
            {url.subtype && !part && (
              <p className="muted flush">
                Only the <code>{url.subtype}</code> ones ·{" "}
                <button type="button" className="button ghost small" onClick={() => setUrl({ subtype: "" })}>
                  Show all
                </button>
              </p>
            )}
          </div>
        </div>
        <div className="row">
          {schemaEditor && !part && !isLog && (
            <button type="button" className="button ghost" onClick={() => setEditingColumns(true)}>
              Ranking table
            </button>
          )}
          {!part && !detail.is_player && !detail.is_server && !isLog && (
            <Can permission="entities.manage">
              <button type="button" className="button" onClick={() => setAddingEntity(true)}>
                <IconPlus /> New entity
              </button>
            </Can>
          )}
        </div>
      </header>

      {editingColumns && (
        <RankingColumnsEditor
          open
          onClose={() => setEditingColumns(false)}
          onSaved={() => {
            type.reload();
            entities.reload();
            ranking.reload();
          }}
          serverRef={serverRef}
          code={code}
          typeName={detail.display_name}
          isPlayer={detail.is_player}
          stats={detail.stats}
          infos={detail.infos}
          // a group: its members' stats that add up (or are computed from ones that do), all of them together
          members={
            isCountry
              ? (membersType.data?.stats ?? []).filter(
                  (one) => one.is_derived || ["int", "float", "duration", "time"].includes(one.type),
                )
              : []
          }
          // what was saved, every column of it: the Ranking tab and the Entities tab each show the ones they have,
          // and starting from one of them dropped the other's on the next save (a Rank added on the Ranking tab
          // was gone after a save from the Entities tab). Nothing saved yet: what the table on screen shows, its
          // "value" being the stat it ranks by.
          current={
            Array.isArray(detail.data?.ranking_columns)
              ? (detail.data.ranking_columns as unknown[]).filter((one): one is string => typeof one === "string").map(decodeColumn)
              : ((tab === "ranking" ? ranking.data?.columns : entities.data?.columns) ??
                  entities.data?.columns ??
                  ranking.data?.columns ??
                  []
                ).filter((ref) => !extra.includes(columnKey(ref))).map(({ kind, key }) =>
                  kind === "builtin" && key === "value" && ranking.data
                    ? { kind: "stat" as const, key: ranking.data.stat.stat_key }
                    : { kind, key },
                )
          }
          chosen={Array.isArray(detail.data?.ranking_columns)}
          // the admin's bars, else the pack's (pack_ranking_bars): saving makes them the admin's
          bars={((detail.data?.ranking_bars ?? detail.data?.pack_ranking_bars) as Record<string, BarSpec> | undefined) ?? {}}
        />
      )}

      <div className="toolbar">
        <Tabs
          label="View"
          idPrefix="entity-type-tab"
          value={tab}
          onChange={(next) => {
            setTab(next);
            setOffset(0);
          }}
          options={[
            // no leaderboard stat, no ranking: see canRank
            ...(canRank || groupRanks ? [{ value: "ranking" as const, label: "Ranking" }] : []),
            { value: "entities", label: "Entities", count: (part ? entities.data?.total : detail.entities_count) ?? undefined },
            { value: "definitions", label: "Definitions", count: detail.stats_count + detail.infos_count },
            // the raw definition is a schema author's tool, and the one view that shows what the page filters:
            // hidden keys, internal flags, whatever a `data` object happens to carry. Not a reader's tab.
            ...(schemaEditor ? [{ value: "json" as const, label: "JSON" }] : []),
          ]}
        />

        {tab === "definitions" && (
          <SearchInput
            value={definitionSearch}
            onChange={setDefinitionSearch}
            placeholder="Find a stat or an info: its name, key or description"
          />
        )}

        {(tab === "entities" || tab === "ranking") && (
          <SearchInput
            value={search}
            onChange={(next) => {
              setSearch(next);
              setOffset(0);
            }}
            placeholder={searchPlaceholder}
          />
        )}

        {(tab === "ranking" || tab === "entities") && sortable.length > 0 && (
          <SearchPicker
            className="input-filter"
            ariaLabel={tab === "ranking" ? "Rank by which stat" : "Sort by which stat"}
            value={infoSort ? `${INFO_SORT}${infoSort}` : favouriteSort ? `${FAVOURITE_SORT}${favouriteSort}` : stat}
            onChange={(next) =>
              next.startsWith(INFO_SORT)
                ? setInfoSort(next.slice(INFO_SORT.length))
                : next.startsWith(FAVOURITE_SORT)
                  ? setFavouriteSort(next.slice(FAVOURITE_SORT.length))
                  : setStat(next)
            }
            emptyLabel={
              tab === "ranking"
                ? (part ? part.main_stat : detail.default_leaderboard_stat)
                  ? `Default (${part ? part.main_stat : detail.default_leaderboard_stat})`
                  : "Default"
                : "Newest first"
            }
            options={[
              ...favouriteHolders.map((holders) => ({
                value: `${FAVOURITE_SORT}${holders.group}`,
                label: `${favouriteLabel(holders)} of the most players`,
                key: "",
                group: "Favourites",
              })),
              ...statOptions(sortable, "Stats"),
              ...infoOptions(detail.infos, "Infos").map((one) => ({ ...one, key: one.value, value: `${INFO_SORT}${one.value}` })),
            ]}
          />
        )}

        {tab === "ranking" && sortable.length > 0 && (
          <select
            className="input input-filter"
            aria-label="Which end of the ranking comes first"
            value={filters.order}
            onChange={(event) => {
              setFilters({ ...filters, order: event.target.value as Filters["order"] });
              setOffset(0);
            }}
          >
            <option value="desc">Highest first</option>
            <option value="asc">Lowest first</option>
          </select>
        )}

        {(tab === "entities" || tab === "ranking") && (
          <AdvancedSearch
            activeCount={activeFilters}
            onClear={() => {
              setFilters(NO_FILTERS);
              setUrl({ infos: "" });
              setOffset(0);
            }}
          >
            {/* An info that points at another entity can be matched exactly, which is how "only the messages
                this player sent" is asked. Offered only when the type has such an info, so a weapon listing
                does not grow a control with nothing to put in it. */}
            {filterInfo && (
              <Field
                label={`Only where ${filterInfo.display_name.toLowerCase()} is`}
                hint={
                  // a name is resolved by the API, the way the search box resolves senders (#270)
                  filterInfo.entity_type === "player"
                    ? "A player's name (or part of it), or their SteamID."
                    : `The ${filterInfo.entity_type} it points at, by name or target name.`
                }
              >
                <input
                  className="input"
                  placeholder={filterInfo.entity_type === "player" ? "Name or SteamID" : "Name or target name"}
                  value={filters.infoValue}
                  onChange={(event) => {
                    setFilters({ ...filters, infoKey: filterInfo.info_key, infoValue: event.target.value });
                    setOffset(0);
                  }}
                />
              </Field>
            )}
            <InfoFilters
              serverRef={serverRef}
              typeCode={code}
              infos={detail.infos}
              value={infoFilters}
              onChange={(next) => {
                setUrl({ infos: next.join("\n"), around: "" });
                setOffset(0);
              }}
            />
            <Field
              label={stat ? `${stat} at least` : "Value at least"}
              hint={stat ? undefined : "Pick a stat above to filter by its value."}
            >
              <input
                className="input"
                type="number"
                disabled={!stat}
                value={filters.minValue}
                onChange={(event) => {
                  setFilters({ ...filters, minValue: event.target.value });
                  setOffset(0);
                }}
              />
            </Field>
            <Field label={stat ? `${stat} at most` : "Value at most"}>
              <input
                className="input"
                type="number"
                disabled={!stat}
                value={filters.maxValue}
                onChange={(event) => {
                  setFilters({ ...filters, maxValue: event.target.value });
                  setOffset(0);
                }}
              />
            </Field>
            {/* the chat of one map, one day, one week (#273): a log's rows are what happened, so "during"
                is a question worth asking of them. The kind first, then which one of that kind. */}
            {isLog && can("periods.view") && (
              <>
                <Field label="During" hint="A map - every time it was played, or one of them - a day, a week… as this server's periods are defined.">
                  <PeriodFilter
                    serverRef={serverRef}
                    value={filters.period}
                    onChange={(next) => {
                      setFilters({ ...filters, period: next, periodKind: "" });
                      setOffset(0);
                    }}
                    currentLabel={entities.data?.period ? periodLabel(entities.data.period) : undefined}
                  />
                </Field>
              </>
            )}
            <Field label="First seen after">
              <input
                className="input"
                type="datetime-local"
                value={filters.createdSince}
                onChange={(event) => {
                  setFilters({ ...filters, createdSince: event.target.value });
                  setOffset(0);
                }}
              />
            </Field>
            <Field label="First seen before">
              <input
                className="input"
                type="datetime-local"
                value={filters.createdBefore}
                onChange={(event) => {
                  setFilters({ ...filters, createdBefore: event.target.value });
                  setOffset(0);
                }}
              />
            </Field>
            {tab === "entities" && (
            <Field label="Order" hint="Applies while a stat is being sorted by.">
              <select
                className="input"
                value={filters.order}
                onChange={(event) => {
                  setFilters({ ...filters, order: event.target.value as Filters["order"] });
                  setOffset(0);
                }}
              >
                <option value="desc">Highest first</option>
                <option value="asc">Lowest first</option>
              </select>
            </Field>
            )}
          </AdvancedSearch>
        )}
      </div>

      {/* each tab arrives the way a page does (.page-enter), keyed by the tab so it plays per tab */}
      <div role="tabpanel" aria-labelledby={`entity-type-tab-${tab}`} className="page-enter" key={tab}>
        {/* a group's Ranking is the listing's card below: this one would be an empty "Ranking" above it */}
        {tab === "ranking" && !groupRanks && (
          <Card
            title={
              ranking.data
                ? `Top by ${
                    (rankedFavourite && "how many players prefer it") ??
                    (ranking.data.infos ?? []).find((info) => info.info_key === ranking.data!.sorted_by_info)?.display_name ??
                    ranking.data.stat.display_name
                  }`
                : "Ranking"
            }
            action={columnsButton}
            bodyClassName="flush"
          >
            {extraPanel}
            {ranking.error ? (
              <ErrorBox error={ranking.error} onRetry={ranking.reload} />
            ) : ranking.loading && !ranking.data ? (
              <Spinner />
            ) : (
              <>
                {/* the first three, best first, on a podium over the table - as on the players page */}
                {offset === 0 && filters.order !== "asc" && !searchNarrowed && !ranking.data?.sorted_by_info &&
                  (ranking.data?.items ?? []).length >= 3 && (
                  <Podium
                    className="podium-in-card"
                    label={`The top three by ${ranking.data?.stat.display_name ?? "value"}`}
                    entries={(ranking.data?.items ?? []).slice(0, 3).map((row, index) => ({
                      key: row.target_name,
                      place: index + 1,
                      name: row.name,
                      image: row.image ?? detail.image,
                      href: entityHref(row.target_name),
                      rounded: detail.is_player,
                      fit: detail.image_fit,
                      value: (
                        <>
                          {rankedFavourite
                            ? preferring(rankedFavourite, row.target_name).toLocaleString()
                            : formatTypedValue(row.value, ranking.data?.stat.type)}{" "}
                          <span className="muted">
                            {rankedFavourite
                              ? preferring(rankedFavourite, row.target_name) === 1 ? "player" : "players"
                              : ranking.data?.stat.display_name}
                          </span>
                        </>
                      ),
                    }))}
                  />
                )}
                <Table
                  // every column in the admin's order (Columns), or the defaults: the rank, the name, the ranked
                  // stat, the other main stats, the infos the pack put in the ranking (#274), last seen. Every
                  // stat column (the ranked one too) ranks by itself when its header is clicked, computed or not.
                  columns={withFavourites(rankingPlan, rankingPlan.map((column): Column => ({
                    label:
                      column.kind === "stat"
                        ? column.stat.display_name
                        : column.kind === "info"
                          ? column.info.display_name
                          : column.key === "rank"
                            ? "#"
                            : column.key === "name"
                              ? detail.display_name
                              : column.key === "value"
                                ? (ranking.data?.stat.display_name ?? "Value")
                                : column.key === "image"
                                  ? ""
                                  : column.key === "target_name"
                                    ? "Target name"
                                    : column.key === "created"
                                      ? "First seen"
                                      : column.key === "updated"
                                        ? "Last change"
                                        : "Last seen",
                    align:
                      column.kind === "stat" || (column.kind === "builtin" && ["rank", "value"].includes(column.key))
                        ? ("right" as const)
                        : undefined,
                    sort:
                      column.kind === "stat"
                        ? column.key
                        : column.kind === "builtin" && column.key === "value"
                          ? ranking.data?.stat.stat_key
                          : column.kind === "info"
                            ? `${INFO_SORT}${column.key}`
                            : undefined,
                  })), favouriteHeads, Boolean(rankedFavourite))}
                  sort={rankingSort}
                  empty={(ranking.data?.items ?? []).length === 0}
                >
                  {(ranking.data?.items ?? []).map((row) => (
                    <tr key={row.target_name}>
                      {withFavourites(rankingPlan, rankingPlan.map((ordered) => withBar((() => {
                        if (ordered.kind === "builtin") {
                          switch (ordered.key) {
                            case "rank":
                              return (
                                <td key="rank" className="numeric muted">
                                  {row.rank}
                                </td>
                              );
                            case "image":
                              return (
                                <td key="image" className="shrink">
                                  <Link to={entityHref(row.target_name)} title={row.name}>
                                    <Thumb src={row.image ?? detail.image} fit={detail.image_fit} name={row.name} size="xs"
                                      rounded={detail.is_player} />
                                  </Link>
                                </td>
                              );
                            case "name":
                              return (
                                <td key="name">
                                  <span className="cell-main">
                                    {ordered.withImage && (
                                      <Thumb src={row.image ?? detail.image} fit={detail.image_fit} name={row.name}
                                        size="xs" rounded={detail.is_player} />
                                    )}
                                    <Link to={entityHref(row.target_name)} className="truncate">
                                      {row.name}
                                    </Link>
                                    {detail.is_player && row.online && <OnlineDot online label="" />}
                                  </span>
                                </td>
                              );
                            case "value":
                              return (
                                <td key="value" className="numeric">
                                  <span className="stat-cell">
                                    <span className="stat-cell-value">{formatTypedValue(row.value, ranking.data?.stat.type)}</span>
                                    <Trend value={row.trend} days={ranking.data?.trend?.days} basis={ranking.data?.trend?.basis} />
                                  </span>
                                </td>
                              );
                            case "target_name":
                              return (
                                <td key="target_name" className="mono">
                                  <Link to={entityHref(row.target_name)} className="muted">
                                    {row.target_name}
                                  </Link>
                                </td>
                              );
                            case "created":
                            case "updated": {
                              const when = ordered.key === "created" ? row.created_at : row.updated_at;
                              return (
                                <td key={ordered.key} className="muted">
                                  {when ? formatAgo(when) : "—"}
                                </td>
                              );
                            }
                            default:
                              return (
                                <td key={ordered.key} className="muted">
                                  {row.last_seen ? formatAgo(row.last_seen) : "—"}
                                </td>
                              );
                          }
                        }
                        if (ordered.kind === "stat") {
                          const value = statOf(row, ordered.key);
                          return (
                            <td key={ordered.key} className="numeric">
                              {value ? <StatCell stat={value} trend={ranking.data?.trend} /> : "—"}
                            </td>
                          );
                        }
                        // a group's members' columns are its Entities tab's: a Ranking has none
                        if (ordered.kind === "member") return null;
                        const column = ordered.info;
                        const info = (row.infos ?? []).find((one) => one.info_key === column.info_key);
                        const href = infoHref(column, info?.value);
                        const blank = isBlankInfo(info);
                        return (
                          <td key={`info-${column.info_key}`} className="muted wrap">
                            {blank ? (
                              (info?.display ?? "—")
                            ) : href ? (
                              <Link to={href} title={String(info!.value)} className="info-link">
                                {info!.image && <img className="info-icon" src={imageSource(info!.image)} alt="" />}
                                {info!.display ?? formatTypedValue(info!.value, info!.type)}
                              </Link>
                            ) : (
                              formatTypedValue(info!.value, info!.type)
                            )}
                          </td>
                        );
                      })(), rankingBars[columnKey(ordered)], row.bars?.[columnKey(ordered)])), favouriteCells(row.target_name), Boolean(rankedFavourite))}
                    </tr>
                  ))}
                </Table>
                <Pager
                  total={ranking.data?.total ?? 0}
                  limit={ranking.data?.limit ?? 50}
                  offset={offset}
                  onChange={setOffset}
                />
              </>
            )}
          </Card>
        )}

        {listing && (
          <Card
            title={
              tab === "ranking"
                ? groupRankingTitle
                : entities.data?.period
                ? `During ${entities.data.period.display_name.toLowerCase()}${
                    entities.data.period.scope_target_name ? ` · ${entities.data.period.scope_target_name}` : ""
                  }`
                : "All entities"
            }
            action={
              entities.data?.period ? (
                <span className="row nowrap">
                  {entities.data.period.id === null ? (
                    // every period of a kind on one map: no dates of its own, how many times it was played
                    <span className="muted">
                      every time it was played
                      {(entities.data.period as { periods?: number }).periods !== undefined &&
                        ` (${(entities.data.period as { periods?: number }).periods})`}
                    </span>
                  ) : (
                    <>
                      <span className="muted">
                        {formatDate(entities.data.period.started_at)} –{" "}
                        {entities.data.period.ended_at ? formatDate(entities.data.period.ended_at) : "now"}
                      </span>
                      <Link to={`/servers/${serverRef}/periods/${entities.data.period.id}`}>the period</Link>
                    </>
                  )}
                  <button
                    type="button"
                    className="button ghost small"
                    onClick={() => {
                      setFilters({ ...filters, period: "", periodKind: "" });
                      setOffset(0);
                    }}
                  >
                    Show all
                  </button>
                </span>
              ) : (
                !isLog && columnsButton
              )
            }
            bodyClassName="flush"
          >
            {!isLog && extraPanel}
            {entities.error ? (
              <ErrorBox error={entities.error} onRetry={entities.reload} />
            ) : entities.loading && !entities.data ? (
              <Spinner />
            ) : (
              <>
                {/* Two shapes, one table. A log — chat messages, where the text and the sender are both infos
                    and there is no stat at all — leads with "When" and then those infos, because that *is* the
                    row. Everything else keeps the name-first listing it had, with its infos as extra columns
                    after its stats. Which one a type is comes from the daemon (`is_log`), so the panel cannot
                    mistake a team for a feed. */}
                {/* a group's Ranking: its first three on a podium over the table, as every other ranking */}
                {tab === "ranking" && !isLog && offset === 0 && filters.order !== "asc" && !searchNarrowed &&
                  (entities.data?.items ?? []).length >= 3 && (
                  <Podium
                    className="podium-in-card"
                    label={`The top three: ${groupRankingTitle}`}
                    entries={(entities.data?.items ?? []).slice(0, 3).map((row, index) => ({
                      key: row.target_name,
                      place: index + 1,
                      name: row.name,
                      image: row.image ?? detail.image,
                      href: entityHref(row.target_name),
                      rounded: detail.is_player,
                      fit: detail.image_fit,
                      value: groupPodiumValue(row),
                    }))}
                  />
                )}
                {isLog ? (
                  <Table
                    columns={[
                      { label: "When", sort: "created" },
                      ...infoColumns.map((column) => ({ label: column.display_name })),
                      ...(searchNarrowed ? [{ label: "" }] : []),
                    ]}
                    sort={sortState}
                    empty={(entities.data?.items ?? []).length === 0}
                  >
                    {(entities.data?.items ?? []).map((row) => (
                      <tr
                        key={row.id}
                        id={`entity-row-${row.id}`}
                        className={around && String(row.id) === around ? "row-target" : undefined}
                      >
                        <td className="muted nowrap" title={formatDate(row.created_at)}>
                          {formatAgo(row.created_at)}
                        </td>
                        {infoColumns.map((column) => {
                          const info = infoOf(row, column.info_key);
                          const href = infoHref(column, info?.value);
                          const blank = isBlankInfo(info);
                          return (
                            <td key={column.info_key} className={column.entity_type ? "nowrap" : "wrap"}>
                              {blank ? (
                                <span className="muted">{info?.display ?? "—"}</span>
                              ) : href ? (
                                // the name on screen, the target name in the link and the tooltip: a column of
                                // SteamIDs is not a chat log anybody can read
                                <Link to={href} title={String(info!.value)} className="info-link">
                                  {info!.image && <img className="info-icon" src={imageSource(info!.image)} alt="" />}
                                  {info!.display ?? formatTypedValue(info!.value, info!.type)}
                                </Link>
                              ) : (
                                formatTypedValue(info!.value, info!.type)
                              )}
                            </td>
                          );
                        })}
                        {searchNarrowed && (
                          <td className="shrink nowrap">
                            <Link
                              to={`/servers/${serverRef}/types/${encodeURIComponent(code)}?around=${row.id}`}
                              title="Open the whole log at this row, with what came before and after it"
                            >
                              Go to message
                            </Link>
                          </td>
                        )}
                      </tr>
                    ))}
                  </Table>
                ) : (
                  <Table
                    // every column in the admin's order (Columns), or the defaults: the picture and the name, the
                    // target name (not a player's: their SteamID is noise beside their nicknames, the profile has
                    // it), the main stats, the infos, first seen and last change. A country's own columns (#152,
                    // #162) come before the dates, and the admin's badge and actions close the row.
                    columns={[
                      // a group's block is several heads: nothing is a favourite of a group, so they stay last there
                      ...withFavourites(entityPlan, entityHeads, favouriteHeads, favouriteRankedList),
                      // the "in memory" badge: a schema author's column (#224)
                      ...(schemaEditor ? [{ label: "" }] : []),
                      ...(rowActions ? [{ label: "" }] : []),
                    ]}
                    sort={sortState}
                    empty={(entities.data?.items ?? []).length === 0}
                  >
                    {(entities.data?.items ?? []).map((row) => (
                      <tr
                        key={row.id}
                        id={`entity-row-${row.id}`}
                        className={around && String(row.id) === around ? "row-target" : undefined}
                      >
                        {withFavourites(entityPlan, entityPlan.map((ordered) => withBar((() => {
                          if (ordered.kind === "group") {
                            return [
                              ...(isCountry
                                ? [
                                    <td key="players-count" className="numeric">
                                      <Link to={`${entityHref(row.target_name)}?tab=players`}>
                                        {(row.players_count ?? 0).toLocaleString()}
                                      </Link>
                                    </td>,
                                  ]
                                : []),
                              ...(entities.data?.players_stats ?? []).map((column) => {
                                const combined = (row.players_stats ?? []).find((one) => one.stat_key === column.stat_key);
                                const shown = averaged && combined?.average != null ? combined.average : combined?.value;
                                return (
                                  <td key={`players-${column.stat_key}`} className="numeric" title={combinedTitle(combined)}>
                                    {combined ? formatTypedValue(shown, combined.type) : "—"}
                                  </td>
                                );
                              }),
                            ];
                          }
                          if (ordered.kind === "member") {
                            const combined = (row.players_stats ?? []).find((one) => one.stat_key === ordered.key);
                            const shown = ordered.average && combined?.average != null ? combined.average : combined?.value;
                            return (
                              <td key={`member-${ordered.key}`} className="numeric" title={combinedTitle(combined)}>
                                {combined ? formatTypedValue(shown, combined.type) : "—"}
                              </td>
                            );
                          }
                          if (ordered.kind === "builtin" && ordered.key === "players") {
                            return (
                              <td key="players-count" className="numeric">
                                <Link to={`${entityHref(row.target_name)}?tab=players`}>
                                  {(row.players_count ?? 0).toLocaleString()}
                                </Link>
                              </td>
                            );
                          }
                          if (ordered.kind === "builtin") {
                            switch (ordered.key) {
                              case "image":
                                return (
                                  <td key="image" className="shrink">
                                    <Link to={entityHref(row.target_name)} title={row.name}>
                                      <Thumb src={row.image ?? detail.image} fit={detail.image_fit} name={row.name}
                                        size="xs" rounded={detail.is_player} />
                                    </Link>
                                  </td>
                                );
                              case "name":
                                return (
                                  <td key="name">
                                    <span className="cell-main">
                                      {ordered.withImage && (
                                        <Thumb src={row.image ?? detail.image} fit={detail.image_fit} name={row.name}
                                          size="xs" rounded={detail.is_player} />
                                      )}
                                      <Link to={entityHref(row.target_name)} className="truncate">
                                        {row.name}
                                      </Link>
                                      {/* a search's row, among its neighbours in the whole listing (#342), the way
                                          a log's "Go to message" opens one (#272). A country's listing is ranked by
                                          its players, which ?around= does not open, so it has none. */}
                                      {searchNarrowed && !isCountry && (
                                        <Link
                                          to={`/servers/${serverRef}/types/${encodeURIComponent(code)}?around=${row.id}`}
                                          className="button ghost small"
                                          title="Open the whole listing at the page this one is on"
                                        >
                                          Go to page
                                        </Link>
                                      )}
                                    </span>
                                  </td>
                                );
                              case "target_name":
                                // the cell people were copying into the address bar: it is the link itself now
                                return (
                                  <td key="target_name" className="mono">
                                    <Link to={entityHref(row.target_name)} className="muted">
                                      {row.target_name}
                                    </Link>
                                  </td>
                                );
                              case "created":
                                return (
                                  <td key="created" className="numeric">
                                    {stat ? formatTypedValue(row.value, sortedStatType) : formatAgo(row.created_at)}
                                  </td>
                                );
                              case "last_seen":
                                return (
                                  <td key="last_seen" className="muted">
                                    {row.last_seen ? formatAgo(row.last_seen) : "—"}
                                  </td>
                                );
                              default:
                                return (
                                  <td key="updated" className="muted">
                                    {formatAgo(row.updated_at ?? row.created_at)}
                                  </td>
                                );
                            }
                          }
                          if (ordered.kind === "stat") {
                            const value = statOf(row, ordered.key);
                            return (
                              <td key={ordered.key} className="numeric">
                                {value ? <StatCell stat={value} trend={entities.data?.trend} /> : "—"}
                              </td>
                            );
                          }
                          const column = ordered.info;
                          const info = infoOf(row, column.info_key);
                          const href = infoHref(column, info?.value);
                          const blank = isBlankInfo(info);
                          return (
                            <td key={column.info_key} className="muted wrap">
                              {blank ? (
                                (info?.display ?? "—")
                              ) : href ? (
                                <Link to={href} title={String(info!.value)} className="info-link">
                                  {info!.image && <img className="info-icon" src={imageSource(info!.image)} alt="" />}
                                  {info!.display ?? formatTypedValue(info!.value, info!.type)}
                                </Link>
                              ) : (
                                formatTypedValue(info!.value, info!.type)
                              )}
                            </td>
                          );
                        })(), ordered.kind === "group" ? undefined : entityBars[columnKey(ordered)],
                          ordered.kind === "group" ? undefined : row.bars?.[columnKey(ordered)])), favouriteCells(row.target_name), favouriteRankedList)}
                        {schemaEditor && <td>{row.cached && <Badge tone="info">in memory</Badge>}</td>}
                        {rowActions && (
                          <td className="shrink">
                            <div className="row nowrap">
                              <button
                                type="button"
                                className="button quiet small"
                                aria-label={`Edit ${row.target_name}`}
                                onClick={() => setEditingEntity(row)}
                              >
                                <IconEdit />
                              </button>
                              {rowDelete && (
                                <button
                                  type="button"
                                  className="button quiet small"
                                  aria-label={`Delete ${row.target_name}`}
                                  onClick={() => void deleteEntity(row)}
                                >
                                  <IconTrash />
                                </button>
                              )}
                            </div>
                          </td>
                        )}
                      </tr>
                    ))}
                  </Table>
                )}
                <Pager
                  total={entities.data?.total ?? 0}
                  limit={entities.data?.limit ?? 50}
                  offset={shownOffset}
                  onChange={goToPage}
                />
              </>
            )}
          </Card>
        )}

        {tab === "definitions" && (
          <>
            {/* a sub-type's stats and infos are its super type's (#347): a stat added here is one of every map,
                and the sub-type can be ranked by it while the maps keep their own ranking */}
            {part && (
              <div className="notice" role="note">
                The {part.display_name} are {detail.display_name.toLowerCase()}: what is added here is a stat or an
                info of the {detail.display_name.toLowerCase()} (<code>{detail.code}</code>), kept for each of them.
                Rank the {part.display_name} by one of them with their own ranking (Entity types → Edit → Ranked by),
                and the {detail.display_name.toLowerCase()} keep theirs.
              </div>
            )}
            {reference.error && <ErrorBox error={reference.error} onRetry={reference.reload} />}
            {/* the definitions in the type's categories: a tab each, the search across all of them, and a card per
                category with its stats and its infos together (entity/sections.py) */}
            <div className="toolbar definitions-toolbar">
              <Can permission="definitions.manage">
                <button type="button" className="button small" onClick={() => setAddingStat(true)}>
                  <IconPlus /> New stat
                </button>
                <button type="button" className="button ghost small" onClick={() => setAddingInfo(true)}>
                  <IconPlus /> New info
                </button>
              </Can>
              <span className="spacer" />
              <span className="muted">
                {shownDefinitions.stats.length} of {detail.stats.length} stats · {shownDefinitions.infos.length} of{" "}
                {detail.infos.length} infos
              </span>
            </div>
            {definitionGroups.length > 1 && (
              <Tabs
                asSwitch
                wrap
                label="Category"
                value={definitionSection}
                onChange={setDefinitionSection}
                options={[
                  { value: "", label: "All", count: shownDefinitions.stats.length + shownDefinitions.infos.length },
                  ...definitionGroups.map((group) => ({
                    value: group.section.key,
                    label: group.section.name,
                    count: group.stats.length + group.infos.length,
                  })),
                ]}
              />
            )}
            {visibleDefinitionGroups.length === 0 && (
              <Card>
                <Empty>
                  {definitionSearch ? <>Nothing matches “{definitionSearch}”.</> : "This type has no stat or info yet."}
                </Empty>
              </Card>
            )}
            {visibleDefinitionGroups.map(({ section, stats, infos }) => (
              <Card
                key={section.key}
                title={
                  <>
                    {section.name}{" "}
                    <span className="muted definition-counts">
                      {stats.length} {stats.length === 1 ? "stat" : "stats"} · {infos.length}{" "}
                      {infos.length === 1 ? "info" : "infos"}
                    </span>
                  </>
                }
                bodyClassName="flush"
              >
                {stats.length > 0 && (
                  <Table
                    columns={[
                      { label: "Stat" },
                      { label: "Type" },
                      ...(schemaEditor ? [{ label: "Changed by" }] : []),
                      { label: "" },
                    ]}
                  >
                    {stats.map((definition) => (
                      <tr key={definition.id}>
                        <td>
                          <DefinitionName
                            name={definition.display_name}
                            definitionKey={definition.stat_key}
                            description={definition.description}
                            badges={
                              <>
                                {/* one badge: the main stat IS the one the type is ranked by */}
                                {definition.stat_key === detail.main_stat && <Badge tone="info">main · ranked by</Badge>}
                                {definition.is_leaderboard && <Badge>leaderboard</Badge>}
                                {/* flags of the definition, not facts about the stat: a reader has no use for
                                    "derived" or for which scoreboard column a pack asked for (#224) */}
                                {schemaEditor && definition.is_hidden && <Badge tone="warn">hidden</Badge>}
                                {schemaEditor && definition.is_derived && <Badge tone="warn">derived</Badge>}
                                {schemaEditor && definition.scoreboard != null && (
                                  <Badge>{scoreboardBadge(definition.scoreboard)}</Badge>
                                )}
                              </>
                            }
                          />
                        </td>
                        <td className="nowrap">
                          <span className="definition-type">{definition.type}</span>
                          {!definition.is_derived && (
                            <span className="muted definition-sub">from {formatValue(definition.initial)}</span>
                          )}
                        </td>
                        {schemaEditor && (
                          <td className="wrap">
                            <RuleSummary
                              derived={definition.is_derived}
                              formula={definition.formula}
                              events={Object.keys(definition.value_config?.events ?? {})}
                            />
                          </td>
                        )}
                        <td className="shrink">
                          <Can permission="definitions.manage">
                            <div className="row nowrap">
                              <button
                                type="button"
                                className="button quiet small"
                                aria-label={`Edit ${definition.stat_key}`}
                                onClick={() => setEditingStat(definition)}
                              >
                                <IconEdit />
                              </button>
                              <button
                                type="button"
                                className="button quiet small"
                                aria-label={`Delete ${definition.stat_key}`}
                                onClick={() => void deleteStat(definition)}
                              >
                                <IconTrash />
                              </button>
                            </div>
                          </Can>
                        </td>
                      </tr>
                    ))}
                  </Table>
                )}
                {infos.length > 0 && (
                  <Table
                    columns={[
                      { label: "Info" },
                      { label: "Type" },
                      ...(schemaEditor ? [{ label: "Changed by" }] : []),
                      { label: "" },
                    ]}
                  >
                    {infos.map((definition) => (
                      <tr key={definition.id}>
                        <td>
                          <DefinitionName
                            name={definition.display_name}
                            definitionKey={definition.info_key}
                            description={definition.description}
                            badges={
                              <>
                                {schemaEditor && definition.is_hidden && <Badge tone="warn">hidden</Badge>}
                                {schemaEditor && definition.scoreboard != null && (
                                  <Badge>{scoreboardBadge(definition.scoreboard)}</Badge>
                                )}
                                {schemaEditor && definition.ranking != null && (
                                  <Badge>{typeof definition.ranking === "number" ? `ranking #${definition.ranking}` : "ranking"}</Badge>
                                )}
                              </>
                            }
                          />
                        </td>
                        <td className="nowrap">
                          <span className="definition-type">{definition.type}</span>
                          {definition.default !== null && definition.default !== "" && (
                            <span className="muted definition-sub">from {formatValue(definition.default)}</span>
                          )}
                        </td>
                        {schemaEditor && (
                          <td className="wrap">
                            <RuleSummary
                              derived={false}
                              formula={null}
                              events={Object.keys(definition.value_config?.events ?? {})}
                            />
                          </td>
                        )}
                        <td className="shrink">
                          <Can permission="definitions.manage">
                            <div className="row nowrap">
                              <button
                                type="button"
                                className="button quiet small"
                                aria-label={`Edit ${definition.info_key}`}
                                onClick={() => setEditingInfo(definition)}
                              >
                                <IconEdit />
                              </button>
                              <button
                                type="button"
                                className="button quiet small"
                                aria-label={`Delete ${definition.info_key}`}
                                onClick={() => void deleteInfo(definition)}
                              >
                                <IconTrash />
                              </button>
                            </div>
                          </Can>
                        </td>
                      </tr>
                    ))}
                  </Table>
                )}
              </Card>
            ))}
            {/* What this type's profiles prefer, and how each one is worked out. It belongs with the
                definitions because that is what it is - a property of the type, decided from the stats listed
                right below it - and it was previously only writable as raw JSON (#199). */}
            <FavouritesEditor
              serverRef={serverRef}
              detail={detail}
              types={allTypes.data?.items ?? []}
              onSaved={type.reload}
            />
            {/* the rankings every one of its entities' pages shows ("Most FN P90 kills" on the P90) */}
            <LinksEditor serverRef={serverRef} detail={detail} onSaved={type.reload} />
            <Can permission="definitions.manage">
              <details className="stat-group categories-fold">
                <summary>
                  <span className="stat-group-name">Manage the categories</span>
                  <span className="spacer" />
                  <Badge>{(detail.sections ?? []).length}</Badge>
                </summary>
                <div className="stat-group-body">
                  <CategoriesEditor key={JSON.stringify(detail.sections)} serverRef={serverRef} detail={detail} onSaved={type.reload} />
                </div>
              </details>
            </Can>
          </>
        )}

        {tab === "json" && schemaEditor && (
          <Card title="This type, as a game pack would hold it">
            <p className="field-hint">
              The same objects the API takes back: a stat's <code>value_config</code> is its whole rule. This is
              what to copy into <code>games/&lt;game&gt;/</code> to make a type part of a pack.
            </p>
            <JsonBlock
              value={{
                code: detail.code,
                display_name: detail.display_name,
                data: detail.data,
                stats: detail.stats.map((definition) => ({
                  stat_key: definition.stat_key,
                  display_name: definition.display_name,
                  description: definition.description,
                  value_config: definition.value_config,
                  is_main: definition.is_main,
                  is_leaderboard: definition.is_leaderboard,
                  is_hidden: definition.is_hidden,
                })),
                infos: detail.infos.map((definition) => ({
                  info_key: definition.info_key,
                  display_name: definition.display_name,
                  description: definition.description,
                  value_config: definition.value_config,
                  is_hidden: definition.is_hidden,
                })),
              }}
              maxHeight="38rem"
            />
          </Card>
        )}
      </div>

      {confirmDialog}
      {(addingStat || editingStat) && (
        <StatDialog
          serverRef={serverRef}
          entityType={detail}
          existing={editingStat}
          reference={reference.data}
          onClose={() => {
            setAddingStat(false);
            setEditingStat(null);
          }}
          onSaved={() => {
            setAddingStat(false);
            setEditingStat(null);
            type.reload();
          }}
        />
      )}
      {(addingInfo || editingInfo) && (
        <InfoDialog
          serverRef={serverRef}
          entityType={detail}
          existing={editingInfo}
          reference={reference.data}
          onClose={() => {
            setAddingInfo(false);
            setEditingInfo(null);
          }}
          onSaved={() => {
            setAddingInfo(false);
            setEditingInfo(null);
            type.reload();
          }}
        />
      )}
      {editingEntity && (
        <EntityMediaDialog
          path={serverPath(
            serverRef,
            `/entities/${encodeURIComponent(code)}/${encodeURIComponent(editingEntity.target_name)}`,
          )}
          name={editingEntity.name}
          currentName={String(editingEntity.data?.display_name ?? "")}
          currentImage={String(editingEntity.data?.image ?? "")}
          // a player is named by the nickname the daemon reads from every connect: see EntityMediaDialog
          imageOnly={detail.is_player}
          onClose={() => setEditingEntity(null)}
          onSaved={() => {
            setEditingEntity(null);
            entities.reload();
          }}
        />
      )}
      {addingEntity && (
        <EntityDialog
          serverRef={serverRef}
          entityType={detail}
          onClose={() => setAddingEntity(false)}
          onSaved={() => {
            setAddingEntity(false);
            setTab("entities");
            reloadAll();
          }}
        />
      )}
    </>
  );
}

/**
 * A definition's identity as one cell: its name, its key, and what it is.
 *
 * The old table spent a column on the key and another on the display name, which is the same thing written
 * twice and left nothing for the part worth reading. Here the name leads, the key sits under it in the muted
 * monospace every key in the panel uses, the description follows when there is one, and the flags ride along as
 * badges instead of occupying a column of their own.
 */
function DefinitionName({
  name,
  definitionKey,
  description,
  badges,
}: {
  name: string;
  definitionKey: string;
  description?: string | null;
  badges?: ReactNode;
}) {
  return (
    <div className="definition-name">
      <div className="definition-title">
        <strong>{name}</strong>
        {badges}
      </div>
      <code className="muted">{definitionKey}</code>
      {description && <div className="muted definition-note wrap">{description}</div>}
    </div>
  );
}

/**
 * What changes a definition: the events it reacts to, or the formula it is computed from.
 *
 * Events are chips rather than a run-together list of `<code>` tags, because the question being asked is "does
 * this react to player_death" and a chip is what makes that answerable at a glance. A stat nothing changes says
 * so plainly — that is usually a mistake somebody is looking for, not a blank to skip over.
 */
function RuleSummary({
  derived,
  formula,
  events,
}: {
  derived: boolean;
  formula?: string | null;
  events: string[];
}) {
  if (derived) {
    return (
      <span className="definition-formula">
        <code>{formula || "a formula"}</code>
      </span>
    );
  }
  if (events.length === 0) return <span className="muted">nothing yet</span>;
  // a stat moved by twenty events (a player's skill) is a wall of chips: the first few, and how many more
  const shown = events.slice(0, 6);
  const more = events.slice(6);
  return (
    <span className="definition-events">
      {shown.map((name) => (
        <code key={name} className="event-chip">
          {name}
        </code>
      ))}
      {more.length > 0 && (
        <span className="muted event-more" title={more.join(", ")}>
          +{more.length} more
        </span>
      )}
    </span>
  );
}

/** `value_config.scoreboard` as a badge: "scoreboard", or "scoreboard #2" when the pack gave the column a place. */
function scoreboardBadge(scoreboard: boolean | number): string {
  return typeof scoreboard === "number" ? `scoreboard #${scoreboard}` : "scoreboard";
}

