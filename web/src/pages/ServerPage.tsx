/**
 * A server's overview: who is online right now, the entity types (the menu of everything it tracks), the periods
 * that are running, and the totals behind it.
 *
 * The online list, the open periods and the uptime come from the daemon's memory, so this page polls; the totals
 * are counts and do not. What the server counts about ITSELF is all of it, not only the stats the pack leads
 * with: the tiles, and then every other stat in a section per category (#242). What the server's events are called is a schema author's reference, not a reader's: that card
 * needs `definitions.manage` (#224).
 *
 * The countdowns come first, above the totals: "the reset is in four hours" and "map vote night is on Friday"
 * are the two things somebody opens a server's page to find out, and the ones here are exactly the ones an
 * operator switched on (#232). A server with none shows nothing at all rather than an empty card.
 */
import { useState, type CSSProperties, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type {
  Countdown,
  EntityTypeDetail,
  NewPlayersChart,
  OnlinePlayer,
  OnlineTeam,
  PlayersChart,
  ScoreboardColumn,
  ServerDetail,
  StatValue,
} from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { ServerHeader } from "../components/Layout";
import { ServerDialog } from "../components/AdminForms";
import { CountdownRow } from "../components/Countdowns";
import GeneratePackDialog from "../components/GeneratePackDialog";
import ActivityLog from "../components/ActivityLog";
import ActivityNotifications from "../components/ActivityNotifications";
import LatestAwards from "../components/LatestAwards";
import CurrentMap from "../components/CurrentMap";
import { InfoValue } from "../components/OverviewTiles";
import ServerBest from "../components/ServerBest";
import PageSections from "../components/PageSections";
import PackDialog from "../components/PackDialog";
import { Chart, type ChartPoint } from "../components/Chart";
import {
  IconBot,
  IconEdit,
  IconEyeOff,
  IconLog,
  IconPlayerOnline,
  IconPlayers,
  IconRefresh,
  IconSessions,
  IconTrash,
} from "../components/icons";
import {
  Badge,
  Can,
  Card,
  ConnectButton,
  CountryFlag,
  Empty,
  ErrorBox,
  Field,
  Modal,
  errorText,
  LiveDuration,
  isBrowsableType,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatDate,
  formatTypedValue,
  formatValue,
  teamColor,
  useConfirm,
  useToast,
} from "../components/ui";

import { imageSource } from "../components/ui";
import { OverviewLadders } from "../components/BadgeLadder";
interface OnlinePayload {
  source: "daemon" | "database";
  players_online: number;
  items: OnlinePlayer[];
  /** The teams those players are on, the sides of the game first (their `order` info). Empty without teams. */
  teams?: OnlineTeam[];
  /** The scoreboard's columns: what the pack flagged (`value_config.scoreboard`), or score, deaths and the ranked stat. */
  scoreboard?: ScoreboardColumn[];
}

/** What the attendance chart may cover. Fewer points is how a long map name becomes readable (#206). */
const CHART_SPANS = ["10", "30", "60"] as const;
type ChartSpan = (typeof CHART_SPANS)[number];

/**
 * Which players a point counts (#774): everyone who played in the period (the default, as it always was), or only
 * the ones on the server when it started, or still on it when it ended.
 */
const CHART_MODES = [
  { value: "all", label: "Everyone" },
  { value: "start", label: "At start" },
  { value: "end", label: "At end" },
] as const;
type ChartMode = (typeof CHART_MODES)[number]["value"];
const CHART_MODE_CAPTION: Record<ChartMode, string> = {
  all: "Players",
  start: "Players at its start",
  end: "Players at its end",
};

export default function ServerPage() {
  const { serverRef = "" } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "activity" ? "activity" : "overview";
  const server = useApi<ServerDetail>(serverPath(serverRef), undefined, { refreshMs: 15000 });
  const { can } = useAuth();
  // the online list is a players.view endpoint: without it, do not poll a 403 every ten seconds
  const canSeePlayers = can("players.view");
  const schemaEditor = can("definitions.manage");
  const online = useApi<OnlinePayload>(canSeePlayers ? serverPath(serverRef, "/players/online") : null, undefined, {
    refreshMs: 10000,
  });
  const [badgeColumns, valueColumns] = splitColumns(online.data?.scoreboard ?? []);

  // the two graphs: attendance per period (map by default) and who is new. Both are public-ish reads, so they
  // follow the same permission the online list does rather than asking for anything more.
  const [kind, setKind] = useState<string>("");
  // How many periods the attendance chart covers. A choice rather than a constant (#206): 30 maps of
  // "ze_bathroom_escape_v3" on a half-page card is more names than any axis can label, and the way to read the
  // last few in full is to ask for the last few.
  const [points, setPoints] = useState<ChartSpan>("30");
  const [mode, setMode] = useState<ChartMode>("all");
  const attendance = useApi<PlayersChart>(canSeePlayers ? serverPath(serverRef, "/charts/players") : null, {
    kind: kind || undefined,
    limit: Number(points),
    mode: mode === "all" ? undefined : mode,
  });
  // the last day per hour, or the last week / month / three months per day (#298)
  const [joinSpan, setJoinSpan] = useState<"24h" | "7" | "30" | "92">("24h");
  const joins = useApi<NewPlayersChart>(
    canSeePlayers ? serverPath(serverRef, "/charts/new-players") : null,
    joinSpan === "24h" ? { hours: 24 } : { days: Number(joinSpan) },
  );
  const perDay = joinSpan !== "24h";
  const joinSpanLabel = joinSpan === "24h" ? "24 hours" : joinSpan === "92" ? "3 months" : joinSpan + " days";
  // "View history" (#340): who those new players are - the players page, narrowed to the ones who first joined
  // in the same window, newest first. The field is a local datetime, the way the advanced search writes it.
  const joinedSince = (() => {
    const since = new Date(Date.now() - (joinSpan === "24h" ? 24 : Number(joinSpan) * 24) * 3600 * 1000);
    since.setMinutes(since.getMinutes() - since.getTimezoneOffset());
    return since.toISOString().slice(0, 16);
  })();
  const joinsHistory = `/servers/${serverRef}/players?sort=first_joined&joined_since=${encodeURIComponent(joinedSince)}`;

  // only the ones an operator both kept and chose to show. It polls because a clock the page never refreshes
  // drifts by however long the tab was open, and because a schedule that just ran moves its countdown.
  const countdowns = useApi<{ items: Countdown[] }>(
    can("countdowns.view") ? serverPath(serverRef, "/countdowns") : null,
    { shown: true },
    { refreshMs: 60000 },
  );

  const [editing, setEditing] = useState(false);
  // a new server has the built-in types and nothing else: this is how it gets a game's schema (#170)
  const [loadingPack, setLoadingPack] = useState(false);
  // ...and how one becomes a pack another server can load (#293)
  const [makingPack, setMakingPack] = useState(false);
  // only while the dialog is open: it is the one place that needs the player type's ranked stats
  const playerType = useApi<EntityTypeDetail>(editing ? serverPath(serverRef, "/entity-types/player") : null);
  const games = useApi<{ items: { short_name: string; name: string }[] }>(editing ? "/api/games" : null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  // deleting a server is two warnings: what goes with it, then its short name typed to confirm (DeleteServerDialog)
  const [deleting, setDeleting] = useState<ServerDetail | null>(null);

  async function remove(detail: ServerDetail) {
    const totals = detail.totals ?? {};
    const confirmed = await confirm({
      title: `Delete ${detail.name}?`,
      body: (
        <>
          <p>
            <strong>Everything this server has counted is deleted with it</strong>: its players and their stats, its
            events, periods, awards and rankings, its entity types, stats, rules and settings.
          </p>
          <ul>
            <li>{formatValue(totals.players ?? 0)} players</li>
            <li>{formatValue(totals.events ?? 0)} events</li>
            <li>{formatValue(totals.sessions ?? 0)} sessions</li>
          </ul>
          <p className="muted">To only stop it from counting and keep its history, edit it and turn it off instead.</p>
        </>
      ),
      confirmLabel: "Continue",
      danger: true,
    });
    if (confirmed) setDeleting(detail);
  }

  if (server.loading && !server.data) return <Spinner />;
  if (server.error) return <ErrorBox error={server.error} onRetry={server.reload} />;
  if (!server.data) return <Empty />;
  const detail = server.data;
  const totals = detail.totals ?? {};
  // a server is an entity with stats like any other, when the pack defines one: rounds played, zombies escaped,
  // whatever it counts about itself. The page used to show none of it.
  const allServerStats = detail.entity?.stats ?? [];
  // the tiles: the ones the pack leads with, six of them, because a row of tiles is read and not scrolled
  const serverStats = allServerStats.filter((stat) => stat.is_main || stat.is_leaderboard).slice(0, 6);
  // ...and the rest, which until now were reachable only by leaving the page (#242). The server type is not
  // in the menu, so "its entity page" is a link somebody has to know exists; a pack that tags nothing as
  // main or leaderboard - which is most packs, for a server - showed no card at all.
  const otherServerStats = allServerStats.filter((stat) => !serverStats.includes(stat));

  // The types this server actually tracks, each with how many entities it holds. `server` and `player` come out
  // for the same reason they come out of the sidebar: one is the row the reader is already looking at, and the
  // other has its own page. A schema editor keeps both.
  const trackedTypes = detail.entity_types.filter((type) => isBrowsableType(type, schemaEditor));

  /**
   * The server as one row, read left to right — the same shape the games page uses for a game's servers,
   * because it is the same information and people recognise it.
   *
   * The columns after the address are the pack's own: what a server is *doing* is an **info** on its entity
   * (`current_map` and whatever else the pack records), since nothing about a game is hard-coded in the daemon.
   * They are appended as they come, so a pack that tracks the next map or the gamemode gets those columns here
   * without the panel knowing they exist.
   */
  const serverInfos = (detail.entity?.infos ?? []).filter((info) => info.value !== null && info.value !== "");
  // the compact layout's "right now" has the map as its own line already
  const liveInfos = serverInfos.filter((info) => !(detail.current_map && info.info_key === "current_map"));


  // Every section of the page, by its id: what the operator's arrangement (Website page, site/pageSections.ts)
  // puts in order, folds or leaves out. Each is what the page always drew; none of them knows where it sits.
  const sections: Record<string, ReactNode> = {
    countdowns: <CountdownRow items={countdowns.data?.items ?? []} serverRef={serverRef} />,
    live: (
      <>
        {/* What somebody opens a server's page to find out, and nothing else: how full it is, what is on, how to join.
                      The all-time totals and the counts per type used to sit here as two rows of tiles above a one-row table
                      that repeated half of them; a first visit read as a wall of numbers. They are further down now, behind
                      a title that opens them (Disclosure). */}
                  <section className="card server-live" aria-label="Right now">
                    <div className="server-live-players">
                      <span className="server-live-count">
                        {detail.is_online ? detail.players_online : "—"}
                        {detail.is_online && detail.max_players ? <span className="muted"> / {detail.max_players}</span> : null}
                      </span>
                      <span className="muted">{detail.is_online ? "players online" : "The server is offline"}</span>
                      {detail.is_online && detail.max_players ? (
                        <span
                          className="server-live-bar"
                          style={{ "--fill": Math.min(1, detail.players_online / detail.max_players) } as CSSProperties}
                          aria-hidden="true"
                        >
                          <span />
                        </span>
                      ) : null}
                    </div>
                    <dl className="server-live-facts">
                      {detail.current_map && (
                        <div>
                          <dt>Map</dt>
                          <dd className="truncate" title={detail.current_map}>
                            <CurrentMap server={detail} />
                          </dd>
                        </div>
                      )}
                      {/* the seconds tick locally: the payload is the count as of when it arrived, and a figure that only
                          moves every 15s when the page polls does not read as an uptime (#236) */}
                      {detail.uptime_seconds !== null && (
                        <div>
                          <dt>Up for</dt>
                          <dd>
                            <LiveDuration seconds={detail.uptime_seconds} live={detail.is_online} withSeconds />
                          </dd>
                        </div>
                      )}
                      {/* what a server is doing is the pack's to say (an info on its entity: the next map, the gamemode), so
                          its infos are listed as they come, without the panel knowing what they are */}
                      {liveInfos.map((info) => (
                        <div key={info.info_key}>
                          <dt>{info.display_name}</dt>
                          <dd className="truncate">
                            <InfoValue info={info} serverRef={serverRef} />
                          </dd>
                        </div>
                      ))}
                      <div>
                        <dt>Address</dt>
                        <dd className="mono">{detail.address}</dd>
                      </div>
                    </dl>
                    <div className="server-live-join">
                      <ConnectButton address={detail.address} name={detail.name} className="button" />
                    </div>
                  </section>
      </>
    ),
    status: (
      <>
        <Card bodyClassName="flush" className="spaced">
                    <Table
                      head={[
                        "Server",
                        "Status",
                        "Uptime",
                        "Players",
                        "IP",
                        "Port",
                        ...serverInfos.map((info) => info.display_name),
                        "",
                      ]}
                      align={[undefined, undefined, undefined, "right", undefined, "right"]}
                    >
                      <tr>
                        <td>
                          <span className="cell-main">
                            <Thumb src={detail.thumbnail ?? detail.image} name={detail.name} size="sm" />
                            <span className="truncate">{detail.name}</span>
                            {detail.disabled && <Badge tone="warn">disabled</Badge>}
                            {detail.hidden && <Badge>hidden</Badge>}
                          </span>
                        </td>
                        <td>
                          <OnlineDot online={detail.is_online} />
                        </td>
                        {/* the seconds tick locally: the payload is the count as of when it arrived, and a figure that only
                            moves every 15s when the page polls does not read as an uptime (#236) */}
                        <td className="mono">
                          {detail.uptime_seconds === null ? (
                            <span className="muted">—</span>
                          ) : (
                            <LiveDuration seconds={detail.uptime_seconds} live={detail.is_online} withSeconds />
                          )}
                        </td>
                        <td className="numeric">
                          {detail.is_online ? detail.players_online : "—"}
                          {detail.max_players ? <span className="muted">/{detail.max_players}</span> : null}
                        </td>
                        <td className="mono">{detail.ip || "—"}</td>
                        <td className="numeric mono">{detail.port}</td>
                        {serverInfos.map((info) => (
                          <td key={info.info_key} className="muted">
                            <InfoValue info={info} serverRef={serverRef} />
                          </td>
                        ))}
                        <td className="shrink">
                          <ConnectButton address={detail.address} name={detail.name} className="button small" />
                        </td>
                      </tr>
                    </Table>
                  </Card>
      </>
    ),
    charts: (
      <>
        {canSeePlayers && (
                    <div className="chart-grid-layout" style={{ marginBottom: "1rem" }}>
                      <Card
                        title="Players per session"
                        action={
                          <div className="row" style={{ gap: "0.4rem", flexWrap: "wrap" }}>
                            {(attendance.data?.kinds ?? []).length > 1 && (
                              <Tabs
                                value={kind || attendance.data?.kind || ""}
                                onChange={setKind}
                                options={(attendance.data?.kinds ?? []).map((entry) => ({
                                  value: entry.kind,
                                  label: entry.display_name,
                                }))}
                                label="Chart these periods"
                                asSwitch
                              />
                            )}
                            <Tabs
                              value={mode}
                              onChange={setMode}
                              options={CHART_MODES.map((entry) => ({ ...entry }))}
                              label="Which players to count"
                              asSwitch
                            />
                            <Tabs
                              value={points}
                              onChange={setPoints}
                              options={CHART_SPANS.map((span) => ({ value: span, label: `last ${span}` }))}
                              label="How many to chart"
                              asSwitch
                            />
                          </div>
                        }
                      >
                        {attendance.error ? (
                          <ErrorBox error={attendance.error} onRetry={attendance.reload} />
                        ) : attendance.loading && !attendance.data ? (
                          <Spinner />
                        ) : (
                          <Chart
                            points={(attendance.data?.points ?? []).map(
                              (point): ChartPoint => ({
                                key: point.period_id,
                                label: point.label,
                                value: point.players,
                                hint: point.started_at ? formatDate(point.started_at) : undefined,
                              }),
                            )}
                            valueLabel={CHART_MODE_CAPTION[mode]}
                            axisLabel={attendance.data?.kind ?? "Session"}
                            caption={`${CHART_MODE_CAPTION[mode]} per ${attendance.data?.kind ?? "session"} on ${detail.name}`}
                            empty="No period of this kind has closed yet."
                          />
                        )}
                      </Card>

                      <Card
                        title={"New players, last " + joinSpanLabel}
                        action={
                          <div className="row">
                            <span className="muted">{(joins.data?.total ?? 0).toLocaleString()} in total</span>
                            <Link to={joinsHistory} className="button ghost small">
                              View history
                            </Link>
                            <select
                              className="input input-filter"
                              aria-label="Over how long"
                              value={joinSpan}
                              onChange={(event) => setJoinSpan(event.target.value as typeof joinSpan)}
                            >
                              <option value="24h">24 hours</option>
                              <option value="7">7 days</option>
                              <option value="30">30 days</option>
                              <option value="92">3 months</option>
                            </select>
                          </div>
                        }
                      >
                        {joins.error ? (
                          <ErrorBox error={joins.error} onRetry={joins.reload} />
                        ) : joins.loading && !joins.data ? (
                          <Spinner />
                        ) : (
                          <Chart
                            kind="bar"
                            points={(joins.data?.points ?? []).map(
                              (point): ChartPoint => ({
                                key: point.hour,
                                label: perDay
                                  ? new Date(point.hour).toLocaleDateString([], { month: "short", day: "numeric" })
                                  : new Date(point.hour).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
                                value: point.players,
                                hint: formatDate(point.hour, !perDay),
                              }),
                            )}
                            valueLabel="New players"
                            axisLabel={perDay ? "Day" : "Hour"}
                            caption={`Players who joined ${detail.name} for the first time, per ${perDay ? "day" : "hour"}`}
                            empty={perDay ? "Nobody has joined for the first time in that time." : "Nobody has joined for the first time in the last day."}
                          />
                        )}
                      </Card>
                    </div>
                  )}
      </>
    ),
    online: (
      <>
        {canSeePlayers && (
                    <Card
                      title="Online now"
                      action={
                        <span className="muted">
                          {/* plain words: "live from the daemon" told a visitor about our plumbing (#224) */}
                          {online.data?.source === "database" ? "the server is offline — last known" : "live"}
                        </span>
                      }
                      bodyClassName={(online.data?.teams ?? []).length > 0 ? "" : "flush"}
                    >
                      {online.error ? (
                        <ErrorBox error={online.error} onRetry={online.reload} />
                      ) : (online.data?.teams ?? []).length > 0 ? (
                        /* The pack has teams, so "who is online" is not one list: it is the scoreboard the players are
                           looking at. One block per team — the sides of the game first, in their own order and at the
                           same size — each in that team's own colour, which is the same colour the game's chat uses, so
                           the page and the server agree. */
                        <OnlineTeams
                          teams={online.data?.teams ?? []}
                          players={online.data?.items ?? []}
                          columns={online.data?.scoreboard ?? []}
                          serverRef={serverRef}
                          // the last known sessions of a server the daemon has lost are not running any more
                          live={online.data?.source === "daemon"}
                        />
                      ) : (
                        <Table
                          align={[undefined, ...valueColumns.map(() => "right" as const), undefined, "right"]}
                          head={["Player", ...valueColumns.map((column) => column.display_name), "State", "Session"]}
                          empty={(online.data?.items ?? []).length === 0}
                        >
                          {(online.data?.items ?? []).map((player, index) => (
                            <tr key={playerKey(player, index)}>
                              <td>
                                <span className="cell-main">
                                  <Thumb src={player.image ?? null} name={player.name} size="xs" rounded />
                                  <OnlineName player={player} serverRef={serverRef} />
                                  <CountryFlag country={player.country} />
                          {player.clan && (
                            <Link
                              to={`/servers/${serverRef}/types/clan/${encodeURIComponent(player.clan.target_name)}`}
                              className="badge neutral"
                              title={`Clan: ${player.clan.name}`}
                            >
                              {player.clan.tag || player.clan.name}
                            </Link>
                          )}
                                  {player.is_bot && <Badge>bot</Badge>}
                                  <ScoreboardBadges columns={badgeColumns} player={player} />
                                </span>
                              </td>
                              {valueColumns.map((column) => (
                                <td key={column.key} className="numeric">
                                  <ScoreboardValue column={column} player={player} />
                                </td>
                              ))}
                              <td>
                                <Badge tone={player.state === "active" ? "online" : "warn"}>{player.state}</Badge>
                              </td>
                              <td className="numeric">
                                <LiveDuration seconds={player.seconds?.total} live={online.data?.source === "daemon"} />
                              </td>
                            </tr>
                          ))}
                        </Table>
                      )}
                    </Card>
                  )}
      </>
    ),
    best: <ServerBest serverRef={serverRef} />,
    latest_awards: <LatestAwards serverRef={serverRef} />,
    periods: (
      <>
        <Card
                      title="Periods"
                      action={
                        <Link className="button ghost small" to={`/servers/${serverRef}/periods`}>
                          History
                        </Link>
                      }
                    >
                      {detail.open_periods.length === 0 ? (
                        <Empty>No period is running.</Empty>
                      ) : (
                        <Table align={[undefined, undefined, "right", "right", "right"]} head={["Kind", "Scope", "Running for", "Players", "Counters"]}>
                          {detail.open_periods.map((period) => (
                            <tr key={period.id}>
                              <td>
                                <Link to={`/servers/${serverRef}/periods/${period.id}`}>{period.display_name}</Link>
                              </td>
                              <td className="muted">{period.scope_target_name ?? "—"}</td>
                              {/* how long it has been open, ticking (#301) */}
                              <td className="numeric nowrap" title={formatDate(period.started_at)}>
                                <LiveDuration seconds={secondsSince(period.started_at)} />
                              </td>
                              <td className="numeric">{period.players_count}</td>
                              <td className="numeric">{period.counters_count}</td>
                            </tr>
                          ))}
                        </Table>
                      )}
                    </Card>
      </>
    ),
    events: (
      <>
        <Can permission="definitions.manage">
                      <Card
                        title="Events this server knows"
                        action={
                          <Link className="button ghost small" to={`/servers/${serverRef}/events`}>
                            {detail.event_types.length} type(s)
                          </Link>
                        }
                        bodyClassName="flush"
                      >
                        <Table head={["Event", "Roles", "State"]} empty={detail.event_types.length === 0}>
                          {detail.event_types.slice(0, 12).map((event) => (
                            <tr key={event.id}>
                              <td>
                                <code>{event.event_name}</code>
                              </td>
                              <td className="muted wrap">
                                {Object.entries(event.roles)
                                  .map(([role, type]) => `${role}: ${type}`)
                                  .join(", ") || "—"}
                              </td>
                              <td>
                                {event.builtin && <Badge tone="info">built-in</Badge>}
                                {!event.is_active && <Badge tone="warn">inactive</Badge>}
                                {event.overridden && <Badge tone="warn">overridden</Badge>}
                                {event.dont_save && <Badge>not logged</Badge>}
                              </td>
                            </tr>
                          ))}
                        </Table>
                      </Card>
                    </Can>
      </>
    ),
    totals: (
      <>
        <div className="stats-row">
                    <Stat
                      icon={<IconPlayerOnline />}
                      label="Players online"
                      value={detail.is_online ? detail.players_online : "—"}
                      hint={detail.max_players ? `of ${detail.max_players} slots` : undefined}
                    />
                    <Stat icon={<IconPlayers />} label="Total players" value={(totals.players ?? 0).toLocaleString()} hint="people who have played here" />
                    <Stat icon={<IconBot />} label="Total bots" value={(totals.bots ?? 0).toLocaleString()} hint="bot player entities" />
                    <Stat icon={<IconSessions />} label="Sessions" value={(totals.sessions ?? 0).toLocaleString()} hint="visits, all time" />
                    <Stat icon={<IconLog />} label="Events logged" value={(totals.events ?? 0).toLocaleString()} hint="all time" />
                  </div>
      </>
    ),
    // the ladders of badges (BadgeLadder.tsx): what there is to climb here, and who wears what - one card per ladder
    ladder: server.data.badges?.on_overview === false ? null : <OverviewLadders serverRef={serverRef} />,
    type_counts: (
      <>
        {/* One count per type — 3 MAPS, 29 WEAPONS, 4 TEAMS — instead of one "entities" figure. The sum of every
                      type added together is a number with no meaning: nobody wants to know that a server holds 75 "things",
                      they want to know it has three maps and twenty-nine weapons. Each tile is a link to that type. */}
                  <Can permission="definitions.view">
                    {trackedTypes.length > 0 && (
                      <div className="stats-row count-row">
                        {trackedTypes.map((type) => (
                          <Link
                            key={type.id}
                            className="stat count-stat"
                            to={`/servers/${serverRef}/types/${type.code}`}
                          >
                            {/* its name is its text, "246 Maps": an aria-label spelling the number differently ("246" for
                                "1,246") was a name that did not match what a voice-control user reads on it */}
                            {type.type_image && <img className="count-icon" src={imageSource(type.type_image)} alt="" />}
                            <span className="stat-value">{(type.entities_count ?? 0).toLocaleString()}</span>{" "}
                            <span className="stat-label truncate">{type.display_name}</span>
                          </Link>
                        ))}
                      </div>
                    )}
                  </Can>
      </>
    ),
    own_stats: (
      <>
        {allServerStats.length > 0 && (
                    <Card
                      title="What this server counts about itself"
                      action={
                        <div className="row">
                          <Can permission="definitions.manage">
                            {/* the server type is not in the menu (see isBrowsableType), so its schema is reachable from
                                the one page where it is relevant rather than from nowhere at all */}
                            <Link className="button ghost small" to={`/servers/${serverRef}/types/server`}>
                              Its stats and rules
                            </Link>
                          </Can>
                          <Link
                            className="button ghost small"
                            to={`/servers/${serverRef}/types/server/${encodeURIComponent(detail.entity!.target_name)}`}
                          >
                            All of them
                          </Link>
                        </div>
                      }
                    >
                      {serverStats.length > 0 && (
                        <div className="stats-row flush">
                          {serverStats.map((stat) => (
                            <Stat
                              key={stat.stat_key}
                              label={stat.display_name}
                              value={formatTypedValue(stat.value, stat.type)}
                              hint={stat.is_derived ? "computed" : stat.updated_at ? formatAgo(stat.updated_at) : undefined}
                            />
                          ))}
                        </div>
                      )}
                      {/* every other stat of the server entity, on the page rather than one page away (#242) */}
                      <ServerStats stats={otherServerStats} />
                    </Card>
                  )}
      </>
    ),
  };

  // ...and the ones that are nothing for this viewer or this server take no room, folded or not: a fold over
  // nothing is a title promising something that is not there
  if (!canSeePlayers) Object.assign(sections, { online: null, charts: null });
  if (!can("definitions.manage")) sections.events = null;
  if (!can("definitions.view")) Object.assign(sections, { type_counts: null });
  if (allServerStats.length === 0) sections.own_stats = null;
  if ((countdowns.data?.items ?? []).length === 0) sections.countdowns = null;

  return (
    <>
      <ServerHeader server={detail}>
        <Can permission="servers.manage">
          <button type="button" className="button ghost small" onClick={() => setEditing(true)}>
            <IconEdit /> Edit
          </button>
          <Link className="button ghost small" to={`/servers/${serverRef}/config`}>
            Configuration
          </Link>
        </Can>
        <Can permission="definitions.manage">
          <button type="button" className="button ghost small" onClick={() => setLoadingPack(true)}>
            Load a pack
          </button>
          <button type="button" className="button ghost small" onClick={() => setMakingPack(true)}>
            Make a pack
          </button>
        </Can>
        <Can permission="servers.manage">
          <button type="button" className="button ghost small" onClick={() => void remove(detail)}>
            <IconTrash /> Delete
          </button>
        </Can>
        <Can permission="players.view">
          <Link className="button ghost small" to={`/servers/${serverRef}/summary`} title="A summary of the server to print, or to save as a PDF or a CSV">
            Export
          </Link>
        </Can>
        <button type="button" className="button ghost small" onClick={server.reload}>
          <IconRefresh /> Refresh
        </button>
      </ServerHeader>

      {canSeePlayers && (
        <div className="toolbar">
          <Tabs
            value={tab}
            onChange={(next) => setParams(next === "overview" ? {} : { tab: next }, { replace: true })}
            options={[
              { value: "overview", label: "Overview" },
              { value: "activity", label: "Activity" },
            ]}
            label="Server page"
          />
          {tab === "overview" && <ActivityNotifications serverRef={serverRef} />}
        </div>
      )}
      {tab === "activity" && canSeePlayers ? (
        <ActivityLog serverRef={serverRef} />
      ) : (
        <PageSections page="server" numbersHeading="All-time numbers" render={(id) => sections[id]} />
      )}

      {confirmDialog}
      {deleting && (
        <DeleteServerDialog
          server={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            toast.success(`${deleting.name} deleted`, "With all its data.");
            navigate("/games");
          }}
        />
      )}
      {editing && (
        <ServerDialog
          existing={detail}
          games={games.data?.items ?? [{ short_name: detail.game_short_name, name: detail.game_short_name }]}
          playerStats={(playerType.data?.stats ?? []).filter((stat) => stat.is_leaderboard && !stat.is_derived)}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            server.reload();
          }}
        />
      )}
      {loadingPack && (
        <PackDialog
          serverRef={serverRef}
          serverName={detail.name}
          onClose={() => setLoadingPack(false)}
          onApplied={server.reload}
        />
      )}
      {makingPack && (
        <GeneratePackDialog serverRef={serverRef} serverName={detail.name} onClose={() => setMakingPack(false)} />
      )}
    </>
  );
}

