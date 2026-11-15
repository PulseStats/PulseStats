/**
 * The players of a server, from the database (an offline player is not in the daemon's memory at all) with the
 * "online" flag corrected from memory for the ones who are playing right now.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Page, PlayerRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { Badge, Card, ErrorBox, OnlineDot, Pager, Spinner, Table, formatAgo, formatDate } from "../components/ui";

export default function PlayersPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"last_seen" | "first_joined" | "name">("last_seen");
  const [offset, setOffset] = useState(0);
  const debounced = useDebounced(search);

  const { data, error, loading, reload } = useApi<Page<PlayerRow>>(serverPath(serverRef, "/players"), {
    search: debounced || undefined,
    sort,
    limit: 50,
    offset,
  });

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Players</h1>
          <p className="muted">{(data?.total ?? 0).toLocaleString()} player(s) known on {serverRef}</p>
        </div>
        <div className="row">
          <input
            className="input"
            type="search"
            aria-label="Search players by name or SteamID"
            placeholder="Name or SteamID"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setOffset(0);
            }}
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
        </div>
      </header>

      <Card>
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
                ...(can("players.view_sensitive") ? ["IP"] : []),
              ]}
              align={[undefined, undefined, undefined, undefined, "right"]}
              empty={(data?.items ?? []).length === 0}
            >
              {(data?.items ?? []).map((player) => (
                <tr key={player.id}>
                  <td>
                    <Link to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`}>
                      {player.name}
                    </Link>
                    {player.is_online && <OnlineDot online label="" />}
                    {player.hide_profile && <Badge tone="warn">hidden profile</Badge>}
                    {player.hide_rank && <Badge>unranked</Badge>}
                  </td>
                  <td className="muted">{player.target_name}</td>
                  <td className="muted">{formatAgo(player.last_seen)}</td>
                  <td className="muted">{formatDate(player.first_joined, false)}</td>
                  <td className="numeric">{player.sessions_count}</td>
                  {can("players.view_sensitive") && <td className="muted">{player.ip || "—"}</td>}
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
