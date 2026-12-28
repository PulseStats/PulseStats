/**
 * A log about one player, on their profile: their chat history (#202).
 *
 * The rows already existed and were already reachable — a chat message is an entity of a log type with an info
 * naming who sent it, so the Chat type's own listing takes `?info=player&info_value=<steamid>`. What was
 * missing is that a profile never said so, and *"what has this player said"* meant going to the Chat type and
 * filtering it by hand.
 *
 * So this is that listing, on the page where the question is asked. Which types appear is the daemon's answer
 * (`logs` on the profile: the log types with an info pointing at a player), not a code compared here, so a pack
 * that logs commands or reports per player gets its own section without a line of this changing.
 *
 * Newest first, and the info that points back at this player is dropped: every row of the section is about
 * them, so a column repeating their name in each one says nothing. `display` is the name to print and `value`
 * the target name to link with — a column of SteamIDs is not a chat log anybody can read.
 *
 * It can be searched (#216). The box is `?text=`, the words of the log itself — not `?search=`, which also
 * matches the name of whoever a row points at, and on a history narrowed to one player that is every row. The
 * advanced search is what the rows really hold: how the words are matched, when it was said, and which end
 * to read from. A chat line stores its text and its sender and nothing else (not the team channel, not the
 * map), and a history is one server's, so there is no filter here for any of those.
 */
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityRow, InfoColumn, LogType, Page } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import {
  AdvancedSearch,
  Card,
  Empty,
  ErrorBox,
  Field,
  Pager,
  SearchInput,
  Spinner,
  Table,
  formatAgo,
  formatDate,
  formatTypedValue,
} from "./ui";

const PAGE = 50;

/** How the search box is read: the API's `text_match`. */
type Match = "contains" | "words" | "exact";

const MATCHES: { value: Match; label: string }[] = [
  { value: "contains", label: "Contains the phrase" },
  { value: "words", label: "Has every word, in any order" },
  { value: "exact", label: "Is exactly the message" },
];

/** The advanced filters. Each one is a query the API narrows, so `total` and the pager follow. */
interface Filters {
  match: Match;
  since: string;
  until: string;
  order: "desc" | "asc";
}

const NO_FILTERS: Filters = { match: "contains", since: "", until: "", order: "desc" };

/** The search as URL fields (#271). Prefixed: the player's page keeps its own (`tab`) beside them. */
const LOG_SEARCH = { log_q: "", log_match: "contains", log_since: "", log_until: "", log_order: "desc" };

