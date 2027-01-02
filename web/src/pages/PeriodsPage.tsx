/**
 * Periods: what was played on a server, day by day, as the maps' pictures; what is being played leads.
 *
 * Every kind of window the pack counts in is there too, nested (`?kind=nested`). A pack gives each kind a `level` — a week is wider than a day, which is wider than a map — so a flat list of
 * every period newest-first mixes four kinds into one stream and says nothing about which map belonged to which
 * day. That view starts at the widest kind and lets each row open to show the periods that ran inside it, one
 * level at a time. A level is only fetched when somebody opens it (`?parent_id=`), so a week with four hundred
 * maps under it costs nothing until it is asked for.
 *
 * The open periods come from the daemon's memory and are still counting, so they lead.
 *
 * The second tab is the definitions: the period types themselves. They used to arrive one way only — a game
 * pack, imported into a game's defaults and cloned into a server — so adding a kind of window to count in
 * meant writing SQL. They are history and configuration in the same place for a reason: whether a type can be
 * deleted at all is a question about the periods on the first tab.
 */
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { OpenPeriod, Page, Period, PeriodDetail, PeriodTypeDefinition } from "../api/types";
import { AwardMark, groupGivenAwards } from "../components/Awards";
import { dayName } from "../components/GainsTable";
import { PeriodTiles, secondsOf } from "../components/PeriodTiles";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import PeriodTypeEditor from "../components/PeriodTypeEditor";
import { SearchPicker } from "../components/SearchPicker";
import { IconChevronDown } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  LiveDuration,
  Pager,
  SoftImage,
  Spinner,
  Table,
  Tabs,
  Thumb,
  formatDate,
  formatDuration,
  formatTypedValue,
  useConfirm,
  useToast,
} from "../components/ui";

interface PeriodKindRow {
  kind: string;
  display_name: string;
  is_active: boolean;
  level: number | null;
  is_open?: boolean;
  /** what its periods are about (map): the page can be searched by it */
  scope_role?: string | null;
}

interface PeriodsPayload extends Page<Period> {
  open: OpenPeriod[];
  kinds: PeriodKindRow[];
}

type View = "history" | "types";

const VIEWS: { value: View; label: string }[] = [
  { value: "history", label: "History" },
  { value: "types", label: "Period types" },
];

/** A date-time field gives a local moment; the API takes an instant and the daemon stores UTC. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

/** `scope`: what the periods were about, by name - every time ze_mako was played, rather than one of those times. */
/** The value of `kind` that lists every kind as a tree, the widest first. */
const NESTED = "nested";

const PERIODS_SEARCH = { kind: "", scope: "", state: "any", since: "", until: "" };

