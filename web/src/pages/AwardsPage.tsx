/**
 * What each period gave out, who holds what, and a searchable log of every award ever given.
 *
 * Three questions, three tabs, because they are genuinely different.
 *
 * **By period** is the one the page opens on, and the one a server with twenty maps a night is really asking:
 * what did *that map* give out? One row per period, newest first, named by the map it was played on — the
 * finest kind of period open, the rest a click away. "Best killer" being held by somebody says nothing about
 * the nineteen maps before this one; this is those nineteen.
 *
 * **Who holds what** is the trophy wall: one card per award with the podium of the last period that gave it,
 * including the awards nobody has won yet. A feed answers that badly — one busy award fills the page and the
 * rest become invisible.
 *
 * **Search every award** is "has this player ever won the knife award on ze_mako", which neither of the other
 * two can answer at all: that needs filters.
 *
 * The log's filters are the substance of this page. They are query parameters on `GET .../awards`, i.e. SQL —
 * so the count and the pager agree with what is shown — and every one of them is driven by what the server
 * actually has: the awards it defines, the period kinds that define one, and the maps an award has really been
 * won on. A select offering three hundred maps of which four ever gave an award is a worse control than one
 * offering the four.
 *
 * **Leaders** is "who has won the most": a medal table (golds, then silvers, then bronzes) of every winner,
 * narrowed by the same search as the log - this month's, one map's, one award's, only the maps. The log is one
 * row per placing, so that count was something nobody could read off it.
 *
 * The search itself also finds an award by its NAME (the definitions are the daemon's, so the API turns the
 * text into award keys), one period's awards (a kind, then one of its recent periods - which is also what a
 * period page links to), what kind of thing won it and, from a link on a map's or a player's own page, one
 * winner exactly; and the log can be read oldest first or by value.
 *
 * **Definitions** is the fifth, and the only one that is not a question about what happened: it is what the
 * awards *are*. They used to arrive one way only — a game pack, imported into a game's defaults and cloned
 * into a server — so what an award ranked could only be changed in SQL. It leads with the ones that are not
 * firing, because the other three tabs cannot show an award nobody has ever won and that is exactly the award
 * somebody is looking for when they come here.
 *
 * Filters live in the URL. An award log is something people link to each other ("look, you were second"), and
 * a filtered view that cannot be linked is a view nobody shares.
 */
import { Fragment, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type {
  Award,
  AwardDefinition,
  AwardPeriodEntry,
  AwardPeriodsPayload,
  AwardLeadersPage,
  AwardShowcase,
  AwardsPage as AwardsPayload,
  EntityTypeSummary,
  Page,
  PeriodKind,
} from "../api/types";
import AwardDefinitionEditor from "../components/AwardDefinitionEditor";
import Podium from "../components/Podium";
import { ImageInput } from "../components/ImageInput";
import {
  AwardKindSection,
  AwardMark,
  AwardPastLine,
  AwardPeriodHead,
  AwardGivenCard,
  Medal,
  groupAwardsByPeriod,
} from "../components/Awards";
import { awardLogHref, winnerHref as winnerPath } from "../components/AwardSearch";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { IconAwards, IconChevronDown, IconImage } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  Modal,
  Pager,
  SearchInput,
  Spinner,
  Table,
  Tabs,
  Thumb,
  errorText,
  formatAgo,
  formatDate,
  formatValue,
  useToast,
} from "../components/ui";

type Tab = "periods" | "wall" | "log" | "leaders" | "definitions";

/** The filters the log takes, each mirrored in the URL under the same name the API uses. */
const FILTER_KEYS = [
  "award_key",
  "award_name",
  "period_kind",
  "period_id",
  "scope",
  "entity_type",
  "target",
  "winner",
  "rank",
  "since",
  "until",
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];
/** The filters the medal table takes: the log's, minus the ones about a single placing or a single winner. */
const LEADER_FILTERS: FilterKey[] = ["award_key", "award_name", "period_kind", "period_id", "scope", "entity_type", "since", "until"];
/** Every key of the page's URL with its default: the filters, the tab, the pager and each tab's own choices. */
const AWARDS_URL = {
  ...(Object.fromEntries(FILTER_KEYS.map((key) => [key, ""])) as Record<FilterKey, string>),
  tab: "",
  offset: "",
  q: "",
  sort: "newest",
  history: "",
  periods: "",
  per: "",
};
/** How many of a kind's recent periods the "which period" filter offers: the API's own cap. */
const PERIOD_CHOICES = 25;

/** A datetime-local value as the instant the API wants, or nothing while it is still half-typed. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

/** The entity type codes of `GET .../entity-types`, whichever of its two shapes answered. */
function entityTypeCodes(payload: { entity_types?: EntityTypeSummary[]; items?: EntityTypeSummary[] } | null): string[] {
  const types = payload?.entity_types ?? payload?.items ?? [];
  return types.map((entityType) => entityType.code).filter(Boolean);
}


