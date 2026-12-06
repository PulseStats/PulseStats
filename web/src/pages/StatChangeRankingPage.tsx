/**
 * The leaderboard of one reason (#363): every entity of a type ranked by what one event - or a plugin's push - did
 * to its main stat. "Who got the most skill from kills", "who lost the most to deaths", "which weapon got the most
 * kills from headshots". It is what a reason of a "Stat changes" tab opens; from a clan's or a country's page it is
 * narrowed to its members.
 *
 * Ranked by the net change by default; Gained, Lost and Times are the other three questions the same rows answer.
 */
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi } from "../hooks/useApi";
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
  period: { id: number; kind_name: string; label: string } | null;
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
  const page = useApi<Payload>(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/stat-change-ranking`), {
    reason,
    order,
    group_type: groupType,
    group,
    since: since || undefined,
    until: until || undefined,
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
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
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

  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;
  const data = page.data;
  const linkOf = (row: Row) =>
    data.is_player
      ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
      : `/servers/${serverRef}/types/${encodeURIComponent(data.entity_type)}/${encodeURIComponent(row.target_name)}`;
  const stat = data.stat.display_name;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{data.name}</h1>
          <p className="muted">
            {data.type_name} ranked by the {stat.toLowerCase()} {data.name} gave or took
            {data.group && (
              <>
                {" "}
                · only the members of{" "}
                <Link
                  to={`/servers/${serverRef}/types/${encodeURIComponent(data.group.entity_type)}/${encodeURIComponent(data.group.target_name)}`}
                >
                  {data.group.name || data.group.target_name}
                </Link>
              </>
            )}
          </p>
        </div>
      </header>

      <div className="toolbar">
        <AdvancedSearch
          activeCount={[since, until].filter(Boolean).length}
          onClear={() => {
            const query = new URLSearchParams(params);
            query.delete("since");
            query.delete("until");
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
        </AdvancedSearch>
        {data.period && (
          <button type="button" className="button ghost small" title="Any time" onClick={() => setParam("period", "")}>
            {data.period.kind_name}: {data.period.label} ×
          </button>
        )}
      </div>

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
