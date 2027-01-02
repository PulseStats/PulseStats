/**
 * One entity of any type — a weapon, a map, a team, a boss, the server itself: everything it has, in sections.
 *
 * The page used to be a single column of four stacked cards: the headline tiles, a wall of charts, every stat
 * as an editable table, then every info. On a type with thirty stats that is a page nobody scrolls to the end
 * of, and the two things a reader actually wants — what it is, and how it is doing — were separated by a screen
 * and a half of edit forms. So it is tabbed now, the way a player's profile already was:
 *
 * * **Overview** — the headline tiles (an admin chooses them, #545) and the charts. What you came to see.
 * * **Stats** — every stat, with the editor for whoever has `entities.manage`.
 * * **Infos** — the pack's own fields, editable by the same people and in the same way (a team's colour is an
 *   info, and until now the panel could show it but not change it).
 * * **About** — what it *is*: its type, its identity, its rank, whether the daemon has it in memory.
 *
 * The tab is in the URL, so a link can point at the one you mean, and the charts are only requested while the
 * Overview is open rather than on every visit.
 *
 * Editing sends the new values to `PATCH /api/servers/{ref}/entities/{type}/{name}`, which goes through the
 * daemon's own `edit_values`: limits are applied, the game server sees the new value immediately, and the write
 * lands with the next flush. A direct database edit would be overwritten by that same flush.
 *
 * Its name and image are the exception: they live in the entity's `data` column, which no flush ever writes, so
 * they are saved straight away.
 */
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { CombinedStat, EntityDetail, EntityHistory } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { EntityAwards } from "../components/AwardSearch";
import { ScopePlayersTable } from "../components/Breakdowns";
import ScopePeriods from "../components/ScopePeriods";
import DailyStats from "../components/DailyStats";
import EntityLinks, { EntityLinkRanking } from "../components/EntityLinks";
import { LinksDialog, readLinks } from "../components/LinksEditor";
import Favourites from "../components/Favourites";
import GroupBest from "../components/GroupBest";
import { InfoTile, OverviewTilesEditor, RankTile, withTileBar } from "../components/OverviewTiles";
import StatChanges from "../components/StatChanges";
import PlayersPage from "./PlayersPage";
import { Chart, type ChartPoint } from "../components/Chart";
import { EntityMediaDialog } from "../components/SchemaForms";
import { IconEdit, IconImage, IconTrash } from "../components/icons";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  JsonBlock,
  OnlineDot,
  SearchInput,
  Spinner,
  Stat,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatDate,
  formatTypedValue,
  formatValue,
  useConfirm,
  useToast,
} from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";
import { FavouriteOfTiles } from "../components/FavouriteOf";

type Tab =
  | "overview"
  | "players"
  | "together"
  | "best"
  | "stats"
  | "daily"
  | "changes"
  | "awards"
  | "infos"
  | "about"
  // one of the rankings it links to ("Most FN P90 kills", data.links): `rank:<its key>`
  | `rank:${string}`;

const RANK_TAB = "rank:";

/** The value to send for a stat, or why the text cannot be one (a blank, "1e999", "2.5" for an int stat...). */
function parseStat(type: string, raw: string): { value: unknown } | { error: string } {
  if (type === "bool")
    return raw === "true" || raw === "false" ? { value: raw === "true" } : { error: "Pick yes or no." };
  if (type !== "int" && type !== "float") return { value: raw };
  const text = raw.trim();
  if (text === "") return { error: "A number is required." };
  const number = Number(text);
  if (!Number.isFinite(number)) return { error: "Not a finite number." };
  if (type === "int" && !Number.isSafeInteger(number)) return { error: "A whole number is required." };
  return { value: number };
}

/** How a country's combined value was put together, in words (see CombinedStat). */
const COMBINED_HOW: Record<CombinedStat["aggregate"], string> = {
  sum: "added up",
  max: "the latest",
  formula: "computed from the totals",
};

/** The main ones first, then the rest in the pack's order: the order a player's "Every stat" table uses. */
function orderedCombined(stats: CombinedStat[]): CombinedStat[] {
  const headline = (stat: CombinedStat) => stat.is_main || stat.is_leaderboard;
  return [...stats.filter(headline), ...stats.filter((stat) => !headline(stat))];
}

function combinedHint(stat: CombinedStat): string {
  if (stat.aggregate === "sum" && stat.average != null) return `${formatTypedValue(stat.average, stat.type)} per player`;
  return COMBINED_HOW[stat.aggregate];
}

/** What a stat has to say to be put in its category: an entity's own, or a group's members' together. */
type SectionedStat = { stat_key: string; type: string; value: unknown; is_derived?: boolean; section?: string };

/** One section of the stats tab: the stats of one category (`section`) of the type. */
export type StatGroup<S extends SectionedStat = EntityDetail["stats"][number]> = {
  /** The group key, or "" for the stats that have no category. */
  key: string;
  label: string;
  stats: S[];
  /** The group's stats added up, when they are all numbers of ONE type: what the section is worth. */
  total: number | null;
  /** The type that total is in ("int", "duration"), so it is formatted like the column above it. */
  totalType: string | null;
  /** The type the group is about ("team", "weapon"), for the section's subtitle. */
  about: string | null;
};

/**
 * `shownStats` split into the type's categories (`section`, the daemon's entity/sections.py), in the type's order,
 * the main stat left out (it heads the tab). A group's `total` is the plain sum of its values when they are all
 * numbers of one type, none derived - a sum of ratios is not a ratio, and seconds plus kills reads as neither.
 */
