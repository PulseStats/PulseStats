/**
 * The landing page: who is playing right now, and how each server has been doing.
 *
 * `GET /api/overview` is the live state — it comes from the daemon's memory, not from the last flush, which is
 * why this page polls every ten seconds. The graphs are a second request (`/api/overview/charts`), one for all
 * the servers rather than two per server, and they poll far more slowly: a map session is not a thing that
 * changes every ten seconds, and the history behind it certainly is not.
 *
 * Each server gets its own pair of charts rather than every server being a series on one axis. Small multiples
 * are the honest form here: servers have wildly different player counts, and one chart with eight lines on it
 * would only say which server is biggest — which the table above it already says.
 */
import { Link } from "react-router-dom";

import type { Overview, OverviewCharts } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { useSite } from "../site/SiteContext";
import { Chart, type ChartPoint } from "../components/Chart";
import { IconRefresh } from "../components/icons";
import {
  Badge,
  Card,
  ConnectButton,
  Disclosure,
  Empty,
  ErrorBox,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  Thumb,
  Tile,
  formatDate,
  formatDuration,
  formatTypedValue,
} from "../components/ui";

export default function DashboardPage() {
  const { me, signedIn, can } = useAuth();
  const { site } = useSite();
  // the detailed layout (every figure on the page) unless the operator chose the compact one (Website page)
  const compact = site.page_layout === "compact";
  const { data, error, loading, reload } = useApi<Overview>("/api/overview", undefined, { refreshMs: 10000 });
  const charts = useApi<OverviewCharts>(
    site.show_charts && (can("servers.view") || can("players.view")) ? "/api/overview/charts" : null,
    { limit: 20, hours: 24 },
    { refreshMs: 120000 },
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const totals = data.totals ?? {};
  const highlights = totals.highlights_24h ?? [];
  const games = totals.games ?? data.games.length;
  const plural = (count: number, word: string) => `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{site.title}</h1>
          <p>
            {site.tagline ||
              (signedIn ? `Signed in as ${me?.display_name} (${me?.role})` : `Browsing as ${me?.role || "a visitor"}`)}
          </p>
        </div>
        <button
          type="button"
          className="button ghost small"
          onClick={() => {
            reload();
            charts.reload();
          }}
        >
          <IconRefresh /> Refresh
        </button>
      </header>

      {site.message.trim() && (
        <div className={`notice ${site.message_tone === "info" ? "" : site.message_tone}`} role="status">
          {site.message}
        </div>
      )}

      {compact ? (
        <>
          {/* everything there is to say about the games and the servers, in one line and a row of tiles (#341) */}
          {totals.players_tracked !== undefined && (
            <p className="muted">
              Tracking <strong>{plural(totals.players_tracked, "player")}</strong> in {plural(games, "game")} on{" "}
              {plural(totals.servers ?? 0, "server")}.
            </p>
          )}

          {/* Three figures lead: who is on now and how busy the day was. The rest of the day's numbers (new players,
              time played, the pack's highlights) are one click away rather than another row of tiles a first visit
              has to read past to reach the servers. */}
          <div className="stats-row">
            <Stat label="Players online" value={(totals.players_online ?? 0).toLocaleString()} />
            <Stat label="Servers online" value={`${totals.servers_online ?? 0} of ${totals.servers ?? 0}`} />
            {totals.active_players_24h !== undefined ? (
              <Stat label="Players today" value={totals.active_players_24h.toLocaleString()} hint="the last 24 hours" />
            ) : (
              <Stat label="New players today" value={(totals.new_players_24h ?? 0).toLocaleString()} hint="the last 24 hours" />
            )}
          </div>

          {(totals.active_players_24h !== undefined ||
            totals.sessions_24h !== undefined ||
            totals.playtime_24h !== undefined ||
            highlights.length > 0 ||
            totals.entities_cached !== undefined) && (
          <Disclosure id="dashboard-today" title="The last 24 hours" summary="New players, time played and what was recorded">
            <div className="stats-row flush">
              {totals.active_players_24h !== undefined && (
                <Stat
                  label="New players"
                  value={(totals.new_players_24h ?? 0).toLocaleString()}
                  hint="playing here for the first time"
                />
              )}
              {totals.sessions_24h !== undefined && (
                <Stat label="Visits" value={totals.sessions_24h.toLocaleString()} hint="times somebody joined" />
              )}
              {totals.playtime_24h !== undefined && (
                <Stat label="Time played" value={formatDuration(totals.playtime_24h)} hint="everybody together" />
              )}
              {/* what the pack puts here (data.dashboard): "Recorded N headshots in the last 24 hours" */}
              {highlights.map((highlight) => (
                <Stat
                  key={highlight.stat_key}
                  label={highlight.display_name}
                  value={formatTypedValue(highlight.value, highlight.type)}
                />
              ))}
              {/* How big the daemon's entity cache is answers nothing a visitor came here for, so the API
                  only sends it to an operator and the tile is simply not there for anybody else (#224). */}
              {totals.entities_cached !== undefined && (
                <Stat label="Entities cached" value={totals.entities_cached.toLocaleString()} hint="in the daemon's memory" />
              )}
            </div>
          </Disclosure>
          )}

          <Card title="Servers" bodyClassName="flush">
            <Table
              align={[undefined, undefined, undefined, "right"]}
              head={["Server", "Game", "Status", "Players", "Map", "Address", ""]}
              empty={data.servers.length === 0}
            >
              {data.servers.map((server) => (
                <tr key={server.id}>
                  <td>
                    <span className="cell-main">
                      <Thumb src={server.thumbnail ?? server.image} name={server.name} size="sm" />
                      <Link to={`/servers/${server.short_name}`} className="truncate">
                        {server.name}
                      </Link>
                      {server.disabled && <Badge tone="warn">disabled</Badge>}
                      {server.hidden && <Badge>hidden</Badge>}
                    </span>
                  </td>
                  <td className="muted">{server.game_short_name}</td>
                  <td>
                    <OnlineDot online={server.is_online} />
                  </td>
                  <td className="numeric">
                    {server.is_online
                      ? `${server.players_online}${server.max_players ? ` / ${server.max_players}` : ""}`
                      : "—"}
                  </td>
                  <td className="muted">{server.current_map ?? "—"}</td>
                  <td className="muted mono">{server.address}</td>
                  <td className="shrink">
                    <ConnectButton address={server.address} name={server.name} />
                  </td>
                </tr>
              ))}
            </Table>
          </Card>

          {site.show_charts && (charts.error ? (
            <ErrorBox error={charts.error} onRetry={charts.reload} />
          ) : (
            (charts.data?.servers ?? []).map((server) => (
              <Disclosure
                key={server.short_name}
                id={`dashboard-charts-${server.short_name}`}
                className="spaced"
                // one server's graphs are the page; with several, each opens on demand rather than as a long scroll
                defaultOpen={(charts.data?.servers ?? []).length === 1}
                title={
                  <span className="cell-main">
                    <Thumb src={server.thumbnail ?? server.image} name={server.name} size="sm" />
                    {server.name}
                  </span>
                }
                summary={`${server.is_online ? `${server.players_online} online` : "Offline"}, ${server.new_players.total.toLocaleString()} new in the last 24 hours`}
                action={
                  <Link className="button ghost small" to={`/servers/${server.short_name}`}>
                    Open the server
                  </Link>
                }
              >
              <div className="chart-grid-layout">
                <Card title={`Players per ${server.kind ?? "session"}`}>
                  <Chart
                    points={server.points.map(
                      (point): ChartPoint => ({
                        key: point.period_id,
                        label: point.label,
                        value: point.players,
                        hint: point.started_at ? formatDate(point.started_at) : undefined,
                      }),
                    )}
                    valueLabel="Players"
                    axisLabel={server.kind ?? "Session"}
                    caption={`Players per ${server.kind ?? "session"} on ${server.name}`}
                    empty="This server has no closed period to chart yet."
                  />
                </Card>
                <Card title="New players, last 24 hours">
                  <Chart
                    kind="bar"
                    points={server.new_players.points.map(
                      (point): ChartPoint => ({
                        key: point.hour,
                        label: new Date(point.hour).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
                        value: point.players,
                        hint: formatDate(point.hour),
                      }),
                    )}
                    valueLabel="New players"
                    axisLabel="Hour"
                    caption={`Players who joined ${server.name} for the first time, per hour`}
                    empty="Nobody has joined for the first time in the last day."
                  />
                </Card>
              </div>
              </Disclosure>
            ))
          ))}

          {site.show_games && data.games.length > 1 && (
            <>
              <h3 style={{ marginTop: "1.5rem" }}>Games</h3>
              <div className="grid">
                {data.games.map((game) => (
                  <Tile key={game.id}>
                    <div className="tile-head">
                      <Thumb src={game.thumbnail ?? game.image} name={game.name} size="md" />
                      <div style={{ minWidth: 0 }}>
                        <div className="tile-title">
                          <Link to={game.single_server ? `/servers/${game.single_server}` : `/games/${game.short_name}`}>
                            {game.name}
                          </Link>
                        </div>
                        <code className="muted">{game.short_name}</code>
                      </div>
                    </div>
                    <div className="tile-foot">
                      <strong className="big-number">{game.players_online}</strong>
                      <span>player(s) online</span>
                      <span className="spacer" />
                      <span>
                        {game.servers_online}/{game.servers_count} server(s)
                      </span>
                    </div>
                  </Tile>
                ))}
              </div>
            </>
          )}
        </>
      ) : (
        /* The detailed layout, the default: every figure and every server's graphs on the page as they always
           were, with the day's figures gathered at the bottom rather than in front of the servers
           (Website.PageLayout). */
        <>
          <Card title="Servers" bodyClassName="flush">
            <Table
              align={[undefined, undefined, undefined, "right"]}
              head={["Server", "Game", "Status", "Players", "Map", "Address", ""]}
              empty={data.servers.length === 0}
            >
              {data.servers.map((server) => (
                <tr key={server.id}>
                  <td>
                    <span className="cell-main">
                      <Thumb src={server.thumbnail ?? server.image} name={server.name} size="sm" />
                      <Link to={`/servers/${server.short_name}`} className="truncate">
                        {server.name}
                      </Link>
                      {server.disabled && <Badge tone="warn">disabled</Badge>}
                      {server.hidden && <Badge>hidden</Badge>}
                    </span>
                  </td>
                  <td className="muted">{server.game_short_name}</td>
                  <td>
                    <OnlineDot online={server.is_online} />
                  </td>
                  <td className="numeric">
                    {server.is_online
                      ? `${server.players_online}${server.max_players ? ` / ${server.max_players}` : ""}`
                      : "—"}
                  </td>
                  <td className="muted">{server.current_map ?? "—"}</td>
                  <td className="muted mono">{server.address}</td>
                  <td className="shrink">
                    <ConnectButton address={server.address} name={server.name} />
                  </td>
                </tr>
              ))}
            </Table>
          </Card>

          {site.show_charts && (charts.error ? (
            <ErrorBox error={charts.error} onRetry={charts.reload} />
          ) : (
            (charts.data?.servers ?? []).map((server) => (
              <section key={server.short_name} style={{ marginTop: "1.25rem" }}>
                <div className="row between" style={{ marginBottom: "0.6rem" }}>
                  <h3 className="flush">
                    <span className="cell-main">
                      <Thumb src={server.thumbnail ?? server.image} name={server.name} size="sm" />
                      <Link to={`/servers/${server.short_name}`}>{server.name}</Link>
                      <OnlineDot online={server.is_online} label="" />
                    </span>
                  </h3>
                  <span className="muted">
                    {server.is_online ? `${server.players_online} online` : "offline"} ·{" "}
                    {server.new_players.total.toLocaleString()} new in 24h
                  </span>
                </div>
                <div className="chart-grid-layout">
                  <Card title={`Players per ${server.kind ?? "session"}`}>
                    <Chart
                      points={server.points.map(
                        (point): ChartPoint => ({
                          key: point.period_id,
                          label: point.label,
                          value: point.players,
                          hint: point.started_at ? formatDate(point.started_at) : undefined,
                        }),
                      )}
                      valueLabel="Players"
                      axisLabel={server.kind ?? "Session"}
                      caption={`Players per ${server.kind ?? "session"} on ${server.name}`}
                      empty="This server has no closed period to chart yet."
                    />
                  </Card>
                  <Card title="New players, last 24 hours">
                    <Chart
                      kind="bar"
                      points={server.new_players.points.map(
                        (point): ChartPoint => ({
                          key: point.hour,
                          label: new Date(point.hour).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
                          value: point.players,
                          hint: formatDate(point.hour),
                        }),
                      )}
                      valueLabel="New players"
                      axisLabel="Hour"
                      caption={`Players who joined ${server.name} for the first time, per hour`}
                      empty="Nobody has joined for the first time in the last day."
                    />
                  </Card>
                </div>
              </section>
            ))
          ))}

          {site.show_games && data.games.length > 1 && (
            <>
              <h3 style={{ marginTop: "1.5rem" }}>Games</h3>
              <div className="grid">
                {data.games.map((game) => (
                  <Tile key={game.id}>
                    <div className="tile-head">
                      <Thumb src={game.thumbnail ?? game.image} name={game.name} size="md" />
                      <div style={{ minWidth: 0 }}>
                        <div className="tile-title">
                          <Link to={game.single_server ? `/servers/${game.single_server}` : `/games/${game.short_name}`}>
                            {game.name}
                          </Link>
                        </div>
                        <code className="muted">{game.short_name}</code>
                      </div>
                    </div>
                    <div className="tile-foot">
                      <strong className="big-number">{game.players_online}</strong>
                      <span>player(s) online</span>
                      <span className="spacer" />
                      <span>
                        {game.servers_online}/{game.servers_count} server(s)
                      </span>
                    </div>
                  </Tile>
                ))}
              </div>
            </>
          )}

          <h2 className="page-section-title">In numbers</h2>
          {/* everything there is to say about the games and the servers, in one line and a row of tiles (#341) */}
          {totals.players_tracked !== undefined && (
            <p className="muted">
              Tracking <strong>{plural(totals.players_tracked, "player")}</strong> in {plural(games, "game")} on{" "}
              {plural(totals.servers ?? 0, "server")}.
            </p>
          )}

          <div className="stats-row">
            <Stat label="Players online" value={(totals.players_online ?? 0).toLocaleString()} />
            <Stat label="Servers online" value={`${totals.servers_online ?? 0} / ${totals.servers ?? 0}`} />
            <Stat
              label="New players today"
              value={(totals.new_players_24h ?? 0).toLocaleString()}
              hint="first seen in the last 24 hours"
            />
            {totals.active_players_24h !== undefined && (
              <Stat
                label="Players today"
                value={totals.active_players_24h.toLocaleString()}
                hint={`in ${plural(totals.sessions_24h ?? 0, "session")}, the last 24 hours`}
              />
            )}
            {totals.playtime_24h !== undefined && (
              <Stat label="Played today" value={formatDuration(totals.playtime_24h)} hint="all of them, the last 24 hours" />
            )}
            {/* what the pack puts here (data.dashboard): "Recorded N headshots in the last 24 hours" */}
            {highlights.map((highlight) => (
              <Stat
                key={highlight.stat_key}
                label={highlight.display_name}
                value={formatTypedValue(highlight.value, highlight.type)}
                hint="recorded in the last 24 hours"
              />
            ))}
            {/* How big the daemon's entity cache is answers nothing a visitor came here for, so the API
                only sends it to an operator and the tile is simply not there for anybody else (#224). */}
            {totals.entities_cached !== undefined && (
              <Stat
                label="Entities cached"
                value={totals.entities_cached.toLocaleString()}
                hint="in the daemon's memory"
              />
            )}
          </div>

        </>
      )}
    </>
  );
}
