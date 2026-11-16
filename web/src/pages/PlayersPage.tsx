/**
 * The players of a server, from the database (an offline player is not in the daemon's memory at all) with the
 * "online" flag corrected from memory for the ones who are playing right now.
 *
 * Every filter here is a query the API narrows, never a filter applied to the page after it arrived: otherwise
 * the pager would still offer pages the filter removed, and anything past the first page would be invisible to it.
 */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Page, PlayerRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import {
  AdvancedSearch,
  Badge,
  Card,
  ErrorBox,
  Field,
  OnlineDot,
  Pager,
  SearchInput,
  Spinner,
  Table,
  Thumb,
  formatAgo,
  formatDate,
} from "../components/ui";

interface Filters {
  online: "" | "true" | "false";
  minSessions: string;
  seenSince: string;
  seenBefore: string;
  order: "desc" | "asc";
}

const NO_FILTERS: Filters = { online: "", minSessions: "", seenSince: "", seenBefore: "", order: "desc" };

function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export default function PlayersPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"last_seen" | "first_joined" | "name">("last_seen");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [offset, setOffset] = useState(0);
  const debounced = useDebounced(search);

  const { data, error, loading, reload } = useApi<Page<PlayerRow>>(serverPath(serverRef, "/players"), {
    search: debounced || undefined,
    sort,
    order: filters.order,
    online: filters.online || undefined,
    min_sessions: filters.minSessions || undefined,
    seen_since: asMoment(filters.seenSince),
    seen_before: asMoment(filters.seenBefore),
    limit: 50,
    offset,
  });

  const activeFilters = useMemo(
    () =>
      [filters.online, filters.minSessions, filters.seenSince, filters.seenBefore, filters.order === "asc" ? "asc" : ""]
        .filter(Boolean).length,
    [filters],
  );

  function change<K extends keyof Filters>(key: K, value: Filters[K]) {
    setFilters((current) => ({ ...current, [key]: value }));
    setOffset(0);
  }

  const sensitive = can("players.view_sensitive");

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Players</h1>
          <p>
            {(data?.total ?? 0).toLocaleString()} player(s){activeFilters || debounced ? " match" : " known"} on{" "}
            {serverRef}
          </p>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput
          value={search}
          onChange={(next) => {
            setSearch(next);
            setOffset(0);
          }}
          placeholder="Name or SteamID"
        />
        <select
          className="input input-narrow"
          aria-label="Sort by"
          value={sort}
          onChange={(event) => {
            setSort(event.target.value as typeof sort);
            setOffset(0);
          }}
        >
          <option value="last_seen">Last seen</option>
          <option value="first_joined">First joined</option>
          <option value="name">Name</option>
        </select>
        <AdvancedSearch
          activeCount={activeFilters}
          onClear={() => {
            setFilters(NO_FILTERS);
            setOffset(0);
          }}
        >
          <Field label="Playing right now">
            <select className="input" value={filters.online} onChange={(event) => change("online", event.target.value as Filters["online"])}>
              <option value="">Anyone</option>
              <option value="true">Only who is online</option>
              <option value="false">Only who is not</option>
            </select>
          </Field>
          <Field label="At least this many sessions" hint="Who actually plays here, rather than who connected once.">
            <input
              className="input"
              type="number"
              min={1}
              value={filters.minSessions}
              onChange={(event) => change("minSessions", event.target.value)}
            />
          </Field>
          <Field label="Last seen after">
            <input
              className="input"
              type="datetime-local"
              value={filters.seenSince}
              onChange={(event) => change("seenSince", event.target.value)}
            />
          </Field>
          <Field label="Last seen before">
            <input
              className="input"
              type="datetime-local"
              value={filters.seenBefore}
              onChange={(event) => change("seenBefore", event.target.value)}
            />
          </Field>
          <Field label="Order">
            <select className="input" value={filters.order} onChange={(event) => change("order", event.target.value as Filters["order"])}>
              <option value="desc">Newest first</option>
              <option value="asc">Oldest first</option>
            </select>
          </Field>
        </AdvancedSearch>
        <span className="spacer" />
        <button type="button" className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </div>

      <Card bodyClassName="flush">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table
              head={[
                "Player",
                "SteamID",
                "Last seen",
                "First joined",
                "Sessions",
                ...(sensitive ? ["IP"] : []),
              ]}
              align={[undefined, undefined, undefined, undefined, "right"]}
              empty={(data?.items ?? []).length === 0}
            >
              {(data?.items ?? []).map((player) => (
                <tr key={player.id}>
                  <td>
                    <span className="cell-main">
                      <Thumb src={null} name={player.name} size="xs" rounded />
                      <Link
                        to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`}
                        className="truncate"
                      >
                        {player.name}
                      </Link>
                      {player.is_online && <OnlineDot online label="" />}
                      {player.hide_profile && <Badge tone="warn">hidden profile</Badge>}
                      {player.hide_rank && <Badge>unranked</Badge>}
                    </span>
                  </td>
                  <td className="muted mono">{player.target_name}</td>
                  <td className="muted">{formatAgo(player.last_seen)}</td>
                  <td className="muted">{formatDate(player.first_joined, false)}</td>
                  <td className="numeric">{player.sessions_count}</td>
                  {sensitive && <td className="muted mono">{player.ip || "—"}</td>}
                </tr>
              ))}
            </Table>
            <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
