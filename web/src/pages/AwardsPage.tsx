/**
 * The trophy wall, and a searchable log of every award ever given.
 *
 * Two questions, two tabs, because they are genuinely different. "Who holds what" is the one people ask, and a
 * feed answers it badly — one busy award fills the page and the rest become invisible — so each award gets its
 * own card with the podium of the last period that gave it. "Has this player ever won the knife award on
 * ze_mako" is the other, and a card wall cannot answer it at all: that needs filters.
 *
 * The log's filters are the substance of this page. They are query parameters on `GET .../awards`, i.e. SQL —
 * so the count and the pager agree with what is shown — and every one of them is driven by what the server
 * actually has: the awards it defines, the period kinds that define one, and the maps an award has really been
 * won on. A select offering three hundred maps of which four ever gave an award is a worse control than one
 * offering the four.
 *
 * Filters live in the URL. An award log is something people link to each other ("look, you were second"), and
 * a filtered view that cannot be linked is a view nobody shares.
 */
import { useMemo } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { AwardShowcase, AwardsPage as AwardsPayload } from "../api/types";
import { Medal } from "../components/Awards";
import { useApi } from "../hooks/useApi";
import { IconAwards } from "../components/icons";
import {
  AdvancedSearch,
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Pager,
  SearchInput,
  Spinner,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatDate,
  formatValue,
} from "../components/ui";

type Tab = "wall" | "log";

/** The filters the log takes, each mirrored in the URL under the same name the API uses. */
const FILTER_KEYS = ["award_key", "period_kind", "scope", "winner", "rank", "since", "until"] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

