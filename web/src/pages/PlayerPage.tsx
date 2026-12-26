/**
 * A player's profile.
 *
 * The page answers "how good are they" first and everything else second. The header carries who they are and
 * where they rank; under it a row of tiles - the stats the server ranks by, or whatever an admin chose (#545) -
 * each stat with the direction it has been moving and the shape of the last few sessions; under that, a graph of
 * those stats over time.
 *
 * The rest — every stat, their sessions, their awards, the names and IPs they used — lives behind the profile's
 * own navigation rather than stacked down one very long page. Each section is a real URL (`?tab=sessions`), so
 * a link to somebody's session history is a link to their session history.
 *
 * The identity block below the tiles is the "who is this" part: where they are from, when they first joined,
 * how long they have played, and whatever infos the game pack gives players (a country, a clan, a rank) — which
 * is why it is built from the infos the API sends rather than from a fixed list of fields.
 *
 * It is also where a player picks up the picture of their own stats to paste elsewhere (#238): a profile is
 * what somebody wants to show off, and the thing to paste into a forum signature belongs next to the identity
 * it is of rather than on a page of its own.
 */
import { Fragment, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityDetail, EntityHistory } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { PlayerBreakdownTable } from "../components/Breakdowns";
import { PlayerLogTable } from "../components/PlayerLog";
import PlayerSignature from "../components/PlayerSignature";
import StatChanges from "../components/StatChanges";
import DailyStats, { GainCell } from "../components/DailyStats";
import Favourites from "../components/Favourites";
import PlaytimeSplit from "../components/PlaytimeSplit";
import { InfoTile, InfoValue, OverviewTilesEditor, RankTile, withTileBar } from "../components/OverviewTiles";
import Opponents from "../components/Opponents";
import { AwardGrid, MedalTally } from "../components/Awards";
import { PlayerAwards } from "../components/AwardSearch";
import { Chart, Sparkline, type ChartPoint } from "../components/Chart";
import { EntityMediaDialog } from "../components/SchemaForms";
import {
  IconAwards,
  IconClock,
  IconEye,
  IconImage,
  IconPlayerNew,
  IconPulse,
  IconSessions,
} from "../components/icons";
import { ActivityBar } from "./PlayersPage";
import { groupBySection } from "./EntityPage";
import {
  Badge,
  Can,
  Card,
  CopyValue,
  Empty,
  ErrorBox,
  Pager,
  LiveDuration,
  SearchInput,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  Tabs,
  Thumb,
  Trend,
  errorText,
  flagOf,
  formatAgo,
  formatDate,
  formatTypedValue,
} from "../components/ui";

// `maps` and any other breakdown (`b-<type>`): one tab per type the server keeps a per-player breakdown of,
// and `l-<type>` for a log about them - their chat history (#202)
type Tab =
  | "overview"
  | "stats"
  | "opponents"
  | "daily"
  | "changes"
  | "sessions"
  | "awards"
  | "about"
  | `b-${string}`
  | `l-${string}`;

const TABS: { value: Tab; label: string }[] = [
  { value: "overview", label: "Overview" },
  { value: "stats", label: "Stats" },
  // who their kills, deaths and infections were against, derived from the pack's own rules
  { value: "opponents", label: "Opponents" },
  { value: "daily", label: "Daily" },
  // why the main stat is what it is (#363)
  { value: "changes", label: "Stat changes" },
  { value: "sessions", label: "Sessions" },
  { value: "awards", label: "Awards" },
  { value: "about", label: "About" },
];

/** The Stats tab's search, in the URL so a link carries it (#780). */
const STAT_SEARCH = { find: "" };

/** The infos that read as "where/who", shown first in the identity block. */
const IDENTITY_FIRST = ["country", "region", "city", "clan", "team", "rank", "language"];

