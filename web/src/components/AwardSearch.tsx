/**
 * Finding awards from the pages they are about: a map's, a weapon's, a clan's, a player's.
 *
 * The awards page answers "who won what" for the whole server; these answer it for one entity, and every one of
 * them ends in a link to the full log narrowed the same way - the log is where the filters, the pager and the
 * medal table live, so a page that shows ten awards never has to grow its own copy of them.
 *
 * Two different questions about a non-player entity, and a map has both answers:
 *
 * * what it **won** - `?entity_type=&target=`, the awards that rank maps or weapons or clans, and
 * * what was won **on** it - `?scope=`, the awards of every period that was played there.
 *
 * The second is only asked when the server has actually given an award on that scope: the log's own `scopes`
 * list says so, so a weapon page does not show an always-empty "won on it" section.
 *
 * A player's profile is the third reader: its awards tab searches the log narrowed to them (`PlayerAwards`).
 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Award, AwardsPage } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import { AwardGrid, AwardMark, AwardPeriodHead, AwardsByKind, Medal, MedalTally, groupAwardsByPeriod } from "./Awards";
import {
  Card,
  Empty,
  ErrorBox,
  Pager,
  Spinner,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatDate,
  formatValue,
} from "./ui";

/** The awards page's log (or another of its tabs), narrowed by `filters`: what every "see them all" links to. */
export function awardLogHref(
  serverRef: string,
  filters: Record<string, string | number | null | undefined>,
  tab: "log" | "leaders" = "log",
): string {
  const query = new URLSearchParams({ tab });
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  return `/servers/${serverRef}/awards?${query.toString()}`;
}