/** A datetime-local value as the instant the API wants, or nothing while it is still half-typed. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export default function AwardsPage() {
  const { serverRef = "" } = useParams();
  const [params, setParams] = useSearchParams();

  const tab: Tab = params.get("tab") === "log" ? "log" : "wall";
  const offset = Number(params.get("offset") ?? 0) || 0;
  const search = params.get("q") ?? "";
  const filters = useMemo(
    () => Object.fromEntries(FILTER_KEYS.map((key) => [key, params.get(key) ?? ""])) as Record<FilterKey, string>,
    [params],
  );
  const activeFilters = FILTER_KEYS.filter((key) => filters[key]).length;

  /** Write the URL, which is this page's only state. Anything that changes the result resets the pager. */
  function update(changes: Record<string, string | undefined>, keepOffset = false) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (!keepOffset) next.delete("offset");
    setParams(next, { replace: true });
  }

  const clearFilters = () => update(Object.fromEntries(FILTER_KEYS.map((key) => [key, undefined])));

  const wall = useApi<{ items: AwardShowcase[] }>(tab === "wall" ? serverPath(serverRef, "/awards/showcase") : null);
  const log = useApi<AwardsPayload>(tab === "log" ? serverPath(serverRef, "/awards") : null, {
    award_key: filters.award_key || undefined,
    period_kind: filters.period_kind || undefined,
    scope: filters.scope || undefined,
    winner: filters.winner || undefined,
    rank: filters.rank || undefined,
    since: asMoment(filters.since),
    until: asMoment(filters.until),
    limit: 50,
    offset,
  });

  // the wall is one request and never long, so its search is instant and costs no round trip; the log's is SQL
  const needle = search.trim().toLowerCase();
  const cards = (wall.data?.items ?? []).filter(
    (entry) =>
      !needle ||
      entry.display_name.toLowerCase().includes(needle) ||
      entry.award_key.toLowerCase().includes(needle) ||
      entry.winners.some((winner) => (winner.name ?? "").toLowerCase().includes(needle)),
  );
  const held = (wall.data?.items ?? []).filter((entry) => entry.winners.length > 0).length;

  // one entry per award key: the same award can be defined once per scope, and the filter wants it once
  const awardOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const definition of log.data?.definitions ?? []) {
      if (!seen.has(definition.award_key)) seen.set(definition.award_key, definition.display_name);
    }
    return [...seen.entries()].sort((left, right) => left[1].localeCompare(right[1]));
  }, [log.data]);

  /** Where a winner's page is. An award is not always won by a player — a pack can rank maps or bosses. */
  const winnerHref = (target: string | null, type: string | null): string | null => {
    if (!target) return null;
    if (type === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
    return type ? `/servers/${serverRef}/types/${encodeURIComponent(type)}/${encodeURIComponent(target)}` : null;
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Awards</h1>
          <p>
            {tab === "wall"
              ? `${held} of ${(wall.data?.items ?? []).length} award(s) currently held on ${serverRef}`
              : `${(log.data?.total ?? 0).toLocaleString()} award(s) ${
                  activeFilters ? "match" : "ever given"
                } on ${serverRef}`}
          </p>
        </div>
      </header>

      <div className="toolbar">
        <Tabs
          value={tab}
          onChange={(next) => update({ tab: next === "log" ? "log" : undefined })}
          options={[
            { value: "wall", label: "Who holds what" },
            { value: "log", label: "Search every award" },
          ]}
          label="How to show the awards"
          idPrefix="awards"
        />

        {tab === "wall" ? (
          <SearchInput value={search} onChange={(next) => update({ q: next })} placeholder="An award or a winner" />
        ) : (
          <>
            <SearchInput
              value={filters.winner}
              onChange={(next) => update({ winner: next })}
              placeholder="Who won it — a name or a SteamID"
            />
            <select
              className="input input-filter"
              aria-label="Award"
              value={filters.award_key}
              onChange={(event) => update({ award_key: event.target.value })}
            >
              <option value="">Every award</option>
              {awardOptions.map(([key, name]) => (
                <option key={key} value={key}>
                  {name}
                </option>
              ))}
            </select>
            <AdvancedSearch activeCount={activeFilters} onClear={clearFilters} label="More filters">
              <Field label="Period" hint="Which kind of period gave it — a map, a day, a week.">
                <select
                  className="input"
                  value={filters.period_kind}
                  onChange={(event) => update({ period_kind: event.target.value })}
                >
                  <option value="">Any period</option>
                  {(log.data?.period_kinds ?? []).map((entry) => (
                    <option key={entry.kind} value={entry.kind}>
                      {entry.display_name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Won on" hint="The map — or whatever a period is scoped to — it was won on.">
                <select
                  className="input"
                  value={filters.scope}
                  onChange={(event) => update({ scope: event.target.value })}
                >
                  <option value="">Anywhere</option>
                  {(log.data?.scopes ?? []).map((entry) => (
                    <option key={entry.target_name} value={entry.target_name}>
                      {entry.target_name} ({entry.awards.toLocaleString()})
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Placing" hint="First place only, or a particular step of the podium.">
                <select
                  className="input"
                  value={filters.rank}
                  onChange={(event) => update({ rank: event.target.value })}
                >
                  <option value="">Any placing</option>
                  <option value="1">1st only</option>
                  <option value="2">2nd only</option>
                  <option value="3">3rd only</option>
                </select>
              </Field>
              <Field label="Given after">
                <input
                  className="input"
                  type="datetime-local"
                  value={filters.since}
                  onChange={(event) => update({ since: event.target.value })}
                />
              </Field>
              <Field label="Given before">
                <input
                  className="input"
                  type="datetime-local"
                  value={filters.until}
                  onChange={(event) => update({ until: event.target.value })}
                />
              </Field>
            </AdvancedSearch>
          </>
        )}

        <span className="spacer" />
        <button
          type="button"
          className="button ghost small"
          onClick={() => (tab === "wall" ? wall.reload() : log.reload())}
        >
          Refresh
        </button>
      </div>

      {tab === "wall" &&
        (wall.error ? (
          <ErrorBox error={wall.error} onRetry={wall.reload} />
        ) : wall.loading && !wall.data ? (
          <Spinner />
        ) : cards.length === 0 ? (
          <Empty>{needle ? `Nothing matches “${search}”.` : "This server defines no awards yet."}</Empty>
        ) : (
          <div className="award-wall">
            {cards.map((entry) => (
              <AwardCard key={entry.award_key} entry={entry} serverRef={serverRef} />
            ))}
          </div>
        ))}

      {tab === "log" && (
        <Card bodyClassName="flush">
          {log.error ? (
            <ErrorBox error={log.error} onRetry={log.reload} />
          ) : log.loading && !log.data ? (
            <Spinner />
          ) : (log.data?.items ?? []).length === 0 ? (
            <Empty>
              {activeFilters ? (
                <>
                  No award matches these filters.{" "}
                  <button type="button" className="button quiet small" onClick={clearFilters}>
                    Clear them
                  </button>
                </>
              ) : (
                "No award has been given on this server yet."
              )}
            </Empty>
          ) : (
            <>
              <Table
                align={[undefined, undefined, undefined, "right", undefined, undefined]}
                head={["", "Award", "Winner", "Value", "Period", "When"]}
              >
                {(log.data?.items ?? []).map((award) => {
                  const href = winnerHref(award.target_name, award.entity_type);
                  return (
                    <tr key={`${award.award_key}-${award.period_id}-${award.rank}-${award.target_name}`}>
                      <td className="shrink">
                        <Medal rank={award.rank} />
                      </td>
                      <td className="wrap">
                        <div className="award-log-name">{award.display_name}</div>
                        <code className="muted">{award.award_key}</code>
                      </td>
                      <td>
                        <span className="cell-main">
                          <Thumb
                            src={award.image}
                            name={award.name ?? award.target_name ?? "?"}
                            size="xs"
                            rounded={award.entity_type === "player"}
                          />
                          {href ? (
                            <Link to={href} className="truncate">
                              {award.name ?? award.target_name}
                            </Link>
                          ) : (
                            <span className="truncate">{award.name ?? "—"}</span>
                          )}
                        </span>
                      </td>
                      <td className="numeric">{formatValue(award.value)}</td>
                      <td className="muted">
                        {award.period_id ? (
                          <Link to={`/servers/${serverRef}/periods/${award.period_id}`}>
                            {award.period_scope_target_name ?? award.period_kind}
                          </Link>
                        ) : (
                          (award.period_kind ?? "—")
                        )}
                        {award.period_scope_target_name && award.period_kind && ` · ${award.period_kind}`}
                      </td>
                      <td className="muted" title={formatDate(award.period_ended_at)}>
                        {formatAgo(award.period_ended_at)}
                      </td>
                    </tr>
                  );
                })}
              </Table>
              <Pager
                total={log.data?.total ?? 0}
                limit={log.data?.limit ?? 50}
                offset={offset}
                onChange={(next) => update({ offset: next ? String(next) : undefined }, true)}
              />
            </>
          )}
        </Card>
      )}
    </>
  );
}

function AwardCard({ entry, serverRef }: { entry: AwardShowcase; serverRef: string }) {
  const [winner, ...runnersUp] = entry.winners;
  const href = (target: string | null, type: string | null): string | null => {
    const code = type ?? entry.entity_type;
    if (target === null) return null;
    if (code === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
    // without a type there is no page to link to: the name alone beats a link that 404s
    return code ? `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(target)}` : null;
  };

  return (
    <article className={`award-card${winner ? "" : " vacant"}`}>
      <header className="award-card-head">
        <div style={{ minWidth: 0 }}>
          <h3 className="truncate" title={entry.display_name}>
            {entry.display_name}
          </h3>
          <p className="muted flush">
            {entry.period_kind ?? "—"}
            {entry.scope_target ? ` · ${entry.scope_target}` : ""}
            {entry.times_awarded > 0 && ` · given ${entry.times_awarded.toLocaleString()}×`}
          </p>
        </div>
        {!entry.defined && <Badge tone="warn">retired</Badge>}
        {entry.defined && !entry.is_active && <Badge>inactive</Badge>}
      </header>

      {winner ? (
        <>
          <div className="award-winner">
            <Medal rank={winner.rank} />
            <Thumb
              src={winner.image}
              name={winner.name ?? winner.target_name ?? "?"}
              size="md"
              rounded={(winner.entity_type ?? entry.entity_type) === "player"}
            />
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="award-winner-name truncate">
                {href(winner.target_name, winner.entity_type) ? (
                  <Link to={href(winner.target_name, winner.entity_type)!}>{winner.name ?? winner.target_name}</Link>
                ) : (
                  (winner.name ?? "—")
                )}
              </div>
              <div className="award-winner-label muted">holds it</div>
            </div>
            <div className="award-winner-value">{formatValue(winner.value)}</div>
          </div>

          {runnersUp.length > 0 && (
            <ul className="award-runners">
              {runnersUp.map((runner) => (
                <li key={runner.rank}>
                  <Medal rank={runner.rank} />
                  <span className="truncate" style={{ flex: 1 }}>
                    {href(runner.target_name, runner.entity_type) ? (
                      <Link to={href(runner.target_name, runner.entity_type)!}>
                        {runner.name ?? runner.target_name}
                      </Link>
                    ) : (
                      (runner.name ?? "—")
                    )}
                  </span>
                  <span className="award-runner-value">{formatValue(runner.value)}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <p className="muted award-vacant">
          <IconAwards /> Nobody has won this yet.
        </p>
      )}

      <footer className="award-card-foot muted">
        {entry.period?.id ? (
          <Link to={`/servers/${serverRef}/periods/${entry.period.id}`}>
            {entry.period.scope_target_name ?? entry.period.kind} · {formatAgo(entry.period.ended_at)}
          </Link>
        ) : (
          "—"
        )}
      </footer>
    </article>
  );
}
