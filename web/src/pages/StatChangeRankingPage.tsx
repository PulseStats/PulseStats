/**
 * The leaderboard of one reason (#363): every entity of a type ranked by what one event - or a plugin's push - did
 * to its main stat. "Who got the most skill from kills", "who lost the most to deaths", "which weapon got the most
 * kills from headshots". It is what a reason of a "Stat changes" tab opens; from a clan's or a country's page it is
 * narrowed to its members.
 *
 * Ranked by the net change by default; Gained, Lost and Times are the other three questions the same rows answer.
 */
import { useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi, useDebounced } from "../hooks/useApi";
import PeriodFilter from "../components/PeriodFilter";
import { AdvancedSearch, Card, ErrorBox, Field, Pager, Spinner, Table, Tabs, Thumb } from "../components/ui";

type Order = "total" | "gained" | "lost" | "changes";

interface Row {
  rank: number;
  target_name: string;
  name: string;
  image: string | null;
  total: number;
  gained: number;
  lost: number;
  changes: number;
}

interface Payload {
  entity_type: string;
  type_name: string;
  is_player: boolean;
  stat: { stat_key: string; display_name: string };
  reason: string;
  name: string;
  order: Order;
  group: { entity_type: string; type_name: string; target_name: string; name?: string } | null;
  /** the period it is narrowed to (#500), named */
  period: { id: number | null; key?: string; kind_name: string; label: string; periods?: number } | null;
  items: Row[];
  total: number;
  limit: number;
  offset: number;
}

const number = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

function Signed({ value }: { value: number }) {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return (
    <span className={`daily-gain ${value > 0 ? "up" : value < 0 ? "down" : ""}`}>
      {sign}
      {number(Math.abs(value))}
    </span>
  );
}