export function groupBySection<S extends SectionedStat>(
  stats: S[],
  sections: EntityDetail["sections"],
  mainStat: string | null | undefined,
): StatGroup<S>[] {
  const order = sections ?? [];
  const names = new Map(order.map((section) => [section.key, section.name]));
  const groups = new Map<string, StatGroup<S>>();
  for (const section of order) {
    groups.set(section.key, { key: section.key, label: section.name, stats: [], total: 0, totalType: null, about: null });
  }
  for (const stat of stats) {
    if (stat.stat_key === mainStat) continue;
    const key = stat.section && names.has(stat.section) ? stat.section : "general";
    let group = groups.get(key);
    if (!group) {
      group = { key, label: names.get(key) ?? "General", stats: [], total: 0, totalType: null, about: null };
      groups.set(key, group);
    }
    if (group.stats.length === 0) group.totalType = stat.type;
    group.stats.push(stat);
    const value = typeof stat.value === "number" ? stat.value : null;
    if (group.totalType !== stat.type) group.total = null;
    group.total = group.total === null || value === null || stat.is_derived ? null : group.total + value;
  }
  return [...groups.values()].filter((group) => group.stats.length > 0);
}

/** `infos` split the same way, in the type's order of categories. */
function infosBySection(infos: EntityDetail["infos"], sections: EntityDetail["sections"]) {
  const order = sections ?? [];
  const names = new Map(order.map((section) => [section.key, section.name]));
  const groups = new Map<string, { key: string; label: string; infos: EntityDetail["infos"] }>();
  for (const section of order) groups.set(section.key, { key: section.key, label: section.name, infos: [] });
  for (const info of infos) {
    const key = info.section && names.has(info.section) ? info.section : "general";
    if (!groups.has(key)) groups.set(key, { key, label: names.get(key) ?? "General", infos: [] });
    groups.get(key)!.infos.push(info);
  }
  return [...groups.values()].filter((group) => group.infos.length > 0);
}


const ENTITY_SEARCH = { find: "" };