/** A date-time field gives `2026-01-31T18:30`; the API wants an instant, and the daemon stores UTC. */
function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export function PlayerLogTable({
  serverRef,
  targetName,
  log,
}: {
  serverRef: string;
  targetName: string;
  log: LogType;
}) {
  const [offset, setOffset] = useState(0);
  // the search is in the URL, so a link to "what Alice said about the map" carries it (#271)
  const [url, setUrl] = useUrlState(LOG_SEARCH);
  const text = url.log_q;
  const setText = (value: string) => setUrl({ log_q: value });
  const filters: Filters = {
    match: MATCHES.some((one) => one.value === url.log_match) ? (url.log_match as Match) : "contains",
    since: url.log_since,
    until: url.log_until,
    order: url.log_order === "asc" ? "asc" : "desc",
  };
  const setFilters = (next: Filters) =>
    setUrl({ log_match: next.match, log_since: next.since, log_until: next.until, log_order: next.order });
  // typing is not one request per key: the box is read once it has been quiet for a moment
  const searched = useDebounced(text.trim());
  const { data, error, loading, reload } = useApi<Page<EntityRow> & { infos?: InfoColumn[] }>(
    serverPath(serverRef, `/entity-types/${encodeURIComponent(log.entity_type)}/entities`),
    {
      info: log.info_key,
      info_value: targetName,
      limit: PAGE,
      offset,
      order: filters.order,
      text: searched || undefined,
      // the API's default, so it is only sent when it says something
      text_match: searched && filters.match !== "contains" ? filters.match : undefined,
      created_since: asMoment(filters.since),
      created_before: asMoment(filters.until),
    },
  );

  // a filter you forgot you set is the one that makes the section look empty: the toggle counts them
  const activeFilters = useMemo(
    () =>
      [filters.match !== "contains", filters.since, filters.until, filters.order !== "desc"].filter(Boolean).length,
    [url],
  );
  const narrowed = Boolean(searched) || Boolean(filters.since) || Boolean(filters.until);
  const change = (next: Partial<Filters>) => {
    setFilters({ ...filters, ...next });
    setOffset(0);
  };

  // the column naming this player is every row's own subject: it would be their name, repeated
  const columns = (data?.infos ?? []).filter((column) => column.info_key !== log.info_key);
  const rows = data?.items ?? [];
  const total = data?.total ?? 0;

  // The toolbar stays put while a search loads: replacing it with a spinner would take the focus out of the box
  // on every keystroke that reached the API.
  let body: ReactNode = null;
  if (error) body = <ErrorBox error={error} onRetry={reload} />;
  else if (loading && !data) body = <Spinner />;
  else if (rows.length === 0)
    body = narrowed ? (
      <Empty>Nothing from this player matches this search.</Empty>
    ) : (
      <Empty>Nothing from this player has been recorded here.</Empty>
    );

  return (
    <>
      <div className="toolbar">
        <SearchInput
          value={text}
          onChange={(next) => {
            setText(next);
            setOffset(0);
          }}
          placeholder={`Search the ${log.display_name.toLowerCase()}`}
        />
        <AdvancedSearch
          activeCount={activeFilters}
          onClear={() => {
            setFilters(NO_FILTERS);
            setOffset(0);
          }}
        >
          <Field label="Match" hint="How the search box is read. Case never matters.">
            <select
              className="input"
              value={filters.match}
              onChange={(event) => change({ match: event.target.value as Match })}
            >
              {MATCHES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="From">
            <input
              className="input"
              type="datetime-local"
              value={filters.since}
              onChange={(event) => change({ since: event.target.value })}
            />
          </Field>
          <Field label="Until">
            <input
              className="input"
              type="datetime-local"
              value={filters.until}
              onChange={(event) => change({ until: event.target.value })}
            />
          </Field>
          <Field label="Order">
            <select
              className="input"
              value={filters.order}
              onChange={(event) => change({ order: event.target.value as Filters["order"] })}
            >
              <option value="desc">Newest first</option>
              <option value="asc">Oldest first</option>
            </select>
          </Field>
        </AdvancedSearch>
      </div>

      <Card
        title={`${log.display_name} from this player`}
        action={
          <span className="muted">
            {total.toLocaleString()} {narrowed ? "match" : "in total"}
          </span>
        }
        bodyClassName="flush"
      >
        {body ?? (
          <>
            <Table
              columns={[
                { label: "When" },
                ...columns.map((column) => ({ label: column.display_name })),
                // one player's lines are already a search of the log: each opens among everybody's (#272)
                { label: "" },
              ]}
              empty={false}
            >
              {rows.map((row) => (
                <tr key={row.id}>
                  <td className="muted nowrap" title={formatDate(row.created_at)}>
                    {formatAgo(row.created_at)}
                  </td>
                  {columns.map((column) => {
                    const info = (row.infos ?? []).find((one) => one.info_key === column.info_key);
                    const blank = info?.value === null || info?.value === undefined || info.value === "";
                    const href =
                      column.entity_type && !blank
                        ? column.entity_type === "player"
                          ? `/servers/${serverRef}/players/${encodeURIComponent(String(info!.value))}`
                          : `/servers/${serverRef}/types/${encodeURIComponent(column.entity_type)}/${encodeURIComponent(String(info!.value))}`
                        : null;
                    return (
                      <td key={column.info_key} className={column.entity_type ? "nowrap" : "wrap"}>
                        {blank ? (
                          <span className="muted">{info?.display ?? "—"}</span>
                        ) : href ? (
                          <Link to={href} title={String(info!.value)}>
                            {info!.display ?? formatTypedValue(info!.value, info!.type)}
                          </Link>
                        ) : (
                          formatTypedValue(info!.value, info!.type)
                        )}
                      </td>
                    );
                  })}
                  {/* a line found by a search, read among what everybody said around it (#272) */}
                  <td className="shrink nowrap">
                    <Link
                      to={`/servers/${serverRef}/types/${encodeURIComponent(log.entity_type)}?around=${row.id}`}
                      title="Open the whole log at this line, with what was said before and after it"
                    >
                      Go to message
                    </Link>
                  </td>
                </tr>
              ))}
            </Table>
            <Pager total={total} limit={data?.limit ?? PAGE} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