export default function AwardsPage() {
  const { serverRef = "" } = useParams();
  // the URL is this page's only state (#271): every filter, the tab and the pager, so any view is a link
  const [url, setUrl, params] = useUrlState(AWARDS_URL);

  const requested = url.tab;
  const tab: Tab =
    requested === "log" ? "log"
    : requested === "leaders" ? "leaders"
    : requested === "wall" ? "wall"
    : requested === "definitions" ? "definitions"
    : "periods";
  const searching = tab === "log" || tab === "leaders";
  const offset = Number(params.get("offset") ?? 0) || 0;
  const search = params.get("q") ?? "";
  const filters = useMemo(
    () => Object.fromEntries(FILTER_KEYS.map((key) => [key, url[key]])) as Record<FilterKey, string>,
    [url],
  );
  const activeFilters = (tab === "leaders" ? LEADER_FILTERS : FILTER_KEYS).filter((key) => filters[key]).length;
  const sort = url.sort === "oldest" || url.sort === "value" ? url.sort : "newest";

  /** Write the URL. Anything that changes the result resets the pager. */
  function update(changes: Record<string, string | undefined>, keepOffset = false) {
    setUrl(keepOffset ? changes : { ...changes, offset: undefined });
  }

  const clearFilters = () => update(Object.fromEntries(FILTER_KEYS.map((key) => [key, undefined])));
  const [editing, setEditing] = useState<AwardShowcase | null>(null);

  // How many past periods each card shows. A wall of current holders says nothing about whether the same name
  // keeps winning, which is the thing anyone reads an award for; the default of three is a glance, and the
  // choice is in the URL so a link carries it.
  const historyChoice = Number(params.get("history") ?? 3) || 3;
  /**
   * How many of each kind's most recent periods the periods tab shows. Five is "tonight" on a map rotation and
   * a fortnight of days; the choice is in the URL so a link carries it.
   *
   * The request answers for the finest kind *and* carries the server's period kinds, so the page draws its
   * first (open) section and the headings of the others without a second round trip. Each other section asks
   * for its own periods when somebody opens it.
   */
  const periodChoice = Number(params.get("periods") ?? 5) || 5;
  /**
   * Issue #125: "the last periods" and "what each map last gave out" are different lists on a rotation, and
   * only the second one answers "what happened on ze_bathroom" — five recent periods of a map kind are five
   * runs of whatever came up tonight, not five maps.
   *
   * Only the kinds whose periods are *about* something have a per-scope reading, so that is what the page
   * shows in this mode; a day is about no map, and its section would be empty rather than different.
   */
  const perScope = params.get("per") === "scope";
  const periods = useApi<AwardPeriodsPayload>(
    tab === "periods" ? serverPath(serverRef, "/awards/periods") : null,
    { limit: periodChoice, latest_per_scope: perScope || undefined },
  );
  const wall = useApi<{ items: AwardShowcase[]; history: number; period_kinds: PeriodKind[] }>(
    tab === "wall" ? serverPath(serverRef, "/awards/showcase") : null,
    { history: historyChoice },
  );
  const definitions = useApi<{ items: AwardDefinition[]; kinds: PeriodKind[] }>(
    tab === "definitions" ? serverPath(serverRef, "/award-definitions") : null,
  );
  // what an award may rank: the server's own types, so the form offers them instead of taking a typed code
  const schema = useApi<{ entity_types: EntityTypeSummary[] } | Page<EntityTypeSummary>>(
    tab === "definitions" ? serverPath(serverRef, "/entity-types") : null,
  );
  // typing a name is one request, not one per letter; an emptied box applies at once
  const typedAward = useDebounced(filters.award_name.trim());
  const typedWinner = useDebounced(filters.winner.trim());
  /** The search both the log and the medal table are narrowed by: one set of filters, the API's own names. */
  const narrowed = {
    award_key: filters.award_key || undefined,
    award_name: (filters.award_name && typedAward) || undefined,
    period_kind: filters.period_kind || undefined,
    period_id: filters.period_id || undefined,
    scope: filters.scope || undefined,
    entity_type: filters.entity_type || undefined,
    since: asMoment(filters.since),
    until: asMoment(filters.until),
  };
  const log = useApi<AwardsPayload>(tab === "log" ? serverPath(serverRef, "/awards") : null, {
    ...narrowed,
    target: filters.target || undefined,
    winner: (filters.winner && typedWinner) || undefined,
    rank: filters.rank || undefined,
    sort: sort === "newest" ? undefined : sort,
    limit: 50,
    offset,
  });
  /**
   * Who has the most awards: the medal table, narrowed by the same search as the log. The log is one row per
   * placing, so "who has won the most this month" was a count nobody could read off it.
   */
  const leaders = useApi<AwardLeadersPage>(tab === "leaders" ? serverPath(serverRef, "/awards/leaders") : null, {
    ...narrowed,
    limit: 50,
    offset,
  });
  // the controls are built from whichever of the two answered: both carry the same lists
  const options = tab === "leaders" ? leaders.data : log.data;
  /**
   * The "which period" filter: the recent periods of the chosen kind, from the same request the periods tab
   * reads. Only once a kind is picked - "map #48213" means nothing without knowing it is a map - and the one in
   * the URL is kept as an option even when it is older than the list, so a link from a period page still reads.
   */
  const periodChoices = useApi<AwardPeriodsPayload>(
    searching && filters.period_kind ? serverPath(serverRef, "/awards/periods") : null,
    { kind: filters.period_kind, limit: PERIOD_CHOICES },
  );
  const linkedPeriod = options?.period ?? null;

  // the wall is one request and never long, so its search is instant and costs no round trip; the log's is SQL
  const needle = search.trim().toLowerCase();
  const cards = (wall.data?.items ?? []).filter(
    (entry) =>
      !needle ||
      entry.display_name.toLowerCase().includes(needle) ||
      entry.award_key.toLowerCase().includes(needle) ||
      entry.winners.some((winner) => (winner.name ?? "").toLowerCase().includes(needle)),
  );
  const held = (wall.data?.items ?? []).filter((entry) => entry.winners.length > 0).length;

  /**
   * The wall, split by the kind of period each award is given for — a map's awards, then a day's, then a
   * week's.
   *
   * One grid of every award a server defines is the thing that made this page hard to read: "best of the map"
   * and "best of the week" sat side by side with nothing saying they are not the same kind of trophy, and a
   * pack with awards per map *and* per day *and* per week filled the screen with cards in alphabetical order.
   * The sections are the pack's own nesting (finest period first), so they also read in the order people care
   * about them in.
   */
  const wallSections = useMemo(
    () => groupAwardsByPeriod(cards, (entry) => entry.period_kind, wall.data?.period_kinds ?? []),
    [cards, wall.data],
  );

  /**
   * The log grouped under each award's own name, in the order the awards appear (so the most recently given
   * one leads).
   *
   * The flat table repeated the award's name on every single row — the widest column on the page, carrying the
   * one thing a reader of a block of rows already knows. Under a heading per award each row is only "who, what
   * they scored, which period", and twelve best-infector firsts read as twelve placings of one award rather
   * than twelve unrelated lines.
   */
  const logGroups = useMemo(() => {
    type Group = { key: string; name: string; image: string | null; description: string | null;
      kind: string | null; awards: Award[] };
    const groups: Group[] = [];
    const byKey = new Map<string, Group>();
    for (const award of log.data?.items ?? []) {
      let group = byKey.get(award.award_key);
      if (!group) {
        group = {
          key: award.award_key,
          name: award.display_name,
          image: award.award_image,
          description: award.description,
          // which period gives it: the one thing the rows under the heading all share and none of them says
          kind: award.period_kind,
          awards: [],
        };
        byKey.set(award.award_key, group);
        groups.push(group);
      }
      group.awards.push(award);
    }
    return groups;
  }, [log.data]);

  // one entry per award key: the same award can be defined once per scope, and the filter wants it once
  const awardOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const definition of options?.definitions ?? []) {
      if (!seen.has(definition.award_key)) seen.set(definition.award_key, definition.display_name);
    }
    return [...seen.entries()].sort((left, right) => left[1].localeCompare(right[1]));
  }, [options]);

  /** A period kind's own name ("Map"), lowercased for a sentence; its raw kind when the server has none. */
  const kindName = (kind: string) =>
    ((options?.period_kinds ?? []).find((entry) => entry.kind === kind)?.display_name ?? kind).toLowerCase();

  /** Where a winner's page is. An award is not always won by a player — a pack can rank maps or bosses. */
  const winnerHref = (target: string | null, type: string | null): string | null => winnerPath(serverRef, target, type);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Awards</h1>
          <p>
            {tab === "periods"
              ? `What each ${
                  (periods.data?.period_kinds ?? []).find((entry) => entry.kind === periods.data?.kind)
                    ?.display_name.toLowerCase() ?? "period"
                } gave out on ${serverRef}, ${perScope ? "the last one of each" : "newest first"}`
              : tab === "wall"
                ? `${held} of ${(wall.data?.items ?? []).length} award(s) currently held on ${serverRef}`
                : tab === "leaders"
                  ? `${(leaders.data?.total ?? 0).toLocaleString()} winner(s) ${
                      activeFilters ? "of the awards that match" : "of every award given"
                    } on ${serverRef}, the most golds first`
                  : `${(log.data?.total ?? 0).toLocaleString()} award(s) ${
                      activeFilters ? "match" : "ever given"
                    } on ${serverRef}`}
          </p>
        </div>
      </header>

      <div className="toolbar">
        <Tabs
          value={tab}
          onChange={(next) => update({ tab: next === "periods" ? undefined : next })}
          options={[
            { value: "periods", label: "By period" },
            { value: "wall", label: "Who holds what" },
            { value: "log", label: "Search every award" },
            { value: "leaders", label: "Leaders" },
            { value: "definitions", label: "Definitions" },
          ]}
          label="How to show the awards"
          idPrefix="awards"
        />

        {tab === "periods" && (periods.data?.period_kinds ?? []).some((kind) => kind.scope_role) && (
          <select
            className="input input-narrow"
            aria-label="Read the periods newest first, or one per map"
            value={perScope ? "scope" : "recent"}
            onChange={(event) => update({ per: event.target.value === "scope" ? "scope" : undefined })}
          >
            <option value="recent">Newest first</option>
            <option value="scope">
              {`One per ${
                (periods.data?.period_kinds ?? []).find((kind) => kind.scope_role)?.scope_role ?? "map"
              }`}
            </option>
          </select>
        )}

        {tab === "periods" && (
          <select
            className="input input-narrow"
            aria-label="How many periods of each kind to show"
            value={String(periodChoice)}
            onChange={(event) => update({ periods: event.target.value === "5" ? undefined : event.target.value })}
          >
            <option value="1">The last one</option>
            <option value="5">Last 5</option>
            <option value="10">Last 10</option>
            <option value="25">Last 25</option>
          </select>
        )}

        {tab === "wall" && (
          <>
            <SearchInput value={search} onChange={(next) => update({ q: next })} placeholder="An award or a winner" />
            <select
              className="input input-narrow"
              aria-label="How many past periods to show on each card"
              value={String(historyChoice)}
              onChange={(event) => update({ history: event.target.value === "3" ? undefined : event.target.value })}
            >
              <option value="1">Holder only</option>
              <option value="3">Last 3</option>
              <option value="5">Last 5</option>
              <option value="10">Last 10</option>
            </select>
          </>
        )}

        {searching && (
          <>
            {/* the medal table ranks winners, so "who won it" and "which placing" are the log's alone */}
            {tab === "log" && (
              <SearchInput
                value={filters.winner}
                onChange={(next) => update({ winner: next })}
                placeholder="Who won it — a name or a SteamID"
              />
            )}
            <SearchInput
              value={filters.award_name}
              onChange={(next) => update({ award_name: next, award_key: undefined })}
              placeholder="An award's name"
            />
            <select
              className="input input-filter"
              aria-label="Award"
              value={filters.award_key}
              onChange={(event) => update({ award_key: event.target.value, award_name: undefined })}
            >
              <option value="">Every award</option>
              {awardOptions.map(([key, name]) => (
                <option key={key} value={key}>
                  {name}
                </option>
              ))}
            </select>
            {tab === "log" && (
              <select
                className="input input-narrow"
                aria-label="Order"
                value={sort}
                onChange={(event) => update({ sort: event.target.value })}
              >
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="value">Highest value</option>
              </select>
            )}
            <AdvancedSearch activeCount={activeFilters} onClear={clearFilters} label="More filters">
              <Field label="Period" hint="Which kind of period gave it — a map, a day, a week.">
                <select
                  className="input"
                  value={filters.period_kind}
                  // a period of another kind is not a narrowing of this one: picking a kind forgets it
                  onChange={(event) => update({ period_kind: event.target.value, period_id: undefined })}
                >
                  <option value="">Any period</option>
                  {(options?.period_kinds ?? []).map((entry) => (
                    <option key={entry.kind} value={entry.kind}>
                      {entry.display_name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Which one"
                hint={
                  filters.period_kind
                    ? `One ${kindName(filters.period_kind)} and the awards it gave — the last ${PERIOD_CHOICES}.`
                    : "Pick a kind of period first, then one of its recent periods."
                }
              >
                <select
                  className="input"
                  value={filters.period_id}
                  disabled={!filters.period_kind && !filters.period_id}
                  onChange={(event) => update({ period_id: event.target.value })}
                >
                  <option value="">{filters.period_kind ? `Every ${kindName(filters.period_kind)}` : "Any"}</option>
                  {filters.period_id &&
                    !(periodChoices.data?.items ?? []).some((entry) => String(entry.period_id) === filters.period_id) && (
                      <option value={filters.period_id}>
                        {linkedPeriod
                          ? `${linkedPeriod.scope_target_name ?? linkedPeriod.display_name} · ${formatDate(linkedPeriod.ended_at)}`
                          : `#${filters.period_id}`}
                      </option>
                    )}
                  {(periodChoices.data?.items ?? []).map((entry) => (
                    <option key={entry.period_id} value={String(entry.period_id)}>
                      {entry.scope_name ?? entry.scope_target_name ?? formatDate(entry.started_at)} ·{" "}
                      {formatAgo(entry.ended_at)}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Won on" hint="The map — or whatever a period is scoped to — it was won on.">
                <select
                  className="input"
                  value={filters.scope}
                  onChange={(event) => update({ scope: event.target.value })}
                >
                  <option value="">Anywhere</option>
                  {(options?.scopes ?? []).map((entry) => (
                    <option key={entry.target_name} value={entry.target_name}>
                      {entry.target_name} ({entry.awards.toLocaleString()})
                    </option>
                  ))}
                </select>
              </Field>
              {(options?.entity_types ?? []).length > 1 && (
                <Field label="Won by" hint="What kind of thing won it — players, maps, weapons, clans.">
                  <select
                    className="input"
                    value={filters.entity_type}
                    onChange={(event) => update({ entity_type: event.target.value, target: undefined })}
                  >
                    <option value="">Anything</option>
                    {(options?.entity_types ?? []).map((entry) => (
                      <option key={entry.code} value={entry.code}>
                        {entry.display_name}
                      </option>
                    ))}
                  </select>
                </Field>
              )}
              {tab === "log" && (
                <Field label="Placing" hint="First place only, or a particular step of the podium.">
                  <select
                    className="input"
                    value={filters.rank}
                    onChange={(event) => update({ rank: event.target.value })}
                  >
                    <option value="">Any placing</option>
                    <option value="1">1st only</option>
                    <option value="2">2nd only</option>
                    <option value="3">3rd only</option>
                  </select>
                </Field>
              )}
              <Field label="Given after">
                <input
                  className="input"
                  type="datetime-local"
                  value={filters.since}
                  onChange={(event) => update({ since: event.target.value })}
                />
              </Field>
              <Field label="Given before">
                <input
                  className="input"
                  type="datetime-local"
                  value={filters.until}
                  onChange={(event) => update({ until: event.target.value })}
                />
              </Field>
            </AdvancedSearch>
          </>
        )}

        <span className="spacer" />
        <button
          type="button"
          className="button ghost small"
          onClick={() =>
            tab === "periods"
              ? periods.reload()
              : tab === "wall"
                ? wall.reload()
                : tab === "leaders"
                  ? leaders.reload()
                  : tab === "log"
                    ? log.reload()
                    : definitions.reload()
          }
        >
          Refresh
        </button>
      </div>

      {/* One winner exactly arrives from a link - a map's or a player's own page - rather than from a control,
          so it is said in words, with a way out. */}
      {tab === "log" && filters.target && (
        <p className="row muted">
          Only the awards of{" "}
          <strong>
            {winnerHref(filters.target, filters.entity_type || null) ? (
              <Link to={winnerHref(filters.target, filters.entity_type || null)!}>
                {log.data?.items[0]?.name ?? filters.target}
              </Link>
            ) : (
              filters.target
            )}
          </strong>
          <button type="button" className="button quiet small" onClick={() => update({ target: undefined })}>
            Everyone's
          </button>
        </p>
      )}
      {searching && filters.period_id && linkedPeriod && (
        <p className="row muted">
          The awards of one {linkedPeriod.display_name.toLowerCase()}:{" "}
          <Link to={`/servers/${serverRef}/periods/${linkedPeriod.id}`}>
            {linkedPeriod.scope_target_name ?? linkedPeriod.display_name}, ended {formatDate(linkedPeriod.ended_at)}
          </Link>
          <button type="button" className="button quiet small" onClick={() => update({ period_id: undefined })}>
            Every period
          </button>
        </p>
      )}

      {tab === "periods" &&
        (periods.error ? (
          <ErrorBox error={periods.error} onRetry={periods.reload} />
        ) : periods.loading && !periods.data ? (
          <Spinner />
        ) : (periods.data?.period_kinds ?? []).length === 0 ? (
          <Empty>This server has no period types, so nothing can give an award yet.</Empty>
        ) : perScope && !(periods.data?.period_kinds ?? []).some((kind) => kind.scope_role) ? (
          <Empty>
            None of this server&rsquo;s periods are about a map, so there is nothing to read one at a time.
          </Empty>
        ) : (
          <div className="award-sections">
            {(periods.data?.period_kinds ?? [])
              .filter((kind) => !perScope || kind.scope_role)
              .map((kind, index) => (
                <AwardPeriodKind
                  key={kind.kind}
                  serverRef={serverRef}
                  kind={kind}
                  limit={periodChoice}
                  perScope={perScope}
                  // the finest period is the one that just happened, and the only one already in hand
                  defaultOpen={index === 0}
                  preloaded={kind.kind === periods.data?.kind ? periods.data?.items : undefined}
                />
              ))}
          </div>
        ))}

      {tab === "wall" &&
        (wall.error ? (
          <ErrorBox error={wall.error} onRetry={wall.reload} />
        ) : wall.loading && !wall.data ? (
          <Spinner />
        ) : cards.length === 0 ? (
          <Empty>{needle ? `Nothing matches “${search}”.` : "This server defines no awards yet."}</Empty>
        ) : (
          <div className="award-sections">
            {wallSections.map((section, index) => {
              const cards = (
                <div className="award-wall">
                  {section.items.map((entry) => (
                    <AwardCard
                      key={entry.award_key}
                      entry={entry}
                      serverRef={serverRef}
                      onEdit={() => setEditing(entry)}
                    />
                  ))}
                </div>
              );
              // one kind of period, nothing to choose between: no heading on screen and nothing to collapse (the
              // cards' titles are h3, so a screen reader still gets the level between them and the page's h1)
              if (wallSections.length === 1)
                return (
                  <section key={section.kind ?? "none"}>
                    <h2 className="visually-hidden">{section.label}</h2>
                    {cards}
                  </section>
                );
              return (
                <AwardKindSection
                  key={section.kind ?? "none"}
                  label={section.label}
                  count={section.items.length}
                  defaultOpen={index === 0}
                  level={2}
                >
                  {cards}
                </AwardKindSection>
              );
            })}
          </div>
        ))}

      {tab === "log" && (
        <Card bodyClassName="flush">
          {log.error ? (
            <ErrorBox error={log.error} onRetry={log.reload} />
          ) : log.loading && !log.data ? (
            <Spinner />
          ) : (log.data?.items ?? []).length === 0 ? (
            <Empty>
              {activeFilters ? (
                <>
                  No award matches these filters.{" "}
                  <button type="button" className="button quiet small" onClick={clearFilters}>
                    Clear them
                  </button>
                </>
              ) : (
                "No award has been given on this server yet."
              )}
            </Empty>
          ) : (
            <>
              {/* One heading per award, the placings of that award under it. The award's own name is no
                  longer a column: it was the widest one and it repeated on every row of a group. */}
              <Table
                align={[undefined, undefined, "right", undefined, undefined]}
                head={["", "Winner", "Value", "Period", "When"]}
              >
                {logGroups.map((group) => (
                  <Fragment key={group.key}>
                    <tr className="award-group">
                      <th colSpan={5} scope="colgroup">
                        <span className="award-group-head">
                          <AwardMark src={group.image} name={group.name} size="sm" />
                          <span className="award-group-name truncate" title={group.description ?? group.name}>
                            {/* the group heading names a trophy, so it links to the trophy's page */}
                            <Link to={`/servers/${serverRef}/awards/${encodeURIComponent(group.key)}`}>
                              {group.name}
                            </Link>
                          </span>
                          <code className="muted">{group.key}</code>
                          {group.kind && <Badge>per {kindName(group.kind)}</Badge>}
                          <span className="spacer" />
                          <span className="muted award-group-count">
                            {group.awards.length} shown
                          </span>
                        </span>
                      </th>
                    </tr>
                    {group.awards.map((award) => {
                      const href = winnerHref(award.target_name, award.entity_type);
                      return (
                        <tr key={`${award.award_key}-${award.period_id}-${award.rank}-${award.target_name}`}>
                          <td className="shrink">
                            <Medal rank={award.rank} />
                          </td>
                          <td>
                            <span className="cell-main">
                              <Thumb
                                src={award.image}
                                name={award.name ?? award.target_name ?? "?"}
                                size="xs"
                                rounded={award.entity_type === "player"}
                              />
                              {href ? (
                                <Link to={href} className="truncate">
                                  {award.name ?? award.target_name}
                                </Link>
                              ) : (
                                <span className="truncate">{award.name ?? "—"}</span>
                              )}
                            </span>
                          </td>
                          <td className="numeric">{formatValue(award.value)}</td>
                          <td className="muted">
                            {award.period_id ? (
                              <Link to={`/servers/${serverRef}/periods/${award.period_id}`}>
                                {award.period_scope_target_name ?? award.period_kind}
                              </Link>
                            ) : (
                              (award.period_kind ?? "—")
                            )}
                            {award.period_scope_target_name && award.period_kind && ` · ${award.period_kind}`}
                          </td>
                          <td className="muted" title={formatDate(award.period_ended_at)}>
                            {formatAgo(award.period_ended_at)}
                          </td>
                        </tr>
                      );
                    })}
                  </Fragment>
                ))}
              </Table>
              <Pager
                total={log.data?.total ?? 0}
                limit={log.data?.limit ?? 50}
                offset={offset}
                onChange={(next) => update({ offset: next ? String(next) : undefined }, true)}
              />
            </>
          )}
        </Card>
      )}

      {tab === "leaders" && (
        <Card bodyClassName="flush">
          {leaders.error ? (
            <ErrorBox error={leaders.error} onRetry={leaders.reload} />
          ) : leaders.loading && !leaders.data ? (
            <Spinner />
          ) : (leaders.data?.items ?? []).length === 0 ? (
            <Empty>
              {activeFilters ? (
                <>
                  Nobody has won an award that matches these filters.{" "}
                  <button type="button" className="button quiet small" onClick={clearFilters}>
                    Clear them
                  </button>
                </>
              ) : (
                "No award has been given on this server yet."
              )}
            </Empty>
          ) : (
            <>
              {/* A medal table: golds first, then silvers, then bronzes - the order the Olympics read it in, and the
                  one that makes "won it twice" beat "placed in it five times". Each row ends in the log narrowed
                  to that winner and to the same search, which is where the medals were counted from. */}
              {offset === 0 && (
                <Podium
                  className="podium-in-card"
                  label="The three with the most medals"
                  entries={(leaders.data?.items ?? []).slice(0, 3).map((leader) => ({
                    key: String(leader.entity_id),
                    place: leader.position,
                    name: leader.name ?? leader.target_name ?? "?",
                    image: leader.image,
                    href: winnerHref(leader.target_name, leader.entity_type),
                    rounded: leader.entity_type === "player",
                    fit: leader.image_fit,
                    value: (
                      <span className="podium-medals">
                        <span title={`${leader.golds} gold`}><Medal rank={1} /> {leader.golds}</span>
                        <span title={`${leader.silvers} silver`}><Medal rank={2} /> {leader.silvers}</span>
                        <span title={`${leader.bronzes} bronze`}><Medal rank={3} /> {leader.bronzes}</span>
                      </span>
                    ),
                    extra: `${leader.podiums.toLocaleString()} placing${leader.podiums === 1 ? "" : "s"}`,
                  }))}
                />
              )}
              <Table
                align={["right", undefined, "right", "right", "right", "right", undefined, undefined]}
                head={[
                  "#",
                  "Winner",
                  <Medal key="gold" rank={1} />,
                  <Medal key="silver" rank={2} />,
                  <Medal key="bronze" rank={3} />,
                  "Placings",
                  "Last won",
                  "",
                ]}
              >
                {(leaders.data?.items ?? []).map((leader) => {
                  const href = winnerHref(leader.target_name, leader.entity_type);
                  return (
                    <tr key={leader.entity_id}>
                      <td className="numeric shrink muted">{leader.position}</td>
                      <td>
                        <span className="cell-main">
                          <Thumb
                            src={leader.image}
                            name={leader.name ?? leader.target_name ?? "?"}
                            size="sm"
                            rounded={leader.entity_type === "player"}
                            fit={leader.image_fit}
                          />
                          {href ? (
                            <Link to={href} className="truncate">
                              {leader.name ?? leader.target_name}
                            </Link>
                          ) : (
                            <span className="truncate">{leader.name ?? "—"}</span>
                          )}
                        </span>
                      </td>
                      <td className="numeric">
                        <strong>{leader.golds.toLocaleString()}</strong>
                      </td>
                      <td className="numeric">{leader.silvers.toLocaleString()}</td>
                      <td className="numeric">{leader.bronzes.toLocaleString()}</td>
                      <td className="numeric muted">{leader.podiums.toLocaleString()}</td>
                      <td className="muted nowrap" title={formatDate(leader.last_won)}>
                        {formatAgo(leader.last_won)}
                      </td>
                      <td className="shrink">
                        <Link
                          className="button quiet small"
                          to={awardLogHref(serverRef, {
                            ...Object.fromEntries(LEADER_FILTERS.map((key) => [key, filters[key]])),
                            entity_type: leader.entity_type,
                            target: leader.target_name,
                          })}
                        >
                          Their awards
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </Table>
              <Pager
                total={leaders.data?.total ?? 0}
                limit={leaders.data?.limit ?? 50}
                offset={offset}
                onChange={(next) => update({ offset: next ? String(next) : undefined }, true)}
              />
              {leaders.data?.hidden_players_excluded && (
                <p className="muted small-print" style={{ padding: "0 1rem 1rem" }}>
                  Players who hid their rank or their profile are not ranked here, as on the leaderboard.
                </p>
              )}
            </>
          )}
        </Card>
      )}

      {tab === "definitions" &&
        (definitions.error ? (
          <ErrorBox error={definitions.error} onRetry={definitions.reload} />
        ) : definitions.loading && !definitions.data ? (
          <Spinner />
        ) : (
          <AwardDefinitionEditor
            serverRef={serverRef}
            items={definitions.data?.items ?? []}
            kinds={definitions.data?.kinds ?? []}
            entityTypes={entityTypeCodes(schema.data)}
            onChanged={definitions.reload}
          />
        ))}

      {editing && (
        <AwardPresentationDialog
          serverRef={serverRef}
          award={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            wall.reload();
          }}
        />
      )}
    </>
  );
}

/**
 * One kind of period, and the periods of it that gave awards — the periods tab's own section.
 *
 * The finest kind opens with the page and arrives with it (the first request answers for it); every other kind
 * is a heading until somebody opens it, and then asks for its own periods. A server with four kinds of period
 * is four headings and one open list, not four screens.
 */
function AwardPeriodKind({
  serverRef,
  kind,
  limit,
  perScope,
  defaultOpen,
  preloaded,
}: {
  serverRef: string;
  kind: PeriodKind;
  limit: number;
  /** Read the last period of each scope — each map — instead of the last periods. */
  perScope: boolean;
  defaultOpen: boolean;
  /** The periods the page already has for this kind, when it is the one the first request answered for. */
  preloaded?: AwardPeriodEntry[];
}) {
  const [open, setOpen] = useState(defaultOpen);
  const lazy = useApi<AwardPeriodsPayload>(
    open && !preloaded ? serverPath(serverRef, "/awards/periods") : null,
    { kind: kind.kind, limit, latest_per_scope: perScope || undefined },
  );
  const items = preloaded ?? lazy.data?.items;
  const newest = items?.[0];

  return (
    <section className="award-kind-section">
      <AwardPeriodHead
        label={kind.display_name}
        count={items?.length}
        meta={newest ? `last ${formatAgo(newest.ended_at)}` : undefined}
        open={open}
        onToggle={() => setOpen(!open)}
        level={2}
      />
      {open &&
        (lazy.error ? (
          <ErrorBox error={lazy.error} onRetry={lazy.reload} />
        ) : !items ? (
          <Spinner />
        ) : items.length === 0 ? (
          <Empty>{`No ${kind.display_name.toLowerCase()} has given an award yet.`}</Empty>
        ) : (
          <>
            {/* the newest period of the finest kind - the map that just ended - is the stage: its first award as a
                podium, the others beside it. The rest are rows that say who won before they are opened. */}
            {defaultOpen && <AwardStage entry={items[0]} kind={kind} serverRef={serverRef} />}
            {items.length > (defaultOpen ? 1 : 0) && (
              <ul className="award-period-list">
                {items.slice(defaultOpen ? 1 : 0).map((entry, index) => (
                  <AwardPeriodRow
                    key={entry.period_id}
                    entry={entry}
                    serverRef={serverRef}
                    // a kind opened by hand: its newest period opens with it
                    defaultOpen={!defaultOpen && index === 0}
                  />
                ))}
              </ul>
            )}
          </>
        ))}
    </section>
  );
}

/**
 * One period: what it was, and — once opened — every award it gave with its podium.
 *
 * The header is the period, not an award: the map it was played on, how much it handed out, and when it ended.
 * That is the line somebody scans ("ze_bathroom, two hours ago"), and the trophies are what they came for once
 * they have found it.
 */
function AwardPeriodRow({
  entry,
  serverRef,
  defaultOpen,
}: {
  entry: AwardPeriodEntry;
  serverRef: string;
  defaultOpen: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const label = entry.scope_name ?? entry.scope_target_name ?? formatDate(entry.ended_at);
  const scopeHref =
    entry.scope_entity_type && entry.scope_target_name
      ? `/servers/${serverRef}/types/${encodeURIComponent(entry.scope_entity_type)}/${encodeURIComponent(
          entry.scope_target_name,
        )}`
      : null;

  return (
    <li className="award-period">
      <button
        type="button"
        className="award-period-row"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <IconChevronDown className={open ? "chevron open" : "chevron"} />
        <span className="award-period-scope truncate">{label}</span>
        <span className="muted award-period-count">
          {entry.awards.length.toLocaleString()} award{entry.awards.length === 1 ? "" : "s"}
        </span>
        <span className="spacer" />
        {/* who won it, before it is opened: the winner of each award, their pictures in a row */}
        <WinnerFaces entry={entry} />
        <span className="muted nowrap" title={formatDate(entry.ended_at)}>
          {formatAgo(entry.ended_at)}
        </span>
      </button>

      {open && (
        <div className="award-period-body">
          <div className="award-given-grid">
            {entry.awards.map((given) => (
              <AwardGivenCard key={given.award_key} given={given} serverRef={serverRef} />
            ))}
          </div>
          <div className="row award-period-links">
            <Link className="button quiet small" to={`/servers/${serverRef}/periods/${entry.period_id}`}>
              The whole period
            </Link>
            {scopeHref && (
              <Link className="button quiet small" to={scopeHref}>
                {label}
              </Link>
            )}
          </div>
        </div>
      )}
    </li>
  );
}


/**
 * One award's card: its picture, who holds it, the runners-up, and the periods before this one.
 *
 * The past periods are the point of the redesign. A wall of current holders is a snapshot that answers a
 * question nobody asked twice; "LowParty, then Jerry, then Mr. Dolly" in three short lines is the thing people
 * actually scroll an award for, and it costs no extra request — the showcase carries it.
 */
function AwardCard({
  entry,
  serverRef,
  onEdit,
}: {
  entry: AwardShowcase;
  serverRef: string;
  onEdit: () => void;
}) {
  const [winner, ...runnersUp] = entry.winners;
  const href = (target: string | null, type: string | null): string | null => {
    const code = type ?? entry.entity_type;
    if (target === null) return null;
    if (code === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
    // without a type there is no page to link to: the name alone beats a link that 404s
    return code ? `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(target)}` : null;
  };
  // the current period is already drawn above as the holder: the strip is what came *before* it
  const past = entry.history.slice(1);

  return (
    <article className={`award-card${winner ? "" : " vacant"}`}>
      <header className="award-card-head">
        <AwardMark src={entry.image} name={entry.display_name} size="md" />
        <div style={{ minWidth: 0, flex: 1 }}>
          <h3 className="truncate" title={entry.description ?? entry.display_name}>
            {/* the card is a snapshot; the trophy's own page is whose it is and every time it was given */}
            <Link to={`/servers/${serverRef}/awards/${encodeURIComponent(entry.award_key)}`}>
              {entry.display_name}
            </Link>
          </h3>
          <p className="muted flush">
            {entry.period_kind ?? "—"}
            {entry.scope_target ? ` · ${entry.scope_target}` : ""}
            {entry.times_awarded > 0 && ` · given ${entry.times_awarded.toLocaleString()}×`}
          </p>
        </div>
        <div className="row nowrap" style={{ alignItems: "flex-start" }}>
          {!entry.defined && <Badge tone="warn">retired</Badge>}
          {entry.defined && !entry.is_active && <Badge>inactive</Badge>}
          {entry.defined && (
            <Can permission="definitions.manage">
              <button
                type="button"
                className="button quiet small"
                aria-label={`Change the picture of ${entry.display_name}`}
                onClick={onEdit}
              >
                <IconImage />
              </button>
            </Can>
          )}
        </div>
      </header>

      {winner ? (
        <>
          <div className="award-winner">
            <Medal rank={winner.rank} />
            <Thumb
              src={winner.image}
              name={winner.name ?? winner.target_name ?? "?"}
              size="md"
              rounded={(winner.entity_type ?? entry.entity_type) === "player"}
            />
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="award-winner-name truncate">
                {href(winner.target_name, winner.entity_type) ? (
                  <Link to={href(winner.target_name, winner.entity_type)!}>{winner.name ?? winner.target_name}</Link>
                ) : (
                  (winner.name ?? "—")
                )}
              </div>
              <div className="award-winner-label muted">holds it</div>
            </div>
            <div className="award-winner-value">{formatValue(winner.value)}</div>
          </div>

          {runnersUp.length > 0 && (
            <ul className="award-runners">
              {runnersUp.map((runner) => (
                <li key={runner.rank}>
                  <Medal rank={runner.rank} />
                  <span className="truncate" style={{ flex: 1 }}>
                    {href(runner.target_name, runner.entity_type) ? (
                      <Link to={href(runner.target_name, runner.entity_type)!}>
                        {runner.name ?? runner.target_name}
                      </Link>
                    ) : (
                      (runner.name ?? "—")
                    )}
                  </span>
                  <span className="award-runner-value">{formatValue(runner.value)}</span>
                </li>
              ))}
            </ul>
          )}

          {past.length > 0 && (
            <div className="award-history">
              <span className="side-label">Before that</span>
              <ul className="award-past-list">
                {past.map((group) => (
                  <AwardPastLine
                    key={group.period_id ?? group.ended_at}
                    scope={group.scope_target_name}
                    endedAt={group.ended_at}
                    winners={group.winners}
                    periodId={group.period_id}
                    serverRef={serverRef}
                    href={(entrant) => href(entrant.target_name, entrant.entity_type)}
                  />
                ))}
              </ul>
            </div>
          )}
        </>
      ) : (
        <p className="muted award-vacant">
          <IconAwards /> Nobody has won this yet.
        </p>
      )}

      <footer className="award-card-foot muted">
        {entry.period?.id ? (
          <Link to={`/servers/${serverRef}/periods/${entry.period.id}`}>
            {entry.period.scope_target_name ?? entry.period.kind} · {formatAgo(entry.period.ended_at)}
          </Link>
        ) : (
          "—"
        )}
      </footer>
    </article>
  );
}

/**
 * The picture, name and description of one award.
 *
 * Not what it ranks: that is an expression the daemon compiles against the stat definitions, and changing it
 * would mean re-resolving it and reporting which stats it can no longer read. A pack still owns the ranking —
 * this is the panel finally being able to put a trophy beside it, which until now needed hand-written SQL.
 *
 * The picture is set in `ImageInput`, the same field every other picture in the panel is set in (#243). This
 * dialog predates it and kept a bare text input, with a hint that said there was no upload — which stopped
 * being true with #170 and #196. An award is the ONE picture somebody is most likely to have as a file rather
 * than as a URL: a trophy a clan drew, cut out of a bigger image, for an award only this server gives. So the
 * one place that could not take a file was the place that needed it most, and it is now upload, choose from
 * what is already there, and crop — square, because `AwardMark` draws it in a disc.
 */
function AwardPresentationDialog({
  serverRef,
  award,
  onClose,
  onSaved,
}: {
  serverRef: string;
  award: AwardShowcase;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [image, setImage] = useState(award.image ?? "");
  const [displayName, setDisplayName] = useState(award.display_name);
  const [description, setDescription] = useState(award.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.patch(
        serverPath(
          serverRef,
          `/awards/${encodeURIComponent(award.period_kind ?? "")}/${encodeURIComponent(award.award_key)}`,
        ),
        {
          image,
          display_name: displayName,
          description,
          scope_target: award.scope_target ?? "",
        },
      );
      toast.success(`${displayName} saved`);
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Edit ${award.display_name}`}
      footer={
        <div className="row end">
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="award-form" className="button" disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      }
    >
      <form id="award-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}

        <div className="row" style={{ alignItems: "center", gap: "1rem" }}>
          <AwardMark src={image || null} name={displayName} size="lg" />
          <p className="field-hint flush">
            What the trophy wall and a player&rsquo;s profile draw for this award. Without one it falls back to a
            trophy glyph, which is a deliberate look rather than a gap.
          </p>
        </div>

        {/* `preview` is off because the real `AwardMark` is already drawn above, at the size the wall uses */}
        <Field
          label="Picture"
          htmlFor="award-image"
          hint="Upload a file, choose one already uploaded, or paste a path or a URL. The daemon stores the text either way — cropping is done before it is uploaded, never on the server."
        >
          <ImageInput
            id="award-image"
            placeholder="/images/awards/best-infector.png"
            value={image}
            onChange={setImage}
            preview={false}
            previewName={displayName}
            rounded
          />
        </Field>

        <Field label="Name" htmlFor="award-name">
          <input
            id="award-name"
            className="input"
            required
            maxLength={128}
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </Field>

        <Field
          label="Description"
          htmlFor="award-description"
          hint="Shown as the card's tooltip. What somebody has to do to win it."
        >
          <input
            id="award-description"
            className="input"
            maxLength={256}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>

        <p className="field-hint flush">
          What this award <strong>ranks</strong> is not here: it is an expression the daemon compiles against the
          stat definitions, and it belongs to the game pack (<code>value_config</code>).
        </p>
      </form>
    </Modal>
  );
}



/** The winners of a period's awards (each award's first place, each winner once) as a row of overlapping pictures. */
function WinnerFaces({ entry }: { entry: AwardPeriodEntry }) {
  const seen = new Map<string, { name: string; image: string | null; rounded: boolean; awards: string[] }>();
  for (const given of entry.awards) {
    const first = given.winners.find((winner) => winner.rank === 1);
    if (!first) continue;
    const key = first.target_name ?? first.name ?? "?";
    const known = seen.get(key);
    if (known) known.awards.push(given.display_name);
    else seen.set(key, {
      name: first.name ?? first.target_name ?? "?",
      image: first.image,
      rounded: first.entity_type === "player",
      awards: [given.display_name],
    });
  }
  const faces = [...seen.values()];
  if (faces.length === 0) return null;
  return (
    <span className="winner-faces" aria-label={faces.map((face) => `${face.name}: ${face.awards.join(", ")}`).join("; ")}>
      {faces.slice(0, 5).map((face) => (
        <span key={face.name} title={`${face.name} won ${face.awards.join(", ")}`}>
          <Thumb src={face.image} name={face.name} size="xs" rounded={face.rounded} />
        </span>
      ))}
      {faces.length > 5 && <span className="winner-faces-more">+{faces.length - 5}</span>}
    </span>
  );
}

/**
 * The period that just ended, on a stage: what it was (the map, when it ended), its first award as a podium and
 * every other award it gave beside it. It is what somebody opening the awards after a map came to see.
 */
function AwardStage({ entry, kind, serverRef }: { entry: AwardPeriodEntry; kind: PeriodKind; serverRef: string }) {
  const label = entry.scope_name ?? entry.scope_target_name ?? formatDate(entry.ended_at);
  const scopeHref =
    entry.scope_entity_type && entry.scope_target_name
      ? `/servers/${serverRef}/types/${encodeURIComponent(entry.scope_entity_type)}/${encodeURIComponent(entry.scope_target_name)}`
      : null;
  const [lead, ...rest] = entry.awards;
  return (
    <section className="award-stage" aria-label={`The last ${kind.display_name.toLowerCase()}: ${label}`}>
      <header className="award-stage-head">
        <div className="award-stage-title-block">
          <h3 className="award-stage-title truncate" title={label}>
            {scopeHref ? <Link to={scopeHref}>{label}</Link> : label}
          </h3>
          <p className="muted flush">
            The last {kind.display_name.toLowerCase()}, ended <span title={formatDate(entry.ended_at)}>{formatAgo(entry.ended_at)}</span>
            {" - "}
            {entry.awards.length.toLocaleString()} award{entry.awards.length === 1 ? "" : "s"} given
          </p>
        </div>
        <Link className="button ghost small" to={`/servers/${serverRef}/periods/${entry.period_id}`}>
          Everything it counted
        </Link>
      </header>
      {lead ? (
        <div className={`award-stage-body${rest.length === 0 ? " single" : ""}`}>
          <figure className="award-stage-lead">
            <figcaption className="award-stage-caption">
              <AwardMark src={lead.image} name={lead.display_name} size="md" />
              <span>
                <Link className="award-stage-award" to={`/servers/${serverRef}/awards/${encodeURIComponent(lead.award_key)}`}>
                  {lead.display_name}
                </Link>
                {lead.description && <span className="muted award-stage-desc">{lead.description}</span>}
              </span>
            </figcaption>
            <Podium
              label={`${lead.display_name}: the top three`}
              entries={lead.winners.slice(0, 3).map((winner) => ({
                key: `${winner.rank}-${winner.target_name}`,
                place: winner.rank,
                name: winner.name ?? winner.target_name ?? "?",
                image: winner.image,
                href: winnerPath(serverRef, winner.target_name, winner.entity_type),
                rounded: winner.entity_type === "player",
                fit: winner.image_fit,
                value: formatValue(winner.value),
              }))}
            />
          </figure>
          {rest.length > 0 && (
            <div className="award-stage-rest">
              {rest.map((given) => (
                <AwardGivenCard key={given.award_key} given={given} serverRef={serverRef} />
              ))}
            </div>
          )}
        </div>
      ) : (
        <Empty>Nobody met an award's condition in this one.</Empty>
      )}
    </section>
  );
}