export default function PeriodsPage() {
  const { serverRef = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const view = (VIEWS.find((entry) => entry.value === params.get("view"))?.value ?? "history") as View;
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(PERIODS_SEARCH);
  const kind = url.kind;
  // "": what was played, day by day; "nested": the tree of every kind; else the periods of one kind
  const nested = kind === NESTED;
  const state = (["open", "closed"].includes(url.state) ? url.state : "any") as "any" | "open" | "closed";
  const { since, until } = url;
  const setState = (value: "any" | "open" | "closed") => setUrl({ state: value });
  const setSince = (value: string) => setUrl({ since: value });
  const setUntil = (value: string) => setUrl({ until: value });
  const [offset, setOffset] = useState(0);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const { data, error, loading, reload } = useApi<PeriodsPayload>(serverPath(serverRef, "/periods"), {
    kind: kind && !nested ? kind : undefined,
    // nested: only the periods that are inside no other, so the tree starts at its top instead of listing
    // every week, day and map at once and then again under each other
    roots: kind && !nested ? undefined : true,
    scope: url.scope || undefined,
    state,
    since: asMoment(since),
    until: asMoment(until),
    limit: 50,
    offset,
  });
  const types = useApi<Page<PeriodTypeDefinition>>(
    view === "types" ? serverPath(serverRef, "/period-types") : null,
  );
  const activeFilters = [state === "any" ? "" : state, since, until].filter(Boolean).length;
  const kinds = data?.kinds ?? [];
  // the kind a map is searched in: the one chosen when it is about something, else the first that is (map)
  const scopeKind = kinds.find((item) => item.kind === kind && item.scope_role) ?? (kind && !nested ? undefined : kinds.find((item) => item.scope_role));
  // the maps, as pictures by day: what this page opens on, and what one map's own list is
  const gallery = Boolean(scopeKind) && !nested;
  const played = useApi<PeriodsPayload>(
    view === "history" && gallery && !kind ? serverPath(serverRef, "/periods") : null,
    { kind: scopeKind?.kind, state, since: asMoment(since), until: asMoment(until), limit: 50, offset },
  );
  const listed = kind || !gallery ? { data, error, loading, reload } : played;
  const scopes = useApi<{ items: { target_name: string; periods: number; last_started_at: string | null }[] }>(
    view === "history" && scopeKind ? serverPath(serverRef, "/periods/scopes") : null,
    { kind: scopeKind?.kind },
  );
  const scopeRow = (scopes.data?.items ?? []).find((row) => row.target_name === url.scope);
  const setScope = (value: string) => {
    setUrl(value && scopeKind ? { scope: value, kind: scopeKind.kind } : { scope: "" });
    setOffset(0);
  };

  async function close(periodKind: string) {
    const confirmed = await confirm({
      title: `Close the open ${periodKind} period now?`,
      body: "It ends now and its awards are computed as if it had ended normally. A closed period cannot be reopened.",
      confirmLabel: "Close the period",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.post(serverPath(serverRef, `/periods/${encodeURIComponent(periodKind)}/close`));
      toast.success(`The ${periodKind} period was closed`, "Its awards were computed as if it had ended normally.");
      reload();
    } catch (caught) {
      toast.failure(`Could not close the ${periodKind} period`, caught);
    }
  }

  const tabs = (
    <Tabs
      value={view}
      onChange={(next) => setParams(next === "history" ? {} : { view: next }, { replace: true })}
      options={VIEWS}
      label="What to show"
      idPrefix="periods"
    />
  );

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Periods</h1>
          <p>What was played on {serverRef}, and everything that was counted while it was.</p>
        </div>
      </header>

      {view === "types" && <div className="toolbar">{tabs}</div>}

      {confirmDialog}

      {view === "types" &&
        (types.error ? (
          <ErrorBox error={types.error} onRetry={types.reload} />
        ) : types.loading && !types.data ? (
          <Spinner />
        ) : (
          <PeriodTypeEditor
            serverRef={serverRef}
            items={types.data?.items ?? []}
            onChanged={() => {
              types.reload();
              reload();            // the filter's list of kinds comes from the periods payload
            }}
          />
        ))}

      {view === "history" && (
      <>
      <div className="toolbar">
        {tabs}
        <select
          className="input input-filter"
          aria-label="Period kind"
          value={kind}
          onChange={(event) => {
            setUrl({ kind: event.target.value, scope: "" });
            setOffset(0);
          }}
        >
          <option value="">{scopeKind ? `Every ${scopeKind.display_name.toLowerCase()}, day by day` : "Everything, widest first"}</option>
          {(scopeKind || nested) && <option value={NESTED}>Everything, widest first</option>}
          {kinds.map((item) => (
            <option key={item.kind} value={item.kind}>
              Only {item.display_name.toLowerCase()}
            </option>
          ))}
        </select>
        {scopeKind && (
          <SearchPicker
            className="periods-scope"
            ariaLabel={`Which ${scopeKind.scope_role ?? "one"}`}
            options={(scopes.data?.items ?? []).map((row) => ({
              value: row.target_name,
              label: row.target_name,
              key: "",
              note: `${row.periods.toLocaleString()}×`,
            }))}
            value={url.scope}
            onChange={setScope}
            emptyLabel={`Every ${scopeKind.scope_role ?? scopeKind.display_name.toLowerCase()}`}
            searchPlaceholder={`Search a ${scopeKind.scope_role ?? "name"}…`}
          />
        )}
        <AdvancedSearch
          activeCount={activeFilters}
          onClear={() => {
            setState("any");
            setSince("");
            setUntil("");
            setOffset(0);
          }}
        >
          <Field label="State">
            <select
              className="input"
              value={state}
              onChange={(event) => {
                setState(event.target.value as typeof state);
                setOffset(0);
              }}
            >
              <option value="any">Open and closed</option>
              <option value="open">Only the open ones</option>
              <option value="closed">Only the closed ones</option>
            </select>
          </Field>
          <Field label="Started after">
            <input
              className="input"
              type="datetime-local"
              value={since}
              onChange={(event) => {
                setSince(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
          <Field label="Started before">
            <input
              className="input"
              type="datetime-local"
              value={until}
              onChange={(event) => {
                setUntil(event.target.value);
                setOffset(0);
              }}
            />
          </Field>
        </AdvancedSearch>
        <span className="spacer" />
        <button type="button" className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </div>

      {url.scope && scopeKind && (
        <Card
          title={url.scope}
          action={
            <div className="scope-links">
              <Link className="button small" to={`/servers/${serverRef}/types/player/reasons?period=${encodeURIComponent(`${scopeKind.kind}:${url.scope}`)}`}>
                Stat changes on it
              </Link>
              <button type="button" className="button ghost small" onClick={() => setScope("")}>
                Clear
              </button>
            </div>
          }
        >
          <p className="muted">
            {scopeRow &&
              `Played ${scopeRow.periods.toLocaleString()} time${scopeRow.periods === 1 ? "" : "s"}, last on ${formatDate(scopeRow.last_started_at)}. `}
            Every time it was played is listed below. Its stat changes add them all up - what each player gained on this {scopeKind.scope_role ?? "one"}, every time together.
          </p>
        </Card>
      )}

      {/* what is going on right now leads: the map being played as its picture, the day and the week beside it */}
      {!url.scope && state !== "closed" && (data?.open ?? []).length > 0 && (
        <section className="now" aria-label="Running now">
          {(data?.open ?? []).filter((period) => period.kind === (scopeKind ?? kinds.find((item) => item.scope_role))?.kind).map((period) => (
            <LiveNow key={period.id} period={period} serverRef={serverRef} onClose={() => close(period.kind)} />
          ))}
          <div className="now-windows">
            {(data?.open ?? []).filter((period) => !period.scope_target_name).map((period) => (
              <LiveWindow key={period.id} period={period} serverRef={serverRef} onClose={() => close(period.kind)} />
            ))}
          </div>
        </section>
      )}

      {listed.error ? (
        <ErrorBox error={listed.error} onRetry={listed.reload} />
      ) : listed.loading && !listed.data ? (
        <Spinner />
      ) : gallery && url.scope ? (
        <>
          {/* one map: every time it was played, by its day rather than by its name and picture again and again */}
          <PeriodTiles periods={listed.data?.items ?? []} serverRef={serverRef} nameOf={(one) => dayName(one.started_at)} />
          <Pager total={listed.data?.total ?? 0} limit={listed.data?.limit ?? 50} offset={offset} onChange={setOffset} />
        </>
      ) : gallery ? (
        <>
          {(listed.data?.items ?? []).length === 0 && <Empty>Nothing was played here yet.</Empty>}
          {byDay((listed.data?.items ?? []).filter((period) => !period.is_open || state === "open")).map((group) => (
            <section key={group.key} className="played-day">
              <div className="match-title-row">
                <h2 className="match-title">{group.name}</h2>
                <span className="muted">
                  {group.periods.length === 1 ? "1 map" : `${group.periods.length} maps`}, {formatDuration(group.seconds)}
                </span>
                <span className="spacer" />
                {group.parent !== null && <Link to={`/servers/${serverRef}/periods/${group.parent}`}>The whole day</Link>}
              </div>
              <PeriodTiles periods={group.periods} serverRef={serverRef} />
            </section>
          ))}
          <Pager total={listed.data?.total ?? 0} limit={listed.data?.limit ?? 50} offset={offset} onChange={setOffset} />
        </>
      ) : (
        <Card title={nested || !kind ? "Everything" : (kinds.find((item) => item.kind === kind)?.display_name ?? "History")} bodyClassName="flush">
          <Table
            head={["Period", "Started", "Duration", "Players", "Awards"]}
            align={[undefined, undefined, "right", "right", "right"]}
            empty={(data?.items ?? []).length === 0}
          >
            {(data?.items ?? []).map((period) => (
              <PeriodRow key={period.id} period={period} serverRef={serverRef} depth={0} nested={!kind || nested} />
            ))}
          </Table>
          <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
        </Card>
      )}
      </>
      )}
    </>
  );
}

/**
 * One period, and — once opened — the periods that ran inside it.
 *
 * The children are their own request, made the first time the row is opened and kept afterwards, so closing and
 * reopening a week costs nothing. The rows are `<tr>`s of the same table rather than a table inside a cell:
 * nesting tables breaks the column alignment that makes a tree readable in the first place.
 */
function PeriodRow({
  period,
  serverRef,
  depth,
  nested,
}: {
  period: Period;
  serverRef: string;
  depth: number;
  nested: boolean;
}) {
  const [open, setOpen] = useState(false);
  const expandable = nested && (period.children_count ?? 0) > 0;
  const children = useApi<PeriodsPayload>(
    open && expandable ? serverPath(serverRef, "/periods") : null,
    { parent_id: period.id, limit: 100 },
  );

  return (
    <>
      <tr className={depth > 0 ? "nested-row" : undefined}>
        <td>
          <span className="tree-cell" style={{ paddingLeft: `${depth * 1.25}rem` }}>
            {expandable ? (
              <button
                type="button"
                className={`twisty${open ? " open" : ""}`}
                aria-expanded={open}
                aria-label={`${open ? "Hide" : "Show"} what ran during this ${period.kind}`}
                onClick={() => setOpen(!open)}
              >
                <IconChevronDown />
              </button>
            ) : (
              <span className="twisty-spacer" aria-hidden="true" />
            )}
            <Link to={`/servers/${serverRef}/periods/${period.id}`} className="truncate">
              {period.scope_target_name ?? period.display_name}
            </Link>
            {period.scope_target_name && <span className="muted">{period.display_name}</span>}
            {period.is_open && <Badge tone="online">open</Badge>}
            {period.aborted && <Badge tone="warn">aborted</Badge>}
            {expandable && (
              <span className="muted">
                {period.children_count} inside
              </span>
            )}
          </span>
        </td>
        <td className="muted">{formatDate(period.started_at)}</td>
        <td className="numeric">{formatDuration(period.duration_seconds)}</td>
        <td className="numeric">{period.players_count}</td>
        <td className="numeric">{period.awards_count}</td>
      </tr>

      {open && children.loading && !children.data && (
        <tr className="nested-row">
          <td colSpan={5}>
            <Spinner label="Loading what ran inside…" />
          </td>
        </tr>
      )}
      {open && children.error && (
        <tr className="nested-row">
          <td colSpan={5}>
            <ErrorBox error={children.error} onRetry={children.reload} />
          </td>
        </tr>
      )}
      {open && (children.data?.items ?? []).length === 0 && !children.loading && !children.error && (
        <tr className="nested-row">
          <td colSpan={5}>
            <Empty>Nothing ran inside this one.</Empty>
          </td>
        </tr>
      )}
      {open &&
        (children.data?.items ?? []).map((child) => (
          <PeriodRow key={child.id} period={child} serverRef={serverRef} depth={depth + 1} nested={nested} />
        ))}
    </>
  );
}


/** The maps of each day, the last day first: what the page lists, and the day's own page to open. */
function byDay(periods: Period[]) {
  const days = new Map<string, Period[]>();
  for (const period of periods) {
    const key = new Date(period.started_at).toDateString();
    days.set(key, [...(days.get(key) ?? []), period]);
  }
  return [...days.entries()].map(([key, found]) => {
    const parents = new Set(found.map((one) => one.parent_id ?? null));
    return {
      key,
      name: dayName(found[0].started_at),
      periods: found,
      seconds: found.reduce((sum, one) => sum + secondsOf(one), 0),
      // a day here can be two of the server's, whose day ends at its own midnight: no link to only one of them
      parent: parents.size === 1 ? [...parents][0] : null,
    };
  });
}

/** Who would win the first award of an open period if it ended now, from its live counters. */
function useLeader(period: OpenPeriod, serverRef: string) {
  const detail = useApi<PeriodDetail>(
    serverPath(serverRef, `/periods/${period.id}`),
    { counters: false },
    { refreshMs: 30000 },
  );
  const award = groupGivenAwards(detail.data?.pending_awards ?? [])[0];
  return { scope: detail.data?.scope, award, first: award?.winners[0] };
}

function Leader({ award, first }: Pick<ReturnType<typeof useLeader>, "award" | "first">) {
  if (!award || !first) return null;
  return (
    <span className="now-leader">
      <Thumb src={first.image} name={first.name ?? first.target_name ?? "?"} size="sm" rounded={first.entity_type === "player"} />
      <span>
        <strong className="truncate">{first.name ?? first.target_name ?? "—"}</strong>
        <span>
          {award.display_name}, {formatTypedValue(first.value, first.value_type)}
        </span>
      </span>
      {award.image && <AwardMark src={award.image} name={award.display_name} size="sm" />}
    </span>
  );
}

function CloseNow({ onClose }: { onClose: () => void }) {
  return (
    <Can permission="periods.manage">
      <button type="button" className="button ghost small" onClick={onClose}>
        Close now
      </button>
    </Can>
  );
}

/** The map being played, as its picture. */
function LiveNow({ period, serverRef, onClose }: { period: OpenPeriod; serverRef: string; onClose: () => void }) {
  const { scope, award, first } = useLeader(period, serverRef);
  return (
    <article className="match now-map">
      <div className="match-backdrop" aria-hidden="true">
        <SoftImage src={scope?.image} />
      </div>
      <div className="match-body">
        <SoftImage className="match-picture" src={scope?.image} />
        <div className="match-text">
          <p className="match-kind">
            {period.display_name}
            <Badge tone="online">Live</Badge>
          </p>
          <h2>
            <Link to={`/servers/${serverRef}/periods/${period.id}`}>{scope?.name ?? period.scope_target_name}</Link>
          </h2>
          <p className="match-facts">
            <strong>
              <LiveDuration seconds={secondsSince(period.started_at)} live withSeconds={false} />
            </strong>
            <span>
              {period.players_count.toLocaleString()} {period.players_count === 1 ? "player" : "players"}
            </span>
          </p>
          <Leader award={award} first={first} />
        </div>
      </div>
      <CloseNow onClose={onClose} />
    </article>
  );
}

/** A day or a week that is going on: how far through it is, and who leads it. */
function LiveWindow({ period, serverRef, onClose }: { period: OpenPeriod; serverRef: string; onClose: () => void }) {
  const { award, first } = useLeader(period, serverRef);
  const elapsed = secondsSince(period.started_at);
  const length = period.interval_days ? period.interval_days * 86400 : null;
  const done = length ? Math.min(1, elapsed / length) : null;
  return (
    <article className="now-window">
      <header>
        <h2>
          <Link to={`/servers/${serverRef}/periods/${period.id}`}>{period.display_name}</Link>
        </h2>
        <span className="muted" title={`Started ${formatDate(period.started_at)}`}>
          {length && elapsed < length ? `ends in ${formatDuration(Math.round(length - elapsed))}` : `for ${formatDuration(Math.round(elapsed))}`}
        </span>
      </header>
      {done !== null && (
        <span
          className="period-progress"
          role="progressbar"
          aria-label={`How far through this ${period.display_name.toLowerCase()} is`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(done * 100)}
        >
          <span style={{ width: `${(done * 100).toFixed(1)}%` }} />
        </span>
      )}
      <div className="now-window-foot">
        <Leader award={award} first={first} />
        <CloseNow onClose={onClose} />
      </div>
    </article>
  );
}

const secondsSince = (when: string) => {
  const from = Date.parse(when);
  return Number.isNaN(from) ? 0 : Math.max(0, (Date.now() - from) / 1000);
};