export default function PlayerPage() {
  const { serverRef = "", targetName = "" } = useParams();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") ?? "";
  // a breakdown tab is only known once the profile is loaded; until then the name in the URL is trusted
  const tab = (TABS.find((entry) => entry.value === requested)?.value ??
    (requested.startsWith("b-") || requested.startsWith("l-") ? requested : "overview")) as Tab;
  const path = serverPath(serverRef, `/players/${encodeURIComponent(targetName)}`);
  const { data, error, loading, reload } = useApi<EntityDetail>(path, { sessions: 25 });
  const [message, setMessage] = useState<string | null>(null);
  const [url, setUrl] = useUrlState(STAT_SEARCH);

  // the history is only for the overview: nothing else on the page draws it
  const [kind, setKind] = useState<string>("");
  const history = useApi<EntityHistory>(
    tab === "overview" ? serverPath(serverRef, `/charts/entities/player/${encodeURIComponent(targetName)}`) : null,
    { kind: kind || undefined, limit: 30 },
  );
  const [cumulative, setCumulative] = useState(true);
  const [editingImage, setEditingImage] = useState(false);
  const [editingTiles, setEditingTiles] = useState(false);

  async function setPrivacy(field: "hide_rank" | "hide_profile", value: boolean) {
    try {
      await api.patch(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/privacy`), { [field]: value });
      setMessage("Privacy updated.");
      reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const profile = data.profile;
  const mainStats = data.stats.filter((stat) => stat.is_main || stat.is_leaderboard).slice(0, 5);
  const otherStats = data.stats.filter((stat) => !mainStats.includes(stat));
  // the Stats tab's search (#780): a stat by its name or its key
  const needle = url.find.trim().toLowerCase();
  const shownStats = [...mainStats, ...otherStats].filter(
    (stat) => !needle || stat.display_name.toLowerCase().includes(needle) || stat.stat_key.toLowerCase().includes(needle),
  );
  const series = history.data?.series ?? [];
  const kinds = history.data?.kinds ?? [];
  // What a tile's arrow says: the stat's gain in the MOST RECENT period of the kind being charted — their last
  // map, their last day — not the sum of every point on the chart. The sum was the misleading part: a career
  // total quietly re-added and presented as movement, so anyone who had ever played wore a green arrow for
  // ever. One period is a question with an answer, which is what an arrow is for.
  const lastGain = (statKey: string): number | null => {
    const points = series.find((entry) => entry.stat_key === statKey)?.points ?? [];
    return points.length > 0 ? points[points.length - 1].gained : null;
  };
  const sparkOf = (statKey: string) => {
    const points = series.find((entry) => entry.stat_key === statKey)?.points ?? [];
    const values = points.map((point) => (cumulative && point.total !== null ? point.total : point.gained));
    return values.length >= 2 ? <Sparkline values={values.slice(-12)} /> : null;
  };

  const infos = data.infos ?? [];
  // the "where/who" infos lead; everything the pack defines follows, in the order it defined it
  const rankOf = (key: string) => (IDENTITY_FIRST.includes(key) ? IDENTITY_FIRST.indexOf(key) : IDENTITY_FIRST.length);
  const identityInfos = [...infos].sort((left, right) => rankOf(left.info_key) - rankOf(right.info_key));
  const featured = identityInfos.filter((info) => IDENTITY_FIRST.includes(info.info_key) && info.value !== null);

  // one tile of the head, as the API ordered them: an admin's choice (data.overview_tiles, #545) or the defaults
  // each tile with the bar its column has in the ranking tables (data.ranking_bars), when one is drawn
  const drawTile = (tile: NonNullable<EntityDetail["tiles"]>[number]) => withTileBar(drawBareTile(tile), data, tile);
  const drawBareTile = ({ kind: tileKind, key }: NonNullable<EntityDetail["tiles"]>[number]) => {
    if (tileKind === "stat") {
      const stat = data.stats.find((entry) => entry.stat_key === key);
      return (
        stat && (
          <Stat
            label={stat.display_name}
            value={formatTypedValue(stat.value, stat.type)}
            trend={stat.is_derived ? null : lastGain(stat.stat_key)}
            spark={sparkOf(stat.stat_key)}
            hint={stat.is_derived ? "computed" : undefined}
          />
        )
      );
    }
    if (tileKind === "info") {
      const info = infos.find((entry) => entry.info_key === key);
      return info && <InfoTile info={info} serverRef={serverRef} />;
    }
    const active = (
      <LiveDuration seconds={data.playtime?.active} live={data.online && data.session?.state === "active"} />
    );
    switch (key) {
      case "rank":
        return <RankTile rank={data.rank} />;
      // A clock, not a fact: while they are on the server it counts, instead of standing at whatever it was when
      // the page was opened (see LiveDuration).
      case "playtime":
        return (
          <Stat
            icon={<IconClock />}
            label="Total playtime"
            value={<LiveDuration seconds={data.playtime?.total} live={data.online} />}
            hint={<PlaytimeSplit seconds={data.playtime} />}
          />
        );
      case "active_playtime":
        return <Stat icon={<IconSessions />} label="Active playtime" value={active} />;
      // how active they are (#339): the bar of the players listing, with its percentage
      case "activity":
        return (
          data.activity != null && (
            <Stat
              icon={<IconPulse />}
              label="Activity"
              value={`${data.activity}%`}
              hint={
                <>
                  <ActivityBar percent={data.activity} days={data.active_days ?? 0} window={data.activity_days ?? 14} /> played on {data.active_days ?? 0}{" "}
                  of the last {data.activity_days ?? 14} days
                </>
              }
            />
          )
        );
      case "last_seen":
        return <Stat icon={<IconEye />} label="Last seen" value={formatAgo(profile?.last_seen)} />;
      case "created":
        return <Stat icon={<IconPlayerNew />} label="First joined" value={formatDate(profile?.first_joined, false)} />;
      case "awards":
        return <Stat icon={<IconAwards />} label="Awards" value={(data.awards_total ?? 0).toLocaleString()} />;
      default:
        return null;
    }
  };

  return (
    <>
      <header className="page-head">
        <div className="profile-head">
          <Thumb src={data.image} name={profile?.name ?? data.name} size="lg" rounded />
          <div style={{ minWidth: 0 }}>
            <h1 className="truncate">{profile?.name ?? data.name}</h1>
            <p className="muted">
              <Link to={`/servers/${serverRef}/players`}>players</Link> ·{" "}
              <OnlineDot online={data.online} />
              {featured.map((info) => {
                const flag = flagOf(info.value);
                return (
                  <span key={info.info_key}>
                    {" · "}
                    {flag && <span aria-hidden="true">{flag} </span>}
                    <InfoValue info={info} serverRef={serverRef} />
                  </span>
                );
              })}
            </p>
          </div>
        </div>
        <div className="row">
          {data.rank?.position && (
            <Badge tone="info">
              #{data.rank.position} by {data.rank.display_name}
            </Badge>
          )}
          {/* them against somebody else: the comparison opens with this player picked, the reader picks the
              other one; their name travels along so the page does not say a SteamID until it has loaded */}
          <Link
            className="button ghost small"
            to={`/servers/${serverRef}/compare?players=${encodeURIComponent(targetName)}`}
            state={{ names: { [targetName]: profile?.name ?? data.name } }}
          >
            Compare
          </Link>
          {can("events.view") && (
            <Link className="button ghost small" to={`/servers/${serverRef}/events?target=${encodeURIComponent(targetName)}`}>
              Their events
            </Link>
          )}
          <Can permission="definitions.manage">
            <button type="button" className="button ghost small" onClick={() => setEditingTiles(true)}>
              Overview tiles
            </button>
          </Can>
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      {editingTiles && (
        <OverviewTilesEditor
          serverRef={serverRef}
          entity={data}
          page="player"
          onClose={() => setEditingTiles(false)}
          onSaved={() => {
            reload();
            history.reload();
          }}
        />
      )}

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}

      <div className="stats-row">
        {(data.tiles ?? []).map((tile) => (
          <Fragment key={`${tile.kind}:${tile.key}`}>{drawTile(tile)}</Fragment>
        ))}
      </div>

      <div className="toolbar">
        <Tabs
          value={tab}
          onChange={(next) => setParams(next === "overview" ? {} : { tab: next }, { replace: true })}
          options={[
            ...TABS.slice(0, 2),
            ...(data.breakdowns ?? []).map((entry) => ({
              value: `b-${entry.entity_type}` as Tab,
              label: entry.display_name,
            })),
            // the Opponents tab is the admin's to switch off (data.opponents): they still see it, marked, to turn it on
            ...TABS.slice(2)
              .filter((entry) => entry.value !== "opponents" || data.opponents_tab !== false || can("definitions.manage"))
              .map((entry) =>
                entry.value === "opponents" && data.opponents_tab === false
                  ? { ...entry, label: "Opponents (hidden)" }
                  : entry,
              ),
            // the logs about them, after the sections about what they did: a chat history is a record of them
            // rather than a measure of them (#202)
            ...(data.logs ?? []).map((entry) => ({
              value: `l-${entry.entity_type}` as Tab,
              label: entry.display_name,
            })),
          ]}
          label="Profile sections"
          idPrefix="profile"
        />
      </div>
      {/* each section arrives the way a page does (.page-enter), keyed by the tab so it plays per section */}
      <div className="page-enter" key={tab}>

        {tab === "overview" && (
          <>
            <Favourites
              favourites={data.favourites ?? []}
              serverRef={serverRef}
              title="What they play"
              owner={`/players/${encodeURIComponent(targetName)}`}
            />
            <Card
              title="How they are doing"
              action={
                <div className="row">
                  <select
                    className="input input-narrow"
                    aria-label="Chart over"
                    value={kind || history.data?.kind || ""}
                    onChange={(event) => setKind(event.target.value)}
                  >
                    {kinds.map((entry) => (
                      <option key={entry.kind} value={entry.kind} disabled={entry.rows === 0}>
                        per {entry.display_name.toLowerCase()}
                        {entry.rows === 0 ? " (nothing recorded)" : ""}
                      </option>
                    ))}
                  </select>
                  <Tabs
                    value={cumulative ? "total" : "gained"}
                    onChange={(next) => setCumulative(next === "total")}
                    options={[
                      { value: "total", label: "Total" },
                      { value: "gained", label: "Gained" },
                    ]}
                    label="What the chart plots"
                    asSwitch
                  />
                </div>
              }
            >
              {history.error ? (
                <ErrorBox error={history.error} onRetry={history.reload} />
              ) : history.loading && !history.data ? (
                <Spinner />
              ) : series.length === 0 ? (
                <Empty>No period has recorded a change to their stats yet.</Empty>
              ) : (
                <div className="chart-grid-layout">
                  {series.map((entry) => {
                    const points: ChartPoint[] = entry.points.map((point) => ({
                      key: point.period_id,
                      label: point.label,
                      value: cumulative && point.total !== null ? point.total : point.gained,
                      hint: point.started_at ? formatDate(point.started_at) : undefined,
                    }));
                    return (
                      <Card key={entry.stat_key} title={entry.display_name}>
                        <Chart
                          points={points}
                          valueLabel={entry.display_name}
                          axisLabel={history.data?.kind ?? "Period"}
                          caption={`${entry.display_name}, ${cumulative ? "total" : "gained"} per ${history.data?.kind}`}
                          empty={`Nothing recorded for ${entry.display_name} yet.`}
                        />
                      </Card>
                    );
                  })}
                </div>
              )}
            </Card>

            <div className="grid wide">
              <Card title="Recent sessions" action={<span className="muted">{(data.sessions ?? []).length} shown</span>}>
                <Table
                  align={[undefined, "right", "right"]}
                  head={["Connected", "Duration", "Active", "State"]}
                  empty={(data.sessions ?? []).length === 0}
                >
                  {(data.sessions ?? []).slice(0, 8).map((session, index) => (
                    <tr key={index}>
                      <td className="muted">{formatDate(session.connected_at)}</td>
                      <td className="numeric">
                        <LiveDuration seconds={session.seconds?.total} live={session.disconnected_at === null} />
                      </td>
                      <td className="numeric">
                        <LiveDuration
                          seconds={session.seconds?.active}
                          live={session.disconnected_at === null && session.state === "active"}
                        />
                      </td>
                      <td>
                        {session.disconnected_at === null ? (
                          <Badge tone="online">open</Badge>
                        ) : (
                          <span className="muted">{session.state}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </Table>
              </Card>

              <Card
                title={`Awards (${data.awards_total ?? 0})`}
                action={
                  (data.awards ?? []).length > 6 && (
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => setParams({ tab: "awards" }, { replace: true })}
                    >
                      All of them
                    </button>
                  )
                }
              >
                {(data.awards ?? []).length === 0 ? (
                  <Empty>They have not won anything yet.</Empty>
                ) : (
                  <>
                    <MedalTally awards={data.awards ?? []} total={data.awards_total} />
                    <AwardGrid awards={data.awards ?? []} serverRef={serverRef} limit={4} />
                  </>
                )}
              </Card>
            </div>
          </>
        )}

        {tab === "stats" && (
          <PlayerStatsTab
            stats={shownStats}
            total={data.stats.length}
            sections={data.sections}
            mainStat={data.main_stat}
            find={url.find}
            onFind={(value) => setUrl({ find: value })}
            renderRow={(stat) => (
              <tr key={stat.stat_key}>
                <td className="wrap">
                  <span className="value-name">{stat.display_name}</span> <code className="muted">{stat.stat_key}</code>
                  {stat.is_main && <Badge tone="info">main</Badge>}
                  {stat.is_derived && <Badge tone="warn">derived</Badge>}
                </td>
                <td className="numeric">
                  <span className="stat-cell">
                    <span className="stat-cell-value">{formatTypedValue(stat.value, stat.type)}</span>
                    {!stat.is_derived && <Trend value={lastGain(stat.stat_key)} />}
                  </span>
                </td>
                <td className="muted">{stat.updated_at ? formatAgo(stat.updated_at) : "—"}</td>
              </tr>
            )}
          />
        )}

        {tab === "opponents" && <Opponents serverRef={serverRef} targetName={targetName} />}

        {/* What they did on each map: a breakdown the server keeps per map and per player. */}
        {tab.startsWith("b-") && (
          <PlayerBreakdownTable serverRef={serverRef} targetName={targetName} code={tab.slice(2)} />
        )}

        {tab.startsWith("l-") &&
          (() => {
            const log = (data.logs ?? []).find((entry) => entry.entity_type === tab.slice(2));
            // keyed, so another player's history (or another log) starts unsearched on its first page
            return log ? (
              <PlayerLogTable
                key={`${targetName} ${log.entity_type}`}
                serverRef={serverRef}
                targetName={targetName}
                log={log}
              />
            ) : (
              <Empty />
            );
          })()}

        {/* Their own stats day by day. The same panel a weapon or a map gets: the endpoint is per entity. */}
        {tab === "daily" && (
          <DailyStats serverRef={serverRef} code="player" targetName={targetName} active />
        )}

        {tab === "changes" && <StatChanges serverRef={serverRef} targetName={targetName} />}

        {tab === "sessions" && <AllSessions serverRef={serverRef} targetName={targetName} />}

        {/* searchable: the log narrowed to them, rather than the profile's fixed list of their newest 25 */}
        {tab === "awards" && <PlayerAwards serverRef={serverRef} targetName={targetName} />}

        {tab === "about" && (
          <>
            {editingImage && (
              <EntityMediaDialog
                path={serverPath(serverRef, `/entities/player/${encodeURIComponent(targetName)}`)}
                name={profile?.name ?? data.name}
                currentName={data.name}
                currentImage={typeof data.data?.image === "string" ? data.data.image : ""}
                imageOnly
                // a player's picture is normally their own Steam one: the dialog can fetch it now, and says
                // whether what they have came from Steam or from somebody here
                steamPath={serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/avatar`)}
                imageSource={typeof data.data?.image_source === "string" ? data.data.image_source : undefined}
                onClose={() => setEditingImage(false)}
                onSaved={() => {
                  setEditingImage(false);
                  reload();
                }}
              />
            )}

            <Card
              title="Who they are"
              action={
                <Can permission="entities.manage">
                  <button type="button" className="button ghost small" onClick={() => setEditingImage(true)}>
                    <IconImage /> Picture
                  </button>
                </Can>
              }
            >
              <div className="row" style={{ marginBottom: "var(--space-4)" }}>
                <Thumb src={data.image} name={profile?.name ?? data.name} size="lg" rounded />
                <div style={{ minWidth: 0 }}>
                  <div className="profile-fact-value">
                    <strong>{profile?.name ?? data.name}</strong>
                  </div>
                  <div className="muted">
                    {data.image ? "Their own picture." : "No picture: the initials come from their name."}
                  </div>
                </div>
              </div>
              <div className="profile-identity">
                {/* One account, four spellings, for everybody: the SteamID64 is the identity the daemon stores
                    and what a Steam profile link is made of, and the other three are what a reader pastes
                    elsewhere — a SourceMod config wants STEAM_1:…, a plugin or an API wants [U:1:…]. They are all
                    worked out from the SteamID64, which the page already shows, so none of them is private (they
                    used to need players.manage, #224). A bot has no SteamID and gets the plain row alone. */}
                <Fact label="SteamID64" value={<CopyValue value={data.target_name} />} />
                {/* their Steam profile, for everybody: the SteamID64 is what its address is made of, and a bot,
                    which has none, gets no link */}
                {STEAM_ID64.test(data.target_name) && (
                  <Fact
                    label="Steam profile"
                    value={
                      <a
                        href={`https://steamcommunity.com/profiles/${data.target_name}`}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        steamcommunity.com/profiles/{data.target_name} ↗
                      </a>
                    }
                  />
                )}
                {profile?.steam_ids && (
                  <>
                    <Fact label="SteamID32" value={<CopyValue value={profile.steam_ids.steam32} />} />
                    <Fact label="SteamID3" value={<CopyValue value={profile.steam_ids.steam3} />} />
                    <Fact label="Account ID" value={<CopyValue value={profile.steam_ids.account_id} />} />
                  </>
                )}
                <Fact label="Name" value={profile?.name ?? data.name} />
                {profile?.player_number ? (
                  <Fact
                    label="Player number"
                    value={`#${profile.player_number.toLocaleString()}${
                      profile.players_total ? ` of ${profile.players_total.toLocaleString()}` : ""
                    }`}
                  />
                ) : null}
                <Fact
                  label="First joined"
                  value={
                    profile?.first_joined
                      ? `${formatDate(profile.first_joined)} (${formatAgo(profile.first_joined)})`
                      : formatDate(null)
                  }
                />
                <Fact label="Last seen" value={formatAgo(profile?.last_seen)} />
                <Fact
                  label="Playtime"
                  value={<LiveDuration seconds={data.playtime?.total} live={data.online} />}
                />
                <Fact label="Sessions recorded" value={(data.sessions ?? []).length.toLocaleString()} />
                {identityInfos.map((info) => {
                  const flag = flagOf(info.value);
                  return (
                    <Fact
                      key={info.info_key}
                      label={info.display_name}
                      value={
                        <>
                          {flag && <span aria-hidden="true">{flag} </span>}
                          <InfoValue info={info} serverRef={serverRef} />
                        </>
                      }
                    />
                  );
                })}
              </div>
            </Card>

            {/* `data.stats` is every stat the viewer may see, which is exactly the list to choose columns from,
                and `data.signature` says which of them the card draws by default and how many it may hold (#245) */}
            <PlayerSignature
              serverRef={serverRef}
              targetName={data.target_name}
              name={profile?.name ?? data.name}
              stats={data.stats ?? []}
              defaults={data.signature?.stats ?? []}
              maxStats={data.signature?.max_stats}
              settings={data.signature}
              onDefaultsSaved={reload}
            />

            <div className="grid wide">
              <Card title="Names used" bodyClassName="flush">
                <Table align={[undefined, "right"]} head={["Name", "Times", "Last seen"]} empty={(data.names ?? []).length === 0}>
                  {(data.names ?? []).map((entry) => (
                    <tr key={entry.changed_value}>
                      <td className="wrap">{entry.changed_value}</td>
                      <td className="numeric">{entry.times_used}</td>
                      <td className="muted">{formatAgo(entry.last_seen)}</td>
                    </tr>
                  ))}
                </Table>
              </Card>

              {can("players.view_sensitive") && (
                <Card title="IP addresses" bodyClassName="flush">
                  <Table align={[undefined, "right"]} head={["IP", "Times", "Last seen"]} empty={(data.ips ?? []).length === 0}>
                    {(data.ips ?? []).map((entry) => (
                      <tr key={entry.changed_value}>
                        <td className="muted mono">{entry.changed_value}</td>
                        <td className="numeric">{entry.times_used}</td>
                        <td className="muted">{formatAgo(entry.last_seen)}</td>
                      </tr>
                    ))}
                  </Table>
                </Card>
              )}
            </div>

            <Can permission="players.manage">
              <Card title="Privacy">
                <div className="row gap-lg">
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={Boolean(profile?.hide_rank)}
                      onChange={(event) => setPrivacy("hide_rank", event.target.checked)}
                    />
                    Keep out of the leaderboards and the players page (<code>hide_rank</code>)
                  </label>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={Boolean(profile?.hide_profile)}
                      onChange={(event) => setPrivacy("hide_profile", event.target.checked)}
                    />
                    Hide the profile entirely (<code>hide_profile</code>)
                  </label>
                </div>
              </Card>
            </Can>
          </>
        )}
      </div>
    </>
  );
}

