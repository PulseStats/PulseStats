/**
 * One entity type: its ranking, its entities and the definitions behind them.
 *
 * The leaderboard tab is the type's own "top": without a stat the API uses the one the daemon itself ranks by
 * (`main_player_stat` for players, the `is_main` leaderboard stat otherwise) — the same list as `!top` in game.
 */
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityRow, EntityTypeDetail, LeaderboardRow, Page, StatDefinition } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  OnlineDot,
  Pager,
  Spinner,
  Table,
  formatAgo,
  formatValue,
} from "../components/ui";

type Tab = "ranking" | "entities" | "definitions";

export default function EntityTypePage() {
  const { serverRef = "", code = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [tab, setTab] = useState<Tab>("ranking");
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const debounced = useDebounced(search);
  const stat = params.get("stat") ?? "";

  const type = useApi<EntityTypeDetail>(serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}`));
  const ranking = useApi<Page<LeaderboardRow> & { stat: StatDefinition }>(
    tab === "ranking" ? serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/leaderboard`) : null,
    { stat: stat || undefined, limit: 50, offset },
  );
  const entities = useApi<Page<EntityRow>>(
    tab === "entities" ? serverPath(serverRef, `/entity-types/${encodeURIComponent(code)}/entities`) : null,
    { search: debounced || undefined, stat: stat || undefined, limit: 50, offset },
  );

  if (type.loading && !type.data) return <Spinner />;
  if (type.error) return <ErrorBox error={type.error} onRetry={type.reload} />;
  if (!type.data) return <Empty />;
  const detail = type.data;
  const rankable = detail.stats.filter((definition) => definition.is_leaderboard && !definition.is_derived);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{detail.display_name}</h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/types`}>entity types</Link> · <code>{detail.code}</code> ·{" "}
            {(detail.entities_count ?? 0).toLocaleString()} entities · {detail.stats_count} stats ·{" "}
            {detail.infos_count} infos
          </p>
        </div>
        <div className="row" role="tablist" aria-label="View">
          {(["ranking", "entities", "definitions"] as Tab[]).map((name) => (
            <button
              key={name}
              type="button"
              role="tab"
              id={`tab-${name}`}
              aria-selected={tab === name}
              aria-controls="entity-type-panel"
              className={`button small ${tab === name ? "" : "ghost"}`}
              onClick={() => {
                setTab(name);
                setOffset(0);
              }}
            >
              {name === "ranking" ? "Ranking" : name === "entities" ? "All entities" : "Definitions"}
            </button>
          ))}
        </div>
      </header>

      <div role="tabpanel" id="entity-type-panel" aria-labelledby={`tab-${tab}`}>
        {(tab === "ranking" || tab === "entities") && rankable.length > 0 && (
          <div className="row toolbar">
            <label className="muted" htmlFor="stat-picker">
              Stat
            </label>
            <select
              id="stat-picker"
              className="input input-filter"
              value={stat}
              onChange={(event) => {
                const next = new URLSearchParams(params);
                if (event.target.value) next.set("stat", event.target.value);
                else next.delete("stat");
                setParams(next, { replace: true });
                setOffset(0);
              }}
            >
              <option value="">
                {detail.default_leaderboard_stat ? `Default (${detail.default_leaderboard_stat})` : "Default"}
              </option>
              {rankable.map((definition) => (
                <option key={definition.stat_key} value={definition.stat_key}>
                  {definition.display_name} ({definition.stat_key})
                </option>
              ))}
            </select>
            {tab === "entities" && (
              <input
                className="input input-filter"
                type="search"
                aria-label="Search a name or target name"
                placeholder="Search a name or target name"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setOffset(0);
                }}
              />
            )}
          </div>
        )}

        {tab === "ranking" && (
          <Card title={ranking.data ? `Top by ${ranking.data.stat.display_name}` : "Ranking"}>
            {ranking.error ? (
              <ErrorBox error={ranking.error} onRetry={ranking.reload} />
            ) : ranking.loading && !ranking.data ? (
              <Spinner />
            ) : (
              <>
                <Table align={["right", undefined, "right"]} head={["#", detail.display_name, "Value", "Last seen"]} empty={(ranking.data?.items ?? []).length === 0}>
                  {(ranking.data?.items ?? []).map((row) => (
                    <tr key={row.target_name}>
                      <td className="numeric muted">{row.rank}</td>
                      <td>
                        <Link to={`/servers/${serverRef}/types/${code}/${encodeURIComponent(row.target_name)}`}>
                          {row.name}
                        </Link>
                        {detail.is_player && row.online && <OnlineDot online label="" />}
                      </td>
                      <td className="numeric">{formatValue(row.value)}</td>
                      <td className="muted">{row.last_seen ? formatAgo(row.last_seen) : "—"}</td>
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

        {tab === "entities" && (
          <Card title="All entities">
            {entities.error ? (
              <ErrorBox error={entities.error} onRetry={entities.reload} />
            ) : entities.loading && !entities.data ? (
              <Spinner />
            ) : (
              <>
                <Table
                  head={["Name", "Target name", stat ? stat : "Created", "Last change", ""]}
                  align={[undefined, undefined, "right"]}
                  empty={(entities.data?.items ?? []).length === 0}
                >
                  {(entities.data?.items ?? []).map((row) => (
                    <tr key={row.id}>
                      <td>
                        <Link to={`/servers/${serverRef}/types/${code}/${encodeURIComponent(row.target_name)}`}>
                          {row.name}
                        </Link>
                      </td>
                      <td className="muted">{row.target_name}</td>
                      <td className="numeric">{stat ? formatValue(row.value) : formatAgo(row.created_at)}</td>
                      <td className="muted">{formatAgo(row.updated_at ?? row.created_at)}</td>
                      <td>{row.cached && <Badge tone="info">in memory</Badge>}</td>
                    </tr>
                  ))}
                </Table>
                <Pager
                  total={entities.data?.total ?? 0}
                  limit={entities.data?.limit ?? 50}
                  offset={offset}
                  onChange={setOffset}
                />
              </>
            )}
          </Card>
        )}

        {tab === "definitions" && (
          <>
            <Card title="Stats">
              <Table align={[undefined, undefined, undefined, "right"]} head={["Key", "Name", "Type", "Initial", "Flags", "Formula"]} empty={detail.stats.length === 0}>
                {detail.stats.map((definition) => (
                  <tr key={definition.id}>
                    <td>
                      <code>{definition.stat_key}</code>
                    </td>
                    <td>
                      {definition.display_name}
                      {definition.description && <div className="muted wrap">{definition.description}</div>}
                    </td>
                    <td className="muted">{definition.type}</td>
                    <td className="numeric">{formatValue(definition.initial)}</td>
                    <td>
                      {definition.is_main && <Badge tone="info">main</Badge>}
                      {definition.is_leaderboard && <Badge>ranked</Badge>}
                      {definition.is_hidden && <Badge tone="warn">hidden</Badge>}
                      {definition.is_derived && <Badge tone="warn">derived</Badge>}
                    </td>
                    <td className="muted wrap">{definition.formula ? <code>{definition.formula}</code> : "—"}</td>
                  </tr>
                ))}
              </Table>
            </Card>
            <Card title="Infos">
              <Table head={["Key", "Name", "Type", "Default", "Flags"]} empty={detail.infos.length === 0}>
                {detail.infos.map((definition) => (
                  <tr key={definition.id}>
                    <td>
                      <code>{definition.info_key}</code>
                    </td>
                    <td>
                      {definition.display_name}
                      {definition.description && <div className="muted wrap">{definition.description}</div>}
                    </td>
                    <td className="muted">{definition.type}</td>
                    <td>{formatValue(definition.default)}</td>
                    <td>{definition.is_hidden && <Badge tone="warn">hidden</Badge>}</td>
                  </tr>
                ))}
              </Table>
            </Card>
          </>
        )}
      </div>
    </>
  );
}