export default function EntityPage() {
  const { serverRef = "", code = "", targetName = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  // A country's people ARE its content - nothing in a game increments a country's stat - so its page opens on
  // them rather than on an overview of the nothing it counts (#152).
  // A clan is the same: its members are what it has (#304).
  // Any group of another type's entities is (#319): the daemon says so with `group_of`, no code is compared.
  const path = serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`);
  const { data, error, loading, reload } = useApi<EntityDetail>(path);
  const isCountry = Boolean(data?.group_of);
  const asked = (params.get("tab") ?? (isCountry ? "players" : "overview")) as Tab;
  // a ranking's tab that is not there any more (hidden or removed since) opens the page's first tab instead
  const tab: Tab =
    asked.startsWith("rank:") && data && !(data.links ?? []).some((link) => `rank:${link.key}` === asked)
      ? isCountry
        ? "players"
        : "overview"
      : asked;
  const setTab = (next: Tab) =>
    setParams(next === (isCountry ? "players" : "overview") ? {} : { tab: next }, { replace: true });
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [infoEdits, setInfoEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [editingMedia, setEditingMedia] = useState(false);
  const [editingTiles, setEditingTiles] = useState(false);
  const [editingLinks, setEditingLinks] = useState(false);
  // moves with every save of its rankings: the Overview's blocks read their own list, and must read it again
  const [linksVersion, setLinksVersion] = useState(0);
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(ENTITY_SEARCH);
  const statSearch = url.find;
  const setStatSearch = (value: string) => setUrl({ find: value });
  // the same history endpoint a player profile draws: an entity's main stats over the last periods
  const [kind, setKind] = useState<string>("");
  const [cumulative, setCumulative] = useState(true);
  const history = useApi<EntityHistory>(
    tab === "overview"
      ? serverPath(serverRef, `/charts/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`)
      : null,
    { kind: kind || undefined, limit: 30 },
  );
  // Which stat sections the reader opened or closed by hand (the Stats tab groups them, #166). Without it
  // React re-applies the computed `open` on every re-render - every keystroke in the filter - and a section
  // the reader just opened snaps shut. While something IS being searched for every section is open whatever
  // this says: a filter that hides its own matches behind a closed section is worse than no filter.
  //
  // It lives up here with the other hooks and not next to the markup that reads it, which is the whole of
  // issue #193: below the three early returns, this `useState` ran on the render that has data and not on
  // the one that showed the spinner, and React answered the second render with "Rendered more hooks than
  // during the previous render" - an error page instead of the entity. A hook cannot sit after a `return`.
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  // the category tab of the stats and infos tabs ("" is all of them), each tab showing it only when it has it
  const [section, setSection] = useState("");
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const parsed = Object.fromEntries(
    Object.entries(edits).map(([key, raw]) => {
      const definition = data.stats.find((stat) => stat.stat_key === key);
      return [key, parseStat(definition?.type ?? "string", raw)];
    }),
  );
  // the same parsing for the infos: an `entity_<code>` info stores another entity's target name, which falls
  // through parseStat as the string it is
  const parsedInfos = Object.fromEntries(
    Object.entries(infoEdits).map(([key, raw]) => {
      const definition = data.infos.find((info) => info.info_key === key);
      return [key, parseStat(definition?.type ?? "string", raw)];
    }),
  );
  const invalid = [...Object.values(parsed), ...Object.values(parsedInfos)].some((result) => "error" in result);

  function edit(key: string, raw: string) {
    // an emptied field is "no change"
    setEdits(({ [key]: _previous, ...others }) => (raw === "" ? others : { ...others, [key]: raw }));
  }

  function editInfo(key: string, raw: string) {
    setInfoEdits(({ [key]: _previous, ...others }) => (raw === "" ? others : { ...others, [key]: raw }));
  }

  function discard() {
    setEdits({});
    setInfoEdits({});
  }

  async function save() {
    if (invalid) return;
    setBusy(true);
    const stats: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsed)) {
      if ("value" in result) stats[key] = result.value;
    }
    const infos: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsedInfos)) {
      if ("value" in result) infos[key] = result.value;
    }
    try {
      // one request for both: PATCH .../entities/{type}/{name} takes stats and infos together, and the daemon
      // applies them all or none
      await api.patch(path, { stats, infos });
      discard();
      toast.success("Saved", "The game server sees it now; the database gets it with the next flush.");
      reload();
    } catch (caught) {
      toast.failure("Could not save the values", caught);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const confirmed = await confirm({
      title: `Delete ${data!.name}?`,
      body: "The entity is deleted with every value, session and award that belongs to it. This cannot be undone.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(path);
      toast.success(`${data!.name} deleted`);
      navigate(`/servers/${serverRef}/types/${code}`);
    } catch (caught) {
      toast.failure("Could not delete it", caught);
    }
  }

  const editable = can("entities.manage");
  // what the API asks for: a player and their history take one more permission
  const deletable = editable && (data.type !== "player" || can("players.manage"));
  const pending = Object.keys(edits).length + Object.keys(infoEdits).length;
  const isPlayerLike = data.type === "player";
  const mainStats = data.stats.filter((stat) => stat.is_main || stat.is_leaderboard).slice(0, 5);
  // a clan's Steam group (#304): its name and its link, shown as one linked name in its About card
  const infoText = (key: string) => {
    const found = data.infos.find((info) => info.info_key === key)?.value;
    return typeof found === "string" ? found.trim() : "";
  };
  const groupLink = isCountry && /^https?:\/\//.test(infoText("url")) ? infoText("url") : "";
  const groupName = infoText("name");
  // the tiles of its head, in order: an admin's choice (data.overview_tiles, #545) or the defaults
  const tiles = data.tiles ?? [];
  // a group's stats are its members', added up
  const combinedOf = (key: string) => (data.players_stats ?? []).find((stat) => stat.stat_key === key);
  const combinedTiles = tiles
    .map((tile) => (tile.kind === "stat" ? combinedOf(tile.key) : undefined))
    .filter((stat): stat is CombinedStat => stat !== undefined);
  const series = history.data?.series ?? [];
  // the tile's arrow is the LAST point of the chart below it, not the sum of all of them: "what it did the
  // most recent map" is a trend, where a re-added career total only looks like one (see PlayerPage)
  const lastGain = (statKey: string): number | null => {
    const points = series.find((entry) => entry.stat_key === statKey)?.points ?? [];
    return points.length > 0 ? points[points.length - 1].gained : null;
  };

  // each tile with the bar its column has in the ranking tables (data.ranking_bars), when one is drawn
  const drawTile = (tile: (typeof tiles)[number]) => withTileBar(drawBareTile(tile), data, tile);
  const drawBareTile = ({ kind: tileKind, key }: (typeof tiles)[number]) => {
    const id = `${tileKind}:${key}`;
    if (tileKind === "info") {
      const info = data.infos.find((entry) => entry.info_key === key);
      return info && <InfoTile key={id} info={info} serverRef={serverRef} />;
    }
    if (tileKind === "builtin") return key === "rank" ? <RankTile key={id} rank={data.rank} /> : null;
    const stat = data.stats.find((entry) => entry.stat_key === key);
    return (
      stat && (
        <Stat
          key={id}
          label={stat.display_name}
          value={formatTypedValue(stat.value, stat.type)}
          trend={stat.is_derived ? null : lastGain(stat.stat_key)}
          hint={stat.is_derived ? "computed" : stat.updated_at ? formatAgo(stat.updated_at) : undefined}
        />
      )
    );
  };
  // a group's tiles lead both its Players tab, the one it opens on, and its Overview
  const groupTiles = tiles.length > 0 && (
    <div className="stats-row">
      {tiles.map((tile) => {
        const id = `${tile.kind}:${tile.key}`;
        if (tile.kind === "info") return drawTile(tile);
        if (tile.kind === "builtin") {
          return tile.key === "players" ? (
            <Stat key={id} label="Players" value={formatValue(data.players_count ?? 0)} />
          ) : tile.key === "playtime" && data.players_playtime != null ? (
            <Stat
              key={id}
              label="Playtime"
              value={formatTypedValue(data.players_playtime, "duration")}
              hint="all of its players together"
            />
          ) : null;
        }
        const stat = combinedOf(tile.key);
        return (
          stat && (
            <Stat
              key={id}
              label={stat.display_name}
              value={formatTypedValue(stat.value, stat.type)}
              hint={combinedHint(stat)}
            />
          )
        );
      })}
    </div>
  );

  // the Stats, Infos and Their stats tabs share one search (#780): a stat or an info by its name or its key,
  // and an info by its value too (a team's "CT", a map's author). A list of one has nothing to look through.
  const needle = statSearch.trim().toLowerCase();
  const matches = (...texts: unknown[]) =>
    !needle || texts.some((text) => text !== null && text !== undefined && String(text).toLowerCase().includes(needle));
  const shownStats = needle ? data.stats.filter((stat) => matches(stat.display_name, stat.stat_key)) : data.stats;
  const shownInfos = data.infos.filter((info) => matches(info.display_name, info.info_key, info.value));
  const shownCombined = (data.players_stats ?? []).filter((stat) => matches(stat.display_name, stat.stat_key));
  const searchable: Partial<Record<Tab, { count: number; placeholder: string }>> = {
    stats: { count: data.stats.length, placeholder: "Find a stat" },
    infos: { count: data.infos.length, placeholder: "Find an info by name or value" },
    together: { count: (data.players_stats ?? []).length, placeholder: "Find a stat" },
  };
  const search = searchable[tab];

  // ---- the stats tab, by category (#166) ------------------------------------------------------------
  // A pack puts fifty stats on a player - a damage counter per weapon, a hit counter per body part - and one
  // table of fifty rows is a thing you scroll, not a thing you read. The pack already says what each stat is
  // ABOUT (`value_config.category`), so that is the grouping: one section per group, the stats it tagged
  // nowhere in a section of their own. Nothing is hidden, and a type whose stats have no category at all
  // renders exactly one section, which is the table it had before.
  const allGroups = groupBySection(shownStats, data.sections, data.main_stat);
  // a category the search emptied, or that only the other tab has, has no tab to leave it by: all of them show then
  const sectionIn = (groups: { key: string }[]) => (groups.some((group) => group.key === section) ? section : "");
  const statSection = sectionIn(allGroups);
  const statGroups = statSection ? allGroups.filter((group) => group.key === statSection) : allGroups;
  const mainStat = data.main_stat ? shownStats.find((stat) => stat.stat_key === data.main_stat) : undefined;
  const allInfoGroups = infosBySection(shownInfos, data.sections);
  const infoSection = sectionIn(allInfoGroups);
  const infoGroups = infoSection ? allInfoGroups.filter((group) => group.key === infoSection) : allInfoGroups;
  const bigGroup = 10;        // a section longer than this opens closed: the point is not to scroll it
  const groupOpen = (group: StatGroup): boolean =>
    Boolean(needle) || Boolean(statSection) || (openGroups[group.key] ?? group.stats.length <= bigGroup);

  // a clan's Steam group, which the daemon read from Steam (#304)
  const steamGroup = data.infos.find((info) => info.info_key === "url")?.value;

  const TABS: { value: Tab; label: string; count?: number }[] = [
    ...(isCountry
      ? [
          { value: "players" as Tab, label: "Players", count: data.players_count ?? undefined },
          // what those players did, all of them together: the country's answer to a profile's stats (#162)
          { value: "together" as Tab, label: "Their stats", count: data.players_stats?.length ?? undefined },
          // ...and who of them has the most of each
          { value: "best" as Tab, label: "Best of" },
        ]
      : []),
    { value: "overview", label: "Overview" },
    // a map keeps what each player did on it (a breakdown): who plays it, ranked by any of those columns
    ...(!isCountry && data.breakdown ? [{ value: "players" as Tab, label: "Players" }] : []),
    // every ranking it links to is a page of its own, the whole of what its Overview block starts (data.links)
    ...(!isCountry ? (data.links ?? []) : []).map((link) => ({
      value: `${RANK_TAB}${link.key}` as Tab,
      label: link.display_name,
    })),
    { value: "stats", label: "Stats", count: data.stats.length },
    { value: "daily", label: "Daily" },
    // a group of players: why their main stat is what it is, all of them together (#385)
    // why its main stat is what it is (#363): the type's own main stat, or a group's members' (#385)
    ...(data.group_of === "player" || (!data.group_of && data.rank)
      ? [{ value: "changes" as Tab, label: "Stat changes" }]
      : []),
    // what it won (an award ranking maps, weapons, clans) and, for a map, what was won on it - each a link into
    // the awards log narrowed the same way
    { value: "awards", label: "Awards" },
    { value: "infos", label: "Infos", count: data.infos.length },
    { value: "about", label: "About" },
  ];

  return (
    <>
      <header className="page-head">
        <div className="profile-head">
          <Thumb src={data.image} name={data.name} size="lg" rounded={isPlayerLike} fit={data.image_fit} />
          <div style={{ minWidth: 0 }}>
            <h1 className="truncate">
              {data.name}
              {/* a clan's tag, what its members wear in game (ΣỚĐ |) beside its Steam group's name */}
              {isCountry && infoText("tag") && <span className="clan-tag">{infoText("tag")}</span>}
            </h1>
            <p className="muted">
              {/* the target name (a weapon's "ak47", a clan's SteamID64) is in "What this is", not under the name */}
              <Link to={`/servers/${serverRef}/types/${code}`}>{data.type_display_name}</Link>
              {code === "clan" && typeof steamGroup === "string" && steamGroup.startsWith("https://") && (
                <>
                  {" · "}
                  <a href={steamGroup} target="_blank" rel="noopener noreferrer">
                    Steam group
                  </a>
                </>
              )}
              {isPlayerLike && (
                <>
                  {" · "}
                  <OnlineDot online={data.online} />
                </>
              )}
            </p>
          </div>
        </div>
        <div className="row">
          {data.rank?.position && (
            <Badge tone="info">
              #{data.rank.position} by {data.rank.display_name}
            </Badge>
          )}
          {!isPlayerLike && (
            <Can permission="definitions.manage">
              <button type="button" className="button ghost small" onClick={() => setEditingTiles(true)}>
                Overview tiles
              </button>
            </Can>
          )}
          {!isCountry && (
            <Can permission="entities.manage">
              <button type="button" className="button ghost small" onClick={() => setEditingLinks(true)}>
                Rankings
              </button>
            </Can>
          )}
          <Can permission="entities.manage">
            <button type="button" className="button ghost small" onClick={() => setEditingMedia(true)}>
              <IconImage /> Name and image
            </button>
          </Can>
          {deletable && (
            <button type="button" className="button danger ghost small" onClick={remove}>
              <IconTrash /> Delete
            </button>
          )}
        </div>
      </header>

      {confirmDialog}
      {editingLinks && (
        <LinksDialog
          serverRef={serverRef}
          title={`Rankings of ${data.name} itself`}
          aboutType={code}
          scope="entity"
          keepsBreakdown={Boolean(data.breakdown)}
          initial={readLinks(data.data?.links) ?? []}
          inherited={data.type_links ?? []}
          resetLabel={readLinks(data.data?.links) ? "Remove its own" : undefined}
          onClose={() => setEditingLinks(false)}
          onSave={async (links, hidden) => {
            // its own list only when it changed: saving the hidden ones alone must not make a pack's links the panel's
            const unchanged = JSON.stringify(links) === JSON.stringify(readLinks(data.data?.links) ?? []);
            await api.patch(path, { ...(unchanged ? {} : { links }), hidden_links: hidden ?? [] });
            toast.success(links === null ? "Its own rankings removed" : "Rankings saved");
            setEditingLinks(false);
            setLinksVersion((version) => version + 1);
            reload();
          }}
        />
      )}

      <div className="toolbar">
        {/* its rankings can be many tabs (data.links): they wrap on to new lines rather than out of reach */}
        <Tabs value={tab} onChange={setTab} options={TABS} label="What to show" idPrefix="entity" wrap />
        {search && search.count > 1 && (
          <SearchInput value={statSearch} onChange={setStatSearch} placeholder={search.placeholder} />
        )}
        <span className="spacer" />
        {(tab === "stats" || tab === "infos") && editable && (
          <div className="row">
            {pending > 0 ? (
              <>
                <button type="button" className="button ghost small" onClick={discard} disabled={busy}>
                  Discard
                </button>
                <button type="button" className="button small" onClick={save} disabled={busy || invalid}>
                  {busy ? "Saving…" : `Save ${pending} change(s)`}
                </button>
              </>
            ) : (
              <span className="muted hint-inline">
                <IconEdit /> Type a new value to correct one
              </span>
            )}
          </div>
        )}
      </div>
      {/* each section arrives the way a page does (.page-enter), keyed by the tab so it plays per section */}
      <div className="page-enter" key={tab}>

        {tab === "overview" && (
          <>
            {isCountry && groupTiles}
            {!isCountry && tiles.length > 0 && <div className="stats-row">{tiles.map(drawTile)}</div>}
            {isCountry && mainStats.length > 0 && (
              <div className="stats-row">
                {mainStats.map((stat) => drawTile({ kind: "stat", key: stat.stat_key }))}
              </div>
            )}

            {/* every time it was played, for what periods are about: a map */}
            {(data.scope_kinds ?? []).length > 0 && (
              <ScopePeriods key={targetName} serverRef={serverRef} targetName={targetName} kinds={data.scope_kinds!} />
            )}

            {/* how many players have it as their favourite: the AK-47's, a map's */}
            {!isCountry && !isPlayerLike && can("players.view") && (
              <FavouriteOfTiles serverRef={serverRef} entityType={code} targetName={targetName} />
            )}

            {/* a group's are its members' together (#385): what a clan or a country plays */}
            <Favourites
              favourites={data.favourites ?? []}
              serverRef={serverRef}
              title={isCountry ? "What they play" : undefined}
              owner={`/types/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`}
              all={!isCountry && data.type !== "player"}
            />
            {/* who leads in what is about it: "Most FN P90 kills" on the P90, its own players on a map (data.links) */}
            {!isCountry && (
              <EntityLinks key={linksVersion} serverRef={serverRef} code={code} targetName={targetName} />
            )}
            <Card
              title={isCountry ? "How its players have been doing" : "How it has been going"}
              action={
                <div className="row">
                  {(history.data?.kinds ?? []).length > 1 && (
                    <select
                      className="input input-narrow"
                      aria-label="Chart over"
                      value={kind || history.data?.kind || ""}
                      onChange={(event) => setKind(event.target.value)}
                    >
                      {(history.data?.kinds ?? []).map((entry) => (
                        <option key={entry.kind} value={entry.kind} disabled={entry.rows === 0}>
                          per {entry.display_name.toLowerCase()}
                          {entry.rows === 0 ? " (nothing recorded)" : ""}
                        </option>
                      ))}
                    </select>
                  )}
                  <Tabs
                    value={cumulative ? "total" : "gained"}
                    onChange={(next) => setCumulative(next === "total")}
                    options={[
                      { value: "total", label: "Total" },
                      { value: "gained", label: "Gained" },
                    ]}
                    label="What the chart plots"
                    asSwitch
                  />
                </div>
              }
            >
              {history.error ? (
                <ErrorBox error={history.error} onRetry={history.reload} />
              ) : history.loading && !history.data ? (
                <Spinner />
              ) : series.length === 0 ? (
                <Empty>No period has recorded a change to its stats yet.</Empty>
              ) : (
                <div className="chart-grid-layout">
                  {series.map((entry) => (
                    <Card key={entry.stat_key} title={entry.display_name}>
                      <Chart
                        points={entry.points.map(
                          (point): ChartPoint => ({
                            key: point.period_id,
                            label: point.label,
                            value: cumulative && point.total !== null ? point.total : point.gained,
                            hint: point.started_at ? formatDate(point.started_at) : undefined,
                          }),
                        )}
                        valueLabel={entry.display_name}
                        axisLabel={history.data?.kind ?? "Period"}
                        caption={`${entry.display_name}, ${cumulative ? "total" : "gained"} per ${history.data?.kind}`}
                        empty={`Nothing recorded for ${entry.display_name} yet.`}
                      />
                    </Card>
                  ))}
                </div>
              )}
            </Card>
          </>
        )}

        {tab === "stats" && (
          <>
            {mainStat && (
              <Card className="main-stat-card">
                <div className="main-stat">
                  <span className="muted">{mainStat.display_name}</span>
                  <strong className="main-stat-value">{formatTypedValue(mainStat.value, mainStat.type)}</strong>
                </div>
              </Card>
            )}
            {allGroups.length > 1 && (
              <Tabs
                asSwitch
                wrap
                label="Category"
                value={statSection}
                onChange={setSection}
                options={[
                  { value: "", label: "All", count: allGroups.reduce((sum, group) => sum + group.stats.length, 0) },
                  ...allGroups.map((group) => ({ value: group.key, label: group.label, count: group.stats.length })),
                ]}
              />
            )}
            {statGroups.length === 0 && !mainStat && (
              <Card>
                <p className="muted">No stat matches.</p>
              </Card>
            )}
            {statGroups.map((group) => (
              /* One card per category. `open` follows the search: a filtered list must not hide its own
                 matches behind a closed section, and a long section is closed when nothing is being looked
                 for because scrolling it is the problem this tab had. */
              <details
                key={group.key || "_none"}
                className="stat-group"
                open={groupOpen(group)}
                onToggle={(event) => {
                  const open = (event.currentTarget as HTMLDetailsElement).open;
                  if (!needle) setOpenGroups((current) => ({ ...current, [group.key]: open }));
                }}
              >
                <summary>
                  <span className="stat-group-name">{group.label}</span>
                  {group.about && <code className="muted">per {group.about}</code>}
                  <span className="spacer" />
                  {group.total !== null && (
                    <span className="stat-group-total" title="Every stat of this group added up">
                      {formatTypedValue(group.total, group.totalType ?? "int")}
                    </span>
                  )}
                  <Badge>{group.stats.length}</Badge>
                </summary>
                <div className="stat-group-body">
                  <Table
                    head={["Stat", "Value", "Changed", ...(editable ? ["New value"] : [])]}
                    align={[undefined, "right"]}
                    empty={group.stats.length === 0}
                  >
                  {group.stats.map((stat) => {
                    const result = parsed[stat.stat_key];
                    const fieldError = result && "error" in result ? result.error : null;
                    const errorId = `stat-error-${stat.stat_key}`;
                    return (
                      <tr key={stat.stat_key}>
                        <td className="wrap">
                          <span className="value-name">{stat.display_name}</span>
                          <code className="muted">{stat.stat_key}</code>
                          {stat.is_main && <Badge tone="info">main</Badge>}
                          {stat.is_derived && <Badge tone="warn">derived</Badge>}
                        </td>
                        <td className="numeric value-figure">{formatTypedValue(stat.value, stat.type)}</td>
                        <td className="muted">{stat.updated_at ? formatAgo(stat.updated_at) : "—"}</td>
                        {editable && (
                          <td>
                            {stat.is_derived ? (
                              <span className="muted">computed</span>
                            ) : stat.type === "bool" ? (
                              <select
                                className="input input-narrow"
                                aria-label={`New value for ${stat.display_name}`}
                                value={edits[stat.stat_key] ?? ""}
                                onChange={(event) => edit(stat.stat_key, event.target.value)}
                              >
                                <option value="">—</option>
                                <option value="true">yes</option>
                                <option value="false">no</option>
                              </select>
                            ) : (
                              <>
                                <input
                                  className="input input-narrow"
                                  aria-label={`New value for ${stat.display_name} (${stat.type})`}
                                  aria-invalid={Boolean(fieldError)}
                                  aria-describedby={fieldError ? errorId : undefined}
                                  inputMode={stat.type === "int" ? "numeric" : stat.type === "float" ? "decimal" : "text"}
                                  placeholder="—"
                                  value={edits[stat.stat_key] ?? ""}
                                  onChange={(event) => edit(stat.stat_key, event.target.value)}
                                />
                                {fieldError && (
                                  <span id={errorId} className="field-error">
                                    {fieldError}
                                  </span>
                                )}
                              </>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                  </Table>
                </div>
              </details>
            ))}
          </>
        )}

        {/* Infos are editable for the same reason stats are, and through the same request: a team's colour, a
            map's display name, whatever a pack keeps here is state somebody eventually has to correct by hand.
            An `entity_<code>` info names another entity, so its field takes that entity's target name. */}
        {/* What it gained each day, the same panel a player's profile has: a map has days too. */}
        {/* Exactly the players page, narrowed to this country: the same columns, trends, privacy and ranking,
            rather than a second listing that would have to repeat all of it and then drift from it. */}
        {/* A country is its people; a map (a breakdown scope) is the players who played it. */}
        {tab === "players" && isCountry && (
          <>
            {/* Everything known about it (a clan's group name, link, tag and headline; a country's name): its
                infos, the ones that hold something, a link opening where it points */}
            {data.infos.some((info) => info.value !== null && info.value !== undefined && info.value !== "") && (
              <Card title={`About ${data.name}`}>
                <dl className="about-list">
                  {/* a clan is its Steam group: its name, opening the group, rather than a name and a bare link */}
                  {groupLink && (
                    <div>
                      <dt>Steam group</dt>
                      <dd>
                        <a href={groupLink} target="_blank" rel="noreferrer">
                          {groupName || groupLink.replace(/^https?:\/\//, "")}
                        </a>
                      </dd>
                    </div>
                  )}
                  {data.infos
                    .filter((info) => info.value !== null && info.value !== undefined && info.value !== "")
                    .filter((info) => !(groupLink && (info.info_key === "url" || info.info_key === "name")))
                    .map((info) => (
                      <div key={info.info_key}>
                        <dt>{info.display_name}</dt>
                        <dd>
                          {typeof info.value === "string" && /^https?:\/\//.test(info.value) ? (
                            <a href={info.value} target="_blank" rel="noreferrer">
                              {info.value.replace(/^https?:\/\//, "")}
                            </a>
                          ) : (
                            formatTypedValue(info.value, info.type)
                          )}
                        </dd>
                      </div>
                    ))}
                  <div>
                    <dt>Players here</dt>
                    <dd>{formatValue(data.players_count ?? 0)}</dd>
                  </div>
                </dl>
              </Card>
            )}
            {/* The head of a profile, for a whole country: how many people, then their main stats added up - or the
                tiles an admin chose (#545). */}
            {groupTiles}
            {/* ...and what that is for one of them (#330): the average player of it */}
            {(data.players_count ?? 0) > 0 &&
              combinedTiles.some((stat) => stat.average != null) && (
                <>
                  <h3 className="section-title">Per player, on average</h3>
                  <div className="stats-row">
                    {data.players_playtime != null && tiles.some((tile) => tile.kind === "builtin" && tile.key === "playtime") && (
                      <Stat
                        label="Average playtime"
                        value={formatTypedValue(Math.round(data.players_playtime / (data.players_count ?? 1)), "duration")}
                      />
                    )}
                    {combinedTiles
                      .filter((stat) => stat.average != null)
                      .map((stat) => (
                        <Stat
                          key={`average-${stat.stat_key}`}
                          label={`Average ${stat.display_name.toLowerCase()}`}
                          value={formatTypedValue(stat.average, stat.type)}
                        />
                      ))}
                  </div>
                </>
              )}
            {data.group_of === "player" ? (
              <PlayersPage group={{ type: code, target: targetName }} heading={null} />
            ) : (
              // a group of something else than players (#319): its members are that type's listing, narrowed
              <p>
                <Link
                  to={`/servers/${serverRef}/types/${encodeURIComponent(data.group_of ?? "")}?info=${encodeURIComponent(
                    data.group_info_key ?? "",
                  )}&info_value=${encodeURIComponent(targetName)}`}
                >
                  See its {data.players_count ?? 0} member(s)
                </Link>
              </p>
            )}
          </>
        )}

        {tab === "players" && !isCountry && data.breakdown && (
          <ScopePlayersTable
            serverRef={serverRef}
            code={code}
            targetName={targetName}
            // a ranking's "See all" opens the tab sorted by its column (data.links)
            initialSort={params.get("sort") ?? undefined}
            initialDesc={params.get("order") !== "asc"}
          />
        )}

        {tab.startsWith(RANK_TAB) && (
          <EntityLinkRanking
            key={tab}
            serverRef={serverRef}
            code={code}
            targetName={targetName}
            linkKey={tab.slice(RANK_TAB.length)}
          />
        )}

        {tab === "together" && (
          <CombinedStats
            stats={shownCombined}
            sections={data.players_sections}
            mainStat={data.players_main_stat}
            searching={Boolean(needle)}
          />
        )}

        {tab === "best" && isCountry && <GroupBest serverRef={serverRef} code={code} targetName={targetName} />}

        {tab === "daily" && <DailyStats serverRef={serverRef} code={code} targetName={targetName} active />}

        {tab === "changes" && (data.group_of === "player" || (!data.group_of && data.rank)) && (
          <StatChanges
            serverRef={serverRef}
            targetName={targetName}
            path={`/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/stat-changes`}
            code={data.group_of ?? code}
            group={data.group_of ? { type: code, target: targetName } : undefined}
          />
        )}

        {tab === "awards" && <EntityAwards serverRef={serverRef} code={code} targetName={targetName} />}

        {tab === "infos" && allInfoGroups.length > 1 && (
          <Tabs
            asSwitch
            wrap
            label="Category"
            value={infoSection}
            onChange={setSection}
            options={[
              { value: "", label: "All", count: shownInfos.length },
              ...allInfoGroups.map((group) => ({ value: group.key, label: group.label, count: group.infos.length })),
            ]}
          />
        )}
        {tab === "infos" && (infoGroups.length === 0 ? [{ key: "_none", label: "", infos: [] as EntityDetail["infos"] }] : infoGroups).map((infoGroup) => (
          <Card key={infoGroup.key} title={allInfoGroups.length > 1 ? infoGroup.label : undefined} bodyClassName="flush">
            <Table
              head={["Info", "Type", "Value", ...(editable ? ["New value"] : [])]}
              empty={infoGroup.infos.length === 0}
              emptyText={needle ? "No info matches." : undefined}
            >
              {infoGroup.infos.map((info) => {
                const result = parsedInfos[info.info_key];
                const fieldError = result && "error" in result ? result.error : null;
                const errorId = `info-error-${info.info_key}`;
                const linked = info.type.startsWith("entity_");
                return (
                  <tr key={info.info_key}>
                    <td className="wrap">
                      <span className="value-name">{info.display_name}</span>
                      <code className="muted">{info.info_key}</code>
                    </td>
                    <td className="muted">{info.type}</td>
                    <td className="value-figure">
                      {info.value === null && info.display ? info.display : formatTypedValue(info.value, info.type)}
                    </td>
                    {editable && (
                      <td>
                        {info.type === "bool" ? (
                          <select
                            className="input input-narrow"
                            aria-label={`New value for ${info.display_name}`}
                            value={infoEdits[info.info_key] ?? ""}
                            onChange={(event) => editInfo(info.info_key, event.target.value)}
                          >
                            <option value="">—</option>
                            <option value="true">yes</option>
                            <option value="false">no</option>
                          </select>
                        ) : (
                          <>
                            <input
                              className="input input-narrow"
                              aria-label={`New value for ${info.display_name} (${info.type})`}
                              aria-invalid={Boolean(fieldError)}
                              aria-describedby={fieldError ? errorId : undefined}
                              inputMode={info.type === "int" ? "numeric" : info.type === "float" ? "decimal" : "text"}
                              placeholder={linked ? "a target name" : "—"}
                              value={infoEdits[info.info_key] ?? ""}
                              onChange={(event) => editInfo(info.info_key, event.target.value)}
                            />
                            {fieldError && (
                              <span id={errorId} className="field-error">
                                {fieldError}
                              </span>
                            )}
                          </>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </Table>
          </Card>
        ))}

        {tab === "about" && (
          <div className="grid wide">
            <Card title="What this is" bodyClassName="flush">
              <Table head={["Field", "Value"]} headHidden>
                <FactRow label="Type">
                  <Link to={`/servers/${serverRef}/types/${code}`}>{data.type_display_name}</Link>{" "}
                  <code className="muted">{code}</code>
                </FactRow>
                <FactRow label="Target name" mono>
                  {data.target_name}
                </FactRow>
                <FactRow label="Name">{data.name}</FactRow>
                {data.rank && (
                  <FactRow label={`Rank by ${data.rank.display_name}`}>
                    {data.rank.position ? `#${data.rank.position}` : "unranked"}
                    {data.rank.value !== null && data.rank.value !== undefined && (
                      <span className="muted"> · {formatValue(data.rank.value)}</span>
                    )}
                  </FactRow>
                )}
                <FactRow label="Stats">{data.stats.length.toLocaleString()}</FactRow>
                <FactRow label="Infos">{data.infos.length.toLocaleString()}</FactRow>
                {/* which of the daemon's two stores the numbers above came out of is a fact about the
                    daemon, and the same numbers either way: a schema author's row, not a reader's (#224) */}
                {can("definitions.manage") && (
                  <FactRow label="Values read from">
                    {data.cached ? (
                      <>
                        <Badge tone="online">memory</Badge>{" "}
                        <span className="muted">live, as the game server has them</span>
                      </>
                    ) : (
                      <>
                        <Badge>the database</Badge> <span className="muted">nothing has it cached right now</span>
                      </>
                    )}
                  </FactRow>
                )}
                {data.server && <FactRow label="Server">{data.server.name}</FactRow>}
              </Table>
            </Card>

            <Can permission="definitions.manage">
              <Card title="Its stored data">
                <p className="field-hint">
                  The entity&rsquo;s own <code>data</code> column — its display name, its image, and anything a pack
                  put there. No flush ever writes it.
                </p>
                <JsonBlock value={data.data ?? {}} maxHeight="22rem" />
              </Card>
            </Can>
          </div>
        )}

        {editingTiles && (
          <OverviewTilesEditor
            serverRef={serverRef}
            entity={data}
            page={isCountry ? "group" : "entity"}
            onClose={() => setEditingTiles(false)}
            onSaved={() => {
              reload();
              history.reload();
            }}
          />
        )}
      </div>

      {editingMedia && (
        <EntityMediaDialog
          path={path}
          name={data.name}
          currentName={String(data.data?.display_name ?? "")}
          currentImage={String(data.data?.image ?? "")}
          onClose={() => setEditingMedia(false)}
          onSaved={() => {
            setEditingMedia(false);
            reload();
          }}
        />
      )}
    </>
  );
}

