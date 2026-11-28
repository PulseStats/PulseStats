/**
 * Periods: the windows a server counted stats in, nested the way the game pack nests them.
 *
 * A pack gives each kind a `level` — a week is wider than a day, which is wider than a map — so a flat list of
 * every period newest-first mixes four kinds into one stream and says nothing about which map belonged to which
 * day. This page starts at the widest kind and lets each row open to show the periods that ran inside it, one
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
import type { OpenPeriod, Page, Period, PeriodTypeDefinition } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import PeriodTypeEditor from "../components/PeriodTypeEditor";
import { IconChevronDown } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  Field,
  Pager,
  Spinner,
  Table,
  Tabs,
  formatAgo,
  formatDate,
  formatDuration,
  useConfirm,
  useToast,
} from "../components/ui";

interface PeriodKindRow {
  kind: string;
  display_name: string;
  is_active: boolean;
  level: number | null;
  is_open?: boolean;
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

const PERIODS_SEARCH = { kind: "", state: "any", since: "", until: "" };

export default function PeriodsPage() {
  const { serverRef = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const view = (VIEWS.find((entry) => entry.value === params.get("view"))?.value ?? "history") as View;
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(PERIODS_SEARCH);
  const kind = url.kind;
  const state = (["open", "closed"].includes(url.state) ? url.state : "any") as "any" | "open" | "closed";
  const { since, until } = url;
  const setKind = (value: string) => setUrl({ kind: value });
  const setState = (value: "any" | "open" | "closed") => setUrl({ state: value });
  const setSince = (value: string) => setUrl({ since: value });
  const setUntil = (value: string) => setUrl({ until: value });
  const [offset, setOffset] = useState(0);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const { data, error, loading, reload } = useApi<PeriodsPayload>(serverPath(serverRef, "/periods"), {
    kind: kind || undefined,
    // nested: only the periods that are inside no other, so the tree starts at its top instead of listing
    // every week, day and map at once and then again under each other
    roots: kind ? undefined : true,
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

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Periods</h1>
          <p>Every window {serverRef} counted stats in, widest first — open one to see what ran inside it.</p>
        </div>
      </header>

      <div className="toolbar">
        <Tabs
          value={view}
          onChange={(next) => setParams(next === "history" ? {} : { view: next }, { replace: true })}
          options={VIEWS}
          label="What to show"
          idPrefix="periods"
        />
      </div>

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
        <select
          className="input input-filter"
          aria-label="Period kind"
          value={kind}
          onChange={(event) => {
            setKind(event.target.value);
            setOffset(0);
          }}
        >
          <option value="">Nested, widest first</option>
          {kinds.map((item) => (
            <option key={item.kind} value={item.kind}>
              Only {item.display_name.toLowerCase()}
            </option>
          ))}
        </select>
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

      {/* The open periods are the live ones, so they lead and they are not a table row: a card each says
          what it is about, how long it has been running and what it has counted, which is what somebody
          opening this page is checking (#168). */}
      {(data?.open ?? []).length > 0 && (
        <Card title="Running now" bodyClassName="flush">
          <div className="period-open-grid">
            {(data?.open ?? []).map((period) => (
              <article key={period.id} className="period-open">
                <header className="period-open-head">
                  <span className="dot online" aria-hidden="true" />
                  <Link to={`/servers/${serverRef}/periods/${period.id}`} className="period-open-name truncate">
                    {period.display_name}
                  </Link>
                  <span className="spacer" />
                  <span className="muted nowrap" title={formatDate(period.started_at)}>
                    {formatAgo(period.started_at)}
                  </span>
                </header>
                {period.scope_target_name && (
                  <p className="period-open-scope truncate" title={period.scope_target_name}>
                    {period.scope_target_name}
                  </p>
                )}
                <dl className="period-open-figures">
                  <div>
                    <dt>Players</dt>
                    <dd>{period.players_count.toLocaleString()}</dd>
                  </div>
                  <div>
                    <dt>Counters</dt>
                    <dd>{period.counters_count.toLocaleString()}</dd>
                  </div>
                </dl>
                <Can permission="periods.manage">
                  <footer className="period-open-foot">
                    <button type="button" className="button quiet small" onClick={() => close(period.kind)}>
                      Close now
                    </button>
                  </footer>
                </Can>
              </article>
            ))}
          </div>
        </Card>
      )}

      <Card title={kind ? kinds.find((item) => item.kind === kind)?.display_name ?? "History" : "History"} bodyClassName="flush">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table
              head={["Period", "Started", "Duration", "Players", "Awards"]}
              align={[undefined, undefined, "right", "right", "right"]}
              empty={(data?.items ?? []).length === 0}
            >
              {(data?.items ?? []).map((period) => (
                <PeriodRow key={period.id} period={period} serverRef={serverRef} depth={0} nested={!kind} />
              ))}
            </Table>
            <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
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