/** A SteamID64: what a Steam profile's address is made of (a bot's target name is "BOT_..."). */
const STEAM_ID64 = /^7656\d{13}$/;

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="profile-fact">
      <span className="profile-fact-label">{label}</span>
      <span className="profile-fact-value">{value}</span>
    </div>
  );
}

type SessionRow = NonNullable<EntityDetail["sessions"]>[number];

interface SessionsPayload {
  items: (SessionRow & { id: number; estimated: boolean; stats: Record<string, { gained: number; total: number | null }> })[];
  total: number;
  limit: number;
  offset: number;
  stats: { stat_key: string; display_name: string; type: string; is_main: boolean }[];
  totals: Record<string, number>;
}

/**
 * Every session of the player, newest first, 50 a page (#299): the Daily tab's table with a visit for a day - what each
 * one gained, and what the page of them came to.
 */
function AllSessions({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [offset, setOffset] = useState(0);
  const page = useApi<SessionsPayload>(serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/sessions`), {
    limit: 50,
    offset,
  });
  const rows = page.data?.items ?? [];
  const columns = page.data?.stats ?? [];
  return (
    <Card title={`Session by session (${(page.data?.total ?? 0).toLocaleString()})`} bodyClassName="flush">
      {page.error ? (
        <ErrorBox error={page.error} onRetry={page.reload} />
      ) : !page.data ? (
        <Spinner />
      ) : (
        <>
          <Table
            align={[undefined, "right", "right", ...columns.map(() => "right" as const)]}
            head={["Session", "Played", "Active", ...columns.map((column) => column.display_name)]}
            empty={rows.length === 0}
          >
            {rows.map((session) => {
              const open = session.disconnected_at === null;
              return (
                <tr key={session.id}>
                  <td className="nowrap">
                    <span
                      className="cell-main"
                      title={open ? undefined : `Left ${formatDate(session.disconnected_at)}`}
                    >
                      {formatDate(session.connected_at)}
                      {open && <span className="muted"> · now</span>}
                      {session.estimated && (
                        <span className="muted" title="From the maps this session overlapped: it ended before sessions kept their own gains">
                          {" ≈"}
                        </span>
                      )}
                    </span>
                  </td>
                  <td className="numeric muted">
                    <LiveDuration seconds={session.seconds?.total} live={open} />
                  </td>
                  <td className="numeric muted">
                    <LiveDuration seconds={session.seconds?.active} live={open && session.state === "active"} />
                  </td>
                  {columns.map((column) => (
                    <td key={column.stat_key} className="numeric">
                      <GainCell entry={session.stats[column.stat_key]} type={column.type} />
                    </td>
                  ))}
                </tr>
              );
            })}
            {rows.length > 0 && columns.length > 0 && (
              <tr className="daily-totals">
                <td>
                  <strong>{rows.length === 1 ? "1 session" : `${rows.length} sessions`}</strong>
                </td>
                <td />
                <td />
                {columns.map((column) => (
                  <td key={column.stat_key} className="numeric">
                    <strong>{formatTypedValue(page.data?.totals[column.stat_key] ?? 0, column.type)}</strong>
                  </td>
                ))}
              </tr>
            )}
          </Table>
          <Pager total={page.data.total} limit={page.data.limit} offset={offset} onChange={setOffset} />
        </>
      )}
    </Card>
  );
}

/**
 * A player's Stats tab, laid out like an entity's: the search, a tab per category (with its count), the main stat
 * (skill) on its own first, then a card per category.
 */
function PlayerStatsTab({
  stats,
  total,
  sections,
  mainStat,
  find,
  onFind,
  renderRow,
}: {
  stats: EntityDetail["stats"];
  total: number;
  sections: EntityDetail["sections"];
  mainStat: string | null | undefined;
  find: string;
  onFind: (value: string) => void;
  renderRow: (stat: EntityDetail["stats"][number]) => ReactNode;
}) {
  const [section, setSection] = useState("");
  const main = stats.find((stat) => stat.stat_key === mainStat);
  const groups = groupBySection(stats, sections, mainStat);
  const shown = section ? groups.filter((group) => group.key === section) : groups;
  const head = ["Stat", "Value", "Changed"];
  return (
    <div className="stack">
      <div className="toolbar">
        <SearchInput value={find} onChange={onFind} placeholder="Find a stat: its name or key" />
        <span className="spacer" />
        <span className="muted">
          {stats.length === total ? `${total} stats` : `${stats.length} of ${total} stats`}
        </span>
      </div>
      {groups.length > 1 && (
        <Tabs
          asSwitch
          wrap
          label="Category"
          value={section}
          onChange={setSection}
          options={[
            { value: "", label: "All", count: groups.reduce((sum, group) => sum + group.stats.length, 0) },
            ...groups.map((group) => ({ value: group.key, label: group.label, count: group.stats.length })),
          ]}
        />
      )}
      {main && !section && (
        <Card className="main-stat-card">
          <div className="main-stat">
            <span className="muted">{main.display_name}</span>
            <strong className="main-stat-value">{formatTypedValue(main.value, main.type)}</strong>
          </div>
        </Card>
      )}
      {shown.length === 0 && !main && (
        <Card>
          <p className="muted">{find ? "No stat matches." : "No stats yet."}</p>
        </Card>
      )}
      {shown.map((group) => (
        <Card
          key={group.key || "_none"}
          title={
            <span>
              {group.label}{" "}
              <span className="muted definition-counts">
                {group.stats.length} {group.stats.length === 1 ? "stat" : "stats"}
              </span>
            </span>
          }
          bodyClassName="flush"
        >
          {/* the same column widths in every card, so the values line up down the tab */}
          <div className="player-stat-table">
            <Table align={[undefined, "right"]} head={head}>
              {group.stats.map(renderRow)}
            </Table>
          </div>
        </Card>
      ))}
    </div>
  );
}
