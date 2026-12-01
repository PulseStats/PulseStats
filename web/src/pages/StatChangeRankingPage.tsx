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
import { Card, ErrorBox, Pager, Spinner, Table, Tabs, Thumb } from "../components/ui";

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
  const [offset, setOffset] = useState(0);
  const page = useApi<Payload>(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/stat-change-ranking`), {
    reason,
    order,
    group_type: groupType,
    group,
    limit: 50,
    offset,
  });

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
