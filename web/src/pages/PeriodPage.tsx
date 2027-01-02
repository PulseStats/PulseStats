/**
 * One period: what every entity gained while it was open, and the awards it gave.
 *
 * An open period shows its live counters and what the awards WOULD be if it closed now (`pending_awards`), which
 * is the interesting view while a map is being played.
 *
 * Both halves read the way the rest of the panel reads them (#168). The awards are the trophy cards the awards
 * wall uses - one per award with its podium - and not a table whose first column repeats the award's name once
 * per placing. The counters are grouped BY STAT, because "what happened on this map" is a set of small
 * leaderboards ("most kills: Alice 24") and not one list of every entity crossed with every stat: a `css_ze`
 * map period holds a row per player per weapon, which as one flat table is a thousand rows sorted by nothing a
 * reader asked for.
 */
import { useState, type CSSProperties } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityTypeSummary, PeriodDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { AwardGivenCard, groupGivenAwards } from "../components/Awards";
import { awardLogHref } from "../components/AwardSearch";
import { SearchPicker } from "../components/SearchPicker";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Spinner,
  Stat,
  Thumb,
  formatDate,
  formatDuration,
  formatTypedValue,
} from "../components/ui";

export default function PeriodPage() {
  const { serverRef = "", periodId = "" } = useParams();
  // "<entity type>:<stat key>": two types can have a stat of the same key (the kills of players and of weapons)
  const [stat, setStat] = useState("");
  const { data, error, loading, reload } = useApi<PeriodDetail>(serverPath(serverRef, `/periods/${periodId}`), {
    entity_type: stat.slice(0, stat.indexOf(":")) || undefined,
    stat: stat.slice(stat.indexOf(":") + 1) || undefined,
  });
  // the server's logs (its chat): each one can be opened at what was said during this period (#273)
  const { can } = useAuth();
  const types = useApi<{ items: EntityTypeSummary[] }>(
    can("definitions.view") ? serverPath(serverRef, "/entity-types") : null,
  );
  const logs = (types.data?.items ?? []).filter((entityType) => entityType.is_log);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  // An open period has no stored awards yet, only what it WOULD give; a closed one has the real ones. Either
  // way the page wants them per award rather than per placing (groupGivenAwards).
  const given = groupGivenAwards(data.is_open ? (data.pending_awards ?? []) : (data.awards ?? []));

  // The counters as one small leaderboard per stat of a type: who gained the most of it here, biggest first. The share
  // is of the group's own top row, so the bar reads as "how close is everybody else to the best" - a share of
  // the total would make every bar tiny on a stat fifty players moved.
  const byStat = new Map<string, PeriodDetail["counters"]>();
  for (const row of data.counters) {
    if (!row.stat_key) continue;
    const id = `${row.entity_type ?? ""}:${row.stat_key}`;
    byStat.set(id, [...(byStat.get(id) ?? []), row]);
  }
  const perStat = [...byStat.entries()]
    .map(([id, found]) => {
      const rows = found.sort((a, b) => b.value - a.value);
      return {
        id,
        key: rows[0].stat_key ?? "",
        typeName: rows[0].entity_type_name ?? rows[0].entity_type ?? "",
        valueType: rows[0].value_type,
        rows,
        top: Math.abs(rows[0].value),
        total: rows.reduce((sum, row) => sum + row.value, 0),
      };
    })
    // the stat the most entities moved leads: that is where the period's activity was
    .sort((a, b) => b.rows.length - a.rows.length || a.id.localeCompare(b.id));
  const shown = stat ? perStat.filter((group) => group.id === stat) : perStat;
  const TOP_ROWS = 5;         // a card shows the leaders; the filter above it opens one stat in full

  return (
    <>
      <header className="page-head">
        <div>
          <h1>
            {data.display_name}
            {data.scope_target_name ? ` · ${data.scope_target_name}` : ""}
          </h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/periods`}>periods</Link> · started {formatDate(data.started_at)}
            {data.ended_at ? ` · ended ${formatDate(data.ended_at)}` : ""}
            {data.is_open && " · still running"}
          </p>
        </div>
        <div className="row">
          {data.is_open && <Badge tone="online">open</Badge>}
          {data.aborted && <Badge tone="warn">aborted</Badge>}
          {logs.map((entityType) => (
            <Link
              key={entityType.code}
              className="button ghost small"
              to={`/servers/${serverRef}/types/${encodeURIComponent(entityType.code)}?period_kind=${encodeURIComponent(
                data.kind,
              )}&period=${data.id}`}
              title={`What was in ${entityType.display_name.toLowerCase()} while this period was open`}
            >
              {entityType.display_name} during it
            </Link>
          ))}
          {can("players.view") && (
            <Link
              className="button ghost small"
              to={`/servers/${serverRef}/summary?period=${data.id}`}
              title="A summary of it to print, or to save as a PDF or a CSV"
            >
              Export
            </Link>
          )}
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      <div className="stats-row">
        <Stat label="Players" value={data.players_count} />
        <Stat label="Duration" value={formatDuration(data.duration_seconds)} />
        {data.active_seconds != null && (
          <Stat
            label="Time played"
            value={formatDuration(data.active_seconds)}
            hint="All its players together, not AFK and not spectating"
          />
        )}
        <Stat label="Counters" value={data.counters.length.toLocaleString()} />
        <Stat label="Awards" value={(data.awards?.length ?? data.pending_awards?.length ?? 0).toLocaleString()} />
      </div>

      {/* The trophy cards of the awards wall, not a table: one card per award with its podium, so a
          three-deep award is one card of three lines instead of three rows repeating its name. An open
          period shows what it WOULD give, computed from the counters as they stand. */}
      <Card
        title={data.is_open ? "Awards if it closed now" : "Awards"}
        action={
          <span className="row">
            <span className="muted">
              {data.is_open ? "computed from the live counters" : `${given.length} award${given.length === 1 ? "" : "s"}`}
            </span>
            {/* the awards log narrowed to this one period: every placing as rows, sortable, and a link to send */}
            {!data.is_open && given.length > 0 && (
              <Link className="button quiet small" to={awardLogHref(serverRef, { period_id: data.id })}>
                See these awards in the awards log
              </Link>
            )}
          </span>
        }
      >
        {given.length === 0 ? (
          <p className="muted">
            {data.is_open
              ? "Nothing would be given yet: no entity has met an award's condition."
              : "This period gave no awards."}
          </p>
        ) : (
          <div className="award-given-grid">
            {given.map((entry) => (
              <AwardGivenCard key={entry.award_key} given={entry} serverRef={serverRef} />
            ))}
          </div>
        )}
      </Card>

      {/* One card per stat, biggest gain first. The old table was Entity x Type x Stat x Gained x Before x
          After for every row the period held - on a ZE map that is a row per player per weapon, and nothing
          in it answered "who did best at what". */}
      <Card
        title="What was gained"
        action={
          <SearchPicker
            className="input-filter"
            ariaLabel="Stat"
            value={stat}
            onChange={setStat}
            emptyLabel="All stats"
            options={[...perStat]
              .sort((a, b) => a.typeName.localeCompare(b.typeName) || a.key.localeCompare(b.key))
              .map((group) => ({ value: group.id, label: group.key, key: "", group: group.typeName }))}
          />
        }
        bodyClassName={shown.length > 0 ? "flush" : ""}
      >
        {shown.length === 0 ? (
          <p className="muted">Nothing was counted in this period yet.</p>
        ) : (
          <div className="period-stat-grid">
            {shown.map((group) => {
              // the filter opens one stat, so there it is the whole list rather than the leaders
              const rows = stat ? group.rows : group.rows.slice(0, TOP_ROWS);
              return (
                <article key={group.id} className="period-stat">
                  <header className="period-stat-head">
                    <code className="period-stat-key truncate" title={group.key}>
                      {group.key}
                    </code>
                    <span className="muted truncate">{group.typeName}</span>
                    <span className="spacer" />
                    <span className="period-stat-total" title="Everything every entity gained of it here">
                      {formatTypedValue(group.total, group.valueType)}
                    </span>
                  </header>
                  <ol className="period-stat-rows">
                    {rows.map((row) => (
                      <li key={row.entity_id}>
                        {/* the entity's own picture - a player's Steam avatar - as everywhere else, not
                            initials for everybody (#213) */}
                        <Thumb
                          src={row.image}
                          name={row.name ?? row.target_name ?? "?"}
                          size="xs"
                          rounded={row.entity_type === "player"}
                          fit={row.image_fit === "cover" ? "cover" : "contain"}
                        />
                        {row.target_name && row.entity_type ? (
                          <Link
                            className="truncate"
                            to={
                              row.entity_type === "player"
                                ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
                                : `/servers/${serverRef}/types/${row.entity_type}/${encodeURIComponent(row.target_name)}`
                            }
                          >
                            {row.name ?? row.target_name}
                          </Link>
                        ) : (
                          <span className="truncate">{row.name ?? "—"}</span>
                        )}
                        <span className="spacer" />
                        <span className="period-stat-value">{formatTypedValue(row.value, group.valueType)}</span>
                        {/* the bar is relative to this stat's own leader: a share of the sum would be a
                            sliver on a stat fifty players moved */}
                        <span
                          className="period-stat-bar"
                          aria-hidden="true"
                          style={{ "--share": group.top > 0 ? Math.abs(row.value) / group.top : 0 } as CSSProperties}
                        />
                      </li>
                    ))}
                  </ol>
                  {!stat && group.rows.length > rows.length && (
                    <footer className="period-stat-foot">
                      <button type="button" className="button quiet small" onClick={() => setStat(group.id)}>
                        {group.rows.length - rows.length} more
                      </button>
                    </footer>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </Card>
    </>
  );
}
