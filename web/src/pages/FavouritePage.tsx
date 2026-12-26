/**
 * One of a player's favourites, in full: their favourite team, weapon, hit group or map, and everything it was
 * chosen from. An entity's too: every team by the rounds it won on a map.
 *
 * The profile's tile answers "which one"; this page answers "by how much, and what else": a podium of the three
 * they lean on most, then the whole ranking with the stats each score was made of. A favourite is the biggest
 * weighted sum of some stats - the pack decides which and with what weights (`data.favourites`) - so the columns
 * are exactly those stats, and the header says how they are added up. Nothing here knows what a team or a map is.
 */
import { Link, useNavigate, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { FavouriteDetail, FavouriteRanked } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Medal } from "../components/Awards";
import { favouriteLabel } from "../components/Favourites";
import { Card, Empty, ErrorBox, Spinner, Table, Tabs, Thumb, formatTypedValue } from "../components/ui";

/** A score as a reader reads it: whole numbers stay whole, a weighted sum keeps one decimal at most. */
function formatScore(value: number): string {
  return Number.isInteger(value) ? value.toLocaleString() : value.toLocaleString(undefined, { maximumFractionDigits: 1 });
}

/** One stat of a score as a header reads it: "Infections", or "Defending damage × 0.001". */
function weighted(column: { display_name: string; weight: number }): string {
  return column.weight === 1 ? column.display_name : `${column.display_name} × ${column.weight}`;
}

/**
 * "Time as a human + Time as a zombie", or "Defending damage × 0.001 + Infections + Times played". A group of a
 * stat per weapon is twenty-six names long, and is better said as what it is. What multiplies it comes after:
 * "Time played, multiplied by Maps nominated".
 */
function scoreFormula(data: FavouriteDetail): string {
  if (data.score_columns.length > 4) {
    return `the sum of ${data.score_columns.length} stats, one per ${(data.entity_type_display_name ?? data.entity_type).toLowerCase().replace(/s$/, "")}`;
  }
  const added = data.score_columns.filter((column) => !column.multiplies).map(weighted);
  const factors = data.score_columns.filter((column) => column.multiplies).map((column) => column.display_name);
  return added.join(" + ") + (factors.length > 0 ? `, multiplied by ${factors.join(" and ")}` : "");
}

/**
 * An entry's score as a reader reads it: when it is one stat counted once, in that stat's own unit (a duration
 * reads "2h 05m", not 7500), whatever multiplies it; otherwise the weighted sum.
 */
function scoreText(entry: FavouriteRanked): string {
  if (entry.type) return formatTypedValue(entry.value, entry.type);
  const stats = entry.stats ?? [];
  if (stats.length === 1 && stats[0].weight === 1) return formatTypedValue(stats[0].value, stats[0].type);
  return formatScore(entry.value);
}