export default function StatChangeRankingPage() {
  const { serverRef = "", code = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const reason = params.get("reason") ?? "";
  const order = (params.get("order") as Order | null) ?? "total";
  const groupType = params.get("group_type") ?? undefined;
  const group = params.get("group") ?? undefined;
  // a time (#500): ISO moments in the address, so the link a "Stat changes" tab opens keeps its search
  const since = params.get("since") ?? "";
  const until = params.get("until") ?? "";
  const periodId = params.get("period") ?? "";
  const [offset, setOffset] = useState(0);
  // a time is complete from the first digit of its minutes on: the request waits for the second one
  const searchedSince = useDebounced(since);
  const searchedUntil = useDebounced(until);
  const page = useApi<Payload>(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/stat-change-ranking`), {
    reason: reason || undefined,
    order,
    group_type: groupType,
    group,
    since: searchedSince || undefined,
    until: searchedUntil || undefined,
    period: periodId || undefined,
    limit: 50,
    offset,
  });

  const setParam = (key: string, value: string) => {
    const query = new URLSearchParams(params);
    if (value) query.set(key, value);
    else query.delete(key);
    setParams(query, { replace: true });
    setOffset(0);
  };
  const toLocal = (iso: string) => {
    const date = new Date(iso);
    if (!iso || Number.isNaN(date.getTime())) return "";
    // field by field: a year being typed goes through 0002 and 0020, whose offsets are not whole minutes
    const pad = (part: number, length = 2) => String(part).padStart(length, "0");
    const day = `${pad(date.getFullYear(), 4)}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
    return `${day}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  };
  const fromLocal = (local: string) => {
    const date = new Date(local);
    return !local || Number.isNaN(date.getTime()) ? "" : date.toISOString();
  };

  const setOrder = (next: Order) => {
    const query = new URLSearchParams(params);
    if (next === "total") query.delete("order");
    else query.set("order", next);
    setParams(query, { replace: true });
    setOffset(0);
  };

  // The title and "When" stay on the page while the next answer loads or when it is an error: without them the open
  // panel closes on every change, and the filter that failed cannot be cleared. The names are the last answer's.
  const subject = [serverRef, code, reason, groupType, group].join("\n");
  const last = useRef<{ subject: string; data: Payload } | null>(null);
  if (page.data) last.current = { subject, data: page.data };
  const known = last.current?.subject === subject ? last.current.data : null;
  const period = known?.period && (known.period.key ?? String(known.period.id)) === periodId ? known.period : null;

  const head = (
    <>
      <header className="page-head">
        <div>
          {/* no reason: everything that moved the stat - who gained the most on a map, every time it was played */}
          <h1>{known && !known.reason ? `${known.stat.display_name}${period ? ` on ${period.label}` : ""}` : (known?.name ?? reason)}</h1>
          {known && (
            <p className="muted">
              {known.reason
                ? `${known.type_name} ranked by the ${known.stat.display_name.toLowerCase()} ${known.name} gave or took`
                : `${known.type_name} ranked by the ${known.stat.display_name.toLowerCase()} they gained or lost, for every reason`}
              {known.group && (
                <>
                  {" "}
                  · only the members of{" "}
                  <Link
                    to={`/servers/${serverRef}/types/${encodeURIComponent(known.group.entity_type)}/${encodeURIComponent(known.group.target_name)}`}
                  >
                    {known.group.name || known.group.target_name}
                  </Link>
                </>
              )}
            </p>
          )}
        </div>
      </header>

      <div className="toolbar">
        <AdvancedSearch
          activeCount={[since, until, periodId].filter(Boolean).length}
          onClear={() => {
            const query = new URLSearchParams(params);
            query.delete("since");
            query.delete("until");
            query.delete("period");
            setParams(query, { replace: true });
            setOffset(0);
          }}
          label="When"
        >
          <Field label="From" htmlFor="ranking-since" hint="In your timezone.">
            <input
              id="ranking-since"
              className="input"
              type="datetime-local"
              value={toLocal(since)}
              onChange={(event) => setParam("since", fromLocal(event.target.value))}
            />
          </Field>
          <Field label="Until" htmlFor="ranking-until">
            <input
              id="ranking-until"
              className="input"
              type="datetime-local"
              value={toLocal(until)}
              onChange={(event) => setParam("until", fromLocal(event.target.value))}
            />
          </Field>
          <Field label="Period" htmlFor="ranking-period" hint="A map - every time it was played, or one of them - a day, a week…">
            <PeriodFilter
              id="ranking-period"
              serverRef={serverRef}
              value={periodId}
              since={searchedSince || undefined}
              until={searchedUntil || undefined}
              onChange={(next) => setParam("period", next)}
              currentLabel={period?.label}
            />
          </Field>
        </AdvancedSearch>
        {periodId && (
          <button type="button" className="button ghost small" title="Any time" onClick={() => setParam("period", "")}>
            {period
              ? `${period.kind_name}: ${period.label}${period.id === null ? " (every time)" : ""}`
              : `Period #${periodId}`}{" "}
            ×
          </button>
        )}
      </div>
    </>
  );
  if (page.error) {
    return (
      <>
        {head}
        <ErrorBox error={page.error} onRetry={page.reload} />
      </>
    );
  }
  if (!page.data) {
    return (
      <>
        {head}
        <Spinner />
      </>
    );
  }
  const data = page.data;
  const linkOf = (row: Row) =>
    data.is_player
      ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
      : `/servers/${serverRef}/types/${encodeURIComponent(data.entity_type)}/${encodeURIComponent(row.target_name)}`;
  const stat = data.stat.display_name;

  return (
    <>
      {head}
      <Card
        title={`${data.total.toLocaleString()} ${data.type_name.toLowerCase()}`}
        action={
          <Tabs
            value={order}
            onChange={setOrder}
            options={[
              { value: "total", label: "Total" },
              { value: "gained", label: "Most gained" },
              { value: "lost", label: "Most lost" },
              { value: "changes", label: "Most times" },
            ]}
            label="What to rank by"
            asSwitch
          />
        }
        bodyClassName="flush"
      >
        <Table
          head={["#", data.type_name, "Times", "Gained", "Lost", `Total ${stat}`]}
          align={["right", undefined, "right", "right", "right", "right"]}
          empty={data.items.length === 0}
        >
          {data.items.map((row) => (
            <tr key={row.target_name}>
              <td className="numeric muted">{row.rank}</td>
              <td>
                <Link to={linkOf(row)} className="row nowrap">
                  <Thumb src={row.image} name={row.name} size="sm" rounded={data.is_player} />
                  <span className="cell-main truncate">{row.name}</span>
                </Link>
              </td>
              <td className="numeric">{row.changes.toLocaleString()}</td>
              <td className="numeric">{row.gained ? <Signed value={row.gained} /> : "—"}</td>
              <td className="numeric">{row.lost ? <Signed value={-row.lost} /> : "—"}</td>
              <td className="numeric">
                <Signed value={row.total} />
              </td>
            </tr>
          ))}
        </Table>
        <Pager total={data.total} limit={data.limit} offset={offset} onChange={setOffset} />
      </Card>
    </>
  );
}