/** Where a winner's page is. An award is not always won by a player — a pack can rank maps or bosses. */
export function winnerHref(serverRef: string, target: string | null, type: string | null): string | null {
  if (!target) return null;
  if (type === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
  return type ? `/servers/${serverRef}/types/${encodeURIComponent(type)}/${encodeURIComponent(target)}` : null;
}

/**
 * Rows of the award log as a plain table: the placing, the award, optionally who won it, the value, the period
 * and when. The awards page groups its log under each award's heading; a short list on an entity's page is
 * read top to bottom, so the award is a column here.
 */
export function AwardRows({
  serverRef,
  awards,
  showWinner = false,
}: {
  serverRef: string;
  awards: Award[];
  /** Show who won it: on a map's "won on it" list the winners differ, on its "it won" list they do not. */
  showWinner?: boolean;
}) {
  const head = ["", "Award", ...(showWinner ? ["Winner"] : []), "Value", "Period", "When"];
  return (
    <Table
      head={head}
      align={showWinner ? [undefined, undefined, undefined, "right"] : [undefined, undefined, "right"]}
    >
      {awards.map((award) => {
        const href = winnerHref(serverRef, award.target_name, award.entity_type);
        return (
          <tr key={`${award.award_key}-${award.period_id}-${award.rank}-${award.target_name}`}>
            <td className="shrink">
              <Medal rank={award.rank} />
            </td>
            <td>
              <span className="cell-main">
                <AwardMark src={award.award_image} name={award.display_name} size="sm" />
                <Link
                  to={`/servers/${serverRef}/awards/${encodeURIComponent(award.award_key)}`}
                  className="truncate"
                  title={award.description ?? award.display_name}
                >
                  {award.display_name}
                </Link>
              </span>
            </td>
            {showWinner && (
              <td>
                <span className="cell-main">
                  <Thumb
                    src={award.image}
                    name={award.name ?? award.target_name ?? "?"}
                    size="xs"
                    rounded={award.entity_type === "player"}
                    fit={award.image_fit}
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
            )}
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
  );
}

/** How many of an entity's awards its page shows before "see them all" takes over. */
const ENTITY_AWARDS_SHOWN = 10;

/**
 * The "Awards" tab of a map's, a weapon's or a clan's page: what it won, and what was won on it.
 */
export function EntityAwards({ serverRef, code, targetName }: { serverRef: string; code: string; targetName: string }) {
  const won = useApi<AwardsPage>(serverPath(serverRef, "/awards"), {
    entity_type: code,
    target: targetName,
    limit: ENTITY_AWARDS_SHOWN,
  });
  // the log's `scopes` are the targets an award has really been won on: only those get a "won on it" list
  const isScope = (won.data?.scopes ?? []).some((scope) => scope.target_name === targetName);
  const on = useApi<AwardsPage>(isScope ? serverPath(serverRef, "/awards") : null, {
    scope: targetName,
    limit: ENTITY_AWARDS_SHOWN,
  });

  if (won.error) return <ErrorBox error={won.error} onRetry={won.reload} />;
  if (won.loading && !won.data) return <Spinner />;
  const wonItems = won.data?.items ?? [];
  const wonTotal = won.data?.total ?? 0;

  return (
    <>
      <Card
        title={`Awards it won (${wonTotal.toLocaleString()})`}
        action={
          wonTotal > 0 && (
            <span className="row">
              <Link className="button quiet small" to={awardLogHref(serverRef, { entity_type: code, target: targetName })}>
                {wonTotal > wonItems.length ? `All ${wonTotal.toLocaleString()} in the awards log` : "In the awards log"}
              </Link>
            </span>
          )
        }
        bodyClassName={wonItems.length ? "flush" : ""}
      >
        {wonItems.length === 0 ? (
          <Empty>No award has been won by it — this server's awards may not rank this kind of thing.</Empty>
        ) : (
          <>
            <MedalTally awards={wonItems} total={wonTotal} />
            <AwardRows serverRef={serverRef} awards={wonItems} />
          </>
        )}
      </Card>

      {isScope && (
        <Card
          title={`Awards won on it (${(on.data?.total ?? 0).toLocaleString()})`}
          action={
            <span className="row">
              <Link className="button quiet small" to={awardLogHref(serverRef, { scope: targetName })}>
                Every one in the awards log
              </Link>
              <Link className="button quiet small" to={awardLogHref(serverRef, { scope: targetName }, "leaders")}>
                Who won the most here
              </Link>
            </span>
          }
          bodyClassName="flush"
        >
          {on.error ? (
            <ErrorBox error={on.error} onRetry={on.reload} />
          ) : on.loading && !on.data ? (
            <Spinner />
          ) : (
            <AwardRows serverRef={serverRef} awards={on.data?.items ?? []} showWinner />
          )}
        </Card>
      )}
    </>
  );
}

/** The player awards tab's search, in the URL so "everything Alice won on maps this month" is a link (#271). */
const PLAYER_AWARDS_SEARCH = { award: "", award_kind: "", won_since: "", won_until: "", awards_offset: "" };
/** A page of a player's awards: a profile tab, not the log, so one screen of trophies at a time. */
const PLAYER_AWARDS_PAGE = 48;

/** A date input's value (a day) as the instant the API wants: the start of that day, or its end for `until`. */
function dayMoment(value: string, end = false): string | undefined {
  if (!value) return undefined;
  const date = new Date(`${value}T${end ? "23:59:59" : "00:00:00"}`);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

/**
 * A player's awards, searchable: which award, which kind of period, between which days.
 *
 * The profile used to carry a fixed list - their 25 newest awards - and a player with three hundred of them
 * could not be asked "what did they win on maps last week". This reads the log itself, narrowed to the player
 * (`entity_type=player&target=`), so every filter is SQL and the count under it is the real one, and the
 * same grouping as before (by award, or newest first) draws each page of it.
 */
export function PlayerAwards({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [url, setUrl] = useUrlState(PLAYER_AWARDS_SEARCH);
  const [view, setView] = useState<"kind" | "recent">("kind");
  const offset = Number(url.awards_offset) || 0;
  const filtered = Boolean(url.award || url.award_kind || url.won_since || url.won_until);
  const log = useApi<AwardsPage>(serverPath(serverRef, "/awards"), {
    entity_type: "player",
    target: targetName,
    award_key: url.award || undefined,
    period_kind: url.award_kind || undefined,
    since: dayMoment(url.won_since),
    until: dayMoment(url.won_until, true),
    limit: PLAYER_AWARDS_PAGE,
    offset,
  });
  /** Any change of the search starts again from its first page. */
  const search = (changes: Record<string, string>) => setUrl({ ...changes, awards_offset: undefined });

  // the awards a player can win, once each (one award can be defined per scope)
  const awardOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const definition of log.data?.definitions ?? []) {
      if (definition.entity_type === "player" && !seen.has(definition.award_key)) {
        seen.set(definition.award_key, definition.display_name);
      }
    }
    return [...seen.entries()].sort((left, right) => left[1].localeCompare(right[1]));
  }, [log.data]);

  const items = log.data?.items ?? [];
  const total = log.data?.total ?? 0;
  const sections = groupAwardsByPeriod(items, (award) => award.period_kind, log.data?.period_kinds ?? []);
  const logLink = awardLogHref(serverRef, {
    entity_type: "player",
    target: targetName,
    award_key: url.award,
    period_kind: url.award_kind,
  });

  return (
    <Card
      title={`Awards (${total.toLocaleString()}${filtered ? " found" : ""})`}
      action={
        <Tabs
          value={view}
          onChange={setView}
          options={[
            { value: "kind", label: "By award" },
            { value: "recent", label: "Newest first" },
          ]}
          label="How to group their awards"
          asSwitch
        />
      }
    >
      <div className="toolbar">
        <select
          className="input input-filter"
          aria-label="Award"
          value={url.award}
          onChange={(event) => search({ award: event.target.value })}
        >
          <option value="">Every award</option>
          {awardOptions.map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
        <select
          className="input input-narrow"
          aria-label="Kind of period"
          value={url.award_kind}
          onChange={(event) => search({ award_kind: event.target.value })}
        >
          <option value="">Any period</option>
          {(log.data?.period_kinds ?? []).map((kind) => (
            <option key={kind.kind} value={kind.kind}>
              {kind.display_name}
            </option>
          ))}
        </select>
        <label className="row nowrap muted">
          from
          <input
            className="input input-narrow"
            type="date"
            aria-label="Won on or after"
            value={url.won_since}
            onChange={(event) => search({ won_since: event.target.value })}
          />
        </label>
        <label className="row nowrap muted">
          to
          <input
            className="input input-narrow"
            type="date"
            aria-label="Won on or before"
            value={url.won_until}
            onChange={(event) => search({ won_until: event.target.value })}
          />
        </label>
        {filtered && (
          <button
            type="button"
            className="button quiet small"
            onClick={() => search({ award: "", award_kind: "", won_since: "", won_until: "" })}
          >
            Clear
          </button>
        )}
        <span className="spacer" />
        {total > 0 && (
          <Link className="button quiet small" to={logLink}>
            In the awards log
          </Link>
        )}
      </div>

      {log.error ? (
        <ErrorBox error={log.error} onRetry={log.reload} />
      ) : log.loading && !log.data ? (
        <Spinner />
      ) : items.length === 0 ? (
        <Empty>{filtered ? "No award of theirs matches this search." : "They have not won anything yet."}</Empty>
      ) : (
        <>
          <MedalTally awards={items} total={total} />
          {/* "By award" is the default because it answers the question a profile is read for: what they are
              good at. Under a heading per kind of period, finest first: a map's trophy is not a week's. */}
          {sections.map((section) => (
            <section key={section.kind ?? "none"} className="award-period-section">
              {sections.length > 1 && <AwardPeriodHead label={section.label} count={section.items.length} />}
              {view === "kind" ? (
                <AwardsByKind awards={section.items} serverRef={serverRef} />
              ) : (
                <AwardGrid awards={section.items} serverRef={serverRef} />
              )}
            </section>
          ))}
          <Pager
            total={total}
            limit={log.data?.limit ?? PLAYER_AWARDS_PAGE}
            offset={offset}
            onChange={(next) => setUrl({ awards_offset: next ? String(next) : undefined })}
          />
        </>
      )}
    </Card>
  );
}