export default function FavouritePage() {
  const { serverRef = "", code = "", targetName = "", group = "" } = useParams();
  const navigate = useNavigate();
  // a player's profile, or (with a type) an entity's page
  const owner = code
    ? `/types/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`
    : `/players/${encodeURIComponent(targetName)}`;
  const { data, error, loading, reload } = useApi<FavouriteDetail>(
    serverPath(serverRef, `${owner.replace(/^\/types\//, "/entities/")}/favourites/${encodeURIComponent(group)}`),
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const title = favouriteLabel(data);
  const entityHref = (entry: FavouriteRanked) =>
    `/servers/${serverRef}/types/${encodeURIComponent(data.entity_type)}/${encodeURIComponent(entry.target_name)}`;
  const factorOf = (entry: FavouriteRanked, key: string) =>
    entry.stats?.find((stat) => stat.stat_key === key)?.factor ?? 1;
  const valueOf = (entry: FavouriteRanked, key: string) =>
    entry.stats?.find((stat) => stat.stat_key === key)?.value ?? 0;
  // the podium names somebody's actual favourites: an entity at zero is in the ranking but on no step
  const podium = data.ranking.slice(0, 3).filter((entry) => entry.value > 0);
  // A breakdown scores every entity on the same columns (times played, infections... per map): a column each.
  // A category group scores each entity on its OWN stats (the AK-47 on its damage, the AWP on its own), so a
  // column per stat would be a diagonal of mostly empty cells: each row says what it was made of instead.
  const columnar = data.source.breakdown !== undefined && data.score_columns.length > 1;

  return (
    <>
      <header className="page-head">
        <div className="profile-head">
          <Thumb src={data.owner.image} name={data.owner.name} size="lg" rounded />
          <div style={{ minWidth: 0 }}>
            <h1 className="truncate">{title}</h1>
            <p className="muted">
              <Link to={`/servers/${serverRef}${owner}`}>{data.owner.name}</Link>
              {" · "}
              {data.score_columns.length > 0 ? <>scored by {scoreFormula(data)}</> : "no score yet"}
            </p>
          </div>
        </div>
      </header>

      {data.others.length > 1 && (
        <div className="toolbar">
          {/* the owner's other favourites, each a page of its own: a switch between views, not tabs with panels */}
          <Tabs
            value={group}
            onChange={(next) =>
              navigate(`/servers/${serverRef}${owner}/favourites/${encodeURIComponent(next)}`)
            }
            options={data.others.map((other) => ({ value: other.group, label: favouriteLabel(other) }))}
            label="Their favourites"
            asSwitch
          />
        </div>
      )}

      {podium.length === 0 ? (
        <Card title="Podium">
          <Empty>Nothing yet: every score is still zero, so there is no favourite to name.</Empty>
        </Card>
      ) : (
        <div className="favourite-podium">
          {podium.map((entry, index) => (
            <Link key={entry.target_name} to={entityHref(entry)} className={`favourite-step step-${index + 1}`}>
              <Medal rank={index + 1} />
              <Thumb src={entry.image} name={entry.name ?? entry.target_name} size="md" />
              <span className="favourite-step-name truncate">{entry.name ?? entry.target_name}</span>
              <span className="favourite-step-value">{scoreText(entry)}</span>
            </Link>
          ))}
        </div>
      )}

      <Card title={`The whole ranking (${data.ranking.length})`} bodyClassName="flush">
        <Table
          align={["right", undefined, "right", ...(columnar ? data.score_columns.map(() => "right" as const) : [])]}
          head={[
            "#",
            data.entity_type_display_name ?? data.entity_type,
            "Score",
            ...(columnar
              ? data.score_columns.map((column) => (column.multiplies ? column.display_name : weighted(column)))
              : ["Made of"]),
          ]}
          empty={data.ranking.length === 0}
        >
          {data.ranking.map((entry, index) => (
            <tr key={entry.target_name}>
              <td className="numeric">
                <Medal rank={index + 1} />
              </td>
              <td>
                <span className="cell-main">
                  <Thumb src={entry.image} name={entry.name ?? entry.target_name} size="xs" />
                  <Link className="truncate" to={entityHref(entry)}>
                    {entry.name ?? entry.target_name}
                  </Link>
                </span>
              </td>
              <td className="numeric">
                <strong>{scoreText(entry)}</strong>
              </td>
              {columnar ? (
                data.score_columns.map((column) => (
                  <td key={column.stat_key} className="numeric">
                    {formatTypedValue(valueOf(entry, column.stat_key), column.type)}
                    {column.multiplies && factorOf(entry, column.stat_key) !== 1 && (
                      <span className="muted"> (× {factorOf(entry, column.stat_key)})</span>
                    )}
                  </td>
                ))
              ) : (
                <td className="muted wrap">
                  {(entry.stats ?? [])
                    .map((stat) => `${weighted(stat)}: ${formatTypedValue(stat.value, stat.type)}`)
                    .join(" · ")}
                </td>
              )}
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