/**
 * Every other stat the server keeps about itself: what the tiles above do not already say (#242).
 *
 * A server's own stats used to be visible only as the six tiles the pack leads with, and the rest were one
 * click away on the entity page of a type that is deliberately not in the menu — so on a pack that marks none
 * of them as main or leaderboard (which is most packs: a server is not ranked against anything) there was no
 * card at all, and figures the daemon keeps on every event existed for nobody.
 *
 * One `<details>` per category — the pack's own answer to what a stat is ABOUT (`category.group`, #166), so a
 * server counting rounds per map or damage per team gets those as sections, and the stats it tagged nowhere
 * are one section at the end. It is the entity page's own `stat-group` markup, deliberately: these are the
 * same rows, and somebody who has opened one should not have to learn a second table. What it does not carry
 * is that page's editing and its per-group totals — this is a read, and a total of "rounds" and "escapes"
 * added together is not a figure.
 *
 * Every section opens closed - the overview is a summary, and a pack that keeps many server stats filled the page
 * with them - and a click opens the one wanted. `<details>` keeps that state itself across the re-render this page
 * does every fifteen seconds.
 *
 * Within a section the pack's declaration order is kept. Sorting by value would reshuffle the table on every
 * poll, and the pack put them in an order on purpose.
 */
function ServerStats({ stats }: { stats: StatValue[] }) {
  if (stats.length === 0) return null;

  const groups = new Map<string, StatValue[]>();
  for (const stat of stats) {
    const key = stat.category?.group ?? "";
    const group = groups.get(key);
    if (group) group.push(stat);
    else groups.set(key, [stat]);
  }
  const sections: { key: string; label: string; about: string | null; stats: StatValue[] }[] = [];
  for (const [key, rows] of groups) {
    if (!key) continue;
    sections.push({ key, label: titleCase(key), about: rows[0].category?.entity_type ?? null, stats: rows });
  }
  const loose = groups.get("");
  if (loose) {
    // "Stats" when it is the only section: a pack that tags nothing should not be told its stats are leftovers
    sections.push({ key: "", label: sections.length > 0 ? "Everything else" : "Stats", about: null, stats: loose });
  }

  return (
    <div className="stack">
      {sections.map((section) => (
        <details key={section.key || "_none"} className="stat-group">
          <summary>
            <span className="stat-group-name">{section.label}</span>
            {section.about && <code className="muted">per {section.about}</code>}
            <span className="spacer" />
            <Badge>{section.stats.length}</Badge>
          </summary>
          <div className="stat-group-body">
            <Table head={["Stat", "Value", "Changed"]} align={[undefined, "right"]}>
              {section.stats.map((stat) => (
                <tr key={stat.stat_key}>
                  <td className="wrap">
                    <span className="value-name">{stat.display_name}</span>
                    <code className="muted">{stat.stat_key}</code>
                    {stat.is_main && <Badge tone="info">main</Badge>}
                    {stat.is_derived && <Badge tone="warn">derived</Badge>}
                  </td>
                  <td className="numeric mono">{formatTypedValue(stat.value, stat.type)}</td>
                  <td className="muted">
                    {/* a derived stat is computed on read: it has no moment it last changed */}
                    {stat.is_derived ? "—" : stat.updated_at ? formatAgo(stat.updated_at) : "never"}
                  </td>
                </tr>
              ))}
            </Table>
          </div>
        </details>
      ))}
    </div>
  );
}