/** One row of the About table: a label in the first column, whatever you like in the second. */
function FactRow({ label, mono, children }: { label: string; mono?: boolean; children: ReactNode }) {
  return (
    <tr>
      <th scope="row" className="muted fact-label">
        {label}
      </th>
      <td className={mono ? "mono" : undefined}>{children}</td>
    </tr>
  );
}

/**
 * "Their stats": what the players of a clan, a country or a badge did, all of them together, laid out as one
 * player's Stats tab is - a tab per category with its count, the stat they are ranked by on its own first, then a
 * card per category. The page's search narrows all of it, the counts too.
 */
function CombinedStats({
  stats,
  sections,
  mainStat,
  searching,
}: {
  stats: CombinedStat[];
  sections: EntityDetail["sections"];
  mainStat: string | null | undefined;
  searching: boolean;
}) {
  const [chosen, setChosen] = useState("");
  const main = stats.find((stat) => stat.stat_key === mainStat);
  const groups = groupBySection(orderedCombined(stats), sections, mainStat);
  // a search that leaves nothing in the chosen category shows what it found in the others
  const section = groups.some((group) => group.key === chosen) ? chosen : "";
  const shown = section ? groups.filter((group) => group.key === section) : groups;
  if (stats.length === 0) {
    return (
      <Card>
        <p className="muted">{searching ? "No stat matches." : "No stats yet."}</p>
      </Card>
    );
  }
  return (
    <div className="stack">
      {groups.length > 1 && (
        <Tabs
          asSwitch
          wrap
          label="Category"
          value={section}
          onChange={setChosen}
          options={[
            { value: "", label: "All", count: groups.reduce((sum, group) => sum + group.stats.length, 0) },
            ...groups.map((group) => ({ value: group.key, label: group.label, count: group.stats.length })),
          ]}
        />
      )}
      {main && !section && (
        <Card className="main-stat-card">
          <div className="main-stat">
            <span className="muted">{main.display_name}, all of them together</span>
            <strong className="main-stat-value">{formatTypedValue(main.value, main.type)}</strong>
            {main.average != null && (
              <span className="muted">{formatTypedValue(main.average, main.type)} per player</span>
            )}
          </div>
        </Card>
      )}
      {shown.map((group) => (
        <Card
          key={group.key}
          title={
            <span>
              {group.label}{" "}
              <span className="muted definition-counts">
                {group.stats.length} {group.stats.length === 1 ? "stat" : "stats"}
              </span>
            </span>
          }
          bodyClassName="flush"
        >
          {/* the same column widths in every card, so the values line up down the tab */}
          <div className="player-stat-table combined">
            <Table align={[undefined, "right", "right", undefined]} head={["Stat", "Together", "Per player", "How"]}>
              {group.stats.map((stat) => (
                <tr key={stat.stat_key}>
                  <td className="wrap" title={stat.description ?? undefined}>
                    {stat.display_name} <span className="muted">({stat.stat_key})</span>
                    {stat.is_main && <Badge tone="info">main</Badge>}
                    {stat.is_derived && <Badge tone="warn">derived</Badge>}
                  </td>
                  <td className="numeric">{formatTypedValue(stat.value, stat.type)}</td>
                  <td className="numeric muted">
                    {stat.average != null ? formatTypedValue(stat.average, stat.type) : "—"}
                  </td>
                  <td className="muted">{COMBINED_HOW[stat.aggregate]}</td>
                </tr>
              ))}
            </Table>
          </div>
        </Card>
      ))}
    </div>
  );
}
