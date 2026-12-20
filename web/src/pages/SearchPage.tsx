/**
 * A player on every server: the results of the search box in the sidebar and the header (GET /api/players/search).
 *
 * Each person is one row however many servers they play on - the same SteamID on a CS:S server and a TF2 one is
 * the same person - with a chip per server that opens their profile there, saying which game it is, their value
 * of the stat that server ranks by and when they were last on it. A name, or a SteamID in any spelling people
 * paste (STEAM_1:..., [U:1:...], a SteamID64, a profile link), is searched; the game and server selects narrow it.
 *
 * The whole search is in the address (#271), so "where does this person play" is a link that can be sent.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { Game, PlayerSearchHit, PlayerSearchResult, ServerSummary } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  OnlineDot,
  SearchInput,
  Spinner,
  Table,
  Thumb,
  formatAgo,
  formatTypedValue,
} from "../components/ui";

const SEARCH = { q: "", game: "", server: "" };
/** What the API asks for before it searches a name (a SteamID is always searched). */
const MIN_LENGTH = 2;

export default function SearchPage() {
  const { can } = useAuth();
  const [url, setUrl] = useUrlState(SEARCH);
  // the box keeps what is being typed; the address (and the request) follow it a moment later
  const [text, setText] = useState(url.q);
  useEffect(() => setText(url.q), [url.q]);
  const debounced = useDebounced(text);
  useEffect(() => {
    if (debounced !== url.q) setUrl({ q: debounced });
    // setUrl is stable; only what was typed moves the address
  }, [debounced]);

  const query = url.q.trim();
  const servers = useApi<{ items: ServerSummary[] }>("/api/servers");
  const games = useApi<{ items: Game[] }>(can("games.view") ? "/api/games" : null);
  const { data, error, loading, reload } = useApi<PlayerSearchResult>(
    query.length >= MIN_LENGTH ? "/api/players/search" : null,
    { q: query, game: url.game || undefined, server: url.server || undefined, limit: 50 },
  );

  const allServers = servers.data?.items ?? [];
  const gameNames = new Map((games.data?.items ?? []).map((game) => [game.short_name, game.name]));
  const gameCodes = [...new Set(allServers.map((server) => server.game_short_name))];
  const serverChoices = allServers.filter((server) => !url.game || server.game_short_name === url.game);
  const severalGames = gameCodes.length > 1;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Find a player</h1>
          <p className="muted">
            Every server{severalGames ? " of every game" : ""} at once: a name (a name they used before finds them
            too){can("players.view_sensitive") ? ", an IP address" : ""}, or a SteamID in any spelling
            (STEAM_1:…, [U:1:…], a SteamID64 or a profile link).
          </p>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput
          value={text}
          onChange={setText}
          placeholder={can("players.view_sensitive") ? "Name, SteamID or IP" : "Name or SteamID"}
        />
        {severalGames && (
          <select
            className="input input-narrow"
            aria-label="Game"
            value={url.game}
            onChange={(event) => setUrl({ game: event.target.value, server: "" })}
          >
            <option value="">Every game</option>
            {gameCodes.map((code) => (
              <option key={code} value={code}>
                {gameNames.get(code) ?? code}
              </option>
            ))}
          </select>
        )}
        {allServers.length > 1 && (
          <select
            className="input input-narrow"
            aria-label="Server"
            value={url.server}
            onChange={(event) => setUrl({ server: event.target.value })}
          >
            <option value="">Every server</option>
            {serverChoices.map((server) => (
              <option key={server.id} value={server.short_name}>
                {server.name}
              </option>
            ))}
          </select>
        )}
      </div>

      {query.length < MIN_LENGTH ? (
        <Empty>Type at least {MIN_LENGTH} characters of a name, or paste a SteamID.</Empty>
      ) : error ? (
        <ErrorBox error={error} onRetry={reload} />
      ) : !data || data.query !== query ? (
        loading ? <Spinner label="Searching every server…" /> : <Empty />
      ) : data.items.length === 0 ? (
        <Empty>
          Nobody{" "}
          {data.matched_by === "steam_id"
            ? "with that SteamID"
            : `called “${data.query}”${data.searched_ips ? " or with that address" : ""}`}{" "}
          on{" "}
          {data.servers_searched === 1 ? "this server" : `these ${data.servers_searched} servers`}.
        </Empty>
      ) : (
        <Card
          title={`${data.items.length}${data.more ? "+" : ""} player${data.items.length === 1 ? "" : "s"}`}
          bodyClassName="flush"
        >
          <Table head={["Player", "Where they play"]}>
            {data.items.map((hit) => (
              <HitRow key={hit.target_name + hit.servers[0]?.server} hit={hit} showGame={severalGames} gameNames={gameNames} />
            ))}
          </Table>
          {data.more && (
            <p className="muted search-more">
              More players match than are shown: type more of the name, or narrow it to a game or a server.
            </p>
          )}
        </Card>
      )}
    </>
  );
}

function HitRow({ hit, showGame, gameNames }: {
  hit: PlayerSearchHit;
  showGame: boolean;
  gameNames: Map<string, string>;
}) {
  const first = hit.servers[0];
  return (
    <tr>
      <td>
        <Link
          to={`/servers/${first.server}/players/${encodeURIComponent(hit.target_name)}`}
          className="search-hit-player"
        >
          <Thumb src={hit.image} name={hit.name} size="md" rounded fit="cover" />
          <span className="search-hit-name">
            <strong className="truncate">{hit.name}</strong>
            <span className="muted small mono">{hit.steam_ids?.steam32 ?? hit.target_name}</span>
            {/* found by something the row does not show: say what (#778) */}
            {hit.matched_value && (hit.matched_on === "old_name" || hit.matched_on === "ip") && (
              <span className="muted small">
                {hit.matched_on === "ip" ? "IP " : "once called "}
                <span className={hit.matched_on === "ip" ? "mono" : undefined}>{hit.matched_value}</span>
              </span>
            )}
          </span>
        </Link>
        {hit.online && <Badge tone="online">online</Badge>}
      </td>
      <td>
        <div className="search-hit-servers">
          {hit.servers.map((entry) => (
            <Link
              key={entry.server_id}
              to={`/servers/${entry.server}/players/${encodeURIComponent(hit.target_name)}`}
              className="chip search-hit-server"
              title={`${hit.name} on ${entry.server_name}`}
            >
              <OnlineDot online={entry.online} label="" />
              <span className="truncate">{entry.server_name}</span>
              {showGame && <span className="muted">{gameNames.get(entry.game) ?? entry.game_name}</span>}
              {entry.main_stat && (
                <span className="search-hit-stat">
                  {formatTypedValue(entry.main_stat.value, entry.main_stat.type)} {entry.main_stat.display_name}
                </span>
              )}
              <span className="muted">{entry.online ? "now" : formatAgo(entry.last_seen)}</span>
              {entry.hide_profile && <Badge>hidden</Badge>}
            </Link>
          ))}
        </div>
      </td>
    </tr>
  );
}