/** A category group as a heading: the pack writes it as a key ("per_map"), a reader wants a title. */
function titleCase(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

/**
 * Who is online, split by team.
 *
 * A zombie escape server is two sides and a bench, and a single alphabetical list of eighteen names says none
 * of that — the question somebody opens this page with is "how many humans are left", which a flat table can
 * only be counted by hand. So each team gets its own block.
 *
 * **The sides come first, as one row of equal blocks.** Which team is a side, and in what order, is the team's
 * own `order` info (1, then 2: Humans then Zombies, CT then T), so the same team is in the same place on every
 * load — and the blocks are one grid row of equal columns, which is what makes them the same width and the
 * same height whether a side holds twenty players or two. Two sides of visibly different size are a scoreboard
 * that reads as "one of these matters more", and that is not what twenty-versus-two means.
 *
 * Everything with no order follows underneath, in the columns of the sides so the blocks line up with them (one
 * alone takes the row): the spectators, every team of a pack that sets none (then this
 * is the pack-ordered list it has always been), and the players on no team at all. Those last are a block of
 * their own rather than being dropped — on a pack with teams, somebody with no team is usually mid-join, and a
 * player who is online but on no list reads as a bug.
 */
function OnlineTeams({
  teams,
  players,
  columns,
  serverRef,
  live = true,
}: {
  teams: OnlineTeam[];
  players: OnlinePlayer[];
  /** The scoreboard's columns, as the payload lists them. */
  columns: ScoreboardColumn[];
  serverRef: string;
  live?: boolean;
}) {
  const unassigned = players.filter((player) => !player.team);
  // the payload is already in this order (the API sorts by it): this only says where the row breaks
  const sides = teams.filter((team) => team.order > 0);
  const rest = teams.filter((team) => team.order <= 0);
  const on = (team: OnlineTeam) =>
    players.filter((player) => player.team?.target_name === team.target_name);
  const under = rest.length + (unassigned.length > 0 ? 1 : 0);

  return (
    <div className="team-scoreboard">
      {sides.length > 0 && (
        <div className="team-lists sides" style={{ "--sides": sides.length } as CSSProperties}>
          {sides.map((team) => (
            <TeamList
              key={team.target_name}
              team={team}
              players={on(team)}
              columns={columns}
              serverRef={serverRef}
              live={live}
            />
          ))}
        </div>
      )}
      {(rest.length > 0 || unassigned.length > 0) && (
        <div
          className={`team-lists${sides.length > 0 ? " sides" : ""}`}
          style={sides.length > 0 ? ({ "--sides": Math.min(sides.length, under) } as CSSProperties) : undefined}
        >
          {rest.map((team) => (
            <TeamList
              key={team.target_name}
              team={team}
              players={on(team)}
              columns={columns}
              serverRef={serverRef}
              live={live}
            />
          ))}
          {unassigned.length > 0 && (
            <TeamList
              team={null}
              players={unassigned}
              columns={columns}
              serverRef={serverRef}
              live={live}
              className={sides.length > 0 && under <= sides.length ? "" : "unassigned"}
            />
          )}
        </div>
      )}
    </div>
  );
}

/**
 * One team's block: its name and score over its players, in its own colour.
 *
 * The colour is the team's `color` info — a game colour name far more often than a hex code, since the same
 * value colours the in-game chat — so it arrives as text and `teamColor` turns it into something a browser
 * can paint. It is carried as the `--team` custom property and the stylesheet mixes it into the background and
 * the border, which keeps the tint a *tint* in both themes instead of flooding the block with a chat colour
 * meant for a black console. A team whose colour is missing or unusable simply has no `--team` and falls back
 * to the panel's neutral surface.
 *
 * The score is the team's `current_score` info, drawn whenever the pack has one and left out when it does not
 * — no pack counts one yet, and this is what will show it the day one does.
 */
function TeamList({
  team,
  players,
  columns,
  serverRef,
  live = true,
  className = "",
}: {
  team: OnlineTeam | null;
  players: OnlinePlayer[];
  columns: ScoreboardColumn[];
  serverRef: string;
  /** Whether the session times are still running: false for the open rows of a server the daemon has lost. */
  live?: boolean;
  /** `unassigned` puts the block on its own full-width row, when it has no place beside the other teams. */
  className?: string;
}) {
  const color = teamColor(team?.color);
  const [badgeColumns, valueColumns] = splitColumns(columns);
  return (
    <section
      className={`team-list${color ? "" : " plain"}${className ? ` ${className}` : ""}`}
      style={color ? ({ "--team": color } as CSSProperties) : undefined}
    >
      <header className="team-list-head">
        <span className="team-swatch" aria-hidden="true" />
        <h3 className="truncate" title={team?.target_name ?? undefined}>
          {team?.display_name ?? "No team"}
        </h3>
        <span className="muted team-list-count">
          {players.length} {players.length === 1 ? "player" : "players"}
        </span>
        {team?.score != null && (
          <span className="team-score" title={`${team.display_name}'s current score`}>
            {formatValue(team.score)}
          </span>
        )}
      </header>
      {players.length === 0 ? (
        <p className="muted team-list-empty">Nobody on this team.</p>
      ) : (
        <ul className="team-players" style={{ "--values": valueColumns.length } as CSSProperties}>
          {/* The column labels, once per block, in cells as wide as the values under them: with the pack choosing
              the columns, an unlabelled row of numbers would leave everybody guessing which one is which. */}
          {valueColumns.length > 0 && (
            <li className="team-player team-columns" aria-hidden="true">
              <span className="team-columns-who">Player</span>
              {valueColumns.map((column) => (
                <span key={column.key} className="team-player-value" title={column.description ?? column.display_name}>
                  {column.display_name}
                </span>
              ))}
              <span className="team-player-time">Session</span>
            </li>
          )}
          {players.map((player, index) => (
            <li key={playerKey(player, index)} className="team-player">
              <Thumb src={player.image ?? null} name={player.name} size="xs" rounded />
              <span className="team-player-who">
              <OnlineName player={player} serverRef={serverRef} className="team-player-name" />
              <CountryFlag country={player.country} />
              {/* what is said about them (clan, bot, AFK, the pack's yes/no columns): beside the name on a wide
                  screen, on a line of its own under it on a phone (display: contents until then) */}
              <span className="team-player-meta">
              {player.clan && (
                <Link
                  to={`/servers/${serverRef}/types/clan/${encodeURIComponent(player.clan.target_name)}`}
                  className="badge neutral"
                  title={`Clan: ${player.clan.name}`}
                >
                  {player.clan.tag || player.clan.name}
                </Link>
              )}
              {player.is_bot && <Badge>bot</Badge>}
              {player.state !== "active" && <Badge tone="warn">{player.state}</Badge>}
              <ScoreboardBadges columns={badgeColumns} player={player} />
              </span>
              </span>
              {/* the numbers: cells of the block's columns on a wide screen, labelled chips under the name on a
                  phone, where the columns left the name no room (display: contents until then) */}
              <span className="team-player-stats">
              {/* The pack's columns, in its order. The first one leads with a chip — on the shipped packs it is
                  the game's own score, the number that moves while somebody watches — and the rest sit quietly
                  beside it, each in a cell as wide as its label above. */}
              {valueColumns.map((column, index) => (
                <span
                  key={column.key}
                  className={`team-player-value${index === 0 ? " lead" : ""}`}
                  title={`${column.display_name}: ${scoreboardText(column, player)}`}
                  data-label={column.display_name}
                >
                  <ScoreboardValue column={column} player={player} />
                </span>
              ))}
              <span className="muted team-player-time" data-label="Session">
                <LiveDuration seconds={player.seconds?.total} live={live} />
              </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** A row's key: a player who hides their profile has no id, only their slot on the server. */
function playerKey(player: OnlinePlayer, index: number): string {
  return player.target_name ?? `hidden:${player.userid ?? index}`;
}

/**
 * The name of somebody online, opening their profile. Who hides their rank or profile is on the scoreboard too, as
 * they are on the server, with a mark that says why their numbers are not; a hidden profile opens nothing.
 */
function OnlineName({
  player,
  serverRef,
  className = "",
}: {
  player: OnlinePlayer;
  serverRef: string;
  className?: string;
}) {
  return (
    <>
      {player.target_name ? (
        <Link
          to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`}
          className={`truncate ${className}`}
          title={player.target_name}
        >
          {player.name}
        </Link>
      ) : (
        <span className={`truncate ${className}`}>{player.name}</span>
      )}
      {player.hidden && (
        <span className="online-hidden" title="This player hides their stats">
          <IconEyeOff />
          <span className="visually-hidden">hides their stats</span>
        </span>
      )}
    </>
  );
}

/**
 * The scoreboard's columns, split by how they are drawn: a `bool` is a badge beside the name — "Mother Zombie"
 * on the one player it is true for says more than a column of "no" with one "yes" in it — and everything else
 * is a column of its own.
 */
function splitColumns(columns: ScoreboardColumn[]): [ScoreboardColumn[], ScoreboardColumn[]] {
  return [columns.filter((column) => column.type === "bool"), columns.filter((column) => column.type !== "bool")];
}

/** One value of a scoreboard row, formatted for its type (a duration as `3h 12m`); empty offline. */
function scoreboardText(column: ScoreboardColumn, player: OnlinePlayer): string {
  return formatTypedValue(player.scoreboard?.[column.key], column.type);
}

function ScoreboardValue({ column, player }: { column: ScoreboardColumn; player: OnlinePlayer }) {
  const value = player.scoreboard?.[column.key];
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  return <span>{scoreboardText(column, player)}</span>;
}

/** The `bool` columns that are true for this player, as badges; nothing at all for the ones that are false. */
function ScoreboardBadges({ columns, player }: { columns: ScoreboardColumn[]; player: OnlinePlayer }) {
  return (
    <>
      {columns
        .filter((column) => player.scoreboard?.[column.key] === true)
        .map((column) => (
          <span key={column.key} title={column.description ?? undefined}>
            <Badge tone="info">{column.display_name}</Badge>
          </span>
        ))}
    </>
  );
}

/** Whole seconds from an ISO moment to now; 0 for one that cannot be read or is in the future. */
function secondsSince(moment: string): number {
  const started = Date.parse(moment);
  return Number.isNaN(started) ? 0 : Math.max(0, Math.floor((Date.now() - started) / 1000));
}

/**
 * The second warning before a server is deleted: it cannot be undone, and the button only works once the server's
 * short name is typed (the API wants it too, as `confirm`).
 */
function DeleteServerDialog({
  server,
  onClose,
  onDeleted,
}: {
  server: ServerDetail;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const matches = typed.trim() === server.short_name;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!matches) return;
    setBusy(true);
    setError(null);
    try {
      await api.delete(`/api/servers/${encodeURIComponent(server.short_name)}`, { confirm: server.short_name });
      onDeleted();
    } catch (caught) {
      setError(errorText(caught));
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={busy ? () => undefined : onClose}
      title={`This cannot be undone`}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="delete-server-form" className="button danger" disabled={!matches || busy}>
            {busy ? "Deleting…" : `Delete ${server.name} forever`}
          </button>
        </>
      }
    >
      <form id="delete-server-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p>
          <strong>{server.name}</strong> and all its data are deleted for good. There is no backup in the panel: only
          a database backup brings it back.
        </p>
        <Field
          label={
            <>
              Type <code>{server.short_name}</code> to confirm
            </>
          }
          htmlFor="delete-server-name"
        >
          <input
            id="delete-server-name"
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        </Field>
      </form>
    </Modal>
  );
}
